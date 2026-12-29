"""APS 甘特时间轴丰富、停机/违约修复与工单在途物料 ETA 同步引擎。"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from backend.app.db.repositories import work_order_repo
from backend.app.services.aps_solver import (
    _advance_slot,
    _build_stage_segments,
    _day_index,
    _first_window_hit,
    _format_line_display,
    _is_allergen_job,
    _load_changeover_min,
    _normalize_downtime_category,
    _parse_exception_dates,
    _resolve_setup_minutes,
    _slot_fraction,
    _snap_to_open_slot,
)

_LOG = logging.getLogger(__name__)

def _load_sku_allowed_lines(conn: sqlite3.Connection, lines_by_code: dict[str, dict[str, Any]]) -> dict[str, list[str]]:
    """按企业跨线分流配置推导每个 SKU 允许生产的产线集合（默认主线 + 同厂备线）。"""
    main_line: dict[str, str] = {}
    for r in conn.execute("SELECT sku_id, main_line FROM skus").fetchall():
        main_line[str(r["sku_id"])] = str(r["main_line"] or "")

    routing_map: dict[str, list[str]] = {}
    try:
        row = conn.execute(
            "SELECT params_json FROM aps_orchestration_operators WHERE op_id = 'op_alt_line_routing'"
        ).fetchone()
        if row and row["params_json"]:
            params = json.loads(str(row["params_json"]) or "{}")
            routing_map = {str(k): [str(x) for x in (v or [])] for k, v in (params.get("routing_map") or {}).items()}
    except Exception:
        routing_map = {}

    out: dict[str, list[str]] = {}
    from backend.app.services.food_factory_seed import DEFAULT_CORE_LINE_CODES as _core_lines
    extra_backup_lines = [
        code for code, info in lines_by_code.items()
        if str(info.get("category") or "") in ("通用", "备用") or str(code) not in _core_lines
    ]
    for sku_id, ml in main_line.items():
        allowed: list[str] = []
        if ml:
            allowed.append(ml)
        for alt in routing_map.get(ml, []):
            if alt in lines_by_code and alt not in allowed:
                allowed.append(alt)
        for bcode in extra_backup_lines:
            if bcode in lines_by_code and bcode not in allowed:
                allowed.append(bcode)
        if not allowed:
            factory = ""
            for code, info in lines_by_code.items():
                if not factory:
                    factory = str(info.get("factory_code") or "")
                    allowed = [code]
                elif str(info.get("factory_code") or "") == factory:
                    allowed.append(code)
        out[sku_id] = allowed
    return out


def _load_line_setup_defaults(conn: sqlite3.Connection) -> dict[str, float]:
    """读取换线基准分钟数，用于白盒展示（不同品类切换的默认换线时长）。"""
    try:
        row = conn.execute("SELECT base_changeover_min FROM enterprise_config WHERE id = 1").fetchone()
        if row and row["base_changeover_min"] is not None:
            return {"base": float(row["base_changeover_min"])}
    except Exception as exc:
        _LOG.warning("_load_line_setup_defaults fallback to 15.0 min: %s", exc)
    return {"base": 15.0}


def _enrich_plan_timeline(
    conn: sqlite3.Connection,
    plan: dict[str, Any],
    *,
    downtime_events: list[dict[str, Any]],
    horizon_days: int,
    week_start: date,
    lines_by_code: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """为连续时间轴甘特图补齐字段：每单开始小时/时长/允许产线/锁定态/白盒依据，以及清洗块与检修块。"""
    if not isinstance(plan, dict) or not plan.get("items"):
        return plan

    allowed_lines_map = _load_sku_allowed_lines(conn, lines_by_code)
    items = plan.get("items") or []
    cleaning_blocks: list[dict[str, Any]] = []

    for it in items:
        line_code = str(it.get("line_code") or "")
        hpd = float((lines_by_code.get(line_code) or {}).get("hours_per_day") or 8.0)
        hpd = hpd if hpd > 0 else 8.0
        it["axis_hours_per_day"] = hpd
        it["duration_hours"] = round(float(it.get("plan_hours") or 0.0), 3)

        sd = it.get("start_day")
        sh = it.get("start_hour")
        if sd is None or sh is None:
            it["axis_start_hour"] = None
            it["axis_end_hour"] = None
        else:
            it["axis_start_hour"] = round(max(0.0, int(sd) * hpd + (float(sh) - 8.0)), 3)
            ed, eh = it.get("end_day"), it.get("end_hour")
            it["axis_end_hour"] = None if (ed is None or eh is None) else round(max(0.0, int(ed) * hpd + (float(eh) - 8.0)), 3)

        it["due_hour"] = round(float(it.get("due_day") or 0) * hpd + hpd, 2)
        it["due_margin_hours"] = (
            round(it["due_hour"] - it["axis_end_hour"], 2)
            if it.get("axis_end_hour") is not None
            else None
        )
        it["locked"] = bool(it.get("is_frozen"))
        it["allowed_lines"] = allowed_lines_map.get(str(it.get("sku_id")), [line_code] if line_code else [])
        it["changeover_rule"] = str(it.get("setup_type") or ("同品类免换线" if not it.get("setup_hours") else "常规换线"))

        status = str(it.get("status") or "")
        if status == "排不下":
            reason = "本周期产能不足，未排入下期"
        elif it.get("is_frozen"):
            reason = "冻结期内已锁定，保持原位不动"
        elif it.get("atp_unlocked"):
            reason = f"在途物料预计 {it.get('material_eta_date') or ''} 到货齐套，已自动解锁自该日起排程"
        elif str(it.get("kitting_status") or "") == "缺料":
            reason = "物料未齐套，转入等待队列"
        elif it.get("rerouted_from"):
            reason = f"由 {it.get('rerouted_from')} 跨线分流而来"
        elif it.get("on_time") is False:
            reason = f"交期风险：预计 {it.get('end_date')} 完成，晚于交期 {it.get('due_date')}"
        elif float(it.get("setup_hours") or 0) > 0:
            reason = f"按交期顺序排入，前序换线 {float(it.get('setup_hours')):g}h"
        else:
            reason = "按交期顺序排入，与前一单同品类免换线"
        it["reason"] = reason

        setup_h = float(it.get("setup_hours") or 0.0)
        if setup_h > 0 and it["axis_start_hour"] is not None:
            is_cip = str(it.get("setup_type")) == "CIP深度清洗"
            cleaning_blocks.append(
                {
                    "line_code": line_code,
                    "start_hour": round(max(0.0, it["axis_start_hour"] - setup_h), 3),
                    "hours": round(setup_h, 3),
                    "type": "cip" if is_cip else "setup",
                    "label": "CIP 清洗" if is_cip else "换线",
                    "rule": str(it.get("changeover_rule") or ("CIP深度清洗" if is_cip else "常规换线")),
                    "setup_type": str(it.get("setup_type") or ""),
                    "mo_id": str(it.get("mo_id") or ""),
                    "sku_name": str(it.get("sku_name") or ""),
                }
            )

    maint_blocks: list[dict[str, Any]] = []
    for ev in downtime_events or []:
        ev_cat, ev_status, ev_speed, ev_source = _normalize_downtime_category(ev)
        if ev_status == "recovered":
            continue
        try:
            ds = date.fromisoformat(str(ev.get("start_date") or "")[:10])
            de = date.fromisoformat(str(ev.get("end_date") or "")[:10])
        except ValueError:
            continue
        day_idx = (ds - week_start).days
        if day_idx < 0 or day_idx >= horizon_days:
            continue
        raw_lc = str(ev.get("line_code") or "").strip().upper()
        target_lcs = list(lines_by_code.keys()) if raw_lc == "ALL" else [raw_lc]
        for line_code in target_lcs:
            hpd = float((lines_by_code.get(line_code) or {}).get("hours_per_day") or 8.0)
            hpd = hpd if hpd > 0 else 8.0
            span_days = max(1, (de - ds).days + 1)
            hours = float(ev.get("impact_h") or 0.0) or min(hpd * span_days, hpd)
            if ev_cat == "PdM":
                vis_h = min(2.5, max(1.5, hours * 0.4))
            elif ev_status == "degraded":
                vis_h = max(2.0, round(hpd * (1.0 - ev_speed / 100.0), 2))
            else:
                vis_h = min(hours, hpd)
            maint_blocks.append(
                {
                    "id": ev.get("id"),
                    "line_code": line_code,
                    "start_date": str(ev.get("start_date") or "")[:10],
                    "end_date": str(ev.get("end_date") or ev.get("start_date") or "")[:10],
                    "start_hour": round(day_idx * hpd, 3),
                    "hours": round(vis_h, 3),
                    "impact_h": round(hours, 2),
                    "type": "maint",
                    "event_category": ev_cat,
                    "status": ev_status,
                    "degraded_speed_pct": ev_speed,
                    "source": ev_source,
                    "label": str(ev.get("reason") or ev.get("down_type") or "停机检修"),
                    "down_type": str(ev.get("down_type") or ""),
                }
            )

    plan["cleaning_blocks"] = cleaning_blocks
    plan["maint_blocks"] = maint_blocks
    return plan


def _downtime_windows(
    downtime_events: list[dict[str, Any]],
    *,
    week_start: date,
    horizon_days: int,
    lines_by_code: dict[str, dict[str, Any]],
) -> dict[str, list[tuple[int, float, int, float]]]:
    """把停机维修事件换算成产线维度的 (日, 小时) 硬性不可用区间。"""
    windows: dict[str, list[tuple[int, float, int, float]]] = defaultdict(list)
    for ev in downtime_events or []:
        try:
            ds = date.fromisoformat(str(ev.get("start_date") or "")[:10])
            de = date.fromisoformat(str(ev.get("end_date") or str(ev.get("start_date") or ""))[:10])
        except ValueError:
            continue
        start_day = (ds - week_start).days
        end_day = (de - week_start).days
        if end_day < 0 or start_day > horizon_days - 1:
            continue
        start_day = max(0, start_day)
        end_day = max(start_day, min(horizon_days - 1, end_day))
        line_code = str(ev.get("line_code") or "")
        if not line_code:
            continue
        hpd = float((lines_by_code.get(line_code) or {}).get("hours_per_day") or 8.0)
        hpd = hpd if hpd > 0 else 8.0
        impact = float(ev.get("impact_h") or 0.0)
        if end_day > start_day:
            # 跨日停机：起日按剩余工时、末日按可用工时近似占满
            windows[line_code].append((start_day, 8.0, start_day, 8.0 + min(impact, hpd)))
            for mid_day in range(start_day + 1, end_day):
                windows[line_code].append((mid_day, 8.0, mid_day, 8.0 + hpd))
            windows[line_code].append((end_day, 8.0, end_day, 8.0 + min(impact, hpd)))
        else:
            hours = min(impact if impact > 0 else hpd, hpd)
            windows[line_code].append((start_day, 8.0, start_day, 8.0 + hours))
    return windows


def _plan_constraint_violations(
    plan: dict[str, Any],
    *,
    week_start: date,
    horizon_days: int,
    lines_by_code: dict[str, dict[str, Any]],
    downtime_events: list[dict[str, Any]],
) -> list[str]:
    """检查生效排程是否同线重叠或横穿停机维修窗，返回人类可读的冲突清单。"""
    items = [
        it
        for it in (plan.get("items") or [])
        if str(it.get("status") or "") == "已排产" and it.get("start_day") is not None and it.get("end_day") is not None
    ]
    windows = _downtime_windows(downtime_events, week_start=week_start, horizon_days=horizon_days, lines_by_code=lines_by_code)
    by_line: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for it in items:
        by_line[str(it.get("line_code") or "")].append(it)
    problems: list[str] = []
    for line_code, rows in by_line.items():
        rows.sort(key=lambda x: (int(x["start_day"]), float(x.get("start_hour") or 0.0)))
        prev: dict[str, Any] | None = None
        for it in rows:
            s = (int(it["start_day"]), float(it["start_hour"] or 0.0))
            e = (int(it["end_day"]), float(it["end_hour"] or 0.0))
            if prev is not None:
                pe = (int(prev["end_day"]), float(prev["end_hour"] or 0.0))
                if (s[0], s[1]) < (pe[0], pe[1] - 1e-6):
                    problems.append(f"{line_code} {prev['mo_id']} 与 {it['mo_id']} 时间重叠")
            for w in windows.get(line_code, []):
                if (s[0], s[1]) < (w[2], w[3] - 1e-6) and (w[0], w[1]) < (e[0], e[1] - 1e-6):
                    problems.append(f"{line_code} {it['mo_id']} 横穿停机维修窗")
            prev = it
    return problems


def _repair_plan_slots(
    conn: sqlite3.Connection,
    plan: dict[str, Any],
    *,
    week_start: date,
    horizon_days: int,
    lines_by_code: dict[str, dict[str, Any]],
    downtime_events: list[dict[str, Any]],
    overtime_cap_h: float = 2.0,
) -> dict[str, Any]:
    """生效排程自愈：按交期顺序在同一产线内顺序重排，硬性绕开停机维修窗并消除重叠。"""
    max_day = max(0, horizon_days - 1)
    windows = _downtime_windows(downtime_events, week_start=week_start, horizon_days=horizon_days, lines_by_code=lines_by_code)
    by_line: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for it in plan.get("items") or []:
        status = str(it.get("status") or "")
        if status in ("已排产", "排不下") and float(it.get("plan_hours") or 0.0) > 0:
            by_line[str(it.get("line_code") or "")].append(it)

    for line_code, rows in by_line.items():
        linfo = lines_by_code.get(line_code) or {}
        hpd = float(linfo.get("hours_per_day") or 8.0) or 8.0
        wk_days = int(linfo.get("workdays_per_wk") or 6)
        workdays = list(range(max(1, min(7, wk_days))))
        ot_cap = max(0.0, float(overtime_cap_h))
        span = hpd + ot_cap
        weekend_cap = max(ot_cap, min(hpd, 8.0))
        rows.sort(
            key=lambda x: (
                int(x.get("start_day") if x.get("start_day") is not None else (x.get("due_day") or 0)),
                float(x.get("start_hour") or 8.0),
                str(x.get("mo_id") or ""),
            )
        )
        cur_day, cur_hour = 0, 8.0
        for it in rows:
            setup_h = max(0.0, float(it.get("setup_hours") or 0.0))
            job_h = max(0.06, float(it.get("plan_hours") or 0.0))
            setup_start = (cur_day, cur_hour)
            line_windows = list(windows.get(line_code, []))
            from_day, from_hour = cur_day, cur_hour
            for _attempt in range(4):
                setup_start = (from_day, from_hour)
                s0d, s0h, ov0, _, _ = _advance_slot(
                    from_day, from_hour, setup_h,
                    workdays=workdays, day_start=8.0, day_end=8.0 + hpd,
                    allow_overtime=True, overtime_cap_h=ot_cap,
                    allow_weekend_ot=True, weekend_ot_cap_h=weekend_cap,
                    blocked_slots=line_windows, max_day=max_day,
                )
                s1d, s1h, ov1, _, _ = _advance_slot(
                    s0d, s0h, job_h,
                    workdays=workdays, day_start=8.0, day_end=8.0 + hpd,
                    allow_overtime=True, overtime_cap_h=ot_cap,
                    allow_weekend_ot=True, weekend_ot_cap_h=weekend_cap,
                    blocked_slots=line_windows, max_day=max_day,
                )
                hit = _first_window_hit((s0d, s0h), (s1d, s1h), line_windows)
                if hit is None or ov0 or ov1:
                    break
                from_day, from_hour = hit[2], hit[3]
            if ov0 or ov1:
                it["status"] = "排不下"
                it["start_day"] = it["start_hour"] = it["end_day"] = it["end_hour"] = None
                it["start_slot"] = it["end_slot"] = None
                it["setup_start_slot"] = it["setup_end_slot"] = None
                it["on_time"] = False
                it["start_date"] = it["end_date"] = ""
                continue
            it["start_day"], it["start_hour"] = s0d, round(s0h, 2)
            it["end_day"], it["end_hour"] = s1d, round(s1h, 2)
            it["setup_start_slot"] = _slot_fraction(setup_start[0], setup_start[1], 8.0, span) if setup_h > 0 else None
            it["setup_end_slot"] = _slot_fraction(s0d, s0h, 8.0, span) if setup_h > 0 else None
            it["start_slot"] = _slot_fraction(s0d, s0h, 8.0, span)
            it["end_slot"] = min(float(horizon_days), max(it["start_slot"] + 0.06, _slot_fraction(s1d, s1h, 8.0, span)))
            it["start_date"] = (week_start + timedelta(days=s0d)).isoformat()
            it["end_date"] = (week_start + timedelta(days=s1d)).isoformat()
            due_day = int(it.get("due_day") or 0)
            it["on_time"] = s1d <= due_day
            cur_day, cur_hour = s1d, s1h

    items = plan.get("items") or []
    sched_items = [it for it in items if str(it.get("status") or "") == "已排产"]
    plan["total_jobs"] = len(items)
    plan["on_time_jobs"] = sum(1 for it in sched_items if it.get("on_time"))
    plan["late_jobs"] = sum(1 for it in sched_items if not it.get("on_time"))
    plan["overflow_jobs"] = sum(1 for it in items if str(it.get("status") or "") == "排不下")
    plan["shortage_jobs"] = sum(1 for it in items if str(it.get("status") or "") == "缺料待排")
    plan["otd_pct"] = round((plan["on_time_jobs"] / len(items)) * 100.0, 1) if items else 0.0
    line_summary: list[dict[str, Any]] = []
    for ls in plan.get("line_summary") or []:
        line_code = str(ls.get("line_code") or "")
        rows = [it for it in sched_items if str(it.get("line_code") or "") == line_code]
        sched_h = round(sum(float(it.get("plan_hours") or 0.0) for it in rows), 2)
        avail_h = float(ls.get("available_hours") or 0.0)
        entry = dict(ls)
        entry["job_count"], entry["plan_qty"] = len(rows), round(sum(float(it.get("plan_qty") or 0.0) for it in rows), 1)
        entry["scheduled_hours"] = sched_h
        entry["load_pct"] = round((sched_h / avail_h) * 100.0, 1) if avail_h > 0 else 0.0
        line_summary.append(entry)
    plan["line_summary"] = line_summary
    sched_total = round(sum(float(it.get("plan_hours") or 0.0) for it in sched_items), 2)
    avail_total = round(sum(float(ls.get("available_hours") or 0.0) for ls in line_summary), 2)
    plan["scheduled_hours"] = sched_total
    plan["available_hours"] = avail_total
    plan["load_pct"] = round((sched_total / avail_total) * 100.0, 1) if avail_total > 0 else 0.0
    plan["slots_repaired"] = True
    return plan


def _compute_work_order_material_eta(
    wo: dict[str, Any],
    bom_by_sku: dict[str, list[dict[str, Any]]],
    inv_map: dict[str, dict[str, Any]],
    lead_eta_map: dict[str, str] | None = None,
) -> str:
    """按 BOM 单耗+损耗率与物料库存/ETA 计算工单物料预计到货日（全部有 BOM 的工单均有值）。
    ETA 优先取 material_inventory.eta_date（在途/催料承诺到货日），缺失时按物料主数据供应商标准交期推算。"""
    sid = str(wo.get("sku_id") or "")
    qty = float(wo.get("plan_qty") or 0.0)
    kitting = str(wo.get("kitting_status") or "")
    detail = str(wo.get("shortage_detail") or "")

    def _eta_of(mid: str, inv: dict[str, Any]) -> str:
        raw = str(inv.get("eta_date") or "").strip()[:10]
        if raw:
            return raw
        return str((lead_eta_map or {}).get(mid) or "")[:10]

    all_etas: list[str] = []
    blocking_etas: list[str] = []
    for b in bom_by_sku.get(sid, []):
        mid = str(b.get("material_id") or "")
        inv = inv_map.get(mid)
        if not inv:
            continue
        eta = _eta_of(mid, inv)
        if not eta:
            continue
        all_etas.append(eta)
        need = float(b.get("usage_per_unit") or 0.0) * qty * (1.0 + float(b.get("scrap_rate") or 0.0))
        on_hand = float(inv.get("on_hand") or 0.0)
        mname = str(inv.get("material_name") or "")
        name_hit = bool(detail and ((mname and mname in detail) or (mid and mid in detail)))
        if on_hand < need or name_hit:
            blocking_etas.append(eta)
    if kitting == "齐套":
        # 齐套工单补齐“最近一批物料预计到货日”（按 BOM 全部材料的到货 ETA 取最晚值）
        return max(all_etas) if all_etas else ""
    if blocking_etas:
        return max(blocking_etas)
    return max(all_etas) if all_etas else ""


def sync_all_work_order_material_etas(conn: Any, work_orders: list[dict[str, Any]] | None = None) -> int:
    """同步工单实体 material_eta_date 字段，确保缺料受阻工单携带真实物料 ETA（幂等）。"""
    from backend.app.db import migrations

    migrations.ensure_v4_schema_columns(conn)
    if work_orders is None:
        work_orders = [
            dict(r)
            for r in conn.execute("SELECT * FROM work_orders ORDER BY mo_id").fetchall()
        ]
    if not work_orders:
        return 0
    bom_rows = conn.execute(
        "SELECT sku_id, material_id, COALESCE(usage_per_unit,0) AS usage_per_unit, COALESCE(scrap_rate,0) AS scrap_rate FROM bom_items"
    ).fetchall()
    bom_by_sku: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in bom_rows:
        bom_by_sku[str(r["sku_id"])].append(dict(r))
    inv_map = {
        str(r["material_id"]): dict(r)
        for r in conn.execute("SELECT material_id, material_name, on_hand, in_transit, eta_date FROM material_inventory").fetchall()
    }
    from backend.app.db.connection import get_as_of_date_obj

    base_day = get_as_of_date_obj(conn)
    lead_eta_map: dict[str, str] = {}
    for mr in conn.execute("SELECT material_id, lead_time_days FROM materials").fetchall():
        try:
            lead_days = max(1, int(float(mr["lead_time_days"] or 0)))
        except (TypeError, ValueError):
            lead_days = 7
        lead_eta_map[str(mr["material_id"])] = (base_day + timedelta(days=lead_days)).isoformat()
    try:
        from backend.app.services import planning_policy

        raw_qa_hold_h = max(0.0, float(planning_policy.get_shared_policy(conn)["policy"].get("raw_qa_hold_hours") or 0.0))
    except Exception:
        raw_qa_hold_h = 0.0
    import math as _math

    updated = 0
    for wo in work_orders:
        eta = _compute_work_order_material_eta(wo, bom_by_sku, inv_map, lead_eta_map)
        wo["_material_eta_date"] = eta
        usable = ""
        if eta:
            try:
                usable = (date.fromisoformat(eta[:10]) + timedelta(days=1 if raw_qa_hold_h > 8.0 else 0)).isoformat() if raw_qa_hold_h > 0 else eta
            except ValueError:
                usable = eta
        old_eta = str(wo.get("material_eta_date") or "")
        old_usable = str(wo.get("material_usable_date") or "")
        wo["material_usable_date"] = usable
        wo["material_qa_hold_hours"] = round(raw_qa_hold_h, 2)
        if old_eta != eta or old_usable != usable:
            work_order_repo.update_work_order_fields(
                conn,
                str(wo["mo_id"]),
                {
                    "material_eta_date": eta,
                    "material_usable_date": usable,
                    "material_qa_hold_hours": round(raw_qa_hold_h, 2),
                },
            )
            wo["material_eta_date"] = eta
            updated += 1
    return updated
