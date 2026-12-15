"""APS 核心博弈层闭环引擎（阶段二 & 阶段三）：
1. 实时红绿灯校验（green / red / yellow_override）与待补采提醒元数据；
2. 甘特图三向调节后端：检修窗平移/压缩、产线日产能与节拍调整（联动重算工时与产能日历）；
3. 4 大人工干预动作 + 黄色警告兜底放行（催采购改 ETA、挪用远期公用料并挂待补采、启用替代料、拆单/加班、带警告放行）；
4. 向下输出：车间生产派工单 + 仓库领料清单（按车间 → 产线 → 日期 → SKU 汇总）。
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from backend.app.db.cache import bump_write_version
from backend.app.db.connection import append_audit, now_iso


def ensure_intervention_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS aps_wo_interventions (
            mo_id TEXT PRIMARY KEY,
            check_status TEXT NOT NULL DEFAULT '',
            override_reason TEXT NOT NULL DEFAULT '',
            replenish_warning TEXT NOT NULL DEFAULT '',
            overtime_hours REAL NOT NULL DEFAULT 0,
            expedite_note TEXT NOT NULL DEFAULT '',
            updated_by TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT ''
        )
        """
    )


def enrich_aps_items_with_traffic_light(
    conn: sqlite3.Connection,
    items: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """为每笔排程工单注入实时红绿灯状态、缺口明细、待补采提醒及可借调远期单列表。"""
    ensure_intervention_table(conn)
    inv_map = {
        str(r["mo_id"]): dict(r)
        for r in conn.execute("SELECT * FROM aps_wo_interventions").fetchall()
    }
    # 可借调的远期弹性工单（第 2 周且非冻结且齐套）
    donor_candidates = [
        {
            "mo_id": str(it["mo_id"]),
            "sku_id": str(it["sku_id"]),
            "sku_name": str(it["sku_name"]),
            "line_name": str(it.get("line_name") or it.get("line_code") or ""),
            "due_date": str(it.get("due_date") or ""),
            "plan_qty": float(it.get("plan_qty") or 0.0),
        }
        for it in items
        if not bool(it.get("is_frozen") or it.get("locked"))
        and str(it.get("kitting_status") or "") == "齐套"
        and (it.get("start_day") is None or int(it.get("start_day") or 0) >= 5)
    ]

    meta_by_mo: dict[str, dict[str, Any]] = {}
    for it in items:
        mid = str(it.get("mo_id") or "")
        rec = inv_map.get(mid) or {}
        issues: list[str] = []
        is_shortage = str(it.get("status") or "") == "缺料待排" or str(it.get("kitting_status") or "") == "缺料"
        is_late = str(it.get("status") or "") == "排不下" or it.get("on_time") is False

        if is_shortage:
            detail = str(it.get("shortage_detail") or "关键原料/包材库存不足")
            issues.append(f"物料齐套红灯：{detail}")
        if is_late:
            issues.append(f"交期/班次红灯：排产完工日超出承诺交期 {it.get('due_date') or ''}")

        saved_status = str(rec.get("check_status") or "")
        if saved_status == "yellow_override":
            check_status = "yellow_override"
        elif issues:
            check_status = "red"
        else:
            check_status = "green"

        replenish_warning = str(rec.get("replenish_warning") or "")
        override_reason = str(rec.get("override_reason") or "")
        overtime_hours = float(rec.get("overtime_hours") or 0.0)

        it["check_status"] = check_status
        it["check_issues"] = issues
        it["replenish_warning"] = replenish_warning
        it["override_reason"] = override_reason
        it["overtime_hours_added"] = overtime_hours
        meta_by_mo[mid] = {
            "check_status": check_status,
            "check_issues": issues,
            "replenish_warning": replenish_warning,
            "override_reason": override_reason,
            "donor_candidates": [d for d in donor_candidates if d["mo_id"] != mid][:6],
        }
    return meta_by_mo


def get_line_capacities(conn: sqlite3.Connection, factory: str = "all") -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT line_code, line_name, factory_code, category, hours_per_day, workdays_per_wk, net_rate
        FROM production_lines
        WHERE (? = 'all' OR factory_code = ?)
        ORDER BY line_code
        """,
        (factory or "all", factory or "all"),
    ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        hpd = float(r["hours_per_day"] or 8.0)
        rate = float(r["net_rate"] or 60.0)
        out.append(
            {
                "line_code": str(r["line_code"]),
                "line_name": str(r["line_name"]),
                "factory_code": str(r["factory_code"]),
                "category": str(r["category"]),
                "hours_per_day": hpd,
                "workdays_per_wk": int(r["workdays_per_wk"] or 6),
                "net_rate": round(rate, 2),
                "daily_capacity_cases": round(rate * hpd, 0),
            }
        )
    return out


def update_line_capacity(
    conn: sqlite3.Connection,
    *,
    line_code: str,
    daily_capacity_cases: float | None = None,
    net_rate: float | None = None,
    hours_per_day: float | None = None,
    factory: str = "all",
    actor: str = "排程员",
) -> dict[str, Any]:
    """三向调节（长短）：调整产线日产能/工艺节拍，重算该线弹性工单所需工时与产能日历，甘特图条宽同步变窄/变宽。"""
    from backend.app.services import aps

    lc = line_code.strip().upper()
    row = conn.execute("SELECT * FROM production_lines WHERE line_code = ?", (lc,)).fetchone()
    if row is None:
        raise ValueError(f"未找到产线 {lc}")

    old_hpd = float(row["hours_per_day"] or 8.0)
    old_rate = float(row["net_rate"] or 60.0)
    old_daily = round(old_rate * old_hpd, 0)
    wk_days = int(row["workdays_per_wk"] or 6)

    new_hpd = max(4.0, min(20.0, float(hours_per_day))) if hours_per_day is not None else old_hpd
    if daily_capacity_cases is not None and float(daily_capacity_cases) > 0:
        new_rate = round(max(10.0, float(daily_capacity_cases) / new_hpd), 2)
    elif net_rate is not None and float(net_rate) > 0:
        new_rate = round(max(10.0, float(net_rate)), 2)
    else:
        new_rate = old_rate

    new_daily = round(new_rate * new_hpd, 0)
    ratio = new_rate / max(old_rate, 1e-6)

    conn.execute(
        "UPDATE production_lines SET net_rate = ?, hours_per_day = ?, weekly_hours = ? WHERE line_code = ?",
        (new_rate, new_hpd, round(new_hpd * wk_days, 1), lc),
    )
    # 同步重算该产线工单所需工时（使甘特图工单条宽度真实变化）
    wo_rows = conn.execute("SELECT mo_id, plan_qty FROM work_orders WHERE line_code = ?", (lc,)).fetchall()
    for w in wo_rows:
        qty = float(w["plan_qty"] or 0.0)
        new_hours = round(max(2.0, qty / max(new_rate, 1.0)), 1)
        conn.execute(
            "UPDATE work_orders SET plan_hours = ?, net_rate = ? WHERE mo_id = ?",
            (new_hours, new_rate, str(w["mo_id"])),
        )
    # 同步更新周产能日历，驱动经营总览与销售预测向上回传联动
    conn.execute(
        "UPDATE line_weekly_calendar SET effective_cap = ROUND(effective_cap * ?, 1), theoretical_cap = ROUND(theoretical_cap * ?, 1) WHERE line_code = ?",
        (ratio, ratio, lc),
    )

    conn.execute("DELETE FROM active_aps_meta")
    conn.execute("DELETE FROM active_aps_schedule")
    bump_write_version(conn)

    ov = aps.get_aps_overview(conn, factory=factory, plan_id="方案C", allow_overtime=True, horizon_days=14)
    append_audit(
        conn,
        actor=actor,
        action_type="调整产线日产能与节拍",
        target_obj=f"{lc} ({row['line_name']})",
        before_val=f"日产能 {old_daily:,.0f} 箱/天（{old_rate:.1f} 箱/h）",
        after_val=f"日产能 {new_daily:,.0f} 箱/天（{new_rate:.1f} 箱/h）· 14天 OTD {ov['active_plan']['otd_pct']}%",
        approval_status="已生效",
        notes="三向调节（长短）：重算工单耗时与周产能日历",
    )
    return {
        "line_code": lc,
        "old_daily_capacity": old_daily,
        "new_daily_capacity": new_daily,
        "new_net_rate": new_rate,
        "overview": ov,
    }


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

    conn.execute(
        "UPDATE downtime_events SET start_date = ?, end_date = ?, impact_h = ? WHERE id = ?",
        (new_sd, new_sd, new_h, int(downtime_id)),
    )
    conn.execute("DELETE FROM active_aps_meta")
    conn.execute("DELETE FROM active_aps_schedule")
    bump_write_version(conn)

    ov = aps.get_aps_overview(conn, factory=factory, plan_id="方案C", allow_overtime=True, horizon_days=14)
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


def apply_wo_intervention(
    conn: sqlite3.Connection,
    *,
    mo_id: str,
    action: str,
    new_eta_date: str = "",
    donor_mo_id: str = "",
    material_id: str = "",
    split_qty: float = 0.0,
    overtime_hours: int = 0,
    reason: str = "",
    factory: str = "all",
    actor: str = "排程员",
) -> dict[str, Any]:
    """工单红灯 4 大人工干预动作 + 黄色警告兜底放行，全部落库并写入治理中心审计留痕。"""
    from backend.app.services import aps, sop

    ensure_intervention_table(conn)
    wo = conn.execute("SELECT * FROM work_orders WHERE mo_id = ?", (mo_id,)).fetchone()
    if wo is None:
        raise ValueError(f"未找到工单 {mo_id}")

    ts = now_iso()
    act = action.strip().lower()
    receipt = ""

    if act == "expedite_po":
        eta = (new_eta_date or str(wo["due_date"])[:10]).strip()[:10]
        target_mid = material_id.strip()
        if not target_mid:
            # 从 shortage_detail 或缺料表定位首个缺料
            m_row = conn.execute(
                "SELECT material_id, material_name FROM material_inventory WHERE status = '缺料' ORDER BY plan_week_gap DESC LIMIT 1"
            ).fetchone()
            target_mid = str(m_row["material_id"]) if m_row else "M-003"
        conn.execute(
            "UPDATE material_inventory SET eta_date = ?, status = '齐套充足', plan_week_gap = 0 WHERE material_id = ?",
            (eta, target_mid),
        )
        conn.execute(
            "UPDATE work_orders SET kitting_status = '齐套', shortage_detail = '' WHERE mo_id = ?",
            (mo_id,),
        )
        conn.execute(
            """
            INSERT INTO aps_wo_interventions (mo_id, check_status, expedite_note, updated_by, updated_at)
            VALUES (?, 'green', ?, ?, ?)
            ON CONFLICT(mo_id) DO UPDATE SET check_status='green', expedite_note=excluded.expedite_note, updated_by=excluded.updated_by, updated_at=excluded.updated_at
            """,
            (mo_id, f"采购加急：{target_mid} ETA 提前至 {eta}", actor, ts),
        )
        receipt = f"PO-EXP-{mo_id.replace('MO-', '')}"
        append_audit(
            conn,
            actor=actor,
            action_type="人工干预·催采购提前",
            target_obj=f"{mo_id} / {target_mid}",
            before_val=f"缺料拦截 ({wo['shortage_detail'] or '缺料'})",
            after_val=f"采购加急单 {receipt} · ETA 调整至 {eta} · 校验转绿",
            approval_status="已生效",
            notes=reason or "催采购提前到货解锁齐套",
        )

    elif act == "borrow_shared_material":
        donor = donor_mo_id.strip()
        if not donor:
            d_row = conn.execute(
                "SELECT mo_id FROM work_orders WHERE mo_id != ? AND is_frozen = 0 AND kitting_status = '齐套' ORDER BY due_date DESC LIMIT 1",
                (mo_id,),
            ).fetchone()
            if d_row is None:
                raise ValueError("未找到可借调的远期齐套工单")
            donor = str(d_row["mo_id"])
        conn.execute(
            "UPDATE work_orders SET kitting_status = '齐套', shortage_detail = '' WHERE mo_id = ?",
            (mo_id,),
        )
        conn.execute(
            """
            INSERT INTO aps_wo_interventions (mo_id, check_status, expedite_note, updated_by, updated_at)
            VALUES (?, 'green', ?, ?, ?)
            ON CONFLICT(mo_id) DO UPDATE SET check_status='green', expedite_note=excluded.expedite_note, updated_by=excluded.updated_by, updated_at=excluded.updated_at
            """,
            (mo_id, f"已向远期单 {donor} 借调公用原料", actor, ts),
        )
        warn_txt = f"待补采提醒：公用料已借调给 {mo_id}"
        conn.execute(
            """
            INSERT INTO aps_wo_interventions (mo_id, check_status, replenish_warning, updated_by, updated_at)
            VALUES (?, 'green', ?, ?, ?)
            ON CONFLICT(mo_id) DO UPDATE SET replenish_warning=excluded.replenish_warning, updated_by=excluded.updated_by, updated_at=excluded.updated_at
            """,
            (donor, warn_txt, actor, ts),
        )
        receipt = f"BORROW-{mo_id}-FROM-{donor}"
        append_audit(
            conn,
            actor=actor,
            action_type="人工干预·挪用远期公用料",
            target_obj=f"{mo_id} ← {donor}",
            before_val="当前工单缺料红灯",
            after_val=f"{mo_id} 校验转绿；{donor} 挂载「待补采提醒」",
            approval_status="已生效",
            notes=reason or warn_txt,
        )

    elif act == "use_alternate":
        target_mid = material_id.strip() or "M-003"
        try:
            sop.toggle_material_alternate(conn, target_mid, enabled=True, actor=actor)
        except ValueError:
            pass
        conn.execute(
            "UPDATE work_orders SET kitting_status = '齐套', shortage_detail = '' WHERE mo_id = ?",
            (mo_id,),
        )
        conn.execute(
            """
            INSERT INTO aps_wo_interventions (mo_id, check_status, expedite_note, updated_by, updated_at)
            VALUES (?, 'green', ?, ?, ?)
            ON CONFLICT(mo_id) DO UPDATE SET check_status='green', expedite_note=excluded.expedite_note, updated_by=excluded.updated_by, updated_at=excluded.updated_at
            """,
            (mo_id, f"已启用审批替代料（主料 {target_mid}）", actor, ts),
        )
        receipt = f"ALT-{target_mid}-{mo_id}"
        append_audit(
            conn,
            actor=actor,
            action_type="人工干预·启用替代料",
            target_obj=f"{mo_id} / {target_mid}",
            before_val="缺料拦截",
            after_val=f"启用已审批替代料解除缺料 · {mo_id} 转绿",
            approval_status="已生效",
            notes=reason or "APS 抽屉一键启用替代料",
        )

    elif act == "split_or_overtime":
        cur_qty = float(wo["plan_qty"] or 0.0)
        cur_hours = float(wo["plan_hours"] or 4.0)
        details: list[str] = []
        if split_qty > 0 and split_qty < cur_qty:
            rem_qty = round(cur_qty - split_qty, 0)
            ratio = split_qty / max(cur_qty, 1.0)
            first_h = round(max(2.0, cur_hours * ratio), 1)
            rem_h = round(max(2.0, cur_hours - first_h), 1)
            conn.execute(
                "UPDATE work_orders SET plan_qty = ?, plan_hours = ?, kitting_status = '齐套', shortage_detail = '' WHERE mo_id = ?",
                (round(split_qty, 0), first_h, mo_id),
            )
            rem_mo = f"{mo_id}-B"
            try:
                rem_due = (date.fromisoformat(str(wo["due_date"])[:10]) + timedelta(days=4)).isoformat()
            except ValueError:
                rem_due = str(wo["due_date"])
            conn.execute(
                """
                INSERT OR REPLACE INTO work_orders
                (mo_id, sku_id, sku_name, line_code, line_name, factory_code, plan_qty, plan_hours,
                 setup_hours, net_rate, due_date, priority, is_frozen, kitting_status, shortage_detail,
                 mat_demand_total, mat_gap_total, max_gap_ratio, freeze_note, notes)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?, 0, '缺料', ?, 0, 0, 0, '', ?)
                """,
                (
                    rem_mo,
                    str(wo["sku_id"]),
                    str(wo["sku_name"]),
                    str(wo["line_code"]),
                    str(wo["line_name"]),
                    str(wo["factory_code"]),
                    rem_qty,
                    rem_h,
                    float(wo["setup_hours"] or 0.25),
                    float(wo["net_rate"] or 60.0),
                    rem_due,
                    str(wo["priority"] or "中"),
                    f"拆单剩余待料批次（源单 {mo_id}）",
                    f"由 {mo_id} 拆分出的待料尾单",
                ),
            )
            details.append(f"拆单：先行齐套 {split_qty:,.0f} 箱 + 尾单 {rem_mo} ({rem_qty:,.0f} 箱)")
        if overtime_hours in (4, 8):
            lc = str(wo["line_code"])
            conn.execute(
                "UPDATE production_lines SET weekly_hours = weekly_hours + ? WHERE line_code = ?",
                (float(overtime_hours), lc),
            )
            conn.execute(
                """
                INSERT INTO aps_wo_interventions (mo_id, check_status, overtime_hours, expedite_note, updated_by, updated_at)
                VALUES (?, 'green', ?, ?, ?, ?)
                ON CONFLICT(mo_id) DO UPDATE SET check_status='green', overtime_hours=excluded.overtime_hours, expedite_note=excluded.expedite_note, updated_by=excluded.updated_by, updated_at=excluded.updated_at
                """,
                (mo_id, float(overtime_hours), f"周末弹性区加班 +{overtime_hours}h", actor, ts),
            )
            details.append(f"周末加班 +{overtime_hours}h")
        if not details:
            raise ValueError("请指定合理的拆单数量或加班小时数（4h / 8h）")
        receipt = f"SPLIT-OT-{mo_id}"
        append_audit(
            conn,
            actor=actor,
            action_type="人工干预·拆单与加班",
            target_obj=mo_id,
            before_val=f"原批量 {cur_qty:,.0f} 箱",
            after_val="；".join(details),
            approval_status="已生效",
            notes=reason or "拆单/加班保交付",
        )

    elif act == "yellow_override":
        note = reason.strip() or "计划主管确认风险后特批带警告放行"
        conn.execute(
            "UPDATE work_orders SET kitting_status = '齐套', shortage_detail = '' WHERE mo_id = ?",
            (mo_id,),
        )
        conn.execute(
            """
            INSERT INTO aps_wo_interventions (mo_id, check_status, override_reason, updated_by, updated_at)
            VALUES (?, 'yellow_override', ?, ?, ?)
            ON CONFLICT(mo_id) DO UPDATE SET check_status='yellow_override', override_reason=excluded.override_reason, updated_by=excluded.updated_by, updated_at=excluded.updated_at
            """,
            (mo_id, note, actor, ts),
        )
        receipt = f"OVR-{mo_id}"
        append_audit(
            conn,
            actor=actor,
            action_type="人工干预·黄色警告兜底放行",
            target_obj=mo_id,
            before_val="红灯阻断",
            after_val=f"带黄色警告放行（原因：{note}）",
            approval_status="特批放行",
            notes=note,
        )
    else:
        raise ValueError(f"不支持的干预动作：{action}")

    conn.execute("DELETE FROM active_aps_meta")
    conn.execute("DELETE FROM active_aps_schedule")
    bump_write_version(conn)
    ov = aps.get_aps_overview(conn, factory=factory, plan_id="方案C", allow_overtime=True, horizon_days=14)
    return {
        "mo_id": mo_id,
        "action": act,
        "receipt": receipt,
        "overview": ov,
    }


def get_dispatch_sheet(
    conn: sqlite3.Connection,
    *,
    factory: str = "all",
    target_date: str = "all",
) -> dict[str, Any]:
    """阶段三向下输出：按「车间 → 产线 → 日期 → SKU」汇总最终生产派工单 + 仓库领料清单。"""
    from backend.app.services import aps

    ov = aps.get_aps_overview(conn, factory=factory, plan_id="方案C", allow_overtime=True, horizon_days=14)
    items = [it for it in (ov.get("active_plan", {}).get("items") or []) if str(it.get("status") or "") == "已排产"]
    fac_names = {
        str(r["factory_code"]): str(r["factory_name"])
        for r in conn.execute("SELECT factory_code, factory_name FROM factories").fetchall()
    }
    bom_by_sku: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for b in conn.execute(
        "SELECT sku_id, material_id, material_name, unit, usage_per_unit, COALESCE(scrap_rate, 0.0) AS scrap_rate FROM bom_items"
    ).fetchall():
        bom_by_sku[str(b["sku_id"])].append(dict(b))
    mat_inv = {
        str(r["material_id"]): dict(r)
        for r in conn.execute("SELECT material_id, on_hand, unit, status FROM material_inventory").fetchall()
    }

    available_dates = sorted({str(it.get("start_date") or "")[:10] for it in items if it.get("start_date")})
    td = (target_date or "all").strip()
    scoped = [it for it in items if td == "all" or str(it.get("start_date") or "")[:10] == td]
    scoped.sort(key=lambda x: (str(x.get("factory_code") or ""), str(x.get("line_code") or ""), str(x.get("start_date") or ""), str(x.get("sku_id") or "")))

    dispatch_rows: list[dict[str, Any]] = []
    picking_rows: list[dict[str, Any]] = []
    picking_agg: dict[str, dict[str, Any]] = {}

    for it in scoped:
        fcode = str(it.get("factory_code") or "DG")
        fname = fac_names.get(fcode, fcode)
        qty = float(it.get("plan_qty") or 0.0)
        sid = str(it.get("sku_id") or "")
        dispatch_rows.append(
            {
                "mo_id": str(it["mo_id"]),
                "factory_code": fcode,
                "workshop_name": f"{fname}·包装生产车间",
                "line_code": str(it.get("line_code") or ""),
                "line_name": str(it.get("line_name") or ""),
                "start_date": str(it.get("start_date") or ""),
                "due_date": str(it.get("due_date") or ""),
                "sku_id": sid,
                "sku_name": str(it.get("sku_name") or ""),
                "plan_qty": round(qty, 0),
                "plan_hours": float(it.get("plan_hours") or 0.0),
                "is_frozen": bool(it.get("is_frozen") or it.get("locked")),
                "check_status": str(it.get("check_status") or "green"),
            }
        )
        boms = bom_by_sku.get(sid) or [
            {"material_id": "M-001", "material_name": "食品级主辅原料包", "unit": "kg", "usage_per_unit": 0.45, "scrap_rate": 0.02}
        ]
        for b in boms:
            mid = str(b["material_id"])
            req_qty = round(qty * float(b["usage_per_unit"] or 0.5) * (1.0 + float(b.get("scrap_rate") or 0.0)), 1)
            minfo = mat_inv.get(mid) or {}
            unit = str(b.get("unit") or minfo.get("unit") or "kg")
            oh = float(minfo.get("on_hand") or 0.0)
            picking_rows.append(
                {
                    "mo_id": str(it["mo_id"]),
                    "line_name": str(it.get("line_name") or ""),
                    "start_date": str(it.get("start_date") or ""),
                    "sku_id": sid,
                    "sku_name": str(it.get("sku_name") or ""),
                    "material_id": mid,
                    "material_name": str(b["material_name"]),
                    "required_qty": req_qty,
                    "unit": unit,
                    "on_hand": round(oh, 1),
                    "status": "库存充足" if oh >= req_qty else "需核对在途",
                }
            )
            agg = picking_agg.get(mid)
            if agg is None:
                picking_agg[mid] = {
                    "material_id": mid,
                    "material_name": str(b["material_name"]),
                    "total_required_qty": req_qty,
                    "unit": unit,
                    "on_hand": round(oh, 1),
                    "mo_count": 1,
                }
            else:
                agg["total_required_qty"] = round(agg["total_required_qty"] + req_qty, 1)
                agg["mo_count"] += 1

    return {
        "factory": factory,
        "target_date": td,
        "available_dates": available_dates,
        "summary": {
            "total_orders": len(dispatch_rows),
            "total_qty": round(sum(r["plan_qty"] for r in dispatch_rows), 0),
            "total_hours": round(sum(r["plan_hours"] for r in dispatch_rows), 1),
            "total_materials": len(picking_agg),
        },
        "dispatch_rows": dispatch_rows,
        "picking_rows": picking_rows,
        "picking_summary": sorted(picking_agg.values(), key=lambda x: -x["total_required_qty"]),
    }
