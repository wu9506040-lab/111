"""APS V3 排程运维动作引擎（从 aps.py 零环拆解）：
1. 演示数据初始化补齐（ensure_aps_v3_seeded）；
2. 重排预览与强制重排（get_regenerate_preview / recompute_aps_v3）；
3. 同品类聚合换线序列优化（optimize_changeover_sequence）；
4. MES 派工同步与一键建议执行（sync_aps_to_mes / apply_aps_recommendation）；
5. 小批量工单同 SKU 合并与低量补齐（consolidate_small_batches）。
"""

from __future__ import annotations

import logging
import sqlite3
from collections import defaultdict
from datetime import date, timedelta
from typing import Any, Callable

from backend.app.db.connection import append_audit, now_iso
from backend.app.db.repositories import aps_schedule_repo, capacity_repo, work_order_repo
from backend.app.services.aps_calendar import _resolve_plan_week_start
from backend.app.services.aps_kpis import _total_setup_cip_hours
from backend.app.services.aps_solver import _line_sort_key, is_mo_frozen

_LOG = logging.getLogger(__name__)


def _load_overview(
    overview_loader: Callable[..., dict[str, Any]] | None,
    conn: Any,
    **kwargs: Any,
) -> dict[str, Any]:
    if overview_loader is None:
        raise RuntimeError("overview_loader callback must be injected by aps.py")
    return overview_loader(conn, **kwargs)


def ensure_aps_v3_seeded(conn: sqlite3.Connection, *, force_demo_seed: bool = False) -> None:
    """幂等补齐 V3.0 14 天双区甘特图演示种子（WP-D3：仅允许 demo_pack 显式安装调用，请求路径调用为 NO-OP）。"""
    if not force_demo_seed:
        return
    conn.execute(
        "CREATE TABLE IF NOT EXISTS system_seed_flags (flag_key TEXT PRIMARY KEY, done_at TEXT NOT NULL DEFAULT '')"
    )
    already = conn.execute("SELECT 1 FROM system_seed_flags WHERE flag_key = 'aps_v3_seeded'").fetchone()
    if already is not None:
        return

    week_start = _resolve_plan_week_start(conn)
    freeze_cutoff = (week_start + timedelta(days=3)).isoformat()
    w2_start = (week_start + timedelta(days=7)).isoformat()
    w2_end = (week_start + timedelta(days=13)).isoformat()

    # 1. 确保前 3 天硬冻结区存在已锁定工单（每条产线最早 1 笔已齐套工单）
    frozen_cnt = int(conn.execute("SELECT COUNT(*) AS c FROM work_orders WHERE is_frozen = 1").fetchone()["c"])
    if frozen_cnt == 0:
        rows = conn.execute(
            """
            SELECT mo_id, line_code, due_date
            FROM work_orders
            WHERE kitting_status = '齐套' AND due_date <= ?
            ORDER BY line_code, due_date, mo_id
            """,
            (freeze_cutoff,),
        ).fetchall()
        seen_lines: set[str] = set()
        for r in rows:
            lc = str(r["line_code"])
            if lc in seen_lines:
                continue
            seen_lines.add(lc)
            work_order_repo.update_work_order_fields(conn, str(r["mo_id"]), {"is_frozen": 1})

    # 2. 确保第 2 周（D9-D14）有丰富的食品饮料滚动工单，避免 14 天甘特图右半段大面积留白
    w2_late_start = (week_start + timedelta(days=9)).isoformat()
    w2_cnt = int(
        conn.execute(
            "SELECT COUNT(*) AS c FROM work_orders WHERE due_date >= ? AND due_date <= ?",
            (w2_late_start, w2_end),
        ).fetchone()["c"]
    )
    if w2_cnt < 8:
        from backend.app.services.food_factory_seed import build_aps_w2_seed_orders
        w2_seeds = build_aps_w2_seed_orders(week_start)
        _w2_cols = (
            "mo_id", "sku_id", "sku_name", "line_code", "line_name", "factory_code", "plan_qty", "plan_hours",
            "setup_hours", "net_rate", "due_date", "priority", "is_frozen", "kitting_status", "shortage_detail", "notes",
        )
        for s in w2_seeds:
            work_order_repo.upsert_work_order(conn, dict(zip(_w2_cols, s)), conflict_update_cols=())

    # 3. 确保 14 天窗口内至少有 1 个设备检修窗口（供甘特图展示设备保养停机块）
    pm_date = (week_start + timedelta(days=6)).isoformat()
    dt_cnt = int(
        conn.execute(
            "SELECT COUNT(*) AS c FROM downtime_events WHERE start_date >= ? AND start_date <= ?",
            (week_start.isoformat(), w2_end),
        ).fetchone()["c"]
    )
    if dt_cnt == 0:
        from backend.app.db.adapter import table_columns

        cols = set(table_columns(conn, "downtime_events"))
        if {"event_id", "line_code", "line_name", "factory_code", "down_type", "start_date", "end_date", "impact_h", "reason"}.issubset(cols):
            from backend.app.services.food_factory_seed import build_aps_default_downtime_event
            capacity_repo.insert_downtime_event(
                conn,
                build_aps_default_downtime_event(pm_date),
                ignore_conflict=True,
            )
    from backend.app.db.repositories import enterprise_config_repo
    enterprise_config_repo.mark_seed_flag(conn, "aps_v3_seeded", done_at=now_iso(), on_conflict="update")




def get_regenerate_preview(
    conn: sqlite3.Connection,
    *,
    factory: str = "all",
    horizon_days: int = 14,
    overview_loader: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """返回「按当前最新实况重新生成排产」弹窗所需的实时工厂现状快照。"""
    from backend.app.core import hooks
    from backend.app.services import planning_policy

    # 其余 3 处请求路径不再触发 demo 种子写入
    fac = factory or "all"
    ov = _load_overview(overview_loader, conn, factory=fac, plan_id="方案C", horizon_days=horizon_days)
    active = ov["active_plan"]
    items = active.get("items") or []
    frozen_cnt = sum(1 for it in items if it.get("is_frozen"))
    locked_cnt = int(
        conn.execute(
            "SELECT COUNT(*) AS c FROM work_orders WHERE is_frozen = 0 AND COALESCE(is_locked, 0) = 1 AND (? = 'all' OR factory_code = ?)",
            (fac, fac),
        ).fetchone()["c"]
    )
    pinned_cnt = int(
        conn.execute(
            """
            SELECT COUNT(*) AS c FROM work_orders
            WHERE is_frozen = 0
              AND (? = 'all' OR factory_code = ?)
              AND (COALESCE(pinned_start_date, '') != '' OR pinned_start_hour IS NOT NULL OR COALESCE(is_locked, 0) = 1 OR COALESCE(station_slot, 1) > 1)
            """,
            (fac, fac),
        ).fetchone()["c"]
    )
    shortage_cnt = sum(1 for it in items if it.get("kitting_status") == "缺料" or it.get("status") == "缺料待排")
    dt_cnt = len(ov.get("downtime_events") or [])
    net_res = hooks.call_hook("consensus.compute_net_requirements", conn, factory=fac)
    pol = planning_policy.get_shared_policy(conn)["policy"]
    strat = str(pol.get("line_selection_strategy") or "fastest_delivery")
    strat_labels = {
        "fastest_delivery": "最快交付优先",
        "lowest_changeover": "最低换线/CIP 损耗",
        "lowest_cost": "最低综合成本",
        "load_balance": "多线负载均衡",
    }
    return {
        "factory": fac,
        "horizon_days": horizon_days,
        "total_jobs": len(items),
        "frozen_count": frozen_cnt,
        "locked_count": locked_cnt,
        "pinned_manual_count": pinned_cnt,
        "shortage_wo_count": shortage_cnt,
        "active_downtime_count": dt_cnt,
        "pending_net_demand_cases": round(float(net_res.get("total_net_qty") or 0.0), 0),
        "pending_sku_count": int(net_res.get("pending_order_count") or 0),
        "line_selection_strategy": strat,
        "line_selection_label": strat_labels.get(strat, strat),
        "total_available_hours": round(sum(float(ls.get("available_hours") or 0.0) for ls in (active.get("line_summary") or [])), 1),
        "current_otd_pct": active.get("otd_pct", 0.0),
        "current_load_pct": active.get("load_pct", 0.0),
        "current_overtime_cost": active.get("overtime_cost", 0.0),
    }


def recompute_aps_v3(
    conn: sqlite3.Connection,
    *,
    factory: str = "all",
    horizon_days: int = 14,
    actor: str = "排程员",
    mode: str = "keep_locked",
    take_snapshot: bool = True,
    overview_loader: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """按当前最新实况重新生成 14 天有限产能排程（支持 3 种模式 + 自动拍 Undo 快照）：
    - keep_locked（默认）：严格保留 D1-D3 冻结区与人工锁单，同步最新物料齐套/节拍/班次/故障做局部重排；
    - clear_manual：保留 D1-D3 冻结区，清空全部非冻结区人工拖拽/锁单/并排锚点，一键恢复系统最优初稿；
    - sync_demand_full：先按最新销售共识预测+三仓效期现货+安全库存重算待产净需求并补齐弹性工单，再清空旧拖拽全线精排。
    """
    from backend.app.core import hooks
    from backend.app.db.cache import bump_write_version
    from backend.app.services import snapshots

    # 其余 3 处请求路径不再触发 demo 种子写入
    fac = factory or "all"
    eff_mode = mode if mode in ("keep_locked", "clear_manual", "sync_demand_full") else "keep_locked"
    mode_labels = {
        "keep_locked": "保留冻结与锁单 · 按最新实况局部重排",
        "clear_manual": "清空人工拖拽 · 恢复系统最优初稿",
        "sync_demand_full": "同步最新需求与库存 · 重建弹性工单并全线精排",
    }

    before_ov = _load_overview(overview_loader, conn, factory=fac, horizon_days=horizon_days)
    otd_before = float(before_ov["active_plan"].get("otd_pct") or 0.0)
    load_before = float(before_ov["active_plan"].get("load_pct") or 0.0)

    snap_id = ""
    if take_snapshot:
        try:
            snap_id = snapshots.create_snapshot(
                conn,
                domain="aps",
                action_label=f"按最新实况重排（{mode_labels[eff_mode]}）",
                target_ref=f"{fac}:{eff_mode}",
                actor=actor,
            )
        except Exception:
            snap_id = ""

    cleared_pins = 0
    synced_new_orders = 0

    if eff_mode in ("clear_manual", "sync_demand_full"):
        cleared_pins = work_order_repo.reset_unfrozen_pins(conn, factory=fac)

    # 同步最新的三层联动 SKU×产线净节拍到非冻结工单（确保产线/工艺提速或成熟度调整立即体现在工单时长上）
    from backend.app.services import rate_resolver

    _rctx_sync = rate_resolver.load_effective_rates(conn, factory="all")
    rate_map = {
        (sid_k, lc_k): max(10.0, float(entry.get("effective_rate") or 90.0))
        for (sid_k, lc_k), entry in (_rctx_sync.get("by_pair") or {}).items()
    }
    wo_rows = conn.execute(
        "SELECT mo_id, sku_id, line_code, plan_qty FROM work_orders WHERE is_frozen = 0 AND (? = 'all' OR factory_code = ?)",
        (fac, fac),
    ).fetchall()
    for wr in wo_rows:
        eff_rate = rate_map.get((str(wr["sku_id"]), str(wr["line_code"])))
        if eff_rate and eff_rate > 0:
            new_h = round(max(1.0, float(wr["plan_qty"] or 0.0) / eff_rate), 2)
            work_order_repo.update_work_order_fields(
                conn, str(wr["mo_id"]), {"net_rate": round(eff_rate, 1), "plan_hours": new_h}
            )

    if eff_mode == "sync_demand_full":
        try:
            gen_res = hooks.call_hook("consensus.generate_work_orders_from_demand", conn, factory=fac, actor=actor)
            synced_new_orders = int(gen_res.get("synced_work_orders") or 0)
        except Exception as _exc:
            _LOG.debug("recompute_aps_v3 sync_demand_full skipped: %s", _exc)
            synced_new_orders = 0

    aps_schedule_repo.invalidate_active_schedule(conn, reason="aps_v3_operations")
    bump_write_version(conn)
    ov = _load_overview(overview_loader, 
        conn,
        factory=fac,
        plan_id="方案C",
        horizon_days=horizon_days,
        optimize_changeover=(eff_mode in ("clear_manual", "sync_demand_full")),
        enforce_freeze=True,
    )
    manual_mo_ids = {
        str(r["mo_id"])
        for r in conn.execute(
            "SELECT mo_id FROM work_orders WHERE is_frozen = 0 AND (? = 'all' OR factory_code = ?) AND (COALESCE(pinned_start_date,'')!='' OR pinned_start_hour IS NOT NULL OR COALESCE(is_locked,0)=1)",
            (fac, fac),
        ).fetchall()
    }
    active = ov["active_plan"]
    from backend.app.services import aps_recompute_receipt as _rec_mod
    receipt = _rec_mod.build_recompute_receipt(
        before_ov, ov, mode=eff_mode, mode_label=mode_labels[eff_mode],
        cleared_manual_pins=cleared_pins, synced_new_orders=synced_new_orders,
        snapshot_id=snap_id, manual_mo_ids=manual_mo_ids,
    )
    if take_snapshot:
        receipt["version_tag"] = _rec_mod.record_recompute_version(
            conn, actor=actor, mode_label=mode_labels[eff_mode], changed_count=receipt["changed_count"],
        )
    ov["regenerate_summary"] = receipt
    otd_after, load_after = receipt["otd_after"], receipt["load_after"]
    append_audit(
        conn,
        actor=actor,
        action_type=f"按最新实况重排（{mode_labels[eff_mode]}）",
        target_obj=f"{horizon_days}天滚动排程 ({fac})",
        before_val=f"OTD {otd_before}% · 负荷 {load_before}%",
        after_val=f"OTD {otd_after}% · 负荷 {load_after}% · 清理手拖 {cleared_pins} 单 · 同步净需求 {synced_new_orders} 单",
        approval_status="已生效",
        notes=f"模式={eff_mode}" + (f" · 快照 {snap_id}" if snap_id else ""),
    )
    return ov


def optimize_changeover_sequence(
    conn: sqlite3.Connection,
    *,
    factory: str = "all",
    horizon_days: int = 14,
    actor: str = "排程员",
    take_snapshot: bool = True,
    overview_loader: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """一键少换线/少洗线智能排顺（适配食品过敏原 CIP / 日化香型色号 / 离散换模）：
    严格保护 D1–D3 冻结区与人工锁单，将同产线弹性工单按「无敏/浅色 → 含敏/深色 + 同 SKU 聚团」顺序优化重排，
    实测压缩换线与 CIP 清洗耗时，释放有效产能并留存回滚快照。
    """
    from backend.app.db.cache import bump_write_version
    from backend.app.services import planning_policy, snapshots

    # 其余 3 处请求路径不再触发 demo 种子写入
    fac = factory or "all"
    pol = planning_policy.get_shared_policy(conn)["policy"]
    co_mode = str(pol.get("changeover_mode") or "allergen_cip")
    co_labels = {
        "allergen_cip": "食品过敏原与口味少洗线排顺（无敏→含敏 · 同味聚团）",
        "color_scent_clean": "日化色号与香型清罐排顺（浅色→深色 · 同香聚团）",
        "mold_tooling": "离散制造少换模排顺（同模具/同规格聚团）",
        "none": "按同品连产与交期紧凑排顺",
    }

    before_ov = _load_overview(overview_loader, conn, factory=fac, horizon_days=horizon_days)
    total_co_before = _total_setup_cip_hours(before_ov)
    otd_before = float(before_ov["active_plan"].get("otd_pct") or 0.0)

    snap_id = ""
    if take_snapshot:
        try:
            snap_id = snapshots.create_snapshot(
                conn,
                domain="aps",
                action_label=f"一键智能排顺（{co_labels.get(co_mode, '少换产排顺')}）",
                target_ref=f"{fac}:{co_mode}",
                actor=actor,
            )
        except Exception:
            snap_id = ""

    # 识别食品过敏原/深色/同品类权重，实现真正的同品聚团与无敏→含敏重排
    def _family_rank(sku_name: str, category: str) -> tuple[int, str, str]:
        txt = f"{sku_name} {category}"
        if any(k in txt for k in ("花生", "坚果", "核桃", "杏仁")):
            tier = 3
        elif any(k in txt for k in ("巧克力", "可可", "咖啡", "红糖", "乳酸菌")):
            tier = 2
        elif any(k in txt for k in ("奶", "芝士", "奶油", "酥")):
            tier = 1
        else:
            tier = 0
        return (tier, category, sku_name)

    freeze_days = int(pol["freeze_days"]) if pol.get("freeze_days") is not None else 3
    freeze_mode = str(pol.get("freeze_mode") or "hybrid")
    before_items = before_ov["active_plan"].get("items") or []
    before_by_mo = {str(it.get("mo_id") or ""): it for it in before_items}

    flex_rows = conn.execute(
        """
        SELECT w.mo_id, w.sku_id, w.sku_name, COALESCE(s.category, '') AS category,
               w.line_code, w.due_date, w.plan_qty, w.plan_hours, w.net_rate,
               w.is_frozen, COALESCE(w.is_locked, 0) AS is_locked
        FROM work_orders w
        LEFT JOIN skus s ON s.sku_id = w.sku_id
        WHERE w.is_frozen = 0 AND COALESCE(w.is_locked, 0) = 0
          AND COALESCE(w.exec_status, '') != '已完工' AND COALESCE(w.plan_qty, 0) > 0
          AND (? = 'all' OR w.factory_code = ?)
        """,
        (fac, fac),
    ).fetchall()

    # 严格保护前 freeze_days 天冻结区内的工单与人工锁单，仅重排弹性区可调工单
    flex_eligible: list[dict[str, Any]] = []
    for r in flex_rows:
        d = dict(r)
        it_b = before_by_mo.get(str(d["mo_id"]))
        sd_idx = it_b.get("start_day") if it_b else None
        sup_unf = bool(it_b.get("supervisor_unfrozen")) if it_b else False
        if is_mo_frozen(sd_idx, freeze_days, d["is_frozen"], supervisor_unfrozen=sup_unf, freeze_mode=freeze_mode):
            continue
        if it_b and str(it_b.get("status") or "") == "缺料待排":
            continue
        flex_eligible.append(d)

    # 先清空弹性可调工单的旧 pinned 锚点，求得「换线优先 + 无敏→含敏聚团」的真实最优序列
    for d in flex_eligible:
        work_order_repo.update_work_order_fields(
            conn, str(d["mo_id"]), {"pinned_start_date": "", "pinned_start_hour": None}
        )
    aps_schedule_repo.invalidate_active_schedule(conn, reason="aps_v3_operations")

    cand_ov = _load_overview(overview_loader, 
        conn,
        factory=fac,
        plan_id="方案C",
        horizon_days=horizon_days,
        optimize_changeover=True,
        enforce_freeze=True,
    )
    cand_items = cand_ov["active_plan"].get("items") or []
    cand_by_mo = {str(it.get("mo_id") or ""): it for it in cand_items}

    by_line: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for d in flex_eligible:
        by_line[str(d["line_code"])].append(d)

    day_labels = before_ov.get("day_labels") or []
    flex_dates = [dl["date"] for i, dl in enumerate(day_labels) if i >= freeze_days and not dl.get("is_weekend")]
    if not flex_dates:
        flex_dates = [dl["date"] for dl in day_labels[freeze_days:]] or [dl["date"] for dl in day_labels]

    reordered_cnt = 0
    avg_rate = 95.0

    def _line_risk_and_setup(items_list: list[dict[str, Any]], lc: str) -> tuple[int, float]:
        risk = 0
        su = 0.0
        for it in items_list:
            if str(it.get("line_code") or "") != lc:
                continue
            st = str(it.get("status") or "")
            if st == "排不下" or (st == "已排产" and not it.get("on_time")):
                risk += 1
            su += float(it.get("setup_hours") or 0.0)
        return risk, round(su, 2)

    pinned_lines: list[str] = []
    for lcode in sorted(by_line.keys(), key=_line_sort_key):
        grp = by_line[lcode]
        if len(grp) <= 1:
            continue

        b_risk, b_su = _line_risk_and_setup(before_items, lcode)
        c_risk, c_su = _line_risk_and_setup(cand_items, lcode)
        # 交期底线保护：仅在候选少洗线方案不劣化该产线准时率且换线耗时不增加时采纳新序，否则保留原交期安全序
        use_cand = (c_risk <= b_risk) and (c_su <= b_su + 0.01)
        src_map = cand_by_mo if use_cand else before_by_mo

        def _opt_pos_key(x: dict[str, Any]) -> tuple[int, str, float, tuple[int, str, str], str]:
            ci = src_map.get(str(x["mo_id"]))
            if ci and str(ci.get("status") or "") == "已排产" and ci.get("start_date"):
                return (
                    0,
                    str(ci["start_date"])[:10],
                    float(ci.get("start_hour") or 8.0),
                    _family_rank(str(x["sku_name"]), str(x["category"])),
                    str(x["mo_id"]),
                )
            return (
                1,
                str(x.get("due_date") or ""),
                0.0,
                _family_rank(str(x["sku_name"]), str(x["category"])),
                str(x["mo_id"]),
            )

        grp.sort(key=_opt_pos_key)
        reordered_cnt += len(grp)
        pinned_lines.append(lcode)
        for idx, item in enumerate(grp):
            mid = str(item["mo_id"])
            ci = src_map.get(mid)
            if ci and str(ci.get("status") or "") == "已排产" and ci.get("start_date"):
                pin_date = str(ci["start_date"])[:10]
                # 减去自身换线/CIP 时长避免重算时把 setup 叠加两次导致顺延逾期
                raw_start_h = float(ci.get("start_hour") or 8.0) - float(ci.get("setup_hours") or 0.0)
                pin_hour = round(max(0.0, raw_start_h - 8.0), 2)
            else:
                pin_date = flex_dates[min(len(flex_dates) - 1, idx % max(1, len(flex_dates)))] if flex_dates else ""
                pin_hour = round(idx * 0.1, 2)
            note_suffix = co_mode if use_cand else f"{co_mode}·交期保护"
            work_order_repo.update_work_order_fields(
                conn,
                mid,
                {
                    "pinned_start_date": pin_date,
                    "pinned_start_hour": pin_hour,
                    "manual_override_note": f"智能排顺#{idx + 1}（{note_suffix}）",
                },
            )
            if item.get("net_rate"):
                avg_rate = float(item["net_rate"])

    aps_schedule_repo.invalidate_active_schedule(conn, reason="aps_v3_operations")
    bump_write_version(conn)
    ov = _load_overview(overview_loader, 
        conn,
        factory=fac,
        plan_id="方案C",
        horizon_days=horizon_days,
        enforce_freeze=True,
    )
    # 二次兜底校验：若任何单条产线因锚点取整导致逾期数增加，仅清除该线锚点以守住 OTD 不劣化
    after_items = ov["active_plan"].get("items") or []
    rolled_back_lines: list[str] = []
    for lcode in pinned_lines:
        b_risk, _ = _line_risk_and_setup(before_items, lcode)
        a_risk, _ = _line_risk_and_setup(after_items, lcode)
        if a_risk > b_risk:
            rolled_back_lines.append(lcode)
            for item in by_line[lcode]:
                work_order_repo.update_work_order_fields(
                    conn,
                    str(item["mo_id"]),
                    {"pinned_start_date": "", "pinned_start_hour": None, "manual_override_note": ""},
                )
    if rolled_back_lines:
        aps_schedule_repo.invalidate_active_schedule(conn, reason="aps_v3_operations")
        bump_write_version(conn)
        ov = _load_overview(overview_loader, 
            conn,
            factory=fac,
            plan_id="方案C",
            horizon_days=horizon_days,
            enforce_freeze=True,
        )
    total_co_after = _total_setup_cip_hours(ov)
    saved_h = round(max(0.0, total_co_before - total_co_after), 2)
    est_extra_cases = int(round(saved_h * avg_rate))
    ov["sequence_summary"] = {
        "changeover_mode": co_mode,
        "mode_label": co_labels.get(co_mode, "智能排顺"),
        "setup_before_hours": total_co_before,
        "setup_after_hours": total_co_after,
        "saved_hours": saved_h,
        "est_extra_cases": est_extra_cases,
        "reordered_jobs": reordered_cnt,
        "otd_before": otd_before,
        "otd_after": float(ov["active_plan"].get("otd_pct") or 0.0),
        "snapshot_id": snap_id,
    }
    append_audit(
        conn,
        actor=actor,
        action_type=f"一键智能排顺（{co_mode}）",
        target_obj=f"{horizon_days}天弹性排程 ({fac})",
        before_val=f"换线/CIP {total_co_before}h · OTD {otd_before}%",
        after_val=f"换线/CIP {total_co_after}h（节省 {saved_h}h ≈ {est_extra_cases}箱）· 重排 {reordered_cnt} 单",
        approval_status="已生效",
        notes=f"快照 {snap_id}" if snap_id else "沙箱推演",
    )
    return ov


def sync_aps_to_mes(
    conn: sqlite3.Connection,
    *,
    factory: str = "all",
    actor: str = "排程员",
) -> dict[str, Any]:
    """同步下发 MES：若治理中心开启 Shadow Mode，仅生成影子对比快照并阻断正式下发。"""
    from backend.app.db.adapter import safe_execute_optional

    shadow_mode = False
    flg = safe_execute_optional(
        conn,
        "SELECT is_enabled FROM gov_flags WHERE flag_key = 'shadow_mode'",
    )
    if flg is not None:
        row = flg.fetchone()
        if row is not None:
            shadow_mode = bool(int(row["is_enabled"] or 0))

    fac_q = factory or "all"
    frozen_rows = conn.execute(
        "SELECT mo_id, sku_id, line_code, factory_code, plan_qty, due_date, kitting_status FROM work_orders WHERE is_frozen = 1 AND COALESCE(kitting_status, '齐套') = '齐套' AND COALESCE(exec_status, '未开工') NOT IN ('已完工', '已关闭', '已取消', '已完成') AND (? = 'all' OR factory_code = ?) ORDER BY due_date, mo_id",
        (fac_q, fac_q),
    ).fetchall()
    dispatched_mos = [dict(r) for r in frozen_rows]
    frozen_cnt, _ts_now = len(dispatched_mos), now_iso()
    batch_no = f"MES-{_ts_now[:10].replace('-', '')}-{_ts_now[11:16].replace(':', '')}"
    if shadow_mode:
        append_audit(conn, actor=actor, action_type="MES影子模式拦截", target_obj=batch_no, before_val="Shadow Mode = ON", after_val=f"已留存 {frozen_cnt} 笔冻结工单影子快照，未向车间 MES 正式写入", approval_status="影子留存", notes="当前处于影子试运行模式，保护车间现场不被误下发")
        return {"mode": "shadow", "synced": False, "batch_no": batch_no, "frozen_count": frozen_cnt, "message": f"当前处于 Shadow Mode（影子试运行模式）：已留存 {frozen_cnt} 笔前 3 天冻结工单的影子对比快照（{batch_no}），未向车间 MES 正式下发。如需正式下发，请前往右上角 ⚙️ 治理中心关闭影子模式。"}
    outbox_id = ""
    try:
        from backend.app.services import connector_outbox
        ob = connector_outbox.enqueue_outbox(conn, connector_id="mes_dispatch", entity_type="work_orders_frozen_dispatch", payload={"batch_no": batch_no, "factory": fac_q, "work_orders": dispatched_mos}, idempotency_key=f"mes_sync:{fac_q}:{batch_no}")
        outbox_id = str(ob.get("outbox_id") or "")
    except Exception as exc:
        outbox_id = f"ERR:{type(exc).__name__}"
    append_audit(conn, actor=actor, action_type="同步下发MES", target_obj=batch_no, before_val="APS 冻结期工单", after_val=f"已入队 Outbox({outbox_id or batch_no}) 下发 {frozen_cnt} 笔冻结期齐套工单至车间 MES", approval_status="已生效", notes="正式模式同步下发")
    return {"mode": "live", "synced": True, "batch_no": batch_no, "outbox_id": outbox_id, "frozen_count": frozen_cnt, "dispatched_mo_ids": [str(m["mo_id"]) for m in dispatched_mos], "message": f"已将 {frozen_cnt} 笔前 3 天冻结期齐套工单写入 MES Outbox 队列（批次号：{batch_no}）。"}


def apply_aps_recommendation(
    conn: sqlite3.Connection,
    *,
    rec_id: str,
    factory: str = "all",
    actor: str = "排程主管",
    horizon_days: int = 14,
    overview_loader: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """一键把 AI 排程推荐应用到当前排程（带快照、可回滚，并返回改前/改后定量回执）。"""
    from backend.app.core import hooks
    from backend.app.db.cache import bump_write_version
    from backend.app.db.connection import append_audit
    from backend.app.services import snapshots

    before_ov = _load_overview(overview_loader, conn, factory=factory, horizon_days=horizon_days)
    recs = before_ov.get("ai_recommendations") or []
    rec = next((r for r in recs if str(r.get("id")) == rec_id), None)
    if rec is None:
        raise ValueError(f"未找到排程建议 {rec_id}，请刷新后重试")
    ops = list(rec.get("ops") or [])
    if not ops:
        raise ValueError("该建议当前没有可直接自动应用的排程操作（如缺料建议请先在库存健康启用替代料或催料）")
    snap_id = snapshots.create_snapshot(
        conn,
        domain="plan_bundle",
        action_label=f"应用AI排程建议：{rec.get('title', rec_id)[:60]}",
        target_ref=rec_id,
        actor=actor,
    )
    before_wb = before_ov.get("kpi_whitebox") or {}
    for op in ops:
        hooks.call_hook("sandbox.execute_op", conn, str(op["op_type"]), dict(op.get("payload") or {}), factory or "all", actor)
    bump_write_version(conn)
    after_ov = _load_overview(overview_loader, conn, factory=factory, horizon_days=horizon_days)
    after_wb = after_ov.get("kpi_whitebox") or {}
    before_otd = (before_wb.get("otd") or {})
    after_otd = (after_wb.get("otd") or {})
    b_cost = (before_ov.get("cost_breakdown") or {})
    a_cost = (after_ov.get("cost_breakdown") or {})
    improvement = {
        "otd_before_pct": round(float(before_otd.get("on_time") or 0) / max(1, int(before_otd.get("total_jobs") or 0)) * 100.0, 1),
        "otd_after_pct": round(float(after_otd.get("on_time") or 0) / max(1, int(after_otd.get("total_jobs") or 0)) * 100.0, 1),
        "risk_before": int((before_wb.get("risk") or {}).get("total_risk") or 0),
        "risk_after": int((after_wb.get("risk") or {}).get("total_risk") or 0),
        "setup_cip_before_h": float(b_cost.get("setup_hours") or 0) + float(b_cost.get("cip_hours") or 0),
        "setup_cip_after_h": float(a_cost.get("setup_hours") or 0) + float(a_cost.get("cip_hours") or 0),
        "overtime_cost_before": float(b_cost.get("overtime_cost_total_yuan") or 0),
        "overtime_cost_after": float(a_cost.get("overtime_cost_total_yuan") or 0),
    }
    append_audit(
        conn,
        actor=actor,
        action_type="应用AI排程建议",
        target_obj=f"{rec_id} · {rec.get('title', '')[:60]}",
        before_val=f"OTD {improvement['otd_before_pct']}% · 风险 {improvement['risk_before']} 笔",
        after_val=f"OTD {improvement['otd_after_pct']}% · 风险 {improvement['risk_after']} 笔",
        approval_status="已生效",
        notes=f"快照 {snap_id} · 执行 {len(ops)} 项排程操作",
    )
    return {
        "rec_id": rec_id,
        "applied_ops": [{"op_type": o["op_type"], "payload": o.get("payload")} for o in ops],
        "snapshot_id": snap_id,
        "improvement": improvement,
        "overview": after_ov,
    }





def consolidate_small_batches(
    conn: Any,
    *,
    factory: str = "all",
    merge_window_days: int = 7,
    min_batch_qty: float = 800.0,
    top_up_small: bool = True,
    actor: str = "计划员",
    overview_loader: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """小单合批 + 提前备库上浮：
    1) 将同一产线、同一 SKU 在 merge_window_days 天内的多笔非冻结/非锁单工单合并为 1 笔经济大单（取最早交期），减少碎单换线；
    2) 对仍低于经济批量（min_batch_qty，且不低于 SKU MOQ）的小单提前多做至经济批量进入备库。
    """
    import math
    from backend.app.services import snapshots as snap_svc

    snap = snap_svc.create_snapshot(
        conn,
        domain="aps",
        action_label="小单合批与提前备库",
        target_ref=f"factory={factory},window={merge_window_days}d,min_batch={int(min_batch_qty)}",
        actor=actor,
    )
    rows = conn.execute(
        """
        SELECT w.mo_id, w.sku_id, w.line_code, w.plan_qty, w.due_date, w.is_frozen,
               COALESCE(w.is_locked, 0) AS is_locked, COALESCE(w.kitting_status, '齐套') AS kitting_status,
               s.factory_code, COALESCE(s.pallet_qty, 50) AS pallet_qty
        FROM work_orders w
        JOIN skus s ON s.sku_id = w.sku_id
        WHERE COALESCE(w.is_frozen, 0) = 0 AND COALESCE(w.is_locked, 0) = 0
          AND (? = 'all' OR s.factory_code = ?)
        ORDER BY w.line_code, w.sku_id, w.due_date ASC, w.mo_id ASC
        """,
        (factory, factory),
    ).fetchall()

    # 1) 同产线同 SKU 邻近工单合批
    by_key: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_key[(str(r["line_code"]), str(r["sku_id"]))].append(dict(r))

    merged_groups = 0
    removed_orders = 0
    for (_lc, _sid), group in by_key.items():
        if len(group) < 2:
            continue
        i = 0
        while i < len(group):
            anchor = group[i]
            try:
                anchor_dt = date.fromisoformat(str(anchor["due_date"])[:10])
            except ValueError:
                i += 1
                continue
            absorbed: list[dict[str, Any]] = []
            j = i + 1
            while j < len(group):
                cand = group[j]
                try:
                    cand_dt = date.fromisoformat(str(cand["due_date"])[:10])
                except ValueError:
                    j += 1
                    continue
                if abs((cand_dt - anchor_dt).days) <= merge_window_days:
                    absorbed.append(cand)
                    j += 1
                else:
                    break
            if absorbed:
                total_qty = round(float(anchor["plan_qty"]) + sum(float(x["plan_qty"]) for x in absorbed), 0)
                work_order_repo.update_work_order_fields(conn, str(anchor["mo_id"]), {"plan_qty": total_qty})
                for x in absorbed:
                    work_order_repo.delete_work_order(conn, str(x["mo_id"]))
                    removed_orders += 1
                anchor["plan_qty"] = total_qty
                merged_groups += 1
            i = j

    # 2) 过小碎单提前多做至经济批量（按整托向上取整）
    topped_up_orders = 0
    added_prebuild_qty = 0.0
    if top_up_small and min_batch_qty > 0:
        small_rows = conn.execute(
            """
            SELECT w.mo_id, w.plan_qty, COALESCE(s.pallet_qty, 50) AS pallet_qty
            FROM work_orders w
            JOIN skus s ON s.sku_id = w.sku_id
            WHERE COALESCE(w.is_frozen, 0) = 0 AND COALESCE(w.is_locked, 0) = 0
              AND w.plan_qty < ?
              AND (? = 'all' OR s.factory_code = ?)
            """,
            (min_batch_qty, factory, factory),
        ).fetchall()
        for sr in small_rows:
            cur_q = float(sr["plan_qty"] or 0.0)
            pal = max(1.0, float(sr["pallet_qty"] or 50.0))
            target_q = float(math.ceil(min_batch_qty / pal) * pal)
            if target_q > cur_q:
                work_order_repo.update_work_order_fields(conn, str(sr["mo_id"]), {"plan_qty": target_q})
                topped_up_orders += 1
                added_prebuild_qty += target_q - cur_q

    append_audit(
        conn,
        actor=actor,
        action_type="小单合批与提前备库",
        target_obj=f"工厂={factory}",
        before_val=f"合批前弹性工单 {len(rows)} 笔",
        after_val=f"合并 {merged_groups} 组（减少 {removed_orders} 笔碎单）、提前备库上浮 {topped_up_orders} 笔（+{int(added_prebuild_qty):,}）",
        approval_status="已生效",
        notes=f"快照 {snap} · 同工艺连排已同步激活",
    )
    ov = _load_overview(overview_loader, conn, factory=factory)
    return {
        "snapshot_id": snap,
        "merged_groups": merged_groups,
        "removed_orders": removed_orders,
        "topped_up_orders": topped_up_orders,
        "added_prebuild_qty": round(added_prebuild_qty, 0),
        "saved_changeover_hours": round(removed_orders * 0.5, 1),
        "overview": ov,
    }
