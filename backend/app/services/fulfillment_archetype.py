"""Wave P2 混合生产与履约原型域服务（Leaf Domain Service，零循环依赖）。

覆盖：
1. MTS / MTO / ATO / ETO 履约原型与解耦点（Decoupling Point）需求拉动规则；
2. ATO 上游解耦半成品库存校验；
3. 联产品 / 副产品（Co-product / By-product）产出自供抵扣；
4. 替代工艺路线（Alternative Routing）与委外路由（Subcontracting）评估。
"""

from __future__ import annotations

import logging
import sqlite3
from collections import defaultdict
from typing import Any

from backend.app.services import rate_resolver

_LOG = logging.getLogger(__name__)

VALID_FULFILLMENT_MODES: tuple[str, ...] = ("MTS", "MTO", "ATO", "ETO")
VALID_OUTPUT_TYPES: tuple[str, ...] = ("co_product", "by_product")


def normalize_fulfillment_mode(raw: str | None) -> str:
    mode = str(raw or "MTS").strip().upper()
    if not mode:
        return "MTS"
    if mode not in VALID_FULFILLMENT_MODES:
        raise ValueError(f"非法履约模式「{raw}」，仅支持 {' / '.join(VALID_FULFILLMENT_MODES)}")
    return mode


def normalize_output_type(raw: str | None) -> str:
    val = str(raw or "co_product").strip().lower()
    if val not in VALID_OUTPUT_TYPES:
        raise ValueError(f"非法产出类型「{raw}」，仅支持 co_product / by_product")
    return val


def compute_archetype_requirement(
    *,
    mode: str | None,
    is_decoupling_point: bool | int,
    forecast_qty: float,
    actual_order_qty: float,
    safety_stock: float,
    on_hand: float,
    in_transit: float,
    open_mo: float,
    coproduct_credit_qty: float = 0.0,
    consumption_mode: str = "max_consume",
) -> dict[str, Any]:
    """按 SKU 履约原型统一核算毛需求、有效安全库存与净缺口（MTS 与既有行为 100% 等价）。"""
    eff_mode = str(mode or "MTS").strip().upper() or "MTS"
    if eff_mode not in VALID_FULFILLMENT_MODES:
        eff_mode = "MTS"
    is_dp = bool(int(is_decoupling_point or 0))
    fc = max(0.0, float(forecast_qty or 0.0))
    ord_q = max(0.0, float(actual_order_qty or 0.0))
    ss = max(0.0, float(safety_stock or 0.0))
    credit = max(0.0, float(coproduct_credit_qty or 0.0))

    if eff_mode == "MTS" or (eff_mode == "ATO" and is_dp):
        eff_ss = ss
        gross = ord_q if (consumption_mode == "order_only_dtf" and ord_q > 0.0) else max(fc, ord_q)
        drive_label = "解耦半成品MTS备库" if is_dp else "MTS预测备库"
    elif eff_mode == "ATO":
        eff_ss = 0.0
        gross = ord_q
        drive_label = "ATO按单总装"
    elif eff_mode == "ETO":
        eff_ss = 0.0
        gross = ord_q
        drive_label = "ETO项目拉动"
    else:
        eff_ss = 0.0
        gross = ord_q
        drive_label = "MTO按单拉动"

    net_gap = round(max(0.0, gross + eff_ss - float(on_hand or 0.0) - float(in_transit or 0.0) - float(open_mo or 0.0) - credit), 1)
    return {
        "fulfillment_mode": eff_mode,
        "is_decoupling_point": is_dp,
        "drive_label": drive_label,
        "gross_requirement_qty": round(gross, 1),
        "effective_safety_stock": round(eff_ss, 1),
        "coproduct_credit_qty": round(credit, 1),
        "net_gap": net_gap,
    }


def evaluate_ato_decoupling_supply(
    conn: sqlite3.Connection,
    sku_id: str,
    need_qty: float,
) -> dict[str, Any]:
    """核验 ATO 成品关联的上游解耦点半成品库存可用性。"""
    sid = str(sku_id or "").strip()
    req_qty = max(0.0, float(need_qty or 0.0))
    if not sid or req_qty <= 0.0:
        return {"has_decoupling_parent": False, "semi_sku_id": "", "semi_required_qty": 0.0, "semi_available_qty": 0.0, "semi_shortage_qty": 0.0, "decoupling_status": "none"}
    try:
        rows = conn.execute(
            """
            SELECT b.material_id, COALESCE(b.usage_per_unit, 1.0) AS usage_per_unit, s.sku_id AS semi_sku_id
            FROM bom_items b
            JOIN skus s ON s.sku_id = b.material_id
            WHERE b.sku_id = ? AND COALESCE(s.is_decoupling_point, 0) = 1
            LIMIT 1
            """,
            (sid,),
        ).fetchall()
    except sqlite3.OperationalError as exc:
        _LOG.debug("evaluate_ato_decoupling_supply bom lookup skipped: %s", exc)
        rows = []
    if not rows:
        return {"has_decoupling_parent": False, "semi_sku_id": "", "semi_required_qty": 0.0, "semi_available_qty": 0.0, "semi_shortage_qty": 0.0, "decoupling_status": "none"}

    semi_id = str(rows[0]["semi_sku_id"])
    semi_req = round(req_qty * max(0.01, float(rows[0]["usage_per_unit"] or 1.0)), 1)
    avail = 0.0
    try:
        fg = conn.execute("SELECT COALESCE(on_hand, 0) + COALESCE(in_transit, 0) AS av FROM finished_goods_inventory WHERE sku_id = ?", (semi_id,)).fetchone()
        if fg and fg["av"] is not None:
            avail = float(fg["av"])
        else:
            ws = conn.execute("SELECT SUM(COALESCE(on_hand, 0) + COALESCE(in_transit, 0)) AS av FROM warehouse_sku_stock WHERE sku_id = ?", (semi_id,)).fetchone()
            avail = float(ws["av"] or 0.0) if ws else 0.0
    except sqlite3.OperationalError as exc:
        _LOG.debug("evaluate_ato_decoupling_supply stock lookup skipped: %s", exc)
    avail = round(max(0.0, avail), 1)
    shortage = round(max(0.0, semi_req - avail), 1)
    return {
        "has_decoupling_parent": True,
        "semi_sku_id": semi_id,
        "semi_required_qty": semi_req,
        "semi_available_qty": avail,
        "semi_shortage_qty": shortage,
        "decoupling_status": "ready" if shortage <= 0.0 else "shortage",
    }


def expand_bom_outputs(conn: sqlite3.Connection, parent_sku_id: str, planned_qty: float) -> list[dict[str, Any]]:
    """展开单笔主产工单的联产品 / 副产品预期产出。"""
    qty = max(0.0, float(planned_qty or 0.0))
    if qty <= 0.0:
        return []
    try:
        rows = conn.execute(
            "SELECT output_sku_id, output_type, yield_ratio, cost_alloc_ratio FROM bom_outputs WHERE parent_sku_id = ? ORDER BY id ASC",
            (str(parent_sku_id),),
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    return [
        {
            "output_sku_id": str(r["output_sku_id"]),
            "output_type": str(r["output_type"] or "co_product"),
            "yield_ratio": round(float(r["yield_ratio"] or 0.0), 4),
            "output_qty": round(qty * float(r["yield_ratio"] or 0.0), 2),
            "cost_alloc_ratio": round(float(r["cost_alloc_ratio"] or 0.0), 4),
        }
        for r in rows
    ]


def aggregate_coproduct_supply_credits(conn: sqlite3.Connection, planned_qty_by_sku: dict[str, float]) -> dict[str, float]:
    """汇总全部在制/已排产主单带来的联副产品自动供应抵扣量（防重复排产）。"""
    credits: dict[str, float] = defaultdict(float)
    if not planned_qty_by_sku:
        return {}
    try:
        rows = conn.execute("SELECT parent_sku_id, output_sku_id, yield_ratio FROM bom_outputs").fetchall()
    except sqlite3.OperationalError:
        return {}
    for r in rows:
        p_qty = float(planned_qty_by_sku.get(str(r["parent_sku_id"])) or 0.0)
        if p_qty > 0.0:
            credits[str(r["output_sku_id"])] += p_qty * max(0.0, float(r["yield_ratio"] or 0.0))
    return {k: round(v, 1) for k, v in credits.items() if v > 0.0}


def list_sku_routing_alternatives(conn: sqlite3.Connection, sku_id: str) -> dict[str, Any]:
    """按 routing_group_id 聚合 SKU 的主路线、替代工艺路线与外协路线对比指标。"""
    sid = str(sku_id or "").strip()
    try:
        rows = [dict(r) for r in conn.execute("SELECT * FROM routing_operations WHERE sku_id = ? ORDER BY op_seq ASC, id ASC", (sid,)).fetchall()]
    except sqlite3.OperationalError:
        rows = []
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        gid = str(r.get("routing_group_id") or "PRIMARY").strip() or "PRIMARY"
        groups[gid].append(r)

    routes: list[dict[str, Any]] = []
    for gid, ops in sorted(groups.items(), key=lambda kv: (0 if kv[0] == "PRIMARY" else 1, kv[0])):
        internal_h_per_1k = 0.0
        subcon_days = 0
        subcon_fee = 0.0
        has_subcon = False
        enriched_ops: list[dict[str, Any]] = []
        for op in ops:
            is_sub = bool(int(op.get("is_subcontract") or 0))
            if is_sub:
                has_subcon = True
                subcon_days += max(0, int(op.get("subcontract_lead_days") or 0))
                subcon_fee += max(0.0, float(op.get("unit_subcontract_fee") or 0.0))
                cands: list[dict[str, Any]] = []
            else:
                cands = rate_resolver.resolve_operation_candidates(conn, sid, op)
                eff_rate = float(cands[0]["effective_rate"]) if cands else max(1.0, float(op.get("std_rate") or 100.0))
                internal_h_per_1k += 1000.0 / max(1.0, eff_rate)
            enriched_ops.append({**op, "is_subcontract": is_sub, "candidate_lines": cands})
        routes.append({
            "routing_group_id": gid,
            "is_primary": gid == "PRIMARY",
            "has_subcontract": has_subcon,
            "total_internal_hours_per_1000": round(internal_h_per_1k, 2),
            "total_subcontract_lead_days": subcon_days,
            "total_subcontract_fee_per_unit": round(subcon_fee, 2),
            "operations": enriched_ops,
        })
    return {"sku_id": sid, "primary_group": "PRIMARY" if "PRIMARY" in groups else (routes[0]["routing_group_id"] if routes else ""), "routes": routes}
