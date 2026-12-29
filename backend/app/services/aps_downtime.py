"""APS 设备停机窗口与故障/预警全生命周期处置引擎（Wave 27 自 aps_closed_loop.py 拆出）。

覆盖：
1. 三向调节（左右）：update_downtime_window（平移/压缩计划检修窗口）；
2. 三态停机登记：create_downtime_event（PM 计划检修 / BD 现场突发报修 / PdM 预测隐患预警）；
3. 停机生命周期处置：update_downtime_lifecycle（提前恢复开机 / 延长 ETTR / 带病降速 / 预警转计划检修）；
4. 取消检修释放产能：delete_downtime_event。
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from backend.app.db.cache import bump_write_version
from backend.app.db.connection import append_audit
from backend.app.db.repositories import capacity_repo


def _refresh_aps_after_mutation(
    conn: sqlite3.Connection,
    factory: str = "all",
    *,
    plan_id: str = "方案C",
    horizon_days: int = 14,
) -> dict[str, Any]:
    """统一清理 APS 生效缓存、递增写版本号并重算最新总览。"""
    from backend.app.services import aps
    from backend.app.db.repositories.aps_schedule_repo import invalidate_active_schedule

    invalidate_active_schedule(conn, reason="aps_downtime.py")
    bump_write_version(conn)
    return aps.get_aps_overview(conn, factory=factory, plan_id=plan_id, horizon_days=horizon_days)


def _snapshot_before_aps_mutation(conn: sqlite3.Connection, action_label: str, target_ref: str, actor: str) -> str:
    from backend.app.services import snapshots as snapshot_service

    return snapshot_service.create_snapshot(
        conn,
        domain="plan_bundle",
        action_label=action_label,
        target_ref=target_ref,
        actor=actor,
    )


def update_downtime_window(
    conn: sqlite3.Connection,
    *,
    downtime_id: int,
    start_date: str | None = None,
    impact_h: float | None = None,
    factory: str = "all",
    actor: str = "排程员",
) -> dict[str, Any]:
    """三向调节（左右）：平移设备检修日期或压缩检修时长，实时刷新产线可用工时与甘特图。"""
    from backend.app.services import aps

    row = conn.execute("SELECT * FROM downtime_events WHERE id = ?", (int(downtime_id),)).fetchone()
    if row is None:
        raise ValueError(f"未找到检修窗口 #{downtime_id}")

    old_sd = str(row["start_date"])
    old_h = float(row["impact_h"] or 4.0)
    new_sd = (start_date or old_sd).strip()[:10]
    new_h = round(max(1.0, min(16.0, float(impact_h))), 1) if impact_h is not None else old_h

    _snapshot_before_aps_mutation(conn, f"调整检修窗口：#{downtime_id} ({row['line_code']})", str(downtime_id), actor)

    capacity_repo.update_downtime_fields(
        conn,
        int(downtime_id),
        {"start_date": new_sd, "end_date": new_sd, "impact_h": new_h},
    )
    ov = _refresh_aps_after_mutation(conn, factory=factory, horizon_days=14)
    append_audit(
        conn,
        actor=actor,
        action_type="调整设备检修窗口",
        target_obj=f"检修#{downtime_id} ({row['line_code']})",
        before_val=f"{old_sd} · {old_h:g}h",
        after_val=f"{new_sd} · {new_h:g}h · OTD {ov['active_plan']['otd_pct']}%",
        approval_status="已生效",
        notes="三向调节（左右）：平移/压缩检修窗口",
    )
    return {"downtime_id": int(downtime_id), "start_date": new_sd, "impact_h": new_h, "overview": ov}



def create_downtime_event(
    conn: sqlite3.Connection,
    *,
    line_code: str,
    down_type: str = "计划检修",
    start_date: str,
    impact_h: float = 4.0,
    reason: str = "",
    event_category: str = "",
    source: str = "",
    degraded_speed_pct: int = 100,
    factory: str = "all",
    actor: str = "排程员",
) -> dict[str, Any]:
    """新增停机事件（严格区分三态：PM 计划检修 / BD 今日现场突发报修 / PdM 预测隐患预警）。"""
    from backend.app.db import migrations
    from backend.app.services import aps

    migrations.ensure_v4_schema_columns(conn)
    lc = line_code.strip().upper()
    lrow = conn.execute("SELECT * FROM production_lines WHERE line_code = ?", (lc,)).fetchone()
    if lrow is None:
        raise ValueError(f"未找到产线 {lc}")
    sd = start_date.strip()[:10]
    try:
        sd_obj = date.fromisoformat(sd)
    except ValueError as exc:
        raise ValueError(f"无效停机日期：{start_date}") from exc

    week_start = aps._resolve_plan_week_start(conn)
    explicit_cat = event_category.strip()
    if explicit_cat in ("PM", "BD", "PdM"):
        cat = explicit_cat
    elif "预警" in down_type or "PdM" in down_type:
        cat = "PdM"
    elif "故障" in down_type:
        cat = "BD"
    else:
        cat = "PM"

    # #077: 允许登记 D1/D2 现场突发故障（含跨夜报修），D3+ 远期仍引导走计划检修(PM)或预测预警(PdM)
    if explicit_cat == "BD" and sd_obj > (week_start + timedelta(days=1)):
        raise ValueError(
            f"实时突发故障（BD）仅限登记近 2 日（{week_start.isoformat()} ~ {(week_start + timedelta(days=1)).isoformat()}）现场已发生/跨夜停机；"
            f"{sd} 为远期日期，请改选「计划检修（PM）」或「设备预测预警（PdM）」"
        )

    hrs = round(max(0.5, min(24.0, float(impact_h))), 1)
    sp_pct = max(40, min(100, int(degraded_speed_pct or 100)))
    if cat == "BD":
        dtype = down_type.strip() or "突发故障"
        eff_src = source.strip() or "MES/Andon 实时报修"
    elif cat == "PdM":
        dtype = down_type.strip() or "设备预测预警"
        eff_src = source.strip() or "IoT 传感器预测预警"
    else:
        dtype = down_type.strip() or "计划检修"
        eff_src = source.strip() or "CMMS/设备维保计划"

    rsn = reason.strip() or (
        f"{lc} 现场突发设备故障抢修（ETTR {hrs}h）"
        if cat == "BD"
        else (f"{lc} 传感器监测到设备隐患预警" if cat == "PdM" else f"{lc} 计划设备预防性检修")
    )

    before_ov = aps.get_aps_overview(conn, factory=factory, plan_id="方案C", horizon_days=14)
    before_start = {
        str(it["mo_id"]): str(it.get("start_date") or "")
        for it in (before_ov.get("active_plan", {}).get("items") or [])
        if str(it.get("line_code")) == lc
    }

    snap_id = _snapshot_before_aps_mutation(conn, f"新增{dtype}({cat})：{lc} {sd} ({hrs}h)", lc, actor)
    from backend.app.db.adapter import table_columns

    cols = set(table_columns(conn, "downtime_events"))
    if {"is_planned", "event_category", "status", "degraded_speed_pct", "source"}.issubset(cols):
        new_id = capacity_repo.insert_downtime_event(
            conn,
            {
                "line_code": lc,
                "down_type": dtype,
                "start_date": sd,
                "end_date": sd,
                "impact_h": hrs,
                "reason": rsn,
                "is_planned": "否" if cat == "BD" else "是",
                "approver": actor,
                "notes": f"由 {actor} 登记（快照 {snap_id}）",
                "event_category": cat,
                "status": "active",
                "degraded_speed_pct": sp_pct,
                "source": eff_src,
            },
        )
    elif "is_planned" in cols:
        new_id = capacity_repo.insert_downtime_event(
            conn,
            {
                "line_code": lc,
                "down_type": dtype,
                "start_date": sd,
                "end_date": sd,
                "impact_h": hrs,
                "reason": rsn,
                "is_planned": "否" if cat == "BD" else "是",
                "approver": actor,
                "notes": f"由 {actor} 登记（快照 {snap_id}）",
            },
        )
    else:
        new_id = capacity_repo.insert_downtime_event(
            conn,
            {
                "line_code": lc,
                "down_type": dtype,
                "start_date": sd,
                "end_date": sd,
                "impact_h": hrs,
                "reason": rsn,
            },
        )

    after_ov = _refresh_aps_after_mutation(conn, factory=factory, horizon_days=14)
    pushed: list[dict[str, Any]] = []
    for it in (after_ov.get("active_plan", {}).get("items") or []):
        mid = str(it["mo_id"])
        if mid in before_start:
            a_sd = str(it.get("start_date") or "")
            if a_sd > before_start[mid] or it.get("status") == "排不下":
                pushed.append({"mo_id": mid, "sku_name": str(it.get("sku_name") or ""), "from": before_start[mid], "to": a_sd or "排不下"})

    append_audit(
        conn,
        actor=actor,
        action_type=f"新增{dtype}({cat})",
        target_obj=f"停机#{new_id} ({lc})",
        before_val="正常排产",
        after_val=f"{sd} · {hrs}h · 来源 {eff_src} ({rsn}) · 顺延 {len(pushed)} 笔工单",
        approval_status="已生效",
        notes=f"快照 {snap_id}",
    )
    return {
        "downtime_id": new_id,
        "line_code": lc,
        "start_date": sd,
        "impact_h": hrs,
        "down_type": dtype,
        "event_category": cat,
        "status": "active",
        "source": eff_src,
        "pushed_orders": pushed,
        "snapshot_id": snap_id,
        "overview": after_ov,
    }


def update_downtime_lifecycle(
    conn: sqlite3.Connection,
    *,
    downtime_id: int,
    action: str,
    delta_hours: float = 2.0,
    actual_hours: float | None = None,
    degraded_speed_pct: int = 70,
    target_date: str | None = None,
    impact_h: float | None = None,
    reason: str = "",
    factory: str = "all",
    actor: str = "排程员",
) -> dict[str, Any]:
    """设备故障/预测预警生命周期处置：提前修好恢复开机(early_recovery) / 延长预计修复(extend_ettr) / 带病降速运行(degrade_speed) / 预警转计划检修(convert_pdm_to_pm)。"""
    from backend.app.db import migrations
    from backend.app.services import aps

    migrations.ensure_v4_schema_columns(conn)
    row = conn.execute("SELECT * FROM downtime_events WHERE id = ?", (int(downtime_id),)).fetchone()
    if row is None:
        raise ValueError(f"未找到设备停机/预警记录 #{downtime_id}")
    ev = dict(row)
    lc = str(ev["line_code"])
    act = action.strip().lower()
    old_h = float(ev.get("impact_h") or 4.0)
    old_st = str(ev.get("status") or "active")

    snap_id = _snapshot_before_aps_mutation(conn, f"设备处置({act})：#{downtime_id} ({lc})", str(downtime_id), actor)

    if act == "early_recovery":
        eff_actual = round(max(0.0, float(actual_hours if actual_hours is not None else 0.0)), 1)
        note_txt = f"提前修好恢复开机（实际停机 {eff_actual}h，原预计 {old_h}h）"
        capacity_repo.update_downtime_fields(
            conn,
            int(downtime_id),
            {"status": "recovered", "impact_h": eff_actual, "reason": f"{ev.get('reason') or ''} · {note_txt}".strip(" ·")},
        )
        new_status = "recovered"
        summary = f"已标记提前修好恢复开机，立即释放 {lc} 剩余产能并拉回延误工单"
    elif act == "extend_ettr":
        new_h = round(max(1.0, min(24.0, float(impact_h) if impact_h is not None else (old_h + max(0.5, float(delta_hours))))), 1)
        capacity_repo.update_downtime_fields(
            conn,
            int(downtime_id),
            {"status": "active", "impact_h": new_h, "reason": reason.strip() or f"{ev.get('reason') or '故障抢修'}（预计修复延长至 {new_h}h）"},
        )
        new_status = "active"
        summary = f"预计修复时长已由 {old_h}h 延长至 {new_h}h，后续工单已按最新 ETTR 自动顺延"
    elif act == "degrade_speed":
        sp = max(40, min(95, int(degraded_speed_pct or 70)))
        capacity_repo.update_downtime_fields(
            conn,
            int(downtime_id),
            {"status": "degraded", "degraded_speed_pct": sp, "reason": reason.strip() or f"{ev.get('reason') or '设备异常'}（已转带病降速 {sp}% 运行保急单）"},
        )
        # #077: 带病降速联动拉长该线未完工在制工单的剩余工时
        from backend.app.db.repositories import work_order_repo
        for w in conn.execute(
            "SELECT mo_id, plan_qty, COALESCE(completed_qty, 0.0) AS cq, net_rate FROM work_orders WHERE line_code = ? AND COALESCE(exec_status, '未开工') NOT IN ('已完工', '已关闭', '已取消', '已完成')",
            (lc,),
        ).fetchall():
            rem_q = max(0.0, float(w["plan_qty"] or 0.0) - float(w["cq"] or 0.0))
            if rem_q > 0:
                deg_rate = max(5.0, float(w["net_rate"] or 60.0) * (sp / 100.0))
                work_order_repo.update_work_order_fields(conn, str(w["mo_id"]), {"plan_hours": round(max(0.25, rem_q / deg_rate), 2)})
        new_status = "degraded"
        summary = f"已转为带病降速运行（{sp}% 有效节拍），在制工单工时已按降速节拍重算并顺延下游"
    elif act == "convert_pdm_to_pm":
        new_d = (target_date or str(ev.get("start_date") or "")).strip()[:10]
        new_h = round(max(1.0, min(16.0, float(impact_h if impact_h is not None else max(2.0, old_h)))), 1)
        capacity_repo.update_downtime_fields(
            conn,
            int(downtime_id),
            {
                "event_category": "PM",
                "down_type": "计划检修",
                "status": "active",
                "start_date": new_d,
                "end_date": new_d,
                "impact_h": new_h,
                "degraded_speed_pct": 100,
                "source": "PdM预警转计划检修",
                "reason": reason.strip() or f"由预测预警转为计划检修：{ev.get('reason') or ''}",
            },
        )
        new_status = "active"
        summary = f"已将预测预警转为 {new_d} 计划检修（{new_h}h），防突发趴窝"
    else:
        raise ValueError(f"不支持的设备处置动作：{action}")

    ov = _refresh_aps_after_mutation(conn, factory=factory, horizon_days=14)
    append_audit(conn, actor=actor, action_type=f"设备状态处置({act})", target_obj=f"停机#{downtime_id} ({lc})", before_val=f"状态 {old_st} · {old_h}h", after_val=f"{summary} · OTD {ov['active_plan']['otd_pct']}%", approval_status="已生效", notes=f"快照 {snap_id}")
    return {"downtime_id": int(downtime_id), "line_code": lc, "action": act, "status": new_status, "summary": summary, "snapshot_id": snap_id, "overview": ov}


def delete_downtime_event(conn: sqlite3.Connection, *, downtime_id: int, factory: str = "all", actor: str = "排程员") -> dict[str, Any]:
    """删除/取消已有设备检修窗口（为急单让路），释放产能并实时刷新甘特图。"""
    row = conn.execute("SELECT * FROM downtime_events WHERE id = ?", (int(downtime_id),)).fetchone()
    if row is None:
        raise ValueError(f"未找到检修窗口 #{downtime_id}")
    snap_id = _snapshot_before_aps_mutation(conn, f"取消检修窗口：#{downtime_id} ({row['line_code']})", str(downtime_id), actor)
    capacity_repo.delete_downtime_event(conn, int(downtime_id))
    ov = _refresh_aps_after_mutation(conn, factory=factory, horizon_days=14)
    append_audit(conn, actor=actor, action_type="取消设备检修窗口", target_obj=f"检修#{downtime_id} ({row['line_code']})", before_val=f"{row['start_date']} · {row['impact_h']}h ({row['reason']})", after_val=f"已取消并释放 {row['impact_h']}h 产能 · OTD {ov['active_plan']['otd_pct']}%", approval_status="已生效", notes=f"快照 {snap_id}")
    return {"deleted_id": int(downtime_id), "line_code": str(row["line_code"]), "snapshot_id": snap_id, "overview": ov}


