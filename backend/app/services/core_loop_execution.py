"""V8 车间执行闭环（从 core_loop.py 抽离，零循环导入）。

覆盖：报工、完工入库、质检放行、成品批次初始化、销售出货与实绩回写、执行看板与批量导入。
"""

from __future__ import annotations

import csv
import io
import json
import math
import sqlite3
import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any

from backend.app.db.cache import bump_write_version
from backend.app.db.connection import append_audit, now_iso
from backend.app.db.repositories import (
    demand_forecast_repo,
    inventory_repo,
    mfg_engineering_repo,
)
import logging
_LOG = logging.getLogger(__name__)


def _next_id(conn: sqlite3.Connection, table: str, col: str, prefix: str) -> str:
    rows = conn.execute(f"SELECT {col} AS v FROM {table}").fetchall()
    nums = []
    for r in rows:
        s = str(r["v"] or "")
        if s.startswith(prefix):
            tail = s[len(prefix):]
            digits = "".join(ch for ch in tail if ch.isdigit())
            if digits.isdigit():
                nums.append(int(digits))
    n = max(nums, default=0) + 1
    return f"{prefix}{n:04d}"


def report_work_order(
    conn: sqlite3.Connection,
    *,
    mo_id: str,
    good_qty: float,
    scrap_qty: float = 0.0,
    actual_hours: float = 0.0,
    report_date: str | None = None,
    operator: str = "车间班长",
    notes: str = "",
    deps: dict[str, Any],
) -> dict[str, Any]:
    """车间报工：记录实际完工与报废；剩余未完量自动收缩并钉到次日续排，完工则关闭工单。"""
    _anchor_date = deps["_anchor_date"]
    ensure_v8_schema = deps["ensure_v8_schema"]
    ensure_v8_schema(conn)
    mid = mo_id.strip()
    wo = conn.execute("SELECT * FROM work_orders WHERE mo_id = ?", (mid,)).fetchone()
    if wo is None:
        raise ValueError(f"未找到工单：{mid}")
    cancel_status = str(wo["exec_status"] or "")
    if cancel_status == "已完工":
        raise ValueError(f"工单 {mid} 已完工，不能继续报工")
    gq = float(good_qty or 0.0)
    sq = float(scrap_qty or 0.0)
    ah = float(actual_hours or 0.0)
    if gq <= 0 and sq <= 0:
        raise ValueError("完工数量与报废数量不能同时为 0")
    if gq < 0 or sq < 0 or ah < 0:
        raise ValueError("报工数量与工时不能为负数")
    rem_before = float(wo["plan_qty"] or 0.0)
    if gq > rem_before + 0.01:
        raise ValueError(f"本次良品 {gq:g} 超过工单剩余可报量 {rem_before:g} 箱（报废 {sq:g} 单列记录不冲减待产良品）")
    anchor = _anchor_date(conn)
    rdate = str(report_date or anchor.isoformat())[:10]
    try:
        rdt = date.fromisoformat(rdate)
    except ValueError as exc:
        raise ValueError(f"报工日期非法：{report_date}") from exc
    # 冻结区/未开工也要允许报工（在排工单可执行）；仅已完工拦截
    orig = float(wo["original_plan_qty"] or 0.0)
    if orig <= 0:
        orig = rem_before + float(wo["completed_qty"] or 0.0) + float(wo["scrap_qty"] or 0.0)
    remaining = round(max(0.0, rem_before - gq), 2)
    completed = round(float(wo["completed_qty"] or 0.0) + gq, 2)
    scrap_total = round(float(wo["scrap_qty"] or 0.0) + sq, 2)
    rate = float(wo["net_rate"] or 0.0)
    if rate <= 0:
        try:
            rate = deps["resolve_sku_line_rate"](conn, str(wo["sku_id"]), str(wo["line_code"]))
        except Exception:
            rate = 60.0
    new_hours = round(remaining / max(rate, 1.0), 2) if remaining > 0.01 else 0.0
    next_day = (rdt + timedelta(days=1)).isoformat() if remaining > 0.01 else ""
    exec_status = "在制续排" if remaining > 0.01 else "已完工"
    from backend.app.db.repositories import work_order_repo
    work_order_repo.apply_work_order_execution_report(
        conn,
        mid,
        original_plan_qty=orig,
        completed_qty=completed,
        scrap_qty=scrap_total,
        plan_qty=remaining,
        remaining_qty=remaining,
        plan_hours=new_hours,
        exec_status=exec_status,
        pinned_start_date=next_day,
        notes=(
            f"报工良品累计 {completed:,.0f} 箱 / 报废 {scrap_total:,.0f} 箱；"
            + (f"剩余 {remaining:,.0f} 箱自动滚入 {next_day} 在制续排" if remaining > 0.01 else "已全部报工完工")
        ),
    )
    rid = _next_id(conn, "mes_production_reports", "report_id", "RPT-")
    ts = now_iso()
    conn.execute(
        "INSERT INTO mes_production_reports (report_id, mo_id, report_date, good_qty, scrap_qty, actual_hours, operator, notes, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (rid, mid, rdate, round(gq, 2), round(sq, 2), round(ah, 2), operator, notes, ts),
    )
    # 同步旧执行总览表（累计口径），保持历史外围功能与报表不变
    try:
        tot_rep = conn.execute(
            "SELECT SUM(good_qty) AS g, SUM(scrap_qty) AS s, SUM(actual_hours) AS h FROM mes_production_reports WHERE mo_id = ?",
            (mid,),
        ).fetchone()
        cum_g = float(tot_rep["g"] or 0.0)
        cum_s = float(tot_rep["s"] or 0.0)
        cum_h = float(tot_rep["h"] or 0.0)
        wk = rdt - timedelta(days=rdt.weekday())
        ach = round(cum_g / max(orig, 1e-6), 4)
        on_time = "是" if ach >= 0.95 else "否"
        from backend.app.db.repositories import work_order_repo as _wo_repo_rep
        _wo_repo_rep.upsert_work_order_report(
            conn,
            {
                "mo_id": mid,
                "sku_id": str(wo["sku_id"]),
                "sku_name": str(wo["sku_name"]),
                "line_code": str(wo["line_code"]),
                "line_name": str(wo["line_name"]),
                "week_start": wk.isoformat(),
                "week_end": (wk + timedelta(days=6)).isoformat(),
                "plan_hours": float(wo["plan_hours"] or 0.0),
                "actual_hours": round(cum_h, 2),
                "dev_hours": round(cum_h - float(wo["plan_hours"] or 0.0), 2),
                "plan_qty": orig,
                "actual_qty": cum_g,
                "achieve_rate": ach,
                "dev_cause": "正常" if on_time == "是" else "报废/效率偏差",
                "on_time_flag": on_time,
                "on_time_label": "准时" if on_time == "是" else "延期",
                "notes": f"V8 报工回流（{rid}）",
            },
            conflict_update_cols=(
                "actual_hours", "dev_hours", "actual_qty", "achieve_rate",
                "on_time_flag", "on_time_label", "notes",
            ),
        )
    except Exception as _exc:
        _LOG.debug("ignored non-fatal error in services/core_loop_execution.py:158: %s", _exc)
    # 清除排程缓存以便下一次 APS 立即承接剩余量
    from backend.app.db.repositories.aps_schedule_repo import invalidate_active_schedule_lines
    invalidate_active_schedule_lines(conn, [str(wo["line_code"] or "")], reason="core_loop.report_work_order")
    append_audit(
        conn, actor=operator, action_type="车间报工", target_obj=f"{mid} ({rid})",
        before_val=f"剩余待产 {rem_before:,.0f} 箱", after_val=f"良品 {gq:,.0f} / 报废 {sq:,.0f} / 剩余 {remaining:,.0f} 箱（{exec_status}）",
        approval_status="已生效", notes=f"报工日期 {rdate}；{notes or 'MES 报工回流'}",
    )
    bump_write_version(conn)
    return {
        "report_id": rid,
        "mo_id": mid,
        "sku_id": str(wo["sku_id"]),
        "good_qty": round(gq, 2),
        "scrap_qty": round(sq, 2),
        "remaining_qty": remaining,
        "completed_qty": completed,
        "remaining_hours": new_hours,
        "exec_status": exec_status,
        "next_day_continuation_date": next_day,
        "achievement_pct": round((completed / max(orig, 1.0)) * 100.0, 1),
    }


def receipt_finished_goods(
    conn: sqlite3.Connection,
    *,
    mo_id: str,
    qty: float,
    warehouse_code: str = "",
    production_date: str | None = None,
    auto_release: bool = False,
    operator: str = "仓库管理员",
    deps: dict[str, Any],
) -> dict[str, Any]:
    """完工入库：按实际合格完工量生成带生产日期/保质期的成品批次（待检），扣减多级 BOM 原料库存。"""
    _anchor_date = deps["_anchor_date"]
    _policy = deps["_policy"]
    ensure_v8_schema = deps["ensure_v8_schema"]
    expand_bom_tree = deps["expand_bom_tree"]
    ensure_v8_schema(conn)
    mid = mo_id.strip()
    wo = conn.execute("SELECT * FROM work_orders WHERE mo_id = ?", (mid,)).fetchone()
    if wo is None:
        raise ValueError(f"未找到工单：{mid}")
    q = float(qty or 0.0)
    if q <= 0:
        raise ValueError("入库数量必须大于 0")
    completed = float(wo["completed_qty"] or 0.0)
    received = float(wo["received_qty"] or 0.0)
    if completed <= 0:
        raise ValueError(f"工单 {mid} 尚未报工合格完工，不能完工入库")
    if q > completed - received + 0.01:
        raise ValueError(f"入库数量 {q:g} 超过待入库合格完工量 {max(0.0, completed - received):g} 箱（已完工 {completed:g} / 已入库 {received:g}）")
    sid = str(wo["sku_id"])
    sku = conn.execute("SELECT * FROM skus WHERE sku_id = ?", (sid,)).fetchone()
    sku_name = str(sku["sku_name"] if sku else wo["sku_name"])
    shelf_days = int(sku["shelf_life_days"] or 180) if sku else 180
    anchor = _anchor_date(conn)
    pdate_s = str(production_date or anchor.isoformat())[:10]
    try:
        pdate = date.fromisoformat(pdate_s)
    except ValueError as exc:
        raise ValueError(f"生产日期非法：{production_date}") from exc
    exp_date = (pdate + timedelta(days=shelf_days)).isoformat()
    from backend.app.db.repositories import master_repo as _mr_cl
    wh = _mr_cl.get_default_warehouse_code(conn, preferred=warehouse_code).strip().upper()
    wh_row = conn.execute("SELECT * FROM warehouses WHERE warehouse_code = ?", (wh,)).fetchone()
    if wh_row is None:
        raise ValueError(f"未知仓库：{wh}")
    ts = now_iso()
    seq = len(conn.execute("SELECT batch_no FROM finished_goods_batches WHERE production_date = ?", (pdate_s,)).fetchall()) + 1
    batch_no = f"FG-{sid}-{pdate_s.replace('-', '')}-{seq:02d}"
    pol = _policy(conn)
    qa_hold_h = float(pol.get("fg_qa_hold_hours") or 0.0)
    qa_at = (datetime.fromisoformat(pdate_s + "T08:00:00") + timedelta(hours=qa_hold_h)).strftime("%Y-%m-%d %H:%M") if qa_hold_h > 0 else ts[:16]
    status = "待检"
    inventory_repo.insert_fg_batch(
        conn,
        {
            "batch_no": batch_no,
            "sku_id": sid, "sku_name": sku_name,
            "mo_id": mid,
            "line_code": str(wo["line_code"] or ""),
            "warehouse_code": wh, "production_date": pdate_s, "expiry_date": exp_date,
            "total_shelf_life_days": shelf_days,
            "qty": round(q, 2),
            "remaining_qty": round(q, 2),
            "status": status,
            "qa_release_at": qa_at,
            "qa_checked_at": "",
            "created_at": ts,
            "updated_at": ts,
        },
    )
    # 成品在库增加（待检批次计入在库但净需求可用量中单列扣除，放行后才可用于销售出货）
    ws_row = conn.execute("SELECT * FROM warehouse_sku_stock WHERE warehouse_code = ? AND sku_id = ?", (wh, sid)).fetchone()
    if ws_row is None:
        inventory_repo.insert_warehouse_stock(
            conn,
            warehouse_code=wh,
            sku_id=sid,
            on_hand=round(q, 2),
            min_shelf_life_days=shelf_days,
            total_shelf_life_days=shelf_days,
        )
    else:
        inventory_repo.add_warehouse_on_hand(
            conn,
            wh,
            sid,
            round(q, 2),
            min_total_shelf_life_days=shelf_days,
        )
    fg_row = conn.execute("SELECT * FROM finished_goods_inventory WHERE sku_id = ?", (sid,)).fetchone()
    if fg_row:
        inventory_repo.add_fg_on_hand(conn, sid, round(q, 2))
    # 按多级 BOM 实际消耗扣减原料库存
    tree = expand_bom_tree(conn, sid, q)
    consumed: list[dict[str, Any]] = []
    for leaf in tree["leaf_requirements"]:
        mat_id = leaf["material_id"]
        need = round(float(leaf["qty"]), 3)
        mi = conn.execute("SELECT * FROM material_inventory WHERE material_id = ?", (mat_id,)).fetchone()
        if mi is not None:
            from backend.app.services import planning_clocks as _pc
            old = float(mi["on_hand"] or 0.0)
            new = round(old - need, 3)
            cb = _pc.check_inventory_accuracy_circuit_breaker(conn, item_code=mat_id, book_qty=old, actual_or_post_qty=new, block_negative=True)
            if cb["tripped"] and cb["reason_code"] == "NEGATIVE_STOCK_BLOCKED":
                raise ValueError(cb["reason"])
            inventory_repo.update_material_fields(conn, mat_id, {"on_hand": new})
            consumed.append({"material_id": mat_id, "material_name": leaf["material_name"], "unit": leaf["unit"], "deducted": need, "on_hand_before": round(old, 3), "on_hand_after": new})
            lid = _next_id(conn, "stock_ledger", "ledger_id", "LED-")
            conn.execute(
                "INSERT INTO stock_ledger (ledger_id, move_type, ref_id, sku_id, material_id, batch_no, warehouse_code, qty, occurred_at, notes) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (lid, "完工入库-原料耗用", mid, sid, mat_id, batch_no, wh, round(-need, 3), ts, f"按 BOM 耗用扣减（{batch_no}）"),
            )
        else:
            consumed.append({"material_id": mat_id, "material_name": leaf["material_name"], "unit": leaf["unit"], "deducted": need, "on_hand_before": None, "on_hand_after": None, "warning": "原料库存无台账记录"})
    from backend.app.db.repositories import work_order_repo
    work_order_repo.increment_received_qty(conn, mid, q)
    lid2 = _next_id(conn, "stock_ledger", "ledger_id", "LED-")
    conn.execute(
        "INSERT INTO stock_ledger (ledger_id, move_type, ref_id, sku_id, material_id, batch_no, warehouse_code, qty, occurred_at, notes) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (lid2, "完工入库", mid, sid, "", batch_no, wh, round(q, 2), ts, f"完工入库生成批次 {batch_no}（{status}）"),
    )
    append_audit(
        conn, actor=operator, action_type="完工入库", target_obj=f"{mid} → 批次 {batch_no}",
        before_val=f"待入库 {max(0.0, completed - received):,.0f} 箱", after_val=f"入库 {q:,.0f} 箱（{wh}，效期至 {exp_date}，状态 {status}）",
        approval_status="已生效", notes=f"按 BOM 扣减 {len([x for x in consumed if x.get('on_hand_after') is not None])} 项原料库存",
    )
    release_res = release_finished_batch(conn, batch_no=batch_no, actor=operator, deps=deps) if auto_release else None
    bump_write_version(conn)
    return {
        "batch_no": batch_no,
        "mo_id": mid,
        "sku_id": sid,
        "sku_name": sku_name,
        "qty": round(q, 2),
        "warehouse_code": wh,
        "production_date": pdate_s,
        "expiry_date": exp_date,
        "total_shelf_life_days": shelf_days,
        "status": "已放行" if auto_release else status,
        "qa_release_at": qa_at,
        "materials_consumed": consumed,
        "auto_release": release_res,
    }


def release_finished_batch(
    conn: sqlite3.Connection,
    *,
    batch_no: str = "",
    mo_id: str = "",
    decision: str = "release",
    actor: str = "质检员",
    deps: dict[str, Any],
) -> dict[str, Any]:
    """质检放行/拒收/冻结：待检批次状态流转；放行后可用于 FEFO 销售出货。"""
    ensure_v8_schema = deps["ensure_v8_schema"]
    ensure_v8_schema(conn)
    rows = []
    if batch_no:
        rows = conn.execute("SELECT * FROM finished_goods_batches WHERE batch_no = ?", (batch_no.strip(),)).fetchall()
    elif mo_id:
        rows = conn.execute("SELECT * FROM finished_goods_batches WHERE mo_id = ? AND status = '待检' ORDER BY expiry_date", (mo_id.strip(),)).fetchall()
    if not rows:
        raise ValueError("未找到待检/目标成品批次")
    dec = (decision or "release").strip().lower()
    target = {"release": "已放行", "reject": "已拒收", "freeze": "已冻结"}.get(dec)
    if target is None:
        raise ValueError(f"不支持的质检处置动作：{decision}")
    ts = now_iso()
    out = []
    for r in rows:
        old = str(r["status"])
        if target == "已放行" and old not in ("待检", "已冻结"):
            raise ValueError(f"批次 {r['batch_no']} 当前状态为 {old}，不可放行")
        if target == "已拒收" and old == "已拒收":
            raise ValueError(f"批次 {r['batch_no']} 已拒收，无需重复处置")
        rem = float(r["remaining_qty"] or 0.0)
        new_rem = rem
        if target == "已拒收" and old in ("待检", "已放行", "已冻结"):
            # 完工入库即计入在库；待检/已放行/已冻结批次拒收或报废时均须冲减在库，防止库存永久虚增
            if rem > 0:
                inventory_repo.subtract_warehouse_on_hand(
                    conn, str(r["warehouse_code"]), str(r["sku_id"]), rem, clamp_zero=True
                )
                inventory_repo.subtract_fg_on_hand(conn, str(r["sku_id"]), rem)
                lid = _next_id(conn, "stock_ledger", "ledger_id", "LED-")
                conn.execute(
                    "INSERT INTO stock_ledger (ledger_id, move_type, ref_id, sku_id, material_id, batch_no, warehouse_code, qty, occurred_at, notes) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (lid, "质检拒收冲减", str(r["mo_id"] or r["batch_no"]), str(r["sku_id"]), "", str(r["batch_no"]), str(r["warehouse_code"]), round(-rem, 2), ts, f"质检拒收/报废冲减（原状态：{old}）"),
                )
            new_rem = 0.0
        from backend.app.services import planning_clocks as _pc
        if target == "已冻结" and rem > 0:
            _pc.freeze_batch_qc_hold_sync(conn, sku_id=str(r["sku_id"]), warehouse_code=str(r["warehouse_code"]), qty=rem, batch_no=str(r["batch_no"]), expiry_date=str(r["expiry_date"] or ""), production_date=str(r["production_date"] or ""))
        inventory_repo.update_fg_batch_qa(conn, str(r["batch_no"]), status=target, remaining_qty=new_rem, qa_checked_at=ts, updated_at=ts)
        dd_ev = _pc.evaluate_ddmrp_net_flow_alert(conn, sku_id=str(r["sku_id"]), warehouse_code=str(r["warehouse_code"]), trigger_source=f"qa_{dec}", actor=actor) if target in ("已拒收", "已冻结") else None
        out.append({"batch_no": str(r["batch_no"]), "old_status": old, "new_status": target, "remaining_qty": new_rem, "deducted_qty": round(rem, 2) if target == "已拒收" and old in ("待检", "已放行", "已冻结") else 0.0, "ddmrp_alert": dd_ev})
    append_audit(
        conn, actor=actor, action_type="质检放行处置", target_obj=batch_no or mo_id,
        before_val=f"{len(out)} 个批次", after_val=f"→ {target}", approval_status="已生效",
        notes="待检放行流转完成" if target == "已放行" else f"质检处置：{target}",
    )
    bump_write_version(conn)
    return {"decision": target, "batches": out}


def _writeback_actual_sales(
    conn: sqlite3.Connection,
    *,
    sku_id: str,
    sku_name: str,
    channel: str,
    ship_date: str,
    qty: float,
    ship_ref: str,
) -> dict[str, Any]:
    """销售出货实绩回写 sales_history（按周幂等累加，并保留出货单号审计），返回回写行。"""
    dt = date.fromisoformat(ship_date[:10])
    wk = (dt - timedelta(days=dt.weekday())).isoformat()
    wk_end = (date.fromisoformat(wk) + timedelta(days=6)).isoformat()
    ch = (channel or "商超").strip()[:40]
    sku = conn.execute("SELECT sku_name, category FROM skus WHERE sku_id = ?", (sku_id,)).fetchone()
    sku_nm = str(sku["sku_name"] if sku else sku_name)
    cat = str(sku["category"] if sku else "")
    row = conn.execute(
        "SELECT id, actual_qty, raw_qty FROM sales_history WHERE sku_id = ? AND week_start = ? AND channel = ? AND is_duplicate = '否' ORDER BY id LIMIT 1",
        (sku_id, wk, ch),
    ).fetchone()
    ts = now_iso()
    if row is not None:
        new_qty = round(float(row["actual_qty"] or 0.0) + qty, 2)
        demand_forecast_repo.accumulate_shipment_writeback(
            conn,
            int(row["id"]),
            new_qty=new_qty,
            anomaly_note=f"V8 销售出货实绩回写 {ship_ref} +{qty:g} 箱 ({ts[:16]})",
        )
        rid = int(row["id"])
        old_q = float(row["actual_qty"] or 0.0)
    else:
        rid = demand_forecast_repo.insert_sales_history_row(
            conn,
            week_start=wk,
            week_end=wk_end,
            sku_id=sku_id,
            sku_name=sku_nm,
            category=cat,
            channel=ch,
            order_qty=qty,
            raw_qty=qty,
            clean_adj=0.0,
            actual_qty=qty,
            stockout_days=0,
            is_duplicate="否",
            quality_flag="实销出货回写",
            anomaly_note=f"V8 销售出货实绩回写 {ship_ref} +{qty:g} 箱 ({ts[:16]})",
            uncensored_qty=qty,
            clean_batch_id="SHIP",
        )
        old_q = 0.0
    return {"history_id": rid, "sku_id": sku_id, "week_start": wk, "channel": ch, "added_qty": round(qty, 2), "avg_before": round(old_q, 1), "new_qty": round(old_q + qty, 2)}


_SUB_PACK_UNITS = {"瓶", "袋", "盒", "包", "支", "罐", "个"}


def _convert_qty_to_base(
    conn: sqlite3.Connection,
    sku_id: str,
    qty: float,
    unit: str | None,
) -> tuple[float, float, str]:
    """将订单/单据单位换算为 SKU 基础库存单位（通常为箱）。优先读配置中心 sku_unit_conversions，缺省回退 skus.carton_qty。"""
    sku_row = conn.execute("SELECT unit, carton_qty FROM skus WHERE sku_id = ?", (sku_id,)).fetchone()
    base_unit = str(sku_row["unit"] or "箱").strip() if sku_row else "箱"
    u = (unit or "").strip()
    q = float(qty or 0.0)
    if not u or u == base_unit:
        return round(q, 2), 1.0, base_unit
    from backend.app.db.adapter import safe_execute_optional

    cur = safe_execute_optional(
        conn,
        "SELECT factor_to_base FROM sku_unit_conversions WHERE sku_id = ? AND unit_name = ?",
        (sku_id, u),
    )
    row = cur.fetchone() if cur is not None else None
    if row is None:
        cur_g = safe_execute_optional(
            conn,
            "SELECT factor_to_base FROM sku_unit_conversions WHERE sku_id = '*' AND unit_name = ?",
            (u,),
        )
        row = cur_g.fetchone() if cur_g is not None else None
    if row is not None and row["factor_to_base"]:
        factor = float(row["factor_to_base"])
        return round(q * factor, 2), round(factor, 6), base_unit
    if base_unit == "箱" and u in _SUB_PACK_UNITS:
        carton = max(1.0, float((sku_row["carton_qty"] if sku_row else 24) or 24))
        factor = 1.0 / carton
        return round(q * factor, 2), round(factor, 6), base_unit
    return round(q, 2), 1.0, base_unit


def ensure_initial_finished_batches(conn: sqlite3.Connection, *, deps: dict[str, Any]) -> int:
    """若 finished_goods_batches 为空但 warehouse_sku_stock 有现货，则按各仓现货与剩余效期自动初始化一批真实已放行成品批次，解除初始死锁。"""
    _anchor_date = deps["_anchor_date"]
    ensure_v8_schema = deps["ensure_v8_schema"]
    from backend.app.db.cache import is_readonly_conn

    if is_readonly_conn(conn):
        return 0
    ensure_v8_schema(conn)
    cnt = int(conn.execute("SELECT COUNT(*) AS c FROM finished_goods_batches").fetchone()["c"] or 0)
    if cnt > 0:
        return 0
    try:
        ws_cnt = int(conn.execute("SELECT COUNT(*) AS c FROM warehouse_sku_stock").fetchone()["c"] or 0)
    except Exception:
        ws_cnt = 0
    if ws_cnt == 0:
        # WP-D3: 读路径禁止偷写库存种子
        return 0
    rows = conn.execute(
        """
        SELECT ws.warehouse_code, ws.sku_id, ws.on_hand, ws.min_shelf_life_days, ws.total_shelf_life_days,
               COALESCE(s.sku_name, ws.sku_id) AS sku_name,
               COALESCE(s.main_line, '') AS main_line,
               COALESCE(s.shelf_life_days, 180) AS sku_shelf_life_days
        FROM warehouse_sku_stock ws
        LEFT JOIN skus s ON s.sku_id = ws.sku_id
        WHERE COALESCE(ws.on_hand, 0) > 0
        ORDER BY ws.sku_id, ws.warehouse_code
        """
    ).fetchall()
    if not rows:
        return 0
    anchor = _anchor_date(conn)
    ts = now_iso()
    created = 0
    for r in rows:
        sid = str(r["sku_id"])
        wh = str(r["warehouse_code"])
        oh = round(float(r["on_hand"] or 0.0), 2)
        if oh <= 0:
            continue
        tot_life = max(30, int(r["total_shelf_life_days"] or r["sku_shelf_life_days"] or 180))
        rem_life = max(1, min(tot_life, int(r["min_shelf_life_days"] or int(tot_life * 0.7))))
        exp_date = (anchor + timedelta(days=rem_life)).isoformat()
        prod_date = (anchor + timedelta(days=rem_life - tot_life)).isoformat()
        batch_no = f"INIT-{sid}-{wh}-{anchor.strftime('%Y%m%d')}"
        inventory_repo.insert_fg_batch(
            conn,
            {
                "batch_no": batch_no,
                "sku_id": sid,
                "sku_name": str(r["sku_name"]),
                "mo_id": "INIT-STOCK",
                "line_code": str(r["main_line"] or ""),
                "warehouse_code": wh,
                "production_date": prod_date,
                "expiry_date": exp_date,
                "total_shelf_life_days": tot_life,
                "qty": oh,
                "remaining_qty": oh,
                "status": "已放行",
                "qa_release_at": ts[:16],
                "qa_checked_at": ts,
                "created_at": ts,
                "updated_at": ts,
            },
            ignore_conflict=True,
        )
        created += 1
    return created


def ship_sales_order(
    conn: sqlite3.Connection,
    *,
    order_id: str | None = None,
    sku_id: str | None = None,
    qty: float | None = None,
    customer: str = "",
    channel: str = "",
    ship_date: str | None = None,
    warehouse_code: str | None = None,
    actor: str = "仓库发货员",
    refresh_forecast: bool = False,
    deps: dict[str, Any],
) -> dict[str, Any]:
    """销售出货：客户效期红线校验 → FEFO 扣减已放行成品批次 → 核销订单 → 实绩回写历史销量 → 刷新预测。"""
    _anchor_date = deps["_anchor_date"]
    _policy = deps["_policy"]
    customer_acceptance_rule = deps["customer_acceptance_rule"]
    ensure_v8_schema = deps["ensure_v8_schema"]
    ensure_v8_schema(conn)
    anchor = _anchor_date(conn)
    ship_d = str(ship_date or anchor.isoformat())[:10]
    try:
        ship_dt = date.fromisoformat(ship_d)
    except ValueError as exc:
        raise ValueError(f"出货日期非法：{ship_date}") from exc
    order = None
    order_unit = ""
    raw_order_ship_qty = 0.0
    if order_id:
        order = conn.execute("SELECT * FROM sales_orders WHERE order_id = ?", (order_id.strip(),)).fetchone()
        if order is None:
            raise ValueError(f"未找到销售订单：{order_id}")
        sid = str(order["sku_id"])
        order_unit = str(order["unit"] or "").strip()
        raw_order_ship_qty = float(qty if qty is not None else (float(order["qty"] or 0.0) - float(order["shipped_qty"] or 0.0)))
        customer_name = str(order["customer"] or customer)
        chan = str(channel or order["channel"] or "")
    else:
        sid = str(sku_id or "").strip().upper()
        if not sid:
            raise ValueError("销售出货须指定 order_id 或 sku_id")
        raw_order_ship_qty = float(qty or 0.0)
        customer_name = customer
        chan = channel
        if raw_order_ship_qty <= 0:
            # 未明确订单与数量时，默认按该 SKU 最早未发货订单整单出货
            auto_order = conn.execute(
                "SELECT * FROM sales_orders WHERE sku_id = ? AND status NOT IN ('已取消','已关闭','已发货') AND COALESCE(qty,0) > COALESCE(shipped_qty,0) ORDER BY due_date, order_id LIMIT 1",
                (sid,),
            ).fetchone()
            if auto_order is not None:
                order = auto_order
                order_id = str(auto_order["order_id"])
                order_unit = str(auto_order["unit"] or "").strip()
                raw_order_ship_qty = float(auto_order["qty"] or 0.0) - float(auto_order["shipped_qty"] or 0.0)
                customer_name = str(auto_order["customer"] or customer_name)
                chan = str(chan or auto_order["channel"] or "")
        if raw_order_ship_qty <= 0:
            raise ValueError("出货数量必须大于 0")
    if raw_order_ship_qty <= 0:
        raise ValueError("订单已全部发货或无剩余待发数量")
    sku_row = conn.execute("SELECT * FROM skus WHERE sku_id = ?", (sid,)).fetchone()
    if sku_row is None:
        raise ValueError(f"未找到 SKU：{sid}")
    sku_name = str(sku_row["sku_name"])
    base_unit = str(sku_row["unit"] or "箱").strip()
    eff_order_unit = order_unit or base_unit
    need_qty, conv_factor, base_unit = _convert_qty_to_base(conn, sid, raw_order_ship_qty, eff_order_unit)
    if need_qty <= 0:
        need_qty = 0.01
    pol = _policy(conn)
    rule = customer_acceptance_rule(conn, customer=customer_name, channel=chan, policy=pol)
    accept_ratio = float(rule["min_accept_ratio"])
    shelf_days = int(sku_row["shelf_life_days"] or 180)
    # 候选批次：已放行、有剩余、未过期；按失效日升序（先到期先出 FEFO）
    sql = "SELECT * FROM finished_goods_batches WHERE sku_id = ? AND status = '已放行' AND remaining_qty > 0 ORDER BY expiry_date ASC, production_date ASC, batch_no ASC"
    params: list[Any] = [sid]
    if warehouse_code:
        sql = "SELECT * FROM finished_goods_batches WHERE sku_id = ? AND status = '已放行' AND remaining_qty > 0 AND warehouse_code = ? ORDER BY expiry_date ASC, production_date ASC, batch_no ASC"
        params = [sid, warehouse_code.strip().upper()]
    batches = [dict(r) for r in conn.execute(sql, params).fetchall()]
    eligible: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for b in batches:
        try:
            exp = date.fromisoformat(str(b["expiry_date"])[:10])
        except ValueError:
            continue
        rem_days = (exp - ship_dt).days
        total_days = max(1, int(b["total_shelf_life_days"] or shelf_days))
        ratio = rem_days / total_days
        if rem_days < 0:
            rejected.append({"batch_no": b["batch_no"], "reason": "已过期"})
            continue
        if ratio + 1e-9 < accept_ratio:
            rejected.append({"batch_no": b["batch_no"], "reason": f"剩余效期 {max(0, rem_days)}/{total_days} 天（{ratio*100:.1f}%）低于客户允收红线 {accept_ratio*100:.2f}%", "remaining_days": rem_days})
            continue
        eligible.append({**b, "_ratio": ratio, "_rem_days": rem_days})
    avail = sum(float(b["remaining_qty"] or 0.0) for b in eligible)
    if avail + 1e-6 < need_qty:
        reason = f"可用合格批次不足：需 {need_qty:g} 箱，客户允收效期红线 {accept_ratio*100:.2f}% 下可用 {avail:g} 箱"
        if rejected:
            reason += f"（拦截临期/过期批次 {len(rejected)} 个：{rejected[0]['reason']}）"
        raise ValueError(reason)
    remain_need = need_qty
    shipments: list[dict[str, Any]] = []
    ts = now_iso()
    for b in eligible:
        if remain_need <= 1e-6:
            break
        take = min(remain_need, float(b["remaining_qty"] or 0.0))
        if take <= 1e-6:
            continue
        new_rem = round(float(b["remaining_qty"] or 0.0) - take, 2)
        new_status = "已耗尽" if new_rem <= 0.01 else "已放行"
        inventory_repo.update_fg_batch_remaining(
            conn, str(b["batch_no"]), remaining_qty=new_rem, status=new_status, updated_at=ts
        )
        wh = str(b["warehouse_code"] or "")
        inventory_repo.subtract_warehouse_on_hand(conn, wh, sid, round(take, 2), clamp_zero=True)
        inventory_repo.subtract_fg_on_hand(conn, sid, round(take, 2))
        shp_id = _next_id(conn, "sales_shipments", "shipment_id", "SHP-")
        conn.execute(
            """
            INSERT INTO sales_shipments
            (shipment_id, order_id, customer, channel, sku_id, sku_name, batch_no, qty, warehouse_code, ship_date, actor, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (shp_id, order_id or "", customer_name, chan, sid, sku_name, str(b["batch_no"]), round(take, 2), wh, ship_d, actor, ts),
        )
        lid = _next_id(conn, "stock_ledger", "ledger_id", "LED-")
        conn.execute(
            "INSERT INTO stock_ledger (ledger_id, move_type, ref_id, sku_id, material_id, batch_no, warehouse_code, qty, occurred_at, notes) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (lid, "销售出货", shp_id, sid, "", str(b["batch_no"]), wh, round(-take, 2), ts, f"FEFO 出货（剩余效期 {b['_rem_days']} 天 / {b['_ratio']*100:.1f}%）"),
        )
        shipments.append(
            {
                "shipment_id": shp_id,
                "batch_no": str(b["batch_no"]),
                "warehouse_code": wh,
                "qty": round(take, 2),
                "expiry_date": str(b["expiry_date"]),
                "remaining_shelf_life_days": int(b["_rem_days"]),
                "remaining_shelf_life_pct": round(b["_ratio"] * 100.0, 2),
                "batch_remaining": new_rem,
            }
        )
        remain_need = round(remain_need - take, 2)
    if remain_need > 0.01:
        raise ValueError(f"FEFO 分配后仍差 {remain_need:g} 箱，出货已中止")
    # 核销销售订单
    order_out = None
    if order is not None and order_id:
        shipped_total = float(order["shipped_qty"] or 0.0) + raw_order_ship_qty
        new_status = "已发货" if shipped_total + 0.01 >= float(order["qty"] or 0.0) else "部分发货"
        conn.execute(
            "UPDATE sales_orders SET shipped_qty = ?, shipped_at = ?, status = ? WHERE order_id = ?",
            (round(shipped_total, 2), ts, new_status, order_id),
        )
        order_out = {
            "order_id": order_id,
            "shipped_qty": round(shipped_total, 2),
            "order_qty": float(order["qty"] or 0.0),
            "order_unit": eff_order_unit,
            "base_qty_shipped": round(need_qty, 2),
            "base_unit": base_unit,
            "conversion_factor": conv_factor,
            "status": new_status,
        }
    from backend.app.services import planning_clocks as _pc
    released_pegs = inventory_repo.release_order_soft_pegs(conn, order_id=order_id or "", sku_id=sid, warehouse_code=warehouse_code or "", shipped_qty=need_qty)
    ddmrp_alerts = [_pc.evaluate_ddmrp_net_flow_alert(conn, sku_id=sid, warehouse_code=w, trigger_source="sales_shipment", actor=actor) for w in sorted({str(s["warehouse_code"]) for s in shipments})]
    wb_res = _writeback_actual_sales(conn, sku_id=sid, sku_name=sku_name, channel=chan or str(sku_row["main_channel"] or "商超"), ship_date=ship_d, qty=need_qty, ship_ref=",".join(s["shipment_id"] for s in shipments) or "ship")
    forecast_info: dict[str, Any] = {"refreshed": False}
    if refresh_forecast:
        try:
            from backend.app.services import forecasting

            pipe = forecasting.run_demand_pipeline(conn, trigger_by=f"出货实绩回流 {shipments[0]['shipment_id']}", actor=actor)
            forecast_info = {
                "refreshed": True,
                "version": pipe.get("version"),
                "versions_created": 1,
                "trigger": "真实销售出货回写历史销量并触发需求预测重算",
            }
        except Exception as exc:
            forecast_info = {"refreshed": False, "error": str(exc)[:160]}
    append_audit(
        conn, actor=actor, action_type="销售出货及实绩回流", target_obj=order_id or sid,
        before_val=f"{sid} 需发 {need_qty:g} 箱", after_val=f"FEFO 扣减 {len(shipments)} 个批次 / 实绩回写 {wb_res['week_start']} +{need_qty:g} 箱 / 预测刷新 {forecast_info.get('version') or forecast_info.get('refreshed')}",
        approval_status="已生效", notes=f"客户允收红线 {accept_ratio*100:.2f}% · 拦截不可发批次 {len(rejected)} 个",
    )
    bump_write_version(conn)
    return {
        "sku_id": sid, "sku_name": sku_name, "qty": round(need_qty, 2),
        "base_unit": base_unit,
        "order_qty_shipped": round(raw_order_ship_qty, 2),
        "order_unit": eff_order_unit,
        "conversion_factor": conv_factor,
        "customer": customer_name, "channel": chan, "ship_date": ship_d,
        "acceptance_rule": rule,
        "shipments": shipments,
        "blocked_batches": rejected,
        "order": order_out,
        "actual_writeback": wb_res, "forecast_refresh": forecast_info, "released_soft_pegs": released_pegs, "ddmrp_alerts": ddmrp_alerts,
    }


def get_execution_dashboard(conn: sqlite3.Connection, factory: str | None = None, *, deps: dict[str, Any]) -> dict[str, Any]:
    """车间执行工作台数据：可报工/待入库工单、报工记录、待检/已放行批次、销售订单（含多单位换算）与出货记录。"""
    _policy = deps["_policy"]
    ensure_v8_schema = deps["ensure_v8_schema"]
    ensure_v8_schema(conn)
    ensure_initial_finished_batches(conn, deps=deps)
    fac = (factory or "all").strip() or "all"
    wos = [
        dict(r)
        for r in conn.execute(
            """
            SELECT w.mo_id, w.sku_id, w.sku_name, w.line_code, w.line_name, w.factory_code, w.plan_qty, w.plan_hours,
                   w.due_date, w.priority, w.kitting_status, w.is_frozen, COALESCE(w.exec_status,'未开工') AS exec_status,
                   COALESCE(w.completed_qty,0) AS completed_qty, COALESCE(w.scrap_qty,0) AS scrap_qty,
                   COALESCE(w.original_plan_qty,0) AS original_plan_qty, COALESCE(w.received_qty,0) AS received_qty,
                   w.pinned_start_date
            FROM work_orders w
            WHERE (? = 'all' OR w.factory_code = ?)
              AND (COALESCE(w.plan_qty, 0) > 0 OR COALESCE(w.completed_qty, 0) > COALESCE(w.received_qty, 0))
            ORDER BY w.due_date, w.mo_id
            """,
            (fac, fac),
        ).fetchall()
    ]
    reports = [
        dict(r)
        for r in conn.execute(
            """
            SELECT r.* FROM mes_production_reports r
            LEFT JOIN work_orders w ON w.mo_id = r.mo_id
            WHERE (? = 'all' OR COALESCE(w.factory_code, '') = ?)
            ORDER BY r.created_at DESC, r.report_id DESC LIMIT 200
            """,
            (fac, fac),
        ).fetchall()
    ]
    batches = [
        dict(r)
        for r in conn.execute(
            """
            SELECT b.* FROM finished_goods_batches b
            LEFT JOIN skus s ON s.sku_id = b.sku_id
            WHERE (? = 'all' OR COALESCE(s.factory_code, '') = ?)
            ORDER BY CASE b.status WHEN '待检' THEN 0 WHEN '已冻结' THEN 1 WHEN '已放行' THEN 2 ELSE 3 END,
                     b.expiry_date ASC, b.batch_no DESC
            LIMIT 300
            """,
            (fac, fac),
        ).fetchall()
    ]
    shipments = [
        dict(r)
        for r in conn.execute(
            """
            SELECT sh.* FROM sales_shipments sh
            LEFT JOIN skus s ON s.sku_id = sh.sku_id
            WHERE (? = 'all' OR COALESCE(s.factory_code, '') = ?)
            ORDER BY sh.created_at DESC, sh.shipment_id DESC LIMIT 200
            """,
            (fac, fac),
        ).fetchall()
    ]
    raw_orders = [
        dict(r)
        for r in conn.execute(
            """
            SELECT o.* FROM sales_orders o
            LEFT JOIN skus s ON s.sku_id = o.sku_id
            WHERE (? = 'all' OR COALESCE(s.factory_code, '') = ?)
            ORDER BY o.due_date, o.order_id
            """,
            (fac, fac),
        ).fetchall()
    ]
    orders: list[dict[str, Any]] = []
    for o in raw_orders:
        sid = str(o["sku_id"])
        rem_order = max(0.0, round(float(o.get("qty") or 0.0) - float(o.get("shipped_qty") or 0.0), 2))
        o_unit = str(o.get("unit") or "箱").strip() or "箱"
        rem_base, factor, base_u = _convert_qty_to_base(conn, sid, rem_order, o_unit)
        if o_unit != base_u and factor > 0:
            per_base = round(1.0 / factor, 2) if factor < 1.0 else round(factor, 2)
            conv_hint = (
                f"{rem_order:,.0f} {o_unit} ≈ {rem_base:,.2f} {base_u}（{per_base:g} {o_unit}/{base_u}）"
                if factor < 1.0
                else f"{rem_order:,.0f} {o_unit} = {rem_base:,.2f} {base_u}（1 {o_unit}={per_base:g} {base_u}）"
            )
        else:
            conv_hint = ""
        orders.append(
            {
                **o,
                "base_unit": base_u,
                "conversion_factor": factor,
                "remaining_order_qty": rem_order,
                "remaining_base_qty": rem_base,
                "conversion_hint": conv_hint,
            }
        )
    warehouses = [
        dict(r)
        for r in conn.execute(
            "SELECT warehouse_code, warehouse_name, role, region FROM warehouses WHERE is_active = 1 ORDER BY role ASC, warehouse_code ASC"
        ).fetchall()
    ]
    return {
        "work_orders": wos,
        "reports": reports,
        "batches": batches,
        "shipments": shipments,
        "sales_orders": orders,
        "warehouses": warehouses,
        "policy": {k: _policy(conn).get(k) for k in ("fg_qa_hold_hours", "raw_qa_hold_hours", "shelf_life_acceptance_ratio")},
        "customer_rules": [dict(r) for r in conn.execute("SELECT * FROM customer_shelf_life_rules ORDER BY priority DESC, rule_id").fetchall()],
    }


def import_reports_bulk(conn: sqlite3.Connection, content: bytes, filename: str, actor: str = "车间班长", *, deps: dict[str, Any]) -> dict[str, Any]:
    """报工批量导入（CSV/XLSX 模板）：mo_id, good_qty, scrap_qty, actual_hours, report_date, notes。"""
    _read_tabular_bytes = deps["read_tabular_bytes"]

    _, rows, _, _ = _read_tabular_bytes(filename, content)
    if not rows:
        raise ValueError("导入文件为空")
    out: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for idx, r in enumerate(rows, start=2):
        mo = str(r.get("mo_id") or r.get("工单号") or "").strip()
        try:
            gq = float(str(r.get("good_qty") or r.get("合格完工量") or r.get("完工量") or 0).replace(",", ""))
            sq = float(str(r.get("scrap_qty") or r.get("报废量") or 0).replace(",", "") or 0)
            ah = float(str(r.get("actual_hours") or r.get("实际工时") or 0).replace(",", "") or 0)
            rd = str(r.get("report_date") or r.get("报工日期") or "").strip() or None
            res = report_work_order(conn, mo_id=mo, good_qty=gq, scrap_qty=sq, actual_hours=ah, report_date=rd, operator=actor, notes=str(r.get("notes") or r.get("备注") or "批量模板导入"), deps=deps)
            out.append(res)
        except Exception as exc:
            errors.append({"row_no": idx, "mo_id": mo, "error": str(exc)})
    return {"filename": filename, "processed": len(out), "failed": len(errors), "results": out, "errors": errors}


def import_receipts_bulk(conn: sqlite3.Connection, content: bytes, filename: str, actor: str = "仓库管理员", *, deps: dict[str, Any]) -> dict[str, Any]:
    """完工入库批量模板导入：mo_id, qty, warehouse_code, production_date, auto_release。"""
    _read_tabular_bytes = deps["read_tabular_bytes"]

    _, rows, _, _ = _read_tabular_bytes(filename, content)
    if not rows:
        raise ValueError("导入文件为空")
    out: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for idx, r in enumerate(rows, start=2):
        mo = str(r.get("mo_id") or r.get("工单号") or "").strip()
        try:
            qty = float(str(r.get("qty") or r.get("入库数量") or 0).replace(",", ""))
            from backend.app.db.repositories import master_repo as _mr_cl2
            wh = str(r.get("warehouse_code") or r.get("仓库") or _mr_cl2.get_default_warehouse_code(conn)).strip()
            pdate = str(r.get("production_date") or r.get("生产日期") or "").strip() or None
            auto_rel = str(r.get("auto_release") or r.get("自动放行") or "").strip().lower() in ("1", "true", "是", "yes")
            res = receipt_finished_goods(conn, mo_id=mo, qty=qty, warehouse_code=wh, production_date=pdate, auto_release=auto_rel, operator=actor, deps=deps)
            out.append(res)
        except Exception as exc:
            errors.append({"row_no": idx, "mo_id": mo, "error": str(exc)})
    return {"filename": filename, "processed": len(out), "failed": len(errors), "results": out, "errors": errors}


def import_shipments_bulk(
    conn: sqlite3.Connection,
    content: bytes,
    filename: str,
    actor: str = "仓库发货员",
    *,
    default_ship_date: str | None = None,
    refresh_forecast: bool = False,
    deps: dict[str, Any],
) -> dict[str, Any]:
    """销售出货批量模板导入：order_id, qty, ship_date, warehouse_code, customer, channel。"""
    _read_tabular_bytes = deps["read_tabular_bytes"]

    _, rows, _, _ = _read_tabular_bytes(filename, content)
    if not rows:
        raise ValueError("导入文件为空")
    out: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for idx, r in enumerate(rows, start=2):
        oid = str(r.get("order_id") or r.get("订单号") or "").strip()
        try:
            qty_s = r.get("qty") if r.get("qty") is not None else r.get("出货数量")
            qty = float(str(qty_s).replace(",", "")) if qty_s not in (None, "") else None
            sd = str(r.get("ship_date") or r.get("出货日期") or default_ship_date or "").strip() or None
            res = ship_sales_order(
                conn,
                order_id=oid or None,
                sku_id=(str(r.get("sku_id") or "").strip() or None),
                qty=qty,
                customer=str(r.get("customer") or r.get("客户") or ""),
                channel=str(r.get("channel") or r.get("渠道") or ""),
                ship_date=sd,
                warehouse_code=(str(r.get("warehouse_code") or r.get("仓库") or "").strip() or None),
                actor=actor,
                refresh_forecast=False, deps=deps,
            )
            out.append(res)
        except Exception as exc:
            errors.append({"row_no": idx, "order_id": oid, "error": str(exc)})
    f_info: dict[str, Any] = {"refreshed": False}
    if refresh_forecast and out:
        try:
            from backend.app.services import forecasting

            pipe = forecasting.run_demand_pipeline(conn, trigger_by=f"出货批量导入回流 {filename}", actor=actor)
            f_info = {"refreshed": True, "version": pipe.get("version")}
        except Exception as exc:
            f_info = {"refreshed": False, "error": str(exc)[:160]}
    return {"filename": filename, "processed": len(out), "failed": len(errors), "results": out, "errors": errors, "forecast_refresh": f_info}
