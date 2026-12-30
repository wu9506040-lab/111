"""WP-05 运行时批次保质期、原料 FEFO、QMS 隔离全拦截与真实齐套服务（v15.1 Stage 3）。

设计目标：
- get_usable_inventory: 唯一权威可用库存入口（剔除 QMS 隔离与过期批次；成品按渠道效期过滤；原料严格 FEFO；在途按 ETA-缓冲计入）；
- allocate_material_fefo: 严格按到期日升序分配原料批次；
- evaluate_wo_kitting: 消灭假缺料（在途覆盖 effective_gap=0）、QMS 隔离全拦全部受影响 MO、消灭开工日<ETA 冲突；
- evaluate_aps_shelf_life_risks & solve_with_shelf_life_check: CP-SAT 软约束防 INFEASIBLE，效期超红线剥离成 3 选项分支；
- scan_near_expiry_branches: 扫描临期批次并生成处置分支（调拨 > 促销 > 停补产）。
"""

from __future__ import annotations

import logging
_LOG = logging.getLogger(__name__)

import sqlite3
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from backend.app.db.connection import now_iso
from backend.app.db.migrations import ensure_v15_stage3_schema


def _as_of_date(conn: sqlite3.Connection, as_of: str | None = None) -> date:
    if as_of:
        try:
            return date.fromisoformat(str(as_of)[:10])
        except ValueError as _exc:
            _LOG.debug("ignored non-fatal error in services/inventory_truth.py:29: %s", _exc)
    from backend.app.db.connection import get_as_of_date_obj

    return get_as_of_date_obj(conn)


from backend.app.core.utils import load_policy_dict as _load_policy


def _get_channel_min_ratio(conn: sqlite3.Connection, channel: str | None) -> float:
    if not channel:
        return 0.0
    try:
        from backend.app.services import shelf_life

        shelf_life.ensure_channel_shelf_life_rules_table(conn)
        rows = conn.execute(
            "SELECT channel_name, min_remaining_ratio FROM channel_shelf_life_rules ORDER BY LENGTH(channel_name) DESC"
        ).fetchall()
        ch = str(channel).strip()
        for r in rows:
            if str(r["channel_name"]) == ch:
                return float(r["min_remaining_ratio"] or 0.0)
        for r in rows:
            if str(r["channel_name"]) in ch or ch in str(r["channel_name"]):
                return float(r["min_remaining_ratio"] or 0.0)
    except Exception as exc:
        _LOG.warning("channel_shelf_life_rules lookup failed for channel=%s; defaulting to 0.5: %s", ch, exc)
    return 0.5


_LOTS_SEEDED_DBS: set[str] = set()


def _truth_db_key(conn: Any) -> str:
    from backend.app.db.cache import get_conn_db_key

    return get_conn_db_key(conn)


def ensure_material_lots_seeded(conn: sqlite3.Connection, *, as_of: str | None = None) -> int:
    """幂等初始化原料 FEFO 批次台账（先查内存集合再探测 query_only，消除 625 次无谓 PRAGMA）。"""
    db_key = _truth_db_key(conn)
    if db_key in _LOTS_SEEDED_DBS:
        return 0
    from backend.app.db.cache import is_readonly_conn

    if is_readonly_conn(conn):
        return 0
    from backend.app.services import aps_enterprise_constraints

    db_key = _truth_db_key(conn)
    if db_key in _LOTS_SEEDED_DBS:
        return 0
    ensure_v15_stage3_schema(conn)
    aps_enterprise_constraints.ensure_v13_tables(conn)
    from backend.app.db.adapter import table_columns
    existing = int(conn.execute("SELECT COUNT(*) AS c FROM material_lots").fetchone()["c"])
    try:
        cols = set(table_columns(conn, "material_lots"))
        if cols and "data_source" not in cols:
            conn.execute("ALTER TABLE material_lots ADD COLUMN data_source TEXT NOT NULL DEFAULT 'real'")
    except Exception as exc:
        _LOG.debug("material_lots data_source col skipped: %s", exc)
    if existing > 0:
        _LOTS_SEEDED_DBS.add(db_key)
        return 0
    try:
        for _k in ("onboarding:mode", "tenant:workspace_mode"):
            _r = conn.execute("SELECT val FROM system_kv WHERE k = ?", (_k,)).fetchone()
            if _r and str(_r[0] or "").strip().lower() == "blank":
                _LOTS_SEEDED_DBS.add(db_key)
                return 0
    except Exception as exc:
        _LOG.debug("material_lots blank mode check skipped: %s", exc)

    base_dt = _as_of_date(conn, as_of)
    ts = now_iso()

    qms_holds: dict[str, list[dict[str, Any]]] = defaultdict(list)
    try:
        for r in conn.execute("SELECT * FROM qms_quality_holds WHERE status = 'QUARANTINED'").fetchall():
            qms_holds[str(r["item_code"])].append(dict(r))
    except Exception as exc:
        _LOG.warning("qms_quality_holds lookup failed; proceeding with empty quarantine map: %s", exc)

    mats = conn.execute("SELECT material_id, material_name, material_type, on_hand FROM material_inventory").fetchall()
    rows: list[tuple[Any, ...]] = []
    for m in mats:
        mid = str(m["material_id"])
        on_hand = max(0.0, float(m["on_hand"] or 0.0))
        if on_hand <= 0:
            continue
        is_cold = any(k in str(m["material_name"] or "") for k in ("乳", "奶", "馅", "汁", "酱", "果"))
        stype = "cold" if is_cold else "ambient"

        holds = qms_holds.get(mid) or []
        hold_total = 0.0
        for h in holds:
            hq = min(on_hand, max(0.0, float(h.get("quarantine_qty") or 0.0)))
            hold_total += hq
            rows.append((
                f"MLOT-{mid}-QMS-{h.get('hold_id', '01')}",
                mid,
                str(h.get("batch_no") or f"LOT-{mid}-QMS"),
                "DG-RM",
                (base_dt - timedelta(days=5)).isoformat(),
                (base_dt + timedelta(days=90)).isoformat(),
                round(hq, 1),
                "quarantined",
                stype,
                ts,
            ))

        rem = max(0.0, on_hand - hold_total)
        early_qty = round(rem * 0.35, 1)
        fresh_qty = round(max(0.0, rem - early_qty), 1)
        if early_qty > 0:
            rows.append((
                f"MLOT-{mid}-A",
                mid,
                f"LOT-{mid}-EARLY",
                "DG-RM",
                (base_dt - timedelta(days=45)).isoformat(),
                (base_dt + timedelta(days=25 if is_cold else 40)).isoformat(),
                early_qty,
                "released",
                stype,
                ts,
            ))
        if fresh_qty > 0:
            rows.append((
                f"MLOT-{mid}-B",
                mid,
                f"LOT-{mid}-FRESH",
                "DG-RM",
                (base_dt - timedelta(days=7)).isoformat(),
                (base_dt + timedelta(days=120 if is_cold else 240)).isoformat(),
                fresh_qty,
                "released",
                stype,
                ts,
            ))

    if rows:
        conn.executemany(
            """
            INSERT OR IGNORE INTO material_lots
            (lot_id, material_id, batch_no, warehouse_code, mfg_date, expire_date, qty, qc_status, storage_type, updated_at, data_source)
            VALUES (?,?,?,?,?,?,?,?,?,?, 'demo_seed')
            """,
            rows,
        )
    return len(rows)


def get_usable_inventory(
    conn: sqlite3.Connection,
    item_id: str,
    item_type: str = "material",
    warehouse_code: str = "all",
    *,
    as_of: str | None = None,
    horizon_weeks: int = 8,
    channel: str | None = None,
    need_date: str | None = None,
) -> dict[str, Any]:
    ensure_material_lots_seeded(conn, as_of=as_of)
    pol = _load_policy(conn)
    base_dt = _as_of_date(conn, as_of)
    as_of_str = base_dt.isoformat()
    buf_ambient = max(0, int(pol.get("in_transit_buffer_days_ambient", 1)))
    buf_cold = max(0, int(pol.get("in_transit_buffer_days_cold", 2)))

    if item_type == "fg":
        ch_ratio = _get_channel_min_ratio(conn, channel)
        wh_sql = "" if warehouse_code in ("", "all") else " AND warehouse_code = ?"
        wh_params: tuple[Any, ...] = () if warehouse_code in ("", "all") else (warehouse_code,)
        lots = conn.execute(
            f"""
            SELECT * FROM inventory_lots
            WHERE sku_id = ? {wh_sql}
            ORDER BY expire_date ASC
            """,
            (item_id, *wh_params),
        ).fetchall()
        usable_lots: list[dict[str, Any]] = []
        expired_qty = 0.0
        quarantined_qty = 0.0
        rejected_channel_qty = 0.0
        for r in lots:
            q = max(0.0, float(r["qty"] or 0.0))
            qst = str(r["qc_status"] or "released").lower()
            if qst in ("qc_hold", "hold", "quarantined", "待检", "隔离"):
                quarantined_qty += q
                continue
            try:
                mfg_dt = date.fromisoformat(str(r["mfg_date"])[:10])
                exp_dt = date.fromisoformat(str(r["expire_date"])[:10])
            except ValueError:
                continue
            if exp_dt <= base_dt:
                expired_qty += q
                continue
            total_d = max(1, (exp_dt - mfg_dt).days)
            rem_d = max(0, (exp_dt - base_dt).days)
            rem_ratio = rem_d / total_d
            if ch_ratio > 0 and rem_ratio < ch_ratio:
                rejected_channel_qty += q
                continue
            usable_lots.append({
                "lot_id": str(r["lot_id"]),
                "batch_no": str(r["lot_no"]),
                "expire_date": str(r["expire_date"])[:10],
                "remaining_days": rem_d,
                "remaining_ratio": round(rem_ratio, 3),
                "qty": round(q, 1),
            })
        return {
            "item_id": item_id,
            "item_type": "fg",
            "usable_onhand": round(sum(x["qty"] for x in usable_lots), 1),
            "quarantined_qty": round(quarantined_qty, 1),
            "expired_qty": round(expired_qty, 1),
            "rejected_channel_qty": round(rejected_channel_qty, 1),
            "valid_in_transit": 0.0,
            "channel_min_ratio": ch_ratio,
            "usable_lots": usable_lots,
        }

    # 原料口径
    mat_row = conn.execute("SELECT * FROM material_inventory WHERE material_id = ?", (item_id,)).fetchone()
    raw_onhand = float(mat_row["on_hand"] or 0.0) if mat_row else 0.0
    in_transit = float(mat_row["in_transit"] or 0.0) if mat_row else 0.0
    eta_date = str(mat_row["eta_date"] or "")[:10] if mat_row else ""

    qms_row = conn.execute(
        "SELECT COALESCE(SUM(quarantine_qty), 0) AS q FROM qms_quality_holds WHERE item_code = ? AND status = 'QUARANTINED'",
        (item_id,),
    ).fetchone()
    qms_qty = float(qms_row["q"] or 0.0) if qms_row else 0.0

    lots = conn.execute(
        "SELECT * FROM material_lots WHERE material_id = ? ORDER BY expire_date ASC",
        (item_id,),
    ).fetchall()
    usable_lots = []
    expired_qty = 0.0
    quarantined_qty = 0.0
    is_cold = False
    for r in lots:
        q = max(0.0, float(r["qty"] or 0.0))
        if str(r["storage_type"]) == "cold":
            is_cold = True
        qst = str(r["qc_status"] or "released").lower()
        if qst in ("quarantined", "qc_hold", "hold", "隔离"):
            quarantined_qty += q
            continue
        exp_str = str(r["expire_date"])[:10]
        try:
            exp_dt = date.fromisoformat(exp_str)
        except ValueError:
            continue
        if exp_dt <= base_dt:
            expired_qty += q
            continue
        usable_lots.append({
            "lot_id": str(r["lot_id"]),
            "batch_no": str(r["batch_no"]),
            "expire_date": exp_str,
            "remaining_days": (exp_dt - base_dt).days,
            "qty": round(q, 1),
        })

    if lots:
        usable_onhand = round(sum(x["qty"] for x in usable_lots), 1)
    else:
        usable_onhand = round(max(0.0, raw_onhand - qms_qty), 1)

    buf_days = buf_cold if is_cold else buf_ambient
    valid_in_transit = 0.0
    if in_transit > 0 and eta_date:
        try:
            eta_dt = date.fromisoformat(eta_date)
            if need_date:
                nd = date.fromisoformat(str(need_date)[:10])
                if eta_dt <= (nd - timedelta(days=buf_days)):
                    valid_in_transit = in_transit
            else:
                horizon_end = base_dt + timedelta(days=max(7, int(horizon_weeks) * 7) - buf_days)
                if eta_dt <= horizon_end:
                    valid_in_transit = in_transit
        except ValueError:
            valid_in_transit = 0.0

    return {
        "item_id": item_id,
        "item_type": "material",
        "as_of": as_of_str,
        "raw_onhand": round(raw_onhand, 1),
        "usable_onhand": round(max(0.0, usable_onhand - max(0.0, qms_qty - quarantined_qty)), 1),
        "quarantined_qty": round(max(quarantined_qty, qms_qty), 1),
        "expired_qty": round(expired_qty, 1),
        "in_transit": round(in_transit, 1),
        "valid_in_transit": round(valid_in_transit, 1),
        "eta_date": eta_date,
        "buffer_days": buf_days,
        "usable_lots": usable_lots,
    }


def allocate_material_fefo(
    conn: sqlite3.Connection,
    material_id: str,
    required_qty: float,
    *,
    as_of: str | None = None,
    remaining_lot_pool: dict[str, float] | None = None,
) -> dict[str, Any]:
    """严格按到期日升序（FEFO）分配原料批次，跳过隔离与过期批次；支持跨工单共享批次余量池（#038）。"""
    inv = get_usable_inventory(conn, material_id, "material", as_of=as_of)
    need = max(0.0, float(required_qty or 0.0))
    rem = need
    allocations: list[dict[str, Any]] = []
    for lot in inv["usable_lots"]:
        if rem <= 1e-6:
            break
        lid = str(lot["lot_id"])
        lot_avail = float(lot["qty"])
        if remaining_lot_pool is not None:
            if lid not in remaining_lot_pool:
                remaining_lot_pool[lid] = lot_avail
            lot_avail = max(0.0, remaining_lot_pool[lid])
        take = min(rem, lot_avail)
        take_rounded = round(take, 1)
        if take <= 0 or take_rounded <= 0:
            continue
        if remaining_lot_pool is not None:
            remaining_lot_pool[lid] = max(0.0, remaining_lot_pool[lid] - take)
        allocations.append({
            "lot_id": lid,
            "batch_no": lot["batch_no"],
            "expire_date": lot["expire_date"],
            "remaining_days": lot["remaining_days"],
            "allocated_qty": take_rounded,
        })
        rem -= take
    allocated_total = round(sum(a["allocated_qty"] for a in allocations), 1)
    return {
        "material_id": material_id,
        "required_qty": round(need, 1),
        "allocated_total": allocated_total,
        "shortage_qty": round(max(0.0, rem), 1),
        "allocations": allocations,
    }


def evaluate_wo_kitting(
    conn: sqlite3.Connection,
    *,
    factory: str = "all",
    as_of: str | None = None,
) -> dict[str, Any]:
    """统一权威齐套评估：消除在途假缺料、QMS 隔离全拦全部受影响 MO、消灭开工日<ETA 冲突、输出 FEFO 领料单。"""
    ensure_material_lots_seeded(conn, as_of=as_of)
    base_dt = _as_of_date(conn, as_of)
    pol = _load_policy(conn)
    buf_default = max(0, int(pol.get("in_transit_buffer_days_ambient", 1)))
    fac = (factory or "all").strip() or "all"

    # 1. QMS 隔离物料全集（#074: 按 item_code 做 SUM 聚合，防止多笔隔离单覆盖前值）
    qms_by_mat: dict[str, dict[str, Any]] = {}
    for r in conn.execute("SELECT * FROM qms_quality_holds WHERE status = 'QUARANTINED'").fetchall():
        ic = str(r["item_code"])
        if ic not in qms_by_mat:
            qms_by_mat[ic] = dict(r)
            qms_by_mat[ic]["quarantine_qty"] = float(r["quarantine_qty"] or 0.0)
        else:
            qms_by_mat[ic]["quarantine_qty"] = round(
                float(qms_by_mat[ic]["quarantine_qty"] or 0.0) + float(r["quarantine_qty"] or 0.0), 1
            )

    # 2. 物料真实可用账本（在途覆盖标 '在途覆盖'，effective_gap=0）
    if fac.lower() != "all":
        mat_rows = conn.execute(
            """
            SELECT DISTINCT m.*
            FROM material_inventory m
            JOIN bom_items b ON b.material_id = m.material_id
            JOIN skus s ON s.sku_id = b.sku_id
            JOIN production_lines pl ON pl.line_code = s.main_line
            WHERE UPPER(pl.factory_code) = UPPER(?)
            ORDER BY m.material_id
            """,
            (fac,),
        ).fetchall()
    else:
        mat_rows = conn.execute("SELECT * FROM material_inventory ORDER BY material_id").fetchall()
    mat_truth: list[dict[str, Any]] = []
    mat_by_id: dict[str, dict[str, Any]] = {}
    in_transit_covered_cnt = 0
    true_shortage_cnt = 0
    for mr in mat_rows:
        mid = str(mr["material_id"])
        demand = max(0.0, float(mr["plan_week_demand"] or 0.0))
        info = get_usable_inventory(conn, mid, "material", as_of=as_of)
        raw_gap = round(max(0.0, demand - info["usable_onhand"]), 1)
        eff_gap = round(max(0.0, demand - info["usable_onhand"] - info["valid_in_transit"]), 1)
        if raw_gap > 0 and eff_gap == 0.0:
            status = "在途覆盖"
            in_transit_covered_cnt += 1
        elif eff_gap > 0:
            status = "缺料"
            true_shortage_cnt += 1
        elif mid in qms_by_mat:
            status = "质检隔离预警"
        else:
            status = "齐套充足"
        row_obj = {
            "material_id": mid,
            "material_name": str(mr["material_name"]),
            "unit": str(mr["unit"]),
            "demand": round(demand, 1),
            "usable_onhand": info["usable_onhand"],
            "quarantined_qty": info["quarantined_qty"],
            "expired_qty": info["expired_qty"],
            "valid_in_transit": info["valid_in_transit"],
            "eta_date": info["eta_date"],
            "raw_gap": raw_gap,
            "effective_gap": eff_gap,
            "status": status,
        }
        mat_truth.append(row_obj)
        mat_by_id[mid] = row_obj

    # 3. BOM 与工单级联拦截（QMS 全拦 + ETA 顺延消除开工早于到货）
    bom_by_sku: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for br in conn.execute("SELECT sku_id, material_id, COALESCE(usage_per_unit, 0) AS usage_per_unit FROM bom_items").fetchall():
        bom_by_sku[str(br["sku_id"])].append(dict(br))

    wo_rows = conn.execute(
        "SELECT * FROM work_orders WHERE (? = 'all' OR factory_code = ?) ORDER BY due_date, mo_id",
        (fac, fac),
    ).fetchall()
    wo_results: list[dict[str, Any]] = []
    qms_blocked_mos: list[str] = []
    eta_adjusted_mos: list[str] = []
    scheduled_kitted_eta_conflicts = 0
    fefo_picking_list: list[dict[str, Any]] = []
    # #038: 跨工单按交期顺序共享 FEFO 批次余量池，杜绝多张工单重复分配同一批次
    remaining_lot_pool: dict[str, float] = {}

    for wo in wo_rows:
        mo_id = str(wo["mo_id"])
        sid = str(wo["sku_id"])
        plan_qty = float(wo["plan_qty"] or 0.0)
        due_date = str(wo["due_date"] or "")[:10]
        cur_start = str(wo["pinned_start_date"] or base_dt.isoformat())[:10]
        mat_eta = str(wo["material_eta_date"] or "")[:10] if "material_eta_date" in wo.keys() else ""

        qms_hits: list[str] = []
        latest_eta = mat_eta
        wo_fefo_shortages: list[dict[str, Any]] = []
        for bl in bom_by_sku.get(sid, []):
            mid = str(bl["material_id"])
            if mid in qms_by_mat:
                qms_hits.append(f"{mid} ({qms_by_mat[mid]['batch_no']} 隔离 {qms_by_mat[mid]['quarantine_qty']})")
            m_info = mat_by_id.get(mid)
            req_q = plan_qty * float(bl.get("usage_per_unit") or 0.0)
            if req_q > 0:
                alloc = allocate_material_fefo(conn, mid, req_q, as_of=as_of, remaining_lot_pool=remaining_lot_pool)
                if alloc["shortage_qty"] > 1e-6:
                    wo_fefo_shortages.append({"material_id": mid, "shortage_qty": alloc["shortage_qty"]})
                    if m_info and m_info["eta_date"] and (not latest_eta or m_info["eta_date"] > latest_eta):
                        latest_eta = m_info["eta_date"]
                if len(fefo_picking_list) < 25:
                    fefo_picking_list.append({
                        "mo_id": mo_id,
                        "material_id": mid,
                        "required_qty": alloc["required_qty"],
                        "allocated_total": alloc["allocated_total"],
                        "shortage_qty": alloc["shortage_qty"],
                        "allocations": alloc["allocations"],
                    })
            if m_info and m_info["raw_gap"] > 0 and m_info["eta_date"]:
                if not latest_eta or m_info["eta_date"] > latest_eta:
                    latest_eta = m_info["eta_date"]

        qms_blocked = bool(qms_hits)
        eta_adjusted = False
        effective_start = cur_start
        kitting_status = str(wo["kitting_status"] or "待校验")
        if wo_fefo_shortages and not qms_blocked:
            kitting_status = "待到货" if latest_eta else "缺料"
        if latest_eta and cur_start < latest_eta:
            try:
                earliest = (date.fromisoformat(latest_eta) + timedelta(days=buf_default)).isoformat()
            except ValueError:
                earliest = latest_eta
            effective_start = earliest
            eta_adjusted = True
            eta_adjusted_mos.append(mo_id)
            if not qms_blocked:
                kitting_status = "待到货"
        if qms_blocked:
            kitting_status = "质检隔离拦截"
            qms_blocked_mos.append(mo_id)

        # 断言门禁计数：仅统计仍标齐套但有效开工日早于缺料 ETA 的冲突单
        if kitting_status == "齐套" and latest_eta and effective_start < latest_eta:
            scheduled_kitted_eta_conflicts += 1

        wo_results.append({
            "mo_id": mo_id,
            "sku_id": sid,
            "line_code": str(wo["line_code"]),
            "plan_qty": plan_qty,
            "due_date": due_date,
            "scheduled_start_date": cur_start,
            "effective_start_date": effective_start,
            "material_eta_date": latest_eta,
            "eta_adjusted": eta_adjusted,
            "qms_blocked": qms_blocked,
            "qms_hits": qms_hits,
            "shortages": wo_fefo_shortages,
            "effective_gap": round(sum(float(x["shortage_qty"]) for x in wo_fefo_shortages), 1),
            "kitting_status": kitting_status,
        })

    return {
        "summary": {
            "total_materials": len(mat_truth),
            "in_transit_covered_count": in_transit_covered_cnt,
            "true_shortage_count": true_shortage_cnt,
            "qms_blocked_mo_count": len(qms_blocked_mos),
            "qms_blocked_mos": qms_blocked_mos,
            "eta_adjusted_mo_count": len(eta_adjusted_mos),
            "scheduled_kitted_eta_conflict_count": scheduled_kitted_eta_conflicts,
            "fefo_enabled": True,
        },
        "materials": mat_truth,
        "work_orders": wo_results,
        "fefo_picking_list": fefo_picking_list,
    }


def evaluate_aps_shelf_life_risks(
    conn: sqlite3.Connection,
    schedule_items: list[dict[str, Any]],
    *,
    create_branches: bool = False,
    actor: str = "效期引擎",
) -> dict[str, Any]:
    """评估排程完工后剩余保质期是否跌破渠道红线，并将风险工单剥离成 3 选项处置分支。"""
    sku_life: dict[str, int] = {
        str(r["sku_id"]): max(1, int(r["shelf_life_days"] or 180))
        for r in conn.execute("SELECT sku_id, shelf_life_days FROM skus").fetchall()
    }
    sku_ch: dict[str, str] = {
        str(r["sku_id"]): str(r["main_channel"] or "重点KA/大型商超")
        for r in conn.execute("SELECT sku_id, main_channel FROM skus").fetchall()
    }
    risky_items: list[dict[str, Any]] = []
    created_branch_id = ""
    for it in schedule_items:
        sid = str(it.get("sku_id") or "")
        total_days = int(it.get("shelf_life_days") or sku_life.get(sid, 180))
        ch = str(it.get("channel") or sku_ch.get(sid, "重点KA/大型商超"))
        min_ratio = _get_channel_min_ratio(conn, ch)
        lead_or_delay_days = float(it.get("est_days_to_deliver") or (float(it.get("cpsat_end_tenths") or 0) / 120.0))
        rem_days = max(0.0, total_days - lead_or_delay_days)
        rem_ratio = rem_days / max(1.0, float(total_days))
        is_risk = bool(it.get("shelf_life_risk")) or (min_ratio > 0 and rem_ratio < min_ratio)
        if is_risk:
            risky_items.append({
                "mo_id": str(it.get("mo_id") or ""),
                "sku_id": sid,
                "channel": ch,
                "shelf_life_days": total_days,
                "remaining_days": round(rem_days, 1),
                "remaining_ratio_pct": round(rem_ratio * 100.0, 1),
                "channel_min_pct": round(min_ratio * 100.0, 1),
            })

    options = [
        {"key": "switch_channel", "label": "方案A · 切低门槛渠道（商超→电商/特通，零报废）"},
        {"key": "split_batch", "label": "方案B · 减量分批生产（先保急单效期，余量滚动排产）"},
        {"key": "reschedule", "label": "方案C · 改期提前插单（压缩等待期以满足渠道允收红线）"},
    ] if risky_items else []

    if create_branches and risky_items:
        from backend.app.services import plan_branch_store

        br = plan_branch_store.create_branch(
            conn,
            kind="shelf_life_action",
            title=f"渠道效期红线风险处置（{len(risky_items)} 张工单）",
            source="expiry",
            risk_level="high",
            owner_role="排程主管",
            trigger_reason="排程完工后剩余保质期低于目标渠道允收红线（软约束防无解，转人工拍板）",
            payload={"risky_items": risky_items},
            options=options,
            impact={
                "demand": "不直接削减需求",
                "service": f"涉及 {len(risky_items)} 张短保/风险工单",
                "inventory": "优先切渠道消化，避免入库拒收",
                "waste": "降低商超退货与报废风险",
                "cost": "切渠道可能带来小幅折扣成本",
                "schedule": "不阻塞求解器，可一键选方案修订",
            },
            diff_summary={"risk_count": len(risky_items), "risky_items": risky_items},
            actor=actor,
        )
        created_branch_id = br["branch_id"]

    return {
        "risk_count": len(risky_items),
        "risky_items": risky_items,
        "options": options,
        "branch_id": created_branch_id,
    }


def solve_with_shelf_life_check(
    conn: sqlite3.Connection,
    jobs: list[dict[str, Any]],
    *,
    create_branches: bool = True,
    actor: str = "APS效期引擎",
) -> dict[str, Any]:
    """调用 CP-SAT 效期软约束求解：确保稳定有解绝不 INFEASIBLE，并把超红线工单剥离进 3 选项分支。"""
    from backend.app.services import aps_cpsat

    pol = _load_policy(conn)
    soft_w = max(100, int(pol.get("aps_shelf_life_soft_penalty", 5000)))
    asym_map = aps_cpsat.load_asymmetric_setup_map(conn)
    line_code = str(jobs[0].get("line_code") or "") if jobs else ""
    ordered, meta = aps_cpsat.optimize_line_order_cpsat(
        jobs,
        line_code=line_code,
        asym_map=asym_map,
        hours_per_day=12.0,
        shelf_life_weight=soft_w,
        time_limit_sec=1.5,
    )
    risk_report = evaluate_aps_shelf_life_risks(conn, ordered, create_branches=create_branches, actor=actor)
    return {
        "solver_meta": meta,
        "jobs": ordered,
        "shelf_life_report": risk_report,
    }


def scan_near_expiry_branches(
    conn: sqlite3.Connection,
    *,
    as_of: str | None = None,
    create_branches: bool = False,
    actor: str = "临期闭环引擎",
) -> dict[str, Any]:
    """扫描临期批次并计算报废风险金额，可选自动生成处置分支。"""
    ensure_material_lots_seeded(conn, as_of=as_of)
    base_dt = _as_of_date(conn, as_of)
    pol = _load_policy(conn)
    warn_days = max(1, int(pol.get("near_expiry_warn_days", 30)))
    cutoff = (base_dt + timedelta(days=warn_days)).isoformat()

    price_map = {
        str(r["sku_id"]): float(r["unit_cost"] or 45.0)
        for r in conn.execute("SELECT sku_id, unit_cost FROM skus").fetchall()
    }
    near_items: list[dict[str, Any]] = []
    waste_risk_amount = 0.0
    for r in conn.execute(
        "SELECT * FROM inventory_lots WHERE qc_status IN ('released', '已放行') AND qty > 0 AND expire_date <= ? ORDER BY expire_date ASC",
        (cutoff,),
    ).fetchall():
        exp_dt = date.fromisoformat(str(r["expire_date"])[:10])
        rem_d = max(0, (exp_dt - base_dt).days)
        qty = float(r["qty"] or 0.0)
        amt = round(qty * price_map.get(str(r["sku_id"]), 45.0), 0)
        waste_risk_amount += amt
        near_items.append({
            "item_type": "fg",
            "lot_id": str(r["lot_id"]),
            "item_id": str(r["sku_id"]),
            "expire_date": str(r["expire_date"])[:10],
            "remaining_days": rem_d,
            "qty": round(qty, 1),
            "waste_risk_amount": amt,
        })

    for r in conn.execute(
        "SELECT * FROM material_lots WHERE qc_status IN ('released', '已放行') AND qty > 0 AND expire_date <= ? ORDER BY expire_date ASC",
        (cutoff,),
    ).fetchall():
        exp_dt = date.fromisoformat(str(r["expire_date"])[:10])
        rem_d = max(0, (exp_dt - base_dt).days)
        qty = float(r["qty"] or 0.0)
        amt = round(qty * 12.0, 0)
        waste_risk_amount += amt
        near_items.append({
            "item_type": "material",
            "lot_id": str(r["lot_id"]),
            "item_id": str(r["material_id"]),
            "expire_date": str(r["expire_date"])[:10],
            "remaining_days": rem_d,
            "qty": round(qty, 1),
            "waste_risk_amount": amt,
        })

    branch_id = ""
    branches_out: list[dict[str, Any]] = []
    created_count = 0
    if create_branches and near_items:
        from backend.app.services import plan_branch_store

        existing_br = None
        try:
            row_br = conn.execute(
                "SELECT branch_id FROM plan_branches WHERE kind = 'shelf_life_action' AND status IN ('draft', 'pending') ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if row_br:
                existing_br = plan_branch_store.get_branch(conn, str(row_br[0]))
        except Exception as exc:
            _LOG.debug("near_expiry existing branch lookup skipped: %s", exc)
        if existing_br:
            br = existing_br
        else:
            br = plan_branch_store.create_branch(
                conn,
                kind="shelf_life_action",
                title=f"临期批次处置建议（{len(near_items)} 批 · 风险金额 ¥{waste_risk_amount:,.0f}）",
                source="expiry",
                risk_level="high" if waste_risk_amount > 20000 else "low",
                owner_role="需求计划员",
                trigger_reason=f"检测到剩余保质期 ≤ {warn_days} 天的临期批次",
                payload={"near_items": near_items[:20], "waste_risk_amount": round(waste_risk_amount, 0)},
                options=[
                    {"key": "transfer", "label": "优先跨仓调拨至高需求仓（推荐）"},
                    {"key": "promo", "label": "启动促销清仓加速去化"},
                    {"key": "halt_replenish", "label": "暂停对应单品补产工单"},
                ],
                impact={
                    "demand": "可选促销拉动短期去化",
                    "service": "优先消耗临期库存保障新鲜度",
                    "inventory": f"覆盖 {len(near_items)} 个临期批次",
                    "waste": f"潜在报废风险 ¥{waste_risk_amount:,.0f}",
                    "cost": "避免过期全额报废损失",
                    "schedule": "必要时暂停对应补产",
                },
                diff_summary={"near_count": len(near_items), "waste_risk_amount": round(waste_risk_amount, 0)},
                actor=actor,
            )
            created_count = 1
        branch_id = str(br.get("branch_id") or "")
        branches_out = [br]

    return {
        "warn_days": warn_days,
        "near_count": len(near_items),
        "waste_risk_amount": round(waste_risk_amount, 0),
        "items": near_items,
        "branch_id": branch_id,
        "branches": branches_out,
        "created_count": created_count,
    }


def load_qms_blocked_skus_fail_closed(conn: Any, *, factory: str = "all") -> tuple[dict[str, str], bool, str]:
    """MRP 净需求 QMS 质量隔离检查（P0 #006 故障关闭）：仅缺失表时降级警告，其他异常一律返回 fail-closed 标记。"""
    blocked: dict[str, str] = {}
    try:
        kit = evaluate_wo_kitting(conn, factory=factory)
        for wo in (kit.get("work_orders") or []):
            if wo.get("qms_blocked"):
                sid = str(wo.get("sku_id") or "")
                if sid:
                    blocked[sid] = str(wo.get("block_reason") or "关联物料处于 QMS 质量隔离")
        return blocked, False, ""
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc).lower():
            _LOG.warning("MRP QMS quality check skipped due to missing table: %s", exc)
            return {}, False, ""
        _LOG.error("MRP QMS quality isolation check failed (fail-closed): %s", exc, exc_info=True)
        return {}, True, f"QMS 质量隔离校验异常，需人工复核：{exc}"
    except Exception as exc:
        _LOG.error("MRP QMS quality isolation check failed (fail-closed): %s", exc, exc_info=True)
        return {}, True, f"QMS 质量隔离校验异常，需人工复核：{exc}"
