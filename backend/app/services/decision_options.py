"""主线多方案决策引擎：没有唯一标准答案，用真实求解器算出 3 套各有取舍的合理方案，把选择权交回用户并支持一键撤销。"""

from __future__ import annotations

import sqlite3
from typing import Any

from backend.app.db.connection import append_audit, now_iso
from backend.app.db.repositories import master_repo
from backend.app.services import aps, snapshots, sop

OPTION_SPECS: list[dict[str, Any]] = [
    {
        "option_id": "OPT-DELIVERY",
        "label": "保交期优先",
        "tagline": "最大限度保障订单按期交付",
        "suitability": "适合大客户交期刚性、延期违约损失大于加班成本的旺季阶段",
        "actions_summary": [
            "启用工作日与周末受控加班，释放瓶颈产线最大可用工时",
            "开启跨线智能分流与在途物料动态齐套窗口，尽早解锁待排工单",
            "排程目标优先保交期（交期权重 75%），容忍适度换线",
        ],
        "operator_config": {
            "op_overtime_policy": {"enabled": True, "params": {"allow_weekend_ot": True}},
            "op_due_setup_balance": {"enabled": True, "params": {"due_weight": 0.75, "setup_weight": 0.15, "cost_weight": 0.10}},
            "op_alt_line_routing": {"enabled": True, "params": {}},
            "op_dynamic_atp_window": {"enabled": True, "params": {}},
            "op_local_search_opt": {"enabled": True, "params": {}},
            "op_family_cluster": {"enabled": False, "params": {}},
        },
    },
    {
        "option_id": "OPT-BALANCED",
        "label": "均衡稳健",
        "tagline": "在交付准时率与额外成本间取最佳平衡",
        "suitability": "适合大多数常规经营周期，既控制加班费又避免大面积延误",
        "actions_summary": [
            "仅在工作日启用受控加班，周末不额外排班，压降班组疲劳与加班费",
            "开启同系列合并排产与跨线分流，减少无效换线清洗损失",
            "交期与换线效率均衡配比（50% / 35%），兼顾车间稳定性",
        ],
        "operator_config": {
            "op_overtime_policy": {"enabled": True, "params": {"allow_weekend_ot": False}},
            "op_due_setup_balance": {"enabled": True, "params": {"due_weight": 0.50, "setup_weight": 0.35, "cost_weight": 0.15}},
            "op_alt_line_routing": {"enabled": True, "params": {}},
            "op_dynamic_atp_window": {"enabled": True, "params": {}},
            "op_family_cluster": {"enabled": True, "params": {}},
            "op_local_search_opt": {"enabled": True, "params": {}},
        },
    },
    {
        "option_id": "OPT-COST",
        "label": "控成本优先",
        "tagline": "严守零加班红线，把制造与换线损耗压到最低",
        "suitability": "适合利润敏感或订单交期允许协商微调的阶段",
        "actions_summary": [
            "严格关闭加班开关（额外加班费 ¥0），仅在标准班制内排产",
            "强制同系列聚合排产，最大化压缩换线清洗时间",
            "超出标准产能的工单明确标出顺延清单，供业务提前与客户沟通",
        ],
        "operator_config": {
            "op_overtime_policy": {"enabled": False, "params": {"allow_weekend_ot": False}},
            "op_due_setup_balance": {"enabled": True, "params": {"due_weight": 0.30, "setup_weight": 0.55, "cost_weight": 0.15}},
            "op_alt_line_routing": {"enabled": False, "params": {}},
            "op_dynamic_atp_window": {"enabled": False, "params": {}},
            "op_family_cluster": {"enabled": True, "params": {}},
            "op_local_search_opt": {"enabled": True, "params": {}},
        },
    },
]


def _get_option_spec(option_id: str) -> dict[str, Any]:
    for spec in OPTION_SPECS:
        if spec["option_id"] == option_id:
            return spec
    raise ValueError(f"未找到对应决策方案：{option_id}")


def get_mainline_decision_options(
    conn: sqlite3.Connection,
    *,
    factory: str = "all",
    version: str | None = None,
    focus_month: str | None = None,
) -> dict[str, Any]:
    """基于当前真实订单、产能和物料状态，用真实排程求解器并行对比 3 套可选方案。"""
    eff_month = focus_month or master_repo.get_default_focus_month(conn, version=version)
    aps_ov = aps.get_aps_overview(conn, factory=factory)
    sop_ov = sop.get_sop_overview(conn, version=version, factory=factory, focus_month=eff_month)
    active = aps_ov["active_plan"]
    horizon_days = int(active.get("horizon_days") or 7)
    base_otd = float(active.get("otd_pct") or 0.0)
    base_cost = float(active.get("overtime_cost") or 0.0)
    base_setup = float(active.get("setup_hours") or 0.0)
    active_strategy = str(active.get("strategy") or "")

    options: list[dict[str, Any]] = []
    for spec in OPTION_SPECS:
        solved = aps.solve_with_operators(
            conn,
            operator_config=spec["operator_config"],
            factory=factory,
            horizon_days=horizon_days,
            plan_id=spec["label"],
            strategy=spec["label"],
        )
        otd = float(solved.get("otd_pct") or 0.0)
        ot_cost = round(float(solved.get("overtime_cost") or 0.0), 0)
        setup_h = round(float(solved.get("setup_hours") or 0.0), 1)
        load_pct = round(float(solved.get("load_pct") or 0.0), 1)
        overflow = int(solved.get("overflow_jobs") or 0)
        shortage = int(solved.get("shortage_jobs") or 0)
        otd_delta = round(otd - base_otd, 1)
        cost_delta = round(ot_cost - base_cost, 0)

        pros: list[str] = []
        cons: list[str] = []
        if otd_delta > 0.1:
            pros.append(f"准时交付率较现状提升 {otd_delta:+.1f}%")
        elif otd >= 90:
            pros.append(f"准时交付率保持在 {otd:.1f}% 高位")
        if ot_cost == 0:
            pros.append("加班成本为 ¥0，利润损耗最小")
        elif cost_delta < -100:
            pros.append(f"较当前方案节省加班费 ¥{abs(cost_delta):,.0f}")
        if setup_h < base_setup - 0.1:
            pros.append(f"换线耗时压缩至 {setup_h:.1f}h")
        if not pros:
            pros.append("与现有班制兼容度高，落地平滑")

        if cost_delta > 100:
            cons.append(f"预计增加加班成本约 ¥{cost_delta:,.0f}")
        if otd_delta < -0.5:
            cons.append(f"准时交付率预计回落 {abs(otd_delta):.1f}%")
        if overflow > 0:
            cons.append(f"仍有 {overflow} 张工单需顺延或外协消化")
        if shortage > 0:
            cons.append(f"{shortage} 张工单受缺料约束暂缓开工")
        if not cons:
            cons.append("当前排程周期内无明显短板")

        options.append({
            "option_id": spec["option_id"],
            "label": spec["label"],
            "tagline": spec["tagline"],
            "suitability": spec["suitability"],
            "is_active": active_strategy == spec["label"],
            "actions_summary": spec["actions_summary"],
            "metrics": {
                "otd_pct": otd,
                "otd_delta": otd_delta,
                "load_pct": load_pct,
                "setup_hours": setup_h,
                "overtime_cost": ot_cost,
                "cost_delta": cost_delta,
                "overflow_jobs": overflow,
                "shortage_jobs": shortage,
            },
            "tradeoffs": {"pros": pros, "cons": cons},
        })

    focus_gap = float(sop_ov["kpis"]["focus_gap"])
    bn_line = str(sop_ov["kpis"]["bottleneck_line"])
    bn_load = float(sop_ov["kpis"]["bottleneck_load_pct"])
    situation = (
        f"当前聚焦月 {eff_month} 存在 {abs(focus_gap):,.0f} 件供需缺口（最紧产线：{bn_line}，负荷 {bn_load:.1f}%）；"
        f"当前排程准时率 {base_otd:.1f}%，以下为系统实算的 3 套可选方案，请按当下经营侧重点选择。"
        if focus_gap < 0 or active.get("overflow_jobs", 0) > 0 or active.get("shortage_jobs", 0) > 0
        else f"当前全厂整体运转平稳（准时率 {base_otd:.1f}%，平均负荷 {active['load_pct']}%），您仍可随时切换不同经营侧重点对比效果。"
    )

    return {
        "generated_at": now_iso(),
        "factory": factory,
        "focus_month": eff_month,
        "situation_summary": situation,
        "current_metrics": {
            "strategy": active_strategy or "当前生效方案",
            "otd_pct": base_otd,
            "load_pct": float(active.get("load_pct") or 0.0),
            "setup_hours": base_setup,
            "overtime_cost": base_cost,
            "overflow_jobs": int(active.get("overflow_jobs") or 0),
            "shortage_jobs": int(active.get("shortage_jobs") or 0),
        },
        "options": options,
    }


def apply_decision_option(
    conn: sqlite3.Connection,
    *,
    option_id: str,
    factory: str = "all",
    actor: str = "管理层",
) -> dict[str, Any]:
    """采纳用户选择的方案并在主线直接生效（自动创建回滚快照，支持随时一键撤销）。"""
    spec = _get_option_spec(option_id)
    aps_ov = aps.get_aps_overview(conn, factory=factory)
    active = aps_ov["active_plan"]
    horizon_days = int(active.get("horizon_days") or 7)
    before_otd = float(active.get("otd_pct") or 0.0)
    before_cost = float(active.get("overtime_cost") or 0.0)

    snap_id = snapshots.create_snapshot(
        conn,
        domain="aps",
        action_label=f"切换主线排产方案：{spec['label']}",
        target_ref=option_id,
        actor=actor,
    )

    solved = aps.solve_with_operators(
        conn,
        operator_config=spec["operator_config"],
        factory=factory,
        horizon_days=horizon_days,
        plan_id=spec["label"],
        strategy=spec["label"],
    )
    aps.persist_active_aps_schedule(
        conn,
        plan_data=solved,
        source_draft_id=f"OPT-{option_id}",
        actor=actor,
    )
    append_audit(
        conn,
        actor=actor,
        action_type="采纳主线决策方案",
        target_obj=f"{spec['label']} ({snap_id})",
        before_val=f"准时率 {before_otd:.1f}% / 加班费 ¥{before_cost:,.0f}",
        after_val=f"准时率 {solved['otd_pct']:.1f}% / 加班费 ¥{solved['overtime_cost']:,.0f}",
        approval_status="已生效",
        notes=f"用户从多方案中自主选择「{spec['label']}」，已生成回滚快照 {snap_id}",
    )

    return {
        "option_id": option_id,
        "label": spec["label"],
        "snapshot_id": snap_id,
        "summary": f"已切换为「{spec['label']}」：订单准时率 {before_otd:.1f}% → {solved['otd_pct']:.1f}%，加班成本 ¥{solved['overtime_cost']:,.0f}。",
        "after_metrics": {
            "otd_pct": solved["otd_pct"],
            "load_pct": solved["load_pct"],
            "setup_hours": solved["setup_hours"],
            "overtime_cost": solved["overtime_cost"],
            "overflow_jobs": solved["overflow_jobs"],
            "shortage_jobs": solved["shortage_jobs"],
        },
    }
