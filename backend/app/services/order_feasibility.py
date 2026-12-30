"""C1 + v12.6: 急单接单可行性秒答 + 动态 UOM + 放行门禁扣减 + ATP/CTP 临时预占防超卖（Soft-Peg）。"""

from __future__ import annotations

import logging

_LOG = logging.getLogger(__name__)
from datetime import date, datetime, timedelta, timezone
import sqlite3
from typing import Any
import uuid

from backend.app.core.industry_packs import get_platform_capabilities
from backend.app.db.adapter import column_exists, table_columns, table_exists
from backend.app.db.cache import bump_write_version
from backend.app.db.connection import append_audit, now_iso
from backend.app.services import aps, lot_lifecycle, multimodal_parser, planning_policy, shelf_life, sop

_CN_TZ = timezone(timedelta(hours=8))


def ensure_soft_peg_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS atp_soft_pegs (
            peg_id TEXT PRIMARY KEY,
            sku_id TEXT NOT NULL,
            sku_name TEXT NOT NULL DEFAULT '',
            customer TEXT NOT NULL DEFAULT '',
            channel TEXT NOT NULL DEFAULT '',
            warehouse_code TEXT NOT NULL DEFAULT '',
            qty REAL NOT NULL,
            requested_due_date TEXT NOT NULL DEFAULT '',
            promised_date TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'reserved',
            expires_at TEXT NOT NULL,
            created_by TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT ''
        )
        """
    )
    if not column_exists(conn, "atp_soft_pegs", "warehouse_code"):
        conn.execute("ALTER TABLE atp_soft_pegs ADD COLUMN warehouse_code TEXT NOT NULL DEFAULT ''")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_atp_soft_pegs_sku_st ON atp_soft_pegs(sku_id, status, expires_at)")


def _expire_stale_pegs(conn: sqlite3.Connection) -> int:
    ensure_soft_peg_table(conn)
    ts = now_iso()
    cur = conn.execute(
        "UPDATE atp_soft_pegs SET status = 'expired' WHERE status = 'reserved' AND expires_at < ?",
        (ts,),
    )
    return int(cur.rowcount or 0)


def get_active_soft_peg_qty(conn: sqlite3.Connection, sku_id: str, warehouse_code: str = "") -> float:
    _expire_stale_pegs(conn)
    wh = (warehouse_code or "").strip().upper()
    if wh:
        row = conn.execute(
            """
            SELECT COALESCE(SUM(qty), 0) AS q
            FROM atp_soft_pegs
            WHERE sku_id = ? AND status IN ('reserved', 'confirmed')
              AND (warehouse_code = ? OR COALESCE(warehouse_code, '') = '')
            """,
            (sku_id, wh),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT COALESCE(SUM(qty), 0) AS q FROM atp_soft_pegs WHERE sku_id = ? AND status IN ('reserved', 'confirmed')",
            (sku_id,),
        ).fetchone()
    return float(row["q"] or 0.0) if row else 0.0


def _deduct_ineligible_and_hold_for_peg(
    conn: sqlite3.Connection,
    sku_id: str,
    wh: str,
    on_hand: float,
    safety_stock: float = 0.0,
) -> float:
    """净可预占 ATP = 在库现货 - qc_hold/冻结批次 - 过期失效批次 - 安全库存红线（防超卖与质检隔离穿透）。"""
    today_iso = date.today().isoformat()
    deduct = max(0.0, float(safety_stock or 0.0))
    if table_exists(conn, "inventory_lots"):
        if wh:
            r = conn.execute(
                """
                SELECT COALESCE(SUM(CASE WHEN qc_status IN ('qc_hold','待检','待放行','hold')
                                           OR (expire_date IS NOT NULL AND expire_date != '' AND expire_date < ?)
                                         THEN qty ELSE 0 END), 0) AS blocked,
                       COALESCE(SUM(qty), 0) AS total_lots
                FROM inventory_lots WHERE sku_id = ? AND warehouse_code = ?
                """,
                (today_iso, sku_id, wh),
            ).fetchone()
        else:
            r = conn.execute(
                """
                SELECT COALESCE(SUM(CASE WHEN qc_status IN ('qc_hold','待检','待放行','hold')
                                           OR (expire_date IS NOT NULL AND expire_date != '' AND expire_date < ?)
                                         THEN qty ELSE 0 END), 0) AS blocked,
                       COALESCE(SUM(qty), 0) AS total_lots
                FROM inventory_lots WHERE sku_id = ?
                """,
                (today_iso, sku_id),
            ).fetchone()
        if r is not None:
            blocked = float(r["blocked"] or 0.0)
            total_lots = float(r["total_lots"] or 0.0)
            # 仅当台账批次口径与当前在库一致（非测试手工重置场景）时扣减批次阻塞量
            if blocked > 0 and total_lots <= on_hand + 1e-6:
                deduct += blocked
    if table_exists(conn, "finished_goods_batches"):
        if wh:
            fb = conn.execute(
                "SELECT COALESCE(SUM(remaining_qty), 0) AS bq FROM finished_goods_batches WHERE sku_id = ? AND warehouse_code = ? AND (status IN ('待检','已冻结') OR (expiry_date IS NOT NULL AND expiry_date != '' AND expiry_date < ?))",
                (sku_id, wh, today_iso),
            ).fetchone()
        else:
            fb = conn.execute(
                "SELECT COALESCE(SUM(remaining_qty), 0) AS bq FROM finished_goods_batches WHERE sku_id = ? AND (status IN ('待检','已冻结') OR (expiry_date IS NOT NULL AND expiry_date != '' AND expiry_date < ?))",
                (sku_id, today_iso),
            ).fetchone()
        if fb is not None:
            deduct = max(deduct, max(0.0, float(safety_stock or 0.0)) + float(fb["bq"] or 0.0))
    return round(max(0.0, float(on_hand or 0.0) - deduct), 2)


def _current_on_hand_for_peg(conn: sqlite3.Connection, sku_id: str, warehouse_code: str = "") -> float:
    """在事务内读取 SKU（或指定仓库）当前现货库存，用于原子防超卖校验。"""
    wh = (warehouse_code or "").strip().upper()
    has_ws = table_exists(conn, "warehouse_sku_stock")
    if has_ws:
        if wh:
            ws_cnt = int(
                conn.execute(
                    "SELECT COUNT(*) FROM warehouse_sku_stock WHERE sku_id = ? AND warehouse_code = ?",
                    (sku_id, wh),
                ).fetchone()[0]
                or 0
            )
            if ws_cnt > 0:
                row = conn.execute(
                    "SELECT COALESCE(SUM(on_hand), 0) AS oh, COALESCE(SUM(safety_stock), 0) AS ss FROM warehouse_sku_stock WHERE sku_id = ? AND warehouse_code = ?",
                    (sku_id, wh),
                ).fetchone()
                oh = float(row["oh"] or 0.0) if row else 0.0
                ss = float(row["ss"] or 0.0) if row else 0.0
                return _deduct_ineligible_and_hold_for_peg(conn, sku_id, wh, oh, ss)
        else:
            ws_cnt = int(
                conn.execute(
                    "SELECT COUNT(*) FROM warehouse_sku_stock WHERE sku_id = ?",
                    (sku_id,),
                ).fetchone()[0]
                or 0
            )
            if ws_cnt > 0:
                row = conn.execute(
                    "SELECT COALESCE(SUM(on_hand), 0) AS oh, COALESCE(SUM(safety_stock), 0) AS ss FROM warehouse_sku_stock WHERE sku_id = ?",
                    (sku_id,),
                ).fetchone()
                oh = float(row["oh"] or 0.0) if row else 0.0
                ss = float(row["ss"] or 0.0) if row else 0.0
                return _deduct_ineligible_and_hold_for_peg(conn, sku_id, "", oh, ss)
    if not wh and table_exists(conn, "finished_goods_inventory"):
        fg = conn.execute("SELECT COALESCE(SUM(on_hand), 0) AS oh FROM finished_goods_inventory WHERE sku_id = ?", (sku_id,)).fetchone()
        if fg is not None:
            return float(fg["oh"] or 0.0)
    if table_exists(conn, "inventory_lots"):
        if wh:
            lr = conn.execute(
                "SELECT COALESCE(SUM(qty), 0) AS oh FROM inventory_lots WHERE sku_id = ? AND warehouse_code = ? AND qc_status IN ('released', '放行', '已放行')",
                (sku_id, wh),
            ).fetchone()
        else:
            lr = conn.execute(
                "SELECT COALESCE(SUM(qty), 0) AS oh FROM inventory_lots WHERE sku_id = ? AND qc_status IN ('released', '放行', '已放行')",
                (sku_id,),
            ).fetchone()
        return float(lr["oh"] or 0.0) if lr else 0.0
    return 0.0


def list_soft_pegs(conn: sqlite3.Connection, *, sku_id: str | None = None, active_only: bool = True) -> list[dict[str, Any]]:
    _expire_stale_pegs(conn)
    clauses = []
    params: list[Any] = []
    if sku_id:
        clauses.append("sku_id = ?")
        params.append(sku_id)
    if active_only:
        clauses.append("status IN ('reserved', 'confirmed')")
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT * FROM atp_soft_pegs {where_sql} ORDER BY created_at DESC LIMIT 100",
        params,
    ).fetchall()
    return [dict(r) for r in rows]


def create_soft_peg(
    conn: sqlite3.Connection,
    *,
    sku_id: str,
    qty: float,
    customer: str = "",
    channel: str = "",
    warehouse_code: str = "",
    requested_due_date: str = "",
    promised_date: str = "",
    ttl_hours: float | None = None,
    actor: str = "销售计划员",
    note: str = "",
) -> dict[str, Any]:
    ensure_soft_peg_table(conn)
    _expire_stale_pegs(conn)
    sid = sku_id.strip().upper()
    wh = (warehouse_code or "").strip().upper()
    q = float(qty)
    if q <= 0:
        raise ValueError("预占数量必须大于 0")
    sku_row = conn.execute("SELECT sku_name FROM skus WHERE sku_id = ?", (sid,)).fetchone()
    if sku_row is None:
        raise ValueError(f"系统中不存在商品编码 {sid}")

    # WP-13: 事务内原子防超卖校验 available = on_hand - SUM(active soft_pegs)
    on_hand = _current_on_hand_for_peg(conn, sid, wh)
    already_pegged = get_active_soft_peg_qty(conn, sid, wh)
    available = round(max(0.0, on_hand - already_pegged), 4)
    if q > available + 1e-6:
        scope_label = f"{sid} @ {wh}" if wh else sid
        raise ValueError(
            f"ATP 超卖拦截：{scope_label} 当前可预占现货仅剩 {available:,.1f} 箱"
            f"（在库 {on_hand:,.1f} 箱 − 已有有效预占 {already_pegged:,.1f} 箱），无法再预占 {q:,.1f} 箱"
        )

    pack = get_platform_capabilities(conn)
    eff_ttl = float(ttl_hours if ttl_hours is not None else pack["params"].get("soft_peg_ttl_hours", 24))
    eff_ttl = max(1.0, min(168.0, eff_ttl))
    now_dt = datetime.now(_CN_TZ)
    created_at = now_dt.strftime("%Y-%m-%d %H:%M:%S")
    expires_at = (now_dt + timedelta(hours=eff_ttl)).strftime("%Y-%m-%d %H:%M:%S")
    peg_id = f"PEG-{uuid.uuid4().hex[:8].upper()}"

    conn.execute(
        """
        INSERT INTO atp_soft_pegs
        (peg_id, sku_id, sku_name, customer, channel, warehouse_code, qty, requested_due_date, promised_date, status, expires_at, created_by, created_at, note)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'reserved', ?, ?, ?, ?)
        """,
        (
            peg_id,
            sid,
            str(sku_row["sku_name"]),
            customer or "未命名客户",
            channel,
            wh,
            round(q, 1),
            requested_due_date,
            promised_date or requested_due_date,
            expires_at,
            actor,
            created_at,
            note,
        ),
    )
    append_audit(
        conn,
        actor=actor,
        action_type="创建ATP临时预占",
        target_obj=f"{peg_id} ({sid})",
        before_val=f"剩余可预占 {available:,.1f}",
        after_val=f"预占 {q:,.0f} · 剩余 {max(0.0, available - q):,.1f} · 有效期至 {expires_at}",
        approval_status="已生效",
        notes=note or f"客户 {customer} 接单评估临时锁库防超卖",
    )
    bump_write_version(conn)
    return {
        "peg_id": peg_id,
        "sku_id": sid,
        "sku_name": str(sku_row["sku_name"]),
        "customer": customer or "未命名客户",
        "warehouse_code": wh,
        "qty": round(q, 1),
        "remaining_available": round(max(0.0, available - q), 1),
        "status": "reserved",
        "expires_at": expires_at,
        "created_at": created_at,
    }


def confirm_soft_peg(conn: sqlite3.Connection, *, peg_id: str, actor: str = "销售计划员") -> dict[str, Any]:
    _expire_stale_pegs(conn)
    row = conn.execute("SELECT * FROM atp_soft_pegs WHERE peg_id = ?", (peg_id,)).fetchone()
    if row is None:
        raise ValueError(f"未找到预占记录：{peg_id}")
    if str(row["status"]) in ("released", "expired"):
        raise ValueError(f"预占 {peg_id} 已失效（{row['status']}），无法转正式锁定")
    conn.execute("UPDATE atp_soft_pegs SET status = 'confirmed' WHERE peg_id = ?", (peg_id,))
    append_audit(
        conn,
        actor=actor,
        action_type="转正式锁定ATP",
        target_obj=f"{peg_id} ({row['sku_id']})",
        before_val=str(row["status"]),
        after_val="confirmed",
        approval_status="已生效",
        notes=f"客户 {row['customer']} 正式签单确认",
    )
    return {"peg_id": peg_id, "sku_id": str(row["sku_id"]), "status": "confirmed"}


def release_soft_peg(conn: sqlite3.Connection, *, peg_id: str, actor: str = "销售计划员") -> dict[str, Any]:
    ensure_soft_peg_table(conn)
    row = conn.execute("SELECT * FROM atp_soft_pegs WHERE peg_id = ?", (peg_id,)).fetchone()
    if row is None:
        raise ValueError(f"未找到预占记录：{peg_id}")
    conn.execute("UPDATE atp_soft_pegs SET status = 'released' WHERE peg_id = ?", (peg_id,))
    append_audit(
        conn,
        actor=actor,
        action_type="释放ATP临时预占",
        target_obj=f"{peg_id} ({row['sku_id']})",
        before_val=str(row["status"]),
        after_val="released",
        approval_status="已生效",
        notes=f"手动释放预占 {float(row['qty'] or 0):,.0f} 回可用现货池",
    )
    return {"peg_id": peg_id, "sku_id": str(row["sku_id"]), "status": "released", "released_qty": float(row["qty"] or 0.0)}


def evaluate_order_feasibility(
    conn: sqlite3.Connection,
    *,
    raw_text: str = "",
    filename: str = "",
    content_bytes: bytes | None = None,
    sku_id_override: str | None = None,
    qty_override: float | None = None,
    due_date_override: str | None = None,
) -> dict[str, Any]:
    """一站式穿透全网效期/放行可用库存、临时预占（Soft-Peg）、多级 BOM/替代料齐套与 APS 急单插单模拟。"""
    extract_mode = "plain_text"
    text = (raw_text or "").strip()
    if content_bytes and filename:
        ext = multimodal_parser.extract_text_from_file(filename, content_bytes, conn=conn, hint_text=text)
        text = ext["text"]
        extract_mode = ext["mode"]

    parsed = multimodal_parser.parse_urgent_order_payload(
        conn, raw_text=text, filename=filename, extract_mode=extract_mode
    )
    sku_id = (sku_id_override or parsed["sku_id"]).strip().upper()
    qty = float(qty_override) if (qty_override and qty_override > 0) else float(parsed["qty"])
    due_date = (due_date_override or parsed["due_date"]).strip()
    customer = parsed["customer"]

    sku_row = conn.execute("SELECT * FROM skus WHERE sku_id = ?", (sku_id,)).fetchone()
    if sku_row is None:
        raise ValueError(f"系统中不存在商品编码 {sku_id}")
    sku_name = str(sku_row["sku_name"])
    main_line = str(sku_row["main_line"] or "")

    pack = get_platform_capabilities(conn)
    caps = pack["capabilities"]
    unit = str(pack["uom"].get("base_uom") or "箱")
    ccy = str(pack["uom"].get("currency_symbol") or "¥")

    policy = planning_policy.get_shared_policy(conn)["policy"]
    eff_channel = str(parsed.get("channel") or sku_row["main_channel"] or "")
    if caps.get("cap_lot_lifecycle", True):
        ch_ratio, _ch_desc = shelf_life.resolve_channel_threshold_from_db(conn, eff_channel)
        acc_ratio = float(ch_ratio if ch_ratio > 0 else policy.get("shelf_life_acceptance_ratio", 0.333))
    else:
        acc_ratio = 0.0

    # 1. 全网多仓效期感知（按批号逐批扣减，不因单批临期作废整仓）+ 放行门禁 + Soft-Peg 预占扣减
    # WP-D3: 不再在接单评估读路径偷写库存种子
    as_of_dt = lot_lifecycle._as_of_date(conn)
    sku_total_life = max(30, int(sku_row["shelf_life_days"] or 180))
    wh_rows = conn.execute(
        """
        SELECT warehouse_code, on_hand, in_transit, safety_stock, avg_wk_demand,
               min_shelf_life_days, total_shelf_life_days
        FROM warehouse_sku_stock
        WHERE sku_id = ?
        """,
        (sku_id,),
    ).fetchall()

    lots_by_wh: dict[str, list[dict[str, Any]]] = {}
    if table_exists(conn, "inventory_lots"):
        for lr in conn.execute(
            "SELECT * FROM inventory_lots WHERE sku_id = ? AND qty > 0 ORDER BY expire_date ASC",
            (sku_id,),
        ).fetchall():
            lots_by_wh.setdefault(str(lr["warehouse_code"]), []).append(dict(lr))

    total_on_hand = 0.0
    usable_on_hand = 0.0
    near_expiry_excluded = 0.0
    qa_hold_blocked = 0.0
    total_safety = 0.0
    total_in_transit = 0.0
    avg_wk_dem = 0.0
    seen_whs: set[str] = set()

    for wr in wh_rows:
        wcode = str(wr["warehouse_code"])
        seen_whs.add(wcode)
        oh = float(wr["on_hand"] or 0.0)
        it = float(wr["in_transit"] or 0.0)
        ss = float(wr["safety_stock"] or 0.0)
        rem = int(wr["min_shelf_life_days"] or 90)
        tot = max(30, int(wr["total_shelf_life_days"] or sku_total_life))
        total_in_transit += it
        total_safety += ss
        avg_wk_dem += float(wr["avg_wk_demand"] or 0.0)

        wh_lots = lots_by_wh.get(wcode)
        if wh_lots:
            lot_sum = 0.0
            for lt in wh_lots:
                l_qty = float(lt.get("qty") or 0.0)
                if l_qty <= 0:
                    continue
                lot_sum += l_qty
                if caps.get("cap_release_gate", True) and lot_lifecycle._is_hold_status(lt.get("qc_status")):
                    qa_hold_blocked += l_qty
                    continue
                try:
                    exp_dt = date.fromisoformat(str(lt.get("expire_date") or "")[:10])
                    l_rem = (exp_dt - as_of_dt).days
                except ValueError:
                    l_rem = tot
                if l_rem <= 0 or (acc_ratio > 0 and (l_rem / float(tot)) < acc_ratio):
                    near_expiry_excluded += l_qty
                else:
                    usable_on_hand += l_qty
            # 若 warehouse_sku_stock 账面在库高于已登记批次合计（存在未拆批常规现货），按仓常规效期计入可用库存避免误丢现货
            untracked_oh = max(0.0, oh - lot_sum)
            if untracked_oh > 0:
                if acc_ratio > 0 and (rem / float(tot)) < acc_ratio:
                    near_expiry_excluded += untracked_oh
                else:
                    usable_on_hand += untracked_oh
            total_on_hand += max(oh, lot_sum)
        else:
            total_on_hand += oh
            if acc_ratio > 0 and (rem / float(tot)) < acc_ratio:
                near_expiry_excluded += oh
            else:
                usable_on_hand += oh

    # 补充仅有 inventory_lots 记录但尚未建 warehouse_sku_stock 行的仓
    for wcode, wh_lots in lots_by_wh.items():
        if wcode in seen_whs:
            continue
        for lt in wh_lots:
            l_qty = float(lt.get("qty") or 0.0)
            if l_qty <= 0:
                continue
            total_on_hand += l_qty
            if caps.get("cap_release_gate", True) and lot_lifecycle._is_hold_status(lt.get("qc_status")):
                qa_hold_blocked += l_qty
                continue
            try:
                exp_dt = date.fromisoformat(str(lt.get("expire_date") or "")[:10])
                l_rem = (exp_dt - as_of_dt).days
            except ValueError:
                l_rem = sku_total_life
            if l_rem <= 0 or (acc_ratio > 0 and (l_rem / float(sku_total_life)) < acc_ratio):
                near_expiry_excluded += l_qty
            else:
                usable_on_hand += l_qty

    active_soft_pegs_qty = get_active_soft_peg_qty(conn, sku_id) if caps.get("cap_soft_peg", True) else 0.0

    # usable_on_hand 已在逐批核验中剔除临期与待检（qa_hold），不再重复扣减 qa_hold_blocked
    raw_free_fg = round(max(0.0, usable_on_hand - total_safety - active_soft_pegs_qty), 1)
    from backend.app.services import allocation as alloc_svc
    alloc_info = alloc_svc.get_channel_allocation_cap(
        conn,
        sku_id=sku_id,
        channel_name=eff_channel,
        total_net_available=raw_free_fg,
    )
    if alloc_info.get("enabled") and eff_channel and qty > float(alloc_info.get("allocated_cap_qty", raw_free_fg)):
        alloc_info["capped"] = True
        free_fg = round(min(raw_free_fg, float(alloc_info["allocated_cap_qty"])), 1)
    else:
        alloc_info["capped"] = False
        free_fg = raw_free_fg
    from_stock_qty = round(min(qty, free_fg), 1)
    need_produce_qty = round(max(0.0, qty - from_stock_qty), 1)
    dos_days = round(total_on_hand / max(avg_wk_dem / 7.0, 0.1), 1) if avg_wk_dem > 0 else 99.0

    # 2. 多级 BOM + 已审批替代料齐套检查（WP-13: 原料 ATP 扣减安全库存 + 已有在制/未完工工单占用）
    bom_graph = sop._load_bom_graph(conn)
    inv_map = {
        str(r["material_id"]): dict(r)
        for r in conn.execute("SELECT * FROM material_inventory").fetchall()
    }
    alt_map = {
        str(r["material_id"]): dict(r)
        for r in conn.execute("SELECT * FROM material_alternates").fetchall()
    }
    wo_allocated_mat: dict[str, float] = {}
    if need_produce_qty > 0 and table_exists(conn, "work_orders"):
        wo_cols = set(table_columns(conn, "work_orders"))
        comp_expr = "COALESCE(completed_qty, 0)" if "completed_qty" in wo_cols else "0.0"
        exec_filter = (
            "AND COALESCE(exec_status, '未开工') NOT IN ('已完工', '已关闭', '已取消', '已完成')"
            if "exec_status" in wo_cols
            else ""
        )
        open_wos = conn.execute(
            f"SELECT sku_id, plan_qty, {comp_expr} AS comp_qty FROM work_orders WHERE plan_qty > 0 {exec_filter}"
        ).fetchall()
        for wo in open_wos:
            rem_wo_qty = max(0.0, float(wo["plan_qty"] or 0.0) - float(wo["comp_qty"] or 0.0))
            if rem_wo_qty <= 0:
                continue
            for wo_leaf in sop._explode_bom_recursive(bom_graph, str(wo["sku_id"]), rem_wo_qty):
                wmid = str(wo_leaf["material_id"])
                wo_allocated_mat[wmid] = wo_allocated_mat.get(wmid, 0.0) + float(wo_leaf["req_qty"] or 0.0)

    shortage_items: list[dict[str, Any]] = []
    alternate_options: list[dict[str, Any]] = []
    latest_eta = ""
    if need_produce_qty > 0:
        for leaf in sop._explode_bom_recursive(bom_graph, sku_id, need_produce_qty):
            mid = leaf["material_id"]
            req = round(float(leaf["req_qty"]), 2)
            st = inv_map.get(mid)
            if not st:
                continue
            gross_supply = float(st["on_hand"] or 0.0)
            eta = str(st["eta_date"] or "")
            if eta and eta <= due_date:
                gross_supply += float(st["in_transit"] or 0.0)
            mat_safety = float(st.get("safety_stock") or 0.0)
            mat_wo_alloc = round(float(wo_allocated_mat.get(mid, 0.0)), 2)
            avail = max(0.0, gross_supply - mat_safety - mat_wo_alloc)
            if avail + 1e-6 < req:
                gap = round(req - avail, 1)
                alt = alt_map.get(mid)
                alt_cover = 0.0
                if alt:
                    from backend.app.services.alt_bom import convert_alt_available_to_primary
                    alt_cover = convert_alt_available_to_primary(float(alt.get("available_qty") or 0.0), float(alt.get("conversion_ratio") or 1.0))
                    alternate_options.append({
                        "material_id": mid,
                        "alt_material_id": str(alt["alt_material_id"]),
                        "alt_material_name": str(alt["alt_material_name"]),
                        "coverable_qty": alt_cover,
                        "unit": str(alt["unit"]),
                        "is_enabled": bool(int(alt.get("is_enabled") or 0)),
                    })
                    if bool(int(alt.get("is_enabled") or 0)) and alt_cover >= gap:
                        continue
                shortage_items.append({
                    "material_id": mid,
                    "material_name": st["material_name"],
                    "required": req,
                    "available": round(avail, 1),
                    "gross_supply": round(gross_supply, 1),
                    "safety_stock": round(mat_safety, 1),
                    "wo_allocated": round(mat_wo_alloc, 1),
                    "gap": gap,
                    "unit": st["unit"],
                    "eta_date": eta or "无在途",
                    "supplier": st["supplier"],
                    "has_alternate": alt is not None and alt_cover >= gap,
                })
                if eta and eta > latest_eta:
                    latest_eta = eta

    # 3. APS 急单沙箱插单模拟（不改现排程）
    sim = (
        aps.simulate_urgent_order(conn, sku_id=sku_id, qty=need_produce_qty, due_date=due_date)
        if need_produce_qty > 0
        else None
    )

    # 4. 综合判定、财务净增毛利测算与兼容产线槽位穿透（CTP）
    unit_price = float(sku_row["unit_price"] or 0.0) if "unit_price" in sku_row.keys() else 0.0
    unit_cost = float(sku_row["unit_cost"] or 0.0) if "unit_cost" in sku_row.keys() else 0.0
    if unit_price <= 0:
        unit_price = 60.0
    if unit_cost <= 0:
        unit_cost = round(unit_price * 0.72, 2)
    delay_cost_per_case = float(policy.get("delay_cost_per_case", 7.5) or 7.5)
    order_revenue = round(qty * unit_price, 1)
    base_gross_profit = round(qty * max(0.0, unit_price - unit_cost), 1)
    best_opt = (sim.get("options") or [{}])[0] if sim else {}
    extra_prod_cost = float(best_opt.get("cost_impact") or 0.0) if need_produce_qty > 0 else 0.0
    raw_affected = (sim.get("affected_mos") or []) if sim else []
    displaced_orders: list[dict[str, Any]] = []
    for am in raw_affected:
        if isinstance(am, dict):
            displaced_orders.append(
                {
                    "mo_id": str(am.get("mo_id") or ""),
                    "sku_name": str(am.get("sku_name") or ""),
                    "orig_due_date": str(am.get("orig_due_date") or am.get("due_date") or ""),
                    "delay_days": int(am.get("delay_days") or 1),
                    "plan_qty": round(float(am.get("plan_qty") or am.get("qty") or 0.0), 0),
                }
            )
    displaced_penalty = round(
        sum(float(d["plan_qty"]) * delay_cost_per_case * max(1, int(d["delay_days"])) * 0.25 for d in displaced_orders),
        1,
    )
    net_incremental_profit = round(base_gross_profit - extra_prod_cost - displaced_penalty, 1)

    compatible_lines: list[dict[str, Any]] = []
    try:
        from backend.app.services import rate_resolver

        rctx = rate_resolver.load_effective_rates(conn, factory="all")
        for cl in (rctx.get("by_sku") or {}).get(sku_id, []):
            raw_r = cl.get("effective_rate")
            rate_missing = raw_r is None or float(raw_r or 0.0) <= 0.0
            eff_r = max(1.0, float(raw_r or 60.0))
            compatible_lines.append(
                {
                    "line_code": str(cl["line_code"]),
                    "line_name": str(cl["line_name"]),
                    "factory_code": str(cl["factory_code"]),
                    "is_primary": bool(cl["is_primary"]),
                    "effective_rate": round(eff_r, 1),
                    "rate_missing": rate_missing,
                    "est_hours": round(need_produce_qty / eff_r, 1) if need_produce_qty > 0 else 0.0,
                }
            )
    except Exception as _exc:
        _LOG.warning("evaluate_order_feasibility compatible_lines load failed for %s: %s", sku_id, _exc)
        compatible_lines = []

    if need_produce_qty <= 0:
        earliest_promise_date = due_date
        rec_code = "accept"
        rec_text = f"建议直发接单：预计净增毛利 {ccy}{net_incremental_profit:,.0f}（0 加班换线成本，0 挤占工单）"
    elif shortage_items:
        if latest_eta:
            try:
                earliest_promise_date = (date.fromisoformat(latest_eta[:10]) + timedelta(days=2)).isoformat()
            except ValueError:
                earliest_promise_date = due_date
            if earliest_promise_date <= due_date:
                rec_text = f"物料预计 {earliest_promise_date} 齐套，可赶上目标交期 {due_date}（需提前催料锁货；现货可先发 {from_stock_qty:,.0f} {unit}）"
            else:
                rec_text = f"建议协商顺延至 {earliest_promise_date}（缺料约束；现货可先发 {from_stock_qty:,.0f} {unit}）"
        else:
            max_lt = max((int(s.get("lead_time_days") or 0) for s in shortage_items), default=0)
            earliest_promise_date = (as_of_d + timedelta(days=max_lt + 2)).isoformat() if max_lt > 0 else None
            rec_text = f"缺料拦截：无在途采购覆盖，须采购紧急锁料（现货可先发 {from_stock_qty:,.0f} {unit}）"
        rec_code = "negotiate_delay"
    elif net_incremental_profit >= 0:
        earliest_promise_date = str(best_opt.get("promised_date") or due_date)
        rec_code = "accept" if extra_prod_cost <= 2000 else "accept_with_surcharge"
        rec_text = (
            f"建议接单：预计净增毛利 {ccy}{net_incremental_profit:,.0f}"
            f"（毛利 {ccy}{base_gross_profit:,.0f} − 加班换线 {ccy}{extra_prod_cost:,.0f} − 挤占罚金 {ccy}{displaced_penalty:,.0f}）"
        )
    else:
        earliest_promise_date = str(best_opt.get("promised_date") or due_date)
        rec_code = "negotiate_delay"
        rec_text = f"警惕亏损急单：预计净利 {ccy}{net_incremental_profit:,.0f}，建议加价或延后至常规班次"

    financial_verdict = {
        "unit_price": round(unit_price, 2),
        "unit_cost": round(unit_cost, 2),
        "order_revenue": order_revenue,
        "base_gross_profit": base_gross_profit,
        "extra_prod_cost": round(extra_prod_cost, 1),
        "displaced_penalty": displaced_penalty,
        "net_incremental_profit": net_incremental_profit,
        "earliest_promise_date": earliest_promise_date,
        "recommendation_code": rec_code,
        "recommendation_text": rec_text,
    }

    if need_produce_qty <= 0:
        verdict = "可直接接单（成品现货直发）"
        verdict_level = "green"
        reply_script = (
            f"【{customer} 急单回复】{sku_name}（{sku_id}）{qty:,.0f} {unit}可以直接接单！"
            f"全网各仓剔除临期、未放行及已预占库存后，可直发现货 {free_fg:,.0f} {unit}，无需插单排产，可按 {due_date} 前正常发运。"
        )
    elif shortage_items:
        verdict = "缺料预警（需协商延交、催料或启用替代料）"
        verdict_level = "red"
        top_short = "、".join(f"{x['material_name']}缺 {x['gap']}{x['unit']}" for x in shortage_items[:2])
        alt_tip = (
            "；其中已审批替代料可顶替部分缺口"
            if any(x.get("has_alternate") for x in shortage_items)
            else ""
        )
        eta_tip = f"建议交期顺延至在途到料后（预计 {latest_eta} 后 2 天）" if latest_eta else "当前无在途采购，需采购紧急锁料"
        reply_script = (
            f"【{customer} 急单回复】{sku_name}（{sku_id}）{qty:,.0f} {unit}（现货可发 {from_stock_qty:,.0f} {unit}，需新产 {need_produce_qty:,.0f} {unit}）"
            f"目前受物料制约：{top_short}{alt_tip}。{eta_tip}，" + (f"请销售与客户确认是否先发 {from_stock_qty:,.0f} {unit}。" if from_stock_qty > 0 else "请销售与客户确认顺延交期或启用替代料方案。")
        )
    else:
        affected_cnt = len(displaced_orders)
        if extra_cost_check := extra_prod_cost <= 2000 and affected_cnt == 0:
            verdict = "可直接接单（物料齐套且产线余量充足）"
            verdict_level = "green"
        else:
            verdict = "有条件接单（需走加班/拆批/分流方案）"
            verdict_level = "amber"
        reply_script = (
            f"【{customer} 急单回复】{sku_name}（{sku_id}）{qty:,.0f} {unit}物料齐套，可安排 {due_date} 交付！"
            f"（现货直供 {from_stock_qty:,.0f} {unit} + 需新产 {need_produce_qty:,.0f} {unit}，主产线 {main_line}，"
            f"推荐方案：{best_opt.get('name') or best_opt.get('option_name') or 'W1拆批插入'}，"
            f"预计新增成本 {ccy}{extra_prod_cost:,.0f}，影响现有工单 {affected_cnt} 张，确认利润空间后可走模拟推演下发。）"
        )

    return {
        "parsed": {**parsed, "sku_id": sku_id, "sku_name": sku_name, "main_line": main_line, "qty": qty, "unit": unit, "due_date": due_date},
        "verdict": verdict,
        "verdict_level": verdict_level,
        "financial_verdict": financial_verdict,
        "compatible_lines": compatible_lines,
        "capacity_check": {
            "line_code": str(((next((x for x in compatible_lines if x.get("is_primary")), compatible_lines[0] if compatible_lines else {})).get("line_code")) or main_line or ""),
            "line_name": str(((next((x for x in compatible_lines if x.get("is_primary")), compatible_lines[0] if compatible_lines else {})).get("line_name")) or main_line or ""),
            "factory_code": str(((next((x for x in compatible_lines if x.get("is_primary")), compatible_lines[0] if compatible_lines else {})).get("factory_code")) or ""),
            "effective_rate": float(((next((x for x in compatible_lines if x.get("is_primary")), compatible_lines[0] if compatible_lines else {})).get("effective_rate")) or 0.0),
            "need_hours": float(((next((x for x in compatible_lines if x.get("is_primary")), compatible_lines[0] if compatible_lines else {})).get("est_hours")) or 0.0),
        },
        "displaced_orders": displaced_orders,
        "inventory_check": {
            "total_on_hand": round(total_on_hand, 1),
            "in_transit": round(total_in_transit, 1),
            "near_expiry_excluded": round(near_expiry_excluded, 1),
            "qa_hold_blocked": round(qa_hold_blocked, 1),
            "active_soft_pegs_qty": round(active_soft_pegs_qty, 1),
            "allocation_info": alloc_info,
            "usable_on_hand": round(usable_on_hand, 1),
            "safety_stock": round(total_safety, 1),
            "dos_days": dos_days,
            "free_finished_goods": free_fg,
            "from_stock_qty": from_stock_qty,
            "need_produce_qty": need_produce_qty,
            "can_reserve": bool(caps.get("cap_soft_peg", True) and from_stock_qty > 0),
        },
        "bom_check": {
            "is_kitted": len(shortage_items) == 0,
            "shortage_count": len(shortage_items),
            "shortages": shortage_items,
            "alternate_options": alternate_options,
        },
        "aps_simulation": sim,
        "reply_script": reply_script,
        "commit_payload": {
            "sku_id": sku_id,
            "qty": need_produce_qty if need_produce_qty > 0 else qty,
            "due_date": due_date,
            "selected_option": ((sim.get("options") or [{}])[0].get("name") if sim else "W1 拆批插入"),
        },
        "whitebox_evidence": [
            f"订单识别：{customer} · {sku_id} {sku_name} × {qty:,.0f} {unit} · 要求交期 {due_date}（主产线 {main_line}）",
            f"全网库存核验：在库 {total_on_hand:,.0f} {unit}（剔除临期 {near_expiry_excluded:,.0f}、未放行 {qa_hold_blocked:,.0f}、已预占 {active_soft_pegs_qty:,.0f}、安全库存 {total_safety:,.0f}）→ 现货可直发 {from_stock_qty:,.0f} {unit}，需新产 {need_produce_qty:,.0f} {unit}",
            f"物料与排程结论：{verdict}（缺料项 {len(shortage_items)} 种）",
        ],
    }


def release_order_soft_pegs(
    conn: sqlite3.Connection,
    *,
    order_id: str = "",
    sku_id: str = "",
    warehouse_code: str = "",
    shipped_qty: float = 0.0,
    actor: str = "仓库发货员",
) -> dict[str, Any]:
    """销售出货后按 order_id 或 FIFO 释放对应的 ATP 软锁定（atp_soft_pegs）。"""
    from backend.app.db.repositories import inventory_repo
    return inventory_repo.release_order_soft_pegs(
        conn, order_id=order_id, sku_id=sku_id, warehouse_code=warehouse_code, shipped_qty=shipped_qty
    )
