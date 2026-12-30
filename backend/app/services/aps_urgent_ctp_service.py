"""急单 CTP 模拟与落地承诺服务（从 aps_order_mutations 拆分，#081/#082）。"""

from __future__ import annotations

import json
import logging
import math
import re
import sqlite3
from datetime import date, timedelta
from typing import Any

from backend.app.core import hooks
from backend.app.db.connection import append_audit, now_iso
from backend.app.db.repositories import (
    capacity_repo,
    inventory_repo,
    knowledge_rule_repo,
    mfg_engineering_repo,
    sku_repo,
    work_order_repo,
)
from backend.app.services.aps_calendar import _resolve_plan_week_start
from backend.app.services.aps_solver import (
    _check_urgent_kitting,
    _load_changeover_min,
    _load_frozen_locks,
    _resolve_setup_minutes,
    is_mo_frozen,
    load_planning_cost_params,
)
from backend.app.services.aps_timeline_and_eta import sync_all_work_order_material_etas

_LOG = logging.getLogger(__name__)


def _resolve_overview(
    conn: sqlite3.Connection,
    overview_loader: Any = None,
    *,
    factory: str = "all",
    horizon_days: int = 14,
) -> dict[str, Any]:
    """通过注入回调或 L2 DIP hooks 获取 APS 总览，零循环导入。"""
    if overview_loader is not None:
        return overview_loader(conn)
    return hooks.call_hook("aps.get_aps_overview", conn, factory=factory, horizon_days=horizon_days)


def _load_compatible_alt_lines(
    conn: sqlite3.Connection,
    sku_id: str,
    primary_line: str,
    qty: float,
) -> list[dict[str, Any]]:
    """查询除主产线外的同工艺兼容产线及预计耗时（同时读取 process_line_compat 与 sku_line_rates）。"""
    from backend.app.services import rate_resolver

    out: list[dict[str, Any]] = []
    seen: set[str] = {primary_line}
    try:
        pcode = ""
        sr = conn.execute("SELECT primary_process_code FROM skus WHERE sku_id = ?", (sku_id,)).fetchone()
        if sr and sr["primary_process_code"]:
            pcode = str(sr["primary_process_code"]).strip()
        if not pcode:
            rr = conn.execute(
                "SELECT process_code FROM routing_operations WHERE sku_id = ? AND COALESCE(process_code, '') != '' ORDER BY op_seq ASC LIMIT 1",
                (sku_id,),
            ).fetchone()
            if rr and rr["process_code"]:
                pcode = str(rr["process_code"]).strip()

        if pcode:
            cands = rate_resolver.resolve_operation_candidates(
                conn, sku_id, {"process_code": pcode, "line_code": primary_line}, factory="all"
            )
            for c in cands:
                lc = str(c.get("line_code") or "")
                if not lc or lc in seen:
                    continue
                seen.add(lc)
                er = max(1.0, float(c.get("effective_rate") or 65.0))
                out.append({
                    "line_code": lc,
                    "line_name": str(c.get("line_name") or lc),
                    "factory_code": str(c.get("factory_code") or ""),
                    "effective_rate": round(er, 1),
                    "est_hours": round(qty / er, 2),
                })

        rows = conn.execute(
            """
            SELECT slr.line_code, pl.line_name, pl.factory_code,
                   COALESCE(slr.net_rate, pl.net_rate, 65.0) AS eff_rate
            FROM sku_line_rates slr
            JOIN production_lines pl ON pl.line_code = slr.line_code
            WHERE slr.sku_id = ?
              AND COALESCE(slr.is_enabled, 1) = 1
              AND slr.line_code != ?
            ORDER BY eff_rate DESC, slr.line_code
            """,
            (sku_id, primary_line),
        ).fetchall()
        for r in rows:
            lc = str(r["line_code"])
            if lc in seen:
                continue
            seen.add(lc)
            er = max(1.0, float(r["eff_rate"] or 65.0))
            out.append({
                "line_code": lc,
                "line_name": str(r["line_name"] or lc),
                "factory_code": str(r["factory_code"] or ""),
                "effective_rate": round(er, 1),
                "est_hours": round(qty / er, 2),
            })
        out.sort(key=lambda x: (-float(x["effective_rate"]), str(x["line_code"])))
    except Exception as exc:
        _LOG.warning("load compatible alt lines failed for %s: %s", sku_id, exc)
    return out


def _load_active_downtimes_on_line(
    conn: sqlite3.Connection,
    line_code: str,
    start_iso: str,
    end_iso: str,
) -> list[dict[str, Any]]:
    """查询目标产线在 [start_iso, end_iso] 内有效的停机/故障窗口。"""
    out: list[dict[str, Any]] = []
    try:
        rows = conn.execute(
            """
            SELECT id, line_code, down_type, start_date, end_date, impact_h, reason
            FROM downtime_events
            WHERE line_code = ?
              AND start_date <= ?
              AND COALESCE(NULLIF(end_date, ''), start_date) >= ?
            ORDER BY start_date
            """,
            (line_code, end_iso, start_iso),
        ).fetchall()
        for r in rows:
            out.append({
                "id": int(r["id"]),
                "line_code": str(r["line_code"]),
                "down_type": str(r["down_type"] or ""),
                "start_date": str(r["start_date"] or "")[:10],
                "end_date": str(r["end_date"] or r["start_date"] or "")[:10],
                "impact_h": round(float(r["impact_h"] or 0.0), 1),
                "reason": str(r["reason"] or ""),
            })
    except Exception as exc:
        _LOG.warning("load active downtimes failed for %s: %s", line_code, exc)
    return out


def _item_time_interval_hours(it: dict[str, Any]) -> tuple[float, float] | None:
    """将排产条目的连续班次坐标转为 [start_abs_h, end_abs_h]。"""
    sd = it.get("start_day")
    if sd is None:
        return None
    try:
        s_day = float(sd)
        s_hr = float(it.get("start_hour") or 0.0)
        e_day = float(it.get("end_day") if it.get("end_day") is not None else s_day)
        e_hr = float(it.get("end_hour") if it.get("end_hour") is not None else (s_hr + float(it.get("plan_hours") or 0.0)))
        start_abs = s_day * 24.0 + s_hr
        end_abs = max(start_abs, e_day * 24.0 + e_hr)
        return (start_abs, end_abs)
    except (TypeError, ValueError):
        return None


def _check_line_overlaps(items: list[dict[str, Any]], touched_lines: set[str]) -> tuple[bool, str]:
    """独立校验受影响产线上的已排产工单是否存在时间重叠（允许 0.05h 浮点容差）。"""
    overlaps: list[str] = []
    by_line: dict[str, list[tuple[float, float, str]]] = {}
    for it in items:
        lc = str(it.get("line_code") or "")
        if lc not in touched_lines or it.get("status") != "已排产":
            continue
        iv = _item_time_interval_hours(it)
        if iv is None or iv[1] <= iv[0]:
            continue
        by_line.setdefault(lc, []).append((iv[0], iv[1], str(it.get("mo_id") or "")))
    for lc, intervals in sorted(by_line.items()):
        intervals.sort(key=lambda x: (x[0], x[1]))
        for i in range(1, len(intervals)):
            prev_s, prev_e, prev_mo = intervals[i - 1]
            cur_s, _cur_e, cur_mo = intervals[i]
            if cur_s < prev_e - 0.05:
                overlaps.append(f"{lc}: {prev_mo} 与 {cur_mo} 重叠 {prev_e - cur_s:.2f}h")
    if overlaps:
        return False, f"检测到 {len(overlaps)} 处产线时间重叠：" + "；".join(overlaps[:3])
    return True, f"受影响产线（{', '.join(sorted(touched_lines)) or '无'}）连续时间轴 0 重叠"


def _check_downtime_collisions(
    after_active: dict[str, Any],
    inserted_ids: set[str],
) -> tuple[bool, str]:
    """独立校验新插入工单是否与检修/故障停机块同日同线碰撞。"""
    maint_blocks = after_active.get("maint_blocks") or []
    if not maint_blocks or not inserted_ids:
        return True, "新插工单与停机/故障窗口 0 碰撞"
    collisions: list[str] = []
    for it in (after_active.get("items") or []):
        mid = str(it.get("mo_id") or "")
        if mid not in inserted_ids or it.get("status") != "已排产":
            continue
        lc = str(it.get("line_code") or "")
        iv = _item_time_interval_hours(it)
        for mb in maint_blocks:
            if str(mb.get("line_code") or "") != lc:
                continue
            m_iv = _item_time_interval_hours(mb)
            if iv is not None and m_iv is not None:
                if min(iv[1], m_iv[1]) - max(iv[0], m_iv[0]) > 0.05:
                    collisions.append(f"{mid}@{lc} 与 {mb.get('down_type') or '停机'} 重叠")
    if collisions:
        return False, "检测到停机碰撞：" + "；".join(collisions[:3])
    return True, f"已核验 {len(inserted_ids)} 张新插工单与 {len(maint_blocks)} 个停机窗口 0 碰撞"


def build_schedule_proof_pack(
    *,
    mode: str,
    sku_id: str,
    sku_name: str,
    qty: float,
    due_date: str,
    line_code: str,
    line_name: str,
    net_rate: float,
    need_hours: float,
    free_hours: float,
    gap_hours: float,
    kitting_status: str,
    shortage_detail: str,
    compatible_alt_lines: list[dict[str, Any]],
    active_downtimes: list[dict[str, Any]],
    overtime_yuan_per_hour: float,
    options: list[dict[str, Any]],
    chosen_option_id: str,
    before_ov: dict[str, Any] | None = None,
    after_ov: dict[str, Any] | None = None,
    created_mo_ids: list[str] | None = None,
    created_qty_total: float | None = None,
    subcontract_qty: float = 0.0,
) -> dict[str, Any]:
    """生成老板可读、机器可验的「自证排产验算单（Proof-Carrying Schedule Pack）」。"""
    created_set = set(created_mo_ids or [])
    before_active = (before_ov or {}).get("active_plan") or {}
    after_active = (after_ov or {}).get("active_plan") or before_active

    before_items = before_active.get("items") or []
    after_items = after_active.get("items") or []
    before_map = {str(it.get("mo_id")): it for it in before_items}
    after_map = {str(it.get("mo_id")): it for it in after_items}

    otd_b = round(float(before_active.get("otd_pct") or 0.0), 1)
    otd_a = round(float(after_active.get("otd_pct") or otd_b), 1)
    load_b = round(float(before_active.get("load_pct") or 0.0), 1)
    load_a = round(float(after_active.get("load_pct") or load_b), 1)
    setup_b = round(float(before_active.get("setup_hours") or 0.0), 2)
    setup_a = round(float(after_active.get("setup_hours") or setup_b), 2)
    late_b = int(before_active.get("late_jobs") or 0)
    late_a = int(after_active.get("late_jobs") or late_b)
    tot_b = int(before_active.get("total_jobs") or len(before_items))
    tot_a = int(after_active.get("total_jobs") or len(after_items))

    inserted_mos: list[dict[str, Any]] = []
    moved_mos: list[dict[str, Any]] = []
    frozen_moved = 0
    unchanged_frozen_count = 0
    touched_lines: set[str] = {line_code} if line_code else set()

    if before_ov is not None and after_ov is not None:
        for mid in sorted(created_set):
            it = after_map.get(mid)
            if it:
                touched_lines.add(str(it.get("line_code") or line_code))
                inserted_mos.append({
                    "mo_id": mid,
                    "sku_id": str(it.get("sku_id") or sku_id),
                    "sku_name": str(it.get("sku_name") or sku_name),
                    "line_code": str(it.get("line_code") or line_code),
                    "plan_qty": round(float(it.get("plan_qty") or 0.0), 1),
                    "start_date": str(it.get("start_date") or ""),
                    "end_date": str(it.get("end_date") or ""),
                    "due_date": str(it.get("due_date") or due_date),
                    "on_time": bool(it.get("on_time", True)),
                    "kitting_status": str(it.get("kitting_status") or kitting_status),
                })
        for mid, b_it in before_map.items():
            if mid in created_set:
                continue
            a_it = after_map.get(mid)
            if a_it is None:
                continue
            b_frozen = bool(b_it.get("is_frozen"))
            b_line, a_line = str(b_it.get("line_code") or ""), str(a_it.get("line_code") or "")
            b_sd, a_sd = str(b_it.get("start_date") or ""), str(a_it.get("start_date") or "")
            b_ed, a_ed = str(b_it.get("end_date") or ""), str(a_it.get("end_date") or "")
            b_ot, a_ot = bool(b_it.get("on_time", True)), bool(a_it.get("on_time", True))
            b_st, a_st = str(b_it.get("status") or ""), str(a_it.get("status") or "")
            changed = (b_line != a_line) or (b_sd != a_sd) or (b_ed != a_ed) or (b_ot != a_ot) or (b_st != a_st)
            if changed:
                if b_frozen:
                    frozen_moved += 1
                if b_line:
                    touched_lines.add(b_line)
                if a_line:
                    touched_lines.add(a_line)
                reason = "跨线重排" if b_line != a_line else ("状态变更" if b_st != a_st else ("顺延让槽" if a_sd > b_sd else "前移紧凑"))
                moved_mos.append({
                    "mo_id": mid,
                    "sku_id": str(a_it.get("sku_id") or b_it.get("sku_id") or ""),
                    "sku_name": str(a_it.get("sku_name") or b_it.get("sku_name") or ""),
                    "from_line": b_line,
                    "to_line": a_line,
                    "from_start": b_sd,
                    "to_start": a_sd or a_st,
                    "from_end": b_ed,
                    "to_end": a_ed,
                    "due_date": str(a_it.get("due_date") or ""),
                    "became_late": bool(b_ot and not a_ot),
                    "reason": reason,
                })
            elif b_frozen:
                unchanged_frozen_count += 1
    else:
        unchanged_frozen_count = sum(1 for it in before_items if bool(it.get("is_frozen")))

    # 硬约束机器验算证书（5 项）
    eff_total_qty = round((created_qty_total if created_qty_total is not None else qty) + subcontract_qty, 1)
    qty_ok = abs(eff_total_qty - round(qty, 1)) <= 1.0
    freeze_ok = frozen_moved == 0
    overlap_ok, overlap_detail = _check_line_overlaps(after_items, touched_lines)
    dt_ok, dt_detail = _check_downtime_collisions(after_active, created_set)
    kit_ok = kitting_status == "齐套"
    kit_detail = (
        f"BOM 齐套校验通过（{kitting_status}）"
        if kit_ok
        else f"已如实披露物料状态：{kitting_status}" + (f"（{shortage_detail}）" if shortage_detail else "")
    )

    certificate = [
        {
            "code": "qty_conserved",
            "label": "数量守恒校验",
            "passed": qty_ok,
            "severity": "pass" if qty_ok else "fail",
            "detail": (
                f"请求 {qty:.0f} = 厂内工单 {(created_qty_total if created_qty_total is not None else qty):.0f}"
                + (f" + 外协委外 {subcontract_qty:.0f}" if subcontract_qty > 0 else "")
            ),
        },
        {
            "code": "freeze_fence_respected",
            "label": "冻结区守卫",
            "passed": freeze_ok,
            "severity": "pass" if freeze_ok else "fail",
            "detail": (
                f"{unchanged_frozen_count} 张冻结工单 0 扰动"
                if freeze_ok
                else f"警告：{frozen_moved} 张冻结工单发生变动"
            ),
        },
        {
            "code": "no_line_time_overlap",
            "label": "产线时序无重叠",
            "passed": overlap_ok,
            "severity": "pass" if overlap_ok else "fail",
            "detail": overlap_detail,
        },
        {
            "code": "no_downtime_collision",
            "label": "停机窗口无碰撞",
            "passed": dt_ok,
            "severity": "pass" if dt_ok else "fail",
            "detail": dt_detail,
        },
        {
            "code": "kitting_truth_disclosed",
            "label": "物料齐套如实披露",
            "passed": kit_ok,
            "severity": "pass" if kit_ok else "warn",
            "detail": kit_detail,
        },
    ]

    hard_fail = any(not c["passed"] and c["severity"] == "fail" for c in certificate)
    has_warn = any(not c["passed"] and c["severity"] == "warn" for c in certificate) or any(m["became_late"] for m in moved_mos)
    if hard_fail:
        verdict, verdict_label = "infeasible_blocked", "⚠ 检测到硬约束冲突"
    elif has_warn:
        verdict, verdict_label = "feasible_with_risk", "⚠ 排程可行 · 含风险提示"
    else:
        verdict, verdict_label = "feasible_verified", "✓ 硬约束全项验算通过"

    counterfactuals: list[dict[str, Any]] = []
    for opt in options:
        oid = str(opt.get("option_id") or "")
        counterfactuals.append({
            "option_id": oid,
            "label": str(opt.get("name") or oid),
            "selected": oid == chosen_option_id,
            "cost_impact_yuan": round(float(opt.get("cost_impact") or 0.0), 0),
            "affected_orders": int(opt.get("affected_orders") or 0),
            "due_impact": str(opt.get("due_impact") or ""),
            "conclusion": str(opt.get("conclusion") or ""),
        })
    if compatible_alt_lines:
        best_alt = compatible_alt_lines[0]
        counterfactuals.append({
            "option_id": f"ALT-{best_alt['line_code']}",
            "label": f"备用线跨线路由（{best_alt['line_name']}）",
            "selected": False,
            "cost_impact_yuan": 0.0,
            "affected_orders": 0,
            "due_impact": f"预计占备用线 {best_alt['est_hours']}h（{best_alt['effective_rate']}/h）",
            "conclusion": "可分流主线瓶颈，减少对现有工单挤占",
        })

    est_ot_cost = round(gap_hours * overtime_yuan_per_hour, 0)
    shadow_price = {
        "bottleneck_line": line_code,
        "bottleneck_line_name": line_name,
        "gap_hours": round(gap_hours, 2),
        "overtime_yuan_per_hour": round(overtime_yuan_per_hour, 0),
        "est_overtime_cost_yuan": est_ot_cost,
        "explanation": (
            f"{line_name} 在交期 {due_date} 前缺口 {gap_hours:.1f}h，每多挤出 1h 产能边际成本约 ¥{overtime_yuan_per_hour:.0f}，全靠加班补齐预计 ¥{est_ot_cost:.0f}"
            if gap_hours > 0
            else f"{line_name} 当前余量 {free_hours:.1f}h 足以覆盖需求 {need_hours:.1f}h，边际加班影子价格 ¥0/h"
        ),
    }

    if mode == "simulate":
        summary = (
            f"试算 {sku_name} {qty:.0f}（交期 {due_date}）：需 {need_hours:.1f}h，{line_name} 可用 {free_hours:.1f}h"
            + (f"，缺口 {gap_hours:.1f}h，建议采用 W1 拆批或评估备用线" if gap_hours > 0 else "，可直接插入主线")
            + (f"；物料状态：{kitting_status}" if not kit_ok else "；物料齐套")
        )
    else:
        squeezed_cnt = sum(1 for m in moved_mos if m["to_start"] > m["from_start"] or m["to_end"] > m["from_end"] or m["became_late"] or m["reason"] == "状态变更")
        late_cnt = sum(1 for m in moved_mos if m["became_late"])
        summary = (
            f"已落库 {len(inserted_mos)} 张工单（{', '.join(created_mo_ids or [])}），"
            f"直接顺延/转延期 {squeezed_cnt} 张（延期风险 {late_cnt} 张），联动微调共 {len(moved_mos)} 张，"
            f"冻结区 {unchanged_frozen_count} 张零扰动；硬约束验算{'未通过' if hard_fail else '通过'}。"
        )

    return {
        "mode": mode,
        "verdict": verdict,
        "verdict_label": verdict_label,
        "summary": summary,
        "input_snapshot": {
            "sku_id": sku_id,
            "sku_name": sku_name,
            "qty": round(qty, 1),
            "due_date": due_date,
            "line_code": line_code,
            "line_name": line_name,
            "net_rate": round(net_rate, 1),
            "need_hours": round(need_hours, 2),
            "free_hours": round(free_hours, 2),
            "gap_hours": round(gap_hours, 2),
            "compatible_alt_lines": compatible_alt_lines,
            "active_downtimes": active_downtimes,
            "kitting_status": kitting_status,
            "shortage_detail": shortage_detail,
        },
        "before_after_diff": {
            "kpi_delta": {
                "otd_before": otd_b,
                "otd_after": otd_a,
                "otd_delta": round(otd_a - otd_b, 1),
                "load_before": load_b,
                "load_after": load_a,
                "load_delta": round(load_a - load_b, 1),
                "setup_before": setup_b,
                "setup_after": setup_a,
                "setup_delta": round(setup_a - setup_b, 2),
                "late_jobs_before": late_b,
                "late_jobs_after": late_a,
                "total_jobs_before": tot_b,
                "total_jobs_after": tot_a,
            },
            "inserted_mos": inserted_mos,
            "moved_mos": moved_mos,
            "unchanged_frozen_count": unchanged_frozen_count,
        },
        "feasibility_certificate": certificate,
        "counterfactuals": counterfactuals,
        "shadow_price": shadow_price,
    }


def build_managed_wo_proof_pack(
    conn: sqlite3.Connection,
    *,
    before_ov: dict[str, Any],
    after_ov: dict[str, Any],
    new_mo_id: str,
    sku_id: str,
    qty: float,
    due_date: str,
    kit_res: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """供 create_work_order_managed 复用的 squeezed 检测 + proof_pack 生成器。"""
    after_items = after_ov.get("active_plan", {}).get("items") or []
    new_it = next((it for it in after_items if str(it.get("mo_id")) == new_mo_id), {})
    line_code = str(new_it.get("line_code") or "")
    line_name = str(new_it.get("line_name") or line_code)
    sku_name = str(new_it.get("sku_name") or sku_id)
    net_rate = float(new_it.get("net_rate") or 65.0)
    need_hours = round(float(new_it.get("plan_hours") or (qty / max(net_rate, 1.0))) + float(new_it.get("setup_hours") or 0.0), 2)
    wk_start = _resolve_plan_week_start(conn)
    alt_lines = _load_compatible_alt_lines(conn, sku_id, line_code, qty)
    downtimes = _load_active_downtimes_on_line(conn, line_code, wk_start.isoformat(), due_date)
    cost_params = load_planning_cost_params(conn)
    l_stat = next((x for x in (before_ov.get("active_plan", {}).get("line_summary") or []) if x.get("line_code") == line_code), None)
    avail_14 = float(l_stat["available_hours"]) if l_stat else 144.0
    used_14 = float(l_stat.get("scheduled_hours") or 0.0) if l_stat else 0.0
    free_h = max(0.0, round(avail_14 - used_14, 2))
    gap_h = max(0.0, round(need_hours - free_h, 2))
    proof = build_schedule_proof_pack(
        mode="commit",
        sku_id=sku_id,
        sku_name=sku_name,
        qty=qty,
        due_date=due_date,
        line_code=line_code,
        line_name=line_name,
        net_rate=net_rate,
        need_hours=need_hours,
        free_hours=free_h,
        gap_hours=gap_h,
        kitting_status=str(kit_res.get("kitting_status") or "齐套"),
        shortage_detail=str(kit_res.get("shortage_detail") or ""),
        compatible_alt_lines=alt_lines,
        active_downtimes=downtimes,
        overtime_yuan_per_hour=float(cost_params["overtime_cost_per_hour"]),
        options=[],
        chosen_option_id="INSERT",
        before_ov=before_ov,
        after_ov=after_ov,
        created_mo_ids=[new_mo_id],
        created_qty_total=qty,
    )
    squeezed = [
        {
            "mo_id": m["mo_id"],
            "sku_name": m["sku_name"],
            "line_code": m["to_line"],
            "from_date": m["from_start"],
            "to_date": m["to_start"] or "排不下",
            "became_late": m["became_late"],
        }
        for m in proof["before_after_diff"]["moved_mos"]
        if m["to_start"] > m["from_start"] or m["to_end"] > m["from_end"] or m["became_late"] or m["reason"] == "状态变更"
    ]
    return squeezed, proof


def simulate_urgent_order(
    conn: sqlite3.Connection,
    *,
    sku_id: str,
    qty: float,
    due_date: str,
    overview_loader: Any = None,
) -> dict[str, Any]:
    """急单/插单 What-if 影响试算：不修改数据库，真实检 BOM 齐套 + 工时缺口 + W1/W2/W3 方案。"""
    if qty <= 0:
        raise ValueError("插单数量必须大于 0")
    sku = conn.execute("SELECT * FROM skus WHERE sku_id = ?", (sku_id,)).fetchone()
    if sku is None:
        raise ValueError(f"未找到 SKU：{sku_id}")

    line_code = str(sku["main_line"])
    line = conn.execute("SELECT * FROM production_lines WHERE line_code = ?", (line_code,)).fetchone()
    if line is None:
        raise ValueError(f"SKU {sku_id} 缺少主产线配置")

    setup_matrix = _load_changeover_min(conn)
    # #081: 优先读取 SKU-产线专属速率与 CIP 工时，并按 due_date 截断可用产能窗口
    rate_row = conn.execute(
        "SELECT net_rate FROM sku_line_rates WHERE sku_id = ? AND line_code = ?", (sku_id, line_code)
    ).fetchone()
    net_rate = float((rate_row["net_rate"] if rate_row else None) or line["net_rate"] or 65.0)
    setup_h = round(_resolve_setup_minutes(dict(line), setup_matrix, None, str(line["category"])) / 60.0, 2)
    cip_h = round(float(setup_matrix.get("跨品类CIP清洗", 45.0)) / 60.0, 2) if str(sku["category"] or "") != str(line["category"] or "") else 0.0
    need_hours = round(qty / max(net_rate, 1.0) + setup_h + cip_h, 2)

    overview = _resolve_overview(conn, overview_loader)
    active = overview["active_plan"]
    l_stat = next((x for x in active["line_summary"] if x["line_code"] == line_code), None)
    wk_start = _resolve_plan_week_start(conn)
    hpd = max(4.0, float(line["hours_per_day"] or 12.0))
    try:
        due_dt = date.fromisoformat(str(due_date)[:10])
    except ValueError:
        due_dt = wk_start + timedelta(days=7)
    days_to_due = max(1, min(14, (due_dt - wk_start).days + 1))
    avail_14d = float(l_stat["available_hours"]) if l_stat else (hpd * 12.0)
    avail_before_due = round(avail_14d * (days_to_due / 14.0), 2)
    sched_before_due = round(
        sum(
            float(it.get("plan_hours") or 0.0) + float(it.get("setup_hours") or 0.0)
            for it in active["items"]
            if it["line_code"] == line_code and it["status"] == "已排产" and str(it.get("due_date") or "")[:10] <= due_dt.isoformat()
        ),
        2,
    )
    free_hours = max(0.0, round(avail_before_due - sched_before_due, 2))
    gap_hours = max(0.0, round(need_hours - free_hours, 2))

    kit_status, kit_detail, _ = _check_urgent_kitting(conn, sku_id, qty, due_date=due_date)
    compatible_alt_lines = _load_compatible_alt_lines(conn, sku_id, line_code, qty)
    active_downtimes = _load_active_downtimes_on_line(conn, line_code, wk_start.isoformat(), due_dt.isoformat())

    # #082 + 证明显式挤占：当 gap_hours > 0 时，同时捕获交期>=due_dt 与时间窗重叠 [wk_start, due_dt] 的非冻结已排产工单
    extra_delay_days = max(1, int(math.ceil(gap_hours / hpd))) if gap_hours > 0 else 0
    wk_start_iso = wk_start.isoformat()
    due_iso = due_dt.isoformat()
    affected_candidates = [
        item
        for item in active["items"]
        if item["line_code"] == line_code
        and item["status"] == "已排产"
        and not item["is_frozen"]
        and (
            str(item.get("due_date") or "")[:10] >= due_iso
            or (
                str(item.get("start_date") or "")[:10] <= due_iso
                and str(item.get("end_date") or item.get("start_date") or "")[:10] >= wk_start_iso
            )
        )
    ] if gap_hours > 0 else []
    affected_candidates.sort(key=lambda x: str(x.get("due_date") or ""), reverse=True)
    affected_objs = [
        {
            "mo_id": str(item["mo_id"]),
            "sku_id": str(item.get("sku_id") or ""),
            "sku_name": str(item.get("sku_name") or ""),
            "orig_due_date": str(item.get("due_date") or ""),
            "due_date": str(item.get("due_date") or ""),
            "delay_days": extra_delay_days,
            "plan_qty": round(float(item.get("plan_qty") or 0.0), 1),
        }
        for item in affected_candidates
    ]
    affected = [a["mo_id"] for a in affected_objs]
    promised_date = (due_dt + timedelta(days=extra_delay_days)).isoformat() if extra_delay_days > 0 else due_iso

    cost_params = load_planning_cost_params(conn)
    half_qty = int(round(qty / 2.0))
    rem_qty = int(round(qty - half_qty))
    w1_cost = 0
    w2_cost = round(max(gap_hours, 2.0) * float(cost_params["overtime_cost_per_hour"]), 0)
    w3_inhouse_h = round(max(1.0, need_hours * 0.35), 2)
    w3_cost = round(qty * float(cost_params["subcontract_cost_per_unit"]) * 0.5, 0)

    options = [
        {
            "option_id": "W1",
            "name": "W1 拆批交付",
            "recommendation": "推荐" if gap_hours > 0 else "可选",
            "description": f"{qty:.0f} 箱拆为 2 批：{due_date} 交 {half_qty} 箱，下周交 {rem_qty} 箱",
            "due_impact": "首批准时，第 2 批顺延 5 天",
            "cost_impact": w1_cost,
            "affected_orders": 0,
            "conclusion": "对现有排产冲击最小、零额外加班/外协成本",
        },
        {
            "option_id": "W2",
            "name": f"W2 整单排入 {line_code}",
            "recommendation": "推荐" if gap_hours == 0 else "可选",
            "description": f"{qty:.0f} 箱整单插入 {line['line_name']}（需 {need_hours:.1f}h）",
            "due_impact": f"本单准时；{'挤压 ' + ', '.join(affected[:3]) if affected else '不影响现有工单'}",
            "cost_impact": 0 if gap_hours == 0 else w2_cost,
            "affected_orders": len(affected),
            "conclusion": "可保本急单交期，缺口需靠加班或协商顺延被挤占工单",
        },
        {
            "option_id": "W3",
            "name": "W3 外协包装/加工",
            "recommendation": "不推荐" if gap_hours < 15 else "备选",
            "description": f"{qty:.0f} 箱外协包装，厂内仅占主工序 {w3_inhouse_h}h（较整单减负 65%）",
            "due_impact": "本单准时且大幅缓解产线瓶颈",
            "cost_impact": w3_cost,
            "affected_orders": 0,
            "conclusion": "成本最高，且需提前核验包材/内托是否额外缺料",
        },
    ]

    proof_pack = build_schedule_proof_pack(
        mode="simulate",
        sku_id=sku_id,
        sku_name=str(sku["sku_name"]),
        qty=qty,
        due_date=due_date,
        line_code=line_code,
        line_name=str(line["line_name"]),
        net_rate=net_rate,
        need_hours=need_hours,
        free_hours=free_hours,
        gap_hours=gap_hours,
        kitting_status=kit_status,
        shortage_detail=kit_detail,
        compatible_alt_lines=compatible_alt_lines,
        active_downtimes=active_downtimes,
        overtime_yuan_per_hour=float(cost_params["overtime_cost_per_hour"]),
        options=options,
        chosen_option_id="W1" if gap_hours > 0 else "W2",
        before_ov=overview,
        after_ov=None,
    )

    return {
        "sku_id": sku_id,
        "sku_name": str(sku["sku_name"]),
        "line_code": line_code,
        "line_name": str(line["line_name"]),
        "qty": qty,
        "due_date": due_date,
        "need_hours": need_hours,
        "free_hours": free_hours,
        "gap_hours": gap_hours,
        "kitting_status": kit_status,
        "shortage_detail": kit_detail,
        "compatible_alt_lines": compatible_alt_lines,
        "active_downtimes": active_downtimes,
        "affected_mos": affected_objs,
        "affected_mo_ids": affected,
        "promised_date": promised_date,
        "can_fit_directly": gap_hours <= 0 and kit_status != "缺料",
        "options": options,
        "proof_pack": proof_pack,
    }


def commit_urgent_order(
    conn: sqlite3.Connection,
    *,
    sku_id: str,
    qty: float,
    due_date: str,
    option_id: str = "W1",
    actor: str = "排程员",
    overview_loader: Any = None,
) -> dict[str, Any]:
    """确认插单：真实执行 BOM 齐套检查，W1 拆批 / W2 整单 / W3 外协按 35% 厂内工时落库，并输出自证验算单。"""
    before_ov = _resolve_overview(conn, overview_loader)
    sim = simulate_urgent_order(
        conn,
        sku_id=sku_id,
        qty=qty,
        due_date=due_date,
        overview_loader=overview_loader,
    )
    line = conn.execute("SELECT * FROM production_lines WHERE line_code = ?", (sim["line_code"],)).fetchone()
    assert line is not None
    net_rate = float(line["net_rate"] or 65.0)
    setup_matrix = _load_changeover_min(conn)
    setup_h = round(_resolve_setup_minutes(dict(line), setup_matrix, None, str(line["category"])) / 60.0, 2)

    week_start = _resolve_plan_week_start(conn)
    ym_tag = week_start.strftime("%y%m")
    mo_rows = conn.execute("SELECT mo_id FROM work_orders").fetchall()
    max_mo = max([int(m.group(1)) for r in mo_rows if (m := re.search(r"(\d+)$", str(r["mo_id"])))], default=20)
    ins_rows = conn.execute("SELECT insert_id FROM urgent_orders").fetchall()
    max_ins = max([int(m.group(1)) for r in ins_rows if (m := re.search(r"(\d+)$", str(r["insert_id"])))], default=6)

    new_mo_id = f"MO-{ym_tag}-{max_mo + 1:03d}"
    new_ins_id = f"INS-{ym_tag}-{max_ins + 1:03d}"

    eff_qty = round(qty / 2.0) if option_id == "W1" else qty
    raw_hours = eff_qty / max(net_rate, 1.0)
    # W3 外协包装/加工：厂内仅消耗 35% 核心前道工时，65% 包装工时由外协承担
    eff_hours = round(max(1.0, raw_hours * 0.35 if option_id == "W3" else raw_hours), 2)
    kit_status, kit_detail, max_ratio = _check_urgent_kitting(conn, sku_id, eff_qty, due_date=due_date)
    bom_rows_c = conn.execute("SELECT material_id, usage_per_unit FROM bom_items WHERE sku_id = ?", (sku_id,)).fetchall()
    mat_demand_tot = round(sum(eff_qty * float(b["usage_per_unit"] or 0.0) for b in bom_rows_c), 2)
    mat_gap_tot = round(mat_demand_tot * float(max_ratio or 0.0), 2)

    work_order_repo.insert_work_order(
        conn,
        {
            "mo_id": new_mo_id,
            "sku_id": sku_id,
            "sku_name": sim["sku_name"],
            "line_code": sim["line_code"],
            "line_name": sim["line_name"],
            "factory_code": str(line["factory_code"]),
            "plan_qty": eff_qty,
            "plan_hours": eff_hours,
            "setup_hours": setup_h,
            "net_rate": net_rate,
            "due_date": due_date,
            "priority": "急",
            "is_frozen": 0,
            "kitting_status": kit_status,
            "shortage_detail": kit_detail,
            "mat_demand_total": mat_demand_tot,
            "mat_gap_total": mat_gap_tot,
            "max_gap_ratio": max_ratio,
            "freeze_note": "",
            "notes": f"来自插单 {new_ins_id}（{option_id}{'·外协减负65%' if option_id == 'W3' else ''}）",
        },
    )
    # #081: W1 拆批落库第 2 批尾单，不再静默丢弃；W3 外协自动建委外单
    second_mo_id = ""
    if option_id == "W1" and (qty - eff_qty) > 0:
        rem_q2 = round(qty - eff_qty, 1)
        second_mo_id = f"{new_mo_id}-B"
        try:
            due2_str = (date.fromisoformat(str(due_date)[:10]) + timedelta(days=5)).isoformat()
        except ValueError:
            due2_str = due_date
        k2, d2, r2 = _check_urgent_kitting(conn, sku_id, rem_q2, due_date=due2_str)
        work_order_repo.insert_work_order(
            conn,
            {
                "mo_id": second_mo_id,
                "sku_id": sku_id,
                "sku_name": sim["sku_name"],
                "line_code": sim["line_code"],
                "line_name": sim["line_name"],
                "factory_code": str(line["factory_code"]),
                "plan_qty": rem_q2,
                "plan_hours": round(max(0.5, rem_q2 / max(net_rate, 1.0)), 2),
                "setup_hours": 0.0,
                "net_rate": net_rate,
                "due_date": due2_str,
                "priority": "高",
                "is_frozen": 0,
                "kitting_status": k2,
                "shortage_detail": d2,
                "mat_demand_total": round(sum(rem_q2 * float(b["usage_per_unit"] or 0.0) for b in bom_rows_c), 2),
                "mat_gap_total": round(sum(rem_q2 * float(b["usage_per_unit"] or 0.0) for b in bom_rows_c) * float(r2 or 0.0), 2),
                "max_gap_ratio": r2,
                "freeze_note": "",
                "notes": f"来自插单 {new_ins_id}（W1 拆批第2批）",
            },
        )
    elif option_id == "W3":
        try:
            from backend.app.services import aps_enterprise_constraints as _aec
            _aec.ensure_v13_tables(conn)
            vrow = conn.execute("SELECT vendor_code FROM subcontractor_calendars ORDER BY vendor_code LIMIT 1").fetchone()
            if vrow:
                _aec.dispatch_subcontract_order(
                    conn,
                    vendor_code=str(vrow["vendor_code"]),
                    sku_id=sku_id,
                    sku_name=sim["sku_name"],
                    qty=round(qty * 0.65, 1),
                    dispatch_date=week_start.isoformat(),
                    source_mo_id="",
                    notes=f"急单 {new_ins_id} W3 外协包装",
                    actor=actor,
                )
        except Exception as exc:
            _LOG.warning("commit_urgent_order W3 subcontract skipped: %s", exc)

    aff_ids_str = ",".join(sim.get("affected_mo_ids") or [a["mo_id"] if isinstance(a, dict) else str(a) for a in (sim.get("affected_mos") or [])])
    conn.execute(
        """
        INSERT INTO urgent_orders VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            new_ins_id, f"SO-URG-{max_ins + 1:03d}", sku_id, sim["sku_name"], qty,
            now_iso(), due_date, sim.get("promised_date") or due_date, aff_ids_str,
            f"需工时 {sim['need_hours']}h，缺口 {sim['gap_hours']}h，齐套：{kit_status}",
            f"已按 {option_id} 写入工单 {new_mo_id}" + (f" + {second_mo_id}" if second_mo_id else "") + f"（本周厂内 {eff_qty:.0f} 箱 / {eff_hours}h）",
            "已处理", f"由 {actor} 确认加入排程",
        ),
    )
    from backend.app.db.repositories import aps_schedule_repo

    aps_schedule_repo.anchor_frozen_schedule_locks(
        conn,
        ((before_ov.get("active_plan") or {}).get("items") or []),
    )
    from backend.app.db.cache import bump_write_version
    bump_write_version(conn)
    after_ov = _resolve_overview(conn, overview_loader)
    created_mo_ids = [new_mo_id] + ([second_mo_id] if second_mo_id else [])
    rem_q2_tot = round(qty - eff_qty, 1) if second_mo_id else 0.0
    sub_qty = round(qty * 0.65, 1) if option_id == "W3" else 0.0
    inhouse_qty_tot = round(eff_qty + rem_q2_tot, 1) if option_id != "W3" else round(qty - sub_qty, 1)
    # W3 外协包装模式下，主工单保留全量 qty（仅前道 35% 工时在厂内），避免数量守恒校验误加
    proof_inhouse_qty = inhouse_qty_tot if option_id != "W3" else round(qty, 1)
    proof_sub_qty = 0.0 if option_id == "W3" else sub_qty
    cost_params_c = load_planning_cost_params(conn)
    proof_pack = build_schedule_proof_pack(
        mode="commit",
        sku_id=sku_id,
        sku_name=sim["sku_name"],
        qty=qty,
        due_date=due_date,
        line_code=sim["line_code"],
        line_name=sim["line_name"],
        net_rate=net_rate,
        need_hours=float(sim["need_hours"]),
        free_hours=float(sim["free_hours"]),
        gap_hours=float(sim["gap_hours"]),
        kitting_status=kit_status,
        shortage_detail=kit_detail,
        compatible_alt_lines=sim.get("compatible_alt_lines") or [],
        active_downtimes=sim.get("active_downtimes") or [],
        overtime_yuan_per_hour=float(cost_params_c["overtime_cost_per_hour"]),
        options=sim.get("options") or [],
        chosen_option_id=option_id,
        before_ov=before_ov,
        after_ov=after_ov,
        created_mo_ids=created_mo_ids,
        created_qty_total=proof_inhouse_qty,
        subcontract_qty=proof_sub_qty,
    )
    append_audit(
        conn, actor=actor, action_type="确认插单", target_obj=f"{new_ins_id} → {new_mo_id}",
        before_val="模拟态", after_val=f"{sku_id} {eff_qty:.0f}箱 / {eff_hours}h / 齐套:{kit_status} ({option_id})",
        approval_status="已生效", notes="写入工单并触发 APS 重排",
    )
    return {
        "insert_id": new_ins_id,
        "mo_id": new_mo_id,
        "second_mo_id": second_mo_id,
        "created_mo_ids": created_mo_ids,
        "option_id": option_id,
        "total_qty": qty,
        "scheduled_qty": eff_qty,
        "scheduled_hours": eff_hours,
        "kitting_status": kit_status,
        "shortage_detail": kit_detail,
        "affected_mos": sim.get("affected_mos") or [],
        "compatible_alt_lines": sim.get("compatible_alt_lines") or [],
        "proof_pack": proof_pack,
    }


