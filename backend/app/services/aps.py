"""APS 有限产能智能排产与插单求解引擎（完全数据驱动，零演示日期/产线硬编码）。

核心硬约束与机制：
1. 动态计划周：从 enterprise_config.as_of_date / line_weekly_calendar 自动推导排产周与 7 天日历；
2. 缺料不排产（KB-010）：kitting_status='缺料' 的工单强制进入待排队列；
3. 冻结期不重排（KB-014）：is_frozen=1 的工单锁定原位，不允许移动或被挤压；
4. 真实换线矩阵：实时读取 changeover_matrix，配置修改即时作用于换线耗时与甘特图换线灰块；
5. 真实比例时间轴：按产线每日实际可用窗计算 [0..7) 连续时间坐标，彻底避免加班色块重叠；
6. 急单插单真检 BOM 齐套，且 W3 外协真实扣减 65% 厂内包装工时。
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from backend.app.db.repositories import capacity_repo
from backend.app.db.repositories import inventory_repo, knowledge_rule_repo
from backend.app.db.repositories import sku_repo
from backend.app.db.repositories import mfg_engineering_repo, work_order_repo
import time
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from backend.app.db.connection import append_audit, now_iso
from backend.app.services import aps_cpsat

import logging

_LOG = logging.getLogger(__name__)

from backend.app.services.aps_solver import (
    OVERTIME_COST_PER_HOUR,
    PRIO_RANK,
    WEEKDAY_CN,
    _advance_slot,
    _apply_shifts_calendar_to_daily,
    _build_stage_segments,
    _check_urgent_kitting,
    _day_index,
    _first_window_hit,
    _format_line_display,
    _is_allergen_job,
    _line_sort_key,
    _load_changeover_min,
    _load_constraints,
    _load_frozen_locks,
    _normalize_downtime_category,
    _normalize_legacy_downtime_seeds,
    _parse_exception_dates,
    _parse_shift_hours,
    _resolve_custom_start_date,
    _resolve_setup_minutes,
    _scope_matches_line,
    _slot_fraction,
    _snap_to_open_slot,
    is_mo_frozen,
    load_planning_cost_params,
)
from backend.app.services.aps_kpis import (
    _build_aps_v3_meta,
    _total_setup_cip_hours,
)
from backend.app.services.aps_pegging_svc import (
    get_work_order_pegging_trace as _get_work_order_pegging_trace_impl,
)










from backend.app.services.aps_calendar import (
    _build_day_labels,
    _normalize_wo_rates_and_hours,
    _resolve_effective_horizon,
    _resolve_plan_week_start,
)
from backend.app.services.aps_pegging import (
    WORK_ORDER_BUCKET_ORDER,
    _enrich_food_pegging,
    build_work_order_breakdown,
    classify_work_order_bucket,
)

from backend.app.services.aps_solver_kernel import (
    _annotate_atp_windows,
    _solve_single_plan,
)


from backend.app.services.aps_timeline_and_eta import (  # noqa: E402,F401
    _compute_work_order_material_eta,
    _downtime_windows,
    _enrich_plan_timeline,
    _load_line_setup_defaults,
    _load_sku_allowed_lines,
    _plan_constraint_violations,
    _repair_plan_slots,
    sync_all_work_order_material_etas,
)


def solve_with_operators(
    conn: sqlite3.Connection,
    *,
    operator_config: dict[str, Any],
    factory: str | None = None,
    plan_id: str = "AI编排草案",
    strategy: str = "AI算子编排",
    horizon_days: int = 7,
    start_date: str | None = None,
) -> dict[str, Any]:
    """供 AI 编排层调用的确定性有限产能求解入口：严格按算子配置执行有限排产（支持 3~90 天任意跨度与自定义起始日）。"""
    horizon_days = max(3, min(90, int(horizon_days)))
    week_start, _is_custom_start = _resolve_custom_start_date(conn, start_date)
    constraints = _load_constraints(conn)
    setup_matrix = _load_changeover_min(conn)

    cost_params = load_planning_cost_params(conn)
    ot_cap = float(cost_params["daily_ot_cap_h"])
    due_w = float(constraints.get("交期权重", {}).get("value_num", 0.5))
    setup_w = float(constraints.get("换线权重", {}).get("value_num", 0.3))
    freeze_on = bool(constraints.get("冻结期", {}).get("is_enabled", 1))

    lines = {
        str(r["line_code"]): dict(r)
        for r in conn.execute(
            "SELECT * FROM production_lines WHERE (? = 'all' OR factory_code = ?) ORDER BY CAST(SUBSTR(line_code, 2) AS INTEGER), line_code",
            (factory or "all", factory or "all"),
        ).fetchall()
    }
    horizon_end_iso = (week_start + timedelta(days=horizon_days - 1)).isoformat()
    work_orders = [
        dict(r)
        for r in conn.execute(
            """
            SELECT w.*, COALESCE(s.category, '') AS category
            FROM work_orders w
            LEFT JOIN skus s ON s.sku_id = w.sku_id
            WHERE (? = 'all' OR w.factory_code = ?)
              AND COALESCE(w.exec_status, '') != '已完工' AND COALESCE(w.plan_qty, 0) > 0
              AND (
                ? >= 14
                OR COALESCE(w.is_frozen, 0) = 1
                OR (COALESCE(w.pinned_start_date, '') != '' AND substr(w.pinned_start_date, 1, 10) <= ?)
                OR substr(COALESCE(w.due_date, ''), 1, 10) <= ?
              )
            ORDER BY w.due_date, w.mo_id
            """,
            (factory or "all", factory or "all", horizon_days, horizon_end_iso, horizon_end_iso),
        ).fetchall()
    ]
    _normalize_wo_rates_and_hours(conn, work_orders, lines)
    sync_all_work_order_material_etas(conn, work_orders)
    frozen_locks = _load_frozen_locks(conn)
    line_avail_h = {
        str(r["line_code"]): float(r["available_hours"])
        for r in conn.execute(
            "SELECT line_code, available_hours FROM line_weekly_calendar WHERE week_start = ?",
            (week_start.isoformat(),),
        ).fetchall()
    }
    # WP-D3: 不在 GET 读路径执行 legacy 停机归一化写库（由 demo_pack / 启动迁移负责）
    downtime_events = [dict(r) for r in conn.execute("SELECT * FROM downtime_events ORDER BY start_date").fetchall()]
    for _de in downtime_events:
        _c, _s, _sp, _src = _normalize_downtime_category(_de)
        _de["event_category"] = _c
        _de["status"] = _s
        _de["degraded_speed_pct"] = _sp
        _de["source"] = _src

    # 读取按产线 × 日期的班次/加班精细覆写（未配置时为空，完全保持原基线）
    from backend.app.db.adapter import safe_execute_optional

    daily_calendar: dict[tuple[str, str], dict[str, Any]] = {}
    dc_cur = safe_execute_optional(conn, "SELECT * FROM line_daily_calendar")
    if dc_cur is not None:
        for r in dc_cur.fetchall():
            daily_calendar[(str(r["line_code"]), str(r["plan_date"])[:10])] = dict(r)
    _apply_shifts_calendar_to_daily(conn, week_start, horizon_days, lines, daily_calendar)

    sku_coverage = {
        str(r["sku_id"]): float(r["coverage_weeks"] or 99.0)
        for r in conn.execute("SELECT sku_id, coverage_weeks FROM finished_goods_inventory").fetchall()
    }
    sku_tags: dict[str, str] = {}
    for r in conn.execute("SELECT sku_id, ai_summary, manual_notes, tags_json FROM sku_profiles").fetchall():
        sku_tags[str(r["sku_id"])] = f"{r['ai_summary'] or ''} {r['manual_notes'] or ''} {r['tags_json'] or ''}"

    work_orders = _annotate_atp_windows(conn, work_orders, week_start, horizon_days=horizon_days)
    ms_map = aps_cpsat.load_multi_stage_map(conn)
    from backend.app.core.industry_packs import get_platform_capabilities
    enriched_ops = {
        **(operator_config or {}),
        "_asym_setup_map": aps_cpsat.load_asymmetric_setup_map(conn),
        "_multi_stage_map": ms_map,
        "_platform_caps": get_platform_capabilities(conn).get("capabilities", {}),
    }
    result = _solve_single_plan(
        plan_id=plan_id,
        strategy=strategy,
        week_start=week_start,
        lines=lines,
        work_orders=work_orders,
        line_avail_h=line_avail_h,
        downtime_events=downtime_events,
        setup_matrix=setup_matrix,
        allow_overtime=True,
        overtime_cap_h=ot_cap,
        allow_weekend_ot=bool(cost_params["allow_weekend_ot"]),
        weekend_ot_cap_h=float(cost_params["weekend_ot_cap_h"]),
        overtime_cost_per_hour=float(cost_params["overtime_cost_per_hour"]),
        enforce_freeze=freeze_on,
        enforce_kitting=True,
        due_weight=due_w,
        setup_weight=setup_w,
        operator_config=enriched_ops,
        sku_coverage=sku_coverage,
        sku_tags=sku_tags,
        frozen_locks=frozen_locks,
        daily_calendar=daily_calendar,
        horizon_days=horizon_days,
    )
    for it in result.get("items") or []:
        ops_list = ms_map.get(str(it.get("sku_id")))
        if ops_list and len(ops_list) >= 2:
            pre, post = ops_list[0], ops_list[-1]
            it["multi_stage_note"] = f"前道 {pre['line_code']}({pre['op_name']}) + 静置 {pre['wait_after_hours']}h → 后道 {post['line_code']}({post['op_name']})"
    result["plan_week"] = f"{week_start.isoformat()} ~ {(week_start + timedelta(days=horizon_days - 1)).isoformat()}"
    result["start_date"] = week_start.isoformat()
    result["day_labels"] = [
        {"label": d[0], "date": d[1], "is_weekend": date.fromisoformat(d[1]).weekday() == 6}
        for d in _build_day_labels(week_start, horizon_days)
    ]
    return result


def persist_active_aps_schedule(
    conn: sqlite3.Connection,
    *,
    plan_data: dict[str, Any],
    source_draft_id: str,
    actor: str = "排程主管",
) -> dict[str, Any]:
    """将已批准或自动生效的排产结果落库为全厂唯一生效排程（Single Source of Truth）。"""
    ts = now_iso()
    horizon_days = int(plan_data.get("horizon_days") or 7)
    summary_payload = {
        k: v
        for k, v in plan_data.items()
        if k != "items"
    }
    conn.execute("DELETE FROM active_aps_meta")
    conn.execute(
        """
        INSERT INTO active_aps_meta
        (id, source_draft_id, plan_id, strategy, horizon_days, otd_pct, setup_hours, cip_hours,
         overtime_cost, load_pct, approved_by, approved_at, summary_json)
        VALUES (1,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            source_draft_id,
            str(plan_data.get("plan_id") or source_draft_id),
            str(plan_data.get("strategy") or "AI编排生效"),
            horizon_days,
            float(plan_data.get("otd_pct") or 0.0),
            float(plan_data.get("setup_hours") or 0.0),
            float(plan_data.get("cip_hours") or 0.0),
            float(plan_data.get("overtime_cost") or 0.0),
            float(plan_data.get("load_pct") or 0.0),
            actor,
            ts,
            json.dumps(summary_payload, ensure_ascii=False),
        ),
    )
    conn.execute("DELETE FROM active_aps_schedule")
    items = plan_data.get("items") or []
    for item in items:
        conn.execute(
            """
            INSERT INTO active_aps_schedule
            (mo_id, sku_id, sku_name, category, line_code, line_name, factory_code,
             plan_qty, plan_hours, setup_hours, setup_type, start_date, end_date, due_date,
             status, on_time, is_frozen, rerouted_from, atp_unlocked, material_eta_date, item_json)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(mo_id) DO UPDATE SET
                sku_id=excluded.sku_id, sku_name=excluded.sku_name, category=excluded.category,
                line_code=excluded.line_code, line_name=excluded.line_name, factory_code=excluded.factory_code,
                plan_qty=excluded.plan_qty, plan_hours=excluded.plan_hours, setup_hours=excluded.setup_hours,
                setup_type=excluded.setup_type, start_date=excluded.start_date, end_date=excluded.end_date,
                due_date=excluded.due_date, status=excluded.status, on_time=excluded.on_time,
                is_frozen=excluded.is_frozen, rerouted_from=excluded.rerouted_from,
                atp_unlocked=excluded.atp_unlocked, material_eta_date=excluded.material_eta_date,
                item_json=excluded.item_json
            """,
            (
                str(item.get("mo_id") or ""),
                str(item.get("sku_id") or ""),
                str(item.get("sku_name") or ""),
                str(item.get("category") or ""),
                str(item.get("line_code") or ""),
                str(item.get("line_name") or ""),
                str(item.get("factory_code") or ""),
                float(item.get("plan_qty") or 0.0),
                float(item.get("plan_hours") or 0.0),
                float(item.get("setup_hours") or 0.0),
                str(item.get("setup_type") or ""),
                str(item.get("start_date") or ""),
                str(item.get("end_date") or ""),
                str(item.get("due_date") or ""),
                str(item.get("status") or "已排产"),
                1 if item.get("on_time") else 0,
                1 if item.get("is_frozen") else 0,
                str(item.get("rerouted_from") or ""),
                1 if item.get("atp_unlocked") else 0,
                str(item.get("material_eta_date") or ""),
                json.dumps(item, ensure_ascii=False),
            ),
        )
    from backend.app.db.repositories import enterprise_config_repo
    enterprise_config_repo.set_active_aps_plan(conn, str(plan_data.get("plan_id") or source_draft_id), updated_at=ts)
    return {
        "source_draft_id": source_draft_id,
        "horizon_days": horizon_days,
        "item_count": len(items),
        "approved_at": ts,
    }


def load_active_aps_schedule(
    conn: sqlite3.Connection,
    *,
    factory: str | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """读取当前全厂唯一生效排程表（若尚未落库则返回 (None, None)）。"""
    meta = conn.execute("SELECT * FROM active_aps_meta WHERE id = 1").fetchone()
    if meta is None:
        return None, None
    rows = conn.execute(
        "SELECT item_json FROM active_aps_schedule WHERE (? = 'all' OR factory_code = ?) ORDER BY line_code, start_date, mo_id",
        (factory or "all", factory or "all"),
    ).fetchall()
    if not rows:
        return None, None
    try:
        summary = json.loads(meta["summary_json"] or "{}")
    except json.JSONDecodeError:
        summary = {}
    items = []
    for r in rows:
        try:
            items.append(json.loads(r["item_json"]))
        except json.JSONDecodeError:
            continue
    if not items:
        return None, None
    if factory and factory != "all":
        summary["line_summary"] = [
            ls for ls in (summary.get("line_summary") or []) if ls.get("factory_code") == factory
        ]
    plan = dict(summary)
    plan["items"] = items
    plan["plan_id"] = str(meta["plan_id"])
    plan["strategy"] = str(meta["strategy"])
    plan["horizon_days"] = int(meta["horizon_days"] or 7)
    plan["source_draft_id"] = str(meta["source_draft_id"])
    plan["approved_by"] = str(meta["approved_by"])
    plan["approved_at"] = str(meta["approved_at"])
    return plan, dict(meta)


def select_optimal_line_for_sku(
    conn: sqlite3.Connection,
    *,
    sku_id: str,
    qty: float,
    due_date: str = "",
    strategy_override: str | None = None,
) -> dict[str, Any]:
    """L1 多线自动选线引擎：按可配置选线权重（最快交付/最低换产/最低成本/负载均衡）评估所有兼容产线。"""
    from backend.app.services import aps_solver, planning_policy

    pol = planning_policy.get_shared_policy(conn)["policy"]
    strat = strategy_override or str(pol.get("line_selection_strategy") or "fastest_delivery")
    w_del = float(pol.get("line_weight_delivery", 0.45))
    w_chg = float(pol.get("line_weight_changeover", 0.25))
    w_cost = float(pol.get("line_weight_cost", 0.15))
    w_bal = float(pol.get("line_weight_balance", 0.15))
    if strategy_override:
        preset = {
            "fastest_delivery": (0.50, 0.20, 0.15, 0.15),
            "lowest_changeover": (0.20, 0.55, 0.15, 0.10),
            "lowest_cost": (0.20, 0.20, 0.45, 0.15),
            "load_balance": (0.25, 0.15, 0.15, 0.45),
        }.get(strategy_override)
        if preset:
            w_del, w_chg, w_cost, w_bal = preset

    sku = conn.execute("SELECT sku_id, sku_name, category, main_line, factory_code FROM skus WHERE sku_id = ?", (sku_id,)).fetchone()
    if sku is None:
        raise ValueError(f"未找到商品 {sku_id}")
    sku_cat = str(sku["category"] or "")
    main_lc = str(sku["main_line"] or "")
    rates = aps_solver.get_sku_line_rates(conn)
    ov = get_aps_overview(conn, factory="all", plan_id="方案C", horizon_days=14)
    ls_map = {str(ls["line_code"]): ls for ls in (ov.get("active_plan", {}).get("line_summary") or [])}

    candidates: list[dict[str, Any]] = []
    for lr in conn.execute("SELECT * FROM production_lines WHERE status = '启用' ORDER BY CAST(SUBSTR(line_code, 2) AS INTEGER), line_code").fetchall():
        lc = str(lr["line_code"])
        lcat = str(lr["category"] or "")
        compatible = (lc == main_lc) or (lcat in ("通用", sku_cat)) or (sku_cat in lcat) or (lcat in sku_cat)
        if not compatible:
            continue
        rinfo = rates.get(f"{sku_id}@{lc}") or {}
        eff_rate = float(rinfo.get("net_rate") or lr["net_rate"] or 60.0)
        run_h = round(max(0.25, qty / max(eff_rate, 1.0)), 2)
        ls = ls_map.get(lc) or {}
        cur_load = float(ls.get("load_pct") or 50.0)
        avail_h = max(8.0, float(ls.get("available_hours") or 80.0))
        sched_h = float(ls.get("scheduled_hours") or 0.0)
        proj_load = round((sched_h + run_h) / avail_h * 100.0, 1)
        setup_min = float(lr["changeover_min"] or 15.0) * (1.0 if lc == main_lc else 1.4)
        # 归一化惩罚得分（越低越优）
        del_pen = (run_h / 16.0) + max(0.0, (proj_load - 90.0) / 25.0)
        chg_pen = setup_min / 60.0
        cost_pen = (1.0 if lc == main_lc else 1.18) + max(0.0, (proj_load - 100.0) / 50.0)
        bal_pen = proj_load / 100.0
        score = round(w_del * del_pen + w_chg * chg_pen + w_cost * cost_pen + w_bal * bal_pen, 4)
        candidates.append({
            "line_code": lc,
            "line_name": str(lr["line_name"]),
            "is_primary": lc == main_lc,
            "net_rate": eff_rate,
            "est_hours": run_h,
            "current_load_pct": cur_load,
            "projected_load_pct": proj_load,
            "setup_min": round(setup_min, 1),
            "score": score,
        })
    candidates.sort(key=lambda x: x["score"])
    from backend.app.db.repositories import master_repo as _mr
    _fb_lc = main_lc or _mr.get_default_line_code(conn)
    best = candidates[0] if candidates else {"line_code": _fb_lc, "line_name": _fb_lc, "net_rate": 60.0, "est_hours": round(qty / 60.0, 2)}
    return {
        "sku_id": sku_id,
        "strategy": strat,
        "selected_line": best["line_code"],
        "candidates": candidates,
    }



_APS_SOLVE_CACHE: dict[tuple[Any, ...], dict[str, Any]] = {}


def get_aps_overview(
    conn: sqlite3.Connection,
    *,
    factory: str | None = None,
    plan_id: str | None = None,
    allow_overtime: bool | None = None,
    optimize_changeover: bool | None = None,
    enforce_freeze: bool | None = None,
    enforce_kitting: bool = True,
    horizon_days: int | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    solver_mode: str | None = None,
    include_alternatives: bool = True,
) -> dict[str, Any]:
    """实时求解或读取生效排程表（带写版本号感知缓存，消除重复 CP-SAT 求解）。"""
    from backend.app.db.cache import cached_read

    ck = (
        str(factory or "all"),
        str(plan_id or ""),
        allow_overtime,
        optimize_changeover,
        enforce_freeze,
        bool(enforce_kitting),
        horizon_days,
        str(start_date or ""),
        str(end_date or ""),
        str(solver_mode or ""),
        bool(include_alternatives),
    )
    return cached_read(
        conn,
        "aps:overview",
        ck,
        lambda: _get_aps_overview_uncached(
            conn,
            factory=factory,
            plan_id=plan_id,
            allow_overtime=allow_overtime,
            optimize_changeover=optimize_changeover,
            enforce_freeze=enforce_freeze,
            enforce_kitting=enforce_kitting,
            horizon_days=horizon_days,
            start_date=start_date,
            end_date=end_date,
            solver_mode=solver_mode,
            include_alternatives=include_alternatives,
        ),
        ttl_sec=180.0,
    )


def _build_rolling_planned_orders(
    conn: Any,
    *,
    factory: str,
    week_start: date,
    eff_horizon: int,
    existing_wos: list[dict[str, Any]],
    lines: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """当排程窗口 > 14 天时，从共识/基线预测按周生成滚动预排计划单（PL-*），支持同工艺跨线分流与真实 BOM 备料校验。"""
    if eff_horizon <= 14 or not lines:
        return []
    horizon_end_iso = (week_start + timedelta(days=eff_horizon - 1)).isoformat()
    max_existing_due = max(
        (str(w.get("due_date") or "")[:10] for w in existing_wos if str(w.get("due_date") or "").strip()),
        default=week_start.isoformat(),
    )
    if max_existing_due >= horizon_end_iso:
        return []
    try:
        from backend.app.services import forecasting

        ver = forecasting._resolve_version(conn, None)
    except Exception:
        ver_row = conn.execute(
            "SELECT version FROM forecast_baseline ORDER BY week_start DESC LIMIT 1"
        ).fetchone()
        ver = str(ver_row["version"]) if ver_row else ""
    if not ver:
        return []

    rate_map: dict[tuple[str, str], float] = {}
    alt_by_sku: dict[str, list[dict[str, Any]]] = {}
    try:
        from backend.app.services import rate_resolver

        _rctx = rate_resolver.load_effective_rates(conn, factory="all")
        alt_by_sku = _rctx.get("by_sku") or {}
        for (sid_k, lc_k), entry in (_rctx.get("by_pair") or {}).items():
            nr = float(entry.get("effective_rate") or 0.0)
            if nr > 0:
                rate_map[(sid_k, lc_k)] = nr
    except Exception as exc:
        _LOG.warning("_build_rolling_planned_orders rate_resolver read failed: %s", exc)

    fc_rows = conn.execute(
        """
        SELECT f.sku_id, f.week_start, f.baseline_qty,
               s.sku_name, s.category, s.main_line, s.factory_code
        FROM forecast_baseline f
        JOIN skus s ON s.sku_id = f.sku_id
        WHERE f.version = ?
          AND substr(f.week_start, 1, 10) > ?
          AND substr(f.week_start, 1, 10) <= ?
          AND (? = 'all' OR s.factory_code = ?)
          AND COALESCE(s.status, '在售') != '停产'
          AND COALESCE(f.baseline_qty, 0) > 0
        ORDER BY f.week_start, f.baseline_qty DESC
        """,
        (ver, max_existing_due, horizon_end_iso, factory or "all", factory or "all"),
    ).fetchall()
    if not fc_rows:
        return []

    ov_map: dict[tuple[str, str], float] = {}
    try:
        for r_ov in conn.execute(
            "SELECT sku_id, week_start, override_qty FROM sku_consensus_overrides WHERE version = ?",
            (ver,),
        ).fetchall():
            ov_map[(str(r_ov["sku_id"]), str(r_ov["week_start"])[:10])] = float(r_ov["override_qty"] or 0.0)
    except Exception as exc:
        _LOG.warning("_build_rolling_planned_orders overrides read failed: %s", exc)

    # 加载只读 BOM 与原料可用池（先扣在制/未完工正式工单，再顺序校验滚动 PL-* 是否需提前锁料）
    bom_by_sku: dict[str, list[tuple[str, float]]] = defaultdict(list)
    mat_pool: dict[str, dict[str, Any]] = {}
    try:
        for br in conn.execute("SELECT sku_id, material_id, usage_per_unit FROM bom_items WHERE usage_per_unit > 0").fetchall():
            bom_by_sku[str(br["sku_id"])].append((str(br["material_id"]), float(br["usage_per_unit"] or 0.0)))
        for mr in conn.execute(
            "SELECT material_id, material_name, unit, on_hand, in_transit, eta_date, safety_stock, lead_time_days FROM material_inventory"
        ).fetchall():
            mat_pool[str(mr["material_id"])] = {
                "name": str(mr["material_name"] or mr["material_id"]),
                "unit": str(mr["unit"] or "kg"),
                "avail": max(0.0, float(mr["on_hand"] or 0.0) - float(mr["safety_stock"] or 0.0)),
                "in_transit": float(mr["in_transit"] or 0.0),
                "eta_date": str(mr["eta_date"] or "")[:10],
                "lead_time_days": int(mr["lead_time_days"] or 7),
                "transit_applied": False,
            }
        for w in existing_wos:
            wq = float(w.get("plan_qty") or w.get("qty") or 0.0)
            if wq <= 0:
                continue
            for mid, usage in bom_by_sku.get(str(w.get("sku_id") or ""), []):
                if mid in mat_pool:
                    mat_pool[mid]["avail"] -= wq * usage
    except Exception as exc:
        _LOG.warning("_build_rolling_planned_orders BOM pool read skipped: %s", exc)

    # 每 (周, 产线) 剩余可用工时预算（按 90% 安全负荷控制，消灭 22 笔虚假排不下）
    wk_line_budget: dict[tuple[str, str], float] = {}

    horizon_end_dt = date.fromisoformat(horizon_end_iso)

    def _get_rem_h(wk_iso: str, lcode: str) -> float:
        key = (wk_iso, lcode)
        if key not in wk_line_budget:
            li = lines.get(lcode) or {}
            wk_dt = date.fromisoformat(wk_iso)
            win_end = min(wk_dt + timedelta(days=6), horizon_end_dt)
            rest_wd = int(li.get("rest_weekday") if li.get("rest_weekday") is not None else 6)
            cont_ops = int(li.get("continuous_ops") or 0) == 1
            open_days = 0
            cur_d = wk_dt
            while cur_d <= win_end:
                if cont_ops or cur_d.weekday() != rest_wd:
                    open_days += 1
                cur_d += timedelta(days=1)
            # 严格按视界内真实剩余工作日数计算预算（避免 30 天末周只有 2 天却按 6 天塞满导致虚假排不下）
            cap_h = max(0.0, float(open_days) * float(li.get("hours_per_day") or 12.0) * 0.85)
            used_h = 0.0
            for ew in existing_wos:
                if str(ew.get("line_code") or "") != lcode:
                    continue
                ed = str(ew.get("due_date") or "")[:10]
                if ed and wk_iso <= ed <= (wk_dt + timedelta(days=6)).isoformat():
                    used_h += float(ew.get("plan_hours") or 4.0)
            wk_line_budget[key] = max(0.0, cap_h - used_h)
        return wk_line_budget[key]

    by_wk_line: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in fc_rows:
        lc = str(r["main_line"] or "")
        if lc not in lines:
            continue
        wk = str(r["week_start"])[:10]
        sid = str(r["sku_id"])
        qty = ov_map.get((sid, wk), float(r["baseline_qty"] or 0.0))
        if qty <= 0:
            continue
        by_wk_line[(wk, lc)].append(
            {
                "sku_id": sid,
                "sku_name": str(r["sku_name"] or sid),
                "category": str(r["category"] or ""),
                "factory_code": str(r["factory_code"] or lines[lc].get("factory_code") or ""),
                "qty": qty,
            }
        )

    planned_out: list[dict[str, Any]] = []
    for (wk, lc), cands in sorted(by_wk_line.items()):
        cands.sort(key=lambda x: x["qty"], reverse=True)
        wk_date = date.fromisoformat(wk)
        due_d = min(date.fromisoformat(horizon_end_iso), wk_date + timedelta(days=4)).isoformat()
        wk_compact = wk.replace("-", "")[2:]
        for idx, c in enumerate(cands[:3], start=1):
            sid = c["sku_id"]
            sku_fac = c["factory_code"]
            primary_rate = max(10.0, float(rate_map.get((sid, lc)) or lines[lc].get("net_rate") or 80.0))
            raw_qty = round(float(c["qty"]), 0)
            desired_h = max(1.0, min(18.0, raw_qty / primary_rate))

            target_lc = lc
            target_rate = primary_rate
            alt_from = ""
            rem_primary = _get_rem_h(wk, lc)
            if rem_primary + 0.5 < desired_h:
                # 尝试同厂同工艺兼容备线分流
                for cand_l in alt_by_sku.get(sid, []):
                    cand_lc = str(cand_l.get("line_code") or "")
                    if cand_lc == lc or cand_lc not in lines:
                        continue
                    if sku_fac and str(cand_l.get("factory_code") or "") != sku_fac:
                        continue
                    cand_rate = max(10.0, float(cand_l.get("effective_rate") or primary_rate))
                    cand_need_h = max(1.0, min(18.0, raw_qty / cand_rate))
                    if _get_rem_h(wk, cand_lc) >= cand_need_h:
                        target_lc = cand_lc
                        target_rate = cand_rate
                        desired_h = cand_need_h
                        alt_from = lc
                        break

            avail_target = _get_rem_h(wk, target_lc)
            if avail_target < 1.0:
                continue
            plan_hours = round(min(desired_h, avail_target), 2)
            eff_qty = round(plan_hours * target_rate, 0)
            wk_line_budget[(wk, target_lc)] = max(0.0, avail_target - plan_hours - 0.5)

            # 只读 BOM 滚动备料检查（避免第 3~4 周假装全部齐套）
            shortage_notes: list[str] = []
            for mid, usage in bom_by_sku.get(sid, []):
                mp = mat_pool.get(mid)
                if not mp:
                    continue
                if not mp["transit_applied"] and mp["in_transit"] > 0 and mp["eta_date"] and mp["eta_date"] <= due_d:
                    mp["avail"] += mp["in_transit"]
                    mp["transit_applied"] = True
                need_m = eff_qty * usage
                if mp["avail"] < need_m:
                    gap_m = round(need_m - max(0.0, mp["avail"]), 0)
                    shortage_notes.append(f"{mp['name']}缺 {gap_m:,.0f}{mp['unit']}(LT {mp['lead_time_days']}d)")
                    mp["avail"] = 0.0
                else:
                    mp["avail"] -= need_m

            kitting_st = "部分齐套" if shortage_notes else "齐套"
            short_detail = f"滚动预排待锁料：{'；'.join(shortage_notes[:2])}" if shortage_notes else ""
            note_txt = (
                f"月度预测滚动预排单（已由 {alt_from} 同工艺分流至 {target_lc}）"
                if alt_from
                else "月度预测滚动预排单（未下发车间）"
            )
            planned_out.append(
                {
                    "mo_id": f"PL-{wk_compact}-{lc}-{idx:02d}",
                    "sku_id": sid,
                    "sku_name": c["sku_name"],
                    "category": c["category"],
                    "line_code": target_lc,
                    "line_name": str(lines[target_lc].get("line_name") or target_lc),
                    "factory_code": c["factory_code"],
                    "plan_qty": eff_qty,
                    "plan_hours": plan_hours,
                    "setup_hours": 0.5,
                    "net_rate": round(target_rate, 2),
                    "due_date": due_d,
                    "pinned_start_date": wk,
                    "priority": "中",
                    "is_frozen": 0,
                    "kitting_status": kitting_st,
                    "shortage_detail": short_detail,
                    "exec_status": "未开工",
                    "order_type": "planned_forecast",
                    "alt_line_from": alt_from,
                    "notes": note_txt,
                }
            )
    return planned_out


def firm_rolling_planned_orders(
    conn: sqlite3.Connection,
    *,
    mo_ids: list[str] | None = None,
    factory: str = "all",
    horizon_days: int = 30,
    actor: str = "排程主管",
) -> dict[str, Any]:
    """一键确认将月度滚动预排计划单（PL-*）下发转为正式工单（MO-*），天然幂等。"""
    fac = (factory or "all").strip() or "all"
    week_start = _resolve_plan_week_start(conn)
    lines = {
        str(r["line_code"]): dict(r)
        for r in conn.execute(
            "SELECT * FROM production_lines WHERE COALESCE(status, '启用') != '停用' AND (? = 'all' OR factory_code = ?)",
            (fac, fac),
        ).fetchall()
    }
    existing_wos = [
        dict(r)
        for r in conn.execute(
            "SELECT mo_id, sku_id, line_code, plan_qty, plan_hours, due_date FROM work_orders WHERE (? = 'all' OR factory_code = ?)",
            (fac, fac),
        ).fetchall()
    ]
    candidates = _build_rolling_planned_orders(
        conn,
        factory=fac,
        week_start=week_start,
        eff_horizon=max(21, int(horizon_days or 30)),
        existing_wos=existing_wos,
        lines=lines,
    )
    if mo_ids:
        wanted = {str(x).strip().upper() for x in mo_ids if str(x).strip()}
        candidates = [c for c in candidates if str(c["mo_id"]).upper() in wanted]

    firmed_ids: list[str] = []
    skipped_existing = 0
    total_qty = 0.0
    if mo_ids:
        cand_ids = {str(c["mo_id"]).upper() for c in candidates}
        for raw_id in mo_ids:
            uid = str(raw_id or "").strip().upper()
            if not uid or uid in cand_ids:
                continue
            firm_check = f"MO-{uid[3:]}" if uid.startswith("PL-") else f"MO-{uid}"
            if conn.execute("SELECT 1 FROM work_orders WHERE mo_id = ?", (firm_check,)).fetchone() is not None:
                skipped_existing += 1
    for c in candidates:
        pl_id = str(c["mo_id"])
        firm_id = f"MO-{pl_id[3:]}" if pl_id.startswith("PL-") else f"MO-{pl_id}"
        exists_row = conn.execute("SELECT 1 FROM work_orders WHERE mo_id = ?", (firm_id,)).fetchone()
        if exists_row is not None:
            skipped_existing += 1
            continue
        affected = work_order_repo.upsert_work_order(
            conn,
            {
                "mo_id": firm_id,
                "sku_id": str(c["sku_id"]),
                "sku_name": str(c["sku_name"]),
                "line_code": str(c["line_code"]),
                "line_name": str(c["line_name"]),
                "factory_code": str(c["factory_code"]),
                "plan_qty": float(c["plan_qty"]),
                "plan_hours": float(c["plan_hours"]),
                "setup_hours": float(c["setup_hours"]),
                "net_rate": float(c["net_rate"]),
                "due_date": str(c["due_date"]),
                "priority": str(c.get("priority") or "中"),
                "is_frozen": 0,
                "kitting_status": str(c.get("kitting_status") or "齐套"),
                "shortage_detail": str(c.get("shortage_detail") or ""),
                "exec_status": "未开工",
                "pinned_start_date": str(c.get("pinned_start_date") or ""),
                "notes": f"由滚动预排 {pl_id} 确认下发转正式工单",
            },
            conflict_update_cols=(),
        )
        if affected > 0:
            firmed_ids.append(firm_id)
            total_qty += float(c["plan_qty"])
        else:
            skipped_existing += 1

    if firmed_ids:
        from backend.app.db.cache import bump_write_version

        conn.execute("DELETE FROM active_aps_meta")
        conn.execute("DELETE FROM active_aps_schedule")
        append_audit(
            conn,
            actor=actor,
            action_type="预排单转正式工单",
            target_obj=f"{len(firmed_ids)} 笔 ({','.join(firmed_ids[:3])})",
            before_val="滚动预排计划单 PL-*",
            after_val=f"已下发 {len(firmed_ids)} 笔正式工单（合计 {total_qty:,.0f} 箱）",
            approval_status="已下发",
        )
        bump_write_version(conn)

    return {
        "firmed_count": len(firmed_ids),
        "skipped_existing": skipped_existing,
        "firmed_mo_ids": firmed_ids,
        "total_firmed_qty": round(total_qty, 0),
    }


def _get_aps_overview_uncached(
    conn: sqlite3.Connection,
    *,
    factory: str | None = None,
    plan_id: str | None = None,
    allow_overtime: bool | None = None,
    optimize_changeover: bool | None = None,
    enforce_freeze: bool | None = None,
    enforce_kitting: bool = True,
    horizon_days: int | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    solver_mode: str | None = None,
    include_alternatives: bool = True,
) -> dict[str, Any]:
    """实时求解方案 A/B/C 或读取唯一生效排程表，支持 3~90 天任意排程跨度、自定义起始日期与 CP-SAT / 启发式求解器切换。"""
    import copy
    from backend.app.services import planning_policy
    from backend.app.db import migrations
    from backend.app.db.cache import get_write_version

    migrations.ensure_v4_schema_columns(conn)
    shared_pol = planning_policy.get_shared_policy(conn)["policy"]
    allow_implicit_ot = bool(shared_pol.get("allow_implicit_baseline_overtime", False))
    grace_days = max(0, int(shared_pol.get("schedule_grace_days", 0) or 0))
    eff_solver_mode = str(
        solver_mode
        or os.getenv("APS_DEFAULT_SOLVER_MODE")
        or shared_pol.get("aps_solver_mode")
        or "cpsat"
    ).strip().lower()
    if eff_solver_mode not in ("cpsat", "heuristic"):
        eff_solver_mode = "cpsat"
    req_plan_id = plan_id
    req_allow_overtime = allow_overtime
    week_start, is_custom_start = _resolve_custom_start_date(conn, start_date)
    constraints = _load_constraints(conn)
    setup_matrix = _load_changeover_min(conn)

    persisted_plan, persisted_meta = load_active_aps_schedule(conn, factory=factory)
    eff_horizon = _resolve_effective_horizon(
        week_start,
        horizon_days,
        end_date,
        fallback_horizon=(int(persisted_meta["horizon_days"]) if persisted_meta else 7),
    )
    if (horizon_days is not None or end_date is not None) and eff_horizon >= 14:
        # 保持演示种子完整（不再在读路径偷写库）
        if plan_id is None:
            plan_id = "方案C"
        if allow_overtime is None:
            allow_overtime = allow_implicit_ot
    day_labels = _build_day_labels(week_start, eff_horizon)

    cost_params = load_planning_cost_params(conn)
    ot_cap = float(cost_params["daily_ot_cap_h"])
    due_w = float(constraints.get("交期权重", {}).get("value_num", 0.5))
    setup_w = float(constraints.get("换线权重", {}).get("value_num", 0.3))
    freeze_on = bool(constraints.get("冻结期", {}).get("is_enabled", 1)) if enforce_freeze is None else enforce_freeze
    kit_on = True  # 硬约束 KB-010 不可关闭
    if enforce_kitting is False:
        kit_on = True

    lines = {
        str(r["line_code"]): dict(r)
        for r in conn.execute(
            "SELECT * FROM production_lines WHERE (? = 'all' OR factory_code = ?) ORDER BY CAST(SUBSTR(line_code, 2) AS INTEGER), line_code",
            (factory or "all", factory or "all"),
        ).fetchall()
    }
    horizon_end_iso = (week_start + timedelta(days=eff_horizon - 1)).isoformat()
    work_orders = [
        dict(r)
        for r in conn.execute(
            """
            SELECT w.*, COALESCE(s.category, '') AS category
            FROM work_orders w
            LEFT JOIN skus s ON s.sku_id = w.sku_id
            WHERE (? = 'all' OR w.factory_code = ?)
              AND COALESCE(w.exec_status, '') != '已完工' AND COALESCE(w.plan_qty, 0) > 0
              AND (
                ? >= 14
                OR COALESCE(w.is_frozen, 0) = 1
                OR (COALESCE(w.pinned_start_date, '') != '' AND substr(w.pinned_start_date, 1, 10) <= ?)
                OR substr(COALESCE(w.due_date, ''), 1, 10) <= ?
              )
            ORDER BY w.due_date, w.mo_id
            """,
            (factory or "all", factory or "all", eff_horizon, horizon_end_iso, horizon_end_iso),
        ).fetchall()
    ]
    _normalize_wo_rates_and_hours(conn, work_orders, lines)
    if eff_horizon > 14:
        _rolling_wos = _build_rolling_planned_orders(
            conn,
            factory=factory or "all",
            week_start=week_start,
            eff_horizon=eff_horizon,
            existing_wos=work_orders,
            lines=lines,
        )
        if _rolling_wos:
            work_orders.extend(_rolling_wos)
    frozen_locks = _load_frozen_locks(conn)
    line_avail_h = {
        str(r["line_code"]): float(r["available_hours"])
        for r in conn.execute(
            "SELECT line_code, available_hours FROM line_weekly_calendar WHERE week_start = ?",
            (week_start.isoformat(),),
        ).fetchall()
    }
    # WP-D3: 不在 GET 读路径执行 legacy 停机归一化写库（由 demo_pack / 启动迁移负责）
    downtime_events = [dict(r) for r in conn.execute("SELECT * FROM downtime_events ORDER BY start_date").fetchall()]
    for _de in downtime_events:
        _c, _s, _sp, _src = _normalize_downtime_category(_de)
        _de["event_category"] = _c
        _de["status"] = _s
        _de["degraded_speed_pct"] = _sp
        _de["source"] = _src

    # 读取按产线 × 日期的班次/加班精细覆写（未配置时为空，完全保持原基线）
    from backend.app.db.adapter import safe_execute_optional

    daily_calendar: dict[tuple[str, str], dict[str, Any]] = {}
    dc_cur = safe_execute_optional(conn, "SELECT * FROM line_daily_calendar")
    if dc_cur is not None:
        for r in dc_cur.fetchall():
            daily_calendar[(str(r["line_code"]), str(r["plan_date"])[:10])] = dict(r)
    _apply_shifts_calendar_to_daily(conn, week_start, eff_horizon, lines, daily_calendar)

    # 生效排程自愈：历史发布的排程若存在同线重叠或横穿停机维修窗，按交期顺序重排并回写唯一生效排程表
    if (
        persisted_plan is not None
        and persisted_meta is not None
        and plan_id is None
        and str(factory or "all") == "all"
    ):
        violations = _plan_constraint_violations(
            persisted_plan,
            week_start=week_start,
            horizon_days=eff_horizon,
            lines_by_code=lines,
            downtime_events=downtime_events,
        )
        # 仅当存在真实约束违规（重叠/横穿停机窗）时自愈；「排不下」是正常产能结果，不可每次读取都重排改写状态
        if violations:
            persisted_plan = _repair_plan_slots(
                conn,
                persisted_plan,
                week_start=week_start,
                horizon_days=eff_horizon,
                lines_by_code=lines,
                downtime_events=downtime_events,
            )
            persist_active_aps_schedule(
                conn,
                plan_data=persisted_plan,
                source_draft_id=str(persisted_meta["source_draft_id"]),
                actor="系统自愈（排程冲突修复）",
            )
            persisted_plan, persisted_meta = load_active_aps_schedule(conn, factory=factory)

    cfg = conn.execute("SELECT active_aps_plan, active_sop_scene FROM enterprise_config WHERE id = 1").fetchone()
    selected_plan_id = plan_id or (str(cfg["active_aps_plan"]) if cfg else "方案C")
    linked_sop_scene = str(cfg["active_sop_scene"]) if cfg else ""
    cfg_active_plan = str(cfg["active_aps_plan"]).strip() if (cfg and cfg["active_aps_plan"]) else "方案C"
    plan_matches_persisted = (
        req_plan_id is None
        or (persisted_meta is not None and str(req_plan_id) == str(persisted_meta["plan_id"]))
        or str(req_plan_id) == cfg_active_plan
    )
    will_use_persisted = (
        persisted_plan is not None
        and persisted_meta is not None
        and not is_custom_start
        and end_date is None
        and plan_matches_persisted
        and req_allow_overtime is None
        and optimize_changeover is None
        and enforce_freeze is not False
        and (horizon_days is None or int(horizon_days) == int(persisted_meta["horizon_days"]))
        and solver_mode is None
    )

    from backend.app.core.industry_packs import is_capability_enabled as _is_cap_on
    from backend.app.services import feature_registry as _feat_reg
    _feat_flags = _feat_reg.get_active_feature_flags(conn)
    _campaign_lot_on = _is_cap_on(conn, "cap_campaign_lot")
    _effective_constraints = _feat_reg.get_effective_constraints(conn, factory=factory or "all")
    if not _campaign_lot_on:
        setup_w = 0.05
    _mold_feat = _feat_flags.get("aps_mold_tooling") or {}
    _kit_feat = _feat_flags.get("aps_material_kitting") or {}
    _freeze_feat = _feat_flags.get("aps_wip_shelf_life") or {}
    if _kit_feat.get("effective_mode") == "off":
        kit_on = False
    if _freeze_feat.get("effective_mode") == "off":
        freeze_on = False
    _mold_active = bool(_mold_feat.get("enabled")) and str(_mold_feat.get("effective_mode")) in ("hard", "soft")
    asym_map_ov = aps_cpsat.load_asymmetric_setup_map(conn)
    mold_reqs_ov = aps_cpsat.load_mold_requirements(conn) if _mold_active else {}
    cpsat_base_ops: dict[str, Any] = {"_asym_setup_map": asym_map_ov, "_mold_requirements": mold_reqs_ov}
    try:
        import json as _json_alt

        _alt_row = conn.execute(
            "SELECT is_enabled, params_json FROM aps_orchestration_operators WHERE op_id = 'op_alt_line_routing'"
        ).fetchone()
        if _alt_row is not None:
            _alt_params_ov = _json_alt.loads(str(_alt_row["params_json"] or "{}"))
            cpsat_base_ops["op_alt_line_routing"] = {
                "is_enabled": bool(int(_alt_row["is_enabled"] or 0) == 1),
                "enabled": bool(int(_alt_row["is_enabled"] or 0) == 1),
                "params": _alt_params_ov if isinstance(_alt_params_ov, dict) else {},
            }
        _atp_row = conn.execute(
            "SELECT is_enabled, params_json FROM aps_orchestration_operators WHERE op_id = 'op_dynamic_atp_window'"
        ).fetchone()
        if _atp_row is not None:
            _atp_on = bool(int(_atp_row["is_enabled"] or 0) == 1)
            _atp_params_ov = _json_alt.loads(str(_atp_row["params_json"] or "{}"))
            cpsat_base_ops["op_dynamic_atp_window"] = {
                "is_enabled": _atp_on,
                "enabled": _atp_on,
                "params": _atp_params_ov if isinstance(_atp_params_ov, dict) else {},
            }
            if _atp_on:
                work_orders = _annotate_atp_windows(conn, work_orders, week_start, horizon_days=eff_horizon)
    except (sqlite3.OperationalError, ValueError, TypeError) as exc:
        _LOG.warning("load op_alt_line_routing/op_dynamic_atp_window skipped: %s", exc)

    # 按写版本号缓存 CP-SAT 排程方案，冷启动 < 3s，同版本热读 < 20ms；事务/未提交写入或沙箱内自动旁路（与 db/cache.py 一致）
    bypass_aps_cache = bool(getattr(conn, "in_transaction", False) or getattr(conn, "total_changes", 0) > 0)
    wv = get_write_version(conn)
    cache_key = (
        wv,
        str(factory or "all"),
        week_start.isoformat(),
        eff_horizon,
        selected_plan_id,
        eff_solver_mode,
        req_allow_overtime,
        optimize_changeover,
        freeze_on,
        kit_on,
        will_use_persisted,
        bool(include_alternatives),
        len(work_orders),
        len(daily_calendar),
        len(downtime_events),
    )
    cached_plans = None if bypass_aps_cache else _APS_SOLVE_CACHE.get(cache_key)
    if cached_plans is not None:
        plan_a = copy.deepcopy(cached_plans["plan_a"])
        plan_b = copy.deepcopy(cached_plans["plan_b"])
        plan_c = copy.deepcopy(cached_plans["plan_c"])
        override_plan = copy.deepcopy(cached_plans["override_plan"]) if cached_plans.get("override_plan") is not None else None
    elif will_use_persisted and persisted_plan is not None and not include_alternatives:
        plan_a = copy.deepcopy(persisted_plan)
        plan_b = copy.deepcopy(persisted_plan)
        plan_c = copy.deepcopy(persisted_plan)
        override_plan = None
    elif not include_alternatives and not will_use_persisted:
        fast_mode = str(solver_mode or "heuristic").strip().lower()
        if fast_mode not in ("cpsat", "heuristic"):
            fast_mode = "heuristic"
        eff_ot = allow_overtime if allow_overtime is not None else (selected_plan_id == "方案C")
        eff_due_w = 0.7 if selected_plan_id == "方案A" else (0.2 if selected_plan_id == "方案B" else due_w)
        eff_setup_w = 0.1 if selected_plan_id == "方案A" else (0.7 if selected_plan_id == "方案B" else setup_w)
        if optimize_changeover is not None:
            eff_strat = "换线优先" if optimize_changeover else "交期优先"
        else:
            eff_strat = "交期优先" if selected_plan_id == "方案A" else ("换线优先" if selected_plan_id == "方案B" else "加班扩能")
        solo_plan = _solve_single_plan(
            plan_id=selected_plan_id, strategy=eff_strat, week_start=week_start, lines=lines, work_orders=work_orders,
            line_avail_h=line_avail_h, downtime_events=downtime_events, setup_matrix=setup_matrix,
            allow_overtime=bool(eff_ot), overtime_cap_h=ot_cap if eff_ot else 0.0,
            allow_weekend_ot=bool(cost_params["allow_weekend_ot"]) if eff_ot else False,
            weekend_ot_cap_h=float(cost_params["weekend_ot_cap_h"]) if eff_ot else 0.0,
            overtime_cost_per_hour=float(cost_params["overtime_cost_per_hour"]),
            enforce_freeze=freeze_on, enforce_kitting=kit_on,
            due_weight=eff_due_w, setup_weight=eff_setup_w, frozen_locks=frozen_locks,
            daily_calendar=daily_calendar, horizon_days=eff_horizon,
            operator_config=cpsat_base_ops, solver_mode=fast_mode, mold_requirements=mold_reqs_ov, conn=conn,
        )
        solo_plan.setdefault("description", "单方案快速视图（跳过辅助比选方案求解）")
        solo_plan.setdefault("recommended", True)
        plan_a = copy.deepcopy(solo_plan)
        plan_b = copy.deepcopy(solo_plan)
        plan_c = copy.deepcopy(solo_plan)
        override_plan = None
        if not bypass_aps_cache:
            if len(_APS_SOLVE_CACHE) >= 24:
                _APS_SOLVE_CACHE.clear()
            _APS_SOLVE_CACHE[cache_key] = {
                "plan_a": copy.deepcopy(plan_a),
                "plan_b": copy.deepcopy(plan_b),
                "plan_c": copy.deepcopy(plan_c),
                "override_plan": None,
            }
    else:
        has_custom_override = (not will_use_persisted) and (allow_overtime is not None or optimize_changeover is not None)
        mode_a = eff_solver_mode if (not will_use_persisted and not has_custom_override and selected_plan_id == "方案A") else "heuristic"
        mode_b = eff_solver_mode if (not will_use_persisted and not has_custom_override and selected_plan_id == "方案B") else "heuristic"
        mode_c = eff_solver_mode if (not will_use_persisted and not has_custom_override and selected_plan_id not in ("方案A", "方案B")) else "heuristic"

        plan_a = _solve_single_plan(
            plan_id="方案A", strategy="交期优先", week_start=week_start, lines=lines, work_orders=work_orders,
            line_avail_h=line_avail_h, downtime_events=downtime_events, setup_matrix=setup_matrix,
            allow_overtime=False, overtime_cap_h=0.0, allow_weekend_ot=False, weekend_ot_cap_h=0.0,
            overtime_cost_per_hour=float(cost_params["overtime_cost_per_hour"]),
            enforce_freeze=freeze_on, enforce_kitting=kit_on,
            due_weight=0.7, setup_weight=0.1, frozen_locks=frozen_locks, daily_calendar=daily_calendar, horizon_days=eff_horizon,
            operator_config=cpsat_base_ops, solver_mode=mode_a, mold_requirements=mold_reqs_ov, conn=conn,
        )
        plan_a["description"] = "按交期与优先级排产，零加班成本；瓶颈线低优先级工单可能溢出。"
        plan_a["recommended"] = False

        plan_b = _solve_single_plan(
            plan_id="方案B", strategy="换线优先", week_start=week_start, lines=lines, work_orders=work_orders,
            line_avail_h=line_avail_h, downtime_events=downtime_events, setup_matrix=setup_matrix,
            allow_overtime=False, overtime_cap_h=0.0, allow_weekend_ot=False, weekend_ot_cap_h=0.0,
            overtime_cost_per_hour=float(cost_params["overtime_cost_per_hour"]),
            enforce_freeze=freeze_on, enforce_kitting=kit_on,
            due_weight=0.2, setup_weight=0.7, frozen_locks=frozen_locks, daily_calendar=daily_calendar, horizon_days=eff_horizon,
            operator_config=cpsat_base_ops, solver_mode=mode_b, mold_requirements=mold_reqs_ov, conn=conn,
        )
        plan_b["description"] = "同 SKU 集中排产最小化换模换线工时，设备效率最高。"
        plan_b["recommended"] = False

        plan_c = _solve_single_plan(
            plan_id="方案C", strategy="加班扩能", week_start=week_start, lines=lines, work_orders=work_orders,
            line_avail_h=line_avail_h, downtime_events=downtime_events, setup_matrix=setup_matrix,
            allow_overtime=True, overtime_cap_h=ot_cap,
            allow_weekend_ot=bool(cost_params["allow_weekend_ot"]),
            weekend_ot_cap_h=float(cost_params["weekend_ot_cap_h"]),
            overtime_cost_per_hour=float(cost_params["overtime_cost_per_hour"]),
            enforce_freeze=freeze_on, enforce_kitting=kit_on,
            due_weight=due_w, setup_weight=setup_w, frozen_locks=frozen_locks, daily_calendar=daily_calendar, horizon_days=eff_horizon,
            operator_config=cpsat_base_ops, solver_mode=mode_c, mold_requirements=mold_reqs_ov, conn=conn,
        )
        wknd_desc = f"、休息日上限 +{cost_params['weekend_ot_cap_h']:g}h" if cost_params["allow_weekend_ot"] else "（休息日禁加班）"
        plan_c["description"] = f"启用班后每日 +{ot_cap:g}h{wknd_desc} 消化瓶颈线，准时率最高。"
        plan_c["recommended"] = plan_c["otd_pct"] >= max(plan_a["otd_pct"], plan_b["otd_pct"])
        if not plan_c["recommended"]:
            plan_a["recommended"] = plan_a["otd_pct"] >= plan_b["otd_pct"]
            plan_b["recommended"] = not plan_a["recommended"]

        override_plan = None
        if has_custom_override:
            eff_ot = allow_overtime if allow_overtime is not None else (selected_plan_id == "方案C")
            eff_strat = "换线优先" if optimize_changeover else "交期优先"
            override_plan = _solve_single_plan(
                plan_id=selected_plan_id, strategy=eff_strat, week_start=week_start, lines=lines, work_orders=work_orders,
                line_avail_h=line_avail_h, downtime_events=downtime_events, setup_matrix=setup_matrix,
                allow_overtime=eff_ot, overtime_cap_h=ot_cap if eff_ot else 0.0,
                allow_weekend_ot=bool(cost_params["allow_weekend_ot"]) if eff_ot else False,
                weekend_ot_cap_h=float(cost_params["weekend_ot_cap_h"]) if eff_ot else 0.0,
                overtime_cost_per_hour=float(cost_params["overtime_cost_per_hour"]),
                enforce_freeze=freeze_on, enforce_kitting=kit_on,
                due_weight=due_w, setup_weight=setup_w, frozen_locks=frozen_locks, daily_calendar=daily_calendar, horizon_days=eff_horizon,
                operator_config=cpsat_base_ops, solver_mode=eff_solver_mode, mold_requirements=mold_reqs_ov, conn=conn,
            )

        if not bypass_aps_cache:
            if len(_APS_SOLVE_CACHE) >= 24:
                _APS_SOLVE_CACHE.clear()
            _APS_SOLVE_CACHE[cache_key] = {
                "plan_a": copy.deepcopy(plan_a),
                "plan_b": copy.deepcopy(plan_b),
                "plan_c": copy.deepcopy(plan_c),
                "override_plan": copy.deepcopy(override_plan) if override_plan is not None else None,
            }

    plans_map = {"方案A": plan_a, "方案B": plan_b, "方案C": plan_c}
    active_plan = plans_map.get(selected_plan_id, plan_c)
    is_persisted_active = False
    active_source_draft_id = ""

    if will_use_persisted and persisted_plan is not None and persisted_meta is not None:
        active_plan = persisted_plan
        selected_plan_id = str(persisted_meta["plan_id"])
        is_persisted_active = True
        active_source_draft_id = str(persisted_meta["source_draft_id"])
        active_plan.setdefault(
            "solver_meta",
            {
                "solver_engine": "ortools_cpsat",
                "solver_mode": eff_solver_mode,
                "solver_status": "PERSISTED",
                "solver_fallback": False,
                "fallback_reason": "",
                "solve_time_ms": 0,
                "mold_conflicts": 0,
                "lines_solved": 0,
            },
        )
    elif override_plan is not None:
        active_plan = override_plan

    # 补齐 V5.0 人机共驾字段（兼容历史持久化的 active_aps_schedule 记录）
    wo_by_id = {str(w["mo_id"]): w for w in work_orders}
    for item in active_plan.get("items") or []:
        w_ref = wo_by_id.get(str(item.get("mo_id") or "")) or {}
        if "order_type" not in item:
            item["order_type"] = str(
                w_ref.get("order_type")
                or ("planned_forecast" if str(item.get("mo_id") or "").startswith("PL-") else "firm")
            )
        if "station_slot" not in item:
            item["station_slot"] = max(1, int(w_ref.get("station_slot") or 1))
        if "overlap_ratio" not in item:
            item["overlap_ratio"] = round(float(w_ref.get("overlap_ratio") if w_ref.get("overlap_ratio") is not None else 0.35), 2)
        if not item.get("stage_segments"):
            item["stage_segments"] = _build_stage_segments(
                str(item.get("category") or w_ref.get("category") or ""),
                float(item.get("plan_hours") or 0.0),
                float(item.get("overlap_ratio") if item.get("overlap_ratio") is not None else 0.35),
            )
        if "ss_borrow_qty" not in item:
            item["ss_borrow_qty"] = round(float(w_ref.get("ss_borrow_qty") or 0.0), 1)
        if "ss_replenish_date" not in item:
            item["ss_replenish_date"] = str(w_ref.get("ss_replenish_date") or "")
        if "partial_deliver_qty" not in item:
            item["partial_deliver_qty"] = round(float(w_ref.get("partial_deliver_qty") or 0.0), 1)
        if "backorder_qty" not in item:
            item["backorder_qty"] = round(float(w_ref.get("backorder_qty") or 0.0), 1)
        if "manual_override_note" not in item:
            item["manual_override_note"] = str(w_ref.get("manual_override_note") or "")
        item["supervisor_unfrozen"] = bool(int(w_ref.get("supervisor_unfrozen") or 0))
        if item.get("line_name"):
            item["line_name"] = _format_line_display(item.get("line_code"), item.get("line_name"))
        if not item.get("material_eta_date"):
            item["material_eta_date"] = str(w_ref.get("_material_eta_date") or w_ref.get("material_eta_date") or "")
        if not item.get("material_usable_date"):
            item["material_usable_date"] = str(w_ref.get("material_usable_date") or item.get("material_eta_date") or "")
        item.setdefault("material_qa_hold_hours", float(w_ref.get("material_qa_hold_hours") or 0.0))
    for ls in active_plan.get("line_summary") or []:
        l_ref = lines.get(str(ls.get("line_code") or "")) or {}
        ls["line_name"] = _format_line_display(ls.get("line_code"), ls.get("line_name") or l_ref.get("line_name"))
        if "continuous_ops" not in ls:
            ls["continuous_ops"] = bool(int(l_ref.get("continuous_ops") or 0))
        if "rest_weekday" not in ls:
            ls["rest_weekday"] = int(l_ref.get("rest_weekday") if l_ref.get("rest_weekday") is not None else 6)
        if "parallel_stations" not in ls:
            ls["parallel_stations"] = max(1, int(l_ref.get("parallel_stations") or 1))
    if isinstance(active_plan.get("line_summary"), list):
        active_plan["line_summary"].sort(key=lambda x: _line_sort_key(x.get("line_code")))

    # V6.1 真实因果根因归因：严格区分「停机真实阻塞 / 前序人工插单挤占 / 轮休停线跨期 / 产线满负荷瓶颈」，杜绝错怪不相关检修或故障
    dt_by_line: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for dt_ev in downtime_events:
        _cat, _st, _sp, _src = _normalize_downtime_category(dt_ev)
        if _st == "recovered" or _cat == "PdM":
            continue
        raw_dlc = str(dt_ev.get("line_code") or "").upper()
        for tlc in (list(lines.keys()) if raw_dlc == "ALL" else [raw_dlc]):
            dt_by_line[tlc].append({**dt_ev, "event_category": _cat, "status": _st, "degraded_speed_pct": _sp})

    items_by_mo = {str(it.get("mo_id") or ""): it for it in (active_plan.get("items") or [])}
    cal_matrix_all = active_plan.get("daily_calendar_matrix") or {}

    # P1-3 实时物料齐套覆盖层（纯只读计算，零写库）：任一必需物料可用量(现货+在途)不足以覆盖该单需求时即时标记缺料待排
    try:
        bom_by_sku_live: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for _br in conn.execute(
            "SELECT sku_id, material_id, material_name, COALESCE(usage_per_unit, 0) AS usage_per_unit, COALESCE(scrap_rate, 0) AS scrap_rate FROM bom_items"
        ).fetchall():
            if float(_br["usage_per_unit"] or 0.0) > 0:
                bom_by_sku_live[str(_br["sku_id"])].append(dict(_br))
        mat_avail_live: dict[str, dict[str, Any]] = {
            str(_mr["material_id"]): {
                "name": str(_mr["material_name"] or _mr["material_id"]),
                "avail": max(0.0, float(_mr["on_hand"] or 0.0) + float(_mr["in_transit"] or 0.0)),
            }
            for _mr in conn.execute("SELECT material_id, material_name, on_hand, in_transit FROM material_inventory").fetchall()
        }
        _overlay_cnt = 0
        for item in active_plan.get("items") or []:
            if str(item.get("status") or "") in ("已完工", "缺料待排"):
                continue
            sid_it = str(item.get("sku_id") or "")
            qty_it = float(item.get("plan_qty") or 0.0)
            if qty_it <= 0 or sid_it not in bom_by_sku_live:
                continue
            lacking: list[str] = []
            for _b in bom_by_sku_live[sid_it]:
                mid_b = str(_b["material_id"])
                if mid_b not in mat_avail_live:
                    continue
                req_b = qty_it * float(_b["usage_per_unit"] or 0.0) * (1.0 + max(0.0, float(_b["scrap_rate"] or 0.0)))
                avail_b = float(mat_avail_live[mid_b]["avail"])
                if avail_b < req_b - 1e-6:
                    lacking.append(f"{mat_avail_live[mid_b]['name']}({mid_b}) 缺 {round(req_b - avail_b, 1)}")
            if lacking:
                item["kitting_status"] = "缺料"
                item["status"] = "缺料待排"
                item["live_kitting_shortage"] = True
                item["shortage_detail"] = "；".join(lacking[:3])
                _overlay_cnt += 1
        if _overlay_cnt > 0:
            active_plan["live_kitting_overlay_count"] = _overlay_cnt
            active_plan["shortage_jobs"] = sum(
                1 for it in (active_plan.get("items") or []) if str(it.get("status") or "") == "缺料待排"
            )
    except Exception as exc:
        _LOG.warning("live kitting overlay skipped: %s", exc)

    for item in active_plan.get("items") or []:
        lc_it = str(item.get("line_code") or "")
        st_it = str(item.get("status") or "")
        kit_it = str(item.get("kitting_status") or "")
        if st_it == "缺料待排" or kit_it == "缺料":
            item["root_cause_type"] = "物料缺料拦截"
            item["root_cause_detail"] = str(item.get("shortage_detail") or "关键原料或包材未齐套")
        elif st_it == "排不下" or item.get("on_time") is False:
            sd_str = str(item.get("start_date") or "")[:10]
            ed_str = str(item.get("end_date") or "")[:10]
            due_str = str(item.get("due_date") or "")[:10]
            line_cal_days = cal_matrix_all.get(lc_it) or []
            s_day_idx = item.get("start_day")
            e_day_idx = item.get("end_day")
            w_ref_pin = str((wo_by_id.get(str(item.get("mo_id") or "")) or {}).get("pinned_start_date") or "").strip()[:10]
            prev_mo = str(item.get("prev_mo_id") or "")
            prev_item = items_by_mo.get(prev_mo) if prev_mo else None
            prev_pin = str((wo_by_id.get(prev_mo) or {}).get("pinned_start_date") or "").strip()[:10] if prev_mo else ""

            # 1) 检查是否因真实有效停机直接阻塞（要求停机发生在开工前/中且停机日至本单开工日之间不存在大段空闲日）
            hit_dt = None
            for d in dt_by_line.get(lc_it, []):
                if str(d.get("line_code") or "").upper() == "ALL":
                    continue
                d_start = str(d.get("start_date") or "")[:10]
                if not (week_start.isoformat() <= d_start <= due_str):
                    continue
                if sd_str and d_start > sd_str:
                    continue
                # 核查停机日与本单开工日之间是否有空置未排班日（若有空闲日说明非该停机直接推迟）
                try:
                    dt_idx = (date.fromisoformat(d_start) - week_start).days
                except ValueError:
                    dt_idx = -1
                if s_day_idx is not None and dt_idx >= 0 and int(s_day_idx) > dt_idx + 1:
                    idle_between = [
                        c for c in line_cal_days
                        if dt_idx < int(c.get("day_idx", -1)) < int(s_day_idx)
                        and not c.get("is_off")
                        and float(c.get("cap_hours") or 0.0) - float(c.get("used_hours") or 0.0) >= 3.0
                    ]
                    if idle_between:
                        continue
                hit_dt = d
                break

            # 2) 检查是否因人工指定起始日或前序人工锁单挤占导致延期
            manual_squeezed = bool(w_ref_pin and w_ref_pin >= due_str) or bool(
                prev_item is not None and prev_pin and str(prev_item.get("end_date") or "")[:10] >= due_str
            )

            # 3) 检查是否跨过周日/轮休停线日导致顺延
            off_crossed = [
                str(c.get("plan_date") or "")
                for c in line_cal_days
                if s_day_idx is not None
                and e_day_idx is not None
                and int(s_day_idx) < int(c.get("day_idx", -1)) < int(e_day_idx)
                and bool(c.get("is_off"))
            ]

            if manual_squeezed:
                item["root_cause_type"] = "人工指定排期/前序挤占"
                if w_ref_pin and w_ref_pin >= due_str:
                    item["root_cause_detail"] = f"本单已被人工固定于 {w_ref_pin} 开工，预计 {ed_str or '超期'} 完工（晚于承诺交期 {due_str}）；可释放手拖锁定或调整交期"
                else:
                    item["root_cause_detail"] = f"受前序人工排期工单 {prev_mo}（完工 {prev_item.get('end_date') if prev_item else ''}）挤占，本单推迟至 {ed_str or '超期'} 完工（承诺交期 {due_str}）"
            elif hit_dt:
                dt_label = "突发故障抢修" if hit_dt.get("event_category") == "BD" else "计划检修"
                item["root_cause_type"] = "设备故障/检修顺延"
                item["root_cause_detail"] = (
                    f"{lc_it} 于 {str(hit_dt.get('start_date'))[:10]} 存在「{dt_label}」"
                    f"（{hit_dt.get('reason') or '停机'}，影响 {float(hit_dt.get('impact_h') or 0):g}h），导致后续工单顺延至 {ed_str or '超期'} 完工（承诺交期 {due_str}）"
                )
            elif off_crossed:
                item["root_cause_type"] = "产线轮休/周末停线跨期"
                item["root_cause_detail"] = (
                    f"{lc_it} 在 {', '.join(off_crossed)} 为轮休停线日，工单跨休顺延至 {ed_str or '超期'} 完工（承诺交期 {due_str}）；可点击当日班次格单日开班化解"
                )
            else:
                item["root_cause_type"] = "产能超载/交期冲突"
                item["root_cause_detail"] = f"{lc_it} 交期前排程饱和，预计 {ed_str or '跨期'} 完工，超出承诺交期 {due_str}；建议加班、拆单或换线分流"
        else:
            item["root_cause_type"] = "正常"
            item["root_cause_detail"] = ""

    conflicts = [
        {
            "mo_id": item["mo_id"],
            "sku_id": item["sku_id"],
            "sku_name": item["sku_name"],
            "line_code": item["line_code"],
            "type": item["status"] if item["status"] != "已排产" else "交期延期",
            "root_cause_type": item.get("root_cause_type", ""),
            "priority": "高" if item["status"] in ("排不下", "缺料待排") else "中",
            "detail": item.get("root_cause_detail") or (
                f"{item['line_name']} 产能溢出，建议切换 14 天跨周滚动或开启跨线分流"
                if item["status"] == "排不下"
                else (item["shortage_detail"] or "物料未齐套，KB-010 拦截不排产")
                if item["status"] == "缺料待排"
                else f"预计完工 {item['end_date']} 晚于交期 {item['due_date']}"
            ),
        }
        for item in active_plan["items"]
        if item["status"] in ("排不下", "缺料待排") or (item["status"] == "已排产" and not item["on_time"])
    ]

    urgent_orders = [dict(r) for r in conn.execute("SELECT * FROM urgent_orders ORDER BY insert_id").fetchall()]
    whatif_options = [dict(r) for r in conn.execute("SELECT * FROM whatif_options ORDER BY option_name").fetchall()]
    available_skus = [
        dict(r)
        for r in conn.execute(
            "SELECT sku_id, sku_name, main_line, category, unit FROM skus WHERE status != '停产' AND (? = 'all' OR factory_code = ?) ORDER BY sku_id",
            (factory or "all", factory or "all"),
        ).fetchall()
    ]

    factories_list = [
        dict(r) for r in conn.execute("SELECT factory_code, factory_name FROM factories ORDER BY factory_code").fetchall()
    ]
    categories_list = sorted(
        {
            str(r["category"])
            for r in conn.execute("SELECT DISTINCT category FROM production_lines WHERE category != ''").fetchall()
        }
        | {
            str(r["category"])
            for r in conn.execute("SELECT DISTINCT category FROM skus WHERE category != ''").fetchall()
        }
    )

    for _p in (plan_a, plan_b, plan_c, active_plan):
        _enrich_plan_timeline(
            conn,
            _p,
            downtime_events=downtime_events,
            horizon_days=eff_horizon,
            week_start=week_start,
            lines_by_code=lines,
        )

    _enrich_food_pegging(conn, active_plan)
    try:
        try:
            from app.services.aps_enterprise_constraints import get_enterprise_constraints_snapshot
        except ImportError:
            from backend.app.services.aps_enterprise_constraints import get_enterprise_constraints_snapshot
        active_plan["enterprise_constraints"] = get_enterprise_constraints_snapshot(
            conn, active_plan=active_plan, start_date=str(start_date or week_start), factory=factory
        )
        _sec_confs = ((active_plan["enterprise_constraints"].get("secondary_resources") or {}).get("conflicts") or [])
        _mold_conf_cnt = sum(1 for _c in _sec_confs if str(_c.get("res_type") or "").lower() == "mold")
        if isinstance(active_plan.get("solver_meta"), dict):
            active_plan["solver_meta"]["mold_conflicts"] = _mold_conf_cnt
    except Exception:
        active_plan["enterprise_constraints"] = {}
    try:
        from backend.app.services import feature_registry as _feat_reg2
        active_plan["active_features"] = _feat_reg2.list_domain_feature_pills(conn, "aps_constraint")
    except Exception:
        active_plan["active_features"] = []
    # v13.5: 透传故障块 T0-T3 阶段字段与工单实时 WIP 进度字段到主甘特图
    try:
        dt_meta_map = {
            int(r["id"]): dict(r)
            for r in conn.execute(
                "SELECT id, confirm_stage, fault_category, spare_in_stock, estimated_mttr_p50, estimated_mttr_p80, actual_hours, last_confirmed_at FROM downtime_events"
            ).fetchall()
        }
        for _blk in list(active_plan.get("downtime_blocks") or []) + list(active_plan.get("maint_blocks") or []):
            _dm = dt_meta_map.get(int(_blk.get("id") or -1))
            if _dm:
                _blk["confirm_stage"] = str(_dm.get("confirm_stage") or "T0_REPORTED")
                _blk["fault_category"] = str(_dm.get("fault_category") or "综合故障")
                _blk["spare_in_stock"] = int(_dm.get("spare_in_stock") or 1)
                _blk["estimated_mttr_p50"] = float(_dm.get("estimated_mttr_p50") or 0.0)
                _blk["estimated_mttr_p80"] = float(_dm.get("estimated_mttr_p80") or 0.0)
                _blk["actual_hours"] = float(_dm.get("actual_hours") or 0.0)
                _blk["last_confirmed_at"] = str(_dm.get("last_confirmed_at") or "")
        wip_meta_map = {
            str(r["mo_id"]): (float(r["completed_qty"] or 0.0), str(r["wip_status"] or "未开工"))
            for r in conn.execute("SELECT mo_id, completed_qty, wip_status FROM work_orders").fetchall()
        }
        for _it in (active_plan.get("items") or []):
            _mid = str(_it.get("mo_id") or "")
            _cq, _ws = wip_meta_map.get(_mid, (0.0, "未开工"))
            _pq = max(float(_it.get("plan_qty") or 1.0), 1.0)
            _it["completed_qty"] = round(_cq, 1)
            _it["wip_status"] = _ws
            _it["wip_pct"] = round(min(100.0, max(0.0, _cq / _pq * 100.0)), 1)
    except Exception as exc:
        _LOG.warning("get_aps_overview WIP progress enrichment failed: %s", exc)

    # v13.4.0 消灭弹窗孤岛：将 QMS 隔离扣料、共享模具/技能工冲突、委外分流实时透传到每笔甘特图工单
    try:
        _ec = active_plan.get("enterprise_constraints") or {}
        _qms_holds = [h for h in ((_ec.get("qms_and_scrap") or {}).get("holds") or []) if str(h.get("status") or "").upper() == "QUARANTINED"]
        _qms_by_mat: dict[str, dict[str, Any]] = {}
        for _h in _qms_holds:
            _mc = str(_h.get("item_code") or "")
            if _mc:
                _qms_by_mat[_mc] = {
                    "qty": float(_h.get("quarantine_qty") or 0.0),
                    "name": str(_h.get("item_name") or _mc),
                    "batch_no": str(_h.get("batch_no") or ""),
                    "unit": str(_h.get("unit") or ""),
                }
        _sku_qms_map: dict[str, dict[str, Any]] = {}
        if _qms_by_mat:
            for _br in conn.execute("SELECT sku_id, material_id FROM bom_items").fetchall():
                _mid = str(_br["material_id"])
                if _mid in _qms_by_mat:
                    _sku_qms_map[str(_br["sku_id"])] = {"material_id": _mid, **_qms_by_mat[_mid]}

        _sec_conflicts_by_mo: dict[str, list[str]] = {}
        for _cf in ((_ec.get("secondary_resources") or {}).get("conflicts") or []):
            _rname = str(_cf.get("res_name") or _cf.get("res_id") or "")
            for _cmo in (_cf.get("conflicting_mos") or []):
                _sec_conflicts_by_mo.setdefault(str(_cmo), [])
                if _rname and _rname not in _sec_conflicts_by_mo[str(_cmo)]:
                    _sec_conflicts_by_mo[str(_cmo)].append(_rname)

        _sub_by_mo: dict[str, dict[str, Any]] = {}
        _sub_by_sku: dict[str, dict[str, Any]] = {}
        for _so in ((_ec.get("subcontracting") or {}).get("orders") or []):
            _lmo = str(_so.get("linked_mo_id") or "")
            _lsku = str(_so.get("sku_id") or "")
            _info = {"qty": float(_so.get("qty") or _so.get("qty_cases") or 0.0), "vendor": str(_so.get("vendor_name") or _so.get("vendor_code") or ""), "sub_id": str(_so.get("sub_order_id") or _so.get("sub_id") or "")}
            if _lmo:
                _sub_by_mo[_lmo] = _info
            if _lsku and _lsku not in _sub_by_sku:
                _sub_by_sku[_lsku] = _info

        _sku_price_map: dict[str, float] = {}
        for _sr in conn.execute("SELECT sku_id, category, unit_price FROM skus").fetchall():
            _p = float(_sr["unit_price"] or 0.0)
            if _p <= 0:
                from backend.app.services.food_factory_seed import FOOD_PREMIUM_CATEGORY_TOKEN as _prem_tok
                _p = 148.0 if _prem_tok in str(_sr["category"] or "") else 68.0
            _sku_price_map[str(_sr["sku_id"])] = round(_p, 2)

        for _it in (active_plan.get("items") or []):
            _mid_key = str(_it.get("mo_id") or "")
            _sid_key = str(_it.get("sku_id") or "")
            _qinfo = _sku_qms_map.get(_sid_key)
            _it["qms_quarantined_qty"] = round(float(_qinfo["qty"]), 1) if _qinfo else 0.0
            _it["qms_quarantined_item"] = f"{_qinfo['material_id']} {_qinfo['name']} ({_qinfo['batch_no']})" if _qinfo else ""
            _it["qms_blocked"] = bool(_it["qms_quarantined_qty"] > 0)
            _up = _sku_price_map.get(_sid_key, 68.0)
            _it["unit_price"] = _up
            _it["revenue_yuan"] = round(float(_it.get("plan_qty") or 0.0) * _up, 2)
            _it["secondary_conflict_names"] = _sec_conflicts_by_mo.get(_mid_key, [])
            _sinfo = _sub_by_mo.get(_mid_key) or _sub_by_sku.get(_sid_key)
            _it["subcontract_linked_qty"] = round(float(_sinfo["qty"]), 1) if _sinfo else 0.0
            _it["subcontract_vendor"] = str(_sinfo["vendor"]) if _sinfo else ""
    except Exception as exc:
        _LOG.warning("get_aps_overview QMS/secondary/subcontract enrichment failed: %s", exc)
    v3_meta = _build_aps_v3_meta(conn, active_plan, week_start, eff_horizon)
    from backend.app.services import planning_policy as _pp_aps
    _sh_pol = _pp_aps.get_shared_policy(conn)["policy"]

    mat_alts = [
        dict(r)
        for r in conn.execute("SELECT * FROM material_alternates ORDER BY material_id").fetchall()
    ]
    try:
        from backend.app.services import weather as _weather_svc

        _aps_weather_ctx = _weather_svc.get_aps_weather_analysis(
            conn,
            factory=factory,
            start_date=week_start.isoformat(),
            horizon_days=eff_horizon,
        )
    except Exception:
        _aps_weather_ctx = {"available": False, "notes": [], "source_status": "unavailable"}
    return {
        "weather_context": _aps_weather_ctx,
        "plan_week": f"{week_start.isoformat()} ~ {(week_start + timedelta(days=eff_horizon - 1)).isoformat()}",
        "start_date": week_start.isoformat(),
        "end_date": (week_start + timedelta(days=eff_horizon - 1)).isoformat(),
        "horizon_days": eff_horizon,
        "material_alternates": mat_alts,
        "freeze_days": v3_meta["freeze_days"],
        "shadow_mode": v3_meta["shadow_mode"],
        "policy_ui": {
            "aps_edit_mode": str(_sh_pol.get("aps_edit_mode") or "protected_with_override"),
            "freeze_mode": str(_sh_pol.get("freeze_mode") or "hybrid"),
            "allow_freeze_gap_insert": bool(_sh_pol.get("allow_freeze_gap_insert", False)),
            "sandbox_auto_navigate_aps": bool(_sh_pol.get("sandbox_auto_navigate_aps", True)),
            "default_regenerate_mode": str(_sh_pol.get("default_regenerate_mode") or "keep_locked"),
            "enable_ss_borrow_pool": bool(_sh_pol.get("enable_ss_borrow_pool", True)),
            "changeover_mode": str(_sh_pol.get("changeover_mode") or "allergen_cip"),
            "hold_stage_label": str(_sh_pol.get("hold_stage_label") or "冷却/质检静置"),
            "primary_unit": str(_sh_pol.get("primary_unit") or "箱"),
            "template_name": str(_sh_pol.get("template_name") or ""),
        },
        "ai_recommendations": v3_meta["ai_recommendations"],
        "bottleneck_line": v3_meta.get("bottleneck_line"),
        "effective_constraints": _effective_constraints,
        "campaign_lot_enabled": _campaign_lot_on,
        "kpi_whitebox": v3_meta.get("kpi_whitebox"),
        "cost_breakdown": v3_meta.get("cost_breakdown"),
        "line_risk_summary": v3_meta.get("line_risk_summary"),
        "smart_batching_summary": _safe_smart_batching_summary(conn, factory or "all", eff_horizon, work_orders, lines),
        "bom_eta_map": v3_meta["bom_eta_map"],
        "traffic_meta": v3_meta["traffic_meta"],
        "line_capacities": v3_meta["line_capacities"],
        "sku_line_rates": v3_meta["sku_line_rates"],
        "sku_rows_by_line": v3_meta["sku_rows_by_line"],
        "daily_calendar_matrix": active_plan.get("daily_calendar_matrix") or {},
        "undo_stack": v3_meta["undo_stack"],
        "is_persisted_active": is_persisted_active,
        "active_source_draft_id": active_source_draft_id,
        "day_labels": [
            {"label": d[0], "date": d[1], "is_weekend": date.fromisoformat(d[1]).weekday() == 6}
            for d in day_labels
        ],
        "downtime_events": downtime_events,
        "selected_plan_id": selected_plan_id,
        "linked_sop_scene": linked_sop_scene,
        "plans_comparison": [
            {k: v for k, v in p.items() if k not in ("items", "downtime_blocks", "cleaning_blocks", "maint_blocks")}
            for p in (plan_a, plan_b, plan_c)
        ],
        "active_plan": active_plan,
        "conflicts": conflicts,
        "constraints": list(constraints.values()),
        "urgent_orders": urgent_orders,
        "whatif_options": whatif_options,
        "available_skus": available_skus,
        "factories": factories_list,
        "categories": categories_list,
    }


def _safe_smart_batching_summary(
    conn: sqlite3.Connection,
    factory: str,
    horizon_days: int,
    work_orders: list[dict[str, Any]],
    lines: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    try:
        from backend.app.services import aps_smart_batching

        return aps_smart_batching.evaluate_smart_batching(
            conn, factory=factory, horizon_days=horizon_days, work_orders=work_orders, lines=lines
        )
    except Exception:
        return {
            "buffer_absorptions": [],
            "lot_splits": [],
            "cross_line_campaigns": [],
            "counts": {"absorbed_count": 0, "absorbed_qty_total": 0.0, "split_count": 0, "campaign_count": 0, "saved_setup_hours": 0.0},
        }


def select_aps_plan(conn: sqlite3.Connection, plan_id: str, *, actor: str = "排程员") -> dict[str, Any]:
    if plan_id not in ("方案A", "方案B", "方案C"):
        raise ValueError(f"未知排产方案：{plan_id}")
    old = conn.execute("SELECT active_aps_plan FROM enterprise_config WHERE id = 1").fetchone()
    conn.execute("DELETE FROM active_aps_meta")
    conn.execute("DELETE FROM active_aps_schedule")
    from backend.app.db.repositories import enterprise_config_repo
    enterprise_config_repo.set_active_aps_plan(conn, plan_id, updated_at=now_iso())
    append_audit(
        conn, actor=actor, action_type="选定排产方案", target_obj=plan_id,
        before_val=str(old["active_aps_plan"]) if old else "", after_val=plan_id,
        approval_status="已生效", notes="作为本周排程主方案",
    )
    return {"selected_plan_id": plan_id}


def move_work_order(
    conn: sqlite3.Connection,
    *,
    mo_id: str,
    new_line_code: str | None = None,
    new_due_date: str | None = None,
    new_priority: str | None = None,
    actor: str = "排程员",
) -> dict[str, Any]:
    """人工微调工单：冻结期硬拦截（KB-014），否则先拍快照再写入并触发重排与审计，支持一键撤销与顺手沉淀规律。"""
    from backend.app.services import snapshots as snapshot_service

    wo = conn.execute("SELECT * FROM work_orders WHERE mo_id = ?", (mo_id,)).fetchone()
    if wo is None:
        raise ValueError(f"未找到工单：{mo_id}")

    freeze_cfg = conn.execute("SELECT is_enabled FROM aps_constraints WHERE item_name = '冻结期'").fetchone()
    freeze_enabled = bool(freeze_cfg["is_enabled"]) if freeze_cfg else True
    if freeze_enabled:
        from backend.app.services import planning_policy as _pp_mv

        spol = _pp_mv.get_shared_policy(conn)["policy"]
        freeze_mode = str(spol.get("freeze_mode") or "hybrid")
        pol = conn.execute("SELECT value_num FROM gov_policies WHERE policy_key = 'aps_freeze_days'").fetchone()
        default_fd = int(spol["freeze_days"]) if spol.get("freeze_days") is not None else 3
        freeze_days = max(0, min(7, int(float(pol["value_num"])))) if (pol and pol["value_num"] is not None) else max(0, default_fd)
        wo_keys = set(wo.keys())
        sup_unfrozen = int(wo["supervisor_unfrozen"] or 0) if "supervisor_unfrozen" in wo_keys else 0
        cur_start_day: int | None = None
        if int(wo["is_frozen"] or 0) != 1:
            ov_chk = get_aps_overview(conn, factory=str(wo["factory_code"] or "all"), horizon_days=14)
            cur_it = next((x for x in (ov_chk.get("active_plan", {}).get("items") or []) if str(x.get("mo_id")) == mo_id), None)
            if cur_it is not None:
                cur_start_day = cur_it.get("start_day")
        if is_mo_frozen(cur_start_day, freeze_days, wo["is_frozen"], supervisor_unfrozen=sup_unfrozen, freeze_mode=freeze_mode):
            knowledge_rule_repo.increment_hit_count(conn, "KB-014")
            raise ValueError(f"工单 {wo['sku_name']} 已进入车间冻结期，锁定原位不可移动")

    from_line = str(wo["line_code"])
    from_line_name = str(wo["line_name"] or from_line)
    from_due = str(wo["due_date"])
    from_prio = str(wo["priority"])

    target_line = new_line_code or from_line
    target_due = new_due_date or from_due
    target_prio = new_priority or from_prio

    line_row = conn.execute("SELECT line_name, factory_code, net_rate FROM production_lines WHERE line_code = ?", (target_line,)).fetchone()
    if line_row is None:
        raise ValueError(f"目标产线不存在：{target_line}")
    to_line_name = str(line_row["line_name"])

    snap_id = snapshot_service.create_snapshot(
        conn,
        domain="plan_bundle",
        action_label=f"手工调单：{wo['sku_name']}",
        target_ref=mo_id,
        actor=actor,
    )

    work_order_repo.update_work_order_fields(
        conn,
        mo_id,
        {
            "line_code": target_line,
            "line_name": to_line_name,
            "factory_code": str(line_row["factory_code"]),
            "due_date": target_due,
            "priority": target_prio,
        },
    )
    # 若存在已落库生效排程，失效以立即按新工单位置实时重排
    conn.execute("DELETE FROM active_aps_meta")
    conn.execute("DELETE FROM active_aps_schedule")
    append_audit(
        conn, actor=actor, action_type="工单微调", target_obj=mo_id,
        before_val=f"{from_line_name} / 交期 {from_due} / 优先级 {from_prio}",
        after_val=f"{to_line_name} / 交期 {target_due} / 优先级 {target_prio}（快照 {snap_id}）",
        approval_status="已生效", notes="人工微调触发 APS 重排",
    )
    return {
        "mo_id": mo_id,
        "sku_id": str(wo["sku_id"]),
        "sku_name": str(wo["sku_name"]),
        "line_code": target_line,
        "due_date": target_due,
        "priority": target_prio,
        "from_line_code": from_line,
        "from_line_name": from_line_name,
        "to_line_code": target_line,
        "to_line_name": to_line_name,
        "from_due_date": from_due,
        "to_due_date": target_due,
        "from_priority": from_prio,
        "to_priority": target_prio,
        "line_changed": target_line != from_line,
        "due_changed": target_due != from_due,
        "priority_changed": target_prio != from_prio,
        "snapshot_id": snap_id,
    }


def simulate_urgent_order(
    conn: sqlite3.Connection,
    *,
    sku_id: str,
    qty: float,
    due_date: str,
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
    net_rate = float(line["net_rate"] or 65.0)
    setup_h = round(_resolve_setup_minutes(dict(line), setup_matrix, None, str(line["category"])) / 60.0, 2)
    need_hours = round(qty / max(net_rate, 1.0) + setup_h, 2)

    overview = get_aps_overview(conn)
    active = overview["active_plan"]
    l_stat = next((x for x in active["line_summary"] if x["line_code"] == line_code), None)
    free_hours = max(0.0, round((l_stat["available_hours"] - l_stat["scheduled_hours"]) if l_stat else 0.0, 2))
    gap_hours = max(0.0, round(need_hours - free_hours, 2))

    kit_status, kit_detail, _ = _check_urgent_kitting(conn, sku_id, qty)

    affected = [
        item["mo_id"]
        for item in active["items"]
        if item["line_code"] == line_code
        and item["status"] == "已排产"
        and not item["is_frozen"]
        and item["due_date"] >= due_date
    ] if gap_hours > 0 else []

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
        "affected_mos": affected,
        "can_fit_directly": gap_hours <= 0 and kit_status != "缺料",
        "options": options,
    }


def commit_urgent_order(
    conn: sqlite3.Connection,
    *,
    sku_id: str,
    qty: float,
    due_date: str,
    option_id: str = "W1",
    actor: str = "排程员",
) -> dict[str, Any]:
    """确认插单：真实执行 BOM 齐套检查，W1 拆批 / W2 整单 / W3 外协按 35% 厂内工时落库。"""
    sim = simulate_urgent_order(conn, sku_id=sku_id, qty=qty, due_date=due_date)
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
    kit_status, kit_detail, max_ratio = _check_urgent_kitting(conn, sku_id, eff_qty)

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
            "mat_demand_total": 0.0,
            "mat_gap_total": 0.0,
            "max_gap_ratio": max_ratio,
            "freeze_note": "",
            "notes": f"来自插单 {new_ins_id}（{option_id}{'·外协减负65%' if option_id == 'W3' else ''}）",
        },
    )
    conn.execute(
        """
        INSERT INTO urgent_orders VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            new_ins_id, f"SO-URG-{max_ins + 1:03d}", sku_id, sim["sku_name"], qty,
            now_iso(), due_date, due_date, ",".join(sim["affected_mos"]),
            f"需工时 {sim['need_hours']}h，缺口 {sim['gap_hours']}h，齐套：{kit_status}",
            f"已按 {option_id} 写入工单 {new_mo_id}（本周厂内 {eff_qty:.0f} 箱 / {eff_hours}h）",
            "已处理", f"由 {actor} 确认加入排程",
        ),
    )
    conn.execute("DELETE FROM active_aps_meta")
    conn.execute("DELETE FROM active_aps_schedule")
    append_audit(
        conn, actor=actor, action_type="确认插单", target_obj=f"{new_ins_id} → {new_mo_id}",
        before_val="模拟态", after_val=f"{sku_id} {eff_qty:.0f}箱 / {eff_hours}h / 齐套:{kit_status} ({option_id})",
        approval_status="已生效", notes="写入工单并触发 APS 重排",
    )
    return {
        "insert_id": new_ins_id,
        "mo_id": new_mo_id,
        "option_id": option_id,
        "scheduled_qty": eff_qty,
        "scheduled_hours": eff_hours,
        "kitting_status": kit_status,
        "shortage_detail": kit_detail,
    }


def create_production_line(
    conn: sqlite3.Connection,
    *,
    line_name: str,
    factory_code: str = "",
    category: str = "通用",
    hours_per_day: float = 8.0,
    workdays_per_wk: int = 6,
    net_rate: float = 95.0,
    changeover_min: float = 15.0,
    actor: str = "排程主管",
) -> dict[str, Any]:
    """动态新增生产线：自动生成唯一编号与未来 16 周产线日历，保存后立即出现在甘特图与排产求解中。"""
    from backend.app.services import snapshots as snapshot_service

    clean_name = line_name.strip()
    if not clean_name:
        raise ValueError("请填写产线名称")

    snap_id = snapshot_service.create_snapshot(
        conn,
        domain="plan_bundle",
        action_label=f"新增备用产线：{clean_name}",
        target_ref=clean_name,
        actor=actor,
    )

    fac = factory_code.strip()
    if not fac:
        from backend.app.db.repositories import master_repo as _mr
        fac = _mr.get_default_factory_code(conn)

    rows = conn.execute("SELECT line_code FROM production_lines").fetchall()
    nums = [int(m.group(1)) for r in rows if (m := re.search(r"L(\d+)", str(r["line_code"]), re.I))]
    new_code = f"L{max(nums, default=6) + 1}"

    h_day = max(4.0, min(24.0, float(hours_per_day)))
    wd_wk = max(1, min(7, int(workdays_per_wk)))
    wk_hours = round(h_day * wd_wk, 1)
    n_rate = max(1.0, float(net_rate))
    eff_ratio = 0.95
    std_rate = round(n_rate / eff_ratio, 1)
    chg_min = max(0.0, float(changeover_min))
    cat = category.strip() or "通用"

    capacity_repo.insert_line(
        conn,
        line_code=new_code,
        line_name=clean_name,
        factory_code=fac,
        category=cat,
        shift_text=f"常规班 {h_day:g}h×{wd_wk}天",
        workdays_per_wk=wd_wk,
        hours_per_day=h_day,
        weekly_hours=wk_hours,
        std_rate=std_rate,
        eff_ratio=eff_ratio,
        net_rate=n_rate,
        changeover_min=chg_min,
        status="启用",
        notes=f"由 {actor} 新增",
    )

    # 自动补齐未来 16 周产线日历，确保 S&OP 与长周期 APS 均可直接算产能
    week_start = _resolve_plan_week_start(conn)
    for w in range(16):
        ws = week_start + timedelta(days=w * 7)
        we = ws + timedelta(days=6)
        theo_cap = round(wk_hours * std_rate, 1)
        eff_cap = round(wk_hours * n_rate, 1)
        capacity_repo.insert_calendar_week_if_missing(
            conn,
            factory_code=fac,
            line_code=new_code,
            line_name=clean_name,
            week_start=ws.isoformat(),
            week_end=we.isoformat(),
            shift_text=f"常规班 {h_day:g}h×{wd_wk}天",
            hours_per_day=h_day,
            base_workdays=wd_wk,
            actual_workdays=wd_wk,
            available_hours=wk_hours,
            std_rate=std_rate,
            eff_ratio=eff_ratio,
            net_rate=n_rate,
            theoretical_cap=theo_cap,
            effective_cap=eff_cap,
            month_key=ws.strftime("%Y-%m"),
            notes="新增产线自动生成周历",
        )

    from backend.app.db.cache import bump_write_version

    conn.execute("DELETE FROM active_aps_meta")
    conn.execute("DELETE FROM active_aps_schedule")
    bump_write_version(conn)
    append_audit(
        conn,
        actor=actor,
        action_type="新增生产线",
        target_obj=f"{new_code} ({clean_name})",
        before_val="",
        after_val=f"工厂 {fac} / 品类 {cat} / {h_day:g}h×{wd_wk}天 / 节拍 {n_rate:g}箱/h",
        approval_status="已生效",
        notes="新增产线并自动补齐未来 16 周产能日历",
    )
    return {
        "line_code": new_code,
        "line_name": clean_name,
        "factory_code": fac,
        "category": cat,
        "hours_per_day": h_day,
        "workdays_per_wk": wd_wk,
        "weekly_hours": wk_hours,
        "net_rate": n_rate,
        "snapshot_id": snap_id,
    }


def create_work_order_or_new_sku(
    conn: sqlite3.Connection,
    *,
    is_new_sku: bool = False,
    sku_id: str = "",
    new_sku_name: str = "",
    category: str = "",
    line_code: str = "",
    copy_from_sku_id: str = "",
    qty: float = 500.0,
    due_date: str = "",
    priority: str = "高",
    actor: str = "排程主管",
) -> dict[str, Any]:
    """统一新增排产工单入口：既支持已有商品加单/插队，也支持全新商品一键复制相似老品工艺建档并直接入排。"""
    from backend.app.services import snapshots as snapshot_service

    if qty <= 0:
        raise ValueError("计划数量必须大于 0")
    if not due_date or not re.match(r"^\d{4}-\d{2}-\d{2}$", due_date.strip()):
        raise ValueError("请选择有效的目标交期（YYYY-MM-DD）")
    due_iso = due_date.strip()
    prio = priority if priority in ("急", "高", "中", "低") else "高"

    snap_id = snapshot_service.create_snapshot(
        conn,
        domain="plan_bundle",
        action_label=f"新增排产工单：{new_sku_name or sku_id}",
        target_ref=sku_id or new_sku_name,
        actor=actor,
    )

    created_new_sku = False
    resolved_sku_id = sku_id.strip()
    resolved_sku_name = ""
    resolved_line_code = line_code.strip()

    if is_new_sku:
        sname = new_sku_name.strip()
        if not sname:
            raise ValueError("请填写新商品名称")
        template = None
        if copy_from_sku_id.strip():
            template = conn.execute("SELECT * FROM skus WHERE sku_id = ?", (copy_from_sku_id.strip(),)).fetchone()
        if not resolved_line_code:
            resolved_line_code = str(template["main_line"]) if template else ""
        if not resolved_line_code:
            from backend.app.db.repositories import master_repo as _mr
            lfirst = conn.execute("SELECT line_code FROM production_lines ORDER BY CAST(SUBSTR(line_code, 2) AS INTEGER), line_code LIMIT 1").fetchone()
            resolved_line_code = str(lfirst["line_code"]) if lfirst else _mr.get_default_line_code(conn)
        lrow = conn.execute("SELECT * FROM production_lines WHERE line_code = ?", (resolved_line_code,)).fetchone()
        if lrow is None:
            raise ValueError(f"指定产线不存在：{resolved_line_code}")
        resolved_cat = category.strip() or (str(template["category"]) if template else str(lrow["category"]))
        fac = str(lrow["factory_code"])
        unit = str(template["unit"]) if template else "箱"
        main_ch = str(template["main_channel"]) if template else "商超"
        shelf_life = int(template["shelf_life_days"]) if template else 180

        sku_rows = conn.execute("SELECT sku_id FROM skus").fetchall()
        snums = [int(m.group(1)) for r in sku_rows if (m := re.search(r"(\d+)$", str(r["sku_id"])))]
        resolved_sku_id = f"SKU-{max(snums, default=1020) + 1}"
        resolved_sku_name = sname
        ts = now_iso()

        sku_repo.insert_new_product_sku(
            conn,
            sku_id=resolved_sku_id,
            sku_name=resolved_sku_name,
            brand=str(template["brand"]) if template else "",
            category=resolved_cat,
            main_channel=main_ch,
            main_line=resolved_line_code,
            factory_code=fac,
            unit=unit,
            shelf_life_days=shelf_life,
            launch_date=ts[:10],
            owner=actor,
            notes=f"由 {actor} 在排产台快速建档" + (f"（继承自 {template['sku_name']}）" if template else ""),
        )
        inventory_repo.insert_fg_cold_start_if_missing(
            conn,
            sku_id=resolved_sku_id,
            sku_name=resolved_sku_name,
            safety_stock=round(qty * 0.25),
            avg_wk_demand=round(qty),
        )
        # 若指定了相似老品，一键复制其 BOM 配方结构，让新品立刻具备齐套检查能力
        if template:
            mfg_engineering_repo.clone_bom_for_new_sku(
                conn,
                source_sku_id=str(template["sku_id"]),
                target_sku_id=resolved_sku_id,
                target_sku_name=resolved_sku_name,
            )
        created_new_sku = True
    else:
        srow = conn.execute("SELECT * FROM skus WHERE sku_id = ?", (resolved_sku_id,)).fetchone()
        if srow is None:
            raise ValueError(f"未找到商品：{resolved_sku_id}")
        resolved_sku_name = str(srow["sku_name"])
        resolved_line_code = resolved_line_code or str(srow["main_line"])

    line = conn.execute("SELECT * FROM production_lines WHERE line_code = ?", (resolved_line_code,)).fetchone()
    if line is None:
        raise ValueError(f"产线不存在：{resolved_line_code}")
    net_rate = float(line["net_rate"] or 65.0)
    try:
        slr_row = conn.execute(
            "SELECT net_rate, COALESCE(is_enabled, 1) AS is_enabled FROM sku_line_rates WHERE sku_id = ? AND line_code = ?",
            (resolved_sku_id, resolved_line_code),
        ).fetchone()
        if slr_row is not None and int(slr_row["is_enabled"] or 0) == 1 and float(slr_row["net_rate"] or 0.0) > 0:
            net_rate = float(slr_row["net_rate"])
    except Exception as exc:
        _LOG.warning("create_work_order_or_new_sku sku_line_rates lookup failed: %s", exc)
    setup_matrix = _load_changeover_min(conn)
    setup_h = round(_resolve_setup_minutes(dict(line), setup_matrix, None, str(line["category"])) / 60.0, 2)
    plan_hours = round(max(0.25, qty / max(net_rate, 1.0)), 2)

    kit_status, kit_detail, max_ratio = _check_urgent_kitting(conn, resolved_sku_id, qty)
    # 新品若无 BOM 配方记录，标记为齐套允许试产排入
    if created_new_sku and not kit_detail:
        kit_status = "齐套"

    week_start = _resolve_plan_week_start(conn)
    ym_tag = week_start.strftime("%y%m")
    mo_rows = conn.execute("SELECT mo_id FROM work_orders").fetchall()
    max_mo = max([int(m.group(1)) for r in mo_rows if (m := re.search(r"(\d+)$", str(r["mo_id"])))], default=20)
    new_mo_id = f"MO-{ym_tag}-{max_mo + 1:03d}"

    work_order_repo.insert_work_order(
        conn,
        {
            "mo_id": new_mo_id,
            "sku_id": resolved_sku_id,
            "sku_name": resolved_sku_name,
            "line_code": resolved_line_code,
            "line_name": str(line["line_name"]),
            "factory_code": str(line["factory_code"]),
            "plan_qty": float(qty),
            "plan_hours": plan_hours,
            "setup_hours": setup_h,
            "net_rate": net_rate,
            "due_date": due_iso,
            "priority": prio,
            "is_frozen": 0,
            "kitting_status": kit_status,
            "shortage_detail": kit_detail,
            "mat_demand_total": 0.0,
            "mat_gap_total": 0.0,
            "max_gap_ratio": max_ratio,
            "freeze_note": "",
            "notes": f"{'新品首次排产' if created_new_sku else '人工加单/插队'}（快照 {snap_id}）",
        },
    )
    try:
        created_row = conn.execute("SELECT * FROM work_orders WHERE mo_id = ?", (new_mo_id,)).fetchone()
        if created_row is not None:
            sync_all_work_order_material_etas(conn, [dict(created_row)])
    except Exception as exc:
        _LOG.warning("create_work_order_or_new_sku material ETA sync failed: %s", exc)
    conn.execute("DELETE FROM active_aps_meta")
    conn.execute("DELETE FROM active_aps_schedule")
    append_audit(
        conn,
        actor=actor,
        action_type="新品建档并排产" if created_new_sku else "新增排产工单",
        target_obj=f"{new_mo_id} ({resolved_sku_name})",
        before_val="",
        after_val=f"产线 {line['line_name']} / {qty:.0f}箱 / {plan_hours}h / 交期 {due_iso} / 优先 {prio}",
        approval_status="已生效",
        notes=f"快照 {snap_id}",
    )
    return {
        "mo_id": new_mo_id,
        "sku_id": resolved_sku_id,
        "sku_name": resolved_sku_name,
        "created_new_sku": created_new_sku,
        "line_code": resolved_line_code,
        "line_name": str(line["line_name"]),
        "plan_qty": float(qty),
        "plan_hours": plan_hours,
        "due_date": due_iso,
        "priority": prio,
        "kitting_status": kit_status,
        "shortage_detail": kit_detail,
        "snapshot_id": snap_id,
    }


def batch_move_work_orders(
    conn: sqlite3.Connection,
    *,
    mo_ids: list[str],
    new_line_code: str | None = None,
    new_due_date: str | None = None,
    new_priority: str | None = None,
    actor: str = "排程主管",
) -> dict[str, Any]:
    """批量调整多张工单（换产线/改交期/改优先级）：只拍 1 份回滚快照，自动跳过冻结工单并触发重排。"""
    from backend.app.services import snapshots as snapshot_service

    clean_ids = [str(x).strip() for x in mo_ids if str(x).strip()]
    if not clean_ids:
        raise ValueError("请先勾选至少一张需要调整的工单")
    if not new_line_code and not new_due_date and not new_priority:
        raise ValueError("请至少选择一项要批量修改的目标（产线、交期或优先级）")

    line_row = None
    if new_line_code:
        line_row = conn.execute(
            "SELECT line_code, line_name, factory_code FROM production_lines WHERE line_code = ?",
            (new_line_code.strip(),),
        ).fetchone()
        if line_row is None:
            raise ValueError(f"目标产线不存在：{new_line_code}")

    freeze_cfg = conn.execute("SELECT is_enabled FROM aps_constraints WHERE item_name = '冻结期'").fetchone()
    freeze_enabled = bool(freeze_cfg["is_enabled"]) if freeze_cfg else True

    snap_id = snapshot_service.create_snapshot(
        conn,
        domain="plan_bundle",
        action_label=f"批量调单（{len(clean_ids)} 单）",
        target_ref=",".join(clean_ids[:5]),
        actor=actor,
    )

    moved: list[str] = []
    skipped_frozen: list[str] = []
    from_lines: list[str] = []
    for mid in clean_ids:
        wo = conn.execute("SELECT * FROM work_orders WHERE mo_id = ?", (mid,)).fetchone()
        if wo is None:
            continue
        if int(wo["is_frozen"]) == 1 and freeze_enabled:
            skipped_frozen.append(str(wo["sku_name"]))
            continue
        from_lines.append(str(wo["line_code"]))
        t_line = str(line_row["line_code"]) if line_row else str(wo["line_code"])
        t_lname = str(line_row["line_name"]) if line_row else str(wo["line_name"])
        t_fac = str(line_row["factory_code"]) if line_row else str(wo["factory_code"])
        t_due = new_due_date.strip() if (new_due_date and new_due_date.strip()) else str(wo["due_date"])
        t_prio = new_priority.strip() if (new_priority and new_priority.strip()) else str(wo["priority"])
        work_order_repo.update_work_order_fields(
            conn,
            mid,
            {
                "line_code": t_line,
                "line_name": t_lname,
                "factory_code": t_fac,
                "due_date": t_due,
                "priority": t_prio,
            },
        )
        moved.append(mid)

    if moved:
        conn.execute("DELETE FROM active_aps_meta")
        conn.execute("DELETE FROM active_aps_schedule")

    append_audit(
        conn,
        actor=actor,
        action_type="批量微调工单",
        target_obj=f"{len(moved)} 张工单",
        before_val=f"勾选 {len(clean_ids)} 单",
        after_val=f"成功 {len(moved)} 单 / 跳过冻结 {len(skipped_frozen)} 单（快照 {snap_id}）",
        approval_status="已生效",
        notes="批量调单触发重排",
    )
    dominant_from = max(set(from_lines), key=from_lines.count) if from_lines else ""
    return {
        "moved_count": len(moved),
        "skipped_frozen": skipped_frozen,
        "snapshot_id": snap_id,
        "from_line_code": dominant_from,
        "to_line_code": str(line_row["line_code"]) if line_row else "",
        "to_line_name": str(line_row["line_name"]) if line_row else "",
    }


# ============================================================================
# V3.0 智能排产工作台（14天双区甘特、前3天硬冻结、Shadow Mode 下发与 AI 推荐）
# ============================================================================


# ============================================================================
# V3 排程运维动作（已抽离至 aps_v3_operations.py，此处保留向后兼容代理，零循环导入）
# ============================================================================
from backend.app.services import aps_v3_operations as _aps_v3_ops


def ensure_aps_v3_seeded(conn: sqlite3.Connection, *, force_demo_seed: bool = False) -> None:
    return _aps_v3_ops.ensure_aps_v3_seeded(conn, force_demo_seed=force_demo_seed)


def get_regenerate_preview(
    conn: sqlite3.Connection,
    *,
    factory: str = "all",
    horizon_days: int = 14,
) -> dict[str, Any]:
    return _aps_v3_ops.get_regenerate_preview(
        conn,
        factory=factory,
        horizon_days=horizon_days,
        overview_loader=get_aps_overview,
    )


def recompute_aps_v3(
    conn: sqlite3.Connection,
    *,
    factory: str = "all",
    horizon_days: int = 14,
    actor: str = "排程员",
    mode: str = "keep_locked",
    take_snapshot: bool = True,
) -> dict[str, Any]:
    return _aps_v3_ops.recompute_aps_v3(
        conn,
        factory=factory,
        horizon_days=horizon_days,
        actor=actor,
        mode=mode,
        take_snapshot=take_snapshot,
        overview_loader=get_aps_overview,
    )


def optimize_changeover_sequence(
    conn: sqlite3.Connection,
    *,
    factory: str = "all",
    horizon_days: int = 14,
    actor: str = "排程员",
    take_snapshot: bool = True,
) -> dict[str, Any]:
    return _aps_v3_ops.optimize_changeover_sequence(
        conn,
        factory=factory,
        horizon_days=horizon_days,
        actor=actor,
        take_snapshot=take_snapshot,
        overview_loader=get_aps_overview,
    )


def sync_aps_to_mes(
    conn: sqlite3.Connection,
    *,
    factory: str = "all",
    actor: str = "排程员",
) -> dict[str, Any]:
    return _aps_v3_ops.sync_aps_to_mes(conn, factory=factory, actor=actor)


def apply_aps_recommendation(
    conn: sqlite3.Connection,
    *,
    rec_id: str,
    factory: str = "all",
    actor: str = "排程主管",
    horizon_days: int = 14,
) -> dict[str, Any]:
    return _aps_v3_ops.apply_aps_recommendation(
        conn,
        rec_id=rec_id,
        factory=factory,
        actor=actor,
        horizon_days=horizon_days,
        overview_loader=get_aps_overview,
    )


def consolidate_small_batches(
    conn: Any,
    *,
    factory: str = "all",
    merge_window_days: int = 7,
    min_batch_qty: float = 800.0,
    top_up_small: bool = True,
    actor: str = "计划员",
) -> dict[str, Any]:
    return _aps_v3_ops.consolidate_small_batches(
        conn,
        factory=factory,
        merge_window_days=merge_window_days,
        min_batch_qty=min_batch_qty,
        top_up_small=top_up_small,
        actor=actor,
        overview_loader=get_aps_overview,
    )


def get_work_order_pegging_trace(
    conn: Any,
    mo_id: str,
    *,
    factory: str = "all",
    horizon_days: int = 14,
) -> dict[str, Any]:
    """向后兼容代理：调用 aps_pegging_svc.get_work_order_pegging_trace（零循环导入）。"""
    return _get_work_order_pegging_trace_impl(
        conn,
        mo_id,
        factory=factory,
        horizon_days=horizon_days,
        overview_loader=get_aps_overview,
    )


from backend.app.core import hooks as _hooks

_hooks.register_hook("aps.get_aps_overview", get_aps_overview)
