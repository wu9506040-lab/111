"""AI Agent 白名单工具注册表与执行守卫：只开放查询、试算、草稿与导出，严禁静默写回业务状态。"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any, Callable

from backend.app.services import aps, aps_orchestrator, autonomy_and_docs, cleaning_orchestrator, cockpit, demand_orchestrator, events, execution, executive_sandbox, exporter, factor_studio, forecasting, governance, graph, ingestion, order_feasibility, proactive, profiles, retrieval, root_cause, sop, sop_briefing

# 显式封禁的高危写回工具（必须由人工在页面显式点击确认）
FORBIDDEN_TOOLS = frozenset({
    "confirm_event_direct",
    "publish_aps_without_review",
    "modify_baseline_directly",
    "disable_kitting_constraint",
    "raw_sql",
    "delete_audit_log",
})


@dataclass(frozen=True)
class AgentTool:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[[sqlite3.Connection, dict[str, Any]], dict[str, Any]]

    def openai_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


def _tool_cockpit(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
    ov = cockpit.get_cockpit_overview(conn, version=args.get("version"), factory=args.get("factory") or "all")
    return {
        "kpis": ov["kpis"],
        "factory_loads": ov["factory_loads"],
        "risks": ov["risks"],
        "today_actions": ov["today_actions"],
    }


def _tool_sku_forecast(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
    sku_id = str(args.get("sku_id") or "SKU-1002")
    detail = forecasting.get_sku_detail(conn, sku_id, version=args.get("version"))
    return {
        "sku": detail["sku"],
        "model_selection": detail["model_selection"],
        "waterfall": detail["waterfall"],
        "forecast_weeks_count": len(detail["forecast"]),
        "forecast_first_4w": detail["forecast"][:4],
        "events_count": len(detail["events"]),
        "profile_status": detail["profile"]["review_status"] if detail["profile"] else "none",
        "profile_notice": detail["profile"]["archive_notice"] if detail["profile"] else "",
    }


def _tool_draft_event(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
    return events.draft_event_impact(
        conn,
        sku_id=str(args.get("sku_id") or "SKU-1002"),
        reason=str(args.get("reason") or ""),
        start_week=args.get("start_week"),
        weeks=int(args.get("weeks") or 4),
    )


def _tool_sop_overview(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
    fm = str(args.get("focus_month") or "").strip() or None
    ov = sop.get_sop_overview(conn, factory=args.get("factory") or "all", focus_month=fm)
    return {
        "focus_month": ov["focus_month"],
        "selected_scene": ov["selected_scene"],
        "kpis": ov["kpis"],
        "monthly_balance": ov["monthly_balance"],
        "rccp_focus": ov["rccp_focus"],
        "scenarios": ov["scenarios"],
    }


def _tool_materials_kitting(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
    mat = sop.get_materials_and_kitting(conn, factory=args.get("factory") or "all")
    short_mats = [m for m in mat["materials"] if m["status"] != "充足"]
    short_wos = [w for w in mat["work_order_kitting"] if w["kitting_status"] != "齐套"]
    low_fg = [f for f in mat["finished_goods"] if f["status"] == "不足1周"]
    return {
        "shortage_materials": short_mats,
        "shortage_work_orders": short_wos,
        "low_coverage_finished_goods": low_fg,
    }


def _tool_aps_overview(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
    ov = aps.get_aps_overview(conn, factory=args.get("factory") or "all", plan_id=args.get("plan_id"))
    return {
        "plan_week": ov["plan_week"],
        "selected_plan_id": ov["selected_plan_id"],
        "plans_comparison": ov["plans_comparison"],
        "conflicts": ov["conflicts"],
        "urgent_orders": ov["urgent_orders"],
    }


def _tool_simulate_urgent(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
    return aps.simulate_urgent_order(
        conn,
        sku_id=str(args.get("sku_id") or "SKU-1002"),
        qty=float(args.get("qty") or 800),
        due_date=str(args.get("due_date") or "2026-12-11"),
    )


def _tool_execution_overview(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
    ov = execution.get_execution_overview(conn, factory=args.get("factory") or "all")
    return {
        "kpis": ov["kpis"],
        "line_performance": ov["line_performance"],
        "causes": ov["causes"],
    }


def _tool_reviews_and_kb(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
    ov = governance.get_ops_overview(conn)
    pending = [t for t in ov["todos"] if t["status"] == "待审核"]
    return {
        "active_batch_id": ov["active_batch_id"],
        "pending_review_count": ov["pending_review_count"],
        "pending_todos": pending[:8],
        "knowledge_rules_count": len(ov["knowledge_rules"]),
        "sample_rules": ov["knowledge_rules"][:6],
    }


def _tool_sku_profile(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
    sku_id = str(args.get("sku_id") or "SKU-1002")
    prof = profiles.get_profile(conn, sku_id)
    if prof is None:
        return {"error": f"SKU {sku_id} 暂无画像档案"}
    return {
        "profile_id": prof["profile_id"],
        "profile_version": prof["profile_version"],
        "review_status": prof["review_status"],
        "archive_notice": prof["archive_notice"],
        "facts": prof["facts"],
        "tags": prof["tags"],
        "ai_summary": prof["ai_summary"],
        "risk_explanation": prof["risk_explanation"],
        "revisions_count": len(prof["revisions"]),
    }


def _tool_export_report(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
    rtype = str(args.get("report_type") or "forecast")
    _path, fname = exporter.export_report(conn, rtype, factory=args.get("factory") or "all")
    return {
        "report_type": rtype,
        "filename": fname,
        "download_url": f"/api/v1/ops/exports/{rtype}",
    }


def _tool_entity_graph(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
    return graph.query_entity_graph(
        conn,
        entity_type=str(args.get("entity_type") or "sku"),
        entity_id=str(args.get("entity_id") or "SKU-1002"),
        version=args.get("version"),
    )


def _tool_flexible_metrics(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
    return graph.query_flexible_metrics(
        conn,
        metric=str(args.get("metric") or "sku_forecast_series"),
        sku_id=args.get("sku_id"),
        month=args.get("month"),
        category=args.get("category"),
        factory=str(args.get("factory") or "all"),
        version=args.get("version"),
    )


def _tool_profile_scenario_draft(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
    return profiles.generate_special_scenario_draft(
        conn,
        sku_id=str(args.get("sku_id") or "SKU-1012"),
        scenario_type=str(args.get("scenario_type") or "cold_start"),
        prompt_hint=str(args.get("prompt_hint") or ""),
        weeks=int(args.get("weeks") or 4),
        version=args.get("version"),
    )


def _tool_preview_mps(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
    res = sop.preview_mps_work_orders(
        conn,
        version=args.get("version"),
        factory=str(args.get("factory") or "all"),
        horizon_weeks=int(args.get("horizon_weeks") or 1),
    )
    return {
        **res,
        "chart_spec": {
            "type": "bar",
            "title": f"MPS 净需求建议补产工单（{res['version']} · 未来 {len(res['target_weeks'])} 周）",
            "xKey": "sku_id",
            "unit": "件",
            "series": [
                {"key": "net_gap", "name": "净需求缺口", "color": "#d97706"},
                {"key": "suggested_qty", "name": "建议补产工单", "color": "#2563eb"},
            ],
            "data": [
                {"sku_id": it["sku_id"], "net_gap": it["net_gap"], "suggested_qty": it["suggested_qty"]}
                for it in res["items"][:8]
            ],
        },
        "whitebox_evidence": [
            "净需求公式：建议补产 = 向上取整50(max(0, 预测周需求 + 安全库存 - 成品在库 - 在途 - 已有本周工单))",
            f"覆盖周次：{', '.join(res['target_weeks'])} · 预计交期 {res['due_date']} · 实时联动 BOM 齐套检查",
        ],
    }


def _tool_data_readiness(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
    return ingestion.get_data_readiness(conn)


def _tool_cleaning_diagnosis(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
    return cleaning_orchestrator.run_ai_cleaning_diagnosis(
        conn,
        playbook_id=args.get("playbook_id") or None,
        user_intent=str(args.get("user_intent") or ""),
        auto_execute=False,
        actor="AI 助手",
    )


def _tool_screen_factors(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
    """AI 对话调用时默认只做只读因子体检预览，真正重算写库由用户点击 action_draft 确认。"""
    studio = factor_studio.get_factor_studio(conn)
    factors = studio.get("factors") or []
    active_f = [f for f in factors if f.get("status") == "已采纳"]
    cand_f = [f for f in factors if f.get("status") != "已采纳"]
    return {
        "preview_only": True,
        "total_factors": len(factors),
        "adopted_count": len(active_f),
        "candidate_count": len(cand_f),
        "top_factors": [
            {"factor_name": f.get("factor_name"), "status": f.get("status"), "correlation": f.get("correlation")}
            for f in factors[:8]
        ],
        "action_draft": {
            "kind": "factor_screen",
            "title": f"执行全品类因子自动衍生与统计筛选（当前 {len(active_f)} 个已采纳 / {len(cand_f)} 个候选）",
            "button_label": "确认执行因子重算并写入贡献表",
            "method": "POST",
            "endpoint": "/factors/auto-screen",
            "payload": {"recompute_contributions": True},
            "rationale": "AI 严禁在对话中静默改写因子权重表，需由数据管理员或计划主管点击确认后落库",
        },
    }


def _tool_auto_plan(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
    """AI 对话调用时只做全链路就绪度与自治策略预检，真正触发全链路跑批由用户点击确认。"""
    fac = str(args.get("factory") or "all")
    policy = autonomy_and_docs.get_autonomy_policy(conn)
    readiness = ingestion.get_data_readiness(conn)
    return {
        "preview_only": True,
        "factory": fac,
        "autonomy_mode": policy["autonomy_mode"],
        "mode_label": policy["mode_label"],
        "readiness_score_pct": readiness["score_pct"],
        "ready_domains": f"{readiness['ready_count']}/{readiness['total_domains']}",
        "action_draft": {
            "kind": "auto_plan_run",
            "title": f"启动全链路智能计划（{policy['mode_label']} · 工厂={fac}）",
            "button_label": "确认启动全链路一键计划",
            "method": "POST",
            "endpoint": "/ops/auto-plan/run",
            "payload": {"factory": fac, "trigger_source": "AI助手确认触发"},
            "rationale": "将按当前自治策略顺序执行：12步清洗 → 因子筛选 → 高精度预测 → 有限排产（全流程自动留快照可回滚）",
        },
    }


def _tool_proactive_packs(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
    return proactive.scan_proactive_decision_packs(conn, factory=str(args.get("factory") or "all"))


def _tool_order_feasibility(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
    return order_feasibility.evaluate_order_feasibility(
        conn,
        raw_text=str(args.get("raw_text") or ""),
        sku_id_override=args.get("sku_id"),
        qty_override=float(args["qty"]) if args.get("qty") else None,
        due_date_override=args.get("due_date"),
    )


def _tool_sop_briefing(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
    fm = str(args.get("focus_month") or "").strip() or None
    return sop_briefing.generate_sop_briefing(
        conn,
        factory=str(args.get("factory") or "all"),
        focus_month=fm,
    )


def _tool_root_cause(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
    return root_cause.audit_plan_distortion(conn, factory=str(args.get("factory") or "all"))


def _tool_exec_sandbox(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
    return executive_sandbox.run_executive_sandbox(
        conn,
        demand_growth_pct=float(args.get("demand_growth_pct") or 0.0),
        target_category=str(args.get("target_category") or "all"),
        extra_shift_lines=list(args.get("extra_shift_lines") or []),
        drop_tail_skus=int(args.get("drop_tail_skus") or 0),
        outsource_ratio_pct=float(args.get("outsource_ratio_pct") or 0.0),
        factory=str(args.get("factory") or "all"),
    )


def _tool_hybrid_search(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
    return retrieval.hybrid_search(
        conn,
        query=str(args.get("query") or ""),
        domains=list(args["domains"]) if args.get("domains") else None,
        top_k=int(args.get("top_k") or 6),
    )


def _tool_run_demand_orchestration(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
    draft = demand_orchestrator.run_ai_demand_orchestration(
        conn,
        playbook_id=args.get("playbook_id") or None,
        user_intent=str(args.get("user_intent") or ""),
        factory=str(args.get("factory") or "all"),
        actor="AI 预测编排助手",
    )
    sd = draft["shadow_diff"]
    rs = draft["result_summary"]
    return {
        "draft_id": draft["draft_id"],
        "version_no": draft["version_no"],
        "status": draft["status"],
        "playbook_name": draft["playbook_name"],
        "matched_rules": draft["matched_rules"],
        "trace": draft["trace"],
        "shadow_diff": sd,
        "chart_spec": {
            "type": "line",
            "title": f"AI 预测草案 {draft['draft_id']} 概率分位数（P10 / P50 / P90）",
            "xKey": "week",
            "unit": "件",
            "series": [
                {"key": "p10", "name": "P10 下界", "color": "#94a3b8", "dashed": True},
                {"key": "p50", "name": "P50 主预测", "color": "#2563eb"},
                {"key": "p90", "name": "P90 风险上界", "color": "#d97706", "dashed": True},
            ],
            "data": [
                {"week": w["week_start"][5:], "p10": w["p10_qty"], "p50": w["p50_qty"], "p90": w["p90_qty"]}
                for w in (rs.get("weekly_band_series") or [])[:12]
            ],
        },
        "whitebox_evidence": [
            f"草案编号：{draft['draft_id']} (v{draft['version_no']}) · 状态：{draft['status']}（未覆盖线上基线）",
            f"核心 WAPE：{sd['wape_after']}%（较 {sd['baseline_version']} {sd['wape_delta']:+.1f}%）· 断货还原 {sd['uncensored_weeks']} 周",
            f"层级调和：{sd['reconciled_categories']} 个品类 · 12 周 P10~P90 区间 {sd['total_12w_p10']:,.0f} ~ {sd['total_12w_p90']:,.0f} 件",
        ],
    }


def _tool_run_aps_orchestration(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
    draft = aps_orchestrator.run_ai_aps_orchestration(
        conn,
        playbook_id=args.get("playbook_id") or None,
        user_intent=str(args.get("user_intent") or ""),
        factory=str(args.get("factory") or "all"),
        actor="AI 编排助手",
    )
    rp = draft["result_plan"]
    sd = draft["shadow_diff"]
    return {
        "draft_id": draft["draft_id"],
        "version_no": draft["version_no"],
        "status": draft["status"],
        "playbook_name": draft["playbook_name"],
        "user_intent": draft["user_intent"],
        "ai_mode": draft["ai_mode"],
        "matched_rules": draft["matched_rules"],
        "trace": draft["trace"],
        "shadow_diff": sd,
        "summary": {
            "otd_pct": rp["otd_pct"],
            "setup_hours": rp["setup_hours"],
            "cip_hours": rp["cip_hours"],
            "overtime_cost": rp["overtime_cost"],
            "overflow_jobs": rp["overflow_jobs"],
            "shortage_jobs": rp["shortage_jobs"],
            "load_pct": rp["load_pct"],
        },
        "chart_spec": {
            "type": "bar",
            "title": f"AI 排产草案 {draft['draft_id']} vs 基线 {sd['baseline_plan_id']} 影子对比",
            "xKey": "metric",
            "unit": "",
            "series": [
                {"key": "before", "name": f"当前基线({sd['baseline_plan_id']})", "color": "#94a3b8"},
                {"key": "after", "name": f"草案 v{draft['version_no']}", "color": "#2563eb"},
            ],
            "data": [
                {"metric": "准时率(%)", "before": sd["otd_pct_before"], "after": sd["otd_pct_after"]},
                {"metric": "平均负荷(%)", "before": sd["load_pct_before"], "after": sd["load_pct_after"]},
                {"metric": "换线/CIP(h)", "before": sd["setup_hours_before"], "after": sd["setup_hours_after"]},
            ],
        },
        "whitebox_evidence": [
            f"草案编号：{draft['draft_id']} (v{draft['version_no']}) · 状态：{draft['status']}（需人工审核后生效）",
            f"命中知识库规则：{', '.join(r['rule_id'] for r in draft['matched_rules']) or 'KB-010/KB-014'}",
            f"求解器：有限产能确定性算子求解（CIP 深度清洗 {rp['cip_hours']}h，加班成本 ¥{rp['overtime_cost']:,.0f}）",
        ],
    }


TOOLS: dict[str, AgentTool] = {
    t.name: t
    for t in (
        AgentTool(
            name="get_cockpit_summary",
            description="获取管理层驾驶舱全局 KPI、工厂负荷、Top 风险与今日行动建议",
            parameters={"type": "object", "properties": {"factory": {"type": "string", "description": "all/DG/FS"}}},
            handler=_tool_cockpit,
        ),
        AgentTool(
            name="query_sku_forecast",
            description="查询指定 SKU 的三层预测（基线+因子+已采纳事件）、因子瀑布、模型择优 WAPE/FVA 与事件数",
            parameters={"type": "object", "properties": {"sku_id": {"type": "string", "description": "例如 SKU-1002"}}, "required": ["sku_id"]},
            handler=_tool_sku_forecast,
        ),
        AgentTool(
            name="draft_demand_event",
            description="根据业务事件自然语言描述，为指定 SKU 生成各周调整建议草稿（仅起草不生效，需人工采纳）",
            parameters={
                "type": "object",
                "properties": {
                    "sku_id": {"type": "string"},
                    "reason": {"type": "string", "description": "业务原因描述"},
                    "weeks": {"type": "integer", "default": 4},
                },
                "required": ["sku_id", "reason"],
            },
            handler=_tool_draft_event,
        ),
        AgentTool(
            name="query_sop_balance",
            description="查询 S&OP 月度供需平衡、品类/产线 RCCP 缺口与 S0-S3 场景对比",
            parameters={"type": "object", "properties": {"factory": {"type": "string"}, "focus_month": {"type": "string", "default": "2027-01"}}},
            handler=_tool_sop_overview,
        ),
        AgentTool(
            name="query_materials_kitting",
            description="查询 BOM 展开后的缺料清单、齐套异常工单与低库存覆盖成品 SKU",
            parameters={"type": "object", "properties": {"factory": {"type": "string"}}},
            handler=_tool_materials_kitting,
        ),
        AgentTool(
            name="query_aps_schedule",
            description="查询 APS 方案 A/B/C 排产对比（OTD/负荷/换线/加班成本）、冲突清单与插单记录",
            parameters={"type": "object", "properties": {"factory": {"type": "string"}, "plan_id": {"type": "string"}}},
            handler=_tool_aps_overview,
        ),
        AgentTool(
            name="simulate_urgent_order",
            description="对急单/插单执行 What-if 影响模拟（不改原排程），输出工时缺口与 W1拆批/W2整单/W3外协评估",
            parameters={
                "type": "object",
                "properties": {
                    "sku_id": {"type": "string"},
                    "qty": {"type": "number"},
                    "due_date": {"type": "string", "description": "YYYY-MM-DD"},
                },
                "required": ["sku_id", "qty", "due_date"],
            },
            handler=_tool_simulate_urgent,
        ),
        AgentTool(
            name="query_execution_report",
            description="查询上周工单报工达成率、产线偏差工时与设备/物料/工艺归因",
            parameters={"type": "object", "properties": {"factory": {"type": "string"}}},
            handler=_tool_execution_overview,
        ),
        AgentTool(
            name="query_reviews_and_kb",
            description="查询待审核异常待办列表与规则知识库摘要",
            parameters={"type": "object", "properties": {}},
            handler=_tool_reviews_and_kb,
        ),
        AgentTool(
            name="query_sku_profile",
            description="查询指定 SKU 的画像档案（含档案室状态 unseen/seen/verified、确定性事实与修订数）",
            parameters={"type": "object", "properties": {"sku_id": {"type": "string"}}, "required": ["sku_id"]},
            handler=_tool_sku_profile,
        ),
        AgentTool(
            name="export_excel_report",
            description="生成指定业务域的真实 Excel 报表文件并返回下载链接（forecast/sop/aps/execution）",
            parameters={
                "type": "object",
                "properties": {
                    "report_type": {"type": "string", "enum": ["forecast", "sop", "aps", "execution"]},
                    "factory": {"type": "string"},
                },
                "required": ["report_type"],
            },
            handler=_tool_export_report,
        ),
        AgentTool(
            name="query_entity_graph",
            description="在关系型网状数据中台中双向穿透查询实体上下游影响链（支持 sku/material/line/work_order/factory）",
            parameters={
                "type": "object",
                "properties": {
                    "entity_type": {"type": "string", "enum": ["sku", "material", "line", "work_order", "factory"]},
                    "entity_id": {"type": "string", "description": "如 SKU-1002 / M-003 / L4 / MO-2612-006"},
                },
                "required": ["entity_type", "entity_id"],
            },
            handler=_tool_entity_graph,
        ),
        AgentTool(
            name="query_flexible_metrics",
            description="灵活查询看板上有或没有的任意维度中台指标并返回动态图表 specs（sku_forecast_series/category_monthly_demand/channel_demand_breakdown/inventory_coverage_rank）",
            parameters={
                "type": "object",
                "properties": {
                    "metric": {
                        "type": "string",
                        "enum": ["sku_forecast_series", "category_monthly_demand", "channel_demand_breakdown", "inventory_coverage_rank"],
                    },
                    "sku_id": {"type": "string"},
                    "month": {"type": "string", "description": "如 2026-12 / 2027-01 / 2027-02"},
                    "category": {"type": "string"},
                    "factory": {"type": "string"},
                },
                "required": ["metric"],
            },
            handler=_tool_flexible_metrics,
        ),
        AgentTool(
            name="draft_profile_scenario",
            description="基于 SKU 画像与类比品，为新品冷启动(cold_start)/极端促销(promo_spike)/缺料权衡(shortage_tradeoff)生成带依据与图表的数值草案（人工确认后生效）",
            parameters={
                "type": "object",
                "properties": {
                    "sku_id": {"type": "string"},
                    "scenario_type": {"type": "string", "enum": ["cold_start", "promo_spike", "shortage_tradeoff"]},
                    "prompt_hint": {"type": "string"},
                    "weeks": {"type": "integer", "default": 4},
                },
                "required": ["sku_id", "scenario_type"],
            },
            handler=_tool_profile_scenario_draft,
        ),
        AgentTool(
            name="preview_mps_work_orders",
            description="根据当前预测版本、成品库存、安全库存和已有工单计算净需求缺口，预览待下发至 APS 的 MPS 建议生产工单及 BOM 齐套状态",
            parameters={
                "type": "object",
                "properties": {
                    "factory": {"type": "string"},
                    "horizon_weeks": {"type": "integer", "default": 1},
                },
            },
            handler=_tool_preview_mps,
        ),
        AgentTool(
            name="check_data_readiness",
            description="执行数据中台 6 大域完备度体检，检查缺失表、孤儿 SKU 与可解锁的计划模块",
            parameters={"type": "object", "properties": {}},
            handler=_tool_data_readiness,
        ),
        AgentTool(
            name="run_ai_aps_orchestration",
            description="基于企业算子配置、排产剧本（PB-SPRINT/PB-LEAN/PB-FOOD-CIP）、知识库规则与自然语言意图，编排有限产能排产并生成待人工审核草案与影子对比",
            parameters={
                "type": "object",
                "properties": {
                    "playbook_id": {"type": "string", "description": "可选：PB-SPRINT / PB-LEAN / PB-FOOD-CIP"},
                    "user_intent": {"type": "string", "description": "自然语言排产约束或意图，如 L2禁止加班，坚果放最后并做45分钟CIP清洗"},
                    "factory": {"type": "string"},
                },
            },
            handler=_tool_run_aps_orchestration,
        ),
        AgentTool(
            name="run_ai_demand_orchestration",
            description="基于需求预测算子库（断货还原/外生因子入模/Global集成/P10-P90分位数/层级调和）、预测剧本与知识库规则，生成待人工审核的高精度预测草案与影子对比",
            parameters={
                "type": "object",
                "properties": {
                    "playbook_id": {"type": "string", "description": "可选：DPB-PEAK-PROMO / DPB-STEADY-LEAN / DPB-NEW-SKU"},
                    "user_intent": {"type": "string", "description": "预测编排意图，如 开启断货还原和全局模型集成，输出P90备货上界"},
                    "factory": {"type": "string"},
                },
            },
            handler=_tool_run_demand_orchestration,
        ),
        AgentTool(
            name="scan_proactive_decision_packs",
            description="执行全链路主动巡检（缺料溢出、MES节拍漂移、断货预测低估、待办审核），输出带影响链与一键可执行方案的待拍板决策包",
            parameters={"type": "object", "properties": {"factory": {"type": "string"}}},
            handler=_tool_proactive_packs,
        ),
        AgentTool(
            name="run_ai_cleaning_diagnosis",
            description="执行 12 维数据体检并由 AI 按需勾选数据清洗算子（不盲目全跑，大促尖峰防误杀），输出清洗影子预览",
            parameters={"type": "object", "properties": {"playbook_id": {"type": "string"}, "user_intent": {"type": "string"}}},
            handler=_tool_cleaning_diagnosis,
        ),
        AgentTool(
            name="screen_enterprise_factors",
            description="自动衍生标准日历/大促/季节因子并执行分品类 Pearson/Spearman/Lag 滞后检验与岭回归动态贡献重算",
            parameters={"type": "object", "properties": {"recompute_contributions": {"type": "boolean", "default": True}}},
            handler=_tool_screen_factors,
        ),
        AgentTool(
            name="run_full_chain_auto_plan",
            description="按企业分级自治策略一键串行运行全链路智能计划（12步清洗→分品类因子→高精度预测→有限排产），安全项自动放行、仅例外推给人拍板",
            parameters={"type": "object", "properties": {"factory": {"type": "string"}}},
            handler=_tool_auto_plan,
        ),
        AgentTool(
            name="evaluate_order_feasibility",
            description="对急单/客户加单文本执行 10 秒接单可行性秒答（现货库存+多级BOM齐套+APS插单模拟+回复销售话术）",
            parameters={
                "type": "object",
                "properties": {
                    "raw_text": {"type": "string", "description": "订单原文或截图文字描述"},
                    "sku_id": {"type": "string"},
                    "qty": {"type": "number"},
                    "due_date": {"type": "string"},
                },
            },
            handler=_tool_order_feasibility,
        ),
        AgentTool(
            name="generate_sop_briefing",
            description="自动汇总全链路真实数据生成《每周 S&OP 产销协同会前决策简报》与 Word 下载链接",
            parameters={"type": "object", "properties": {"factory": {"type": "string"}, "focus_month": {"type": "string", "default": "2027-01"}}},
            handler=_tool_sop_briefing,
        ),
        AgentTool(
            name="audit_plan_distortion",
            description="计划失真体检官：自动算清上周期计划达成率下滑与延期的 4 大根因占比（节拍漂移/缺料/插单/预测误差）并输出修复建议",
            parameters={"type": "object", "properties": {"factory": {"type": "string"}}},
            handler=_tool_root_cause,
        ),
        AgentTool(
            name="run_executive_sandbox",
            description="老板专属纯沙箱经营沙盘推演（SAVEPOINT 强制回滚不污染真数据）：测算大促冲量/增开夜班/砍长尾/外协的全链路影响",
            parameters={
                "type": "object",
                "properties": {
                    "demand_growth_pct": {"type": "number", "description": "需求增减百分比，如 30 表示 +30%"},
                    "target_category": {"type": "string", "default": "all"},
                    "extra_shift_lines": {"type": "array", "items": {"type": "string"}},
                    "drop_tail_skus": {"type": "integer", "default": 0},
                    "outsource_ratio_pct": {"type": "number", "default": 0.0},
                    "factory": {"type": "string"},
                },
            },
            handler=_tool_exec_sandbox,
        ),
        AgentTool(
            name="hybrid_search_knowledge",
            description="混合检索引擎（BM25全文+语义向量+RRF融合）：跨知识库规则、SOP文档切片(带页码)、商品画像别名、ERP/OMS外部编码映射与指标口径字典检索",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "自然语言查询、同义词、外部系统编码或指标名"},
                    "domains": {"type": "array", "items": {"type": "string"}},
                    "top_k": {"type": "integer", "default": 6},
                },
                "required": ["query"],
            },
            handler=_tool_hybrid_search,
        ),
    )
}


# 工具元数据契约：(domain, access_mode, allowed_roles)
# allowed_roles 为空元组表示全角色可见；access_mode 严格区分只读与草案，杜绝静默写库
TOOL_META: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "get_cockpit_summary": ("core", "read_only", ()),
    "query_entity_graph": ("core", "read_only", ()),
    "query_flexible_metrics": ("core", "read_only", ()),
    "query_sku_forecast": ("demand", "read_only", ()),
    "query_sku_profile": ("demand", "read_only", ()),
    "draft_demand_event": ("demand", "draft_only", ("管理层", "计划主管", "需求计划员")),
    "draft_profile_scenario": ("demand", "draft_only", ("管理层", "计划主管", "需求计划员")),
    "run_ai_demand_orchestration": ("demand", "draft_only", ("管理层", "计划主管", "需求计划员")),
    "query_sop_balance": ("sop", "read_only", ()),
    "query_materials_kitting": ("sop", "read_only", ()),
    "preview_mps_work_orders": ("sop", "read_only", ("管理层", "计划主管", "需求计划员", "排程主管")),
    "generate_sop_briefing": ("sop", "read_only", ()),
    "query_aps_schedule": ("aps", "read_only", ()),
    "simulate_urgent_order": ("aps", "read_only", ()),
    "evaluate_order_feasibility": ("aps", "read_only", ()),
    "run_ai_aps_orchestration": ("aps", "draft_only", ("管理层", "计划主管", "排程主管")),
    "query_execution_report": ("execution", "read_only", ()),
    "query_reviews_and_kb": ("ops", "read_only", ("管理层", "计划主管", "数据管理员", "需求计划员", "排程主管")),
    "audit_plan_distortion": ("ops", "read_only", ()),
    "scan_proactive_packs": ("ops", "read_only", ("管理层", "计划主管", "排程主管", "需求计划员")),
    "run_full_chain_auto_plan": ("ops", "draft_only", ("管理层", "计划主管")),
    "check_data_readiness": ("config", "read_only", ("管理层", "计划主管", "数据管理员")),
    "run_ai_cleaning_diagnosis": ("config", "draft_only", ("管理层", "计划主管", "数据管理员")),
    "screen_enterprise_factors": ("config", "draft_only", ("管理层", "计划主管", "数据管理员", "需求计划员")),
    "run_executive_sandbox": ("cockpit", "read_only", ("管理层", "计划主管")),
    "hybrid_search_knowledge": ("core", "read_only", ()),
    "export_excel_report": ("core", "read_only", ()),
}

_ROUTE_DOMAIN_MAP = {
    "/": {"core", "cockpit", "sop", "ops"},
    "/demand": {"core", "demand"},
    "/sop": {"core", "sop", "demand"},
    "/aps": {"core", "aps", "sop"},
    "/execution": {"core", "execution", "aps", "ops"},
    "/ops": {"core", "ops", "execution"},
    "/config": {"core", "config", "demand"},
}

_KEYWORD_DOMAINS: list[tuple[tuple[str, ...], str]] = [
    (("沙盘", "大促", "夜班", "砍长尾", "外协", "战略"), "cockpit"),
    (("急单", "插单", "排产", "甘特", "换线", "cip", "CIP", "工单"), "aps"),
    (("产销", "简报", "sop", "S&OP", "齐套", "缺料", "物料", "补产", "mps"), "sop"),
    (("预测", "画像", "冷启动", "基线", "促销", "弹性", "wape", "WAPE"), "demand"),
    (("清洗", "因子", "完备度", "缺表", "导入"), "config"),
    (("体检", "失真", "扯皮", "归因", "审核", "待办", "知识库", "巡检", "全链路"), "ops"),
    (("报工", "达成", "执行", "偏差"), "execution"),
]


def is_tool_allowed_for_role(tool_name: str, actor_role: str | None) -> bool:
    if not actor_role or actor_role == "管理层":
        return True
    meta = TOOL_META.get(tool_name)
    if not meta or not meta[2]:
        return True
    return actor_role in meta[2]


def select_tools_for_context(
    *,
    actor_role: str | None = None,
    page_route: str = "/",
    question: str = "",
) -> list[dict[str, Any]]:
    """按当前角色权限 + 所在页面 + 问题关键词动态裁剪下发给 LLM 的工具子集，降低上下文膨胀与误选率。"""
    target_domains = set(_ROUTE_DOMAIN_MAP.get(page_route or "/", {"core", "cockpit", "ops"}))
    q_low = (question or "").lower()
    for kws, dom in _KEYWORD_DOMAINS:
        if any(k.lower() in q_low for k in kws):
            target_domains.add(dom)

    selected: list[dict[str, Any]] = []
    for name, tool in TOOLS.items():
        if not is_tool_allowed_for_role(name, actor_role):
            continue
        dom = TOOL_META.get(name, ("core", "read_only", ()))[0]
        if dom in target_domains:
            selected.append(tool.openai_schema())

    # 兜底：若裁剪后过少，补充核心读取工具
    if len(selected) < 4:
        for name, tool in TOOLS.items():
            if is_tool_allowed_for_role(name, actor_role):
                sc = tool.openai_schema()
                if sc not in selected:
                    selected.append(sc)
                if len(selected) >= 8:
                    break
    return selected


def _validate_and_coerce_args(
    conn: sqlite3.Connection,
    tool: AgentTool,
    raw_args: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """严格校验入参类型与核心实体 ID 存在性，失败返回结构化自愈提示包供 LLM 下轮自纠。"""
    if not isinstance(raw_args, dict):
        return {}, {
            "ok": False,
            "error_code": "INVALID_ARGS_TYPE",
            "message": "工具参数必须为 JSON 对象",
            "hint": "请以合法 JSON 对象传参",
        }
    props = (tool.parameters or {}).get("properties") or {}
    req = (tool.parameters or {}).get("required") or []
    for rk in req:
        if rk not in raw_args or raw_args[rk] in (None, ""):
            return {}, {
                "ok": False,
                "error_code": "MISSING_REQUIRED_ARG",
                "message": f"缺少必填参数：{rk}",
                "hint": f"请补充参数 `{rk}` 后重新调用 {tool.name}",
            }

    coerced = dict(raw_args)
    for k, v in list(coerced.items()):
        if v is None or k not in props:
            continue
        expected_t = props[k].get("type")
        try:
            if expected_t == "number":
                coerced[k] = float(v)
            elif expected_t == "integer":
                coerced[k] = int(round(float(v)))
            elif expected_t == "boolean" and isinstance(v, str):
                coerced[k] = v.strip().lower() in ("1", "true", "yes", "是")
            elif expected_t == "array" and isinstance(v, str):
                coerced[k] = [x.strip() for x in v.split(",") if x.strip()]
        except (ValueError, TypeError):
            return {}, {
                "ok": False,
                "error_code": "INVALID_ARG_VALUE",
                "message": f"参数 `{k}` 的值 `{v}` 无法转换为 {expected_t}",
                "hint": f"请为 `{k}` 提供合法的 {expected_t} 类型数值",
            }
        enum_vals = props[k].get("enum")
        if enum_vals and coerced[k] not in enum_vals:
            return {}, {
                "ok": False,
                "error_code": "INVALID_ENUM",
                "message": f"参数 `{k}` 取值 `{coerced[k]}` 不在允许枚举内",
                "hint": f"允许值：{', '.join(map(str, enum_vals))}",
            }

    # 实体存在性快速预检（针对 sku_id），给出真实可用 SKU 列表供模型自愈
    if coerced.get("sku_id"):
        sid = str(coerced["sku_id"]).strip().upper()
        coerced["sku_id"] = sid
        hit = conn.execute("SELECT 1 FROM skus WHERE sku_id = ?", (sid,)).fetchone()
        if not hit:
            sample = [str(r["sku_id"]) for r in conn.execute("SELECT sku_id FROM skus WHERE status != '停产' ORDER BY sku_id LIMIT 8").fetchall()]
            return {}, {
                "ok": False,
                "error_code": "ENTITY_NOT_FOUND",
                "message": f"未找到商品编码 {sid}",
                "hint": f"当前系统活跃 SKU 示例：{', '.join(sample)}",
            }
    return coerced, None


def execute_tool(
    conn: sqlite3.Connection,
    tool_name: str,
    args: dict[str, Any],
    *,
    actor_role: str | None = None,
) -> dict[str, Any]:
    """受控工具执行入口：禁令强拒 + 白名单校验 + 角色 ACL + 入参类型/实体自愈校验。"""
    if tool_name in FORBIDDEN_TOOLS:
        raise PermissionError(f"工具 {tool_name} 属于人工确认专属或高危禁令操作，AI 不允许直接执行")
    tool = TOOLS.get(tool_name)
    if tool is None:
        raise ValueError(f"工具 {tool_name} 不在白名单内，已拦截")
    if not is_tool_allowed_for_role(tool_name, actor_role):
        allowed = TOOL_META.get(tool_name, ("", "", ()))[2]
        raise PermissionError(f"当前角色「{actor_role}」无权调用工具 {tool_name}（需：{'/'.join(allowed)}）")
    coerced, err_env = _validate_and_coerce_args(conn, tool, args or {})
    if err_env is not None:
        return err_env
    return tool.handler(conn, coerced)
