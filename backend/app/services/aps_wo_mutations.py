"""APS 闭环工单变更引擎（从 aps_closed_loop.py 抽离，零循环导入、零直写表）。

覆盖：解冻工单、甘特拖拽改线/改期、工单改量/锁定、SKU-产线节拍更新、受控建单、取消、拆单、合单。
"""

from __future__ import annotations

import re
import sqlite3
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from backend.app.db.cache import bump_write_version
from backend.app.db.connection import append_audit, now_iso
from backend.app.db.repositories import (
    aps_schedule_repo,
    capacity_repo,
    inventory_repo,
    mfg_engineering_repo,
    work_order_repo,
)
import logging
_LOG = logging.getLogger(__name__)


def unfreeze_work_order(
    conn: sqlite3.Connection,
    *,
    mo_id: str,
    reason: str,
    factory: str = "all",
    horizon_days: int = 14,
    actor: str = "排程主管",
    deps: dict[str, Any],
) -> dict[str, Any]:
    """主管授权单笔工单临时解冻：允许该工单解除前 N 天冻结区限制并支持拖拽改排，完整落库并记审计。"""
    _refresh_aps_after_mutation = deps["_refresh_aps_after_mutation"]
    _snapshot_before_aps_mutation = deps["_snapshot_before_aps_mutation"]
    ensure_intervention_table = deps["ensure_intervention_table"]
    from backend.app.services import aps

    ensure_intervention_table(conn)
    reason_clean = str(reason or "").strip()
    if not reason_clean:
        raise ValueError("临时解冻必须填写非空授权原因")

    wo = conn.execute("SELECT * FROM work_orders WHERE mo_id = ?", (mo_id,)).fetchone()
    if wo is None:
        raise ValueError(f"未找到工单：{mo_id}")

    snap_id = _snapshot_before_aps_mutation(conn, f"主管授权临时解冻：{mo_id}", mo_id, actor)
    note_txt = f"主管授权临时解冻（{actor}）：{reason_clean}"
    work_order_repo.update_work_order_fields(
        conn, mo_id, {"is_frozen": 0, "supervisor_unfrozen": 1, "freeze_note": note_txt}
    )
    ov = _refresh_aps_after_mutation(conn, factory=factory, horizon_days=horizon_days)
    append_audit(
        conn,
        actor=actor,
        action_type="主管授权临时解冻",
        target_obj=f"{mo_id} ({wo['sku_name']})",
        before_val=f"冻结保护（is_frozen={int(wo['is_frozen'] or 0)}）",
        after_val=f"已授权临时解冻（supervisor_unfrozen=1，可拖拽改排）· 快照 {snap_id}",
        approval_status="已授权",
        notes=reason_clean,
    )
    return {
        "mo_id": mo_id,
        "unfrozen": True,
        "supervisor_unfrozen": True,
        "reason": reason_clean,
        "actor": actor,
        "snapshot_id": snap_id,
        "overview": ov,
    }


def drag_move_work_order(
    conn: sqlite3.Connection,
    *,
    mo_id: str,
    target_line_code: str,
    target_start_date: str,
    target_due_date: str | None = None,
    target_start_hour: float | None = None,
    factory: str = "all",
    actor: str = "排程员",
    deps: dict[str, Any],
) -> dict[str, Any]:
    """甘特图精细班次拖拽改期 / 跨产线换线：支持班次小时级吸附、冻结区/锁单拦截、目标线 SKU 独立节拍重算与瓶颈超载冲突实时告警。"""
    _refresh_aps_after_mutation = deps["_refresh_aps_after_mutation"]
    _snapshot_before_aps_mutation = deps["_snapshot_before_aps_mutation"]
    ensure_intervention_table = deps["ensure_intervention_table"]
    get_sku_line_rates = deps["get_sku_line_rates"]
    from backend.app.services import aps

    ensure_intervention_table(conn)
    wo = conn.execute("SELECT * FROM work_orders WHERE mo_id = ?", (mo_id,)).fetchone()
    if wo is None:
        raise ValueError(f"未找到工单：{mo_id}")

    week_start = aps._resolve_plan_week_start(conn)
    from backend.app.services import planning_policy as _pp_drag

    spol = _pp_drag.get_shared_policy(conn)["policy"]
    freeze_mode = str(spol.get("freeze_mode") or "hybrid")
    allow_gap_insert = bool(spol.get("allow_freeze_gap_insert", False))
    pol = conn.execute("SELECT value_num FROM gov_policies WHERE policy_key = 'aps_freeze_days'").fetchone()
    default_fd = int(spol["freeze_days"]) if spol.get("freeze_days") is not None else 3
    freeze_days = max(0, min(7, int(float(pol["value_num"])))) if (pol and pol["value_num"] is not None) else max(0, default_fd)

    if int(wo["is_locked"] or 0) == 1:
        raise ValueError(f"工单 {mo_id}（{wo['sku_name']}）已被排产员人工锁单，请先解锁后再移动")

    before_ov = aps.get_aps_overview(conn, factory=factory, plan_id="方案C", horizon_days=14)
    before_items = before_ov.get("active_plan", {}).get("items") or []
    cur_item = next((it for it in before_items if str(it.get("mo_id")) == mo_id), None)
    cur_start_day = cur_item.get("start_day") if cur_item else None
    wo_keys = set(wo.keys())
    sup_unfrozen = int(wo["supervisor_unfrozen"] or 0) if "supervisor_unfrozen" in wo_keys else 0
    if aps.is_mo_frozen(
        cur_start_day,
        freeze_days,
        wo["is_frozen"],
        supervisor_unfrozen=sup_unfrozen,
        freeze_mode=freeze_mode,
    ):
        raise ValueError(
            f"工单 {mo_id}（{wo['sku_name']}）处于前 {freeze_days} 天硬冻结区，禁止直接拖拽改排（需主管授权临时解冻）"
        )

    sd_clean = target_start_date.strip()[:10]
    try:
        sd_dt = date.fromisoformat(sd_clean)
    except ValueError as exc:
        raise ValueError(f"目标日期无效：{target_start_date}") from exc
    day_offset = (sd_dt - week_start).days
    block_freeze_drop = (
        day_offset < freeze_days
        and (freeze_mode == "fixed_days" or (freeze_mode == "hybrid" and not allow_gap_insert))
    )
    if block_freeze_drop:
        raise ValueError(
            f"目标日期 {sd_clean} 位于前 {freeze_days} 天硬冻结区（D1–D{freeze_days}），防误触已拦截（如需向冻结期空闲产能槽插单，可在策略中心开启「允许冻结期空闲槽插单」或切为「按工单状态冻结」）"
        )

    t_lc = target_line_code.strip().upper()
    lrow = conn.execute("SELECT * FROM production_lines WHERE line_code = ?", (t_lc,)).fetchone()
    if lrow is None:
        raise ValueError(f"目标产线不存在：{t_lc}")

    # 物料齐套硬约束：优先读取工单实体上已同步的物料 ETA（与 APS 白盒/甘特图同源），再按 BOM 余额复核
    try:
        keys_wo = set(wo.keys())
        eta_entity = str(wo["material_eta_date"] or "")[:10] if "material_eta_date" in keys_wo else ""
        kitting_wo = str(wo["kitting_status"] or "") if "kitting_status" in keys_wo else ""
        usable_entity = str(wo["material_usable_date"] or "")[:10] if "material_usable_date" in keys_wo else ""
        # 仅对「缺料」硬阻断工单执行 ETA 硬钉拦截；部分齐套（缺口≤20%）仍按原规则允许弹性排产
        if kitting_wo == "缺料" and eta_entity and sd_clean < eta_entity:
            raise ValueError(
                f"物料齐套硬约束拦截：工单 {mo_id} 物料最早到货 ETA 为 {eta_entity}，禁止早于到货日开工（目标 {sd_clean} 被拦截）"
            )
        if kitting_wo == "缺料" and usable_entity and sd_clean < usable_entity:
            raise ValueError(
                f"物料质检放行硬约束拦截：工单 {mo_id} 原料到货后须完成待检放行，最早可用日 {usable_entity}（目标 {sd_clean} 被拦截）"
            )
    except ValueError:
        raise
    except Exception as _exc:
        _LOG.debug("ignored non-fatal error in services/aps_wo_mutations.py:168: %s", _exc)
    try:
        need_rows = conn.execute(
            """
            SELECT bi.material_id, bi.material_name, bi.usage_per_unit, COALESCE(bi.scrap_rate, 0) AS scrap_rate,
                   mi.on_hand, mi.eta_date, mi.material_name AS inv_name
            FROM bom_items bi
            LEFT JOIN material_inventory mi ON mi.material_id = bi.material_id
            WHERE bi.sku_id = ?
            """,
            (str(wo["sku_id"]),),
        ).fetchall()
        blocking_eta = ""
        blocking_names: list[str] = []
        plan_qty_chk = float(wo["plan_qty"] or 0.0)
        for nr in need_rows:
            if not nr["eta_date"]:
                continue
            required = float(nr["usage_per_unit"] or 0.0) * plan_qty_chk * (1.0 + float(nr["scrap_rate"] or 0.0))
            on_hand = float(nr["on_hand"] or 0.0)
            if required > on_hand:
                eta_s = str(nr["eta_date"])[:10]
                if eta_s > sd_clean:
                    if eta_s > blocking_eta:
                        blocking_eta = eta_s
                    blocking_names.append(f"{nr['inv_name'] or nr['material_name']}（缺 {required - on_hand:,.1f}，ETA {eta_s}）")
        if blocking_eta and sd_clean < blocking_eta:
            raise ValueError(
                f"物料齐套硬约束拦截：{'、'.join(blocking_names[:3])} 尚未到货，最早可开工日不得早于 ETA {blocking_eta}（禁止左移至 {sd_clean}）"
            )
    except ValueError:
        raise
    except Exception as _exc:
        _LOG.debug("ignored non-fatal error in services/aps_wo_mutations.py:201: %s", _exc)

    before_by_mo = {
        str(it["mo_id"]): (str(it.get("start_date") or ""), str(it.get("end_date") or ""), bool(it.get("on_time", True)))
        for it in before_items
    }

    rates = get_sku_line_rates(conn)
    sid = str(wo["sku_id"])
    old_lc = str(wo["line_code"])
    old_hours = round(float(cur_item.get("plan_hours") if cur_item else (wo["plan_hours"] or 4.0)), 1)
    plan_qty = float(wo["plan_qty"] or 0.0)
    rate_info = rates.get(f"{sid}@{t_lc}")
    if t_lc == old_lc:
        new_rate = round(float(rate_info["net_rate"]) if rate_info else float(wo["net_rate"] or lrow["net_rate"] or 60.0), 1)
        new_hours = round(old_hours, 1)
    else:
        new_rate = round(float(rate_info["net_rate"]) if rate_info else float(lrow["net_rate"] or 60.0), 1)
        new_hours = round(max(0.25, plan_qty / max(new_rate, 1.0)), 2)
    new_due = (target_due_date.strip()[:10] if (target_due_date and target_due_date.strip()) else str(wo["due_date"]))
    snapped_h = round(max(0.0, min(16.0, float(target_start_hour))), 2) if target_start_hour is not None else None

    snap_id = _snapshot_before_aps_mutation(conn, f"拖拽调产：{mo_id} → {t_lc} ({sd_clean})", mo_id, actor)

    work_order_repo.update_work_order_fields(
        conn,
        mo_id,
        {
            "line_code": t_lc,
            "line_name": str(lrow["line_name"]),
            "factory_code": str(lrow["factory_code"]),
            "net_rate": new_rate,
            "plan_hours": new_hours,
            "pinned_start_date": sd_clean,
            "pinned_start_hour": snapped_h,
            "due_date": new_due,
        },
    )
    after_ov = _refresh_aps_after_mutation(conn, factory=factory, horizon_days=14)
    squeezed: list[dict[str, Any]] = []
    moved_item = None
    for it in (after_ov.get("active_plan", {}).get("items") or []):
        mid = str(it["mo_id"])
        if mid == mo_id:
            moved_item = it
            continue
        if mid not in before_by_mo:
            continue
        b_sd, b_ed, b_ot = before_by_mo[mid]
        a_sd, a_ed, a_ot = str(it.get("start_date") or ""), str(it.get("end_date") or ""), bool(it.get("on_time", True))
        if a_sd > b_sd or a_ed > b_ed or (b_ot and not a_ot):
            squeezed.append(
                {
                    "mo_id": mid,
                    "sku_name": str(it.get("sku_name") or ""),
                    "line_code": str(it.get("line_code") or ""),
                    "from_start": b_sd,
                    "to_start": a_sd,
                    "became_late": b_ot and not a_ot,
                }
            )

    conflict_warnings: list[str] = []
    t_ls = next((ls for ls in (after_ov.get("active_plan", {}).get("line_summary") or []) if ls["line_code"] == t_lc), None)
    if t_ls and float(t_ls.get("load_pct") or 0.0) >= 95.0:
        conflict_warnings.append(f"瓶颈超载告警：{t_lc} 负荷已升至 {t_ls['load_pct']}%，建议加班或改派备线")
    if moved_item and moved_item.get("status") == "排不下":
        conflict_warnings.append(f"排不下告警：{mo_id} 在 {t_lc} 产能不足已溢出排程窗口")
    elif moved_item and moved_item.get("on_time") is False:
        conflict_warnings.append(f"交期延期告警：{mo_id} 预计完工日 {moved_item.get('end_date')} 晚于交期 {moved_item.get('due_date')}")
    if moved_item and str(moved_item.get("kitting_status") or "") == "缺料":
        conflict_warnings.append(f"物料缺料拦截：{moved_item.get('shortage_detail') or '上游原料不足'}")

    append_audit(
        conn,
        actor=actor,
        action_type="甘特图拖拽调产",
        target_obj=f"{mo_id} ({wo['sku_name']})",
        before_val=f"{old_lc} · {old_hours}h",
        after_val=f"{t_lc} · 起始 {sd_clean}{f' {int(8 + snapped_h):02d}:{int(round((snapped_h % 1) * 60)):02d} (+{snapped_h:g}h)' if snapped_h is not None else ''} · 节拍 {new_rate:.1f}箱/h → {new_hours}h（快照 {snap_id}）",
        approval_status="已生效",
        notes=f"受影响顺延工单 {len(squeezed)} 笔" + (f"；{'；'.join(conflict_warnings)}" if conflict_warnings else ""),
    )
    return {
        "mo_id": mo_id,
        "from_line": old_lc,
        "to_line": t_lc,
        "target_start_date": sd_clean,
        "target_start_hour": snapped_h,
        "old_hours": old_hours,
        "new_hours": new_hours,
        "new_rate": new_rate,
        "squeezed_orders": squeezed,
        "conflict_warnings": conflict_warnings,
        "snapshot_id": snap_id,
        "overview": after_ov,
    }


def update_work_order_qty_or_lock(
    conn: sqlite3.Connection,
    *,
    mo_id: str,
    new_qty: float | None = None,
    is_locked: bool | None = None,
    factory: str = "all",
    actor: str = "排程员",
    deps: dict[str, Any],
) -> dict[str, Any]:
    """微调单张工单计划产量（自动按 SKU×产线节拍重算工时）或人工锁单/解锁（支持完整撤销）。"""
    _refresh_aps_after_mutation = deps["_refresh_aps_after_mutation"]
    _snapshot_before_aps_mutation = deps["_snapshot_before_aps_mutation"]
    ensure_intervention_table = deps["ensure_intervention_table"]
    get_sku_line_rates = deps["get_sku_line_rates"]
    from backend.app.services import aps

    ensure_intervention_table(conn)
    wo = conn.execute("SELECT * FROM work_orders WHERE mo_id = ?", (mo_id,)).fetchone()
    if wo is None:
        raise ValueError(f"未找到工单：{mo_id}")
    if int(wo["is_frozen"] or 0) == 1 and new_qty is not None:
        raise ValueError(f"工单 {mo_id} 处于硬冻结区，禁止修改计划数量")

    snap_id = _snapshot_before_aps_mutation(conn, f"微调工单：{mo_id}", mo_id, actor)
    cur_qty = float(wo["plan_qty"] or 0.0)
    cur_locked = int(wo["is_locked"] or 0)
    eff_qty = round(max(20.0, float(new_qty)), 0) if (new_qty is not None and float(new_qty) > 0) else cur_qty
    eff_locked = (1 if is_locked else 0) if is_locked is not None else cur_locked

    rates = get_sku_line_rates(conn)
    rinfo = rates.get(f"{wo['sku_id']}@{wo['line_code']}")
    rate_val = float(rinfo["net_rate"]) if rinfo else float(wo["net_rate"] or 60.0)
    new_hours = round(max(0.25, eff_qty / max(rate_val, 1.0)), 2)

    work_order_repo.update_work_order_fields(
        conn,
        mo_id,
        {"plan_qty": eff_qty, "plan_hours": new_hours, "net_rate": rate_val, "is_locked": eff_locked},
    )
    ov = _refresh_aps_after_mutation(conn, factory=factory, horizon_days=14)
    append_audit(
        conn,
        actor=actor,
        action_type="工单数量与锁单微调",
        target_obj=mo_id,
        before_val=f"{cur_qty:,.0f} 箱 / 锁单={cur_locked}",
        after_val=f"{eff_qty:,.0f} 箱 ({new_hours}h) / 锁单={eff_locked}（快照 {snap_id}）",
        approval_status="已生效",
        notes="实时重算工时并联动排程",
    )
    return {
        "mo_id": mo_id,
        "plan_qty": eff_qty,
        "plan_hours": new_hours,
        "is_locked": bool(eff_locked),
        "snapshot_id": snap_id,
        "overview": ov,
    }


def update_sku_line_rate(
    conn: sqlite3.Connection,
    *,
    sku_id: str,
    line_code: str,
    net_rate: float | None = None,
    eff_factor: float | None = None,
    is_enabled: bool | None = None,
    factory: str = "all",
    actor: str = "排程员",
    deps: dict[str, Any],
) -> dict[str, Any]:
    """调整 SKU × 产线生产节拍/效率系数及启用开关：实时重算该产线下该 SKU 全部工单工时（调大条变窄，调小条变宽）。"""
    _refresh_aps_after_mutation = deps["_refresh_aps_after_mutation"]
    _snapshot_before_aps_mutation = deps["_snapshot_before_aps_mutation"]
    ensure_intervention_table = deps["ensure_intervention_table"]
    from backend.app.services import aps

    ensure_intervention_table(conn)
    sid = sku_id.strip()
    lc = line_code.strip().upper()
    lrow = conn.execute("SELECT * FROM production_lines WHERE line_code = ?", (lc,)).fetchone()
    if lrow is None:
        raise ValueError(f"未找到产线 {lc}")
    srow = conn.execute("SELECT * FROM skus WHERE sku_id = ?", (sid,)).fetchone()
    if srow is None:
        raise ValueError(f"未找到 SKU {sid}")

    existing_slr = conn.execute(
        "SELECT net_rate, eff_factor, is_enabled FROM sku_line_rates WHERE sku_id = ? AND line_code = ?",
        (sid, lc),
    ).fetchone()
    line_base_rate = float(lrow["net_rate"] or 60.0)
    if net_rate is not None and float(net_rate) > 0:
        new_rate = round(max(5.0, min(1000.0, float(net_rate))), 2)
        new_eff = round(new_rate / max(line_base_rate, 1.0), 3)
    elif eff_factor is not None and float(eff_factor) > 0:
        new_eff = round(max(0.3, min(2.5, float(eff_factor))), 3)
        new_rate = round(max(5.0, line_base_rate * new_eff), 2)
    elif is_enabled is not None:
        new_rate = round(float(existing_slr["net_rate"]) if existing_slr else line_base_rate, 2)
        new_eff = round(float(existing_slr["eff_factor"]) if existing_slr else 1.0, 3)
    else:
        raise ValueError("请指定有效的节拍（箱/h）或效率系数")

    eff_enabled = (
        (1 if is_enabled else 0)
        if is_enabled is not None
        else (int(existing_slr["is_enabled"]) if (existing_slr is not None and existing_slr["is_enabled"] is not None) else 1)
    )

    snap_id = _snapshot_before_aps_mutation(conn, f"调整SKU工艺节拍：{sid}@{lc} → {new_rate}箱/h", f"{sid}@{lc}", actor)
    ts = now_iso()
    mfg_engineering_repo.upsert_sku_line_rate_basic(
        conn,
        sku_id=sid,
        line_code=lc,
        net_rate=new_rate,
        eff_factor=new_eff,
        is_primary=1 if str(srow["main_line"]) == lc else 0,
        is_enabled=eff_enabled,
        updated_at=ts,
    )

    wo_rows = conn.execute("SELECT mo_id, plan_qty, plan_hours FROM work_orders WHERE sku_id = ? AND line_code = ?", (sid, lc)).fetchall()
    updated_mos: list[str] = []
    for w in wo_rows:
        qty = float(w["plan_qty"] or 0.0)
        new_h = round(max(0.25, qty / max(new_rate, 1.0)), 2)
        work_order_repo.update_work_order_fields(conn, str(w["mo_id"]), {"plan_hours": new_h, "net_rate": new_rate})
        updated_mos.append(str(w["mo_id"]))

    # 联动刷新该产线未来周历加权有效产能（使需求页与经营总览的 8 周负荷与产能缺口立即按新节拍重算）
    primary_rates = [
        float(r["net_rate"])
        for r in conn.execute(
            "SELECT net_rate FROM sku_line_rates WHERE line_code = ? AND is_primary = 1 AND net_rate > 0",
            (lc,),
        ).fetchall()
    ]
    if primary_rates:
        avg_line_rate = round(sum(primary_rates) / len(primary_rates), 2)
        wk_start_iso = aps._resolve_plan_week_start(conn).isoformat()
        capacity_repo.update_line_calendar_rate(
            conn,
            lc,
            net_rate=avg_line_rate,
            from_week=wk_start_iso,
            enforce_theoretical_floor=True,
        )

    ov = _refresh_aps_after_mutation(conn, factory=factory, horizon_days=14)
    append_audit(
        conn,
        actor=actor,
        action_type="调整SKU工艺节拍",
        target_obj=f"{sid} ({srow['sku_name']}) @ {lc}",
        before_val=f"基准 {line_base_rate:.1f} 箱/h",
        after_val=f"新节拍 {new_rate:.1f} 箱/h (效率 {new_eff:.0%}) · 重算 {len(updated_mos)} 张工单",
        approval_status="已生效",
        notes=f"快照 {snap_id}",
    )
    return {
        "sku_id": sid,
        "line_code": lc,
        "net_rate": new_rate,
        "eff_factor": new_eff,
        "updated_mos": updated_mos,
        "snapshot_id": snap_id,
        "overview": ov,
    }


def create_work_order_managed(
    conn: sqlite3.Connection,
    *,
    sku_id: str,
    line_code: str = "",
    qty: float = 500.0,
    due_date: str = "",
    priority: str = "高",
    is_urgent_insert: bool = False,
    pinned_start_date: str = "",
    factory: str = "all",
    actor: str = "排程员",
    deps: dict[str, Any],
) -> dict[str, Any]:
    """新增工单 / 急单插队：按 SKU×产线节拍建单、自动重排并明确提示被挤占的工单及影响。"""
    _refresh_aps_after_mutation = deps["_refresh_aps_after_mutation"]
    ensure_intervention_table = deps["ensure_intervention_table"]
    evaluate_wo_kitting = deps["evaluate_wo_kitting"]
    get_sku_line_rates = deps["get_sku_line_rates"]
    sync_work_order_kitting = deps["sync_work_order_kitting"]
    from backend.app.services import aps

    ensure_intervention_table(conn)
    before_ov = aps.get_aps_overview(conn, factory=factory, plan_id="方案C", horizon_days=14)
    before_map = {
        str(it["mo_id"]): (str(it.get("start_date") or ""), str(it.get("end_date") or ""), bool(it.get("on_time", True)))
        for it in (before_ov.get("active_plan", {}).get("items") or [])
    }

    eff_prio = "急" if is_urgent_insert else (priority if priority in ("急", "高", "中", "低") else "高")
    created = aps.create_work_order_or_new_sku(
        conn,
        is_new_sku=False,
        sku_id=sku_id,
        line_code=line_code,
        qty=qty,
        due_date=due_date,
        priority=eff_prio,
        actor=actor,
    )
    new_mo_id = str(created["mo_id"])
    # 按 SKU×产线独立节拍修正工时；齐套状态一律交由权威评估如实给出（急单插队缺料也绝不硬标齐套）
    rates = get_sku_line_rates(conn)
    rinfo = rates.get(f"{created['sku_id']}@{created['line_code']}")
    if rinfo:
        r_val = float(rinfo["net_rate"])
        new_h = round(max(0.25, float(qty) / max(r_val, 1.0)), 2)
        work_order_repo.update_work_order_fields(conn, new_mo_id, {"net_rate": r_val, "plan_hours": new_h})
        created["net_rate"] = r_val
        created["plan_hours"] = new_h
    if pinned_start_date.strip():
        work_order_repo.update_work_order_fields(conn, new_mo_id, {"pinned_start_date": pinned_start_date.strip()[:10]})
    due_s = due_date.strip()[:10] if due_date else str(created.get("due_date") or "")[:10]
    kit_res = evaluate_wo_kitting(conn, str(created["sku_id"]), float(qty), exclude_mo_id=new_mo_id, due_date=due_s)
    sync_work_order_kitting(conn, new_mo_id, kit_res)
    if kit_res["kitting_status"] != "齐套":
        miss_ids = ",".join(str(x["material_id"]) for x in kit_res["missing_materials"])
        queue_note = f"催料/替代料队列：缺 {kit_res['shortage_detail']}（缺料物料 {miss_ids}）"
        work_order_repo.upsert_wo_intervention(
            conn,
            {
                "mo_id": new_mo_id,
                "check_status": "red",
                "replenish_warning": queue_note,
                "updated_by": actor,
                "updated_at": now_iso(),
            },
            conflict_update_cols=("replenish_warning", "updated_by", "updated_at"),
        )

    after_ov = _refresh_aps_after_mutation(conn, factory=factory, horizon_days=14)
    squeezed: list[dict[str, Any]] = []
    for it in (after_ov.get("active_plan", {}).get("items") or []):
        mid = str(it["mo_id"])
        if mid == new_mo_id or mid not in before_map:
            continue
        b_sd, b_ed, b_ot = before_map[mid]
        a_sd, a_ed, a_ot = str(it.get("start_date") or ""), str(it.get("end_date") or ""), bool(it.get("on_time", True))
        if a_sd > b_sd or a_ed > b_ed or (b_ot and not a_ot) or it.get("status") == "排不下":
            squeezed.append(
                {
                    "mo_id": mid,
                    "sku_name": str(it.get("sku_name") or ""),
                    "line_code": str(it.get("line_code") or ""),
                    "from_date": b_sd,
                    "to_date": a_sd or "排不下",
                    "became_late": b_ot and not a_ot,
                }
            )
    return {
        **created,
        "is_urgent_insert": is_urgent_insert,
        "kitting_status": kit_res["kitting_status"],
        "shortage_detail": kit_res["shortage_detail"],
        "missing_materials": kit_res["missing_materials"],
        "squeezed_orders": squeezed,
        "overview": after_ov,
    }


def cancel_work_order(
    conn: sqlite3.Connection,
    *,
    mo_id: str,
    reason: str = "",
    factory: str = "all",
    actor: str = "排程员",
    deps: dict[str, Any],
) -> dict[str, Any]:
    """取消非冻结工单并释放产线产能（支持一键 Undo）。"""
    _refresh_aps_after_mutation = deps["_refresh_aps_after_mutation"]
    _snapshot_before_aps_mutation = deps["_snapshot_before_aps_mutation"]
    from backend.app.services import aps

    wo = conn.execute("SELECT * FROM work_orders WHERE mo_id = ?", (mo_id,)).fetchone()
    if wo is None:
        raise ValueError(f"未找到工单：{mo_id}")
    if int(wo["is_frozen"] or 0) == 1:
        raise ValueError(f"工单 {mo_id}（{wo['sku_name']}）处于冻结锁定区，禁止直接取消")

    snap_id = _snapshot_before_aps_mutation(conn, f"取消工单：{mo_id} ({wo['sku_name']})", mo_id, actor)
    work_order_repo.delete_work_order(conn, mo_id)
    work_order_repo.delete_wo_intervention(conn, mo_id)
    ov = _refresh_aps_after_mutation(conn, factory=factory, horizon_days=14)
    append_audit(
        conn,
        actor=actor,
        action_type="取消生产工单",
        target_obj=f"{mo_id} ({wo['sku_name']})",
        before_val=f"{wo['line_code']} · {wo['plan_qty']:,.0f} 箱 · {wo['plan_hours']}h",
        after_val=f"已取消释放产能 · 剩余 {ov['active_plan']['total_jobs']} 单 · OTD {ov['active_plan']['otd_pct']}%",
        approval_status="已生效",
        notes=reason or f"快照 {snap_id}",
    )
    return {"cancelled_mo_id": mo_id, "snapshot_id": snap_id, "overview": ov}


def split_work_order(
    conn: sqlite3.Connection,
    *,
    mo_id: str,
    split_qty: float,
    target_line_code: str = "",
    target_due_date: str = "",
    factory: str = "all",
    actor: str = "排程员",
    deps: dict[str, Any],
) -> dict[str, Any]:
    """将弹性工单拆分为 2 笔独立工单（支持尾单换至备用产线或延后交期分批交付）。"""
    _refresh_aps_after_mutation = deps["_refresh_aps_after_mutation"]
    _snapshot_before_aps_mutation = deps["_snapshot_before_aps_mutation"]
    ensure_intervention_table = deps["ensure_intervention_table"]
    evaluate_wo_kitting = deps["evaluate_wo_kitting"]
    get_sku_line_rates = deps["get_sku_line_rates"]
    sync_work_order_kitting = deps["sync_work_order_kitting"]
    from backend.app.services import aps

    ensure_intervention_table(conn)
    wo = conn.execute("SELECT * FROM work_orders WHERE mo_id = ?", (mo_id,)).fetchone()
    if wo is None:
        raise ValueError(f"未找到工单：{mo_id}")
    if int(wo["is_frozen"] or 0) == 1:
        raise ValueError(f"工单 {mo_id} 处于冻结锁定区，不可拆分")

    cur_qty = float(wo["plan_qty"] or 0.0)
    done_qty = float(wo["completed_qty"] or 0.0) if "completed_qty" in wo.keys() else 0.0
    q1 = round(float(split_qty), 0)
    if q1 <= 0 or q1 >= cur_qty:
        raise ValueError(f"拆分首批量必须在 1 ~ {int(cur_qty - 1)} 箱之间")
    if done_qty > 0 and q1 < done_qty:
        raise ValueError(f"拆分首批量（{q1:.0f}）不能小于已完工报工量（{done_qty:.0f}）")
    q2 = round(cur_qty - q1, 0)

    lc1 = str(wo["line_code"])
    lc2 = target_line_code.strip().upper() or lc1
    l2 = conn.execute("SELECT * FROM production_lines WHERE line_code = ?", (lc2,)).fetchone()
    if l2 is None:
        raise ValueError(f"目标产线不存在：{lc2}")

    rates = get_sku_line_rates(conn)
    sid = str(wo["sku_id"])
    r1 = float((rates.get(f"{sid}@{lc1}") or {}).get("net_rate") or wo["net_rate"] or 60.0)
    r2 = float((rates.get(f"{sid}@{lc2}") or {}).get("net_rate") or l2["net_rate"] or 60.0)
    h1 = round(max(0.25, q1 / max(r1, 1.0)), 2)
    h2 = round(max(0.25, q2 / max(r2, 1.0)), 2)

    due2 = target_due_date.strip()[:10] if target_due_date.strip() else str(wo["due_date"])
    suffix = "B"
    new_mo_id = f"{mo_id}-{suffix}"
    idx = 2
    while conn.execute("SELECT 1 FROM work_orders WHERE mo_id = ?", (new_mo_id,)).fetchone():
        new_mo_id = f"{mo_id}-S{idx}"
        idx += 1

    snap_id = _snapshot_before_aps_mutation(conn, f"拆单：{mo_id} → {q1:.0f}+{q2:.0f}箱", mo_id, actor)
    work_order_repo.update_work_order_fields(conn, mo_id, {"plan_qty": q1, "plan_hours": h1})
    due1 = str(wo["due_date"] or "")[:10]
    kit1 = evaluate_wo_kitting(conn, sid, q1, exclude_mo_id=mo_id, due_date=due1)
    sync_work_order_kitting(conn, mo_id, kit1)
    kit2 = evaluate_wo_kitting(conn, sid, q2, exclude_mo_id=new_mo_id, due_date=due2[:10])
    work_order_repo.insert_work_order(
        conn,
        {
            "mo_id": new_mo_id,
            "sku_id": sid,
            "sku_name": str(wo["sku_name"]),
            "line_code": lc2,
            "line_name": str(l2["line_name"]),
            "factory_code": str(l2["factory_code"]),
            "plan_qty": q2,
            "plan_hours": h2,
            "setup_hours": 0.0 if lc2 == lc1 else float(wo["setup_hours"] or 0.25),
            "net_rate": r2,
            "due_date": due2,
            "priority": str(wo["priority"] or "中"),
            "is_frozen": 0,
            "kitting_status": str(kit2["kitting_status"]),
            "shortage_detail": str(kit2["shortage_detail"]),
            "mat_demand_total": round(float(kit2["mat_demand_total"]), 2),
            "mat_gap_total": round(float(kit2["mat_gap_total"]), 2),
            "max_gap_ratio": round(float(kit2["max_gap_ratio"]), 3),
            "freeze_note": "",
            "notes": f"由 {mo_id} 拆分出批次（{q2:,.0f}箱，齐套校验 {kit2['kitting_status']}）",
            "pinned_start_date": "",
        },
    )
    ov = _refresh_aps_after_mutation(conn, factory=factory, horizon_days=14)
    append_audit(
        conn,
        actor=actor,
        action_type="工单拆单",
        target_obj=f"{mo_id} → {mo_id} + {new_mo_id}",
        before_val=f"{cur_qty:,.0f} 箱 ({lc1})",
        after_val=f"批1 {q1:,.0f} 箱({lc1}, {h1}h, 齐套 {kit1['kitting_status']}) + 批2 {q2:,.0f} 箱({lc2}, {h2}h, 交期 {due2}, 齐套 {kit2['kitting_status']})",
        approval_status="已生效",
        notes=f"快照 {snap_id}",
    )
    return {
        "mo_id": mo_id,
        "new_mo_id": new_mo_id,
        "qty_1": q1,
        "qty_2": q2,
        "kitting_status_1": kit1["kitting_status"],
        "kitting_status_2": kit2["kitting_status"],
        "snapshot_id": snap_id,
        "overview": ov,
    }


def merge_work_orders(
    conn: sqlite3.Connection,
    *,
    mo_ids: list[str],
    target_due_date: str = "",
    factory: str = "all",
    actor: str = "排程员",
    deps: dict[str, Any],
) -> dict[str, Any]:
    """合并 2 笔及以上同 SKU 非冻结工单，减少换线/CIP 清洗次数并重算工时。"""
    _refresh_aps_after_mutation = deps["_refresh_aps_after_mutation"]
    _snapshot_before_aps_mutation = deps["_snapshot_before_aps_mutation"]
    from backend.app.services import aps

    clean_ids = [str(m).strip() for m in mo_ids if str(m).strip()]
    if len(clean_ids) < 2:
        raise ValueError("合单至少需要选择 2 笔工单")
    placeholders = ",".join("?" for _ in clean_ids)
    rows = [dict(r) for r in conn.execute(f"SELECT * FROM work_orders WHERE mo_id IN ({placeholders})", clean_ids).fetchall()]
    if len(rows) < 2:
        raise ValueError("未找到足够的可合并工单")
    if any(int(r.get("is_frozen") or 0) == 1 for r in rows):
        raise ValueError("包含已冻结工单，禁止合单")
    skus = {str(r["sku_id"]) for r in rows}
    if len(skus) > 1:
        raise ValueError("合单仅支持相同 SKU 的工单合并（避免混料与过敏原风险）")

    # 严格防呆：禁止跨工厂或跨不兼容产线合单
    factories = {str(r.get("factory_code") or "") for r in rows}
    if len(factories) > 1:
        raise ValueError("合单失败：所选工单分属不同工厂，禁止跨厂合并")
    lines_by_code = {
        str(r["line_code"]): dict(r)
        for r in conn.execute("SELECT * FROM production_lines").fetchall()
    }
    allowed_map = aps._load_sku_allowed_lines(conn, lines_by_code)
    sid_only = next(iter(skus))
    allowed_for_sku = set(allowed_map.get(sid_only) or [])
    wo_lines = {str(r["line_code"]) for r in rows}
    if len(wo_lines) > 1:
        # 校验每条涉及产线均在允许的兼容路线中，且品类工艺兼容（或其中之一为通用/备用线）
        cats = {str((lines_by_code.get(lc) or {}).get("category") or "") for lc in wo_lines}
        non_generic_cats = {c for c in cats if c and c not in ("通用", "备用")}
        if len(non_generic_cats) > 1 or (allowed_for_sku and not wo_lines.issubset(allowed_for_sku)):
            raise ValueError(
                f"合单已拦截：工单分属工艺不兼容的产线（{' / '.join(sorted(wo_lines))}），请先跨线调整至同一兼容产线后再合单"
            )

    rows.sort(key=lambda x: (str(x["due_date"]), str(x["mo_id"])))
    primary = rows[0]
    keep_mo = str(primary["mo_id"])
    drop_mos = [str(r["mo_id"]) for r in rows[1:]]
    tot_qty = round(sum(float(r["plan_qty"] or 0.0) for r in rows), 0)
    rate = float(primary.get("net_rate") or 60.0)
    new_h = round(max(0.25, tot_qty / max(rate, 1.0)), 2)
    eff_due = target_due_date.strip()[:10] if target_due_date.strip() else str(primary["due_date"])

    snap_id = _snapshot_before_aps_mutation(conn, f"合单：{','.join(clean_ids[:3])} → {keep_mo}", keep_mo, actor)
    work_order_repo.update_work_order_fields(
        conn,
        keep_mo,
        {
            "plan_qty": tot_qty,
            "plan_hours": new_h,
            "due_date": eff_due,
            "notes": f"合并工单 {', '.join(drop_mos)}（减少换线/CIP损耗）",
        },
    )
    # #078: 并单删子单前通过仓储层原子迁移关联外键，杜绝断链
    from backend.app.db.repositories import inventory_repo
    for dmo in drop_mos:
        for fn, args in ((work_order_repo.rebind_sales_order_linked_mo, (conn, keep_mo, dmo)), (work_order_repo.rebind_report_mo, (conn, dmo, keep_mo)), (inventory_repo.rebind_lot_source_mo, (conn, dmo, keep_mo))):
            try:
                fn(*args)
            except sqlite3.OperationalError as exc:
                _LOG.debug("merge rebind skipped: %s", exc)
        work_order_repo.delete_work_order(conn, dmo)
        work_order_repo.delete_wo_intervention(conn, dmo)
    ov = _refresh_aps_after_mutation(conn, factory=factory, horizon_days=14)
    append_audit(conn, actor=actor, action_type="工单合单", target_obj=f"{keep_mo} ← {', '.join(drop_mos)}", before_val=f"{len(rows)} 笔独立工单", after_val=f"合并为 {keep_mo}（{tot_qty:,.0f} 箱 · {new_h}h · 交期 {eff_due}）", approval_status="已生效", notes=f"快照 {snap_id}")
    return {"kept_mo_id": keep_mo, "merged_mo_ids": drop_mos, "total_qty": tot_qty, "snapshot_id": snap_id, "overview": ov}
