"""全维度高保真模拟推演沙箱引擎（SQLite 内存克隆 + 操作日志重放）。

核心特性：
1. 开启沙箱后，所有需求调整（单SKU编辑/比例调参/批量促销/净需求转工单）与 APS 全部人为干预
   （拖拽换线改期/调SKU节拍/按日调班次加班/新增备用产线/增删改检修/工单新增取消拆单合单急单插队/缺货分货）
   均在 SQLite `:memory:` 克隆库上运行与正式环境 100% 相同的求解逻辑，零正式库污染；
2. 实时输出「正式版 vs 模拟版」核心对比（交付达成率 OTD、产销缺口箱数、最大/平均产线负荷、额外加班换班成本、预测满足率）；
3. 支持沙箱内逐步撤销 Undo、放弃推演（零污染）与「确认覆盖正式版」（先拍全量回滚快照，再事务原子重放落库并生成审计与变更单）。
"""

from __future__ import annotations

import sqlite3
import threading
import uuid
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from backend.app.db.cache import bump_write_version
from backend.app.db.connection import append_audit
from backend.app.services import aps, aps_closed_loop, consensus, snapshots

CST = ZoneInfo("Asia/Shanghai")

_SANDBOX_LOCK = threading.RLock()
_SESSIONS: dict[str, dict[str, Any]] = {}


def _now_str() -> str:
    return datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S")


def _clone_to_memory(live_conn: sqlite3.Connection) -> sqlite3.Connection:
    """将当前正式 SQLite 数据库毫秒级完整克隆到独立内存库。"""
    raw_src = getattr(live_conn, "_raw", live_conn)
    mem = sqlite3.connect(":memory:", check_same_thread=False)
    mem.row_factory = sqlite3.Row
    raw_src.backup(mem)
    return mem


def _describe_op(op_type: str, payload: dict[str, Any]) -> str:
    if op_type == "aps_drag_move":
        return f"拖拽调产：{payload.get('mo_id')} → {payload.get('target_line_code')} ({payload.get('target_start_date')})"
    if op_type == "aps_sku_rate":
        return f"调SKU节拍：{payload.get('sku_id')}@{payload.get('line_code')} → {payload.get('net_rate') or payload.get('eff_factor')}"
    if op_type == "aps_daily_calendar":
        return f"调班次加班：{payload.get('line_code')} {payload.get('plan_date')} ({payload.get('shift_mode')})"
    if op_type == "aps_create_line":
        return f"新增备用产线：{payload.get('line_name')}"
    if op_type == "aps_downtime_create":
        return f"新增{payload.get('down_type', '故障')}：{payload.get('line_code')} {payload.get('start_date')} ({payload.get('impact_h')}h)"
    if op_type == "aps_downtime_update":
        return f"调整检修：#{payload.get('downtime_id')} → {payload.get('start_date')} ({payload.get('impact_h')}h)"
    if op_type == "aps_downtime_delete":
        return f"取消检修：#{payload.get('downtime_id')}"
    if op_type == "aps_wo_create":
        tag = "急单插队" if payload.get("is_urgent_insert") else "新增工单"
        return f"{tag}：{payload.get('sku_id')} {payload.get('qty')}箱 (交期 {payload.get('due_date')})"
    if op_type == "aps_wo_cancel":
        return f"取消工单：{payload.get('mo_id')}"
    if op_type == "aps_wo_split":
        return f"拆单：{payload.get('mo_id')} (首批 {payload.get('split_qty')}箱)"
    if op_type == "aps_wo_merge":
        return f"合单：{','.join(payload.get('mo_ids') or [])}"
    if op_type == "aps_wo_intervene":
        return f"工单干预({payload.get('action')})：{payload.get('mo_id')}"
    if op_type == "aps_line_capacity":
        return f"调整产线日产能：{payload.get('line_code')} → {payload.get('daily_capacity_cases')}箱/天"
    if op_type == "aps_shortage_allocation":
        return f"调整缺货分货比例：{payload.get('sku_id')}"
    if op_type == "demand_upsert":
        return f"需求编辑：{payload.get('sku_id') or '全盘'} {payload.get('week_start')} → {payload.get('consensus_qty')}箱"
    if op_type == "demand_bulk_adjust":
        return f"需求批量调参：{float(payload.get('pct') or 0):+.1f}%"
    if op_type == "demand_promo_apply":
        return f"多SKU促销：{payload.get('promo_name', '临时大促')} (+{payload.get('lift_pct', 20)}%)"
    if op_type == "demand_generate_wo":
        return f"净需求转工单（安全库存 {payload.get('safety_stock_days')}天 / 物流 {payload.get('transit_lead_days')}天）"
    return f"沙箱操作：{op_type}"


def _execute_op(conn: sqlite3.Connection, op_type: str, payload: dict[str, Any], factory: str, actor: str) -> dict[str, Any]:
    """在指定连接（沙箱内存库或正式库）上执行真实业务操作。"""
    p = dict(payload or {})
    if op_type == "aps_drag_move":
        return aps_closed_loop.drag_move_work_order(
            conn,
            mo_id=str(p["mo_id"]),
            target_line_code=str(p["target_line_code"]),
            target_start_date=str(p["target_start_date"]),
            target_due_date=p.get("target_due_date"),
            factory=factory,
            actor=actor,
        )
    if op_type == "aps_sku_rate":
        return aps_closed_loop.update_sku_line_rate(
            conn,
            sku_id=str(p["sku_id"]),
            line_code=str(p["line_code"]),
            net_rate=p.get("net_rate"),
            eff_factor=p.get("eff_factor"),
            factory=factory,
            actor=actor,
        )
    if op_type == "aps_daily_calendar":
        return aps_closed_loop.update_line_daily_calendar(
            conn,
            line_code=str(p["line_code"]),
            plan_date=str(p["plan_date"]),
            shift_mode=str(p.get("shift_mode") or "standard"),
            base_hours=p.get("base_hours"),
            overtime_hours=p.get("overtime_hours"),
            is_off=bool(p.get("is_off", False)),
            notes=str(p.get("notes") or ""),
            factory=factory,
            actor=actor,
        )
    if op_type == "aps_create_line":
        return aps.create_production_line(
            conn,
            line_name=str(p["line_name"]),
            factory_code=str(p.get("factory_code") or "DG"),
            category=str(p.get("category") or "通用"),
            hours_per_day=float(p.get("hours_per_day") or 8.0),
            workdays_per_wk=int(p.get("workdays_per_wk") or 6),
            net_rate=float(p.get("net_rate") or 95.0),
            changeover_min=float(p.get("changeover_min") or 15.0),
            actor=actor,
        )
    if op_type == "aps_downtime_create":
        return aps_closed_loop.create_downtime_event(
            conn,
            line_code=str(p["line_code"]),
            down_type=str(p.get("down_type") or "突发故障"),
            start_date=str(p["start_date"]),
            impact_h=float(p.get("impact_h") or 4.0),
            reason=str(p.get("reason") or ""),
            factory=factory,
            actor=actor,
        )
    if op_type == "aps_downtime_update":
        return aps_closed_loop.update_downtime_window(
            conn,
            downtime_id=int(p["downtime_id"]),
            start_date=p.get("start_date"),
            impact_h=p.get("impact_h"),
            factory=factory,
            actor=actor,
        )
    if op_type == "aps_downtime_delete":
        return aps_closed_loop.delete_downtime_event(
            conn,
            downtime_id=int(p["downtime_id"]),
            factory=factory,
            actor=actor,
        )
    if op_type == "aps_wo_create":
        return aps_closed_loop.create_work_order_managed(
            conn,
            sku_id=str(p["sku_id"]),
            line_code=str(p.get("line_code") or ""),
            qty=float(p.get("qty") or 500.0),
            due_date=str(p["due_date"]),
            priority=str(p.get("priority") or "高"),
            is_urgent_insert=bool(p.get("is_urgent_insert", False)),
            pinned_start_date=str(p.get("pinned_start_date") or ""),
            factory=factory,
            actor=actor,
        )
    if op_type == "aps_wo_cancel":
        return aps_closed_loop.cancel_work_order(
            conn,
            mo_id=str(p["mo_id"]),
            reason=str(p.get("reason") or ""),
            factory=factory,
            actor=actor,
        )
    if op_type == "aps_wo_split":
        return aps_closed_loop.split_work_order(
            conn,
            mo_id=str(p["mo_id"]),
            split_qty=float(p["split_qty"]),
            target_line_code=str(p.get("target_line_code") or ""),
            target_due_date=str(p.get("target_due_date") or ""),
            factory=factory,
            actor=actor,
        )
    if op_type == "aps_wo_merge":
        return aps_closed_loop.merge_work_orders(
            conn,
            mo_ids=list(p.get("mo_ids") or []),
            target_due_date=str(p.get("target_due_date") or ""),
            factory=factory,
            actor=actor,
        )
    if op_type == "aps_wo_intervene":
        return aps_closed_loop.apply_wo_intervention(
            conn,
            mo_id=str(p["mo_id"]),
            action=str(p["action"]),
            new_eta_date=str(p.get("new_eta_date") or ""),
            donor_mo_id=str(p.get("donor_mo_id") or ""),
            material_id=str(p.get("material_id") or ""),
            split_qty=float(p.get("split_qty") or 0.0),
            overtime_hours=int(p.get("overtime_hours") or 0),
            reason=str(p.get("reason") or ""),
            factory=factory,
            actor=actor,
        )
    if op_type == "aps_line_capacity":
        return aps_closed_loop.update_line_capacity(
            conn,
            line_code=str(p["line_code"]),
            daily_capacity_cases=p.get("daily_capacity_cases"),
            net_rate=p.get("net_rate"),
            hours_per_day=p.get("hours_per_day"),
            factory=factory,
            actor=actor,
        )
    if op_type == "aps_shortage_allocation":
        return aps_closed_loop.update_shortage_allocations(
            conn,
            sku_id=str(p["sku_id"]),
            allocations=list(p.get("allocations") or []),
            factory=factory,
            actor=actor,
        )
    if op_type == "demand_upsert":
        return consensus.upsert_consensus(
            conn,
            version=str(p.get("version") or ""),
            week_start=str(p["week_start"]),
            consensus_qty=float(p["consensus_qty"]),
            actor=actor,
            sku_id=str(p.get("sku_id") or "ALL"),
            note=str(p.get("note") or ""),
        )
    if op_type == "demand_bulk_adjust":
        return consensus.bulk_adjust_demand(
            conn,
            version=p.get("version"),
            factory=factory,
            scope_type=str(p.get("scope_type") or "all"),
            scope_value=str(p.get("scope_value") or ""),
            sku_ids=p.get("sku_ids"),
            weeks=p.get("weeks"),
            pct=float(p.get("pct") or 0.0),
            actor=actor,
            note=str(p.get("note") or ""),
        )
    if op_type == "demand_promo_apply":
        return consensus.apply_promo_batch(
            conn,
            version=p.get("version"),
            factory=factory,
            sku_ids=list(p.get("sku_ids") or []),
            weeks=p.get("weeks"),
            lift_pct=float(p.get("lift_pct") or 20.0),
            extra_qty_per_sku=float(p.get("extra_qty_per_sku") or 0.0),
            discount_rate=float(p.get("discount_rate") or 0.92),
            promo_cost_yuan=float(p.get("promo_cost_yuan") or 15000.0),
            promo_name=str(p.get("promo_name") or "沙箱促销测算"),
            actor=actor,
        )
    if op_type == "demand_generate_wo":
        return consensus.generate_work_orders_from_demand(
            conn,
            version=p.get("version"),
            factory=factory,
            safety_stock_days=p.get("safety_stock_days"),
            transit_lead_days=p.get("transit_lead_days"),
            sku_safety_overrides=p.get("sku_safety_overrides"),
            actor=actor,
        )
    raise ValueError(f"不支持的沙箱操作类型：{op_type}")


def _extract_kpis(conn: sqlite3.Connection, factory: str) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    aps_ov = aps.get_aps_overview(conn, factory=factory, plan_id="方案C", allow_overtime=True, horizon_days=14)
    demand_bd = consensus.get_consensus_board(conn, version=None, factory=factory, horizon_weeks=8)
    ap = aps_ov["active_plan"]
    rec = demand_bd.get("reconciliation_summary") or {}
    lines = ap.get("line_summary") or []
    max_load = max((float(x.get("load_pct") or 0.0) for x in lines), default=0.0)
    bn_line = max(lines, key=lambda x: float(x.get("load_pct") or 0.0)) if lines else None
    gap_cases = round(max(0.0, float(rec.get("total_consensus_qty") or 0.0) - float(rec.get("total_aps_scheduled_qty") or 0.0)), 0)
    kpis = {
        "otd_pct": float(ap.get("otd_pct") or 0.0),
        "late_jobs": int(ap.get("late_jobs") or 0),
        "overflow_jobs": int(ap.get("overflow_jobs") or 0),
        "total_jobs": int(ap.get("total_jobs") or 0),
        "avg_load_pct": float(ap.get("load_pct") or 0.0),
        "max_line_load_pct": round(max_load, 1),
        "bottleneck_line": str(bn_line.get("line_name") or "") if bn_line else "",
        "overloaded_days_count": int(ap.get("overloaded_days_count") or 0),
        "overtime_cost_yuan": float(ap.get("overtime_cost") or 0.0),
        "demand_total_qty": float(rec.get("total_consensus_qty") or 0.0),
        "scheduled_total_qty": float(rec.get("total_aps_scheduled_qty") or 0.0),
        "gap_cases": gap_cases,
        "fulfillment_rate_pct": float(rec.get("fulfillment_rate_pct") or 0.0),
    }
    return kpis, aps_ov, demand_bd


def _evaluate_session(live_conn: sqlite3.Connection, session: dict[str, Any]) -> dict[str, Any]:
    factory = str(session.get("factory") or "all")
    actor = str(session.get("actor") or "计划员")
    ops_list: list[dict[str, Any]] = list(session.get("ops") or [])

    formal_kpis, _, _ = _extract_kpis(live_conn, factory)
    mem_conn = _clone_to_memory(live_conn)
    last_op_result: dict[str, Any] | None = None
    try:
        for op in ops_list:
            last_op_result = _execute_op(mem_conn, op["op_type"], op["payload"], factory, actor)
        sandbox_kpis, sb_aps_ov, sb_demand_bd = _extract_kpis(mem_conn, factory)
    finally:
        mem_conn.close()

    extra_cost = round(sandbox_kpis["overtime_cost_yuan"] - formal_kpis["overtime_cost_yuan"], 0)
    comparison = {
        "formal": formal_kpis,
        "sandbox": sandbox_kpis,
        "delta": {
            "otd_pct": round(sandbox_kpis["otd_pct"] - formal_kpis["otd_pct"], 1),
            "gap_cases": round(sandbox_kpis["gap_cases"] - formal_kpis["gap_cases"], 0),
            "max_line_load_pct": round(sandbox_kpis["max_line_load_pct"] - formal_kpis["max_line_load_pct"], 1),
            "avg_load_pct": round(sandbox_kpis["avg_load_pct"] - formal_kpis["avg_load_pct"], 1),
            "extra_cost_yuan": extra_cost,
            "fulfillment_rate_pct": round(sandbox_kpis["fulfillment_rate_pct"] - formal_kpis["fulfillment_rate_pct"], 1),
            "late_jobs": sandbox_kpis["late_jobs"] - formal_kpis["late_jobs"],
        },
    }
    return {
        "session_id": session["session_id"],
        "factory": factory,
        "actor": actor,
        "created_at": session["created_at"],
        "ops_count": len(ops_list),
        "ops": [{"id": o["id"], "op_type": o["op_type"], "label": o["label"], "at": o["at"]} for o in ops_list],
        "comparison": comparison,
        "aps_overview": sb_aps_ov,
        "demand_board": sb_demand_bd,
        "last_op_summary": {
            "squeezed_orders": (last_op_result or {}).get("squeezed_orders") or [],
            "pushed_orders": (last_op_result or {}).get("pushed_orders") or [],
        },
    }


def start_sandbox(live_conn: sqlite3.Connection, *, factory: str = "all", actor: str = "计划员") -> dict[str, Any]:
    sid = f"SB-{uuid.uuid4().hex[:8].upper()}"
    sess = {
        "session_id": sid,
        "factory": factory or "all",
        "actor": actor or "计划员",
        "created_at": _now_str(),
        "ops": [],
    }
    with _SANDBOX_LOCK:
        _SESSIONS[sid] = sess
    return _evaluate_session(live_conn, sess)


def get_sandbox_state(live_conn: sqlite3.Connection, *, session_id: str) -> dict[str, Any]:
    with _SANDBOX_LOCK:
        sess = _SESSIONS.get(session_id)
        if sess is None:
            raise ValueError(f"沙箱会话不存在或已关闭：{session_id}")
        snap = dict(sess)
        snap["ops"] = list(sess["ops"])
    return _evaluate_session(live_conn, snap)


def apply_sandbox_op(
    live_conn: sqlite3.Connection,
    *,
    session_id: str,
    op_type: str,
    payload: dict[str, Any],
    actor: str = "计划员",
) -> dict[str, Any]:
    with _SANDBOX_LOCK:
        sess = _SESSIONS.get(session_id)
        if sess is None:
            raise ValueError(f"沙箱会话不存在或已关闭：{session_id}")
        trial = dict(sess)
        trial_ops = list(sess["ops"])
        op_entry = {
            "id": f"OP-{len(trial_ops) + 1:02d}",
            "op_type": op_type,
            "payload": dict(payload or {}),
            "label": _describe_op(op_type, payload or {}),
            "at": _now_str(),
        }
        trial_ops.append(op_entry)
        trial["ops"] = trial_ops
        trial["actor"] = actor or sess["actor"]

    # 先在独立内存库执行校验，确保非法操作（如拖动冻结工单）不会污染会话日志
    result = _evaluate_session(live_conn, trial)
    with _SANDBOX_LOCK:
        if session_id in _SESSIONS:
            _SESSIONS[session_id]["ops"] = trial_ops
    return result


def undo_sandbox_op(live_conn: sqlite3.Connection, *, session_id: str) -> dict[str, Any]:
    with _SANDBOX_LOCK:
        sess = _SESSIONS.get(session_id)
        if sess is None:
            raise ValueError(f"沙箱会话不存在或已关闭：{session_id}")
        if not sess["ops"]:
            raise ValueError("沙箱内暂无可撤销的操作")
        sess["ops"].pop()
        snap = dict(sess)
        snap["ops"] = list(sess["ops"])
    return _evaluate_session(live_conn, snap)


def commit_sandbox_to_live(
    live_conn: sqlite3.Connection,
    *,
    session_id: str,
    actor: str = "计划员",
    note: str = "",
) -> dict[str, Any]:
    """将沙箱内全部操作原子重放写入正式数据库（先拍全量快照，支持事后一键回滚）。"""
    with _SANDBOX_LOCK:
        sess = _SESSIONS.get(session_id)
        if sess is None:
            raise ValueError(f"沙箱会话不存在或已关闭：{session_id}")
        ops_list = list(sess["ops"])
        factory = str(sess.get("factory") or "all")

    if not ops_list:
        raise ValueError("沙箱内尚未产生任何调整操作，无需覆盖正式版")

    pre_snap = snapshots.create_snapshot(
        live_conn,
        domain="plan_bundle",
        action_label=f"模拟推演覆盖正式版（{len(ops_list)} 项改动）",
        target_ref=session_id,
        actor=actor,
    )

    for op in ops_list:
        _execute_op(live_conn, op["op_type"], op["payload"], factory, actor)

    bump_write_version(live_conn)
    final_kpis, final_aps_ov, final_demand_bd = _extract_kpis(live_conn, factory)
    append_audit(
        live_conn,
        actor=actor,
        action_type="模拟推演确认覆盖正式版",
        target_obj=f"{session_id} ({len(ops_list)} 项操作)",
        before_val=f"已留存覆盖前快照 {pre_snap}",
        after_val=f"正式版 OTD {final_kpis['otd_pct']}% · 产销缺口 {final_kpis['gap_cases']:,.0f} 箱 · 预测满足率 {final_kpis['fulfillment_rate_pct']}%",
        approval_status="已生效",
        notes=note or "；".join(o["label"] for o in ops_list[:5]),
    )
    with _SANDBOX_LOCK:
        _SESSIONS.pop(session_id, None)

    return {
        "committed": True,
        "session_id": session_id,
        "applied_ops_count": len(ops_list),
        "applied_ops": [o["label"] for o in ops_list],
        "rollback_snapshot_id": pre_snap,
        "kpis": final_kpis,
        "aps_overview": final_aps_ov,
        "demand_board": final_demand_bd,
    }


def discard_sandbox(session_id: str) -> dict[str, Any]:
    with _SANDBOX_LOCK:
        existed = _SESSIONS.pop(session_id, None) is not None
    return {"discarded": True, "session_id": session_id, "existed": existed}
