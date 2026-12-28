"""多 SKU 批量临时促销测算与落盘子模块（从 consensus.py 抽离）。"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from typing import Any, Callable

from backend.app.db.repositories import demand_forecast_repo
from backend.app.services import forecasting


def simulate_promo_batch(
    conn: sqlite3.Connection,
    *,
    version: str | None = None,
    factory: str = "all",
    sku_ids: list[str],
    weeks: list[str] | None = None,
    lift_pct: float = 20.0,
    extra_qty_per_sku: float = 0.0,
    discount_rate: float = 0.92,
    promo_cost_yuan: float = 15000.0,
    future_weeks_fn: Callable[..., list[str]],
) -> dict[str, Any]:
    """多 SKU 批量临时促销测算（只读）：实时联动毛利、营收、各 SKU 库存水位 DOS 及安全库存预警。"""
    ver = forecasting._resolve_version(conn, version)
    clean_skus = [s.strip() for s in sku_ids if s.strip()]
    if not clean_skus:
        raise ValueError("请至少勾选 1 个参与促销的 SKU")
    disc = max(0.5, min(1.0, float(discount_rate)))
    lift = max(-50.0, min(200.0, float(lift_pct)))
    extra_q = max(0.0, float(extra_qty_per_sku))
    p_cost = max(0.0, float(promo_cost_yuan))

    weekly = forecasting.get_three_layer_weekly_rows(conn, version=ver, factory=factory)
    target_weeks = list(weeks) if weeks else future_weeks_fn(weekly, 2, conn=conn)
    wk_set = set(target_weeks)

    sku_meta = {
        str(r["sku_id"]): dict(r)
        for r in conn.execute("SELECT sku_id, sku_name, category, main_line, unit_price, unit_cost FROM skus").fetchall()
    }
    wh_inv: dict[str, dict[str, float]] = defaultdict(lambda: {"on_hand": 0.0, "safety_stock": 0.0, "avg_wk": 0.0})
    for r in conn.execute(
        "SELECT sku_id, SUM(on_hand) AS oh, SUM(safety_stock) AS ss, SUM(avg_wk_demand) AS aw FROM warehouse_sku_stock GROUP BY sku_id"
    ).fetchall():
        wh_inv[str(r["sku_id"])] = {
            "on_hand": float(r["oh"] or 0.0),
            "safety_stock": float(r["ss"] or 0.0),
            "avg_wk": float(r["aw"] or 0.0),
        }
    if not wh_inv:
        for r in conn.execute("SELECT sku_id, on_hand, safety_stock, avg_wk_demand FROM finished_goods_inventory").fetchall():
            wh_inv[str(r["sku_id"])] = {
                "on_hand": float(r["on_hand"] or 0.0),
                "safety_stock": float(r["safety_stock"] or 0.0),
                "avg_wk": float(r["avg_wk_demand"] or 0.0),
            }

    base_by_sku: dict[str, float] = defaultdict(float)
    for r in weekly:
        if str(r["sku_id"]) in clean_skus and str(r["week_start"]) in wk_set:
            base_by_sku[str(r["sku_id"])] += float(r.get("current_qty") or 0.0)

    sku_impacts: list[dict[str, Any]] = []
    tot_base_qty = 0.0
    tot_delta_qty = 0.0
    tot_inc_sales_rev = 0.0
    tot_rev_before = 0.0
    tot_rev_after = 0.0
    tot_gp_before = 0.0
    tot_gp_after = 0.0
    risk_count = 0

    for sid in clean_skus:
        meta = sku_meta.get(sid)
        if not meta:
            continue
        price = float(meta.get("unit_price") or 52.0)
        cost = float(meta.get("unit_cost") or 32.0)
        base_q = round(base_by_sku.get(sid, 0.0), 1)
        delta_q = round(base_q * (lift / 100.0) + extra_q * max(1, len(wk_set)), 1)
        after_q = round(max(0.0, base_q + delta_q), 1)

        inc_sales_rev = round(delta_q * price, 1)
        rev_b = base_q * price
        rev_a = after_q * price * disc
        gp_b = base_q * (price - cost)
        gp_a = after_q * (price * disc - cost)

        inv = wh_inv.get(sid) or {"on_hand": 800.0, "safety_stock": 400.0, "avg_wk": max(100.0, base_q / max(1, len(wk_set)))}
        oh = inv["on_hand"]
        ss = inv["safety_stock"]
        wk_dem_before = max(10.0, inv["avg_wk"] or (base_q / max(1, len(wk_set))))
        wk_dem_after = max(10.0, wk_dem_before + delta_q / max(1, len(wk_set)))
        dos_before = round(oh / (wk_dem_before / 7.0), 1)
        proj_oh_after = round(oh - delta_q, 1)
        dos_after = round(max(0.0, proj_oh_after) / (wk_dem_after / 7.0), 1)
        breaches_ss = proj_oh_after < ss
        if breaches_ss:
            risk_count += 1

        tot_base_qty += base_q
        tot_delta_qty += delta_q
        tot_inc_sales_rev += inc_sales_rev
        tot_rev_before += rev_b
        tot_rev_after += rev_a
        tot_gp_before += gp_b
        tot_gp_after += gp_a
        sku_impacts.append(
            {
                "sku_id": sid,
                "sku_name": str(meta["sku_name"]),
                "category": str(meta["category"]),
                "main_line": str(meta["main_line"]),
                "unit_price": round(price, 2),
                "base_qty": base_q,
                "delta_qty": delta_q,
                "after_qty": after_q,
                "on_hand": round(oh, 0),
                "safety_stock": round(ss, 0),
                "projected_on_hand_after": proj_oh_after,
                "dos_before": dos_before,
                "dos_after": dos_after,
                "breaches_safety_stock": breaches_ss,
                "sales_revenue_delta_yuan": inc_sales_rev,
                "revenue_delta_yuan": round(rev_a - rev_b, 1),
                "gp_delta_yuan": round(gp_a - gp_b, 1),
            }
        )

    net_gp_delta = round((tot_gp_after - tot_gp_before) - p_cost, 1)
    roi = round(tot_inc_sales_rev / p_cost, 2) if p_cost > 0 else 0.0
    return {
        "version": ver,
        "weeks": target_weeks,
        "lift_pct": lift,
        "extra_qty_per_sku": extra_q,
        "discount_rate": disc,
        "promo_cost_yuan": p_cost,
        "summary": {
            "sku_count": len(sku_impacts),
            "base_qty": round(tot_base_qty, 1),
            "incremental_qty": round(tot_delta_qty, 1),
            "after_qty": round(tot_base_qty + tot_delta_qty, 1),
            "incremental_sales_revenue_yuan": round(tot_inc_sales_rev, 1),
            "revenue_delta_yuan": round(tot_rev_after - tot_rev_before, 1),
            "gross_profit_delta_yuan": round(tot_gp_after - tot_gp_before, 1),
            "net_profit_delta_yuan": net_gp_delta,
            "promo_roi": roi,
            "safety_stock_breach_count": risk_count,
        },
        "sku_impacts": sku_impacts,
    }


def apply_promo_batch(
    conn: sqlite3.Connection,
    *,
    version: str | None = None,
    factory: str = "all",
    sku_ids: list[str],
    weeks: list[str] | None = None,
    lift_pct: float = 20.0,
    extra_qty_per_sku: float = 0.0,
    discount_rate: float = 0.92,
    promo_cost_yuan: float = 15000.0,
    promo_name: str = "临时大促活动",
    actor: str = "需求计划员",
    future_weeks_fn: Callable[..., list[str]],
    get_consensus_board_fn: Callable[..., dict[str, Any]],
    sync_all_consensus_rows_fn: Callable[..., None],
) -> dict[str, Any]:
    """将多 SKU 临时促销测算结果正式写入预测共识并生成审计/撤销快照。"""
    from backend.app.db.cache import bump_write_version
    from backend.app.db.connection import append_audit, now_iso
    from backend.app.services import snapshots as snapshot_service

    sim = simulate_promo_batch(
        conn,
        version=version,
        factory=factory,
        sku_ids=sku_ids,
        weeks=weeks,
        lift_pct=lift_pct,
        extra_qty_per_sku=extra_qty_per_sku,
        discount_rate=discount_rate,
        promo_cost_yuan=promo_cost_yuan,
        future_weeks_fn=future_weeks_fn,
    )
    ver = sim["version"]
    wk_set = set(sim["weeks"])
    clean_skus = set(sku_ids)

    snapshot_service.create_snapshot(
        conn,
        domain="plan_bundle",
        action_label=f"应用多SKU促销：{promo_name} ({len(clean_skus)} SKU)",
        target_ref=",".join(sorted(clean_skus)[:4]),
        actor=actor,
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sku_consensus_overrides (
            version TEXT NOT NULL,
            week_start TEXT NOT NULL,
            sku_id TEXT NOT NULL,
            override_qty REAL NOT NULL DEFAULT 0.0,
            note TEXT NOT NULL DEFAULT '',
            updated_by TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (version, week_start, sku_id)
        )
        """
    )

    weekly = forecasting.get_three_layer_weekly_rows(conn, version=ver, factory=factory)
    now = now_iso()[:10]
    for r in weekly:
        sid = str(r["sku_id"])
        ws = str(r["week_start"])
        if sid not in clean_skus or ws not in wk_set:
            continue
        old_q = float(r.get("current_qty") or 0.0)
        new_q = max(0.0, round(old_q * (1.0 + sim["lift_pct"] / 100.0) + sim["extra_qty_per_sku"], 1))
        demand_forecast_repo.upsert_sku_consensus_override(
            conn, version=ver, week_start=ws, sku_id=sid,
            override_qty=new_q, note=f"{promo_name} (+{sim['lift_pct']}%)", updated_by=actor, updated_at=now,
        )
    # 同步刷新已有集团 ALL 汇总行（由 consensus.py 单写者完成，禁止 DELETE 静默抹除集团共识）
    board_sync = get_consensus_board_fn(conn, version=ver, horizon_weeks=12)
    sync_all_consensus_rows_fn(conn, ver=ver, wk_set=wk_set, board_sync=board_sync, actor=actor, now=now)

    append_audit(
        conn,
        actor=actor,
        action_type="多SKU临时促销落盘",
        target_obj=f"{promo_name} ({len(clean_skus)} SKU)",
        before_val=f"原预测 {sim['summary']['base_qty']:,.0f} 箱",
        after_val=f"增量 +{sim['summary']['incremental_qty']:,.0f} 箱 · 增量销售金额 {sim['summary']['incremental_sales_revenue_yuan']:+,.0f} 元",
        approval_status="已生效",
        notes=f"折扣 {sim['discount_rate']} · 活动费 {sim['promo_cost_yuan']:,.0f} 元",
    )
    bump_write_version(conn)
    return {
        **sim,
        "applied": True,
        "board": get_consensus_board_fn(conn, version=ver, factory=factory, horizon_weeks=8),
    }
