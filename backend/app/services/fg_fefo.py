"""成品批次 FEFO（先到期先出）× 渠道效期分层分货引擎。

核心逻辑：
- 仅在行业包启用 cap_lot_lifecycle 时生效；无保质期离散制造自动返回 enabled=False 空态；
- 读取 inventory_lots 中已放行（released）的真实批次库存，严格按 expire_date ASC（FEFO）排序；
- 按统一策略的渠道效期红线（KA商超 ≥67% / 电商常规 50%~67% / 折扣特渠 33%~50% / 红线拦截 <33%）
  自动推荐每个批次的最佳发货渠道，并提前预警未来 15 天即将跌出商超允收线的批次。
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import date
from typing import Any

from backend.app.core.industry_packs import get_platform_capabilities
from backend.app.db.connection import get_as_of_date
from backend.app.services import planning_policy

_LOG = logging.getLogger(__name__)


def get_fefo_channel_allocation(
    conn: sqlite3.Connection,
    *,
    factory: str = "all",
    sku_id: str | None = None,
    limit: int = 120,
) -> dict[str, Any]:
    """按 FEFO 顺序返回已放行成品批次及渠道效期分层分配建议（物理只读）。"""
    pack = get_platform_capabilities(conn)
    if not bool((pack.get("capabilities") or {}).get("cap_lot_lifecycle", True)):
        return {
            "enabled": False,
            "reason": "当前行业包未启用批次保质期管理",
            "summary": {
                "total_lots": 0,
                "total_qty": 0.0,
                "fefo_urgent_lots": 0,
                "avoided_scrap_yuan": 0.0,
            },
            "tiers": [],
            "lots": [],
        }

    pol = planning_policy.get_shared_policy(conn)["policy"]
    ka_pct = float(pol.get("channel_shelf_life_ka_pct", 67) or 67)
    ecom_pct = float(pol.get("channel_shelf_life_ecom_pct", 50) or 50)
    clear_pct = float(pol.get("channel_shelf_life_clearance_pct", 33) or 33)
    as_of_raw = get_as_of_date(conn)
    try:
        as_of_dt = date.fromisoformat(str(as_of_raw)[:10])
    except ValueError:
        as_of_dt = date.today()

    fac = (factory or "all").strip() or "all"
    sid_filter = (sku_id or "").strip().upper()
    rows: list[sqlite3.Row] = []
    try:
        clauses = ["l.qty > 0", "l.qc_status IN ('released', '放行', '已放行')"]
        params: list[Any] = []
        if fac != "all":
            clauses.append("s.factory_code = ?")
            params.append(fac)
        if sid_filter:
            clauses.append("l.sku_id = ?")
            params.append(sid_filter)
        rows = conn.execute(
            f"""
            SELECT l.lot_id, l.sku_id, l.warehouse_code, l.lot_no, l.mfg_date, l.expire_date, l.qty,
                   COALESCE(s.sku_name, l.sku_id) AS sku_name,
                   COALESCE(s.category, '') AS category,
                   s.shelf_life_days,
                   COALESCE(s.unit_cost, 45.0) AS unit_cost,
                   COALESCE(s.unit_price, 60.0) AS unit_price,
                   COALESCE(w.warehouse_name, l.warehouse_code) AS warehouse_name
            FROM inventory_lots l
            LEFT JOIN skus s ON s.sku_id = l.sku_id
            LEFT JOIN warehouses w ON w.warehouse_code = l.warehouse_code
            WHERE {' AND '.join(clauses)}
            ORDER BY l.expire_date ASC, l.sku_id ASC
            """,
            params,
        ).fetchall()
    except sqlite3.OperationalError as exc:
        _LOG.warning("fg_fefo inventory_lots read skipped: %s", exc)
        rows = []

    tier_defs = {
        "KA": {"tier_code": "KA", "tier_name": f"KA 商超可发 (≥{int(ka_pct)}%)", "lot_count": 0, "qty": 0.0, "value_yuan": 0.0, "color": "ok"},
        "ECOM": {"tier_code": "ECOM", "tier_name": f"电商/常规优先 ({int(ecom_pct)}%–{int(ka_pct)}%)", "lot_count": 0, "qty": 0.0, "value_yuan": 0.0, "color": "info"},
        "CLEARANCE": {"tier_code": "CLEARANCE", "tier_name": f"折扣/特渠清仓 ({int(clear_pct)}%–{int(ecom_pct)}%)", "lot_count": 0, "qty": 0.0, "value_yuan": 0.0, "color": "warn"},
        "BLOCKED": {"tier_code": "BLOCKED", "tier_name": f"效期红线拦截 (<{int(clear_pct)}%)", "lot_count": 0, "qty": 0.0, "value_yuan": 0.0, "color": "err"},
    }

    lots_out: list[dict[str, Any]] = []
    total_qty = 0.0
    urgent_ka_drop = 0
    avoided_scrap_yuan = 0.0
    total_lots = 0

    for r in rows:
        raw_life = r["shelf_life_days"]
        if raw_life is None or int(raw_life or 0) >= 9000 or int(raw_life or 0) <= 0:
            continue
        total_life = int(raw_life)
        qty = float(r["qty"] or 0.0)
        unit_cost = float(r["unit_cost"] or 45.0)
        val_yuan = round(qty * unit_cost, 0)
        try:
            exp_dt = date.fromisoformat(str(r["expire_date"])[:10])
            rem_days = (exp_dt - as_of_dt).days
        except ValueError:
            rem_days = total_life
        rem_pct = round(max(0.0, min(100.0, (rem_days / float(total_life)) * 100.0)), 1)

        if rem_pct >= ka_pct:
            tc = "KA"
            advice = "全渠道可发（优先锁定商超订单）"
            days_to_drop = int(rem_days - (total_life * ka_pct / 100.0))
            if 0 <= days_to_drop <= 15:
                urgent_ka_drop += 1
        elif rem_pct >= ecom_pct:
            tc = "ECOM"
            advice = "FEFO 优先派发电商/常规经销"
            days_to_drop = int(rem_days - (total_life * ecom_pct / 100.0))
            avoided_scrap_yuan += val_yuan * 0.85
        elif rem_pct >= clear_pct:
            tc = "CLEARANCE"
            advice = "转折扣/社区团购快速清仓回笼"
            days_to_drop = int(rem_days - (total_life * clear_pct / 100.0))
            avoided_scrap_yuan += val_yuan * 0.65
        else:
            tc = "BLOCKED"
            advice = "禁发商超，须走内购/临期销毁审批"
            days_to_drop = 0

        total_lots += 1
        total_qty += qty
        tier_defs[tc]["lot_count"] += 1
        tier_defs[tc]["qty"] += qty
        tier_defs[tc]["value_yuan"] += val_yuan

        if len(lots_out) < limit:
            lots_out.append(
                {
                    "lot_id": str(r["lot_id"]),
                    "lot_no": str(r["lot_no"] or r["lot_id"]),
                    "sku_id": str(r["sku_id"]),
                    "sku_name": str(r["sku_name"]),
                    "category": str(r["category"]),
                    "warehouse_code": str(r["warehouse_code"]),
                    "warehouse_name": str(r["warehouse_name"]),
                    "mfg_date": str(r["mfg_date"] or "")[:10],
                    "expire_date": str(r["expire_date"] or "")[:10],
                    "remaining_days": rem_days,
                    "total_shelf_life_days": total_life,
                    "remaining_pct": rem_pct,
                    "qty": round(qty, 1),
                    "value_yuan": val_yuan,
                    "tier_code": tc,
                    "tier_name": tier_defs[tc]["tier_name"],
                    "days_to_next_tier": max(0, days_to_drop),
                    "dispatch_advice": advice,
                }
            )

    tiers = [
        {
            **td,
            "qty": round(td["qty"], 1),
            "value_yuan": round(td["value_yuan"], 0),
        }
        for td in tier_defs.values()
    ]
    return {
        "enabled": True,
        "as_of_date": as_of_dt.isoformat(),
        "thresholds": {
            "ka_pct": ka_pct,
            "ecom_pct": ecom_pct,
            "clearance_pct": clear_pct,
        },
        "summary": {
            "total_lots": total_lots,
            "total_qty": round(total_qty, 1),
            "ka_qty": round(tier_defs["KA"]["qty"], 1),
            "ecom_qty": round(tier_defs["ECOM"]["qty"], 1),
            "clearance_qty": round(tier_defs["CLEARANCE"]["qty"], 1),
            "blocked_qty": round(tier_defs["BLOCKED"]["qty"], 1),
            "fefo_urgent_lots": urgent_ka_drop,
            "avoided_scrap_yuan": round(avoided_scrap_yuan, 0),
        },
        "tiers": tiers,
        "lots": lots_out,
    }
