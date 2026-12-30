"""S&OP 主生产计划（MPS）转工单与分仓安全库存维护（从 sop.py 抽离，零循环导入）。"""

from __future__ import annotations

import logging
import math
import sqlite3
import uuid
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from backend.app.db.cache import bump_write_version
from backend.app.db.connection import append_audit, now_iso
from backend.app.db.repositories import inventory_repo, master_repo
from backend.app.services import aps, forecasting, fulfillment_archetype, planning_clocks
from backend.app.services.sop_drp_workbench import (
    _as_of_day,
    _ensure_safety_schedule,
    active_safety_schedules,
)

_LOG = logging.getLogger(__name__)


def preview_mps_work_orders(
    conn: sqlite3.Connection,
    *,
    version: str | None = None,
    factory: str = "all",
    horizon_weeks: int = 1,
) -> dict[str, Any]:
    """按 净需求 = 未来周预测 + 安全库存 - 成品在库 - 在途 - 已有本周工单 自动测算 MPS 建议补产工单及 BOM 齐套。"""
    ent = conn.execute("SELECT active_version, active_sop_scene, as_of_date FROM enterprise_config WHERE id = 1").fetchone()
    ver = version or (str(ent["active_version"]) if (ent and ent["active_version"]) else "v1.0")
    hw = max(1, min(int(horizon_weeks), 4))

    wk_rows = conn.execute(
        "SELECT DISTINCT week_start FROM forecast_baseline WHERE version = ? ORDER BY week_start LIMIT ?",
        (ver, hw),
    ).fetchall()
    target_weeks = [str(r["week_start"]) for r in wk_rows]
    if not target_weeks:
        from backend.app.db.connection import get_as_of_date_obj

        fallback_due = (get_as_of_date_obj(conn) + timedelta(days=6)).isoformat()
        return {
            "version": ver,
            "target_weeks": [],
            "due_date": fallback_due,
            "total_suggested_orders": 0,
            "total_suggested_qty": 0.0,
            "total_est_hours": 0.0,
            "kitting_ready_count": 0,
            "shortage_count": 0,
            "items": [],
        }

    due_dt = (date.fromisoformat(target_weeks[-1]) + timedelta(days=5)).isoformat()
    skus = conn.execute(
        """
        SELECT s.*, l.line_name, l.net_rate
        FROM skus s
        LEFT JOIN production_lines l ON l.line_code = s.main_line
        WHERE s.status != '停产' AND (? = 'all' OR s.factory_code = ?)
        ORDER BY s.sku_id
        """,
        (factory or "all", factory or "all"),
    ).fetchall()

    # 读取现有工单总量与剩余物料可用量
    existing_wo: dict[str, float] = defaultdict(float)
    for w in conn.execute("SELECT sku_id, SUM(plan_qty) AS q FROM work_orders GROUP BY sku_id").fetchall():
        existing_wo[str(w["sku_id"])] = float(w["q"] or 0.0)

    fg_map = {
        str(r["sku_id"]): dict(r)
        for r in conn.execute("SELECT * FROM finished_goods_inventory").fetchall()
    }
    mat_avail: dict[str, dict[str, Any]] = {}
    for m in conn.execute("SELECT * FROM material_inventory").fetchall():
        free_q = max(0.0, float(m["on_hand"] or 0.0) + float(m["in_transit"] or 0.0) - float(m["plan_week_demand"] or 0.0))
        mat_avail[str(m["material_id"])] = {
            "name": str(m["material_name"]),
            "free": free_q,
            "unit": str(m["unit"]),
        }

    bom_by_sku: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for b in conn.execute("SELECT sku_id, material_id, material_name, usage_per_unit, unit FROM bom_items").fetchall():
        bom_by_sku[str(b["sku_id"])].append(dict(b))
    coprod_credits = fulfillment_archetype.aggregate_coproduct_supply_credits(conn, existing_wo)

    ph_wks = ",".join("?" for _ in target_weeks)
    forecast_by_sku: dict[str, float] = {
        str(r["sku_id"]): round(float(r["dem"] or 0.0), 1)
        for r in conn.execute(
            f"""
            SELECT fb.sku_id, SUM(fb.baseline_qty
                       + COALESCE((SELECT SUM(fc.delta_qty) FROM factor_contributions fc WHERE fc.sku_id=fb.sku_id AND fc.week_start=fb.week_start), 0)
                       + COALESCE((SELECT SUM(ei.delta_qty) FROM event_weekly_impacts ei WHERE ei.sku_id=fb.sku_id AND ei.week_start=fb.week_start AND ei.status='已采纳'), 0)
                   ) AS dem
            FROM forecast_baseline fb
            WHERE fb.version = ? AND fb.week_start IN ({ph_wks})
            GROUP BY fb.sku_id
            """,
            [ver, *target_weeks],
        ).fetchall()
    }
    orders_by_sku: dict[str, float] = {
        str(r["sku_id"]): round(float(r["qty"] or 0.0), 1)
        for r in conn.execute("SELECT sku_id, SUM(qty) AS qty FROM sales_orders WHERE status != '已取消' GROUP BY sku_id").fetchall()
    }
    deadband_pct = float(planning_clocks.get_clock_policies(conn)["slow_clock"]["safety_stock_deadband_pct"])
    items: list[dict[str, Any]] = []
    for s in skus:
        sid = str(s["sku_id"])
        forecast_qty = forecast_by_sku.get(sid, 0.0)
        actual_order_qty = orders_by_sku.get(sid, 0.0)
        netting = planning_clocks.compute_gross_requirement(forecast_qty, actual_order_qty)
        gross_requirement_qty = netting["gross_requirement_qty"]

        s_dict, fg = dict(s), fg_map.get(sid, {})
        on_hand, in_transit, safety, open_mo = round(float(fg.get("on_hand") or 0.0), 1), round(float(fg.get("in_transit") or 0.0), 1), round(float(fg.get("safety_stock") or 0.0), 1), round(existing_wo.get(sid, 0.0), 1)
        arch = fulfillment_archetype.compute_archetype_requirement(mode=str(s_dict.get("fulfillment_mode") or "MTS"), is_decoupling_point=bool(int(s_dict.get("is_decoupling_point") or 0)), forecast_qty=forecast_qty, actual_order_qty=actual_order_qty, safety_stock=safety, on_hand=on_hand, in_transit=in_transit, open_mo=open_mo, coproduct_credit_qty=coprod_credits.get(sid, 0.0))
        gross_requirement_qty, safety_eff, net_gap = arch["gross_requirement_qty"], arch["effective_safety_stock"], arch["net_gap"]
        db_check = planning_clocks.evaluate_stock_replenishment_deadband(on_hand, safety_eff, deadband_pct=deadband_pct)
        deadband_suppressed = bool(safety_eff > 0 and db_check["in_deadband"] and net_gap <= safety_eff * (deadband_pct / 100.0))
        suggested_qty = 0.0 if deadband_suppressed else (float(math.ceil(net_gap / 50.0) * 50) if net_gap >= 25.0 else 0.0)
        # FEFO 保质期单批上限保护：单次投产批量不超过保质期 50% 的可消化销量，避免生产即临期
        shelf_life_days = int(s["shelf_life_days"] or 180)
        avg_daily = max(float(fg.get("avg_wk_demand") or forecast_qty or 70.0) / 7.0, 1.0)
        max_fresh_batch = float(math.ceil((shelf_life_days * 0.5 * avg_daily) / 50.0) * 50)
        fefo_capped = False
        if suggested_qty > max_fresh_batch and max_fresh_batch >= 50.0:
            suggested_qty = max_fresh_batch
            fefo_capped = True
        net_rate = float(s["net_rate"] or 100.0)
        est_hours = round(suggested_qty / max(net_rate, 1.0), 2) if suggested_qty > 0 else 0.0

        # BOM 齐套校验
        kit_status = "齐套"
        short_msgs: list[str] = []
        if suggested_qty > 0:
            max_gap_ratio = 0.0
            for b in bom_by_sku.get(sid, []):
                mid = str(b["material_id"])
                need = suggested_qty * float(b["usage_per_unit"] or 0.0)
                m_info = mat_avail.get(mid)
                avail = float(m_info["free"]) if m_info else need
                if need > avail + 1e-6:
                    gap = round(need - avail, 1)
                    ratio = gap / max(need, 1e-6)
                    max_gap_ratio = max(max_gap_ratio, ratio)
                    short_msgs.append(f"{mid} {b['material_name']} 缺 {gap}{b['unit']}")
            if max_gap_ratio > 0.2:
                kit_status = "缺料"
            elif max_gap_ratio > 0:
                kit_status = "部分齐套"

        if suggested_qty > 0:
            items.append({
                "sku_id": sid,
                "sku_name": str(s["sku_name"]),
                "category": str(s["category"]),
                "line_code": str(s["main_line"]),
                "line_name": str(s["line_name"] or s["main_line"]),
                "factory_code": str(s["factory_code"]),
                "unit": str(s["unit"]),
                "forecast_qty": forecast_qty,
                "actual_order_qty": actual_order_qty,
                "gross_requirement_qty": gross_requirement_qty,
                "consumption_source": netting["consumption_source"],
                "deadband_suppressed": deadband_suppressed,
                "on_hand": on_hand,
                "in_transit": in_transit,
                "safety_stock": safety,
                "existing_mo_qty": open_mo,
                "net_gap": net_gap,
                "suggested_qty": suggested_qty,
                "est_hours": est_hours,
                "due_date": due_dt,
                "priority": "高" if on_hand < safety else "中",
                "kitting_status": kit_status,
                "shortage_detail": "；".join(short_msgs),
                "shelf_life_days": shelf_life_days,
                "fefo_capped": fefo_capped, "fulfillment_mode": arch["fulfillment_mode"], "is_decoupling_point": arch["is_decoupling_point"], "drive_label": arch["drive_label"], "coproduct_credit_qty": arch["coproduct_credit_qty"],
            })

    items.sort(key=lambda x: (-x["suggested_qty"], x["sku_id"]))
    return {
        "version": ver,
        "selected_scene": str(ent["active_sop_scene"]) if ent else "S1 加班扩能",
        "target_weeks": target_weeks,
        "due_date": due_dt,
        "total_suggested_orders": len(items),
        "total_suggested_qty": round(sum(x["suggested_qty"] for x in items), 0),
        "total_est_hours": round(sum(x["est_hours"] for x in items), 2),
        "kitting_ready_count": sum(1 for x in items if x["kitting_status"] != "缺料"),
        "shortage_count": sum(1 for x in items if x["kitting_status"] == "缺料"),
        "items": items,
        "suggested_orders": items,
    }


def commit_mps_work_orders(
    conn: sqlite3.Connection,
    *,
    selected_skus: list[str] | None = None,
    version: str | None = None,
    factory: str = "all",
    horizon_weeks: int = 1,
    actor: str = "计划员",
) -> dict[str, Any]:
    """将人工确认的 MPS 建议工单正式写入 work_orders，并立即触发 APS 有限产能求解校验。"""
    preview = preview_mps_work_orders(conn, version=version, factory=factory, horizon_weeks=horizon_weeks)
    chosen_set = {s.strip().upper() for s in selected_skus} if selected_skus else None
    to_create = [
        it for it in preview["items"]
        if it["suggested_qty"] > 0 and (chosen_set is None or it["sku_id"] in chosen_set)
    ]
    if not to_create:
        raise ValueError("当前没有需要下发的 MPS 建议工单（所有所选 SKU 现有库存与在制工单已满足净需求）")

    created_mos: list[dict[str, Any]] = []
    for it in to_create:
        mo_id = f"MO-MPS-{uuid.uuid4().hex[:4].upper()}"
        from backend.app.db.repositories import work_order_repo
        work_order_repo.insert_work_order(
            conn,
            {
                "mo_id": mo_id,
                "sku_id": it["sku_id"],
                "sku_name": it["sku_name"],
                "line_code": it["line_code"],
                "line_name": it["line_name"],
                "factory_code": it["factory_code"],
                "plan_qty": it["suggested_qty"],
                "plan_hours": it["est_hours"],
                "setup_hours": 0.25,
                "net_rate": 100,
                "due_date": it["due_date"],
                "priority": it["priority"],
                "is_frozen": 0,
                "kitting_status": it["kitting_status"],
                "shortage_detail": it["shortage_detail"],
                "notes": f"MPS闭环下发({preview['version']} · 净缺口 {it['net_gap']})",
            },
        )
        created_mos.append({
            "mo_id": mo_id,
            "sku_id": it["sku_id"],
            "sku_name": it["sku_name"],
            "line_code": it["line_code"],
            "plan_qty": it["suggested_qty"],
            "plan_hours": it["est_hours"],
            "kitting_status": it["kitting_status"],
        })

    aps_after = aps.get_aps_overview(conn, factory=factory)
    active = aps_after["active_plan"]
    total_qty = round(sum(m["plan_qty"] for m in created_mos), 0)
    append_audit(
        conn,
        actor=actor,
        action_type="MPS工单下发APS",
        target_obj=f"新建 {len(created_mos)} 张工单 ({total_qty:.0f} 箱)",
        before_val=f"版本 {preview['version']} 净需求缺口",
        after_val=f"已下发至 APS ({aps_after['selected_plan_id']} · 准时率 {active['otd_pct']}% · 负荷 {active['load_pct']}%)",
        approval_status="已生效",
        notes="S&OP 净需求 → MPS 建议工单 → APS 排产闭环",
    )

    return {
        "created_count": len(created_mos),
        "total_qty": total_qty,
        "created_mos": created_mos,
        "aps_after": {
            "selected_plan_id": aps_after["selected_plan_id"],
            "otd_pct": active["otd_pct"],
            "load_pct": active["load_pct"],
            "overflow_jobs": active["overflow_jobs"],
            "shortage_jobs": active["shortage_jobs"],
        },
    }


def update_warehouse_safety_stock(
    conn: sqlite3.Connection,
    *,
    sku_id: str,
    warehouse_code: str,
    safety_stock_qty: float | None = None,
    target_days: float | None = None,
    reason: str = "",
    factory: str = "all",
    actor: str = "库存计划员",
    effective_from: str = "",
    effective_to: str = "",
    auto_generate_wo: bool = False,
    health_loader: Any, moq_resolver: Any,
) -> dict[str, Any]:
    """人工调整指定仓库 × SKU 的安全库存（支持箱数/目标天数、旺季分时段生效与节后回落、一键联动生成补产工单）。"""
    from backend.app.services import snapshots

    sid = sku_id.strip().upper()
    wcode = warehouse_code.strip().upper()
    wrow = conn.execute(
        "SELECT * FROM warehouse_sku_stock WHERE sku_id = ? AND warehouse_code = ?",
        (sid, wcode),
    ).fetchone()
    if wrow is None:
        raise ValueError(f"未找到仓库 {wcode} 下商品 {sid} 的库存记录")
    srow = conn.execute("SELECT sku_name, main_line, category, pallet_qty FROM skus WHERE sku_id = ?", (sid,)).fetchone()

    old_ss_base = float(wrow["safety_stock"] or 0.0)
    active_sched = active_safety_schedules(conn).get((sid, wcode))
    old_ss = float(active_sched["safety_stock_qty"]) if active_sched else old_ss_base
    avg_wk = max(35.0, float(wrow["avg_wk_demand"] or 280.0))
    daily_d = avg_wk / 7.0
    if safety_stock_qty is not None and float(safety_stock_qty) < 0:
        raise ValueError("安全库存箱数不得为负")
    if target_days is not None and float(target_days) < 0:
        raise ValueError("目标天数不得为负")
    if safety_stock_qty is not None and float(safety_stock_qty) > 1000000:
        raise ValueError("安全库存箱数超出合理业务上限（≤ 1,000,000 箱）")
    if target_days is not None and float(target_days) > 365:
        raise ValueError("目标天数超出合理业务上限（≤ 365 天）")
    if safety_stock_qty is not None and float(safety_stock_qty) >= 0:
        new_ss = round(float(safety_stock_qty), 0)
    elif target_days is not None and float(target_days) >= 0:
        new_ss = round(max(0.0, float(target_days)) * daily_d, 0)
    else:
        raise ValueError("请提供有效的安全库存箱数或目标天数")

    use_schedule = bool(effective_from.strip() or effective_to.strip())
    schedule_info = None
    if use_schedule:
        ef = effective_from.strip()[:10] or _as_of_day(conn)
        et = effective_to.strip()[:10] or (date.fromisoformat(ef) + timedelta(days=60)).isoformat()
        try:
            if date.fromisoformat(et) < date.fromisoformat(ef):
                raise ValueError("生效结束日不得早于开始日")
        except ValueError as exc:
            raise ValueError(f"分时段生效日期无效：{exc}") from exc
        _ensure_safety_schedule(conn)
        snap_id = snapshots.create_snapshot(
            conn,
            domain="sop_inventory",
            action_label=f"分时段安全库存：{sid}@{wcode} {ef}~{et} ({old_ss:.0f}→{new_ss:.0f}箱)",
            target_ref=f"{sid}@{wcode}",
            actor=actor,
        )
        inventory_repo.insert_ss_schedule_simple(
            conn,
            sku_id=sid,
            warehouse_code=wcode,
            safety_stock_qty=new_ss,
            effective_from=ef,
            effective_to=et,
            reason=reason or "旺季分时段安全库存",
            actor=actor,
            created_at=now_iso(),
        )
        schedule_info = {"effective_from": ef, "effective_to": et, "safety_stock_qty": new_ss}
        action_desc = f"分时段安全线 {new_ss:,.0f} 箱（{ef} ~ {et}，到期自动回落至 {old_ss_base:,.0f}）"
    else:
        snap_id = snapshots.create_snapshot(
            conn,
            domain="sop_inventory",
            action_label=f"人工调整安全库存：{sid}@{wcode} ({old_ss:.0f}→{new_ss:.0f}箱)",
            target_ref=f"{sid}@{wcode}",
            actor=actor,
        )
        inventory_repo.set_warehouse_safety_stock(conn, wcode, sid, new_ss)
        tot_row = conn.execute(
            "SELECT SUM(safety_stock) AS tot_ss FROM warehouse_sku_stock WHERE sku_id = ?",
            (sid,),
        ).fetchone()
        if tot_row and tot_row["tot_ss"] is not None:
            inventory_repo.set_fg_safety_stock(conn, sid, round(float(tot_row["tot_ss"]), 0))
        action_desc = f"安全线 {new_ss:,.0f} 箱（约 {round(new_ss / max(daily_d, 1.0), 1)} 天）"

    # 净需求联动：安全线提升量按整批 MOQ 生成新补产工单，真实进入 APS 排程与齐套校验
    net_delta = round(new_ss - old_ss, 1)
    generated_wo = None
    if auto_generate_wo and net_delta > 0:
        pallet = int(float((srow["pallet_qty"] if srow else 50) or 50))
        moq = moq_resolver(conn, sid, pallet)
        wo_qty = float(math.ceil(net_delta / moq) * moq)
        base_day = date.fromisoformat(_as_of_day(conn))
        due_dt = base_day + timedelta(days=4)
        if due_dt.weekday() >= 5:
            due_dt = due_dt + timedelta(days=7 - due_dt.weekday() + 1)
        main_line = str(srow["main_line"] if srow and srow["main_line"] else "")
        try:
            gen = aps.create_work_order_or_new_sku(
                conn,
                sku_id=sid,
                line_code=main_line,
                qty=wo_qty,
                due_date=due_dt.isoformat(),
                priority="高",
                actor=actor,
            )
            generated_wo = gen if isinstance(gen, dict) else {"result": gen}
        except Exception as exc:
            generated_wo = {"error": str(exc)}
        try:
            from backend.app.db.repositories.aps_schedule_repo import invalidate_active_schedule
            invalidate_active_schedule(conn, reason="sop.py")
            aps.get_aps_overview(conn, factory=factory, plan_id="方案C", horizon_days=14)
        except Exception as exc:
            _LOG.warning("update_safety_stock aps refresh failed: %s", exc)

    bump_write_version(conn)
    append_audit(
        conn,
        actor=actor,
        action_type=(
            "人工调整分仓安全库存（分时段）" if use_schedule else "人工调整分仓安全库存"
        ),
        target_obj=f"{sid} @ {wcode}",
        before_val=f"安全线 {old_ss:,.0f} 箱",
        after_val=action_desc,
        approval_status="已生效",
        notes=(reason or f"快照 {snap_id}") + (f"；联动净需求 {net_delta:+,.0f} 箱" if net_delta else ""),
    )
    return {
        "sku_id": sid,
        "warehouse_code": wcode,
        "old_safety_stock": old_ss,
        "base_safety_stock": old_ss_base,
        "new_safety_stock": new_ss,
        "net_requirement_delta": net_delta,
        "schedule": schedule_info,
        "generated_work_order": generated_wo,
        "snapshot_id": snap_id,
        "health": health_loader(conn, factory=factory),
    }


def bulk_update_safety_stock(
    conn: sqlite3.Connection,
    *,
    scope_type: str = "sku",
    scope_value: str = "",
    target_days: float | None = None,
    safety_stock_qty: float | None = None,
    delta_pct: float | None = None,
    effective_from: str = "",
    effective_to: str = "",
    reason: str = "",
    actor: str = "库存计划员",
    factory: str = "all",
    health_loader: Any,
) -> dict[str, Any]:
    """整品类 / 全品类 / 单品批量安全库存调参（支持旺季分时段生效，到期自动回落）。"""
    from backend.app.services import snapshots

    _ensure_safety_schedule(conn)
    rows = conn.execute(
        """
        SELECT ws.sku_id, ws.warehouse_code, ws.safety_stock, ws.avg_wk_demand, s.category, s.main_line, s.status
        FROM warehouse_sku_stock ws JOIN skus s ON s.sku_id = ws.sku_id
        WHERE COALESCE(s.status, '在售') != '停产'
          AND (? = 'all' OR s.factory_code = ?)
        ORDER BY ws.sku_id, ws.warehouse_code
        """,
        (factory or "all", factory or "all"),
    ).fetchall()
    scope = (scope_type or "sku").strip()
    val = scope_value.strip()
    targets = [
        r for r in rows
        if scope == "all"
        or (scope == "category" and str(r["category"]) == val)
        or (scope == "sku" and str(r["sku_id"]).upper() == val.upper())
        or (scope == "warehouse" and str(r["warehouse_code"]).upper() == val.upper())
    ]
    if not targets:
        raise ValueError("所选范围下没有可调整的在售商品库存记录")
    if safety_stock_qty is not None and not (0 <= float(safety_stock_qty) <= 1000000):
        raise ValueError("批量安全库存箱数超出合理业务范围（0 ~ 1,000,000 箱）")
    if target_days is not None and not (0 <= float(target_days) <= 365):
        raise ValueError("批量目标天数超出合理业务范围（0 ~ 365 天）")
    if delta_pct is not None and not (-95 <= float(delta_pct) <= 300):
        raise ValueError("批量调整幅度超出合理业务范围（-95% ~ +300%）")
    use_schedule = bool(effective_from.strip() or effective_to.strip())
    ef = effective_from.strip()[:10] or _as_of_day(conn)
    et = effective_to.strip()[:10] or (date.fromisoformat(ef) + timedelta(days=60)).isoformat()
    if use_schedule and date.fromisoformat(et) < date.fromisoformat(ef):
        raise ValueError("生效结束日不得早于开始日")
    snap_id = snapshots.create_snapshot(
        conn,
        domain="sop_inventory",
        action_label=f"批量安全库存调参：{scope}:{val or '全部'}（{len(targets)} 条）",
        target_ref=f"{scope}:{val}",
        actor=actor,
    )
    changed = 0
    samples: list[dict[str, Any]] = []
    for r in targets:
        sid, wcode = str(r["sku_id"]), str(r["warehouse_code"])
        old_ss = float(r["safety_stock"] or 0.0)
        daily = max(1.0, float(r["avg_wk_demand"] or 0.0) / 7.0)
        if safety_stock_qty is not None:
            new_ss = max(0.0, float(safety_stock_qty))
        elif target_days is not None:
            new_ss = max(0.0, float(target_days) * daily)
        elif delta_pct is not None:
            new_ss = max(0.0, old_ss * (1.0 + float(delta_pct) / 100.0))
        else:
            continue
        new_ss = round(new_ss, 0)
        if abs(new_ss - old_ss) < 0.5:
            continue
        if use_schedule:
            inventory_repo.insert_ss_schedule_simple(
                conn,
                sku_id=sid,
                warehouse_code=wcode,
                safety_stock_qty=new_ss,
                effective_from=ef,
                effective_to=et,
                reason=reason or "批量旺季安全库存",
                actor=actor,
                created_at=now_iso(),
            )
        else:
            inventory_repo.set_warehouse_safety_stock(conn, wcode, sid, new_ss)
        changed += 1
        if len(samples) < 8:
            samples.append({"sku_id": sid, "warehouse_code": wcode, "old": old_ss, "new": new_ss})
    # 整品类生效时同步 finished_goods_inventory 汇总安全线
    if not use_schedule:
        for r in conn.execute("SELECT sku_id, SUM(safety_stock) AS tot FROM warehouse_sku_stock GROUP BY sku_id").fetchall():
            inventory_repo.set_fg_safety_stock(conn, str(r["sku_id"]), round(float(r["tot"] or 0.0), 0))
    bump_write_version(conn)
    append_audit(
        conn,
        actor=actor,
        action_type="批量安全库存调参（分时段）" if use_schedule else "批量安全库存调参",
        target_obj=f"{scope}:{val or '全部'}",
        before_val=f"{len(targets)} 条记录",
        after_val=f"调整 {changed} 条 · 生效 {ef}~{et}" if use_schedule else f"调整 {changed} 条",
        approval_status="已生效",
        notes=reason or f"快照 {snap_id}",
    )
    return {
        "scope_type": scope,
        "scope_value": val,
        "matched": len(targets),
        "changed": changed,
        "samples": samples,
        "schedule": {"effective_from": ef, "effective_to": et} if use_schedule else None,
        "snapshot_id": snap_id,
        "health": health_loader(conn, factory=factory),
    }
