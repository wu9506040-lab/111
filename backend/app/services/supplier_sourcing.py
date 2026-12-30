"""供应商双源分单（Dual Sourcing）与采购寻源优化器（纯真实主数据驱动）。

反伪造红线：
- 严禁凭空编造「备选二供」、假产能上限（×0.82）、假阶梯折扣（-5%/-9%）或假应急溢价（+6%）。
- 仅当 material_alternates 中存在真实替代料/二供记录时，才输出备选方案并按真实 unit_cost 差额核算。
- 无二供主数据时诚实标记「单源基准价（未配置二供主数据）」，节省金额严格为 0.0。
"""

from __future__ import annotations

import logging
import sqlite3
from collections import defaultdict
from typing import Any

from backend.app.services import mrp_engine

_LOG = logging.getLogger(__name__)


def _load_real_alternates(conn: sqlite3.Connection) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = defaultdict(list)
    try:
        rows = conn.execute(
            """
            SELECT ma.material_id, ma.alt_material_id, ma.alt_material_name,
                   COALESCE(ma.conversion_ratio, 1.0) AS conversion_ratio,
                   COALESCE(ma.priority, 1) AS priority,
                   COALESCE(mi.supplier, '') AS supplier,
                   COALESCE(mi.unit_cost, 0.0) AS unit_cost,
                   COALESCE(mi.lead_time_days, 0) AS lead_time_days,
                   COALESCE(mi.on_hand, 0.0) AS on_hand
            FROM material_alternates ma
            LEFT JOIN material_inventory mi ON mi.material_id = ma.alt_material_id
            ORDER BY ma.material_id, ma.priority, ma.alt_material_id
            """
        ).fetchall()
        for r in rows:
            out[str(r["material_id"])].append(dict(r))
    except sqlite3.OperationalError as exc:
        _LOG.debug("material_alternates query skipped in supplier_sourcing: %s", exc)
    return out


def optimize_dual_sourcing_mrp(
    conn: sqlite3.Connection,
    *,
    factory: str = "all",
    horizon_days: int = 30,
) -> dict[str, Any]:
    """基于分波 MRP 与真实 material_alternates 主数据输出采购寻源方案（零虚构折扣/二供）。"""
    fac = (factory or "all").strip() or "all"
    eff_horizon = max(28, min(90, int(horizon_days or 30)))
    mrp = mrp_engine.compute_time_phased_mrp(conn, factory=fac, horizon_days=eff_horizon)
    need_items = [
        x for x in (mrp.get("items") or [])
        if float(x.get("first_wave_qty") or x.get("suggested_order_qty") or 0.0) > 0.0
    ]

    if not need_items:
        return {
            "is_blank": True,
            "factory": fac,
            "horizon_days": eff_horizon,
            "summary": {
                "evaluated_materials": 0,
                "dual_sourced_count": 0,
                "price_break_count": 0,
                "base_wave_spend_yuan": 0.0,
                "optimized_wave_spend_yuan": 0.0,
                "net_procurement_saving_yuan": 0.0,
                "price_break_savings_yuan": 0.0,
                "dual_source_premium_yuan": 0.0,
                "capacity_overflow_mitigated_qty": 0.0,
            },
            "items": [],
        }

    real_alts = _load_real_alternates(conn)
    results: list[dict[str, Any]] = []
    dual_cnt = 0
    tot_base_spend = 0.0
    tot_opt_spend = 0.0
    tot_ds_prem = 0.0

    for it in need_items:
        mid = str(it["material_id"])
        mname = str(it.get("material_name") or mid)
        unit = str(it.get("unit") or "kg")
        base_cost = max(0.0, float(it.get("unit_cost") or 0.0))
        lead_days = max(1, int(it.get("lead_time_days") or 7))
        prim_sup = str(it.get("supplier") or "未维护供应商")
        wave_qty = float(it.get("first_wave_qty") or it.get("suggested_order_qty") or 0.0)
        base_spend = round(wave_qty * base_cost, 0)

        alts = real_alts.get(mid) or []
        allocations: list[dict[str, Any]] = [
            {
                "supplier": prim_sup,
                "role": "主供",
                "qty": round(wave_qty, 1),
                "unit_cost": round(base_cost, 2),
                "tier_label": "单源基准价（未配置二供主数据）" if not alts else "主供基准价",
                "spend_yuan": base_spend,
                "cap_util_pct": 100.0,
                "lead_time_days": lead_days,
            }
        ]
        dual_sourced = bool(alts)
        ds_premium = 0.0
        opt_spend = base_spend
        if alts:
            alt0 = alts[0]
            alt_cost = float(alt0.get("unit_cost") or base_cost)
            alt_sup = str(alt0.get("supplier") or alt0.get("alt_material_name") or alt0.get("alt_material_id"))
            alt_lt = int(alt0.get("lead_time_days") or lead_days)
            delta = round(alt_cost - base_cost, 2)
            tier_lbl = f"已维护替代料（差价 {delta:+.2f} 元/{unit}）"
            allocations.append(
                {
                    "supplier": alt_sup,
                    "role": "备选替代料",
                    "qty": 0.0,
                    "unit_cost": round(alt_cost, 2),
                    "tier_label": tier_lbl,
                    "spend_yuan": 0.0,
                    "cap_util_pct": 0.0,
                    "lead_time_days": alt_lt,
                }
            )
            dual_cnt += 1

        tot_base_spend += base_spend
        tot_opt_spend += opt_spend
        tot_ds_prem += ds_premium

        results.append(
            {
                "material_id": mid,
                "material_name": mname,
                "unit": unit,
                "first_wave_qty": round(wave_qty, 1),
                "primary_weekly_cap": round(wave_qty, 1),
                "dual_sourced": dual_sourced,
                "price_break_applied": False,
                "tier_label": "已维护真实替代料" if dual_sourced else "单源基准价（未配置二供主数据）",
                "price_break_saving_yuan": 0.0,
                "dual_source_premium_yuan": ds_premium,
                "base_spend_yuan": base_spend,
                "optimized_spend_yuan": opt_spend,
                "allocations": allocations,
            }
        )

    results.sort(key=lambda x: (0 if x["dual_sourced"] else 1, -float(x["base_spend_yuan"])))

    return {
        "is_blank": False,
        "factory": fac,
        "horizon_days": eff_horizon,
        "summary": {
            "evaluated_materials": len(results),
            "dual_sourced_count": dual_cnt,
            "price_break_count": 0,
            "base_wave_spend_yuan": round(tot_base_spend, 0),
            "optimized_wave_spend_yuan": round(tot_opt_spend, 0),
            "net_procurement_saving_yuan": 0.0,
            "price_break_savings_yuan": 0.0,
            "dual_source_premium_yuan": round(tot_ds_prem, 0),
            "capacity_overflow_mitigated_qty": 0.0,
        },
        "items": results,
    }
