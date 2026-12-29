"""S&OP DRP 补货调拨、在途收货与全网库存工作台子模块（由 sop.py 拆离，单向 DAG 无循环依赖）。"""

from __future__ import annotations

import logging
import math
import sqlite3
import uuid
from collections import defaultdict
from datetime import date, timedelta
from typing import Any, Callable

from backend.app.db.adapter import table_exists
from backend.app.db.cache import bump_write_version
from backend.app.db.connection import append_audit, now_iso
from backend.app.db.repositories import inventory_repo, master_repo

_LOG = logging.getLogger(__name__)


def _resolve_acceptance_rule(conn: sqlite3.Connection) -> tuple[float, str]:
    """统一从配置中心 planning_policy 读取商超保质期允收红线单源。"""
    from backend.app.services import planning_policy

    shared_pol = planning_policy.get_shared_policy(conn)["policy"]
    ratio = float(shared_pol.get("shelf_life_acceptance_ratio", 1.0 / 3.0))
    ratio = max(0.05, min(0.95, ratio))
    if abs(ratio - 1.0 / 3.0) <= 0.02:
        label = "< 1/3 保质期红线"
    else:
        label = f"< {round(ratio * 100):.0f}% 保质期红线"
    return ratio, label




def _ensure_safety_schedule(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS safety_stock_schedules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sku_id TEXT NOT NULL,
            warehouse_code TEXT NOT NULL,
            safety_stock_qty REAL NOT NULL,
            effective_from TEXT NOT NULL,
            effective_to TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT ''
        )
        """
    )


def _as_of_day(conn: sqlite3.Connection) -> str:
    row = conn.execute("SELECT as_of_date FROM enterprise_config WHERE id = 1").fetchone()
    raw = str(row["as_of_date"] or "")[:10] if row and row["as_of_date"] else ""
    try:
        date.fromisoformat(raw)
        return raw
    except ValueError:
        from backend.app.db.connection import get_as_of_date

        return get_as_of_date(conn)[:10]


def active_safety_schedules(conn: sqlite3.Connection, as_of_day: str | None = None) -> dict[tuple[str, str], dict[str, Any]]:
    """读取指定日期生效中的分时段安全库存（旺季调高、节后到期自动回落）。"""
    _ensure_safety_schedule(conn)
    day = (as_of_day or "").strip()[:10] or _as_of_day(conn)
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for r in conn.execute(
        "SELECT * FROM safety_stock_schedules WHERE effective_from <= ? AND effective_to >= ? ORDER BY id ASC",
        (day, day),
    ).fetchall():
        out[(str(r["sku_id"]), str(r["warehouse_code"]))] = dict(r)
    return out




def _ensure_drp_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS drp_approvals (
            proposal_id TEXT PRIMARY KEY,
            proposal_kind TEXT NOT NULL DEFAULT '',
            route_id TEXT NOT NULL DEFAULT '',
            sku_id TEXT NOT NULL DEFAULT '',
            qty REAL NOT NULL DEFAULT 0.0,
            payload_json TEXT NOT NULL DEFAULT '{}',
            result_json TEXT NOT NULL DEFAULT '{}',
            actor TEXT NOT NULL DEFAULT '',
            approved_at TEXT NOT NULL DEFAULT ''
        )
        """
    )


def get_drp_plan(
    conn: sqlite3.Connection,
    *,
    factory: str = "all",
    get_inventory_health_fn: Callable[..., dict[str, Any]],
) -> dict[str, Any]:
    """DRP 补货/调拨工作台（带写版本号感知缓存 + 预加载参数消除 2459 次 N+1 SQL）。"""
    from backend.app.db.cache import cached_read

    fac = (factory or "all").strip() or "all"
    return cached_read(
        conn,
        "sop:drp_plan",
        (fac,),
        lambda: _get_drp_plan_uncached(conn, factory=fac, get_inventory_health_fn=get_inventory_health_fn),
        ttl_sec=180.0,
    )


def _get_drp_plan_uncached(
    conn: sqlite3.Connection,
    *,
    factory: str = "all",
    get_inventory_health_fn: Callable[..., dict[str, Any]],
) -> dict[str, Any]:
    """DRP 补货/调拨工作台：整托、MOQ、同线多品拼车集单（TLB）与批量审批下发建议单。"""
    import json as _json
    from backend.app.services import planning_policy as _pp_drp

    _ensure_drp_table(conn)
    _ensure_sku_inv_params(conn)
    _shared_pol_drp = _pp_drp.get_shared_policy(conn)["policy"]
    _pol_moq_drp = float(_shared_pol_drp.get("moq_cases") or 0.0)
    try:
        _inv_params_map = {
            str(r["sku_id"]): dict(r)
            for r in conn.execute("SELECT sku_id, moq_qty FROM sku_inventory_params").fetchall()
        }
    except Exception:
        _inv_params_map = {}
    health = get_inventory_health_fn(conn, factory=factory)
    pallet_map = {str(r["sku_id"]): max(1, int(float(r["pallet_qty"] or 50))) for r in conn.execute("SELECT sku_id, pallet_qty FROM skus").fetchall()}
    line_map = {str(r["sku_id"]): str(r["main_line"] or "") for r in conn.execute("SELECT sku_id, main_line FROM skus").fetchall()}
    approved = {
        str(r["proposal_id"]): dict(r)
        for r in conn.execute("SELECT * FROM drp_approvals").fetchall()
    }
    transfers: list[dict[str, Any]] = []
    produces: list[dict[str, Any]] = []
    promos: list[dict[str, Any]] = []
    wh_meta = {str(w["warehouse_code"]): w for w in health.get("warehouses") or []}
    for a in health.get("alerts") or []:
        tp = a.get("transfer_plan") or {}
        sid = str(a["sku_id"])
        pallet = pallet_map.get(sid, 50)
        _pr = _inv_params_map.get(sid)
        if _pr is not None and _pr.get("moq_qty") is not None and float(_pr["moq_qty"]) > 0:
            moq = float(_pr["moq_qty"])
        elif _pol_moq_drp > 0:
            moq = _pol_moq_drp
        else:
            moq = float(max(pallet * 2, 100))
        if a["severity"] == "shortage":
            q_t = float(tp.get("recommended_transfer_qty") or 0.0)
            if q_t > 0 and tp.get("from_warehouse_code"):
                q_t = float(math.ceil(q_t / pallet) * pallet)
                pid = f"DRP-T-{a['warehouse_code']}-{sid}"
                transfers.append(
                    {
                        "proposal_id": pid,
                        "kind": "transfer",
                        "sku_id": sid,
                        "sku_name": a["sku_name"],
                        "category": a["category"],
                        "unit": a["unit"],
                        "qty": q_t,
                        "pallet_qty": pallet,
                        "pallets": int(q_t // pallet),
                        "from_warehouse_code": tp["from_warehouse_code"],
                        "from_warehouse_name": tp["from_warehouse_name"],
                        "to_warehouse_code": a["warehouse_code"],
                        "to_warehouse_name": a["warehouse_name"],
                        "route_id": f"TLB-{tp['from_warehouse_code']}->{a['warehouse_code']}",
                        "cases_per_truck": float(tp.get("cases_per_truck") or 1500.0),
                        "freight_per_truck_yuan": float(tp.get("freight_per_truck_yuan") or 10500.0),
                        "source_alert_id": a["alert_id"],
                        "gap_qty": float(a["gap_qty"]),
                        "status": "已下发" if pid in approved else "待审批",
                        "approved_info": approved.get(pid),
                    }
                )
            q_p = float(tp.get("recommended_produce_qty") or 0.0)
            if q_p > 0:
                q_p = float(math.ceil(q_p / moq) * moq)
                _wk_tag = str(tp.get("week_start") or a.get("week_start") or "").strip(); pid = f"DRP-P-{sid}-{_wk_tag}" if _wk_tag else f"DRP-P-{sid}"
                produces.append(
                    {
                        "proposal_id": pid,
                        "kind": "produce",
                        "sku_id": sid,
                        "sku_name": a["sku_name"],
                        "category": a["category"],
                        "unit": a["unit"],
                        "qty": q_p,
                        "moq_qty": moq,
                        "moq_batches": int(q_p // moq),
                        "line_code": line_map.get(sid, ""),
                        "source_alert_id": a["alert_id"],
                        "gap_qty": float(a["gap_qty"]),
                        "status": "已下发" if pid in approved else "待审批",
                        "approved_info": approved.get(pid),
                    }
                )
        else:
            clear_qty = float(a["gap_qty"]) if a["severity"] == "expiry" else min(float(a["gap_qty"]), max(pallet, round(float(a["gap_qty"]) * 0.6 / pallet) * pallet))
            clear_qty = float(max(pallet, math.ceil(clear_qty / pallet) * pallet))
            pid = f"DRP-X-{a['warehouse_code']}-{sid}"
            promos.append(
                {
                    "proposal_id": pid,
                    "kind": "promo",
                    "sku_id": sid,
                    "sku_name": a["sku_name"],
                    "category": a["category"],
                    "unit": a["unit"],
                    "qty": clear_qty,
                    "pallet_qty": pallet,
                    "pallets": int(clear_qty // pallet),
                    "warehouse_code": a["warehouse_code"],
                    "warehouse_name": a["warehouse_name"],
                    "discount_pct": 15 if a["severity"] == "expiry" else 10,
                    "source_alert_id": a["alert_id"],
                    "gap_qty": float(a["gap_qty"]),
                    "status": "已下发" if pid in approved else "待审批",
                    "approved_info": approved.get(pid),
                }
            )

    # 同线路多品拼车集单（TLB）：按 from→to 归组，整车站数=ceil(总箱数/单车箱数)，运费按箱数分摊
    route_groups: dict[str, dict[str, Any]] = {}
    for t in transfers:
        rid = t["route_id"]
        grp = route_groups.get(rid)
        if grp is None:
            grp = {
                "route_id": rid,
                "from_warehouse_code": t["from_warehouse_code"],
                "from_warehouse_name": t["from_warehouse_name"],
                "to_warehouse_code": t["to_warehouse_code"],
                "to_warehouse_name": t["to_warehouse_name"],
                "cases_per_truck": t["cases_per_truck"],
                "freight_per_truck_yuan": t["freight_per_truck_yuan"],
                "items": [],
                "total_qty": 0.0,
            }
            route_groups[rid] = grp
        grp["items"].append(t["proposal_id"])
        grp["total_qty"] += float(t["qty"])
    routes = []
    for grp in route_groups.values():
        total_q = float(grp["total_qty"])
        trucks = int(math.ceil(total_q / max(1.0, grp["cases_per_truck"])))
        freight = round(trucks * float(grp["freight_per_truck_yuan"]), 0)
        util = round(total_q / max(1.0, trucks * grp["cases_per_truck"]) * 100.0, 1)
        for t in transfers:
            if t["route_id"] == grp["route_id"]:
                share = float(t["qty"]) / max(1.0, total_q)
                t["allocated_freight_yuan"] = round(freight * share, 0)
                t["truck_group"] = grp["route_id"]
        routes.append(
            {
                **{k: v for k, v in grp.items() if k != "items"},
                "item_count": len(grp["items"]),
                "item_proposal_ids": grp["items"],
                "trucks": trucks,
                "freight_yuan": freight,
                "load_utilization_pct": util,
            }
        )
    routes.sort(key=lambda x: -x["freight_yuan"])
    pending = sum(1 for x in transfers + produces + promos if x["status"] == "待审批")
    approvals = [
        {
            "proposal_id": str(r["proposal_id"]),
            "kind": str(r["proposal_kind"]),
            "sku_id": str(r["sku_id"]),
            "qty": float(r["qty"]),
            "actor": str(r["actor"]),
            "approved_at": str(r["approved_at"]),
            "result": _json.loads(str(r["result_json"] or "{}")),
        }
        for r in approved.values()
    ]
    return {
        "routes": routes,
        "transfers": transfers,
        "produces": produces,
        "promos": promos,
        "approvals": approvals,
        "kpis": {
            "pending_count": pending,
            "approved_count": len(approvals),
            "truck_count": sum(r["trucks"] for r in routes),
            "freight_yuan": round(sum(r["freight_yuan"] for r in routes), 0),
            "transfer_qty": round(sum(float(x["qty"]) for x in transfers), 0),
            "produce_qty": round(sum(float(x["qty"]) for x in produces), 0),
            "promo_qty": round(sum(float(x["qty"]) for x in promos), 0),
            "pallet_qty_rule": "调拨按整托向上取整；补产按整批 MOQ；同线路多品合并整车（TLB）",
        },
    }


def approve_drp_proposals(
    conn: sqlite3.Connection,
    *,
    proposal_ids: list[str],
    actor: str = "库存计划员",
    factory: str = "all",
    note: str = "",
    get_inventory_health_fn: Callable[..., dict[str, Any]],
) -> dict[str, Any]:
    """批量下发 DRP 建议单：调拨真实移库、补产真实生成 APS 工单、促销真实写入单 SKU 共识。"""
    import json as _json

    from backend.app.core import hooks
    from backend.app.db.connection import now_iso
    from backend.app.services import snapshots

    _ensure_drp_table(conn)
    if not proposal_ids:
        raise ValueError("请至少勾选 1 条 DRP 建议单")
    plan = get_drp_plan(conn, factory=factory, get_inventory_health_fn=get_inventory_health_fn)
    all_props = {p["proposal_id"]: p for p in plan["transfers"] + plan["produces"] + plan["promos"]}
    selected = [all_props[pid] for pid in proposal_ids if pid in all_props]
    if not selected:
        raise ValueError("未匹配到有效的 DRP 建议单，请刷新后重试")
    snap_id = snapshots.create_snapshot(
        conn,
        domain="plan_bundle",
        action_label=f"批量下发 DRP 建议单（{len(selected)} 条）",
        target_ref=",".join(proposal_ids[:4]),
        actor=actor,
    )
    done: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for p in selected:
        pid = str(p["proposal_id"])
        exists = conn.execute("SELECT 1 FROM drp_approvals WHERE proposal_id = ?", (pid,)).fetchone()
        if exists:
            skipped.append({"proposal_id": pid, "reason": "已下发，幂等跳过"})
            continue
        kind = str(p["kind"])
        result: dict[str, Any] = {"ok": True}
        try:
            if kind == "transfer":
                qty = float(p["qty"])
                src = conn.execute(
                    "SELECT on_hand FROM warehouse_sku_stock WHERE sku_id = ? AND warehouse_code = ?",
                    (p["sku_id"], p["from_warehouse_code"]),
                ).fetchone()
                dst = conn.execute(
                    "SELECT on_hand FROM warehouse_sku_stock WHERE sku_id = ? AND warehouse_code = ?",
                    (p["sku_id"], p["to_warehouse_code"]),
                ).fetchone()
                if src is None or dst is None:
                    raise ValueError("调出仓或调入仓库存记录不存在")
                if float(src["on_hand"] or 0.0) < qty:
                    raise ValueError(f"调出仓可用箱数 {float(src['on_hand']):,.0f} 不足，无法调拨 {qty:,.0f} 箱")
                from backend.app.core.industry_packs import is_capability_enabled
                use_transit = is_capability_enabled(conn, "cap_transit_drp")
                inventory_repo.subtract_warehouse_on_hand(
                    conn, str(p["from_warehouse_code"]), str(p["sku_id"]), qty, clamp_zero=False
                )
                if use_transit:
                    _ensure_drp_transit_table(conn)
                    cols = set(__import__("backend.app.db.adapter", fromlist=["table_columns"]).table_columns(conn, "warehouse_sku_stock"))
                    if "in_transit" in cols:
                        inventory_repo.add_warehouse_in_transit(
                            conn, str(p["to_warehouse_code"]), str(p["sku_id"]), qty
                        )
                    t_days = max(1, int(round(float(p.get("transit_days") or 2))))
                    ship_d = date.fromisoformat(_as_of_day(conn))
                    eta_d = (ship_d + timedelta(days=t_days)).isoformat()
                    tid = f"TRN-{pid[-8:]}" if len(pid) >= 8 else f"TRN-{pid}"
                    inventory_repo.upsert_drp_transit_order(
                        conn,
                        {
                            "transit_id": tid,
                            "proposal_id": pid,
                            "route_id": str(p.get("route_id") or ""),
                            "sku_id": str(p["sku_id"]),
                            "sku_name": str(p.get("sku_name") or p["sku_id"]),
                            "from_warehouse_code": str(p["from_warehouse_code"]),
                            "to_warehouse_code": str(p["to_warehouse_code"]),
                            "qty": qty,
                            "transit_days": t_days,
                            "ship_date": ship_d.isoformat(),
                            "eta_date": eta_d,
                            "status": "in_transit",
                            "freight_yuan": float(p.get("allocated_freight_yuan") or 0.0),
                            "actor": actor,
                            "created_at": now_iso(),
                        },
                    )
                    result.update({
                        "moved_qty": qty,
                        "mode": "in_transit",
                        "transit_id": tid,
                        "transit_days": t_days,
                        "eta_date": eta_d,
                        "route_id": p["route_id"],
                        "trucks_share": p.get("allocated_freight_yuan", 0),
                    })
                else:
                    inventory_repo.add_warehouse_on_hand(
                        conn, str(p["to_warehouse_code"]), str(p["sku_id"]), qty
                    )
                    result.update({"moved_qty": qty, "mode": "instant", "route_id": p["route_id"], "trucks_share": p.get("allocated_freight_yuan", 0)})
            elif kind == "produce":
                base_day = date.fromisoformat(_as_of_day(conn))
                due_dt = base_day + timedelta(days=4)
                gen = aps.create_work_order_or_new_sku(
                    conn,
                    sku_id=str(p["sku_id"]),
                    line_code=str(p.get("line_code") or ""),
                    qty=float(p["qty"]),
                    due_date=due_dt.isoformat(),
                    priority="高",
                    actor=actor,
                )
                result.update({"generated": gen})
            elif kind == "promo":
                weeks_rows = conn.execute(
                    "SELECT DISTINCT week_start FROM forecast_baseline WHERE version = (SELECT active_version FROM enterprise_config WHERE id = 1) ORDER BY week_start LIMIT 2"
                ).fetchall()
                weeks = [str(r["week_start"]) for r in weeks_rows]
                disc = float(p.get("discount_pct") or 15.0)
                sim = hooks.call_hook(
                    "consensus.apply_promo_batch",
                    conn,
                    factory=factory,
                    sku_ids=[str(p["sku_id"])],
                    weeks=weeks,
                    lift_pct=disc,
                    discount_rate=round(1.0 - disc / 100.0, 2),
                    promo_cost_yuan=8000.0,
                    promo_name=f"DRP 临期/积压去化折让 {disc:.0f}%",
                    actor=actor,
                )
                result.update({"promo_weeks": weeks, "discount_pct": disc, "summary": sim.get("summary") if isinstance(sim, dict) else None})
            conn.execute(
                "INSERT INTO drp_approvals (proposal_id, proposal_kind, route_id, sku_id, qty, payload_json, result_json, actor, approved_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (pid, kind, str(p.get("route_id") or ""), str(p["sku_id"]), float(p["qty"]), _json.dumps(p, ensure_ascii=False), _json.dumps(result, ensure_ascii=False), actor, now_iso()),
            )
            done.append({"proposal_id": pid, "kind": kind, "qty": float(p["qty"]), "result": result})
        except Exception as exc:
            skipped.append({"proposal_id": pid, "reason": str(exc)})
    if done:
        try:
            from backend.app.services import connector_outbox as _conn_svc
            _conn_svc.ensure_connectors_seeded(conn)
            _first_conn = conn.execute("SELECT connector_id FROM external_connectors ORDER BY connector_id ASC LIMIT 1").fetchone()
            if _first_conn:
                _conn_svc.enqueue_outbox(
                    conn,
                    connector_id=str(_first_conn["connector_id"]),
                    idempotency_key=f"DRP-{snap_id}-{len(done)}",
                    payload={"event": "drp_approved", "snapshot_id": snap_id, "count": len(done), "items": [d["proposal_id"] for d in done]},
                )
        except Exception as exc:
            _LOG.warning("approve_drp_proposals enqueue_outbox failed: %s", exc)
        from backend.app.db.repositories.aps_schedule_repo import invalidate_active_schedule
        invalidate_active_schedule(conn, reason="sop.py")
        try:
            aps.recompute_aps_v3(conn, factory=factory, horizon_days=14, actor=actor, mode="keep_locked", take_snapshot=False)
        except Exception as exc:
            _LOG.warning("approve_drp_proposals recompute_aps_v3 failed: %s", exc)
    bump_write_version(conn)
    append_audit(
        conn,
        actor=actor,
        action_type="DRP建议单批量下发",
        target_obj=f"{len(done)}/{len(selected)} 条",
        before_val="待审批",
        after_val="；".join(f"{d['proposal_id']}({d['kind']} {d['qty']:,.0f})" for d in done[:5]) or "无",
        approval_status="已下发" if done else "未执行",
        notes=note or f"快照 {snap_id}；跳过 {len(skipped)} 条",
    )
    return {
        "approved": done,
        "skipped": skipped,
        "snapshot_id": snap_id,
        "plan": get_drp_plan(conn, factory=factory),
        "health": get_inventory_health_fn(conn, factory=factory),
    }




def _ensure_drp_transit_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS drp_transit_orders ("
        "transit_id TEXT PRIMARY KEY, "
        "proposal_id TEXT NOT NULL DEFAULT '', "
        "route_id TEXT NOT NULL DEFAULT '', "
        "sku_id TEXT NOT NULL, "
        "sku_name TEXT NOT NULL DEFAULT '', "
        "from_warehouse_code TEXT NOT NULL, "
        "to_warehouse_code TEXT NOT NULL, "
        "qty REAL NOT NULL DEFAULT 0, "
        "transit_days INTEGER NOT NULL DEFAULT 2, "
        "ship_date TEXT NOT NULL DEFAULT '', "
        "eta_date TEXT NOT NULL DEFAULT '', "
        "status TEXT NOT NULL DEFAULT 'in_transit', "
        "freight_yuan REAL NOT NULL DEFAULT 0, "
        "actor TEXT NOT NULL DEFAULT '', "
        "created_at TEXT NOT NULL DEFAULT '', "
        "received_at TEXT NOT NULL DEFAULT '', "
        "received_by TEXT NOT NULL DEFAULT '')"
    )


def list_drp_transit_orders(conn: sqlite3.Connection, *, status: str = "all") -> dict[str, Any]:
    """查询 DRP 在途调拨单列表与在途汇总。"""
    _ensure_drp_transit_table(conn)
    if status and status != "all":
        rows = conn.execute(
            "SELECT * FROM drp_transit_orders WHERE status = ? ORDER BY created_at DESC",
            (status,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM drp_transit_orders ORDER BY CASE WHEN status='in_transit' THEN 0 ELSE 1 END, created_at DESC"
        ).fetchall()
    items = [dict(r) for r in rows]
    in_transit_items = [x for x in items if x.get("status") == "in_transit"]
    received_items = [x for x in items if x.get("status") == "received"]
    return {
        "items": items,
        "summary": {
            "total": len(items),
            "in_transit_count": len(in_transit_items),
            "in_transit_qty": round(sum(float(x.get("qty") or 0.0) for x in in_transit_items), 1),
            "received_count": len(received_items),
            "total_freight_yuan": round(sum(float(x.get("freight_yuan") or 0.0) for x in items), 1),
        },
    }


def receive_drp_transit_order(
    conn: sqlite3.Connection,
    *,
    transit_id: str,
    actor: str = "收货仓管员",
) -> dict[str, Any]:
    """确认在途调拨单到货入库：扣减目的仓 in_transit，增加目的仓 on_hand。"""
    from backend.app.db.connection import now_iso

    _ensure_drp_transit_table(conn)
    row = conn.execute(
        "SELECT * FROM drp_transit_orders WHERE transit_id = ?",
        (transit_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"未找到在途调拨单：{transit_id}")
    order = dict(row)
    if order["status"] == "received":
        return {"ok": True, "already_received": True, "order": order}
    qty = float(order["qty"] or 0.0)
    sku_id = str(order["sku_id"])
    dst_wh = str(order["to_warehouse_code"])
    cols = set(__import__("backend.app.db.adapter", fromlist=["table_columns"]).table_columns(conn, "warehouse_sku_stock"))
    inventory_repo.receive_warehouse_in_transit(
        conn, dst_wh, sku_id, qty, has_in_transit_col=("in_transit" in cols)
    )
    ts = now_iso()
    inventory_repo.mark_drp_transit_received(conn, transit_id, received_at=ts, received_by=actor)
    bump_write_version(conn)
    append_audit(
        conn,
        actor=actor,
        action_type="DRP在途调拨收货",
        target_obj=transit_id,
        before_val=f"在途 {qty:,.0f} ({order['from_warehouse_code']}->{dst_wh})",
        after_val=f"已入库 {dst_wh} +{qty:,.0f}",
        approval_status="已收货",
        notes=f"SKU {sku_id} 到货确认",
    )
    order["status"] = "received"
    order["received_at"] = ts
    order["received_by"] = actor
    return {"ok": True, "already_received": False, "order": order}


_SKU_INV_PARAMS_ENSURED_DBS: set[str] = set()


def _ensure_sku_inv_params(conn: sqlite3.Connection) -> None:
    from backend.app.db.cache import get_conn_db_key, is_readonly_conn

    db_key = get_conn_db_key(conn)
    if db_key in _SKU_INV_PARAMS_ENSURED_DBS or is_readonly_conn(conn):
        return
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sku_inventory_params (
            sku_id TEXT PRIMARY KEY,
            reorder_mode TEXT NOT NULL DEFAULT 'min_max',
            moq_qty REAL NOT NULL DEFAULT 100.0,
            max_stock_days REAL NOT NULL DEFAULT 35.0,
            transfer_floor_days REAL NOT NULL DEFAULT 14.0,
            updated_by TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    _SKU_INV_PARAMS_ENSURED_DBS.add(db_key)


def get_inventory_workbench(
    conn: sqlite3.Connection,
    *,
    category: str = "all",
    search: str = "",
    health: str = "all",
    warehouse: str = "all",
    factory: str = "all",
    page: int = 1,
    page_size: int = 20,
    sort: str = "risk",
) -> dict[str, Any]:
    """10 万级 SKU 库存工作台：顶层品类宏观概览 + 服务端分页 SKU 列表（不向前端全量灌数据），
    提供任意数字白盒溯源字段与行内参数配置。"""
    _ensure_sku_inv_params(conn)
    _ensure_safety_schedule(conn)
    acceptance_ratio, acceptance_label = _resolve_acceptance_rule(conn)
    as_of_day = _as_of_day(conn)
    params: list[Any] = [as_of_day, as_of_day, factory or "all", factory or "all", warehouse or "all", warehouse or "all", acceptance_ratio]
    base_cte = """
        WITH agg AS (
            SELECT s.sku_id, s.sku_name, s.category, s.main_line, COALESCE(s.unit,'箱') AS unit,
                   COALESCE(s.status,'在售') AS sku_status,
                   COALESCE(s.demand_class,'AX') AS demand_class,
                   COALESCE(s.unit_price, 0) AS unit_price, COALESCE(s.unit_cost, 0) AS unit_cost,
                   COALESCE(s.pallet_qty, 50) AS pallet_qty,
                   SUM(COALESCE(ws.on_hand,0)) AS on_hand,
                   SUM(COALESCE(ws.in_transit,0)) AS in_transit,
                   SUM(COALESCE(
                       (SELECT ss.safety_stock_qty FROM safety_stock_schedules ss
                        WHERE ss.sku_id = ws.sku_id AND ss.warehouse_code = ws.warehouse_code
                          AND ss.effective_from <= ? AND ss.effective_to >= ?
                        ORDER BY ss.id DESC LIMIT 1),
                       ws.safety_stock, 0
                   )) AS safety_stock,
                   SUM(COALESCE(ws.avg_wk_demand,0)) AS avg_wk_demand,
                   MIN(COALESCE(ws.min_shelf_life_days, 90)) AS min_shelf_life_days,
                   MIN(CASE WHEN COALESCE(ws.total_shelf_life_days,0) > 0 THEN CAST(ws.min_shelf_life_days AS REAL) / ws.total_shelf_life_days ELSE 1.0 END) AS life_ratio,
                   CASE WHEN SUM(COALESCE(ws.avg_wk_demand,0)) > 0
                        THEN CAST(SUM(COALESCE(ws.on_hand,0)) AS REAL) / (SUM(COALESCE(ws.avg_wk_demand,0)) / 7.0)
                        ELSE 999.0 END AS dos_days,
                   MIN(CASE WHEN COALESCE(ws.avg_wk_demand,0) > 0
                        THEN CAST(ws.on_hand AS REAL) / (ws.avg_wk_demand / 7.0)
                        ELSE 999.0 END) AS min_wh_dos,
                   COUNT(DISTINCT ws.warehouse_code) AS wh_count
            FROM skus s
            JOIN warehouse_sku_stock ws ON ws.sku_id = s.sku_id
            WHERE (? = 'all' OR s.factory_code = ?)
              AND (? = 'all' OR ws.warehouse_code = ?)
            GROUP BY s.sku_id, s.sku_name, s.category, s.main_line, s.unit, s.status, s.demand_class, s.unit_price, s.unit_cost, s.pallet_qty
        ),
        tagged AS (
            SELECT agg.*,
              CASE
                WHEN sku_status = '停产' THEN 'discontinued'
                WHEN life_ratio < ? THEN 'expiry'
                WHEN on_hand < safety_stock OR dos_days < 7.0 OR min_wh_dos < 7.0 THEN 'shortage'
                WHEN dos_days < 14.0 THEN 'low'
                WHEN dos_days > 42.0 THEN 'overstock'
                ELSE 'healthy'
              END AS health_key
            FROM agg
        )
    """
    cur = conn.execute(
        base_cte
        + """
        SELECT COUNT(*) AS sku_count, SUM(on_hand) AS on_hand, SUM(in_transit) AS in_transit,
               SUM(safety_stock) AS safety_stock,
               SUM((on_hand + in_transit) * unit_cost) AS total_value,
               SUM(CASE WHEN health_key='shortage' THEN 1 ELSE 0 END) AS shortage_cnt,
               SUM(CASE WHEN health_key='low' THEN 1 ELSE 0 END) AS low_cnt,
               SUM(CASE WHEN health_key='healthy' THEN 1 ELSE 0 END) AS healthy_cnt,
               SUM(CASE WHEN health_key='overstock' THEN 1 ELSE 0 END) AS overstock_cnt,
               SUM(CASE WHEN health_key='expiry' THEN 1 ELSE 0 END) AS expiry_cnt,
               SUM(CASE WHEN health_key='discontinued' THEN 1 ELSE 0 END) AS discontinued_cnt
        FROM tagged
        """,
        params,
    ).fetchone()
    macro_raw = dict(cur) if cur else {}
    sku_count = int(macro_raw.get("sku_count") or 0)
    macro = {
        "sku_count": sku_count,
        "on_hand_qty": round(float(macro_raw.get("on_hand") or 0.0), 0),
        "in_transit_qty": round(float(macro_raw.get("in_transit") or 0.0), 0),
        "safety_stock_qty": round(float(macro_raw.get("safety_stock") or 0.0), 0),
        "stock_value_wan": round(float(macro_raw.get("total_value") or 0.0) / 10000.0, 1),
        "health": [
            {"key": "shortage", "label": "缺货断档", "count": int(macro_raw.get("shortage_cnt") or 0)},
            {"key": "low", "label": "偏低预警", "count": int(macro_raw.get("low_cnt") or 0)},
            {"key": "healthy", "label": "健康适中", "count": int(macro_raw.get("healthy_cnt") or 0)},
            {"key": "overstock", "label": "积压超储", "count": int(macro_raw.get("overstock_cnt") or 0)},
            {"key": "expiry", "label": "临期呆滞", "count": int(macro_raw.get("expiry_cnt") or 0)},
        ],
        "formula": f"在库+在途按仓汇总（含停产清库余量，安全线同步生效旺季分时段）；库存金额=∑((在库+在途)×单位成本)；主DOS=总在库÷(总周均需求÷7)（并列展示最紧缺分仓DOS）；健康度按 停产清库 / 临期({acceptance_label}) / 缺货(在库<安全线或DOS<7) / 偏低(<14天) / 积压(>42天) / 健康 互斥判定",
    }
    if int(macro_raw.get("discontinued_cnt") or 0) > 0:
        macro["health"].append({"key": "discontinued", "label": "停产清库", "count": int(macro_raw.get("discontinued_cnt") or 0)})
    macro["health"].sort(key=lambda x: ["shortage", "low", "healthy", "overstock", "expiry", "discontinued"].index(x["key"]))
    cat_rows = conn.execute(
        base_cte
        + """
        SELECT category, COUNT(*) AS sku_count, SUM(on_hand) AS on_hand, SUM(in_transit) AS in_transit,
               SUM((on_hand + in_transit) * unit_cost) AS value,
               SUM(CASE WHEN health_key IN ('shortage','expiry') THEN 1 ELSE 0 END) AS risk_cnt
        FROM tagged GROUP BY category ORDER BY risk_cnt DESC, value DESC
        """,
        params,
    ).fetchall()
    categories = [
        {
            "category": str(r["category"] or "其他"),
            "sku_count": int(r["sku_count"] or 0),
            "on_hand": round(float(r["on_hand"] or 0.0), 0),
            "in_transit": round(float(r["in_transit"] or 0.0), 0),
            "value_wan": round(float(r["value"] or 0.0) / 10000.0, 1),
            "risk_count": int(r["risk_cnt"] or 0),
        }
        for r in cat_rows
    ]

    where: list[str] = []
    qparams: list[Any] = list(params)
    if category and category != "all":
        where.append("category = ?")
        qparams.append(category)
    kw = (search or "").strip()
    if kw:
        where.append("(LOWER(sku_id) LIKE ? OR LOWER(sku_name) LIKE ?)")
        like = f"%{kw.lower()}%"
        qparams.extend([like, like])
    if health and health != "all":
        where.append("health_key = ?")
        qparams.append(health)
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    total_row = conn.execute(base_cte + f"SELECT COUNT(*) AS c FROM tagged{where_sql}", qparams).fetchone()
    total = int(total_row["c"] if total_row else 0)
    ps = max(1, min(100, int(page_size)))
    pg = max(1, int(page))
    offset = (pg - 1) * ps
    order_sql = " ORDER BY CASE health_key WHEN 'shortage' THEN 0 WHEN 'expiry' THEN 1 WHEN 'low' THEN 2 WHEN 'overstock' THEN 3 WHEN 'discontinued' THEN 5 ELSE 4 END, dos_days ASC, sku_id ASC"
    list_params = list(qparams) + [ps, offset]
    rows = conn.execute(
        base_cte
        + f"""
        SELECT t.*, COALESCE(p.reorder_mode,'min_max') AS reorder_mode, COALESCE(p.moq_qty, 100.0) AS moq_qty,
               COALESCE(p.max_stock_days, 35.0) AS max_stock_days, COALESCE(p.transfer_floor_days, 14.0) AS transfer_floor_days,
               COALESCE(p.updated_by,'') AS params_updated_by, COALESCE(p.updated_at,'') AS params_updated_at
        FROM (SELECT * FROM tagged{where_sql}) t
        LEFT JOIN sku_inventory_params p ON p.sku_id = t.sku_id
        ORDER BY CASE t.health_key WHEN 'shortage' THEN 0 WHEN 'expiry' THEN 1 WHEN 'low' THEN 2 WHEN 'overstock' THEN 3 ELSE 4 END,
                 t.dos_days ASC, t.sku_id ASC
        LIMIT ? OFFSET ?
        """,
        list_params,
    ).fetchall()
    items = []
    for r in rows:
        oh, it, ss, cost, price = float(r["on_hand"] or 0), float(r["in_transit"] or 0), float(r["safety_stock"] or 0), float(r["unit_cost"] or 0), float(r["unit_price"] or 0)
        items.append(
            {
                "sku_id": str(r["sku_id"]),
                "sku_name": str(r["sku_name"]),
                "category": str(r["category"]),
                "main_line": str(r["main_line"] or ""),
                "unit": str(r["unit"] or "箱"),
                "demand_class": str(r["demand_class"] or ""),
                "on_hand": round(oh, 0),
                "in_transit": round(it, 0),
                "safety_stock": round(ss, 0),
                "avg_wk_demand": round(float(r["avg_wk_demand"] or 0.0), 1),
                "dos_days": round(float(r["dos_days"] or 0.0), 1),
                "min_wh_dos": round(float(r["min_wh_dos"] or 0.0), 1),
                "min_shelf_life_days": int(r["min_shelf_life_days"] or 0),
                "life_ratio_pct": round(float(r["life_ratio"] or 1.0) * 100.0, 1),
                "wh_count": int(r["wh_count"] or 0),
                "sku_status": str(r["sku_status"] or "在售"),
                "is_discontinued": str(r["sku_status"] or "在售") == "停产",
                "health_key": str(r["health_key"]),
                "health_label": {"shortage": "缺货断档", "low": "偏低预警", "healthy": "健康适中", "overstock": "积压超储", "expiry": "临期呆滞", "discontinued": "停产清库"}.get(str(r["health_key"]), "健康适中"),
                "unit_price": price,
                "unit_cost": cost,
                "stock_value_yuan": round((oh + it) * cost, 0),
                "pallet_qty": int(r["pallet_qty"] or 50),
                "reorder_mode": str(r["reorder_mode"]),
                "moq_qty": float(r["moq_qty"]),
                "max_stock_days": float(r["max_stock_days"]),
                "transfer_floor_days": float(r["transfer_floor_days"]),
                "updated_by": str(r["params_updated_by"] or ""),
                "updated_at": str(r["params_updated_at"] or ""),
                "whitebox": {
                    "on_hand": f"Σ各分仓在库 = {oh:,.0f} {r['unit']}",
                    "in_transit": f"Σ各分仓在途 = {it:,.0f} {r['unit']}",
                    "safety_stock": f"Σ各分仓安全库存 = {ss:,.0f} {r['unit']}",
                    "dos_days": f"总在库 {oh:,.0f} ÷ (总周均需求 {float(r['avg_wk_demand'] or 0):,.1f} ÷ 7) = {float(r['dos_days'] or 0):.1f} 天（最紧缺分仓 DOS {float(r['min_wh_dos'] or 0):.1f} 天）",
                    "stock_value_yuan": f"(在库 {oh:,.0f} + 在途 {it:,.0f}) × 单位成本 ¥{cost:,.2f} = ¥{(oh + it) * cost:,.0f}",
                    "safety_stock_formula": "安全库存 = 目标覆盖天数 × 日均需求（可切换覆盖天数/箱数/服务水平；旺季可设分时段）",
                },
            }
        )
    return {
        "macro": macro,
        "categories": categories,
        "items": items,
        "pagination": {"page": pg, "page_size": ps, "total": total, "total_pages": max(1, int(math.ceil(total / ps))), "has_more": offset + len(items) < total},
        "filters": {"category": category, "search": kw, "health": health, "warehouse": warehouse, "factory": factory},
    }


def get_sku_workbench_detail(
    conn: sqlite3.Connection,
    sku_id: str,
    *,
    prepare_batches_fn: Callable[[sqlite3.Connection], None] | None = None,
) -> dict[str, Any]:
    """L3 下钻：单个 SKU 的 分仓 × 效期批次 明细与可调参数/分时段安全库存。"""
    _ensure_sku_inv_params(conn)
    sid = sku_id.strip().upper()
    sku = conn.execute("SELECT * FROM skus WHERE sku_id = ?", (sid,)).fetchone()
    if sku is None:
        raise ValueError(f"未找到商品 {sid}")
    if prepare_batches_fn is not None:
        prepare_batches_fn(conn)
    acceptance_ratio, _ = _resolve_acceptance_rule(conn)
    as_of_dt = date.fromisoformat(_as_of_day(conn))
    schedules = active_safety_schedules(conn)
    real_batch_rows = conn.execute(
        """
        SELECT * FROM finished_goods_batches
        WHERE sku_id = ? AND status NOT IN ('已耗尽', '已拒收') AND COALESCE(remaining_qty, 0) > 0
        ORDER BY expiry_date ASC, production_date ASC, batch_no ASC
        """,
        (sid,),
    ).fetchall()
    batches_by_wh: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for b in real_batch_rows:
        wh_c = str(b["warehouse_code"] or "")
        tot_d = max(1, int(b["total_shelf_life_days"] or sku["shelf_life_days"] or 180))
        try:
            exp_dt = date.fromisoformat(str(b["expiry_date"])[:10])
            rem_d = (exp_dt - as_of_dt).days
        except ValueError:
            rem_d = tot_d
        ratio = max(0.0, rem_d / tot_d)
        batches_by_wh[wh_c].append(
            {
                "batch_id": str(b["batch_no"]),
                "batch_no": str(b["batch_no"]),
                "mo_id": str(b["mo_id"] or ""),
                "production_date": str(b["production_date"] or ""),
                "expiry_date": str(b["expiry_date"] or ""),
                "qty": round(float(b["remaining_qty"] or 0.0), 1),
                "remaining_days": int(rem_d),
                "shelf_life_pct": round(ratio * 100.0, 1),
                "status": str(b["status"] or "已放行"),
                "near_expiry": bool(ratio < acceptance_ratio),
                "is_real_batch": True,
            }
        )
    wh_rows = conn.execute(
        "SELECT ws.*, w.warehouse_name, w.role FROM warehouse_sku_stock ws LEFT JOIN warehouses w ON w.warehouse_code = ws.warehouse_code WHERE ws.sku_id = ? ORDER BY ws.warehouse_code",
        (sid,),
    ).fetchall()
    levels = []
    for r in wh_rows:
        wcode = str(r["warehouse_code"])
        sched = schedules.get((sid, wcode))
        base_ss = float(r["safety_stock"] or 0.0)
        eff_ss = float(sched["safety_stock_qty"]) if sched else base_ss
        oh = float(r["on_hand"] or 0.0)
        wk = float(r["avg_wk_demand"] or 0.0)
        daily = wk / 7.0 if wk > 0 else 0.0
        total_life = max(1, int(r["total_shelf_life_days"] or 180))
        rem_life = int(r["min_shelf_life_days"] or 90)
        batches = batches_by_wh.get(wcode, [])
        levels.append(
            {
                "warehouse_code": str(r["warehouse_code"]),
                "warehouse_name": str(r["warehouse_name"] or r["warehouse_code"]),
                "role": str(r["role"] or ""),
                "on_hand": round(oh, 0),
                "in_transit": round(float(r["in_transit"] or 0.0), 0),
                "safety_stock_base": round(base_ss, 0),
                "safety_stock": round(eff_ss, 0),
                "avg_wk_demand": round(wk, 1),
                "dos_days": round(oh / daily, 1) if daily > 0 else 99.0,
                "min_shelf_life_days": rem_life,
                "total_shelf_life_days": total_life,
                "safety_schedule": (
                    {"effective_from": str(sched["effective_from"]), "effective_to": str(sched["effective_to"]), "safety_stock_qty": eff_ss, "reason": str(sched["reason"] or "")}
                    if sched
                    else None
                ),
                "batches": batches,
            }
        )
    p = conn.execute("SELECT * FROM sku_inventory_params WHERE sku_id = ?", (sid,)).fetchone()
    return {
        "sku": {"sku_id": sid, "sku_name": str(sku["sku_name"]), "category": str(sku["category"]), "unit": str(sku["unit"] or "箱"), "pallet_qty": int(sku["pallet_qty"] or 50), "unit_price": float(sku["unit_price"] or 0), "unit_cost": float(sku["unit_cost"] or 0)},
        "levels": levels,
        "params": {
            "reorder_mode": str(p["reorder_mode"]) if p else "min_max",
            "moq_qty": float(p["moq_qty"]) if p else 100.0,
            "max_stock_days": float(p["max_stock_days"]) if p else 35.0,
            "transfer_floor_days": float(p["transfer_floor_days"]) if p else 14.0,
            "updated_by": str(p["updated_by"]) if p else "",
            "updated_at": str(p["updated_at"]) if p else "",
        },
        "all_schedules": [
            {"warehouse_code": wc, **{k: v for k, v in sch.items() if k in ("effective_from", "effective_to", "safety_stock_qty", "reason")}}
            for (s_id, wc), sch in schedules.items() if s_id == sid
        ],
    }


def update_sku_inventory_params(
    conn: sqlite3.Connection,
    *,
    sku_id: str,
    reorder_mode: str | None = None,
    moq_qty: float | None = None,
    max_stock_days: float | None = None,
    transfer_floor_days: float | None = None,
    actor: str = "库存计划员",
) -> dict[str, Any]:
    """行内配置补货模式 / MOQ / 最大库容天数 / 调出保底天数，持久化并留痕。"""
    _ensure_sku_inv_params(conn)
    sid = sku_id.strip().upper()
    sku = conn.execute("SELECT sku_id, sku_name FROM skus WHERE sku_id = ?", (sid,)).fetchone()
    if sku is None:
        raise ValueError(f"未找到商品 {sid}")
    cur = conn.execute("SELECT * FROM sku_inventory_params WHERE sku_id = ?", (sid,)).fetchone()
    base = dict(cur) if cur else {"reorder_mode": "min_max", "moq_qty": 100.0, "max_stock_days": 35.0, "transfer_floor_days": 14.0}
    mode = (reorder_mode or base["reorder_mode"] or "min_max").strip()
    if mode not in ("min_max", "rop_qty", "dos_cover", "lot_for_lot"):
        raise ValueError("不支持的补货模式")
    try:
        moq = round(float(moq_qty if moq_qty is not None else base["moq_qty"]), 0)
        max_days = round(float(max_stock_days if max_stock_days is not None else base["max_stock_days"]), 1)
        floor_days = round(float(transfer_floor_days if transfer_floor_days is not None else base["transfer_floor_days"]), 1)
    except (TypeError, ValueError) as exc:
        raise ValueError("补货参数必须为合法数值") from exc
    if not (1 <= moq <= 100000):
        raise ValueError("MOQ 超出合理业务范围：须在 1 ~ 100,000 箱之间")
    if not (1 <= max_days <= 365):
        raise ValueError("最大库容天数超出合理业务范围：须在 1 ~ 365 天之间")
    if not (0 <= floor_days <= 180):
        raise ValueError("调出保底天数超出合理业务范围：须在 0 ~ 180 天之间")
    conn.execute(
        """
        INSERT INTO sku_inventory_params (sku_id, reorder_mode, moq_qty, max_stock_days, transfer_floor_days, updated_by, updated_at)
        VALUES (?,?,?,?,?,?,?)
        ON CONFLICT(sku_id) DO UPDATE SET reorder_mode=excluded.reorder_mode, moq_qty=excluded.moq_qty,
            max_stock_days=excluded.max_stock_days, transfer_floor_days=excluded.transfer_floor_days,
            updated_by=excluded.updated_by, updated_at=excluded.updated_at
        """,
        (sid, mode, moq, max_days, floor_days, actor, now_iso()),
    )
    bump_write_version(conn)
    append_audit(
        conn, actor=actor, action_type="行内调整库存补货参数", target_obj=f"{sid} ({sku['sku_name']})",
        before_val=f"{base['reorder_mode']} / MOQ {base['moq_qty']} / 最大库容 {base['max_stock_days']}天 / 调出保底 {base['transfer_floor_days']}天",
        after_val=f"{mode} / MOQ {moq} / 最大库容 {max_days}天 / 调出保底 {floor_days}天",
        approval_status="已生效", notes="库存工作台行内配置",
    )
    return get_sku_workbench_detail(conn, sid)


def auto_schedule_shortage_replenishment(
    conn: sqlite3.Connection,
    *,
    sku_id: str | None = None,
    warehouse_code: str | None = None,
    top_n: int = 5,
    actor: str = "计划主管",
    factory: str = "all",
) -> dict[str, Any]:
    """v14.2: 从产销平衡断货池一键生成补产工单并写入 APS 自动重排。"""
    from datetime import date, timedelta
    from backend.app.services import aps as aps_svc
    from backend.app.services import snapshots

    fac = (factory or "all").strip().upper()
    scope_all = fac in ("", "ALL")

    # 优先直读 active_aps_meta 避免写前重复全量排程计算（0.9s -> 1ms）
    before_load = 0.0
    before_jobs = 0
    try:
        meta_row = conn.execute(
            "SELECT load_pct, total_jobs FROM active_aps_meta ORDER BY id DESC LIMIT 1"
        ).fetchone()
    except Exception:
        meta_row = None
    if meta_row is not None:
        before_load = float(meta_row["load_pct"] or 0.0)
        before_jobs = int(meta_row["total_jobs"] or 0)
    else:
        before_ov = aps_svc.get_aps_overview(conn, factory="all", horizon_days=14)
        before_load = float((before_ov.get("active_plan") or {}).get("load_pct") or 0.0)
        before_jobs = int((before_ov.get("active_plan") or {}).get("total_jobs") or 0)

    params: list[Any] = []
    where = ["(w.on_hand + w.in_transit) < w.safety_stock"]
    if sku_id:
        where.append("w.sku_id = ?")
        params.append(sku_id.strip())
    if warehouse_code:
        where.append("w.warehouse_code = ?")
        params.append(warehouse_code.strip())
    if not scope_all:
        where.append("s.factory_code = ?")
        params.append(fac)

    rows = conn.execute(
        f"""
        SELECT w.sku_id, s.sku_name, s.main_line,
               SUM(CASE WHEN w.safety_stock - (w.on_hand + w.in_transit) > 0
                        THEN w.safety_stock - (w.on_hand + w.in_transit)
                        ELSE 0 END + w.avg_wk_demand * 0.5) AS repl_qty,
               COUNT(DISTINCT w.warehouse_code) AS wh_cnt
        FROM warehouse_sku_stock w
        JOIN skus s ON s.sku_id = w.sku_id
        WHERE {' AND '.join(where)}
        GROUP BY w.sku_id, s.sku_name, s.main_line
        ORDER BY repl_qty DESC
        LIMIT ?
        """,
        (*params, max(1, min(15, int(top_n)))),
    ).fetchall()

    # Fallback if specific SKU has no strict shortage in table
    if not rows and sku_id:
        fb = conn.execute(
            "SELECT sku_id, sku_name, main_line, factory_code FROM skus WHERE sku_id = ?",
            (sku_id.strip(),),
        ).fetchone()
        if fb and (scope_all or str(fb["factory_code"]).strip().upper() == fac):
            rows = [{
                "sku_id": fb["sku_id"],
                "sku_name": fb["sku_name"],
                "main_line": fb["main_line"],
                "repl_qty": 800.0,
                "wh_cnt": 1,
            }]

    line_map = {
        str(r["line_code"]): dict(r)
        for r in conn.execute(
            "SELECT line_code, line_name, factory_code, net_rate FROM production_lines"
        ).fetchall()
        if scope_all or str(r["factory_code"]).strip().upper() == fac
    }
    as_of_row = conn.execute("SELECT as_of_date FROM enterprise_config WHERE id = 1").fetchone()
    base_d = date.fromisoformat(str(as_of_row["as_of_date"])[:10]) if as_of_row and as_of_row["as_of_date"] else date(2026, 12, 7)

    # 已有未开工 MO-REPL 工单按 SKU（及工厂）累计占用，缺口数量先扣减，避免重复 170% 补货
    existing_rows = conn.execute(
        "SELECT sku_id, SUM(plan_qty) AS qty FROM work_orders WHERE mo_id LIKE 'MO-REPL-%'"
        + (" AND factory_code = ?" if not scope_all else "")
        + " GROUP BY sku_id",
        (fac,) if not scope_all else (),
    ).fetchall()
    existing_repl = {str(r["sku_id"]): float(r["qty"] or 0.0) for r in existing_rows}

    # 写库前采集主线计划快照，支持一键无损回滚
    snapshots.create_snapshot(
        conn,
        domain="plan_bundle",
        action_label=f"断货一键补产：候选 {len(rows)} 单（{fac}）",
        target_ref=f"shortage-replen:{fac}",
        actor=actor,
    )

    created: list[dict[str, Any]] = []
    for idx, r in enumerate(rows, 1):
        sid = str(r["sku_id"])
        sname = str(r["sku_name"])
        lc = str(r["main_line"] or master_repo.get_default_line_code(conn))
        linfo = line_map.get(lc) or next(iter(line_map.values())) if line_map else None
        if linfo is None:
            continue
        lc = str(linfo["line_code"])
        line_name = str(linfo.get("line_name") or lc)
        line_factory = str(linfo.get("factory_code") or master_repo.get_default_factory_code(conn))
        rate = max(float(linfo.get("net_rate") or 90.0), 40.0)
        raw_repl = float(r["repl_qty"] or 0.0)
        net_repl = raw_repl - existing_repl.get(sid, 0.0)
        # 已有在制 MO-REPL 工单已基本覆盖缺口（余量 5% 或 1 箱以内，含取整误差）视为已覆盖，
        # 避免把可忽略的残差按最小 MOQ 又重复生成一张补产工单
        if net_repl <= max(1.0, 0.05 * raw_repl):
            continue
        qty = round(max(300.0, min(2200.0, net_repl)), 0)
        hours = round(max(3.0, min(14.0, qty / rate)), 1)
        due_d = (base_d + timedelta(days=min(12, 5 + (idx % 6)))).isoformat()
        mo_id = f"MO-REPL-{base_d.strftime('%m%d')}-{uuid.uuid4().hex[:8].upper()}-{idx:02d}"

        # 权威齐套评估：按真实 BOM 展算并扣减同窗口已有占用量，如实回填齐套态/缺料明细/物料缺口
        kitting: dict[str, Any] = {
            "kitting_status": "缺料",
            "shortage_detail": "",
            "missing_materials": [],
            "max_gap_ratio": 0.0,
            "mat_demand_total": 0.0,
            "mat_gap_total": 0.0,
        }
        try:
            from backend.app.core import hooks
            _eval = hooks.get_hook("aps.evaluate_wo_kitting")
            if callable(_eval):
                res_k = _eval(conn, sid, qty, exclude_mo_id=None, applied_alt_rules=None, due_date=due_d)
                if isinstance(res_k, dict):
                    for _k in kitting:
                        if res_k.get(_k) is not None:
                            kitting[_k] = res_k[_k]
            if not isinstance(kitting["missing_materials"], list):
                kitting["missing_materials"] = []
        except Exception:
            # 评估函数暂不可用时保守标缺料，绝不硬写“齐套”
            kitting["kitting_status"] = "缺料"

        notes = f"断货闭环一键补产（来源：{actor}，覆盖 {int(r['wh_cnt'])} 仓缺口；缺料：{kitting['shortage_detail'] or '无'}）"
        from backend.app.db.repositories import work_order_repo
        work_order_repo.insert_work_order(
            conn,
            {
                "mo_id": mo_id,
                "sku_id": sid,
                "sku_name": sname,
                "line_code": lc,
                "line_name": line_name,
                "factory_code": line_factory,
                "plan_qty": qty,
                "plan_hours": hours,
                "setup_hours": 0.5,
                "net_rate": rate,
                "due_date": due_d,
                "priority": "加急补产",
                "is_frozen": 0,
                "kitting_status": kitting["kitting_status"],
                "shortage_detail": kitting["shortage_detail"],
                "mat_demand_total": kitting["mat_demand_total"],
                "mat_gap_total": kitting["mat_gap_total"],
                "max_gap_ratio": kitting["max_gap_ratio"],
                "notes": notes,
            },
        )
        append_audit(
            conn,
            actor=actor,
            action_type="断货闭环一键补产",
            target_obj=f"{mo_id} / {sid}",
            before_val=f"安全库存缺口约 {net_repl:.0f} 箱（已扣减在制补产工单）",
            after_val=f"补产工单 {qty:.0f} 箱 · 齐套态 {kitting['kitting_status']}",
            approval_status="已生效",
            notes=f"来源：{actor}，覆盖 {int(r['wh_cnt'])} 仓缺口；缺料明细：{kitting['shortage_detail'] or '无'}",
        )
        created.append({
            "mo_id": mo_id,
            "sku_id": sid,
            "sku_name": sname,
            "line_code": lc,
            "line_name": line_name,
            "factory_code": line_factory,
            "plan_qty": qty,
            "plan_hours": hours,
            "due_date": due_d,
            "kitting_status": kitting["kitting_status"],
            "missing_materials": kitting["missing_materials"],
        })

    from backend.app.db.repositories.aps_schedule_repo import invalidate_active_schedule
    invalidate_active_schedule(conn, reason="sop.py")
    bump_write_version(conn)

    after_ov = aps_svc.get_aps_overview(conn, factory="all", horizon_days=14)
    after_ap = after_ov.get("active_plan") or {}
    return {
        "created_count": len(created),
        "created_orders": created,
        "before_load_pct": round(before_load, 1),
        "after_load_pct": round(float(after_ap.get("load_pct") or before_load), 1),
        "before_total_jobs": before_jobs,
        "after_total_jobs": int(after_ap.get("total_jobs") or before_jobs),
        "after_otd_pct": round(float(after_ap.get("otd_pct") or 0.0), 1),
    }
