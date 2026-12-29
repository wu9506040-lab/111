"""时序 MRP（Time-Phased MRP）引擎与采购请购单（PR/PO）回写闭环。

核心物理逻辑：
1. 需求端同时展开「已下达正式工单（MO-*）」+「月度滚动预排计划单（PL-*）」，并按工艺损耗率（process_scrap_pct）毛需求放大；
2. 供给端按周桶（W1..W4/W5）精确扣减期初在库与对应到料周在途（ETA）；
3. 当某周预计结余 PAB 跌破安全库存时，倒推最晚下单截止日 = 需料日 − (采购提前期 + 质检入库天数)，
   按供应商最小起订量（MOQ）向上圆整，输出受影响工单清单与预估采购金额；
4. 下发采购单后真实写入 mrp_purchase_orders 并闭环回写 material_inventory.in_transit / eta_date；
   支持一键撤销并精确回滚在途库存。
"""

from __future__ import annotations

import logging
import math
import sqlite3
from backend.app.db.repositories import inventory_repo
import uuid
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from backend.app.db.cache import bump_write_version
from backend.app.db.connection import append_audit, get_as_of_date, now_iso
from backend.app.services import aps, planning_policy, sop

_LOG = logging.getLogger(__name__)


def _estimate_material_unit_cost(material_type: str, unit: str) -> float:
    mt = str(material_type or "")
    u = str(unit or "").lower()
    if "包材" in mt or "套" in u or "个" in u:
        return 1.8 if "套" in u else 0.9
    if "馅" in mt or "坚果" in mt:
        return 26.0
    if "糖" in mt or "粉" in mt:
        return 9.5
    return 12.0


def _ensure_po_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS mrp_purchase_orders (
            po_id              TEXT PRIMARY KEY,
            material_id        TEXT NOT NULL,
            material_name      TEXT NOT NULL DEFAULT '',
            supplier           TEXT NOT NULL DEFAULT '',
            order_qty          REAL NOT NULL DEFAULT 0.0,
            unit               TEXT NOT NULL DEFAULT 'kg',
            unit_cost          REAL NOT NULL DEFAULT 0.0,
            est_amount         REAL NOT NULL DEFAULT 0.0,
            need_by_date       TEXT NOT NULL DEFAULT '',
            order_release_date TEXT NOT NULL DEFAULT '',
            eta_date           TEXT NOT NULL DEFAULT '',
            status             TEXT NOT NULL DEFAULT '已下达',
            impacted_mos       TEXT NOT NULL DEFAULT '',
            actor              TEXT NOT NULL DEFAULT '',
            created_at         TEXT NOT NULL DEFAULT '',
            updated_at         TEXT NOT NULL DEFAULT ''
        )
        """
    )


def compute_time_phased_mrp(
    conn: sqlite3.Connection,
    *,
    factory: str = "all",
    horizon_days: int = 30,
) -> dict[str, Any]:
    """纯只读计算未来 4~5 周时序 MRP 净需求、MOQ 建议下单量与最晚下单日。"""
    fac = (factory or "all").strip() or "all"
    eff_horizon = max(28, min(90, int(horizon_days or 30)))
    as_of_raw = get_as_of_date(conn)
    try:
        as_of_dt = date.fromisoformat(str(as_of_raw)[:10])
    except ValueError:
        as_of_dt = aps._resolve_plan_week_start(conn)
    week_start = aps._resolve_plan_week_start(conn)

    pol = planning_policy.get_shared_policy(conn)["policy"]
    scrap_pct = max(0.0, min(30.0, float(pol.get("process_scrap_pct", 2.0) or 0.0)))
    qa_hold_h = max(0.0, float(pol.get("raw_qa_hold_hours", 2.0) or 0.0))
    qa_hold_days = int(math.ceil(qa_hold_h / 24.0)) if qa_hold_h > 0 else 0
    yield_divisor = max(0.5, 1.0 - scrap_pct / 100.0)

    # 构建周桶（W1..Wn）
    n_weeks = max(4, int(math.ceil(eff_horizon / 7.0)))
    week_buckets: list[dict[str, str]] = []
    for i in range(n_weeks):
        ws = week_start + timedelta(days=i * 7)
        we = ws + timedelta(days=6)
        week_buckets.append(
            {
                "key": ws.isoformat(),
                "label": f"W{i + 1} ({ws.strftime('%m/%d')})",
                "start": ws.isoformat(),
                "end": we.isoformat(),
            }
        )

    def _bucket_for_date(d_str: str) -> str:
        ds = str(d_str or "")[:10]
        if not ds:
            return week_buckets[0]["key"]
        for wb in week_buckets:
            if ds <= wb["end"]:
                return wb["key"]
        return week_buckets[-1]["key"]

    # 读取未完工 MO-* 与滚动 PL-*
    open_mos: list[dict[str, Any]] = []
    try:
        rows = conn.execute(
            """
            SELECT mo_id, sku_id, sku_name, line_code, factory_code, plan_qty,
                   COALESCE(completed_qty, 0) AS completed_qty, due_date,
                   COALESCE(exec_status, '未开工') AS exec_status
            FROM work_orders
            WHERE plan_qty > 0
              AND (? = 'all' OR factory_code = ?)
              AND COALESCE(exec_status, '未开工') NOT IN ('已完工', '已关闭', '已取消', '已完成')
            """,
            (fac, fac),
        ).fetchall()
        for r in rows:
            rem = max(0.0, float(r["plan_qty"] or 0.0) - float(r["completed_qty"] or 0.0))
            if rem <= 0:
                continue
            open_mos.append(
                {
                    "mo_id": str(r["mo_id"]),
                    "sku_id": str(r["sku_id"]),
                    "qty": rem,
                    "due_date": str(r["due_date"] or week_start.isoformat())[:10],
                    "order_type": "firm_mo",
                }
            )
    except sqlite3.OperationalError as exc:
        _LOG.warning("mrp_engine work_orders read skipped: %s", exc)

    lines_map: dict[str, dict[str, Any]] = {}
    try:
        for lr in conn.execute(
            "SELECT * FROM production_lines WHERE COALESCE(status, '启用') != '停用' AND (? = 'all' OR factory_code = ?)",
            (fac, fac),
        ).fetchall():
            lines_map[str(lr["line_code"])] = dict(lr)
    except sqlite3.OperationalError as exc:
        _LOG.warning("mrp_engine production_lines read skipped: %s", exc)

    pl_orders = aps._build_rolling_planned_orders(
        conn,
        factory=fac,
        week_start=week_start,
        eff_horizon=eff_horizon,
        existing_wos=open_mos,
        lines=lines_map,
    )
    all_orders: list[dict[str, Any]] = list(open_mos)
    for p in pl_orders:
        all_orders.append(
            {
                "mo_id": str(p["mo_id"]),
                "sku_id": str(p["sku_id"]),
                "qty": float(p["plan_qty"] or 0.0),
                "due_date": str(p.get("pinned_start_date") or p.get("due_date") or week_start.isoformat())[:10],
                "order_type": "planned_forecast",
            }
        )

    # #042: 读取 BOM 行级损耗率与层级提前期偏置（优先行级 scrap_rate，缺省回退全局 process_scrap_pct）
    bom_scrap_map: dict[tuple[str, str], float] = {}
    bom_lt_offset_map: dict[tuple[str, str], int] = {}
    try:
        from backend.app.db.adapter import table_columns
        bcols = set(table_columns(conn, "bom_items"))
        sc_expr = "COALESCE(scrap_rate, 0.0)" if "scrap_rate" in bcols else "0.0"
        lt_expr = "COALESCE(lead_time_offset_days, 0)" if "lead_time_offset_days" in bcols else "0"
        for br in conn.execute(f"SELECT sku_id, material_id, {sc_expr} AS sr, {lt_expr} AS lto FROM bom_items").fetchall():
            k_bm = (str(br["sku_id"]), str(br["material_id"]))
            sr_val = float(br["sr"] or 0.0)
            if sr_val > 0:
                bom_scrap_map[k_bm] = sr_val if sr_val < 1.0 else sr_val / 100.0
            bom_lt_offset_map[k_bm] = max(0, int(br["lto"] or 0))
    except sqlite3.OperationalError as exc:
        _LOG.debug("mrp_engine bom_items scrap/offset read skipped: %s", exc)

    # BOM 递归展开 -> 提前期偏置周桶毛需求 + 受影响工单追踪（#042）
    bom_graph = sop._load_bom_graph(conn)
    gross_by_mat_wk: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    orders_by_mat: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for ord_item in all_orders:
        try:
            ord_due_dt = date.fromisoformat(str(ord_item["due_date"])[:10])
        except ValueError:
            ord_due_dt = week_start
        leaves = sop._explode_bom_recursive(bom_graph, ord_item["sku_id"], ord_item["qty"])
        for lf in leaves:
            mid = str(lf["material_id"])
            row_scrap = bom_scrap_map.get((str(ord_item["sku_id"]), mid))
            eff_div = max(0.5, 1.0 - row_scrap) if row_scrap is not None else yield_divisor
            req = round(float(lf["req_qty"] or 0.0) / eff_div, 2)
            if req <= 0:
                continue
            # 提前期偏置：行级偏置 + 半成品多级深度偏置（每深一层提前 2 天备料）
            depth = max(1, int(lf.get("level") or 1))
            offset_d = bom_lt_offset_map.get((str(ord_item["sku_id"]), mid), 0) + (depth - 1) * 2
            need_dt = max(week_start, ord_due_dt - timedelta(days=offset_d))
            bk = _bucket_for_date(need_dt.isoformat())
            gross_by_mat_wk[mid][bk] += req
            orders_by_mat[mid].append(
                {
                    "mo_id": ord_item["mo_id"],
                    "sku_id": ord_item["sku_id"],
                    "week": bk,
                    "req_qty": round(req, 1),
                    "order_type": ord_item["order_type"],
                }
            )

    mat_rows: list[dict[str, Any]] = []
    try:
        mat_rows = [dict(r) for r in conn.execute("SELECT * FROM material_inventory ORDER BY material_id").fetchall()]
    except sqlite3.OperationalError as exc:
        _LOG.warning("mrp_engine material_inventory read skipped: %s", exc)

    # 识别当前 APS 已存在缺料拦截的物料（用于区分真·停线急单 vs 未来安全水位补采）
    aps_blocked_mats: set[str] = set()
    try:
        for br in conn.execute(
            """
            SELECT DISTINCT b.material_id
            FROM work_orders w
            JOIN bom_items b ON b.sku_id = w.sku_id
            JOIN material_inventory mi ON mi.material_id = b.material_id
            WHERE (? = 'all' OR w.factory_code = ?)
              AND COALESCE(w.kitting_status, '齐套') IN ('缺料', '部分齐套')
              AND COALESCE(w.exec_status, '未开工') NOT IN ('已完工', '已关闭', '已取消', '已完成')
              AND COALESCE(mi.on_hand, 0) < (b.usage_per_unit * COALESCE(w.plan_qty, 0) + COALESCE(mi.safety_stock, 0))
            """,
            (fac, fac),
        ).fetchall():
            aps_blocked_mats.add(str(br["material_id"]))
    except sqlite3.OperationalError as exc:
        _LOG.debug("mrp_engine aps blocked check skipped: %s", exc)

    # #040: 按 mrp_purchase_orders 行级 (order_qty, eta_date) 分周桶计入在途，杜绝单一标量 ETA 失真
    po_receipts_by_mat_wk: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    po_total_by_mat: dict[str, float] = defaultdict(float)
    try:
        for pr in conn.execute(
            "SELECT material_id, order_qty, eta_date FROM mrp_purchase_orders WHERE status IN ('已下达', '部分到货')"
        ).fetchall():
            pmid = str(pr["material_id"])
            pqty = max(0.0, float(pr["order_qty"] or 0.0))
            peta = str(pr["eta_date"] or "")[:10]
            if pqty > 0:
                pbk = _bucket_for_date(peta) if peta else week_buckets[0]["key"]
                po_receipts_by_mat_wk[pmid][pbk] += pqty
                po_total_by_mat[pmid] += pqty
    except sqlite3.OperationalError as exc:
        _LOG.debug("mrp_engine po receipt read skipped: %s", exc)

    items: list[dict[str, Any]] = []
    for m in mat_rows:
        mid = str(m["material_id"])
        on_hand = float(m.get("on_hand") or 0.0)
        in_transit = float(m.get("in_transit") or 0.0)
        eta_date = str(m.get("eta_date") or "")[:10]
        safety = float(m.get("safety_stock") or 0.0)
        moq = max(1.0, float(m.get("moq") or 100.0))
        lead_days = max(1, int(m.get("lead_time_days") or 7))
        mat_type = str(m.get("material_type") or "")
        unit = str(m.get("unit") or "kg")
        unit_cost = _estimate_material_unit_cost(mat_type, unit)

        mat_po_buckets = dict(po_receipts_by_mat_wk.get(mid, {}))
        residual_transit = max(0.0, round(in_transit - po_total_by_mat.get(mid, 0.0), 1))
        if residual_transit > 0:
            rbk = _bucket_for_date(eta_date) if eta_date else week_buckets[0]["key"]
            mat_po_buckets[rbk] = round(mat_po_buckets.get(rbk, 0.0) + residual_transit, 1)
        raw_beg = on_hand
        roll_beg = on_hand
        min_pab = on_hand
        first_stockout_wk = ""
        first_safety_wk = ""
        weekly_series: list[dict[str, Any]] = []
        planned_orders: list[dict[str, Any]] = []
        total_gross = 0.0
        for wb in week_buckets:
            wk_k = wb["key"]
            g_req = round(float(gross_by_mat_wk[mid].get(wk_k, 0.0)), 1)
            total_gross += g_req
            rcpt = round(mat_po_buckets.get(wk_k, 0.0), 1)
            # 1) 原始未补单轨迹：用于准确判断硬断料周 vs 跌破安全库存周
            raw_end = round(raw_beg + rcpt - g_req, 1)
            if raw_end < 0 and not first_stockout_wk:
                first_stockout_wk = wk_k
            if raw_end < safety and not first_safety_wk:
                first_safety_wk = wk_k
            if raw_end < min_pab:
                min_pab = raw_end
            raw_beg = raw_end

            # 2) 分波滚动请购轨迹：每周按需补足到安全线（按 MOQ 圆整），杜绝把 30 天用量全塞第 1 天
            roll_end = round(roll_beg + rcpt - g_req, 1)
            lot_qty = 0.0
            if roll_end < safety:
                deficit = safety - roll_end
                lot_qty = float(math.ceil(deficit / moq) * moq)
                rel_dt = date.fromisoformat(wk_k) - timedelta(days=lead_days + qa_hold_days)
                planned_orders.append(
                    {
                        "week": wk_k,
                        "label": wb["label"],
                        "release_date": rel_dt.isoformat(),
                        "qty": round(float(math.ceil(lot_qty / max(1.0, float(m.get("pack_size") or 1.0))) * max(1.0, float(m.get("pack_size") or 1.0))) if float(m.get("pack_size") or 0.0) > 1.0 else lot_qty, 1),
                        "est_amount_yuan": round(lot_qty * unit_cost, 0),
                        "trigger": "hard_stockout" if roll_end < 0 else "safety_breach",
                    }
                )
                roll_end = round(roll_end + lot_qty, 1)
            roll_beg = roll_end

            weekly_series.append(
                {
                    "week": wk_k,
                    "label": wb["label"],
                    "gross_req": g_req,
                    "in_transit_receipt": rcpt,
                    "ending_pab": raw_end,
                    "planned_receipt": round(lot_qty, 1),
                    "rolling_pab": roll_end,
                    "below_safety": raw_end < safety,
                    "below_zero": raw_end < 0,
                }
            )

        # 若整期完全无需求且无缺口，跳过无关空料
        net_shortage = round(max(0.0, safety - min_pab), 1)
        if total_gross <= 0 and net_shortage <= 0:
            continue
        suggested_qty = round(sum(float(po["qty"]) for po in planned_orders), 1) if planned_orders else 0.0
        first_wave_qty = float(planned_orders[0]["qty"]) if planned_orders else 0.0
        first_wave_amt = float(planned_orders[0]["est_amount_yuan"]) if planned_orders else 0.0
        aps_blocked_now = mid in aps_blocked_mats and (raw_beg < safety or on_hand < safety or bool(first_stockout_wk))

        hard_overdue = False
        if first_stockout_wk:
            so_rel_dt = date.fromisoformat(first_stockout_wk) - timedelta(days=lead_days + qa_hold_days)
            hard_overdue = (so_rel_dt - as_of_dt).days <= 0

        if first_safety_wk:
            need_dt = date.fromisoformat(first_safety_wk)
            release_dt = need_dt - timedelta(days=lead_days + qa_hold_days)
            days_to_release = (release_dt - as_of_dt).days
            need_by_str = need_dt.isoformat()
            release_str = release_dt.isoformat()
            if aps_blocked_now or (hard_overdue and first_stockout_wk == week_buckets[0]["key"]):
                urgency = "停线急单"
                shortage_severity = "hard_stockout"
            elif hard_overdue:
                urgency = "停线急单"
                shortage_severity = "hard_stockout"
            elif days_to_release <= 0:
                urgency = "今日补采"
                shortage_severity = "safety_breach"
            elif days_to_release <= 7:
                urgency = "本周下单"
                shortage_severity = "safety_breach"
            else:
                urgency = "未来排期"
                shortage_severity = "safety_breach"
        else:
            need_by_str = ""
            release_str = ""
            days_to_release = 999
            urgency = "充足"
            shortage_severity = "ok"

        est_amount = round(suggested_qty * unit_cost, 0)
        impacted_sorted = sorted(orders_by_mat[mid], key=lambda x: (x["week"], -x["req_qty"]))[:6]
        items.append(
            {
                "material_id": mid,
                "material_name": str(m.get("material_name") or mid),
                "material_type": mat_type,
                "supplier": str(m.get("supplier") or ""),
                "unit": unit,
                "unit_cost": unit_cost,
                "on_hand": round(on_hand, 1),
                "in_transit": round(in_transit, 1),
                "eta_date": eta_date,
                "safety_stock": round(safety, 1),
                "moq": moq,
                "lead_time_days": lead_days,
                "qa_hold_days": qa_hold_days,
                "total_gross_req": round(total_gross, 1),
                "min_ending_pab": round(min_pab, 1),
                "net_shortage": net_shortage,
                "suggested_order_qty": suggested_qty,
                "first_wave_qty": first_wave_qty,
                "first_wave_amount_yuan": first_wave_amt,
                "planned_orders": planned_orders,
                "hard_stockout_week": first_stockout_wk,
                "aps_blocked_now": aps_blocked_now,
                "shortage_severity": shortage_severity,
                "est_amount_yuan": est_amount,
                "need_by_date": need_by_str,
                "order_release_date": release_str,
                "days_to_release": days_to_release if first_safety_wk else None,
                "urgency": urgency,
                "impacted_orders": impacted_sorted,
                "weekly": weekly_series,
            }
        )

    urg_rank = {"停线急单": 0, "今日补采": 1, "本周下单": 2, "未来排期": 3, "充足": 4}
    items.sort(key=lambda x: (urg_rank.get(x["urgency"], 9), -float(x["net_shortage"]), x["material_id"]))

    released_pos: list[dict[str, Any]] = []
    try:
        released_pos = [
            dict(r)
            for r in conn.execute("SELECT * FROM mrp_purchase_orders ORDER BY created_at DESC LIMIT 50").fetchall()
        ]
    except sqlite3.OperationalError as exc:
        _LOG.debug("mrp_engine mrp_purchase_orders not yet present: %s", exc)

    need_items = [x for x in items if x["suggested_order_qty"] > 0]
    hard_items = [x for x in need_items if x["urgency"] == "停线急单"]
    warn_items = [x for x in need_items if x["urgency"] == "今日补采"]
    return {
        "as_of_date": as_of_dt.isoformat(),
        "horizon_days": eff_horizon,
        "scrap_pct": scrap_pct,
        "qa_hold_days": qa_hold_days,
        "mo_count": len(open_mos),
        "planned_order_count": len(pl_orders),
        "weeks": week_buckets,
        "summary": {
            "total_materials": len(items),
            "need_order_count": len(need_items),
            "hard_stockout_count": len(hard_items),
            "safety_warn_count": len(warn_items),
            "overdue_count": len(hard_items),
            "this_week_count": sum(1 for x in need_items if x["urgency"] == "本周下单"),
            "future_count": sum(1 for x in need_items if x["urgency"] == "未来排期"),
            "first_wave_spend_yuan": round(sum(float(x["first_wave_amount_yuan"]) for x in need_items), 0),
            "total_est_spend_yuan": round(sum(float(x["est_amount_yuan"]) for x in need_items), 0),
            "released_po_count": sum(1 for p in released_pos if str(p.get("status")) == "已下达"),
        },
        "items": items,
        "released_pos": released_pos,
    }


def release_mrp_purchase_orders(
    conn: sqlite3.Connection,
    *,
    items: list[dict[str, Any]],
    actor: str = "物控计划员",
) -> dict[str, Any]:
    """一键下发采购请购单并闭环回写 material_inventory.in_transit / eta_date。"""
    if not items:
        raise ValueError("请选择至少一项待采购原料")
    _ensure_po_table(conn)
    ts = now_iso()
    as_of_raw = get_as_of_date(conn)
    from backend.app.db.connection import get_as_of_date_obj

    try:
        as_of_dt = date.fromisoformat(str(as_of_raw)[:10])
    except ValueError:
        as_of_dt = get_as_of_date_obj(conn)

    created: list[dict[str, Any]] = []
    for raw in items:
        mid = str(raw.get("material_id") or "").strip().upper()
        qty = float(raw.get("order_qty") or raw.get("suggested_order_qty") or 0.0)
        if not mid or qty <= 0:
            raise ValueError(f"无效采购项：material_id={mid!r}, qty={qty}")
        mrow = conn.execute("SELECT * FROM material_inventory WHERE material_id = ?", (mid,)).fetchone()
        if mrow is None:
            raise ValueError(f"原料主数据不存在：{mid}")
        md = dict(mrow)
        lead_days = max(1, int(md.get("lead_time_days") or 7))
        eta_str = str(raw.get("eta_date") or (as_of_dt + timedelta(days=lead_days)).isoformat())[:10]
        need_str = str(raw.get("need_by_date") or eta_str)[:10]
        rel_str = str(raw.get("order_release_date") or as_of_dt.isoformat())[:10]
        unit_cost = float(raw.get("unit_cost") or _estimate_material_unit_cost(str(md.get("material_type") or ""), str(md.get("unit") or "kg")))
        est_amt = round(qty * unit_cost, 0)
        po_id = f"PO-{as_of_dt.strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
        impacted = str(raw.get("impacted_mos") or "")

        conn.execute(
            """
            INSERT INTO mrp_purchase_orders
            (po_id, material_id, material_name, supplier, order_qty, unit, unit_cost, est_amount,
             need_by_date, order_release_date, eta_date, status, impacted_mos, actor, created_at, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,'已下达',?,?,?,?)
            """,
            (
                po_id,
                mid,
                str(md.get("material_name") or mid),
                str(md.get("supplier") or ""),
                round(qty, 1),
                str(md.get("unit") or "kg"),
                unit_cost,
                est_amt,
                need_str,
                rel_str,
                eta_str,
                impacted,
                actor,
                ts,
                ts,
            ),
        )
        inventory_repo.add_material_in_transit(conn, mid, round(qty, 1), eta_str)
        created.append(
            {
                "po_id": po_id,
                "material_id": mid,
                "material_name": str(md.get("material_name") or mid),
                "order_qty": round(qty, 1),
                "unit": str(md.get("unit") or "kg"),
                "eta_date": eta_str,
                "est_amount": est_amt,
                "status": "已下达",
            }
        )

    append_audit(
        conn,
        actor=actor,
        action_type="MRP采购单下发回写",
        target_obj=f"{len(created)} 张 PO ({','.join(c['po_id'] for c in created[:3])})",
        before_val="待下发请购",
        after_val=f"已下达并回写在途（合计估算 ¥{sum(c['est_amount'] for c in created):,.0f}）",
        approval_status="已下达",
    )
    bump_write_version(conn)
    return {"created_count": len(created), "created_pos": created}


def cancel_mrp_purchase_order(
    conn: sqlite3.Connection,
    *,
    po_id: str,
    actor: str = "物控计划员",
) -> dict[str, Any]:
    """撤销已下达 MRP 采购单并精确回滚 material_inventory.in_transit。"""
    _ensure_po_table(conn)
    row = conn.execute("SELECT * FROM mrp_purchase_orders WHERE po_id = ?", (po_id,)).fetchone()
    if row is None:
        raise ValueError(f"未找到采购单：{po_id}")
    if str(row["status"]) != "已下达":
        raise ValueError(f"采购单 {po_id} 当前状态为「{row['status']}」，无法重复撤销")
    qty = float(row["order_qty"] or 0.0)
    mid = str(row["material_id"])
    ts = now_iso()
    conn.execute("UPDATE mrp_purchase_orders SET status = '已撤销', updated_at = ? WHERE po_id = ?", (ts, po_id))
    inventory_repo.subtract_material_in_transit(conn, mid, qty)
    # #040: 重算剩余在途 PO 的最早 eta_date 并刷新 material_inventory 冗余快照
    rem_row = conn.execute(
        "SELECT MIN(eta_date) AS min_eta, COALESCE(SUM(order_qty), 0.0) AS rem_po FROM mrp_purchase_orders WHERE material_id = ? AND status IN ('已下达', '部分到货') AND eta_date != ''",
        (mid,),
    ).fetchone()
    next_eta = str(rem_row["min_eta"] or "") if rem_row and rem_row["min_eta"] else ""
    cur_inv = conn.execute("SELECT in_transit FROM material_inventory WHERE material_id = ?", (mid,)).fetchone()
    cur_it = float(cur_inv["in_transit"] or 0.0) if cur_inv else 0.0
    if next_eta:
        inventory_repo.update_material_fields(conn, mid, {"eta_date": next_eta})
    elif cur_it <= 1e-6:
        inventory_repo.update_material_fields(conn, mid, {"eta_date": ""})
    append_audit(
        conn,
        actor=actor,
        action_type="撤销MRP采购单",
        target_obj=f"{po_id} ({mid})",
        before_val=f"已下达 {qty:,.1f}",
        after_val="已撤销并回滚在途",
        approval_status="已撤销",
    )
    bump_write_version(conn)
    return {"po_id": po_id, "material_id": mid, "reverted_qty": qty, "status": "已撤销"}
