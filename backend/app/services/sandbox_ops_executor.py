"""沙箱操作执行器、KPI 抽取与工单 Diff 计算（从 sandbox_engine.py 抽离，单向依赖零环）。"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from typing import Any

from backend.app.db.cache import bump_write_version
from backend.app.db.repositories import inventory_repo, master_repo, sku_repo
from backend.app.services import aps, aps_closed_loop, consensus, sop


def _describe_op(op_type: str, payload: dict[str, Any]) -> str:
    if op_type == "aps_optimize_sequence":
        return "一键少换线/少洗线智能排顺（同味/同敏聚团降 CIP 损耗）"
    if op_type == "aps_regenerate":
        m_map = {
            "keep_locked": "保留锁单局部重排",
            "clear_manual": "清空手拖恢复系统最优初稿",
            "sync_demand_full": "同步最新供需全量重排",
        }
        return f"按最新实况重新生成排产：{m_map.get(str(payload.get('mode') or 'keep_locked'), '局部重排')}"
    if op_type == "aps_drag_move":
        sh = payload.get("target_start_hour")
        sh_txt = f" +{sh}h" if sh is not None else ""
        return f"拖拽调产：{payload.get('mo_id')} → {payload.get('target_line_code')} ({payload.get('target_start_date')}{sh_txt})"
    if op_type == "aps_wo_qty_lock":
        parts = []
        if payload.get("new_qty") is not None:
            parts.append(f"改量 {payload.get('new_qty')}箱")
        if payload.get("is_locked") is not None:
            parts.append("人工锁单" if payload.get("is_locked") else "解除锁单")
        return f"微调工单 {payload.get('mo_id')}：{' / '.join(parts) or '调整'}"
    if op_type == "aps_sku_rate":
        return f"调SKU节拍：{payload.get('sku_id')}@{payload.get('line_code')} → {payload.get('net_rate') or payload.get('eff_factor')}箱/h"
    if op_type == "aps_daily_calendar":
        return f"调班次加班：{payload.get('line_code')} {payload.get('plan_date')} ({payload.get('shift_mode')})"
    if op_type == "aps_daily_calendar_batch":
        dates = payload.get("plan_dates") or []
        return f"批量调班：{payload.get('line_code')} {len(dates)}天 ({payload.get('shift_mode')})"
    if op_type == "aps_line_calendar_policy":
        return f"单线班制：{payload.get('line_code')} → {'7天连轴不停机' if payload.get('continuous_ops') else '错峰轮休'}"
    if op_type == "aps_parallel_add":
        return f"同线并排SKU：{payload.get('sku_id')} {payload.get('qty')}箱 → {payload.get('line_code')} (工位{payload.get('station_slot', 2)})"
    if op_type == "aps_wo_overlap":
        return f"调多工序重叠：{payload.get('mo_id')} (重叠{int(float(payload['overlap_ratio'] if payload.get('overlap_ratio') is not None else 0.0)*100)}%)"
    if op_type == "aps_ss_borrow_balance":
        return f"安全库存蓄水池借用平衡（{len(payload.get('adjustments') or [])} 笔）"
    if op_type == "aps_partial_delivery":
        return f"分批交付保发：{payload.get('mo_id')} 首批 {payload.get('first_batch_qty')}箱"
    if op_type == "aps_create_line":
        return f"新增备用产线：{payload.get('line_name')}"
    if op_type == "aps_downtime_create":
        return f"新增{payload.get('down_type', '停机')}({payload.get('event_category') or 'PM'})：{payload.get('line_code')} {payload.get('start_date')} ({payload.get('impact_h')}h)"
    if op_type == "aps_downtime_lifecycle":
        return f"设备处置({payload.get('action')})：#{payload.get('downtime_id')}"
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
    if op_type == "sop_toggle_alternate":
        return f"{'启用' if payload.get('enabled', True) else '关闭'}替代料：{payload.get('material_id')}"
    if op_type == "sop_material_delay":
        return f"模拟原料延迟：{payload.get('material_id')} 推迟 {payload.get('delay_days', 3)} 天"
    if op_type == "demand_upsert":
        return f"需求编辑：{payload.get('sku_id') or '全盘'} {payload.get('week_start')} → {payload.get('consensus_qty')}箱"
    if op_type == "demand_bulk_adjust":
        return f"需求批量调参：{float(payload.get('pct') or 0):+.1f}%"
    if op_type == "demand_promo_apply":
        return f"多SKU促销：{payload.get('promo_name', '临时大促')} (+{payload.get('lift_pct', 20)}%)"
    if op_type == "demand_generate_wo":
        return f"净需求转工单（安全库存 {payload.get('safety_stock_days')}天 / 物流 {payload.get('transit_lead_days')}天）"
    if op_type == "cost_shock_apply":
        cats = payload.get("categories") or ["all"]
        cat_txt = "全品类" if "all" in cats else "/".join(str(c) for c in cats)
        return f"成本冲击：{cat_txt} 原料成本 {float(payload.get('cost_shock_pct') or 0):+.1f}%"
    if op_type == "aps_sync_scenario_demand":
        return f"情景需求同步至排产工单（{len(payload.get('sku_deltas') or {})} 个 SKU 需求变化）"
    return f"沙箱操作：{op_type}"


def _execute_op(conn: Any, op_type: str, payload: dict[str, Any], factory: str, actor: str) -> dict[str, Any]:
    """在指定连接（隔离克隆库 / SAVEPOINT / 正式库）上执行真实确定性操作。"""
    p = dict(payload or {})
    if op_type == "aps_optimize_sequence":
        return aps.optimize_changeover_sequence(
            conn,
            factory=factory,
            horizon_days=int(p.get("horizon_days") or 14),
            actor=actor,
            take_snapshot=False,
        )
    if op_type == "aps_regenerate":
        return aps.recompute_aps_v3(
            conn,
            factory=factory,
            horizon_days=int(p.get("horizon_days") or 14),
            actor=actor,
            mode=str(p.get("mode") or "keep_locked"),
            take_snapshot=False,
        )
    if op_type == "aps_drag_move":
        return aps_closed_loop.drag_move_work_order(
            conn,
            mo_id=str(p["mo_id"]),
            target_line_code=str(p["target_line_code"]),
            target_start_date=str(p["target_start_date"]),
            target_due_date=p.get("target_due_date"),
            target_start_hour=p.get("target_start_hour"),
            factory=factory,
            actor=actor,
        )
    if op_type == "aps_wo_qty_lock":
        return aps_closed_loop.update_work_order_qty_or_lock(
            conn,
            mo_id=str(p["mo_id"]),
            new_qty=p.get("new_qty"),
            is_locked=p.get("is_locked"),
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
    if op_type == "aps_daily_calendar_batch":
        return aps_closed_loop.update_line_daily_calendar_batch(
            conn,
            line_code=str(p["line_code"]),
            plan_dates=list(p.get("plan_dates") or []),
            shift_mode=str(p.get("shift_mode") or "standard"),
            base_hours=p.get("base_hours"),
            overtime_hours=p.get("overtime_hours"),
            is_off=bool(p.get("is_off", False)),
            notes=str(p.get("notes") or ""),
            factory=factory,
            actor=actor,
        )
    if op_type == "aps_line_calendar_policy":
        return aps_closed_loop.update_line_calendar_policy(
            conn,
            line_code=str(p["line_code"]),
            continuous_ops=bool(p.get("continuous_ops", False)),
            rest_weekday=int(p.get("rest_weekday", 6)),
            parallel_stations=p.get("parallel_stations"),
            factory=factory,
            actor=actor,
        )
    if op_type == "aps_parallel_add":
        return aps_closed_loop.parallel_add_sku_to_line(
            conn,
            line_code=str(p["line_code"]),
            sku_id=str(p["sku_id"]),
            plan_date=str(p["plan_date"]),
            qty=float(p.get("qty") or 500.0),
            station_slot=int(p.get("station_slot") or 2),
            overlap_ratio=float(p.get("overlap_ratio") if p.get("overlap_ratio") is not None else 0.0),
            ss_borrow_qty=float(p.get("ss_borrow_qty") or 0.0),
            replenish_date=str(p.get("replenish_date") or ""),
            due_date=str(p.get("due_date") or ""),
            note=str(p.get("note") or ""),
            factory=factory,
            actor=actor,
        )
    if op_type == "aps_wo_overlap":
        return aps_closed_loop.update_wo_overlap_and_station(
            conn,
            mo_id=str(p["mo_id"]),
            overlap_ratio=p.get("overlap_ratio"),
            station_slot=p.get("station_slot"),
            manual_override_note=p.get("manual_override_note"),
            factory=factory,
            actor=actor,
        )
    if op_type == "aps_ss_borrow_balance":
        return aps_closed_loop.apply_safety_stock_balance(
            conn,
            adjustments=list(p.get("adjustments") or []),
            factory=factory,
            actor=actor,
        )
    if op_type == "aps_partial_delivery":
        return aps_closed_loop.apply_partial_delivery(
            conn,
            mo_id=str(p["mo_id"]),
            first_batch_qty=float(p["first_batch_qty"]),
            backorder_due_date=str(p["backorder_due_date"]),
            reason=str(p.get("reason") or ""),
            factory=factory,
            actor=actor,
        )
    if op_type == "aps_create_line":
        return aps.create_production_line(
            conn,
            line_name=str(p["line_name"]),
            factory_code=str(p.get("factory_code") or master_repo.get_default_factory_code(conn)),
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
            down_type=str(p.get("down_type") or "计划检修"),
            start_date=str(p["start_date"]),
            impact_h=float(p.get("impact_h") or 4.0),
            reason=str(p.get("reason") or ""),
            event_category=str(p.get("event_category") or ""),
            source=str(p.get("source") or ""),
            degraded_speed_pct=int(p.get("degraded_speed_pct") or 100),
            factory=factory,
            actor=actor,
        )
    if op_type == "aps_downtime_lifecycle":
        return aps_closed_loop.update_downtime_lifecycle(
            conn,
            downtime_id=int(p["downtime_id"]),
            action=str(p["action"]),
            delta_hours=float(p.get("delta_hours") or 2.0),
            actual_hours=p.get("actual_hours"),
            degraded_speed_pct=int(p.get("degraded_speed_pct") or 70),
            target_date=p.get("target_date"),
            impact_h=p.get("impact_h"),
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
    if op_type == "sop_toggle_alternate":
        return sop.toggle_material_alternate(
            conn,
            str(p["material_id"]),
            enabled=bool(p.get("enabled", True)),
            actor=actor,
        )
    if op_type == "sop_material_delay":
        mid = str(p.get("material_id") or "M-003").strip().upper()
        delay_d = max(1, min(30, int(p.get("delay_days") or 3)))
        mrow = conn.execute("SELECT eta_date FROM material_inventory WHERE material_id = ?", (mid,)).fetchone()
        base_eta = str(mrow["eta_date"] or "2026-12-10")[:10] if mrow else "2026-12-10"
        try:
            new_eta = (date.fromisoformat(base_eta) + timedelta(days=delay_d)).isoformat()
        except ValueError:
            new_eta = "2026-12-14"
        inventory_repo.update_material_fields(conn, mid, {"eta_date": new_eta})
        # 将依赖该物料的弹性工单标记为缺料待排，交由真实 APS 求解器反映真实齐套冲击
        sku_ids = [str(r["sku_id"]) for r in conn.execute("SELECT DISTINCT sku_id FROM bom_items WHERE material_id = ?", (mid,)).fetchall()]
        for sid in sku_ids:
            from backend.app.db.repositories import work_order_repo
            work_order_repo.mark_unfrozen_shortage_by_sku(conn, sid, f"{mid} 延迟 {delay_d} 天（新ETA {new_eta}）")
        from backend.app.db.repositories.aps_schedule_repo import invalidate_active_schedule
        invalidate_active_schedule(conn, reason="sandbox_engine.py")
        bump_write_version(conn)
        return {"material_id": mid, "new_eta": new_eta, "affected_skus": sku_ids}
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
    if op_type == "cost_shock_apply":
        return _apply_cost_shock(conn, p)
    if op_type == "aps_sync_scenario_demand":
        return _sync_scenario_demand_to_work_orders(conn, p, factory=factory, actor=actor)
    raise ValueError(f"不支持的沙箱操作类型：{op_type}")


def _apply_cost_shock(conn: Any, payload: dict[str, Any]) -> dict[str, Any]:
    """成本冲击情景：按原料成本占 COGS 约 60% 折算 SKU 单位成本与毛利率（克隆库/转正均可用，随快照回滚）。"""
    shock = float(payload.get("cost_shock_pct") or 0.0)
    cats_raw = payload.get("categories") or ["all"]
    cats = [str(c) for c in cats_raw] if isinstance(cats_raw, list) else [str(cats_raw)]
    rows = conn.execute("SELECT sku_id, category, unit_price, unit_cost, gross_margin FROM skus WHERE COALESCE(status,'') != '停产'").fetchall()
    updated = 0
    before_gm: list[float] = []
    after_gm: list[float] = []
    for r in rows:
        rd = dict(r)
        if "all" not in cats and str(rd.get("category") or "") not in cats:
            continue
        price = float(rd.get("unit_price") or 0.0)
        gm0 = float(rd.get("gross_margin") or 0.0)
        cost0 = float(rd.get("unit_cost") or 0.0) or price * (1.0 - gm0)
        if price <= 0:
            continue
        new_cost = max(0.0, cost0 * (1.0 + 0.6 * shock / 100.0))
        # 严禁把亏损保底成正毛利：成本高于售价时如实保留负毛利率（亏损预警）
        new_gm = max(-5.0, min(0.95, 1.0 - new_cost / price))
        before_gm.append(gm0)
        after_gm.append(new_gm)
        sku_repo.update_sku_cost_margin(conn, rd["sku_id"], round(new_cost, 2), round(new_gm, 4))
        updated += 1
    avg_delta_pt = round((sum(after_gm) - sum(before_gm)) / max(1, len(before_gm)) * 100.0, 2) if before_gm else 0.0
    return {"updated_skus": updated, "cost_shock_pct": shock, "avg_margin_delta_pt": avg_delta_pt}


def _sync_scenario_demand_to_work_orders(conn: Any, payload: dict[str, Any], *, factory: str, actor: str) -> dict[str, Any]:
    """把需求情景差值同步到排产工单池：近期增量新建弹性工单，近期减量收缩非冻结工单，随后由 APS 真实重排。"""
    sku_deltas = payload.get("sku_deltas") or {}
    near_weeks = set(str(w) for w in (payload.get("near_weeks") or []))
    created: list[dict[str, Any]] = []
    reduced: list[dict[str, Any]] = []
    for sku_id, wk_map in sku_deltas.items():
        if not isinstance(wk_map, dict):
            continue
        near_delta = sum(float(v or 0.0) for w, v in wk_map.items() if w in near_weeks or not near_weeks)
        total_delta = sum(float(v or 0.0) for v in wk_map.values())
        if abs(near_delta) < 15.0:
            continue
        sku_row = conn.execute("SELECT * FROM skus WHERE sku_id = ?", (str(sku_id),)).fetchone()
        if sku_row is None:
            continue
        sku = dict(sku_row)
        line_code = str(sku.get("main_line") or master_repo.get_default_line_code(conn)).upper()
        rate_row = conn.execute(
            "SELECT net_rate FROM sku_line_rates WHERE sku_id = ? AND line_code = ?",
            (str(sku_id), line_code),
        ).fetchone()
        if rate_row is None:
            rate_row = conn.execute("SELECT net_rate FROM production_lines WHERE line_code = ?", (line_code,)).fetchone()
        net_rate = max(10.0, float((dict(rate_row).get("net_rate") if rate_row is not None else 60.0) or 60.0))
        if near_delta > 0:
            # 到期日取近期窗口最后一周周末（避免落到过去）
            wk_list = sorted(near_weeks) if near_weeks else []
            if wk_list:
                last_wk = datetime.strptime(wk_list[-1][:10], "%Y-%m-%d").date()
                due_d = last_wk + timedelta(days=6)
            else:
                due_d = date.today() + timedelta(days=5)
            due_s = due_d.isoformat()
            qty = round(float(near_delta), 0)
            for _ in range(5):
                mo_id = f"MO-SB-{uuid.uuid4().hex[:6].upper()}"
                if conn.execute("SELECT 1 FROM work_orders WHERE mo_id = ?", (mo_id,)).fetchone() is None:
                    break
            line_row = conn.execute("SELECT line_name FROM production_lines WHERE line_code = ?", (line_code,)).fetchone()
            line_name = str(dict(line_row).get("line_name") if line_row is not None else line_code)
            kit_status, kit_detail, kit_dem, kit_gap, kit_ratio = "缺料", "", 0.0, 0.0, 0.0
            try:
                from backend.app.services import aps_closed_loop as _acl

                kres = _acl.evaluate_wo_kitting(conn, str(sku_id), qty, due_date=due_s)
                kit_status = str(kres.get("kitting_status") or "缺料")
                kit_detail = str(kres.get("shortage_detail") or "")
                kit_dem = float(kres.get("mat_demand_total") or 0.0)
                kit_gap = float(kres.get("mat_gap_total") or 0.0)
                kit_ratio = float(kres.get("max_gap_ratio") or 0.0)
            except Exception:
                kit_status = "缺料"
            from backend.app.db.repositories import work_order_repo
            work_order_repo.insert_work_order(
                conn,
                {
                    "mo_id": mo_id,
                    "sku_id": str(sku_id),
                    "sku_name": str(sku.get("sku_name") or ""),
                    "line_code": line_code,
                    "line_name": line_name,
                    "factory_code": str(sku.get("factory_code") or master_repo.get_default_factory_code(conn, preferred=factory)),
                    "plan_qty": qty,
                    "plan_hours": round(qty / net_rate, 2),
                    "setup_hours": 0.5,
                    "net_rate": round(net_rate, 1),
                    "due_date": due_s,
                    "priority": "高",
                    "is_frozen": 0,
                    "kitting_status": kit_status,
                    "shortage_detail": kit_detail,
                    "mat_demand_total": kit_dem,
                    "mat_gap_total": kit_gap,
                    "max_gap_ratio": kit_ratio,
                    "notes": f"多因子情景需求同步（近期 {near_delta:+.0f} 箱 / 全景 {total_delta:+.0f} 箱）",
                    "order_level": "FG",
                    "station_slot": 1,
                    "overlap_ratio": 0.35,
                    "exec_status": "未开工",
                },
            )
            created.append({"mo_id": mo_id, "sku_id": sku_id, "qty": qty, "line_code": line_code, "due_date": due_s, "near_delta": round(near_delta, 0)})
        else:
            remaining = abs(float(near_delta))
            flex_rows = conn.execute(
                """
                SELECT mo_id, plan_qty, net_rate FROM work_orders
                WHERE sku_id = ? AND COALESCE(is_frozen,0) = 0 AND COALESCE(exec_status,'') != '已完工' AND COALESCE(plan_qty,0) > 0
                ORDER BY due_date DESC, mo_id DESC
                """,
                (str(sku_id),),
            ).fetchall()
            for fr in flex_rows:
                if remaining < 5.0:
                    break
                fd = dict(fr)
                cur_qty = float(fd.get("plan_qty") or 0.0)
                cut = min(cur_qty, remaining)
                new_qty = round(cur_qty - cut, 0)
                w_rate = max(10.0, float(fd.get("net_rate") or net_rate))
                if new_qty < 40.0:
                    new_qty = 0.0
                from backend.app.db.repositories import work_order_repo
                work_order_repo.update_work_order_fields(
                    conn,
                    fd["mo_id"],
                    {
                        "plan_qty": new_qty,
                        "plan_hours": round(new_qty / w_rate, 2),
                        "notes": f"多因子情景需求收缩（近期 {near_delta:+.0f} 箱）",
                    },
                )
                remaining -= cut
                reduced.append({"mo_id": str(fd["mo_id"]), "sku_id": sku_id, "new_qty": new_qty, "cut": round(cut, 0)})
    return {
        "created_work_orders": len(created),
        "reduced_work_orders": len(reduced),
        "created": created[:12],
        "reduced": reduced[:12],
    }


def _extract_kpis(conn: Any, factory: str, *, skip_demand_board: bool = False, cached_demand_bd: dict[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    from backend.app.services.sandbox_fastpath import build_lightweight_demand_board as _lw_db
    aps_ov = aps.get_aps_overview(conn, factory=factory, plan_id="方案C", horizon_days=14, include_alternatives=False)
    demand_bd = cached_demand_bd if cached_demand_bd is not None else (_lw_db(conn, factory, aps_ov) if skip_demand_board else consensus.get_consensus_board(conn, version=None, factory=factory, horizon_weeks=8)); mat_v3 = sop.get_materials_v3(conn, factory=factory)
    ap = aps_ov["active_plan"]
    rec = demand_bd.get("reconciliation_summary") or {}
    lines = ap.get("line_summary") or []
    max_load = max((float(x.get("load_pct") or 0.0) for x in lines), default=0.0)
    bn_line = max(lines, key=lambda x: float(x.get("load_pct") or 0.0)) if lines else None
    gap_cases = round(
        float(rec.get("total_supply_gap") if rec.get("total_supply_gap") is not None else (float(rec.get("total_aps_scheduled_qty") or 0.0) - float(rec.get("total_consensus_qty") or 0.0))),
        0,
    )
    setup_cip = round(float(ap.get("setup_hours") or 0.0) + float(ap.get("cip_hours") or 0.0), 1)
    # 真实利润核算（全站统一 SSOT 口径）：绝不捏造 ¥45/36%，真实亏损按负数计入，延期扣营收 8% 违约金
    from backend.app.services.finance_math import resolve_sku_economics

    sku_econ = {
        str(r["sku_id"]): resolve_sku_economics(r["unit_price"], r["unit_cost"], r["gross_margin"])
        for r in conn.execute("SELECT sku_id, unit_price, unit_cost, gross_margin FROM skus").fetchall()
    }
    gross_margin_yuan = 0.0
    revenue_yuan_total = 0.0
    variable_cost_yuan_total = 0.0
    pure_gross_margin_total = 0.0
    late_penalty_yuan_total = 0.0
    order_breakdown: list[dict[str, Any]] = []
    loss_sku_ids: set[str] = set()
    unpriced_sku_ids: set[str] = set()
    for it in ap.get("items") or []:
        if str(it.get("status") or "") == "已排产":
            sid = str(it.get("sku_id") or "")
            ec = sku_econ.get(sid)
            if ec is None or ec["is_unpriced"]:
                unpriced_sku_ids.add(sid)
                continue
            if ec["is_loss_making"]:
                loss_sku_ids.add(sid)
            q = float(it.get("plan_qty") or 0.0)
            up = float(ec["unit_price"])
            uc = float(ec["unit_cost"])
            rev = q * up
            vcost = q * uc
            base_profit = q * float(ec["unit_profit"])
            # 延期违约扣减营收 8%（始终扩大亏损或减少盈利，不会反过来“减少亏损”）
            late_penalty = 0.0 if it.get("on_time", True) else (rev * 0.08)
            revenue_yuan_total += rev
            variable_cost_yuan_total += vcost
            pure_gross_margin_total += base_profit
            late_penalty_yuan_total += late_penalty
            gross_margin_yuan += (base_profit - late_penalty)
            order_breakdown.append({
                "mo_id": str(it.get("mo_id") or ""),
                "sku_id": sid,
                "sku_name": str(it.get("sku_name") or sid),
                "line_code": str(it.get("line_code") or ""),
                "plan_qty": round(q, 1),
                "unit_price": round(up, 2),
                "unit_cost": round(uc, 2),
                "revenue_yuan": round(rev, 1),
                "variable_cost_yuan": round(vcost, 1),
                "gross_margin_yuan": round(base_profit, 1),
                "late_penalty_yuan": round(late_penalty, 1),
                "on_time": bool(it.get("on_time", True)),
            })
    from backend.app.services import planning_policy as _pp_sb

    _sb_pol = _pp_sb.get_shared_policy(conn)["policy"]
    setup_cip_rate = float(_sb_pol.get("changeover_downtime_cost_per_hour", 380.0) or 380.0)
    breakdown_rate = float(_sb_pol.get("breakdown_downtime_cost_per_hour", 900.0) or 900.0)
    ot_rate = float(_sb_pol.get("overtime_cost_per_hour", 1240.0) or 1240.0)

    ot_cost = float(ap.get("overtime_cost") or 0.0)
    setup_cip_loss_yuan = round(setup_cip * setup_cip_rate, 1)
    # v13.2 真实核算突发停机直接损失（空转人工 + 设备折旧 + 启停损耗，按策略中心费率核算，不含计划内年度大修 PM）
    dt_blocks = ap.get("downtime_blocks") or []
    breakdown_hours = 0.0
    for _db in dt_blocks:
        _cat = str(_db.get("event_category") or "").upper()
        _dtype = str(_db.get("down_type") or "")
        if _cat == "BD" or any(k in _dtype for k in ("突发", "故障", "停电", "限电", "急停")):
            breakdown_hours += float(_db.get("impact_h") or 0.0)
    breakdown_hours = round(breakdown_hours, 1)
    downtime_loss_yuan = round(breakdown_hours * breakdown_rate, 0)
    sales_revenue_yuan = round(revenue_yuan_total, 1)
    sales_revenue_wan = round(sales_revenue_yuan / 10000.0, 2)
    net_profit_yuan = round(pure_gross_margin_total - late_penalty_yuan_total - ot_cost - setup_cip_loss_yuan - downtime_loss_yuan, 1)
    net_profit_wan = round(net_profit_yuan / 10000.0, 2)
    order_breakdown.sort(key=lambda x: (-x["late_penalty_yuan"], -x["gross_margin_yuan"]))
    financial_whitebox = {
        "horizon_label": "14 天排程净利",
        "formula_text": "排产营收 − 物料与制造变动成本 = 预计贡献毛利；预计贡献毛利 − 换线/CIP 损耗 − 班次加班费 − 突发停机损失 − 延期违约扣款 = 14 天排程净贡献",
        "sales_revenue_yuan": sales_revenue_yuan,
        "sales_revenue_wan": sales_revenue_wan,
        "revenue_yuan": sales_revenue_yuan,
        "variable_cost_yuan": round(variable_cost_yuan_total, 1),
        "gross_margin_yuan": round(pure_gross_margin_total, 1),
        "setup_cip_hours": setup_cip,
        "setup_cip_rate_per_hour": setup_cip_rate,
        "setup_cip_loss_yuan": setup_cip_loss_yuan,
        "overtime_rate_per_hour": ot_rate,
        "overtime_cost_yuan": round(ot_cost, 1),
        "breakdown_hours": breakdown_hours,
        "breakdown_rate_per_hour": breakdown_rate,
        "downtime_loss_yuan": round(downtime_loss_yuan, 1),
        "late_penalty_yuan": round(late_penalty_yuan_total, 1),
        "net_profit_yuan": net_profit_yuan,
        "net_profit_wan": net_profit_wan,
        "scheduled_order_count": len(order_breakdown),
        "order_breakdown": order_breakdown[:15],
    }

    kpis = {
        "otd_pct": float(ap.get("otd_pct") or 0.0),
        "late_jobs": int(ap.get("late_jobs") or 0),
        "overflow_jobs": int(ap.get("overflow_jobs") or 0),
        "shortage_jobs": int(ap.get("shortage_jobs") or 0),
        "total_jobs": int(ap.get("total_jobs") or 0),
        "avg_load_pct": float(ap.get("load_pct") or 0.0),
        "max_line_load_pct": round(max_load, 1),
        "max_load_line_code": str(bn_line.get("line_code") or "") if bn_line else "",
        "bottleneck_line": str(bn_line.get("line_name") or "") if bn_line else "",
        "risk_bottleneck_line": str((aps_ov.get("bottleneck_line") or {}).get("line_name") or (bn_line.get("line_name") if bn_line else "")),
        "risk_bottleneck_load_pct": round(float((aps_ov.get("bottleneck_line") or {}).get("load_pct") or max_load), 1),
        "overloaded_days_count": int(ap.get("overloaded_days_count") or 0),
        "setup_and_cip_hours": setup_cip,
        "overtime_cost_yuan": ot_cost,
        "kitting_rate_pct": float(mat_v3.get("kpis", {}).get("kitting_rate_pct") or 0.0),
        "blocked_wo_count": int(mat_v3.get("kpis", {}).get("blocked_wo_count") or 0),
        "demand_total_qty": float(rec.get("total_consensus_qty") or 0.0),
        "scheduled_total_qty": float(rec.get("total_aps_scheduled_qty") or 0.0),
        "gap_cases": gap_cases,
        "fulfillment_rate_pct": float(rec.get("fulfillment_rate_pct") or 0.0),
        "sales_revenue_yuan": sales_revenue_yuan,
        "sales_revenue_wan": sales_revenue_wan,
        "net_profit_wan": net_profit_wan,
        "available_hours": round(float(ap.get("available_hours") or 0.0), 1),
        "breakdown_hours": breakdown_hours,
        "downtime_loss_yuan": downtime_loss_yuan,
        "loss_sku_count": len(loss_sku_ids),
        "unpriced_sku_count": len(unpriced_sku_ids),
        "financial_whitebox": financial_whitebox,
    }
    # P0-1 单一快照同源写入：确保 APS 概览与沙箱汇总表共享同一份最高负荷与核心 KPI
    aps_ov["sandbox_unified_kpis"] = dict(kpis)
    return kpis, aps_ov, demand_bd


def compute_wo_diff(formal_ov: dict[str, Any], sandbox_ov: dict[str, Any]) -> dict[str, Any]:
    """逐单 Diff 对比（正式基线 vs 沙箱方案）：清晰列出新增、取消、改线/移日/改量/状态变化工单与真实瓶颈冲突告警。"""
    f_items = {str(it["mo_id"]): it for it in (formal_ov.get("active_plan", {}).get("items") or [])}
    s_items = {str(it["mo_id"]): it for it in (sandbox_ov.get("active_plan", {}).get("items") or [])}

    added: list[dict[str, Any]] = []
    removed: list[dict[str, Any]] = []
    modified: list[dict[str, Any]] = []

    for mid, sit in s_items.items():
        if mid not in f_items:
            added.append({
                "mo_id": mid,
                "sku_id": str(sit.get("sku_id") or ""),
                "sku_name": str(sit.get("sku_name") or ""),
                "line_code": str(sit.get("line_code") or ""),
                "plan_qty": float(sit.get("plan_qty") or 0.0),
                "plan_hours": float(sit.get("plan_hours") or 0.0),
                "start_date": str(sit.get("start_date") or ""),
                "end_date": str(sit.get("end_date") or ""),
                "due_date": str(sit.get("due_date") or ""),
                "on_time": bool(sit.get("on_time", True)),
                "status": str(sit.get("status") or ""),
                "change_summary": f"新增工单 → {sit.get('line_code')} ({sit.get('start_date') or '待排'} · {float(sit.get('plan_qty') or 0):,.0f}箱)",
            })
        else:
            fit = f_items[mid]
            diffs: list[str] = []
            if str(fit.get("line_code")) != str(sit.get("line_code")):
                diffs.append(f"换线 {fit.get('line_code')}→{sit.get('line_code')}")
            if str(fit.get("start_date")) != str(sit.get("start_date")) or str(fit.get("end_date")) != str(sit.get("end_date")):
                diffs.append(f"排期 {fit.get('start_date') or '待排'}→{sit.get('start_date') or '待排'}")
            if abs(float(fit.get("plan_qty") or 0) - float(sit.get("plan_qty") or 0)) > 0.5:
                diffs.append(f"数量 {float(fit.get('plan_qty') or 0):,.0f}→{float(sit.get('plan_qty') or 0):,.0f}箱")
            if abs(float(fit.get("plan_hours") or 0) - float(sit.get("plan_hours") or 0)) > 0.2:
                diffs.append(f"工时 {fit.get('plan_hours')}h→{sit.get('plan_hours')}h")
            if str(fit.get("status")) != str(sit.get("status")):
                diffs.append(f"状态 {fit.get('status')}→{sit.get('status')}")
            elif bool(fit.get("on_time", True)) != bool(sit.get("on_time", True)):
                diffs.append("转为准时" if sit.get("on_time") else "转为延期")
            if diffs:
                modified.append({
                    "mo_id": mid,
                    "sku_id": str(sit.get("sku_id") or ""),
                    "sku_name": str(sit.get("sku_name") or ""),
                    "before_line": str(fit.get("line_code") or ""),
                    "after_line": str(sit.get("line_code") or ""),
                    "before_start": str(fit.get("start_date") or ""),
                    "after_start": str(sit.get("start_date") or ""),
                    "before_qty": float(fit.get("plan_qty") or 0.0),
                    "after_qty": float(sit.get("plan_qty") or 0.0),
                    "before_on_time": bool(fit.get("on_time", True)),
                    "after_on_time": bool(sit.get("on_time", True)),
                    "status": str(sit.get("status") or ""),
                    "change_summary": "；".join(diffs),
                })

    for mid, fit in f_items.items():
        if mid not in s_items:
            removed.append({
                "mo_id": mid,
                "sku_id": str(fit.get("sku_id") or ""),
                "sku_name": str(fit.get("sku_name") or ""),
                "line_code": str(fit.get("line_code") or ""),
                "plan_qty": float(fit.get("plan_qty") or 0.0),
                "change_summary": f"取消/合并移除 ({fit.get('line_code')} · {float(fit.get('plan_qty') or 0):,.0f}箱)",
            })

    # 基于真实求解结果汇总冲突告警（杜绝虚增利润掩盖超载）
    conflict_alerts: list[dict[str, str]] = []
    for ls in sandbox_ov.get("active_plan", {}).get("line_summary") or []:
        lp = float(ls.get("load_pct") or 0.0)
        if lp >= 95.0:
            conflict_alerts.append({
                "level": "risk" if lp >= 100.0 else "warn",
                "target": str(ls.get("line_code") or ""),
                "message": f"瓶颈产线超载告警：{ls.get('line_name')} 负荷达 {lp}%（已排 {ls.get('scheduled_hours')}h / 可用 {ls.get('available_hours')}h）",
            })
    for sit in s_items.values():
        if str(sit.get("status") or "") == "排不下":
            conflict_alerts.append({
                "level": "risk",
                "target": str(sit["mo_id"]),
                "message": f"溢出排不下：{sit['mo_id']} ({sit.get('sku_name')}) 在 {sit.get('line_code')} 产能不足",
            })
        elif str(sit.get("status") or "") == "缺料待排":
            conflict_alerts.append({
                "level": "warn",
                "target": str(sit["mo_id"]),
                "message": f"缺料拦截：{sit['mo_id']} ({sit.get('sku_name')}) — {sit.get('shortage_detail') or '原料未齐套'}",
            })
    for m in modified:
        if m["before_on_time"] and not m["after_on_time"]:
            conflict_alerts.append({
                "level": "risk",
                "target": m["mo_id"],
                "message": f"新增延期风险：{m['mo_id']} ({m['sku_name']}) 由准时变为延期（{m['change_summary']}）",
            })

    try:
        from app.services.aps_enterprise_constraints import compute_schedule_stability
    except ImportError:
        from backend.app.services.aps_enterprise_constraints import compute_schedule_stability
    base_diff = {
        "added_count": len(added),
        "removed_count": len(removed),
        "modified_count": len(modified),
        "added": added,
        "removed": removed,
        "modified": modified,
        "conflict_alerts": conflict_alerts[:12],
    }
    base_diff["schedule_stability"] = compute_schedule_stability(
        list(f_items.values()), list(s_items.values()), base_diff
    )
    return base_diff
