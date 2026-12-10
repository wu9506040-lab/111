"""C5: 3 天上线对话式 AI 实施顾问向导 — 6 步大白话问答一次性配齐 4 域算子/规则并可选跑通首版计划。"""

from __future__ import annotations

import sqlite3
from typing import Any

from backend.app.db.connection import append_audit, now_iso
from backend.app.services import (
    aps_orchestrator,
    autonomy_and_docs,
    cleaning_orchestrator,
    demand_orchestrator,
    factor_studio,
    ingestion,
)


def get_onboarding_wizard_state(conn: sqlite3.Connection) -> dict[str, Any]:
    readiness = ingestion.get_data_readiness(conn)
    ent = conn.execute("SELECT enterprise_name, industry_tpl, planning_mode FROM enterprise_config WHERE id = 1").fetchone()
    pol = autonomy_and_docs.get_autonomy_policy(conn)
    return {
        "enterprise_name": str(ent["enterprise_name"]) if ent else "",
        "industry_tpl": str(ent["industry_tpl"]) if ent else "食品饮料",
        "autonomy_mode": pol["autonomy_mode"],
        "readiness_score": readiness.get("overall_score", 0),
        "steps": [
            {
                "key": "industry",
                "question": "1. 贵厂属于哪类制造行业？",
                "options": ["食品快消（保质期+大促+CIP）", "B2B 工业/装备制造（按单不补0）", "电商美妆/服饰（高退货红冲）"],
            },
            {
                "key": "box_ratio",
                "question": "2. 发货表格如果出现“箱”，1 箱标准折合多少件？",
                "options": ["12 件/箱", "24 件/箱", "6 件/箱（礼盒大箱）", "全部按件无需换算"],
            },
            {
                "key": "allergen_cip",
                "question": "3. 产线切换是否需要过敏原/深浅色 CIP 深度清洗隔离？",
                "options": ["需要（45分钟 CIP + 过敏原尾排）", "需要（60分钟 深度洗缸）", "不需要"],
            },
            {
                "key": "overtime_policy",
                "question": "4. 车间平时允许的最大加班上限是？",
                "options": ["每天最多加班 2 小时（推荐）", "旺季可加班 3 小时", "严禁加班（0 小时）"],
            },
            {
                "key": "promo_and_return",
                "question": "5. 历史大促高峰和退货单怎么处理？",
                "options": ["保护大促高峰不削平 + 退货隔离（食品推荐）", "保护大促高峰 + 退货向前2周红冲（电商推荐）", "放宽至4.5σ保护项目大单（B2B推荐）"],
            },
            {
                "key": "autonomy_mode",
                "question": "6. 希望系统每周怎么替你干活？",
                "options": ["例外自治（推荐：安全项自动跑，仅异常问我）", "严格模式（每一步都等我点确认）", "高度自治（除红线外全自动闭环）"],
            },
        ],
    }


def apply_onboarding_answers(
    conn: sqlite3.Connection,
    *,
    enterprise_name: str = "",
    industry: str = "食品快消（保质期+大促+CIP）",
    box_ratio: int = 12,
    cip_minutes: int = 45,
    daily_ot_cap_h: float = 2.0,
    return_mode: str = "flag_isolate",
    autonomy_mode: str = "exception_auto",
    run_initial_plan: bool = False,
    actor: str = "AI实施顾问",
) -> dict[str, Any]:
    """根据 6 步大白话访谈结果，一键配置企业档案、清洗剧本、因子、预测算子、APS 算子与自治策略。"""
    cleaning_orchestrator.ensure_cleaning_seeded(conn)
    factor_studio.ensure_factor_studio_seeded(conn)
    demand_orchestrator.ensure_demand_orchestration_seeded(conn)
    aps_orchestrator.ensure_aps_orchestration_seeded(conn)

    applied_items: list[str] = []
    if enterprise_name.strip():
        conn.execute("UPDATE enterprise_config SET enterprise_name=?, updated_at=? WHERE id=1", (enterprise_name.strip(), now_iso()))
        applied_items.append(f"企业名称更新为「{enterprise_name.strip()}」")

    is_b2b = "B2B" in industry or "工业" in industry
    is_ecom = "电商" in industry
    tpl_label = "工业制造" if is_b2b else ("电商快消" if is_ecom else "食品饮料")
    conn.execute("UPDATE enterprise_config SET industry_tpl=?, updated_at=? WHERE id=1", (tpl_label, now_iso()))

    # 1. 清洗算子配置
    cleaning_orchestrator.update_cleaning_operator(
        conn, op_id="cop_03_unit_convert", is_enabled=box_ratio > 1,
        params={"unit_map": {"箱": max(1, int(box_ratio)), "提": 6, "件": 1, "盒": 1}}, actor=actor,
    )
    cleaning_orchestrator.update_cleaning_operator(
        conn, op_id="cop_06_zero_fill", is_enabled=not is_b2b, actor=actor,
    )
    cleaning_orchestrator.update_cleaning_operator(
        conn, op_id="cop_08_return_redflush", is_enabled=True,
        params={"mode": "redflush_net" if (return_mode == "redflush_net" or is_ecom) else "flag_isolate", "redflush_lookback_weeks": 2},
        actor=actor,
    )
    cleaning_orchestrator.update_cleaning_operator(
        conn, op_id="cop_09_promo_outlier", is_enabled=True,
        params={"sigma_threshold": 4.5 if is_b2b else 3.0, "protect_promo_weeks": True}, actor=actor,
    )
    applied_items.append(f"清洗 12 步已按「{tpl_label}」配齐（1箱={box_ratio}件，退货={return_mode}）")

    # 2. 预测算子配置
    demand_orchestrator.update_demand_operator(
        conn, op_id="dop_stockout_uncensor", is_enabled=not is_b2b, actor=actor,
    )
    demand_orchestrator.update_demand_operator(
        conn, op_id="dop_price_promo_elasticity", is_enabled=not is_b2b, actor=actor,
    )
    applied_items.append("预测编排 8 算子已匹配行业特征（断货还原/弹性/层级调和）")

    # 3. APS 排产算子配置
    aps_orchestrator.update_operator(
        conn, op_id="op_allergen_cip", is_enabled=cip_minutes > 0,
        params={"cip_duration_min": max(0, int(cip_minutes)), "push_to_end": True, "cip_on_allergen_switch": cip_minutes > 0},
        actor=actor,
    )
    aps_orchestrator.update_operator(
        conn, op_id="op_overtime_policy", is_enabled=daily_ot_cap_h > 0,
        params={"daily_ot_cap_h": max(0.0, float(daily_ot_cap_h))}, actor=actor,
    )
    aps_orchestrator.update_operator(conn, op_id="op_cpsat_solver", is_enabled=True, actor=actor)
    applied_items.append(f"APS 14 算子已就绪（CIP={cip_minutes}m，加班上限={daily_ot_cap_h}h，开启 CP-SAT 寻优）")

    # 4. 自治模式配置
    pol = autonomy_and_docs.update_autonomy_policy(conn, autonomy_mode=autonomy_mode, actor=actor)
    applied_items.append(f"分级自治已设为：{pol['mode_label']}")

    initial_run = None
    if run_initial_plan:
        initial_run = autonomy_and_docs.run_full_chain_auto_plan(
            conn, factory="all", trigger_source="AI实施顾问冷启动", actor=actor
        )
        applied_items.append(f"已自动跑通首版全链路计划：{initial_run['run_id']}（{initial_run['status']}）")

    append_audit(
        conn, actor=actor, action_type="AI实施顾问一键初始化", target_obj=tpl_label,
        before_val="", after_val="；".join(applied_items)[:240], approval_status="已生效",
        notes="对话式 6 步向导完成全平台冷启动配参",
    )
    return {
        "status": "ready",
        "industry_tpl": tpl_label,
        "applied_items": applied_items,
        "autonomy_policy": pol,
        "initial_run": initial_run,
    }
