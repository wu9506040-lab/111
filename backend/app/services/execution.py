"""执行闭环引擎：MES 报工实绩 vs 计划对照、工时损失归因、偏差回流配置与滚动重排。"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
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
    conn.execute(
        "UPDATE production_lines SET net_rate = ?, eff_ratio = ? WHERE line_code = ?",
        (target_rate, new_eff, line_code),
    )
    # 仅校准当前计划周及未来周历，冻结保护全部历史周历记录不被篡改
    conn.execute(
        """
        UPDATE line_weekly_calendar
        SET net_rate = ?, eff_ratio = ?, effective_cap = ROUND(available_hours * ?, 1)
        WHERE line_code = ? AND week_start >= ?
        """,
        (target_rate, new_eff, target_rate, line_code, cur_wk),
    )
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
        # 回写换线矩阵标准值（增加 5 分钟以贴近实测）
        row = conn.execute("SELECT duration_min FROM changeover_matrix WHERE scenario = '同品类换 SKU'").fetchone()
        old_v = float(row["duration_min"]) if row else 15.0
        new_v = round(old_v + 5.0, 1)
        conn.execute("UPDATE changeover_matrix SET duration_min = ? WHERE scenario = '同品类换 SKU'", (new_v,))
        action_summary = f"同品类换 SKU 标准耗时由 {old_v:.0f} 分钟校准为 {new_v:.0f} 分钟"
    elif cat == "设备":
        # 动态定位达成率最低/设备偏差最大的产线与本周周日作为点检窗口（零硬编码 L4 / 2026-12-13）
        ov = get_execution_overview(conn)
        worst = min(ov["line_performance"], key=lambda x: x["achieve_pct"]) if ov["line_performance"] else None
        target_lc = str(worst["line_code"]) if worst else ""
        target_ln = str(worst["line_name"]) if worst else target_lc
        wk_start = aps._resolve_plan_week_start(conn)
        check_day = (wk_start + timedelta(days=6)).isoformat()
        conn.execute(
            """
            INSERT INTO downtime_events (line_code, down_type, start_date, end_date, impact_h, reason, is_planned, approver, notes)
            VALUES (?, '预防性点检', ?, ?, 2.0, ?, '是', ?, '执行闭环自动回流')
            """,
            (target_lc, check_day, check_day, f"依据 {cause_code} 设备故障归因新增预防点检窗口", actor),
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
    on_time = "是" if ach_rate >= 0.95 else "否"
    on_time_label = "准时" if on_time == "是" else "延期"
    cause_clean = dev_cause.strip() or ("正常" if on_time == "是" else "待归因")

    conn.execute(
        """
        INSERT INTO work_order_reports
        (mo_id, sku_id, sku_name, line_code, line_name, week_start, week_end,
         plan_hours, actual_hours, dev_hours, plan_qty, actual_qty, achieve_rate,
         dev_cause, on_time_flag, on_time_label, notes)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(mo_id) DO UPDATE SET
            actual_hours = excluded.actual_hours,
            dev_hours = excluded.dev_hours,
            actual_qty = excluded.actual_qty,
            achieve_rate = excluded.achieve_rate,
            dev_cause = excluded.dev_cause,
            on_time_flag = excluded.on_time_flag,
            on_time_label = excluded.on_time_label,
            notes = excluded.notes
        """,
        (
            mo_id, sku_id, sku_name, line_code, line_name, ws_str, we_str,
            plan_hours, actual_hours, dev_h, plan_qty, actual_qty, ach_rate,
            cause_clean, on_time, on_time_label, f"实时报工({actor} · {now_iso()[:16]})",
        ),
    )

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
    open_wos = conn.execute("SELECT * FROM work_orders").fetchall()
    adjusted_mos: list[str] = []
    for wo in open_wos:
        if int(wo["is_frozen"]) == 1:
            continue
        mid = str(wo["mo_id"])
        rep = rep_map.get(mid)
        if rep is None:
            continue
        plan_q = float(wo["plan_qty"] or 0.0)
        act_q = float(rep["actual_qty"] or 0.0)
        if 0 < act_q < plan_q:
            rem_ratio = max(0.15, (plan_q - act_q) / max(plan_q, 1e-6))
            new_rem_h = round(max(0.5, float(wo["plan_hours"] or 1.0) * rem_ratio), 2)
            if abs(new_rem_h - float(wo["plan_hours"] or 0.0)) >= 0.1:
                from backend.app.db.repositories import work_order_repo
                work_order_repo.update_work_order_fields(
                    conn, mid, {"plan_hours": new_rem_h, "notes": f"滚动重排按实报 {act_q:.0f}/{plan_q:.0f} 刷新剩余工时 {new_rem_h}h"}
                )
                adjusted_mos.append(mid)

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
