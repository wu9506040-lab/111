"""经营推演分支引擎：支持零污染沙箱推演（SAVEPOINT 强制回滚）与满意后一键应用回主线（自动留快照可撤销）。"""

from __future__ import annotations

import sqlite3
from typing import Any

from backend.app.db.connection import append_audit, now_iso
from backend.app.db.repositories import master_repo
from backend.app.services import aps, snapshots, sop


def get_sandbox_meta(conn: sqlite3.Connection, *, factory: str = "all") -> dict[str, Any]:
    """返回当前工厂动态的产线（含实时负荷）、品类、基线快照与企业成本参数，100% 行业无关、零硬编码。"""
    ent = conn.execute("SELECT enterprise_name, industry_tpl FROM enterprise_config WHERE id = 1").fetchone()
    eff_month = master_repo.get_default_focus_month(conn)
    aps_ov = aps.get_aps_overview(conn, factory=factory)
    sop_ov = sop.get_sop_overview(conn, factory=factory, focus_month=eff_month)
    proc_ov = sop.generate_procurement_requisitions(conn, factory=factory)
    cost_params = aps.load_planning_cost_params(conn)

    active_aps = aps_ov["active_plan"]
    lines = []
    for ls in active_aps["line_summary"]:
        lines.append({
            "line_code": ls["line_code"],
            "line_name": ls["line_name"],
            "category": ls["category"],
            "load_pct": ls["load_pct"],
            "scheduled_hours": ls["scheduled_hours"],
            "available_hours": ls["available_hours"],
        })
    lines.sort(key=lambda x: -float(x["load_pct"]))
    cat_rows = conn.execute(
        "SELECT DISTINCT category FROM skus WHERE status != '停产' AND (? = 'all' OR factory_code = ?) ORDER BY category",
        (factory or "all", factory or "all"),
    ).fetchall()
    categories = [str(r["category"]) for r in cat_rows if r["category"]]
    bottleneck_line = lines[0] if lines else None
    return {
        "enterprise_name": str(ent["enterprise_name"]) if ent else "制造企业",
        "industry_tpl": str(ent["industry_tpl"]) if ent else "通用制造",
        "focus_month": eff_month,
        "lines": lines,
        "categories": categories,
        "bottleneck_line_code": bottleneck_line["line_code"] if bottleneck_line else "",
        "bottleneck_line_name": bottleneck_line["line_name"] if bottleneck_line else "",
        "baseline_snapshot": {
            "focus_month": eff_month,
            "focus_demand": sop_ov["kpis"]["focus_demand"],
            "focus_gap": sop_ov["kpis"]["focus_gap"],
            "otd_pct": active_aps["otd_pct"],
            "load_pct": active_aps["load_pct"],
            "overflow_jobs": active_aps["overflow_jobs"],
            "shortage_jobs": active_aps["shortage_jobs"],
            "urgent_proc_count": proc_ov["urgent_count"],
        },
        "cost_params": {
            "overtime_cost_per_hour": cost_params["overtime_cost_per_hour"],
            "subcontract_cost_per_unit": cost_params["subcontract_cost_per_unit"],
            "extra_shift_hours_per_day": cost_params["extra_shift_hours_per_day"],
            "extra_shift_weekly_cost": cost_params["extra_shift_weekly_cost"],
        },
    }


def _apply_sandbox_mutations(
    conn: sqlite3.Connection,
    *,
    growth: float,
    target_category: str,
    shift_lines: list[str],
    drop_n: int,
    outsource: float,
    factory: str,
) -> dict[str, Any]:
    """应用推演假设到当前事务，返回增量成本与变更明细（供沙箱试算与应用回主线复用）。"""
    cost_params = aps.load_planning_cost_params(conn)
    extra_shift_h = float(cost_params.get("extra_shift_hours_per_day", 4.0))
    extra_shift_wk_cost = float(cost_params.get("extra_shift_weekly_cost", 8500.0))
    sub_unit_cost = float(cost_params.get("subcontract_cost_per_unit", 40.0))

    if abs(growth) > 1e-3:
        mult = 1.0 + growth / 100.0
        if target_category and target_category != "all":
            conn.execute(
                "UPDATE forecast_baseline SET baseline_qty = ROUND(baseline_qty * ?, 1) WHERE category = ?",
                (mult, target_category),
            )
            conn.execute(
                """
                UPDATE work_orders
                SET plan_qty = ROUND(plan_qty * ?, 1), plan_hours = ROUND(plan_hours * ?, 2)
                WHERE is_frozen = 0 AND sku_id IN (SELECT sku_id FROM skus WHERE category = ?)
                """,
                (mult, mult, target_category),
            )
        else:
            conn.execute("UPDATE forecast_baseline SET baseline_qty = ROUND(baseline_qty * ?, 1)", (mult,))
            conn.execute(
                "UPDATE work_orders SET plan_qty = ROUND(plan_qty * ?, 1), plan_hours = ROUND(plan_hours * ?, 2) WHERE is_frozen = 0",
                (mult, mult),
            )

    extra_shift_cost = 0.0
    for lc in shift_lines:
        ln_row = conn.execute(
            "SELECT workdays_per_wk FROM production_lines WHERE line_code = ?",
            (lc,),
        ).fetchone()
        wk_days = max(5.0, float(ln_row["workdays_per_wk"])) if (ln_row and ln_row["workdays_per_wk"]) else 6.0
        wk_add_h = round(extra_shift_h * wk_days, 1)
        conn.execute(
            "UPDATE production_lines SET hours_per_day = hours_per_day + ?, weekly_hours = weekly_hours + ? WHERE line_code = ?",
            (extra_shift_h, wk_add_h, lc),
        )
        conn.execute(
            "UPDATE line_weekly_calendar SET hours_per_day = hours_per_day + ?, available_hours = available_hours + ?, effective_cap = ROUND((available_hours + ?) * net_rate, 1) WHERE line_code = ?",
            (extra_shift_h, wk_add_h, wk_add_h, lc),
        )
        extra_shift_cost += extra_shift_wk_cost

    dropped_sku_ids: list[str] = []
    dropped_sku_names: list[str] = []
    if drop_n > 0:
        tail_rows = conn.execute(
            """
            SELECT fb.sku_id, MAX(fb.sku_name) AS sku_name, SUM(fb.baseline_qty) AS tot
            FROM forecast_baseline fb
            JOIN skus s ON s.sku_id = fb.sku_id
            WHERE s.status != '停产' AND (? = 'all' OR s.factory_code = ?)
            GROUP BY fb.sku_id
            ORDER BY tot ASC
            LIMIT ?
            """,
            (factory or "all", factory or "all", drop_n),
        ).fetchall()
        dropped_sku_ids = [str(r["sku_id"]) for r in tail_rows]
        dropped_sku_names = [str(r["sku_name"] or r["sku_id"]) for r in tail_rows]
        for sid in dropped_sku_ids:
            conn.execute("UPDATE forecast_baseline SET baseline_qty = 0 WHERE sku_id = ?", (sid,))
            conn.execute("DELETE FROM work_orders WHERE sku_id = ? AND is_frozen = 0", (sid,))

    outsource_cost = 0.0
    if outsource > 0:
        target_out_lines = master_repo.get_bottleneck_or_outsource_lines(conn, factory=factory, limit=1)
        if target_out_lines:
            placeholders = ",".join("?" for _ in target_out_lines)
            bn_wos = conn.execute(
                f"SELECT mo_id, plan_qty, plan_hours FROM work_orders WHERE line_code IN ({placeholders}) AND is_frozen = 0",
                tuple(target_out_lines),
            ).fetchall()
            for gw in bn_wos:
                out_qty = float(gw["plan_qty"]) * (outsource / 100.0)
                keep_ratio = 1.0 - outsource / 100.0
                conn.execute(
                    "UPDATE work_orders SET plan_qty = ROUND(plan_qty * ?, 1), plan_hours = ROUND(plan_hours * ?, 2) WHERE mo_id = ?",
                    (keep_ratio, keep_ratio, gw["mo_id"]),
                )
                outsource_cost += out_qty * sub_unit_cost

    return {
        "extra_shift_cost": extra_shift_cost,
        "outsource_cost": outsource_cost,
        "dropped_sku_ids": dropped_sku_ids,
        "dropped_sku_names": dropped_sku_names,
    }


def _build_comparison_payload(
    *,
    eff_month: str,
    growth: float,
    target_category: str,
    shift_lines: list[str],
    drop_n: int,
    outsource: float,
    mut: dict[str, Any],
    base_sop: dict[str, Any],
    sim_sop: dict[str, Any],
    base_proc: dict[str, Any],
    sim_proc: dict[str, Any],
    base_aps: dict[str, Any],
    sim_aps: dict[str, Any],
    sandbox_isolated: bool,
) -> dict[str, Any]:
    extra_shift_cost = float(mut["extra_shift_cost"])
    outsource_cost = float(mut["outsource_cost"])
    dropped_sku_ids = mut["dropped_sku_ids"]
    dropped_sku_names = mut["dropped_sku_names"]

    total_extra_cost = round(
        (sim_aps["overtime_cost"] - base_aps["overtime_cost"]) + extra_shift_cost + outsource_cost,
        0,
    )
    otd_delta = round(sim_aps["otd_pct"] - base_aps["otd_pct"], 1)
    gap_delta = round(sim_sop["kpis"]["focus_gap"] - base_sop["kpis"]["focus_gap"], 0)
    shortage_delta = int(sim_proc["urgent_count"]) - int(base_proc["urgent_count"])

    base_line_map = {ls["line_code"]: ls for ls in base_aps["line_summary"]}
    line_comparison = []
    for ls in sim_aps["line_summary"]:
        b = base_line_map.get(ls["line_code"], {})
        line_comparison.append({
            "line_code": ls["line_code"],
            "line_name": ls["line_name"],
            "load_before": float(b.get("load_pct", 0.0)),
            "load_after": float(ls["load_pct"]),
        })

    advice = (
        f"{eff_month} 产销差额变动 {gap_delta:+,.0f} 件，"
        f"订单准时率 {base_aps['otd_pct']}% → {sim_aps['otd_pct']}%（{otd_delta:+.1f}%），"
        f"综合增量成本约 ¥{total_extra_cost:+,.0f}，紧急催料项变动 {shortage_delta:+d} 项。"
    )
    if dropped_sku_names:
        advice += f" 已模拟精简低周转商品：{'、'.join(dropped_sku_names)}。"
    if sim_aps["overflow_jobs"] > 0:
        advice += f" 仍有 {sim_aps['overflow_jobs']} 张工单排不下，可继续增开高负荷产线夜班或提高柔性外协比例。"
    elif total_extra_cost <= 20000 and sim_aps["otd_pct"] >= 88:
        advice += " 该组合在交付与成本之间较均衡，具备落地参考价值。"

    return {
        "simulated_at": now_iso(),
        "focus_month": eff_month,
        "sandbox_isolated": sandbox_isolated,
        "assumptions": {
            "demand_growth_pct": growth,
            "target_category": target_category,
            "extra_shift_lines": shift_lines,
            "drop_tail_skus": drop_n,
            "dropped_sku_ids": dropped_sku_ids,
            "dropped_sku_names": dropped_sku_names,
            "outsource_ratio_pct": outsource,
        },
        "comparison": {
            "focus_demand_before": base_sop["kpis"]["focus_demand"],
            "focus_demand_after": sim_sop["kpis"]["focus_demand"],
            "focus_gap_before": base_sop["kpis"]["focus_gap"],
            "focus_gap_after": sim_sop["kpis"]["focus_gap"],
            "otd_before": base_aps["otd_pct"],
            "otd_after": sim_aps["otd_pct"],
            "load_before": base_aps["load_pct"],
            "load_after": sim_aps["load_pct"],
            "overflow_before": base_aps["overflow_jobs"],
            "overflow_after": sim_aps["overflow_jobs"],
            "urgent_proc_before": base_proc["urgent_count"],
            "urgent_proc_after": sim_proc["urgent_count"],
            "extra_cost_total": total_extra_cost,
            "cost_breakdown": {
                "overtime_delta": round(sim_aps["overtime_cost"] - base_aps["overtime_cost"], 0),
                "extra_shift_cost": round(extra_shift_cost, 0),
                "outsource_cost": round(outsource_cost, 0),
            },
        },
        "line_comparison": line_comparison,
        "strategic_advice": advice,
        "chart_spec": {
            "type": "bar",
            "title": "经营推演对比：当前现状 vs 推演结果",
            "xKey": "metric",
            "unit": "",
            "series": [
                {"key": "before", "name": "当前现状", "color": "#94a3b8"},
                {"key": "after", "name": "推演结果", "color": "#2563eb"},
            ],
            "data": [
                {"metric": "排程准时率(%)", "before": base_aps["otd_pct"], "after": sim_aps["otd_pct"]},
                {"metric": "产线负荷(%)", "before": base_aps["load_pct"], "after": sim_aps["load_pct"]},
                {"metric": "紧急催料项", "before": base_proc["urgent_count"], "after": sim_proc["urgent_count"]},
            ],
        },
        "whitebox_evidence": [
            "基于当前主线真实订单、产线日历与物料库存同步试算，推演过程独立隔离，不会改动线上计划"
            if sandbox_isolated
            else "已将推演组合安全应用至正式主线计划，并同步生成可一键撤销的回滚快照",
            advice,
        ],
    }


def run_executive_sandbox(
    conn: sqlite3.Connection,
    *,
    demand_growth_pct: float = 0.0,
    target_category: str = "all",
    extra_shift_lines: list[str] | None = None,
    drop_tail_skus: int = 0,
    outsource_ratio_pct: float = 0.0,
    factory: str = "all",
    focus_month: str | None = None,
    horizon_days: int | None = None,
) -> dict[str, Any]:
    """在数据库事务 SAVEPOINT 沙箱内真实联动 S&OP + 采购 + 动态周期 APS 排程，算完强制回滚。"""
    growth = max(-40.0, min(80.0, float(demand_growth_pct)))
    outsource = max(0.0, min(50.0, float(outsource_ratio_pct)))
    drop_n = max(0, min(5, int(drop_tail_skus)))
    shift_lines = [str(x).strip().upper() for x in (extra_shift_lines or []) if str(x).strip()]
    eff_month = focus_month or master_repo.get_default_focus_month(conn)

    aps_ov = aps.get_aps_overview(conn, factory=factory)
    eff_horizon = max(3, min(90, int(horizon_days or aps_ov["active_plan"].get("horizon_days") or 7)))
    base_sop = sop.get_sop_overview(conn, factory=factory, focus_month=eff_month)
    base_proc = sop.generate_procurement_requisitions(conn, factory=factory)
    base_aps = aps.solve_with_operators(conn, operator_config={}, factory=factory, horizon_days=eff_horizon, plan_id="沙盘基线")

    sp_name = "sp_exec_sandbox"
    conn.execute(f"SAVEPOINT {sp_name}")
    try:
        mut = _apply_sandbox_mutations(
            conn,
            growth=growth,
            target_category=target_category,
            shift_lines=shift_lines,
            drop_n=drop_n,
            outsource=outsource,
            factory=factory,
        )
        sim_sop = sop.get_sop_overview(conn, factory=factory, focus_month=eff_month)
        sim_proc = sop.generate_procurement_requisitions(conn, factory=factory)
        sim_aps = aps.solve_with_operators(conn, operator_config={}, factory=factory, horizon_days=eff_horizon, plan_id="沙盘推演版")
    finally:
        conn.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
        conn.execute(f"RELEASE SAVEPOINT {sp_name}")

    return _build_comparison_payload(
        eff_month=eff_month,
        growth=growth,
        target_category=target_category,
        shift_lines=shift_lines,
        drop_n=drop_n,
        outsource=outsource,
        mut=mut,
        base_sop=base_sop,
        sim_sop=sim_sop,
        base_proc=base_proc,
        sim_proc=sim_proc,
        base_aps=base_aps,
        sim_aps=sim_aps,
        sandbox_isolated=True,
    )


def apply_sandbox_to_mainline(
    conn: sqlite3.Connection,
    *,
    demand_growth_pct: float = 0.0,
    target_category: str = "all",
    extra_shift_lines: list[str] | None = None,
    drop_tail_skus: int = 0,
    outsource_ratio_pct: float = 0.0,
    factory: str = "all",
    focus_month: str | None = None,
    horizon_days: int | None = None,
    actor: str = "管理层",
) -> dict[str, Any]:
    """将推演分支的满意组合安全合回正式主线计划（落盘前强制生成 plan_bundle 快照，支持随时一键撤销）。"""
    growth = max(-40.0, min(80.0, float(demand_growth_pct)))
    outsource = max(0.0, min(50.0, float(outsource_ratio_pct)))
    drop_n = max(0, min(5, int(drop_tail_skus)))
    shift_lines = [str(x).strip().upper() for x in (extra_shift_lines or []) if str(x).strip()]
    eff_month = focus_month or master_repo.get_default_focus_month(conn)

    aps_ov = aps.get_aps_overview(conn, factory=factory)
    eff_horizon = max(3, min(90, int(horizon_days or aps_ov["active_plan"].get("horizon_days") or 7)))
    base_sop = sop.get_sop_overview(conn, factory=factory, focus_month=eff_month)
    base_proc = sop.generate_procurement_requisitions(conn, factory=factory)
    base_aps = aps.solve_with_operators(conn, operator_config={}, factory=factory, horizon_days=eff_horizon, plan_id="主线变更前")

    snap_id = snapshots.create_snapshot(
        conn,
        domain="plan_bundle",
        action_label="应用经营推演方案至正式主线",
        target_ref=f"需求{growth:+.0f}% / 夜班{len(shift_lines)}线 / 外协{outsource:.0f}%",
        actor=actor,
    )

    mut = _apply_sandbox_mutations(
        conn,
        growth=growth,
        target_category=target_category,
        shift_lines=shift_lines,
        drop_n=drop_n,
        outsource=outsource,
        factory=factory,
    )
    sim_sop = sop.get_sop_overview(conn, factory=factory, focus_month=eff_month)
    sim_proc = sop.generate_procurement_requisitions(conn, factory=factory)
    sim_aps = aps.solve_with_operators(
        conn,
        operator_config={},
        factory=factory,
        horizon_days=eff_horizon,
        plan_id="推演采纳版",
        strategy="推演方案采纳生效",
    )
    aps.persist_active_aps_schedule(
        conn,
        plan_data=sim_aps,
        source_draft_id=f"SANDBOX-{snap_id}",
        actor=actor,
    )
    append_audit(
        conn,
        actor=actor,
        action_type="应用推演方案至正式主线",
        target_obj=snap_id,
        before_val=f"准时率 {base_aps['otd_pct']}% / 缺口 {base_sop['kpis']['focus_gap']:,.0f}",
        after_val=f"准时率 {sim_aps['otd_pct']}% / 缺口 {sim_sop['kpis']['focus_gap']:,.0f}",
        approval_status="已生效",
        notes=f"自动生成回滚快照 {snap_id}",
    )

    payload = _build_comparison_payload(
        eff_month=eff_month,
        growth=growth,
        target_category=target_category,
        shift_lines=shift_lines,
        drop_n=drop_n,
        outsource=outsource,
        mut=mut,
        base_sop=base_sop,
        sim_sop=sim_sop,
        base_proc=base_proc,
        sim_proc=sim_proc,
        base_aps=base_aps,
        sim_aps=sim_aps,
        sandbox_isolated=False,
    )
    payload["snapshot_id"] = snap_id
    payload["rollback_hint"] = "已自动保存变更前快照，不满意可随时一键撤销回滚。"
    return payload
