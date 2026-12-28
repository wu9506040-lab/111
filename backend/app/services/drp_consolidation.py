"""跨仓整车拼载（Truckload Consolidation）与「跨仓运费 vs 本地加班费」经济性裁决引擎。"""

from __future__ import annotations

import logging
import math
import sqlite3
from backend.app.db.repositories import inventory_repo
import uuid
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from backend.app.core.industry_packs import get_platform_capabilities
from backend.app.db.cache import bump_write_version
from backend.app.db.connection import append_audit, get_as_of_date, now_iso
from backend.app.services import planning_policy, sop

_LOG = logging.getLogger(__name__)


def _default_freight_per_truck(from_wh: str, to_wh: str, base_cost: float) -> float:
    # 跨大区线略高，同区/近距略低；全走策略基准系数避免拍脑袋
    pair = f"{from_wh}->{to_wh}"
    if any(k in pair for k in ("SY", "CD", "WH")):
        return round(base_cost * 1.25, 0)
    return round(base_cost, 0)


def get_consolidated_drp_trucks(
    conn: sqlite3.Connection,
    *,
    factory: str = "all",
    truck_capacity: float | None = None,
) -> dict[str, Any]:
    """按「调出仓 → 调入仓」走廊拼车测算满载率、干线运费与本地加班成本对比。"""
    fac = (factory or "all").strip() or "all"
    caps = get_platform_capabilities(conn)
    uom = str((caps.get("uom") or {}).get("base_uom") or "箱")

    pol = {}
    try:
        pol = (planning_policy.get_shared_policy(conn) or {}).get("policy") or {}
    except Exception as _exc:
        _LOG.debug("ignored non-fatal error in services/drp_consolidation.py:44: %s", _exc)
    cap_qty = float(truck_capacity or pol.get("truck_capacity_cases") or 1200.0)
    cap_qty = max(100.0, cap_qty)
    ot_cost_per_h = max(200.0, float(pol.get("overtime_cost_per_hour") or 1240.0))
    freight_base = max(1200.0, float(pol.get("inter_wh_truck_freight_yuan") or 3200.0))

    avg_line_rate = 180.0
    try:
        r = conn.execute("SELECT AVG(COALESCE(net_rate, 180.0)) AS r FROM production_lines WHERE COALESCE(status, '启用') != '停用'").fetchone()
        if r and r["r"] and float(r["r"]) > 10.0:
            avg_line_rate = float(r["r"])
    except sqlite3.OperationalError as _exc:
        _LOG.debug("ignored non-fatal error in services/drp_consolidation.py:56: %s", _exc)

    # 优先读取 sop.get_drp_plan 真实调拨建议
    proposals: list[dict[str, Any]] = []
    try:
        drp = sop.get_drp_plan(conn, factory=fac)
        raw_props = drp.get("proposals") or drp.get("transfer_proposals") or []
        for p in raw_props:
            q = float(p.get("qty") or p.get("transfer_qty") or p.get("suggested_qty") or 0.0)
            fw = str(p.get("from_wh") or p.get("from_warehouse") or p.get("source_wh") or "")
            tw = str(p.get("to_wh") or p.get("to_warehouse") or p.get("target_wh") or "")
            if q > 0 and fw and tw and fw != tw:
                proposals.append(
                    {
                        "sku_id": str(p.get("sku_id") or ""),
                        "sku_name": str(p.get("sku_name") or p.get("sku_id") or ""),
                        "from_warehouse": fw,
                        "to_warehouse": tw,
                        "from_name": str(p.get("from_wh_name") or p.get("source_name") or fw),
                        "to_name": str(p.get("to_wh_name") or p.get("target_name") or tw),
                        "qty": round(q, 1),
                        "transit_days": int(p.get("transit_days") or 2),
                    }
                )
    except Exception as exc:
        _LOG.warning("drp_consolidation sop.get_drp_plan fallback: %s", exc)

    # 若当前 DRP 建议为空，则直接基于 warehouse_sku_stock 实时测算富裕仓 -> 缺口仓拼车走廊
    if not proposals:
        try:
            wh_names = {
                str(r["warehouse_code"]): str(r["warehouse_name"] or r["warehouse_code"])
                for r in conn.execute("SELECT warehouse_code, warehouse_name FROM warehouses").fetchall()
            }
            sku_names = {
                str(r["sku_id"]): str(r["sku_name"] or r["sku_id"])
                for r in conn.execute("SELECT sku_id, sku_name FROM skus").fetchall()
            }
            stock_rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT warehouse_code, sku_id, on_hand, safety_stock, avg_wk_demand FROM warehouse_sku_stock"
                ).fetchall()
            ]
            by_sku: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for sr in stock_rows:
                by_sku[str(sr["sku_id"])].append(sr)
            for sid, srows in by_sku.items():
                surplus = []
                deficit = []
                for sr in srows:
                    oh = float(sr.get("on_hand") or 0.0)
                    ss = max(50.0, float(sr.get("safety_stock") or 0.0))
                    wd = max(0.0, float(sr.get("avg_wk_demand") or 0.0))
                    target_hi = ss + wd * 0.8
                    target_lo = ss + wd * 0.35
                    if oh > target_hi + 30.0:
                        surplus.append((str(sr["warehouse_code"]), oh - target_hi))
                    elif oh < target_lo - 20.0:
                        deficit.append((str(sr["warehouse_code"]), target_lo - oh))
                surplus.sort(key=lambda x: -x[1])
                deficit.sort(key=lambda x: -x[1])
                si, di = 0, 0
                while si < len(surplus) and di < len(deficit):
                    fw, sq = surplus[si]
                    tw, dq = deficit[di]
                    mv = round(min(sq, dq), 1)
                    if mv >= 20.0 and fw != tw:
                        proposals.append(
                            {
                                "sku_id": sid,
                                "sku_name": sku_names.get(sid, sid),
                                "from_warehouse": fw,
                                "to_warehouse": tw,
                                "from_name": wh_names.get(fw, fw),
                                "to_name": wh_names.get(tw, tw),
                                "qty": mv,
                                "transit_days": 2,
                            }
                        )
                    surplus[si] = (fw, sq - mv)
                    deficit[di] = (tw, dq - mv)
                    if surplus[si][1] < 20.0:
                        si += 1
                    if deficit[di][1] < 20.0:
                        di += 1
        except sqlite3.OperationalError as exc:
            _LOG.warning("drp_consolidation fallback scan skipped: %s", exc)

    if not proposals:
        return {
            "is_blank": True,
            "factory": fac,
            "uom": uom,
            "truck_capacity": cap_qty,
            "summary": {
                "corridor_count": 0,
                "total_qty": 0.0,
                "avg_fill_rate_pct": 0.0,
                "total_freight_yuan": 0.0,
                "total_ot_avoided_yuan": 0.0,
                "net_logistics_saving_yuan": 0.0,
            },
            "trucks": [],
        }

    corridors: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for p in proposals:
        corridors[(p["from_warehouse"], p["to_warehouse"])].append(p)

    trucks: list[dict[str, Any]] = []
    for (fw, tw), items in corridors.items():
        tot_q = round(sum(float(x["qty"]) for x in items), 1)
        t_cnt = max(1, int(math.ceil(tot_q / cap_qty)))
        fill_pct = round(min(100.0, (tot_q / (t_cnt * cap_qty)) * 100.0), 1)
        t_days = max(int(x.get("transit_days") or 2) for x in items)
        f_per_t = _default_freight_per_truck(fw, tw, freight_base)
        tot_freight = round(f_per_t * t_cnt, 0)
        unit_freight = round(tot_freight / max(1.0, tot_q), 2)
        ot_hours = round(tot_q / avg_line_rate, 1)
        local_ot_cost = round(ot_hours * ot_cost_per_h, 0)
        net_saving = round(local_ot_cost - tot_freight, 0)
        if fill_pct >= 55.0 and net_saving >= 0:
            verdict = "建议跨仓拼车"
            verdict_tone = "ok"
        elif net_saving >= 0:
            verdict = "可凑满拼车发运"
            verdict_tone = "warn"
        else:
            verdict = "运费偏高 · 建议本地加班"
            verdict_tone = "risk"

        trucks.append(
            {
                "corridor_id": f"{fw}->{tw}",
                "from_warehouse": fw,
                "to_warehouse": tw,
                "from_name": items[0]["from_name"],
                "to_name": items[0]["to_name"],
                "sku_count": len({x["sku_id"] for x in items}),
                "total_qty": tot_q,
                "truck_count": t_cnt,
                "truck_capacity": cap_qty,
                "fill_rate_pct": fill_pct,
                "transit_days": t_days,
                "freight_per_truck_yuan": f_per_t,
                "total_freight_yuan": tot_freight,
                "unit_freight_yuan": unit_freight,
                "overtime_hours_avoided": ot_hours,
                "local_overtime_cost_yuan": local_ot_cost,
                "net_savings_yuan": net_saving,
                "financial_verdict": verdict,
                "verdict_tone": verdict_tone,
                "items": sorted(items, key=lambda x: -float(x["qty"]))[:20],
            }
        )

    trucks.sort(key=lambda x: (-float(x["net_savings_yuan"]), -float(x["total_qty"])))
    avg_fill = round(sum(float(t["fill_rate_pct"]) for t in trucks) / max(1, len(trucks)), 1)
    tot_f = round(sum(float(t["total_freight_yuan"]) for t in trucks), 0)
    tot_ot = round(sum(float(t["local_overtime_cost_yuan"]) for t in trucks), 0)

    return {
        "is_blank": False,
        "factory": fac,
        "uom": uom,
        "truck_capacity": cap_qty,
        "summary": {
            "corridor_count": len(trucks),
            "total_qty": round(sum(float(t["total_qty"]) for t in trucks), 1),
            "avg_fill_rate_pct": avg_fill,
            "total_freight_yuan": tot_f,
            "total_ot_avoided_yuan": tot_ot,
            "net_logistics_saving_yuan": round(tot_ot - tot_f, 0),
        },
        "trucks": trucks,
    }


def dispatch_consolidated_truck(
    conn: sqlite3.Connection,
    *,
    from_warehouse: str,
    to_warehouse: str,
    items: list[dict[str, Any]],
    transit_days: int = 2,
    actor: str = "库存计划员",
) -> dict[str, Any]:
    """一键整车发运：真实扣减调出仓现货、增加调入仓在途并写入 drp_transit_orders。"""
    fw = (from_warehouse or "").strip()
    tw = (to_warehouse or "").strip()
    if not fw or not tw or fw == tw:
        raise ValueError("调出仓与调入仓无效或相同")
    if not items:
        raise ValueError("请选择至少一项拼车调拨明细")

    sop._ensure_drp_transit_table(conn)
    as_of_raw = get_as_of_date(conn)
    try:
        ship_dt = date.fromisoformat(str(as_of_raw)[:10])
    except Exception:
        ship_dt = date.today()
    t_days = max(1, int(transit_days or 2))
    eta_str = (ship_dt + timedelta(days=t_days)).isoformat()
    truck_batch = f"TRK-{ship_dt.strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
    ts = now_iso()

    dispatched: list[dict[str, Any]] = []
    for raw in items:
        sid = str(raw.get("sku_id") or "").strip()
        qty = float(raw.get("qty") or 0.0)
        if not sid or qty <= 0.0:
            continue
        src = conn.execute(
            "SELECT on_hand FROM warehouse_sku_stock WHERE warehouse_code = ? AND sku_id = ?",
            (fw, sid),
        ).fetchone()
        if src is None or float(src["on_hand"] or 0.0) < qty:
            avail = float(src["on_hand"] or 0.0) if src else 0.0
            if avail <= 0.0:
                raise ValueError(f"调出仓 {fw} 的 {sid} 无可用现货")
            qty = round(min(qty, avail), 1)
        inventory_repo.subtract_warehouse_on_hand(conn, fw, sid, qty, clamp_zero=True)
        dst = conn.execute(
            "SELECT 1 FROM warehouse_sku_stock WHERE warehouse_code = ? AND sku_id = ?",
            (tw, sid),
        ).fetchone()
        if dst is not None:
            inventory_repo.add_warehouse_in_transit(conn, tw, sid, qty)
        else:
            inventory_repo.insert_warehouse_stock(
                conn, warehouse_code=tw, sku_id=sid, on_hand=0.0, in_transit=qty
            )
        srow_nm = conn.execute("SELECT sku_name FROM skus WHERE sku_id = ?", (sid,)).fetchone()
        s_name = str(srow_nm["sku_name"]) if srow_nm and srow_nm["sku_name"] else sid
        tid = f"{truck_batch}-{len(dispatched) + 1:02d}"
        share_freight = round(_default_freight_per_truck(fw, tw, 3200.0) / max(1, len(items)), 0)
        inventory_repo.insert_drp_transit_order(
            conn,
            {
                "transit_id": tid,
                "proposal_id": truck_batch,
                "route_id": f"{fw}->{tw}",
                "sku_id": sid,
                "sku_name": s_name,
                "from_warehouse_code": fw,
                "to_warehouse_code": tw,
                "qty": qty,
                "transit_days": t_days,
                "ship_date": ship_dt.isoformat(),
                "eta_date": eta_str,
                "status": "in_transit",
                "freight_yuan": share_freight,
                "actor": actor,
                "created_at": ts,
            },
        )
        dispatched.append({"transit_id": tid, "sku_id": sid, "qty": qty, "eta_date": eta_str})

    if not dispatched:
        raise ValueError("没有可发运的有效调拨明细")

    tot_qty = round(sum(float(x["qty"]) for x in dispatched), 1)
    append_audit(
        conn,
        actor=actor,
        action_type="DRP整车拼载发运",
        target_obj=f"{truck_batch} ({fw}→{tw})",
        before_val=f"调出仓现货 {tot_qty:,.1f}",
        after_val=f"已发车在途 {len(dispatched)} SKU / {tot_qty:,.1f}，ETA {eta_str}",
        approval_status="已发运",
    )
    bump_write_version(conn)
    return {
        "truck_id": truck_batch,
        "from_warehouse": fw,
        "to_warehouse": tw,
        "transit_days": t_days,
        "eta_date": eta_str,
        "total_qty": tot_qty,
        "dispatched_count": len(dispatched),
        "dispatched": dispatched,
    }
