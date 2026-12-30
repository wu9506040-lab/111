"""Fast-path helpers for sandbox evaluation and batch downtime insertion (Wave 24 modularization)."""

from __future__ import annotations

import sqlite3
from typing import Any


def create_downtime_events_batch(
    conn: sqlite3.Connection,
    payloads: list[dict[str, Any]],
) -> int:
    """批量写入停机事件（如限电群停多产线），仅失效一次排程缓存。"""
    from backend.app.db import migrations
    from backend.app.db.cache import bump_write_version
    from backend.app.db.repositories.aps_schedule_repo import invalidate_active_schedule

    if not payloads:
        return 0
    migrations.ensure_v4_schema_columns(conn)
    for dp in payloads:
        conn.execute(
            """
            INSERT INTO downtime_events
            (line_code, down_type, start_date, end_date, impact_h, reason, event_category, source, confirm_stage, degraded_speed_pct)
            VALUES (?,?,?,?,?,?,?,?,?,?)
            """,
            (
                str(dp["line_code"]),
                str(dp.get("down_type") or "公用工程/限电群停"),
                str(dp["start_date"]),
                str(dp.get("end_date") or dp["start_date"]),
                float(dp.get("impact_h") or 4.0),
                str(dp.get("reason") or ""),
                str(dp.get("event_category") or "BD"),
                str(dp.get("source") or "sandbox_basket"),
                str(dp.get("confirm_stage") or "T1_CONFIRMED"),
                int(dp.get("degraded_speed_pct") or 100),
            ),
        )
    invalidate_active_schedule(conn, reason="sandbox_fastpath.py:batch_create")
    bump_write_version(conn)
    return len(payloads)


def build_lightweight_demand_board(
    conn: Any,
    factory: str,
    aps_ov: dict[str, Any],
) -> dict[str, Any]:
    """当沙箱内无需求变更操作时，跳过 10s 共识看板重算，直接返回轻量汇总。"""
    ap_tmp = aps_ov["active_plan"]
    sched_sum = sum(float(it.get("plan_qty") or 0.0) for it in (ap_tmp.get("items") or []))
    fac_sql = " AND s.factory_code = ?" if (factory and factory != "all") else ""
    fac_params: tuple[Any, ...] = (factory,) if (factory and factory != "all") else ()
    row_d = conn.execute(
        f"""
        SELECT COALESCE(SUM(fb.baseline_qty), 0) AS total_d
        FROM forecast_baseline fb
        JOIN skus s ON s.sku_id = fb.sku_id
        WHERE fb.version = (SELECT active_version FROM enterprise_config WHERE id = 1)
          AND fb.week_start IN (
              SELECT DISTINCT week_start FROM forecast_baseline
              WHERE version = (SELECT active_version FROM enterprise_config WHERE id = 1)
              ORDER BY week_start LIMIT 8
          ){fac_sql}
        """,
        fac_params,
    ).fetchone()
    tot_d = float(row_d["total_d"] or 0.0) if row_d else 0.0
    return {
        "reconciliation_summary": {
            "total_consensus_qty": round(tot_d, 1),
            "total_aps_scheduled_qty": round(sched_sum, 1),
            "total_supply_gap": round(sched_sum - tot_d, 1),
            "fulfillment_rate_pct": round((sched_sum / tot_d * 100.0) if tot_d > 0 else 100.0, 1),
        }
    }


def has_demand_op(ops_iterable: list[dict[str, Any]]) -> bool:
    return any(
        str(op.get("op_type") or "").startswith("demand_")
        or str(op.get("op_type") or "") == "aps_sync_scenario_demand"
        for op in ops_iterable
    )


def describe_basket_factor_effect(
    conn: Any,
    *,
    ft: str,
    params: dict[str, Any],
    cats: list[str],
    direct_delta: float,
    gm_before: float | None,
    dt_count: int,
    avg_gm_fn: Any,
    default_line_fn: Any,
) -> tuple[str, dict[str, Any]]:
    """计算单个篮子因子的归因文案与附加字段。"""
    if ft == "cost":
        gm_after = avg_gm_fn(conn, cats)
        gm_delta = round((gm_after - (gm_before or 0.0)) * 100.0, 2)
        shock = float(params.get("cost_shock_pct") or 0.0)
        return f"受影响品类平均毛利率 {gm_delta:+.2f} 个百分点（原料成本 {shock:+.1f}% 情景）", {"gross_margin_delta_pt": gm_delta}
    if ft == "capacity":
        line = str(params.get("line_code") or default_line_fn(conn))
        hours = float(params.get("hours") or 4.0)
        return f"{line} 停机 {hours:g} 小时，占用可用产能并影响工单准时率", {"line_code": line, "hours": hours}
    if ft == "utility_outage":
        hours = float(params.get("hours") or 4.0)
        n_lines = dt_count or len(params.get("lines") or []) or 1
        return f"公用工程/限电群停：{n_lines} 条产线各停机 {hours:g} 小时（合计 -{n_lines * hours:g}h 有效产能）", {"hours": hours, "affected_lines": n_lines}
    if ft == "warehouse_env_limit":
        hours = float(params.get("hours") or 4.0)
        n_lines = dt_count or 1
        return f"仓容/环保限产：{n_lines} 条产线降速或停机 {hours:g} 小时", {"hours": hours, "affected_lines": n_lines}
    if ft == "supply":
        mid = str(params.get("material_id") or "M-003")
        days = int(params.get("delay_days") or 2)
        return f"{mid} 到货延迟 {days} 天，影响相关工单齐套与在制排程", {"material_id": mid, "delay_days": days}
    pct = float(params.get("pct") or 0.0)
    return f"需求直接变化 {direct_delta:+,.0f} 箱（篮子参数 {pct:+.1f}%，{'/'.join(cats) if 'all' not in cats else '全品类'}）", {"pct": pct}

