"""C4: 老板专属纯沙箱经营沙盘推演（SQLite SAVEPOINT 强制回滚，100% 不污染线上任何真实数据）。"""

from __future__ import annotations

import sqlite3
from typing import Any

from backend.app.db.connection import now_iso
from backend.app.db.repositories import master_repo
from backend.app.services import aps, sop


def get_sandbox_meta(conn: sqlite3.Connection, *, factory: str = "all") -> dict[str, Any]:
    """返回当前工厂动态的产线（含实时负荷）、品类与企业信息，让经营沙盘 100% 行业无关、零硬编码。"""
    ent = conn.execute("SELECT enterprise_name, industry_tpl FROM enterprise_config WHERE id = 1").fetchone()
    aps_ov = aps.get_aps_overview(conn, factory=factory)
    lines = []
    for ls in aps_ov["active_plan"]["line_summary"]:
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
        "lines": lines,
        "categories": categories,
        "bottleneck_line_code": bottleneck_line["line_code"] if bottleneck_line else "",
        "bottleneck_line_name": bottleneck_line["line_name"] if bottleneck_line else "",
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
) -> dict[str, Any]:
    """在数据库事务 SAVEPOINT 沙箱内真实联动 S&OP + 采购 + APS 14 天排程，算完强制回滚。"""
    growth = max(-40.0, min(80.0, float(demand_growth_pct)))
    outsource = max(0.0, min(50.0, float(outsource_ratio_pct)))
    drop_n = max(0, min(5, int(drop_tail_skus)))
    shift_lines = [str(x).strip().upper() for x in (extra_shift_lines or []) if str(x).strip()]
    eff_month = focus_month or master_repo.get_default_focus_month(conn)

    # 1. 记录现状基线指标
    base_sop = sop.get_sop_overview(conn, factory=factory, focus_month=eff_month)
    base_proc = sop.generate_procurement_requisitions(conn, factory=factory)
    base_aps = aps.solve_with_operators(conn, operator_config={}, factory=factory, horizon_days=14, plan_id="沙盘基线")

    sp_name = "sp_exec_sandbox"
    conn.execute(f"SAVEPOINT {sp_name}")
    try:
        # 2. 在沙箱中应用战略假设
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
                    WHERE sku_id IN (SELECT sku_id FROM skus WHERE category = ?)
                    """,
                    (mult, mult, target_category),
                )
            else:
                conn.execute("UPDATE forecast_baseline SET baseline_qty = ROUND(baseline_qty * ?, 1)", (mult,))
                conn.execute("UPDATE work_orders SET plan_qty = ROUND(plan_qty * ?, 1), plan_hours = ROUND(plan_hours * ?, 2)", (mult, mult))

        extra_shift_cost = 0.0
        for lc in shift_lines:
            # 每条产线增开夜班：日工时 +4h，周可用工时 +24h，按 ¥8,500/周核算班组增量成本
            conn.execute(
                "UPDATE production_lines SET hours_per_day = hours_per_day + 4.0, weekly_hours = weekly_hours + 24.0 WHERE line_code = ?",
                (lc,),
            )
            conn.execute(
                "UPDATE line_weekly_calendar SET hours_per_day = hours_per_day + 4.0, available_hours = available_hours + 24.0, effective_cap = ROUND((available_hours + 24.0) * net_rate, 1) WHERE line_code = ?",
                (lc,),
            )
            extra_shift_cost += 8500.0

        dropped_sku_ids: list[str] = []
        dropped_sku_names: list[str] = []
        if drop_n > 0:
            tail_rows = conn.execute(
                """
                SELECT fb.sku_id, MAX(fb.sku_name) AS sku_name, SUM(fb.baseline_qty) tot
                FROM forecast_baseline fb
                JOIN skus s ON s.sku_id = fb.sku_id
                WHERE s.status != '停产'
                GROUP BY fb.sku_id
                ORDER BY tot ASC
                LIMIT ?
                """,
                (drop_n,),
            ).fetchall()
            dropped_sku_ids = [str(r["sku_id"]) for r in tail_rows]
            dropped_sku_names = [str(r["sku_name"] or r["sku_id"]) for r in tail_rows]
            for sid in dropped_sku_ids:
                conn.execute("UPDATE forecast_baseline SET baseline_qty = 0 WHERE sku_id = ?", (sid,))
                conn.execute("DELETE FROM work_orders WHERE sku_id = ? AND is_frozen = 0", (sid,))

        cost_params = aps.load_planning_cost_params(conn)
        sub_unit_cost = float(cost_params.get("subcontract_cost_per_unit", 40.0))
        outsource_cost = 0.0
        if outsource > 0:
            # 动态选取当前最高负荷产线执行外协减负（彻底行业无关），按企业配置外协单件成本核算
            target_out_lines = master_repo.get_bottleneck_or_outsource_lines(conn, factory=factory, limit=1)
            placeholders = ",".join("?" for _ in target_out_lines)
            gift_wos = conn.execute(
                f"SELECT mo_id, plan_qty, plan_hours FROM work_orders WHERE line_code IN ({placeholders}) AND is_frozen = 0",
                tuple(target_out_lines),
            ).fetchall()
            for gw in gift_wos:
                out_qty = float(gw["plan_qty"]) * (outsource / 100.0)
                keep_ratio = 1.0 - outsource / 100.0
                conn.execute(
                    "UPDATE work_orders SET plan_qty = ROUND(plan_qty * ?, 1), plan_hours = ROUND(plan_hours * ?, 2) WHERE mo_id = ?",
                    (keep_ratio, keep_ratio, gw["mo_id"]),
                )
                outsource_cost += out_qty * sub_unit_cost

        # 3. 沙箱全链路重算
        sim_sop = sop.get_sop_overview(conn, factory=factory, focus_month=eff_month)
        sim_proc = sop.generate_procurement_requisitions(conn, factory=factory)
        sim_aps = aps.solve_with_operators(conn, operator_config={}, factory=factory, horizon_days=14, plan_id="沙盘推演版")
    finally:
        # 强制回滚沙箱，确保零污染
        conn.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
        conn.execute(f"RELEASE SAVEPOINT {sp_name}")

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
        advice += f" 仍有 {sim_aps['overflow_jobs']} 张工单排不下，建议增开高负荷产线夜班或提高柔性外协比例。"
    elif total_extra_cost <= 20000 and sim_aps["otd_pct"] >= 88:
        advice += " 该组合在交付与成本之间较均衡，具备落地参考价值。"

    return {
        "simulated_at": now_iso(),
        "sandbox_isolated": True,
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
            "title": "老板经营沙盘推演：现状 vs 沙盘核心指标对比",
            "xKey": "metric",
            "unit": "",
            "series": [
                {"key": "before", "name": "当前现状", "color": "#94a3b8"},
                {"key": "after", "name": "沙盘假设", "color": "#2563eb"},
            ],
            "data": [
                {"metric": "排程准时率(%)", "before": base_aps["otd_pct"], "after": sim_aps["otd_pct"]},
                {"metric": "产线负荷(%)", "before": base_aps["load_pct"], "after": sim_aps["load_pct"]},
                {"metric": "紧急催料项", "before": base_proc["urgent_count"], "after": sim_proc["urgent_count"]},
            ],
        },
        "whitebox_evidence": [
            "运行在 SQLite SAVEPOINT 独立事务沙箱内，推演结束已强制 ROLLBACK，线上数据零改动",
            advice,
        ],
    }
