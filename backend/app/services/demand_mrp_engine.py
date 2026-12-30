"""MRP 净需求计算、需求驱动待排工单生成与预测模型白盒配置引擎（Wave 27 自 consensus.py 拆出）。

本模块仅写 pending_work_orders（与 consensus.py 的 sop_consensus* 写表集合完全零重叠），
并通过单向依赖（consensus -> demand_mrp_engine）保持 100% 向后兼容。
"""

from __future__ import annotations

import logging
import sqlite3
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from backend.app.db.connection import now_iso
from backend.app.db.repositories import demand_forecast_repo, master_repo
from backend.app.services import forecasting

_LOG = logging.getLogger(__name__)


def _anchor_monday(conn: sqlite3.Connection) -> date:
    """读取企业基准日（enterprise_config.as_of_date）作为滚动预测起点，避免系统时钟偏移导致跳周。"""
    row = conn.execute("SELECT as_of_date FROM enterprise_config WHERE id = 1").fetchone()
    if row and row["as_of_date"]:
        try:
            d = date.fromisoformat(str(row["as_of_date"])[:10])
            return d - timedelta(days=d.weekday())
        except ValueError as _exc:
            _LOG.debug("ignored non-fatal error in services/demand_mrp_engine.py:29: %s", _exc)
    from backend.app.db.connection import get_as_of_date_obj

    today = get_as_of_date_obj(conn)
    return today - timedelta(days=today.weekday())


def _get_kv_num(conn: sqlite3.Connection, key: str, default: float) -> float:
    row = conn.execute("SELECT val FROM system_kv WHERE k = ?", (key,)).fetchone()
    try:
        return float(row["val"]) if row and row["val"] is not None else default
    except (TypeError, ValueError):
        return default


def _set_kv(conn: sqlite3.Connection, key: str, val: str) -> None:
    from backend.app.db.repositories import enterprise_config_repo
    enterprise_config_repo.set_kv(conn, key, val, updated_at=now_iso()[:10])


def compute_net_requirements(
    conn: sqlite3.Connection,
    *,
    version: str | None = None,
    factory: str = "all",
    safety_stock_days: float | None = None,
    transit_lead_days: int | None = None,
    sku_safety_overrides: dict[str, float] | None = None,
) -> dict[str, Any]:
    """企业级效期感知逐期净需求与批量成型核算（100% 读取 3 仓 SSOT 与统一共享计划策略中心）：
    1. 三段时界与实单冲销：按需求时界/计划时界策略推导毛需求（GR_t）；
    2. 效期感知可用库存：读取全网 3 仓库存，剔除剩余保质期低于商超允收期红线（默认 1/3）的临期批次；
    3. 扣减在制工单（WIP）与在途调拨，并标记可先跨仓调拨（DRP）缓解的分仓缺口；
    4. 经 MOQ / 整锅整罐倍数 / 工艺损耗率放大成型，并按投放窗口拆分为「正式生产工单 (MO)」与「弹性计划订单」。
    """
    import math
    from backend.app.services import planning_policy, sop

    # WP-D3: 读路径禁止偷写库存/APS种子
    shared = planning_policy.get_shared_policy(conn)["policy"]

    ver = forecasting._resolve_version(conn, version)
    fac = factory or "all"
    ss_days = (
        float(safety_stock_days)
        if safety_stock_days is not None
        else float(shared.get("default_safety_stock_days", _get_kv_num(conn, "demand:safety_stock_days", 7.0)))
    )
    ss_days = max(0.0, min(60.0, ss_days))
    transit_days = (
        int(transit_lead_days)
        if transit_lead_days is not None
        else int(shared.get("default_transit_lead_days", _get_kv_num(conn, "demand:transit_lead_days", 2.0)))
    )
    transit_days = max(0, min(14, transit_days))
    acc_ratio = float(shared.get("shelf_life_acceptance_ratio", 0.333))
    lot_rule = str(shared.get("lot_sizing_rule") or "FOQ")
    lot_mult = max(1, int(shared.get("lot_multiple_cases") or 50))
    moq_cases = max(1, int(shared.get("moq_cases") or 200))
    scrap_pct = max(0.0, float(shared.get("process_scrap_pct") or 0.0))
    release_fence_days = max(1, int(shared.get("wo_release_fence_days") or 7))
    consumption_mode = str(shared.get("consumption_mode") or "max_consume")
    prefer_drp = bool(shared.get("prefer_drp_transfer", True))
    overrides = sku_safety_overrides or {}
    from backend.app.services import core_loop

    consume_window = max(1, min(28, int(shared.get("order_consume_window_days") or 7)))
    dyn_ss_enabled = bool(shared.get("dynamic_safety_stock_enabled", False))
    fg_qa_hours = max(0.0, float(shared.get("fg_qa_hold_hours") or 0.0))
    raw_qa_hours = max(0.0, float(shared.get("raw_qa_hold_hours") or 0.0))
    pending_qa = core_loop.pending_qa_qty_by_sku(conn)
    sched_ss: dict[str, float] = {}
    sched_ss_source: dict[str, str] = {}
    try:
        from backend.app.services import sop as _sop_mod

        active_sched = _sop_mod.active_safety_schedules(conn)
        for (sid_s, wc_s), sch_s in active_sched.items():
            sched_ss[sid_s] = round(float(sched_ss.get(sid_s, 0.0)) + float(sch_s.get("safety_stock_qty") or 0.0), 1)
            src_val = str(sch_s.get("source") or "model")
            if sched_ss_source.get(sid_s) != "manual":
                sched_ss_source[sid_s] = "manual" if src_val == "manual" else "model"
    except Exception:
        sched_ss = {}
        sched_ss_source = {}
    # 若 safety_stock_schedules 表存在 source 列但 active_safety_schedules 未带出，补齐读取
    try:
        for _r_src in conn.execute(
            "SELECT sku_id, source FROM safety_stock_schedules ORDER BY effective_from ASC"
        ).fetchall():
            _sid_r = str(_r_src["sku_id"])
            _sr = str(_r_src["source"] or "model")
            if _sid_r not in sched_ss_source or _sr == "manual":
                sched_ss_source[_sid_r] = "manual" if _sr == "manual" else "model"
    except Exception as _exc:
        import logging as _logging

        _logging.getLogger(__name__).debug("safety_stock_schedules source read skipped: %s", _exc)

    anchor_dt = _anchor_monday(conn)
    target_weeks = [anchor_dt.isoformat(), (anchor_dt + timedelta(days=7)).isoformat()]
    weekly = forecasting.get_three_layer_weekly_rows(conn, version=ver, factory=fac)

    fc_by_sku_wk: dict[tuple[str, str], float] = defaultdict(float)
    for r in weekly:
        ws = str(r["week_start"])
        if ws in target_weeks:
            fc_by_sku_wk[(str(r["sku_id"]), ws)] += float(r["current_qty"] or 0.0)

    ord_by_sku_wk: dict[tuple[str, str], float] = defaultdict(float)
    target_dts = [date.fromisoformat(tw) for tw in target_weeks]
    for r in conn.execute(
        """
        SELECT o.sku_id, o.due_date, SUM(o.qty) AS qty
        FROM sales_orders o JOIN skus s ON s.sku_id = o.sku_id
        WHERE o.status NOT IN ('已取消','已关闭') AND (? = 'all' OR s.factory_code = ?)
        GROUP BY o.sku_id, o.due_date
        """,
        (fac, fac),
    ).fetchall():
        try:
            d = date.fromisoformat(str(r["due_date"])[:10])
        except ValueError:
            continue
        assigned = ""
        for tw, td in zip(target_weeks, target_dts):
            delta_days = (d - td).days
            if 0 <= delta_days < consume_window:
                assigned = tw
                break
        if not assigned:
            ws = (d - timedelta(days=d.weekday())).isoformat()
            if ws in target_weeks:
                assigned = ws
        if assigned:
            ord_by_sku_wk[(str(r["sku_id"]), assigned)] += float(r["qty"] or 0.0)

    # 3 仓 SSOT 效期/质检感知库存：批次台账（已放行/待检/临期）+ 未入批次的存量按仓龄效期判定
    wh_by_sku: dict[str, dict[str, float]] = defaultdict(
        lambda: {"total_on_hand": 0.0, "usable_on_hand": 0.0, "near_expiry_excluded": 0.0, "in_transit": 0.0, "safety_stock": 0.0, "avg_wk_demand": 0.0, "drp_transferable": 0.0, "qa_hold_excluded": 0.0}
    )
    batch_agg: dict[tuple[str, str], dict[str, float]] = defaultdict(
        lambda: {"released_ok": 0.0, "released_near": 0.0, "pending": 0.0, "other": 0.0, "total": 0.0}
    )
    try:
        for b in conn.execute(
            "SELECT sku_id, warehouse_code, remaining_qty, expiry_date, total_shelf_life_days, status FROM finished_goods_batches WHERE remaining_qty > 0"
        ).fetchall():
            sid_b = str(b["sku_id"])
            wh_b = str(b["warehouse_code"] or "")
            rq = float(b["remaining_qty"] or 0.0)
            st_b = str(b["status"] or "")
            bkey = (sid_b, wh_b)
            batch_agg[bkey]["total"] += rq
            if st_b == "待检":
                batch_agg[bkey]["pending"] += rq
                continue
            if st_b != "已放行":
                batch_agg[bkey]["other"] += rq
                continue
            try:
                exp_dt = date.fromisoformat(str(b["expiry_date"] or "")[:10])
                rem_b = (exp_dt - anchor_dt).days
                tot_b = max(1, int(b["total_shelf_life_days"] or 180))
                if rem_b >= 0 and (rem_b / tot_b) >= acc_ratio:
                    batch_agg[bkey]["released_ok"] += rq
                else:
                    batch_agg[bkey]["released_near"] += rq
            except ValueError:
                batch_agg[bkey]["released_near"] += rq
    except sqlite3.OperationalError:
        batch_agg = defaultdict(lambda: {"released_ok": 0.0, "released_near": 0.0, "pending": 0.0, "other": 0.0, "total": 0.0})

    for r in conn.execute(
        """
        SELECT sku_id, warehouse_code, on_hand, in_transit, safety_stock, avg_wk_demand,
               min_shelf_life_days, total_shelf_life_days
        FROM warehouse_sku_stock
        """
    ).fetchall():
        sid = str(r["sku_id"])
        wh_c = str(r["warehouse_code"] or "")
        oh = float(r["on_hand"] or 0.0)
        it = float(r["in_transit"] or 0.0)
        ss = float(r["safety_stock"] or 0.0)
        aw = float(r["avg_wk_demand"] or 0.0)
        rem = int(r["min_shelf_life_days"] or 90)
        tot = max(30, int(r["total_shelf_life_days"] or 180))
        rec = wh_by_sku[sid]
        rec["total_on_hand"] += oh
        rec["in_transit"] += it
        rec["safety_stock"] += ss
        rec["avg_wk_demand"] += aw
        bagg = batch_agg.get((sid, wh_c))
        batch_total = float(bagg["total"]) if bagg else 0.0
        legacy_oh = max(0.0, oh - batch_total)
        legacy_usable = 0.0
        if legacy_oh > 0:
            if (rem / tot) < acc_ratio:
                rec["near_expiry_excluded"] += legacy_oh
            else:
                legacy_usable = legacy_oh
        if bagg:
            rec["usable_on_hand"] += float(bagg["released_ok"])
            rec["near_expiry_excluded"] += float(bagg["released_near"]) + float(bagg["other"])
            rec["qa_hold_excluded"] += float(bagg["pending"])
        rec["usable_on_hand"] += legacy_usable
        rec["drp_transferable"] += max(0.0, legacy_usable + (float(bagg["released_ok"]) if bagg else 0.0) - ss * 1.05)

    # 在制/已排产工单量（WIP）按 SKU 汇总
    wip_by_sku: dict[str, float] = defaultdict(float)
    for r in conn.execute(
        """
        SELECT sku_id, SUM(plan_qty) AS qty
        FROM work_orders
        WHERE due_date BETWEEN ? AND ?
          AND (? = 'all' OR factory_code = ?)
          AND mo_id NOT LIKE 'MO-NET-%'
          AND mo_id NOT LIKE 'MO-SF-%'
          AND COALESCE(exec_status, '') != '已完工'
        GROUP BY sku_id
        """,
        (target_weeks[0], (anchor_dt + timedelta(days=13)).isoformat(), fac, fac),
    ).fetchall():
        wip_by_sku[str(r["sku_id"])] = float(r["qty"] or 0.0)

    sku_rows = conn.execute(
        """
        SELECT sku_id, sku_name, category, main_line, factory_code, '箱' AS unit,
               COALESCE(fulfillment_mode, 'MTS') AS fulfillment_mode, COALESCE(is_decoupling_point, 0) AS is_decoupling_point
        FROM skus
        WHERE status != '停产' AND (? = 'all' OR factory_code = ?)
        ORDER BY sku_id
        """,
        (fac, fac),
    ).fetchall()
    from backend.app.services import fulfillment_archetype as _fa_mrp
    coprod_credits = _fa_mrp.aggregate_coproduct_supply_credits(conn, wip_by_sku)

    items: list[dict[str, Any]] = []
    total_net_qty = 0.0
    total_planned_order_qty = 0.0
    total_near_expiry_excluded = 0.0
    formal_mo_count = 0
    planned_order_count = 0

    for s in sku_rows:
        sid = str(s["sku_id"])
        inv = wh_by_sku.get(sid) or {"total_on_hand": 0.0, "usable_on_hand": 0.0, "near_expiry_excluded": 0.0, "in_transit": 0.0, "safety_stock": 0.0, "avg_wk_demand": 0.0, "drp_transferable": 0.0}
        total_oh = round(inv["total_on_hand"], 0)
        qa_hold_qty = round(float(inv.get("qa_hold_excluded") or 0.0), 0)
        usable_oh = round(max(0.0, inv["usable_on_hand"]), 0)
        near_exp = round(inv["near_expiry_excluded"], 0)
        in_tr = round(inv["in_transit"], 0)
        wip_q = round(wip_by_sku.get(sid, 0.0), 0)
        avg_wk = max(50.0, float(inv["avg_wk_demand"] or 0.0))
        daily_dem = avg_wk / 7.0
        ss_info: dict[str, Any] = {"mode": "static", "safety_stock_days": round(ss_days, 1)}
        if sid in overrides:
            base_ss = round(float(overrides[sid]), 0)
        elif dyn_ss_enabled:
            dyn = core_loop.dynamic_safety_stock(conn, sid, shared, transit_days)
            if dyn.get("available"):
                base_ss = round(float(dyn["safety_stock_qty"]), 0)
                ss_info = {"mode": "dynamic", **dyn}
            else:
                base_ss = round(daily_dem * ss_days, 0)
        else:
            base_ss = round(daily_dem * ss_days, 0)
        if sched_ss.get(sid, 0.0) > 0:
            base_ss = max(base_ss, round(float(sched_ss[sid]), 0))
            ss_info = {**ss_info, "schedule_safety_stock_qty": round(float(sched_ss[sid]), 1)}
        ss_qty = base_ss
        ss_src = "manual" if sid in overrides else sched_ss_source.get(sid, "model" if sched_ss.get(sid, 0.0) > 0 else ("dynamic" if dyn_ss_enabled else "static"))
        ss_info["ss_source"] = ss_src

        fc_w1 = fc_by_sku_wk.get((sid, target_weeks[0]), 0.0)
        fc_w2 = fc_by_sku_wk.get((sid, target_weeks[1]), 0.0)
        ord_w1 = ord_by_sku_wk.get((sid, target_weeks[0]), 0.0)
        ord_w2 = ord_by_sku_wk.get((sid, target_weeks[1]), 0.0)

        s_d = dict(s)
        f_mode, is_dp = str(s_d.get("fulfillment_mode") or "MTS").upper(), bool(int(s_d.get("is_decoupling_point") or 0))
        a_w1 = _fa_mrp.compute_archetype_requirement(mode=f_mode, is_decoupling_point=is_dp, forecast_qty=fc_w1, actual_order_qty=ord_w1, safety_stock=ss_qty, on_hand=0.0, in_transit=0.0, open_mo=0.0, consumption_mode=consumption_mode)
        a_w2 = _fa_mrp.compute_archetype_requirement(mode=f_mode, is_decoupling_point=is_dp, forecast_qty=fc_w2, actual_order_qty=ord_w2, safety_stock=0.0, on_hand=0.0, in_transit=0.0, open_mo=0.0)
        gross_w1, gross_w2, ss_qty = a_w1["gross_requirement_qty"], a_w2["gross_requirement_qty"], a_w1["effective_safety_stock"]
        gross_2w = round(gross_w1 + gross_w2, 0)
        cp_credit = float(coprod_credits.get(sid, 0.0))
        effective_supply = usable_oh + in_tr + wip_q + cp_credit
        prelim_src = target_weeks[0] if (gross_w1 + ss_qty > effective_supply) else target_weeks[1]
        prebuild_info = core_loop.peak_prebuild_qty(conn, sid, prelim_src, avg_wk, shared)
        prebuild_qty = float(prebuild_info.get("prebuild_qty") or 0.0)
        if prebuild_qty > 0:
            ss_qty = round(ss_qty + prebuild_qty, 0)
        raw_net = max(0.0, gross_2w + ss_qty - effective_supply)
        drp_suggested = round(min(raw_net * 0.4, inv["drp_transferable"]), 0) if (prefer_drp and raw_net > 0 and inv["drp_transferable"] > 0) else 0.0
        net_qty = round(max(0.0, raw_net - drp_suggested), 0)

        # 批量化成型（工艺损耗放大 + MOQ + 整锅倍数）
        if net_qty > 0:
            with_scrap = net_qty * (1.0 + scrap_pct / 100.0)
            sized = max(float(moq_cases), with_scrap)
            if lot_rule in ("FOQ", "POQ"):
                sized = math.ceil(sized / lot_mult) * lot_mult
            planned_order_qty = round(sized, 0)
        else:
            planned_order_qty = 0.0

        source_wk = target_weeks[0] if (gross_w1 + ss_qty > effective_supply) else target_weeks[1]
        src_dt = date.fromisoformat(source_wk)
        customer_due_dt = src_dt + timedelta(days=6)
        latest_finish_dt = customer_due_dt - timedelta(days=transit_days)
        days_to_finish = (latest_finish_dt - anchor_dt).days
        order_tier = "正式生产工单 (MO)" if (planned_order_qty > 0 and days_to_finish <= release_fence_days) else ("弹性计划订单" if planned_order_qty > 0 else "库存充足")
        if planned_order_qty > 0:
            if order_tier == "正式生产工单 (MO)":
                formal_mo_count += 1
            else:
                planned_order_count += 1

        total_net_qty += net_qty
        total_planned_order_qty += planned_order_qty
        total_near_expiry_excluded += near_exp
        items.append(
            {
                "sku_id": sid, "fulfillment_mode": f_mode, "is_decoupling_point": is_dp, "coproduct_credit_qty": round(cp_credit, 1),
                "sku_name": str(s["sku_name"]),
                "category": str(s["category"]),
                "main_line": str(s["main_line"] or master_repo.get_default_line_code(conn)),
                "factory_code": str(s["factory_code"] or master_repo.get_default_factory_code(conn)),
                "unit": "箱",
                "source_week": source_wk,
                "gross_qty": gross_2w,
                "total_on_hand": total_oh,
                "near_expiry_excluded": near_exp,
                "available_inv": usable_oh,
                "in_transit_qty": in_tr,
                "wip_qty": wip_q,
                "drp_transfer_qty": drp_suggested,
                "safety_stock_qty": ss_qty,
                "net_qty": net_qty,
                "planned_order_qty": planned_order_qty,
                "order_tier": order_tier,
                "customer_due_date": customer_due_dt.isoformat(),
                "latest_finish_date": latest_finish_dt.isoformat(),
                "production_deadline_date": (latest_finish_dt - timedelta(days=math.ceil(fg_qa_hours / 24.0))).isoformat() if fg_qa_hours > 0 else latest_finish_dt.isoformat(),
                "qa_hold_excluded_qty": qa_hold_qty,
                "fg_qa_hold_hours": round(fg_qa_hours, 2),
                "raw_qa_hold_hours": round(raw_qa_hours, 2),
                "safety_stock_detail": ss_info,
                "ss_source": ss_src,
                "prebuild_uplift_qty": round(prebuild_qty, 1),
                "prebuild_info": prebuild_info,
                "order_consume_window_days": consume_window,
            }
        )

    pending_orders = [it for it in items if it["planned_order_qty"] > 0]
    pending_orders.sort(key=lambda x: -x["planned_order_qty"])

    # MRP 多级 BOM 与多工序展开：输出成品齐套校验 + 关键半成品建议工单池（前道加工 + 质检静置缓冲）
    bom_by_sku: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for b in conn.execute("SELECT sku_id, material_id, material_name, unit, usage_per_unit FROM bom_items").fetchall():
        bom_by_sku[str(b["sku_id"])].append(dict(b))
    _mi_cols = set(__import__("backend.app.db.adapter", fromlist=["table_columns"]).table_columns(conn, "material_inventory"))
    if fac != "all" and "factory_code" in _mi_cols:
        _mi_rows = conn.execute(
            "SELECT material_id, SUM(on_hand) AS on_hand FROM material_inventory WHERE factory_code = ? OR COALESCE(factory_code, '') = '' GROUP BY material_id",
            (fac,),
        ).fetchall()
    else:
        _mi_rows = conn.execute("SELECT material_id, on_hand FROM material_inventory").fetchall()
    mat_oh = {str(r["material_id"]): float(r["on_hand"] or 0.0) for r in _mi_rows}
    routing_stage1: dict[str, dict[str, Any]] = {}
    try:
        for rr in conn.execute("SELECT * FROM routing_operations WHERE op_seq = 1").fetchall():
            routing_stage1[str(rr["sku_id"])] = dict(rr)
    except Exception as exc:
        _LOG.warning("load routing_operations op_seq=1 failed: %s", exc)

    semi_finished_orders: list[dict[str, Any]] = []
    routing_by_sku: dict[str, list[dict[str, Any]]] = defaultdict(list)
    try:
        for rr in conn.execute("SELECT * FROM routing_operations ORDER BY sku_id, op_seq").fetchall():
            routing_by_sku[str(rr["sku_id"])].append(dict(rr))
    except Exception as exc:
        _LOG.warning("load routing_operations by sku failed: %s", exc)
    from backend.app.services import inventory_truth as _inv_truth_nr

    qms_blocked_skus, qms_check_failed, qms_error_detail = _inv_truth_nr.load_qms_blocked_skus_fail_closed(conn, factory=fac)

    for it in items:
        pq = float(it["planned_order_qty"] or 0.0)
        sid = it["sku_id"]
        kit_status = "齐套"
        short_list: list[str] = []
        is_qms_blocked = sid in qms_blocked_skus
        if is_qms_blocked:
            short_list.append(qms_blocked_skus[sid])
        if qms_check_failed and pq > 0:
            short_list.append(qms_error_detail)
        tree = core_loop.expand_bom_tree(conn, sid, pq) if pq > 0 else {"tree": [], "leaf_requirements": [], "semi_finished": [], "has_multi_level": False}
        if pq > 0:
            leaf_list = tree.get("leaf_requirements") or []
            if leaf_list:
                for leaf in leaf_list:
                    mid = str(leaf["material_id"])
                    need = float(leaf.get("qty") or 0.0)
                    avail = mat_oh.get(mid, 0.0)
                    if need > avail + 1e-6:
                        short_list.append(f"{mid} {leaf['material_name']} 缺 {round(need - avail, 1)}{leaf['unit']}")
            else:
                for b in bom_by_sku.get(sid, []):
                    need = pq * float(b["usage_per_unit"] or 0.0)
                    avail = mat_oh.get(str(b["material_id"]), need)
                    if need > avail + 1e-6:
                        short_list.append(f"{b['material_id']} {b['material_name']} 缺 {round(need - avail, 1)}{b['unit']}")
            if qms_check_failed:
                kit_status = "待QMS复核"
            elif short_list:
                kit_status = "缺料"
            # 显式多级 BOM 半成品节点 → 生成前道半成品建议工单
            for semi in tree.get("semi_finished") or []:
                smid = str(semi["semi_id"])
                sops = routing_by_sku.get(smid) or []
                sline = str(sops[0]["line_code"]) if sops else str((routing_by_sku.get(sid) or [{}])[0].get("line_code") or it["main_line"])
                srate = max(10.0, float(sops[0]["std_rate"]) if sops else float((routing_by_sku.get(sid) or [{}])[0].get("std_rate") or 90.0))
                swait = float(sops[0]["wait_after_hours"]) if sops else float(shared.get("qc_hold_hours_default", 1.5))
                semi_finished_orders.append(
                    {
                        "sfg_code": smid,
                        "parent_sku_id": sid,
                        "parent_sku_name": it["sku_name"],
                        "stage_name": str(semi.get("stage_name") or (sops[0]["op_name"] if sops else "前道半成品工序")),
                        "line_code": sline,
                        "planned_qty": round(float(semi.get("qty") or 0.0), 1),
                        "est_hours": round(float(semi.get("qty") or 0.0) / srate, 1),
                        "std_rate": round(srate, 2),
                        "qc_hold_hours": swait,
                        "due_date": it["latest_finish_date"],
                        "kitting_status": kit_status,
                        "bom_children": tree.get("leaf_requirements") or [],
                        "notes": str(semi.get("stage_name") or f"半成品 {smid} 完工后转后道 {sid} 包装"),
                        "explicit_semi_bom": True,
                    }
                )
            if not (tree.get("semi_finished") or []):
                r1 = routing_stage1.get(sid)
                if r1:
                    s1_rate = max(10.0, float(r1.get("std_rate") or 100.0))
                    wait_h = float(r1.get("wait_after_hours") or shared.get("qc_hold_hours_default", 1.5))
                    ops_chain = routing_by_sku.get(sid) or [r1]
                    semi_finished_orders.append(
                        {
                            "sfg_code": f"SFG-{sid}",
                            "parent_sku_id": sid,
                            "parent_sku_name": it["sku_name"],
                            "stage_name": str(r1.get("op_name") or "前道配料/烘焙"),
                            "line_code": str(r1.get("line_code") or it["main_line"]),
                            "planned_qty": pq,
                            "est_hours": round(pq / s1_rate, 1),
                            "std_rate": round(s1_rate, 2),
                            "qc_hold_hours": wait_h,
                            "max_wait_hours": float(r1.get("max_wait_hours") or 0.0),
                            "route_stage_count": len(ops_chain),
                            "route_lines": [str(x.get("line_code")) for x in ops_chain],
                            "due_date": it["latest_finish_date"],
                            "kitting_status": kit_status,
                            "notes": str(r1.get("notes") or f"完工后需质检静置 {wait_h}h 再转后道包装"),
                        }
                    )
        if is_qms_blocked:
            kit_status = "QMS隔离拦截"
        it["qms_blocked"] = is_qms_blocked
        it["kitting_status"] = kit_status
        it["shortage_detail"] = "；".join(short_list)
        it["multi_level_bom"] = bool(tree.get("has_multi_level"))
        it["bom_tree"] = tree.get("tree") or []
        it["bom_leaf_requirements"] = tree.get("leaf_requirements") or []
        it["excluded_near_expiry_qty"] = it["near_expiry_excluded"]
        it["wip_and_transit_qty"] = round(float(it["wip_qty"]) + float(it["in_transit_qty"]), 0)
        it["drp_transfer_hint"] = f"建议先跨仓调拨 {int(it['drp_transfer_qty'])} 箱" if float(it["drp_transfer_qty"]) > 0 else ""

    return {
        "version": ver,
        "factory": fac,
        "safety_stock_days": round(ss_days, 1),
        "transit_lead_days": transit_days,
        "policy_snapshot": {
            "shelf_life_acceptance_pct": round(acc_ratio * 100.0, 1),
            "lot_sizing_rule": lot_rule,
            "lot_multiple_cases": lot_mult,
            "moq_cases": moq_cases,
            "process_scrap_pct": scrap_pct,
            "wo_release_fence_days": release_fence_days,
            "consumption_mode": consumption_mode,
        },
        "total_net_qty": round(total_net_qty, 0),
        "total_planned_order_qty": round(total_planned_order_qty, 0),
        "total_near_expiry_excluded": round(total_near_expiry_excluded, 0),
        "total_excluded_near_expiry_qty": round(total_near_expiry_excluded, 0),
        "formal_mo_count": formal_mo_count,
        "planned_order_count": planned_order_count,
        "dynamic_safety_stock_enabled": dyn_ss_enabled,
        "service_level_pct": float(shared.get("safety_stock_service_level_pct") or 95.0),
        "order_consume_window_days": consume_window,
        "fg_qa_hold_hours": round(fg_qa_hours, 2),
        "raw_qa_hold_hours": round(raw_qa_hours, 2),
        "semi_finished_order_count": len(semi_finished_orders),
        "pending_order_count": len(pending_orders),
        "items": items,
        "pending_pool": pending_orders,
        "semi_finished_orders": semi_finished_orders,
    }


def generate_work_orders_from_demand(
    conn: sqlite3.Connection,
    *,
    version: str | None = None,
    factory: str = "all",
    safety_stock_days: float | None = None,
    transit_lead_days: int | None = None,
    sku_safety_overrides: dict[str, float] | None = None,
    actor: str = "需求计划员",
) -> dict[str, Any]:
    """持久化安全库存/物流天数参数，核算净需求生成待排产工单池并联动 APS 重排。"""
    from backend.app.db.connection import append_audit
    from backend.app.services import aps

    # 先确保滚动演示工单/检修基线已就位，再核算净需求，避免首次调用落库后二次调用 WIP 集合漂移
    # WP-D3: 读路径禁止偷写APS种子
    if safety_stock_days is not None:
        _set_kv(conn, "demand:safety_stock_days", str(max(0.0, min(60.0, float(safety_stock_days)))))
    if transit_lead_days is not None:
        _set_kv(conn, "demand:transit_lead_days", str(max(0, min(14, int(transit_lead_days)))))

    net_res = compute_net_requirements(
        conn,
        version=version,
        factory=factory,
        safety_stock_days=safety_stock_days,
        transit_lead_days=transit_lead_days,
        sku_safety_overrides=sku_safety_overrides,
    )

    # 幂等前置收敛：先把弹性工单交期与净需求最新完工日对齐再重算，避免第二次调用因 WIP 窗口漂移导致待排池抖动
    for _converge in range(5):
        changed_due = 0
        for _item in net_res.get("pending_pool") or []:
            _flex = conn.execute(
                "SELECT mo_id, due_date FROM work_orders WHERE sku_id = ? AND is_frozen = 0 ORDER BY due_date DESC LIMIT 1",
                (_item["sku_id"],),
            ).fetchone()
            if _flex is not None and str(_flex["due_date"] or "") != str(_item["latest_finish_date"] or ""):
                from backend.app.db.repositories import work_order_repo
                work_order_repo.update_work_order_fields(
                    conn,
                    str(_flex["mo_id"]),
                    {
                        "due_date": _item["latest_finish_date"],
                        "notes": f"需求定盘净需求联动（安全库存 {net_res['safety_stock_days']}天 / 物流提前 {net_res['transit_lead_days']}天）",
                    },
                )
                changed_due += 1
        if changed_due == 0:
            break
        net_res = compute_net_requirements(
            conn,
            version=version,
            factory=factory,
            safety_stock_days=safety_stock_days,
            transit_lead_days=transit_lead_days,
            sku_safety_overrides=sku_safety_overrides,
        )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS pending_work_orders (
            pool_id TEXT PRIMARY KEY,
            sku_id TEXT NOT NULL,
            sku_name TEXT NOT NULL,
            line_code TEXT NOT NULL,
            factory_code TEXT NOT NULL,
            source_week TEXT NOT NULL,
            gross_qty REAL NOT NULL,
            available_inv REAL NOT NULL,
            safety_stock_qty REAL NOT NULL,
            net_qty REAL NOT NULL,
            customer_due_date TEXT NOT NULL,
            latest_finish_date TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT '待排产',
            created_by TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute("DELETE FROM pending_work_orders WHERE (? = 'all' OR factory_code = ?)", (factory or "all", factory or "all"))

    line_map = {
        str(r["line_code"]): dict(r)
        for r in conn.execute("SELECT line_code, line_name, net_rate, factory_code FROM production_lines").fetchall()
    }
    ts = now_iso()[:10]
    created_pool: list[dict[str, Any]] = []
    synced_wo_cnt = 0
    created_semi_wos: list[str] = []
    from backend.app.services import core_loop

    routing_by_sku: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rr in conn.execute("SELECT * FROM routing_operations ORDER BY sku_id, op_seq").fetchall():
        routing_by_sku[str(rr["sku_id"])].append(dict(rr))
    semi_wo_notes_map: dict[str, list[str]] = defaultdict(list)

    for item in net_res["pending_pool"]:
        pool_id = f"POOL-{item['sku_id']}-{item['source_week'].replace('-', '')}"
        conn.execute(
            """
            INSERT INTO pending_work_orders
            (pool_id, sku_id, sku_name, line_code, factory_code, source_week, gross_qty, available_inv,
             safety_stock_qty, net_qty, customer_due_date, latest_finish_date, status, created_by, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?, '待排产', ?, ?)
            ON CONFLICT(pool_id) DO UPDATE SET
                sku_id=excluded.sku_id, sku_name=excluded.sku_name, line_code=excluded.line_code,
                factory_code=excluded.factory_code, source_week=excluded.source_week,
                gross_qty=excluded.gross_qty, available_inv=excluded.available_inv,
                safety_stock_qty=excluded.safety_stock_qty, net_qty=excluded.net_qty,
                customer_due_date=excluded.customer_due_date, latest_finish_date=excluded.latest_finish_date,
                status=excluded.status, created_by=excluded.created_by, created_at=excluded.created_at
            """,
            (
                pool_id,
                item["sku_id"],
                item["sku_name"],
                item["main_line"],
                item["factory_code"],
                item["source_week"],
                item["gross_qty"],
                item["available_inv"],
                item["safety_stock_qty"],
                item["net_qty"],
                item["customer_due_date"],
                item["latest_finish_date"],
                actor,
                ts,
            ),
        )
        created_pool.append({**item, "pool_id": pool_id})

        existing_flex = conn.execute(
            "SELECT mo_id FROM work_orders WHERE sku_id = ? AND is_frozen = 0 ORDER BY due_date DESC LIMIT 1",
            (item["sku_id"],),
        ).fetchone()
        fg_mo_id = ""
        order_qty = float(item.get("planned_order_qty") or item.get("net_qty") or 0.0)
        if existing_flex:
            fg_mo_id = str(existing_flex["mo_id"])
            from backend.app.db.repositories import work_order_repo
            work_order_repo.update_work_order_fields(
                conn,
                fg_mo_id,
                {
                    "due_date": item["latest_finish_date"],
                    "notes": f"需求定盘净需求联动（安全库存 {net_res['safety_stock_days']}天 / 物流提前 {net_res['transit_lead_days']}天）",
                },
            )
            synced_wo_cnt += 1
        elif order_qty >= 100:
            order_qty = float(item.get("planned_order_qty") or item["net_qty"])
            _route_ops = routing_by_sku.get(str(item["sku_id"])) or []
            _last_op = _route_ops[-1] if _route_ops else {}
            _line_code = str(_last_op.get("line_code") or item["main_line"])
            linfo = line_map.get(_line_code) or line_map.get(item["main_line"]) or next(iter(line_map.values()))
            rate = max(1.0, float(_last_op.get("std_rate") or linfo.get("net_rate") or 60.0))
            plan_h = round(max(0.5, order_qty / rate), 2)
            mo_id = f"MO-NET-{item['sku_id'].replace('SKU-', '')}"
            fg_mo_id = mo_id
            from backend.app.core import hooks

            net_kit = hooks.call_hook(
                "aps.evaluate_wo_kitting",
                conn,
                str(item["sku_id"]),
                order_qty,
                exclude_mo_id=mo_id,
                due_date=str(item["latest_finish_date"] or "")[:10],
            )
            from backend.app.db.repositories import work_order_repo
            work_order_repo.upsert_work_order(
                conn,
                {
                    "mo_id": mo_id,
                    "sku_id": item["sku_id"],
                    "sku_name": item["sku_name"],
                    "line_code": _line_code,
                    "line_name": str(linfo["line_name"]),
                    "factory_code": str(linfo["factory_code"]),
                    "plan_qty": order_qty,
                    "plan_hours": plan_h,
                    "setup_hours": 0.25,
                    "net_rate": rate,
                    "due_date": item["latest_finish_date"],
                    "priority": "中",
                    "is_frozen": 0,
                    "kitting_status": str(net_kit["kitting_status"]),
                    "shortage_detail": str(net_kit["shortage_detail"]),
                    "mat_demand_total": round(float(net_kit["mat_demand_total"]), 2),
                    "mat_gap_total": round(float(net_kit["mat_gap_total"]), 2),
                    "max_gap_ratio": round(float(net_kit["max_gap_ratio"]), 3),
                    "freeze_note": "",
                    "notes": f"{item.get('order_tier', '正式生产工单')} · 净缺口 {item['net_qty']:,.0f} 箱批量成型（源周 {item['source_week']}，齐套校验 {net_kit['kitting_status']}）",
                    "pinned_start_date": "",
                },
            )
            synced_wo_cnt += 1

        # 多级 BOM 显式半成品：生成前道半成品衔接工单（parent_mo_id 关联成品工单，前置工序完工后再转后道）
        if order_qty > 0:
            tree_m = core_loop.expand_bom_tree(conn, item["sku_id"], order_qty)
            for semi in tree_m.get("semi_finished") or []:
                smid = str(semi["semi_id"])
                sops = routing_by_sku.get(smid) or []
                pops = routing_by_sku.get(item["sku_id"]) or []
                sref = sops[0] if sops else (pops[0] if pops else {})
                sline = str(sref.get("line_code") or item["main_line"])
                slinfo = line_map.get(sline) or next(iter(line_map.values()))
                srate = max(1.0, float(sref.get("std_rate") or slinfo.get("net_rate") or 60.0))
                sqty = round(float(semi.get("qty") or 0.0), 1)
                s_hours = round(max(0.5, sqty / srate), 2)
                sm_mo = f"MO-SF-{item['sku_id'].replace('SKU-', '')}-{smid.replace('SFG-', '').replace(' ', '')}"[:40]
                try:
                    sdue = (date.fromisoformat(str(item["latest_finish_date"])[:10]) - timedelta(days=1)).isoformat()
                except ValueError:
                    sdue = str(item["latest_finish_date"])
                from backend.app.db.repositories import work_order_repo
                work_order_repo.upsert_work_order(
                    conn,
                    {
                        "mo_id": sm_mo,
                        "sku_id": smid,
                        "sku_name": f"{semi.get('semi_name') or smid}（半成品）",
                        "line_code": sline,
                        "line_name": str(slinfo.get("line_name")),
                        "factory_code": str(item.get("factory_code") or slinfo.get("factory_code") or master_repo.get_default_factory_code(conn)),
                        "plan_qty": sqty,
                        "plan_hours": s_hours,
                        "setup_hours": 0.5,
                        "net_rate": srate,
                        "due_date": sdue,
                        "priority": "高",
                        "is_frozen": 0,
                        "kitting_status": item.get("kitting_status") or "待校验",
                        "shortage_detail": "",
                        "mat_demand_total": 0,
                        "mat_gap_total": 0,
                        "max_gap_ratio": 0,
                        "freeze_note": "",
                        "notes": f"半成品前置工序 {semi.get('stage_name') or '前道加工'} · 供给成品工单 {fg_mo_id or item['sku_id']} · 后道 {item['sku_name']}",
                        "parent_mo_id": fg_mo_id,
                        "stage_label": str(semi.get("stage_name") or "半成品前道工序"),
                        "order_level": 1,
                        "material_eta_date": "",
                        "pinned_start_date": "",
                    },
                )
                created_semi_wos.append(sm_mo)
                semi_wo_notes_map[fg_mo_id].append(f"{sm_mo}({smid})")

    for _fg, _slist in semi_wo_notes_map.items():
        _row = conn.execute("SELECT notes FROM work_orders WHERE mo_id = ?", (_fg,)).fetchone()
        if _row is not None:
            _old_note = str(_row["notes"] or "")
            _add = "；前道半成品工单 " + "、".join(_slist)
            if _add not in _old_note:
                from backend.app.db.repositories import work_order_repo
                work_order_repo.update_work_order_stage_and_note(conn, _fg, notes=_old_note + _add)

    aps_ov = aps.recompute_aps_v3(conn, factory=factory, horizon_days=14, actor=actor)
    append_audit(
        conn,
        actor=actor,
        action_type="需求定盘生成待排工单池",
        target_obj=f"{net_res['version']} ({factory})",
        before_val=f"安全库存 {net_res['safety_stock_days']}天 · 物流 {net_res['transit_lead_days']}天",
        after_val=f"生成 {len(created_pool)} 笔待排需求（净缺口 {net_res['total_net_qty']:,.0f} 箱），同步 {synced_wo_cnt} 笔 APS 弹性工单",
        approval_status="已生效",
        notes="阶段一：需求定盘 → 净需求核算 → APS 重排",
    )

    return {
        **net_res,
        "synced_work_orders": synced_wo_cnt,
        "created_semi_finished_work_orders": created_semi_wos,
        "aps_otd_pct": aps_ov["active_plan"]["otd_pct"],
        "message": f"已按安全库存 {net_res['safety_stock_days']} 天、物流提前 {net_res['transit_lead_days']} 天核算净需求：生成 {len(created_pool)} 笔待排产需求（合计 {net_res['total_net_qty']:,.0f} 箱），并已联动 APS 重排（OTD {aps_ov['active_plan']['otd_pct']}%）",
    }


def get_forecast_config(conn: sqlite3.Connection, *, factory: str = "all", sku_id: str = "") -> dict[str, Any]:
    """返回销售预测页白盒模型构成、特征因子、异常清洗统计与人工可调配置参数。"""
    portfolio = forecasting.build_model_portfolio(conn, factory=factory, sku_id=sku_id)
    anom_row = conn.execute(
        """
        SELECT
            SUM(CASE WHEN stockout_days > 0 THEN 1 ELSE 0 END) AS stockout_cnt,
            SUM(CASE WHEN is_duplicate = '是' THEN 1 ELSE 0 END) AS dup_cnt,
            SUM(CASE WHEN quality_flag != '正常' THEN 1 ELSE 0 END) AS outlier_cnt
        FROM sales_history
        WHERE (? = '' OR sku_id = ?)
        """,
        (sku_id or "", sku_id or ""),
    ).fetchone()
    return {
        **portfolio,
        "available_models": [
            {"value": "auto", "label": "自动多模型留出回测赛马（推荐）"},
            {"value": "LightGBM", "label": "LightGBM 梯度提升树（大促与非线性特征）"},
            {"value": "Prophet", "label": "Prophet 年度双谐波周期分解（季节品）"},
            {"value": "Holt-Winters", "label": "Holt-Winters 阻尼指数平滑（平稳常规品）"},
            {"value": "SARIMA", "label": "SARIMA 季节性自回归（短周期波动）"},
            {"value": "Croston-SBA", "label": "Croston-SBA 间歇需求模型（长尾礼盒）"},
        ],
        "cleaning_stats": {
            "stockout_restored_records": int((anom_row["stockout_cnt"] if anom_row else 0) or 0),
            "duplicate_filtered_records": int((anom_row["dup_cnt"] if anom_row else 0) or 0),
            "outlier_smoothed_records": int((anom_row["outlier_cnt"] if anom_row else 0) or 0),
        },
    }


def update_forecast_config(
    conn: sqlite3.Connection,
    *,
    sku_id: str = "",
    forced_model: str = "auto",
    enable_stockout_restore: bool = True,
    enable_outlier_3sigma: bool = True,
    pullforward_ratio: float = 0.15,
    ci_level: int = 90,
    reason: str = "",
    factory: str = "all",
    actor: str = "需求计划员",
) -> dict[str, Any]:
    """人工调整预测模型策略、异常清洗开关、促后透支系数与置信区间带宽，实时重算区间并留痕审计。"""
    from backend.app.db.cache import bump_write_version
    from backend.app.db.connection import append_audit, now_iso
    from backend.app.services import snapshots

    snap_id = snapshots.create_snapshot(
        conn,
        domain="demand",
        action_label=f"预测模型与参数人工配置（{sku_id or '全集团'} · {forced_model}）",
        target_ref=sku_id or "ALL",
        actor=actor,
    )
    ts = now_iso()
    eff_ci = 80 if ci_level <= 82 else (95 if ci_level >= 93 else 90)
    eff_pf = round(max(0.0, min(0.45, float(pullforward_ratio))), 2)
    eff_model = str(forced_model or "auto").strip() or "auto"

    kv_updates = [
        ("forecast:forced_model", eff_model),
        ("forecast:enable_stockout_restore", "1" if enable_stockout_restore else "0"),
        ("forecast:enable_outlier_3sigma", "1" if enable_outlier_3sigma else "0"),
        ("forecast:pullforward_ratio", str(eff_pf)),
        ("forecast:ci_level", str(eff_ci)),
    ]
    for k, v in kv_updates:
        from backend.app.db.repositories import enterprise_config_repo
        enterprise_config_repo.set_kv(conn, k, v, updated_at=ts[:10])

    import numpy as np

    ver = forecasting._resolve_version(conn, None)
    target_skus = (
        [sku_id]
        if sku_id
        else [
            str(r["sku_id"])
            for r in conn.execute(
                "SELECT sku_id FROM skus WHERE status != '停产' AND (? = 'all' OR factory_code = ?)",
                (factory or "all", factory or "all"),
            ).fetchall()
        ]
    )
    band_scale = 0.08 if eff_ci == 80 else (0.18 if eff_ci == 95 else 0.12)

    # 全量历史周序列（同品类兄弟 SKU 作为类比曲线），供完整预测流水线（hist_dates / future_dates / peer_curves）使用，
    # 不再用空 peer 曲线做扁平外推；基线变更前已由 demand 快照全量备份，回滚可逐行 100% 还原。
    from datetime import date as _date

    hist_by_sku: dict[str, list[tuple[str, float]]] = {}
    cat_by_sku: dict[str, str] = {}
    for r in conn.execute(
        """
        SELECT h.sku_id, s.category, h.week_start,
               SUM(CASE WHEN h.actual_qty IS NOT NULL AND h.actual_qty > 0 THEN h.actual_qty ELSE 0 END) AS act_q
        FROM sales_history h JOIN skus s ON s.sku_id = h.sku_id
        WHERE h.is_duplicate = '否'
        GROUP BY h.sku_id, h.week_start
        ORDER BY h.sku_id, h.week_start
        """
    ).fetchall():
        hist_by_sku.setdefault(str(r["sku_id"]), []).append((str(r["week_start"]), float(r["act_q"] or 0.0)))
        cat_by_sku[str(r["sku_id"])] = str(r["category"] or "其他")

    def _peer_curves(category: str, exclude: str) -> list[np.ndarray]:
        peers: list[np.ndarray] = []
        for other, pts in hist_by_sku.items():
            if other == exclude or cat_by_sku.get(other) != category:
                continue
            arr = np.array([v for _, v in pts], dtype=float)
            if len(arr) >= 6 and float(arr.mean()) > 0:
                peers.append(arr)
        return peers

    recalc_count = 0
    for sid_t in target_skus:
        h_rows = conn.execute(
            """
            SELECT week_start,
                   SUM(CASE WHEN actual_qty IS NOT NULL AND actual_qty > 0 THEN actual_qty ELSE 0 END) AS act_q,
                   SUM(COALESCE(uncensored_qty, actual_qty, 0)) AS rest_q,
                   SUM(stockout_days) AS so_days
            FROM sales_history
            WHERE sku_id = ? AND is_duplicate = '否'
            GROUP BY week_start
            ORDER BY week_start
            """,
            (sid_t,),
        ).fetchall()
        if not h_rows:
            continue
        pos_vals = [float(r["act_q"] or 0.0) for r in h_rows if float(r["act_q"] or 0.0) > 0]
        n_mean = sum(pos_vals) / len(pos_vals) if pos_vals else 0.0
        series_vals: list[float] = []
        hist_dates: list[_date] = []
        for r in h_rows:
            act_v = float(r["act_q"] or 0.0)
            rest_v = max(act_v, float(r["rest_q"] or 0.0))
            so_d = int(r["so_days"] or 0)
            if enable_stockout_restore:
                if so_d > 0 and n_mean > 0 and rest_v <= act_v + 0.1:
                    v = act_v + so_d * n_mean / 7.0 * 0.45
                else:
                    v = rest_v
            else:
                v = act_v
            series_vals.append(max(0.0, float(v)))
            try:
                hist_dates.append(_date.fromisoformat(str(r["week_start"])[:10]))
            except ValueError:
                hist_dates.append(_anchor_monday(conn))
        y_arr = np.array(series_vals, dtype=float)
        if enable_outlier_3sigma and len(y_arr) >= 6:
            mu = float(np.mean(y_arr))
            sd_v = float(np.std(y_arr))
            if sd_v > 0:
                y_arr = np.clip(y_arr, max(0.0, mu - 3.0 * sd_v), mu + 3.0 * sd_v)
        sel_row = conn.execute("SELECT selected_model FROM sku_model_selection WHERE sku_id = ?", (sid_t,)).fetchone()
        use_model = eff_model if eff_model != "auto" else str((sel_row["selected_model"] if sel_row else "") or "LightGBM")
        fb_rows = conn.execute(
            "SELECT week_start FROM forecast_baseline WHERE version = ? AND sku_id = ? ORDER BY week_start",
            (ver, sid_t),
        ).fetchall()
        if not fb_rows:
            continue
        future_dates: list[_date] = []
        for fbr in fb_rows:
            try:
                future_dates.append(_date.fromisoformat(str(fbr["week_start"])[:10]))
            except ValueError:
                future_dates.append(_anchor_monday(conn))
        # 完整流水线：历史日期 + 未来日期 + 同品类类比曲线一起传入模型，避免无参照扁平线
        preds = forecasting._forecast_with_model(
            y_arr,
            use_model,
            len(fb_rows),
            _peer_curves(cat_by_sku.get(sid_t, "其他"), sid_t),
            hist_dates=hist_dates if len(hist_dates) == len(y_arr) else None,
            future_dates=future_dates,
        )
        for idx_p, fbr in enumerate(fb_rows):
            ws_p = str(fbr["week_start"])
            new_base = round(max(0.0, float(preds[idx_p])), 1)
            new_lo = round(max(0.0, new_base * (1.0 - band_scale)), 1)
            new_hi = round(new_base * (1.0 + band_scale), 1)
            demand_forecast_repo.update_forecast_baseline_point(
                conn,
                version=ver,
                sku_id=sid_t,
                week_start=ws_p,
                baseline_qty=new_base,
                selected_model=use_model,
                ci_lower=new_lo,
                ci_upper=new_hi,
                ci_level=eff_ci,
            )
        # 模型重算结果写入当前生效版本基线（写入前已通过 demand 全量快照备份，可一键逐箱回滚）；
        # 模型选择作为覆盖层落库，保留择优记录与回测口径。
        existing_sel = conn.execute("SELECT sku_id FROM sku_model_selection WHERE sku_id = ?", (sid_t,)).fetchone()
        if existing_sel is None:
            demand_forecast_repo.insert_sku_model_selection_override(
                conn, sku_id=sid_t, selected_model=use_model, runner_up_model="",
                selection_reason=f"人工配置模型 · 置信度 {eff_ci}%", history_weeks=len(y_arr), notes="WP-05 模型覆盖层",
            )
        else:
            demand_forecast_repo.update_sku_model_selection_override(
                conn, sku_id=sid_t, selected_model=use_model,
                selection_reason=f"人工配置模型 · 置信度 {eff_ci}%", notes="WP-05 模型覆盖层",
            )
        recalc_count += 1

    bump_write_version(conn)
    append_audit(
        conn,
        actor=actor,
        action_type="人工调整预测模型与白盒参数",
        target_obj=sku_id or "全集团大盘",
        before_val="原预测配置",
        after_val=f"模型 {eff_model} · 缺货还原={'开' if enable_stockout_restore else '关'} · 3σ过滤={'开' if enable_outlier_3sigma else '关'} · 透支系数 {int(eff_pf*100)}% · 置信度 {eff_ci}%",
        approval_status="已生效",
        notes=reason or f"快照 {snap_id}",
    )
    return {
        "snapshot_id": snap_id,
        "recalculated": True,
        "recalculated_skus": recalc_count,
        "config": get_forecast_config(conn, factory=factory, sku_id=sku_id),
    }


