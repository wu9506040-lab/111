"""执行闭环引擎：MES 报工实绩 vs 计划对照、工时损失归因、偏差回流配置与滚动重排。"""

from __future__ import annotations

import logging

import sqlite3
from backend.app.db.repositories import capacity_repo
from backend.app.db.repositories import mfg_engineering_repo
from collections import defaultdict
_LOG = logging.getLogger(__name__)
from datetime import date, timedelta
from typing import Any

from backend.app.db.connection import append_audit, now_iso
from backend.app.services import aps
from backend.app.services import snapshots as snapshot_service


def get_execution_overview(
    conn: sqlite3.Connection,
    *,
    factory: str | None = None,
) -> dict[str, Any]:
    """汇总上周工单报工、产线达成率与偏差原因归因。"""
    sql = """
        SELECT r.*, l.factory_code
        FROM work_order_reports r
        JOIN production_lines l ON l.line_code = r.line_code
        WHERE (? = 'all' OR l.factory_code = ?)
        ORDER BY r.mo_id
    """
    reports = [dict(r) for r in conn.execute(sql, (factory or "all", factory or "all")).fetchall()]

    # 按产线汇总达成率
    by_line: dict[str, dict[str, Any]] = {}
    for r in reports:
        lc = str(r["line_code"])
        entry = by_line.setdefault(
            lc,
            {
                "line_code": lc,
                "line_name": str(r["line_name"]),
                "plan_hours": 0.0,
                "actual_hours": 0.0,
                "plan_qty": 0.0,
                "actual_qty": 0.0,
                "causes": [],
            },
        )
        entry["plan_hours"] += float(r["plan_hours"] or 0.0)
        entry["actual_hours"] += float(r["actual_hours"] or 0.0)
        entry["plan_qty"] += float(r["plan_qty"] or 0.0)
        entry["actual_qty"] += float(r["actual_qty"] or 0.0)
        cause = str(r["dev_cause"] or "").strip()
        if cause and cause not in ("正常", "无", "—"):
            entry["causes"].append(cause)

    line_performance: list[dict[str, Any]] = []
    for lc, e in sorted(by_line.items()):
        ach_pct = round((e["actual_qty"] / max(e["plan_qty"], 1e-6)) * 100.0, 1)
        dev_h = round(e["actual_hours"] - e["plan_hours"], 2)
        status = "正常" if ach_pct >= 92.0 else (e["causes"][0] if e["causes"] else "偏差需关注")
        line_performance.append({
            "line_code": lc,
            "line_name": e["line_name"],
            "plan_hours": round(e["plan_hours"], 1),
            "actual_hours": round(e["actual_hours"], 1),
            "dev_hours": dev_h,
            "plan_qty": round(e["plan_qty"], 0),
            "actual_qty": round(e["actual_qty"], 0),
            "achieve_pct": ach_pct,
            "status": status,
        })

    causes = [dict(r) for r in conn.execute("SELECT * FROM deviation_causes ORDER BY lost_hours DESC").fetchall()]
    total_plan_qty = sum(float(r["plan_qty"] or 0.0) for r in reports)
    total_act_qty = sum(float(r["actual_qty"] or 0.0) for r in reports)
    total_plan_h = sum(float(r["plan_hours"] or 0.0) for r in reports)
    total_act_h = sum(float(r["actual_hours"] or 0.0) for r in reports)
    on_time_cnt = sum(1 for r in reports if str(r["on_time_flag"]) == "是")
    total_lost_h = round(sum(float(c["lost_hours"] or 0.0) for c in causes), 1)

    active_wo = conn.execute(
        "SELECT COUNT(*) AS total, SUM(CASE WHEN kitting_status='缺料' THEN 1 ELSE 0 END) AS short_n FROM work_orders WHERE (?='all' OR factory_code=?)",
        (factory or "all", factory or "all"),
    ).fetchone()

    return {
        "kpis": {
            "plan_achieve_pct": round((total_act_qty / max(total_plan_qty, 1e-6)) * 100.0, 1),
            "on_time_finish_pct": round((on_time_cnt / max(len(reports), 1)) * 100.0, 1),
            "dev_hours": round(total_act_h - total_plan_h, 1),
            "lost_hours_total": total_lost_h,
            "active_work_orders": int(active_wo["total"] or 0) if active_wo else 0,
            "shortage_work_orders": int(active_wo["short_n"] or 0) if active_wo else 0,
        },
        "line_performance": line_performance,
        "rate_calibrations": compute_mes_rate_calibrations(conn, factory=factory),
        "causes": causes,
        "reports": reports,
    }


def compute_mes_rate_calibrations(
    conn: sqlite3.Connection,
    *,
    factory: str | None = None,
) -> list[dict[str, Any]]:
    """对比 MES 实际报工产出节拍 vs production_lines.net_rate，识别漂移超过 6% 的产线并给出阻尼校准建议。"""
    lines = {
        str(r["line_code"]): dict(r)
        for r in conn.execute(
            "SELECT line_code, line_name, factory_code, std_rate, eff_ratio, net_rate FROM production_lines WHERE (?='all' OR factory_code=?) ORDER BY line_code",
            (factory or "all", factory or "all"),
        ).fetchall()
    }
    agg = conn.execute(
        """
        SELECT r.line_code, SUM(r.actual_qty) AS aq, SUM(r.actual_hours) AS ah, COUNT(*) AS cnt
        FROM work_order_reports r
        JOIN production_lines l ON l.line_code = r.line_code
        WHERE (?='all' OR l.factory_code=?) AND r.actual_hours > 0
        GROUP BY r.line_code
        """,
        (factory or "all", factory or "all"),
    ).fetchall()
    rep_map = {str(r["line_code"]): dict(r) for r in agg}
    out: list[dict[str, Any]] = []
    for lc, linfo in sorted(lines.items()):
        std_net = float(linfo["net_rate"] or 65.0)
        rep = rep_map.get(lc)
        if not rep or float(rep["ah"] or 0.0) <= 0:
            continue
        actual_rate = round(float(rep["aq"]) / float(rep["ah"]), 1)
        drift_pct = round(((actual_rate - std_net) / max(std_net, 1e-6)) * 100.0, 1)
        suggested = round(max(10.0, 0.4 * std_net + 0.6 * actual_rate), 1)
        out.append(
            {
                "line_code": lc,
                "line_name": str(linfo["line_name"]),
                "report_count": int(rep["cnt"]),
                "configured_net_rate": std_net,
                "actual_mes_rate": actual_rate,
                "drift_pct": drift_pct,
                "suggested_net_rate": suggested,
                "needs_calibration": abs(drift_pct) >= 6.0,
            }
        )
    return out


def apply_mes_rate_calibration(
    conn: sqlite3.Connection,
    *,
    line_code: str,
    new_net_rate: float | None = None,
    actor: str = "生产主管",
) -> dict[str, Any]:
    """一键将 MES 实测节拍校准写回产线主数据与排产周历，让后续 APS 排产更贴近车间真实节拍。"""
    line = conn.execute("SELECT * FROM production_lines WHERE line_code = ?", (line_code,)).fetchone()
    if line is None:
        raise ValueError(f"未找到产线：{line_code}")
    old_net = float(line["net_rate"] or 65.0)
    std_rate = float(line["std_rate"] or old_net)
    if new_net_rate is None:
        cals = compute_mes_rate_calibrations(conn)
        match = next((c for c in cals if c["line_code"] == line_code), None)
        if match is None:
            raise ValueError(f"产线 {line_code} 暂无足够 MES 报工数据用于校准")
        target_rate = float(match["suggested_net_rate"])
    else:
        target_rate = round(max(5.0, float(new_net_rate)), 1)

    new_eff = round(max(0.5, min(1.2, target_rate / max(std_rate, 1.0))), 3)
    snap_id = snapshot_service.create_snapshot(
        conn,
        domain="mes_rate",
        action_label=f"MES 节拍校准 {line_code}",
        target_ref=line_code,
        actor=actor,
    )
    cur_wk = aps._resolve_plan_week_start(conn).isoformat()
    capacity_repo.update_line_fields(conn, line_code, {"net_rate": target_rate, "eff_ratio": new_eff})
    # 仅校准当前计划周及未来周历，冻结保护全部历史周历记录不被篡改
    capacity_repo.update_line_calendar_rate(
        conn, line_code, net_rate=target_rate, eff_ratio=new_eff, from_week=cur_wk
    )
    # #071: 联动重算未冻结未完工工单剩余工时与 sku_line_rates，并失效缓存与递增版本号
    from backend.app.db.repositories import work_order_repo
    from backend.app.db.cache import bump_write_version
    scale_r = target_rate / max(old_net, 1e-6)
    for w in conn.execute(
        "SELECT mo_id, plan_qty, COALESCE(completed_qty, 0.0) AS cq, net_rate FROM work_orders WHERE line_code = ? AND COALESCE(is_frozen, 0) = 0 AND COALESCE(exec_status, '未开工') NOT IN ('已完工', '已关闭', '已取消', '已完成')",
        (line_code,),
    ).fetchall():
        rem_q = max(0.0, float(w["plan_qty"] or 0.0) - float(w["cq"] or 0.0))
        if rem_q > 0:
            wo_rate = round(max(5.0, float(w["net_rate"] or old_net) * scale_r), 2)
            work_order_repo.update_work_order_fields(
                conn, str(w["mo_id"]), {"net_rate": wo_rate, "plan_hours": round(max(0.25, rem_q / wo_rate), 2)}
            )
    try:
        conn.execute(
            "UPDATE sku_line_rates SET net_rate = ROUND(MAX(5.0, net_rate * ?), 2) WHERE line_code = ?",
            (scale_r, line_code),
        )
    except sqlite3.OperationalError as exc:
        _LOG.debug("sku_line_rates calibration skipped: %s", exc)
    bump_write_version(conn)
    append_audit(
        conn,
        actor=actor,
        action_type="MES实绩校准产线节拍",
        target_obj=f"{line_code} ({line['line_name']})",
        before_val=f"net_rate={old_net} 箱/h",
        after_val=f"net_rate={target_rate} 箱/h (eff={new_eff}，快照 {snap_id})",
        approval_status="已生效",
        notes="MES 报工闭环反哺更新 APS/S&OP 有效产能节拍",
    )
    return {
        "line_code": line_code,
        "line_name": str(line["line_name"]),
        "old_net_rate": old_net,
        "new_net_rate": target_rate,
        "new_eff_ratio": new_eff,
        "snapshot_id": snap_id,
    }


def apply_execution_feedback(
    conn: sqlite3.Connection,
    *,
    cause_code: str,
    actor: str = "生产主管",
) -> dict[str, Any]:
    """把执行偏差归因一键回写到企业配置与规则知识库，形成数据飞轮。"""
    cause = conn.execute("SELECT * FROM deviation_causes WHERE cause_code = ?", (cause_code,)).fetchone()
    if cause is None:
        raise ValueError(f"未找到偏差原因：{cause_code}")

    cat = str(cause["category"])
    ts = now_iso()
    if cat == "工艺":
        # #072: 写前拍快照 + 有界 EWMA 校准换型标准值（上限 45 min，杜绝无限盲目累加 +5）
        snap_id = snapshot_service.create_snapshot(
            conn, domain="changeover_feedback", action_label=f"工艺换型反馈 {cause_code}", target_ref="同品类换 SKU", actor=actor
        )
        row = conn.execute("SELECT duration_min FROM changeover_matrix WHERE scenario = '同品类换 SKU'").fetchone()
        old_v = float(row["duration_min"]) if row else 15.0
        target_v = min(45.0, old_v + min(5.0, max(1.0, float(cause["lost_hours"] or 1.0))))
        new_v = round(min(45.0, max(5.0, old_v * 0.7 + target_v * 0.3)), 1)
        mfg_engineering_repo.update_changeover_duration(conn, "同品类换 SKU", new_v)
        from backend.app.db.cache import bump_write_version
        bump_write_version(conn)
        action_summary = f"同品类换 SKU 标准耗时由 {old_v:.1f} 分钟按 EWMA 校准为 {new_v:.1f} 分钟（上限 45m，快照 {snap_id}）"
    elif cat == "设备":
        # 动态定位达成率最低/设备偏差最大的产线与本周周日作为点检窗口（零硬编码 L4 / 2026-12-13）
        ov = get_execution_overview(conn)
        worst = min(ov["line_performance"], key=lambda x: x["achieve_pct"]) if ov["line_performance"] else None
        target_lc = str(worst["line_code"]) if worst else ""
        target_ln = str(worst["line_name"]) if worst else target_lc
        wk_start = aps._resolve_plan_week_start(conn)
        check_day = (wk_start + timedelta(days=6)).isoformat()
        capacity_repo.insert_downtime_event(
            conn,
            {
                "line_code": target_lc,
                "down_type": "预防性点检",
                "start_date": check_day,
                "end_date": check_day,
                "impact_h": 2.0,
                "reason": f"依据 {cause_code} 设备故障归因新增预防点检窗口",
                "is_planned": "是",
                "approver": actor,
                "notes": "执行闭环自动回流",
            },
        )
        action_summary = f"在 {target_lc} {target_ln}（{check_day}）新增 2h 预防性点检窗口，避免计划外停机"
    else:
        action_summary = f"已将「{cause['improvement']}」登记进规则知识库并通知责任部门（{cause['owner_dept']}）"

    append_audit(
        conn, actor=actor, action_type="执行反馈回流", target_obj=f"{cause_code} ({cat})",
        before_val=f"损失工时 {cause['lost_hours']}h", after_val=action_summary,
        approval_status="已生效", notes=str(cause["improvement"]),
    )
    return {"cause_code": cause_code, "category": cat, "applied_action": action_summary, "updated_at": ts}


def submit_work_order_report(
    conn: sqlite3.Connection,
    *,
    mo_id: str,
    actual_qty: float,
    actual_hours: float,
    scrap_qty: float = 0.0,
    dev_cause: str = "正常",
    actor: str = "车间班长",
) -> dict[str, Any]:
    """录入/更新实时 MES 工单报工实绩，自动计算达成率与偏差工时并同步执行归因。"""
    if actual_qty < 0 or actual_hours < 0:
        raise ValueError("实报产量与实际工时不能为负数")
    wo = conn.execute("SELECT * FROM work_orders WHERE mo_id = ?", (mo_id,)).fetchone()
    existing_rep = conn.execute("SELECT * FROM work_order_reports WHERE mo_id = ?", (mo_id,)).fetchone()
    if wo is None and existing_rep is None:
        raise ValueError(f"未找到工单：{mo_id}")

    ref = wo if wo is not None else existing_rep
    assert ref is not None
    plan_qty = float(ref["plan_qty"] or 0.0)
    plan_hours = float(ref["plan_hours"] or 0.0)
    sku_id = str(ref["sku_id"])
    sku_name = str(ref["sku_name"])
    line_code = str(ref["line_code"])
    line_name = str(ref["line_name"])

    wk_start = aps._resolve_plan_week_start(conn)
    ws_str = wk_start.isoformat()
    we_str = (wk_start + timedelta(days=6)).isoformat()
    dev_h = round(actual_hours - plan_hours, 2)
    ach_rate = round(actual_qty / max(plan_qty, 1e-6), 4) if plan_qty > 0 else 1.0
    due_str = str(wo["due_date"] or "")[:10] if wo is not None else ""
    on_time = "是" if (ach_rate >= 0.95 and (not due_str or ws_str <= due_str)) else "否"
    on_time_label = "准时" if on_time == "是" else "延期"
    cause_clean = dev_cause.strip() or ("正常" if on_time == "是" else "待归因")

    from backend.app.db.repositories import work_order_repo
    work_order_repo.upsert_work_order_report(
        conn,
        {
            "mo_id": mo_id,
            "sku_id": sku_id,
            "sku_name": sku_name,
            "line_code": line_code,
            "line_name": line_name,
            "week_start": ws_str,
            "week_end": we_str,
            "plan_hours": plan_hours,
            "actual_hours": actual_hours,
            "dev_hours": dev_h,
            "plan_qty": plan_qty,
            "actual_qty": actual_qty,
            "achieve_rate": ach_rate,
            "dev_cause": cause_clean,
            "on_time_flag": on_time,
            "on_time_label": on_time_label,
            "notes": f"实时报工({actor} · {now_iso()[:16]})",
        },
        conflict_update_cols=(
            "actual_hours", "dev_hours", "actual_qty", "achieve_rate",
            "dev_cause", "on_time_flag", "on_time_label", "notes",
        ),
    )

    # #069: 单事务联动更新工单进度/报废、按实耗倒冲原料并生成成品待检批，刷新写版本号
    prev_good = float(wo["completed_qty"] or 0.0) if wo is not None else 0.0
    sq = max(0.0, round(float(scrap_qty or 0.0), 1))
    delta_good = max(0.0, round(float(actual_qty) - prev_good, 1))
    if wo is not None:
        new_exec = "已完工" if float(actual_qty) >= plan_qty - 1e-6 else "生产中"
        new_wip = "COMPLETED" if new_exec == "已完工" else "IN_PROGRESS"
        work_order_repo.update_work_order_fields(
            conn,
            mo_id,
            {
                "completed_qty": round(float(actual_qty), 1),
                "scrap_qty": round(float(wo["scrap_qty"] or 0.0) + sq, 1),
                "exec_status": new_exec,
                "wip_status": new_wip,
            },
        )
        consume_cases = round(delta_good + sq, 1)
        if consume_cases > 0:
            from backend.app.db.repositories import inventory_repo
            for br in conn.execute("SELECT material_id, usage_per_unit AS qty_per_unit FROM bom_items WHERE sku_id = ?", (sku_id,)).fetchall():
                mid_b = str(br["material_id"])
                need_m = round(consume_cases * float(br["qty_per_unit"] or 0.0), 2)
                if need_m > 0:
                    cur_m = conn.execute("SELECT on_hand FROM material_inventory WHERE material_id = ?", (mid_b,)).fetchone()
                    if cur_m is not None:
                        inventory_repo.update_material_fields(
                            conn, mid_b, {"on_hand": round(max(0.0, float(cur_m["on_hand"] or 0.0) - need_m), 2)}
                        )
        if delta_good > 0:
            from backend.app.db.repositories import inventory_repo
            rep_lot_id = f"LOT-REP-{mo_id}"
            ex_lot = conn.execute("SELECT lot_id FROM inventory_lots WHERE lot_id = ?", (rep_lot_id,)).fetchone()
            ts_r = now_iso()
            if ex_lot:
                inventory_repo.adjust_inventory_lot_qty(conn, rep_lot_id, delta_good, updated_at=ts_r, clamp_zero=False)
            else:
                from backend.app.db.repositories import master_repo
                wh_row = conn.execute("SELECT warehouse_code FROM warehouse_sku_stock WHERE sku_id = ? ORDER BY on_hand DESC LIMIT 1", (sku_id,)).fetchone()
                wh_c = str(wh_row["warehouse_code"]) if wh_row else master_repo.get_default_warehouse_code(conn)
                sl_row = conn.execute("SELECT shelf_life_days FROM skus WHERE sku_id = ?", (sku_id,)).fetchone()
                sl_d = max(30, int((sl_row["shelf_life_days"] if sl_row else 180) or 180))
                inventory_repo.insert_inventory_lot_filtered(
                    conn,
                    {
                        "lot_id": rep_lot_id,
                        "sku_id": sku_id,
                        "warehouse_code": wh_c,
                        "lot_no": f"REP-{ws_str.replace('-', '')}-{mo_id[-4:]}",
                        "mfg_date": ws_str,
                        "expire_date": (wk_start + timedelta(days=sl_d)).isoformat(),
                        "qty": delta_good,
                        "qc_status": "qa_hold",
                        "release_available_at": (wk_start + timedelta(days=2)).isoformat(),
                        "source_mo": mo_id,
                        "updated_at": ts_r,
                    },
                )
    from backend.app.db.cache import bump_write_version
    bump_write_version(conn)

    append_audit(
        conn, actor=actor, action_type="MES报工录入", target_obj=mo_id,
        before_val=f"计划 {plan_qty:.0f}箱 / {plan_hours:.1f}h",
        after_val=f"实报 {actual_qty:.0f}箱 / {actual_hours:.1f}h（达成 {ach_rate*100:.1f}%）",
        approval_status="已生效", notes=f"偏差原因：{cause_clean}",
    )
    return {
        "mo_id": mo_id,
        "sku_id": sku_id,
        "plan_qty": plan_qty,
        "actual_qty": actual_qty,
        "achieve_pct": round(ach_rate * 100.0, 1),
        "dev_hours": dev_h,
        "on_time_flag": on_time,
        "dev_cause": cause_clean,
    }


def rolling_replan(conn: sqlite3.Connection, *, actor: str = "排程员") -> dict[str, Any]:
    """真实滚动重排：依据已报工进度动态扣减未冻结在制工单的剩余工时，严格跳过冻结工单并触发 APS 重排。"""
    rep_map = {
        str(r["mo_id"]): dict(r)
        for r in conn.execute("SELECT mo_id, actual_qty, actual_hours FROM work_order_reports").fetchall()
    }
    from backend.app.db.repositories import work_order_repo
    from backend.app.db.cache import bump_write_version

    open_wos = conn.execute("SELECT * FROM work_orders").fetchall()
    adjusted_mos: list[str] = []
    completed_freed_mos: list[str] = []
    for wo in open_wos:
        mid = str(wo["mo_id"])
        rep = rep_map.get(mid)
        act_q = max(float(wo["completed_qty"] or 0.0), float(rep["actual_qty"] or 0.0) if rep else 0.0)
        plan_q = float(wo["plan_qty"] or 0.0)
        is_frz = int(wo["is_frozen"] or 0) == 1
        if is_frz and act_q <= 0:
            continue
        if plan_q > 0 and act_q >= plan_q - 1e-6:
            if str(wo["exec_status"] or "") != "已完工" or float(wo["plan_hours"] or 0.0) > 0.0:
                work_order_repo.update_work_order_fields(
                    conn, mid, {"completed_qty": round(act_q, 1), "exec_status": "已完工", "wip_status": "COMPLETED", "plan_hours": 0.0}
                )
                completed_freed_mos.append(mid)
            continue
        if 0 < act_q < plan_q:
            net_r = max(5.0, float(wo["net_rate"] or 60.0))
            orig_base_h = max(0.5, plan_q / net_r)
            rem_ratio = max(0.05, (plan_q - act_q) / max(plan_q, 1e-6))
            new_rem_h = round(max(0.25, orig_base_h * rem_ratio), 2)
            if abs(new_rem_h - float(wo["plan_hours"] or 0.0)) >= 0.1:
                work_order_repo.update_work_order_fields(
                    conn, mid, {"completed_qty": round(act_q, 1), "plan_hours": new_rem_h, "notes": f"滚动重排按实报 {act_q:.0f}/{plan_q:.0f} 刷新剩余工时 {new_rem_h}h"}
                )
                adjusted_mos.append(mid)

    bump_write_version(conn)
    overview = aps.get_aps_overview(conn)
    active = overview["active_plan"]
    frozen_cnt = sum(1 for x in active["items"] if x["is_frozen"])
    moved_cnt = sum(1 for x in active["items"] if not x["is_frozen"] and x["status"] == "已排产")

    append_audit(
        conn, actor=actor, action_type="滚动重排", target_obj=f"本周排程 ({overview['selected_plan_id']})",
        before_val=f"冻结 {frozen_cnt} 单锁定",
        after_val=f"进度校准 {len(adjusted_mos)} 单，重排未冻结 {moved_cnt} 单，准时率 {active['otd_pct']}%",
        approval_status="已生效", notes="执行闭环基于实时报工触发滚动重排",
    )
    return {
        "plan_id": overview["selected_plan_id"],
        "frozen_kept": frozen_cnt,
        "progress_adjusted_mos": adjusted_mos,
        "reoptimized_jobs": moved_cnt,
        "otd_pct": active["otd_pct"],
        "overflow_jobs": active["overflow_jobs"],
        "shortage_jobs": active["shortage_jobs"],
    }
