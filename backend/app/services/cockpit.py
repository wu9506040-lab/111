"""管理层驾驶舱聚合服务：100% 由实时中台数据推导，零演示硬编码。"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from typing import Any

from backend.app.db.cache import cached_read
from backend.app.services import aps, execution, forecasting, sop


def get_cockpit_overview(
    conn: sqlite3.Connection,
    *,
    version: str | None = None,
    factory: str | None = None,
    mode: str = "adj",
    horizon_weeks: int = 12,
) -> dict[str, Any]:
    """返回驾驶舱 6 大核心 KPI、历史+多周期预测趋势、工厂/产线负荷热力图、动态 Top 风险与动态行动建议。"""
    fac = factory or "all"
    h = max(4, min(52, int(horizon_weeks)))
    return cached_read(
        conn,
        "cockpit_overview",
        (version or "", fac, mode, str(h)),
        lambda: _compute_cockpit_overview(conn, version=version, factory=fac, mode=mode, horizon_weeks=h),
    )


def _compute_cockpit_overview(
    conn: sqlite3.Connection,
    *,
    version: str | None = None,
    factory: str = "all",
    mode: str = "adj",
    horizon_weeks: int = 12,
) -> dict[str, Any]:
    fac = factory or "all"
    demand_ov = forecasting.get_demand_overview(conn, version=version, factory=fac, mode=mode)
    weekly_fc_base = forecasting.get_three_layer_weekly_rows(conn, version=version, factory=fac)
    weekly_fc = forecasting.extend_weekly_forecast_rows(conn, weekly_fc_base, horizon_weeks=horizon_weeks, factory=fac)
    sop_ov = sop.get_sop_overview(conn, version=version, factory=fac)
    aps_ov = aps.get_aps_overview(conn, factory=fac)
    exec_ov = execution.get_execution_overview(conn, factory=fac)
    mat_ov = sop.get_materials_and_kitting(conn, version=version, factory=fac)

    # 1) 历史实际销量（按周聚合，排除重复行）
    hist_sql = """
        SELECT h.week_start, SUM(CASE WHEN h.actual_qty IS NOT NULL AND h.actual_qty > 0 THEN h.actual_qty ELSE 0 END) AS qty
        FROM sales_history h
        JOIN skus s ON s.sku_id = h.sku_id
        WHERE h.is_duplicate = '否' AND (? = 'all' OR s.factory_code = ?)
        GROUP BY h.week_start
        ORDER BY h.week_start
    """
    hist_rows = conn.execute(hist_sql, (fac, fac)).fetchall()

    # 2) 未来预测按周聚合
    fc_by_wk: dict[str, dict[str, float]] = defaultdict(lambda: {"base": 0.0, "cur": 0.0})
    for r in weekly_fc:
        fc_by_wk[r["week_start"]]["base"] += float(r["baseline_qty"])
        fc_by_wk[r["week_start"]]["cur"] += float(r["current_qty"])

    # 3) 未来有效产能按周聚合
    cap_rows = conn.execute(
        """
        SELECT week_start, SUM(effective_cap) AS cap
        FROM line_weekly_calendar
        WHERE (? = 'all' OR factory_code = ?)
        GROUP BY week_start
        ORDER BY week_start
        """,
        (fac, fac),
    ).fetchall()
    cap_by_wk = {str(r["week_start"]): round(float(r["cap"] or 0.0), 1) for r in cap_rows}
    avg_wk_cap = round(sum(cap_by_wk.values()) / len(cap_by_wk), 1) if cap_by_wk else 0.0

    # 12 周固定口径：与 simulator._forecast_total 严格 1:1（生效版本逐周 current_qty 汇总，不受趋势图跨度影响）
    base_by_wk: dict[str, float] = defaultdict(float)
    cat_mix: dict[str, float] = defaultdict(float)
    for r in weekly_fc_base:
        base_by_wk[str(r["week_start"])] += float(r["current_qty"] or 0.0)
        cat_mix[str(r["category"] or "其他")] += float(r["current_qty"] or 0.0)
    forecast_12w_total = round(sum(base_by_wk.values()), 1)
    fc12_cap = sum(cap_by_wk.get(w, avg_wk_cap) for w in base_by_wk)
    forecast_load_pct = round((forecast_12w_total / fc12_cap) * 100.0, 1) if fc12_cap > 0 else 0.0
    wk_loads = [
        (w, base_by_wk[w] / cap_by_wk.get(w, avg_wk_cap) * 100.0)
        for w in base_by_wk
        if cap_by_wk.get(w, avg_wk_cap) > 0
    ]
    peak_pair = max(wk_loads, key=lambda p: p[1]) if wk_loads else ("", 0.0)
    raw_peak_week, raw_peak_pct = str(peak_pair[0]), float(peak_pair[1])
    peak_capacity = cap_by_wk.get(raw_peak_week, avg_wk_cap)
    peak_is_holiday = bool(raw_peak_week and avg_wk_cap > 0 and peak_capacity < avg_wk_cap * 0.5)
    regular_wk_loads = [
        pair
        for pair in wk_loads
        if cap_by_wk.get(pair[0], avg_wk_cap) >= avg_wk_cap * 0.5
    ]
    regular_peak_pair = max(regular_wk_loads, key=lambda p: p[1]) if regular_wk_loads else peak_pair
    forecast_load_peak_pct = round(float(regular_peak_pair[1] if peak_is_holiday else raw_peak_pct), 1)
    forecast_load_peak_week = str(regular_peak_pair[0] if peak_is_holiday else raw_peak_week)
    holiday_label = "春节周" if peak_is_holiday and raw_peak_week[5:7] == "02" else "节假日周"
    category_mix = [
        {
            "category": cat,
            "qty": round(qty, 1),
            "share_pct": round((qty / forecast_12w_total) * 100.0, 1) if forecast_12w_total > 0 else 0.0,
        }
        for cat, qty in sorted(cat_mix.items(), key=lambda kv: kv[1], reverse=True)
    ]

    trend: list[dict[str, Any]] = []
    for r in hist_rows:
        ws = str(r["week_start"])
        trend.append({
            "week": ws,
            "label": ws[5:],
            "phase": "history",
            "actual": round(float(r["qty"] or 0.0), 1),
            "baseline": None,
            "forecast": None,
            "capacity": None,
        })
    for ws in sorted(fc_by_wk.keys()):
        cur_val = round(fc_by_wk[ws]["base"] if mode == "base" else fc_by_wk[ws]["cur"], 1)
        trend.append({
            "week": ws,
            "label": ws[5:],
            "phase": "forecast",
            "actual": None,
            "baseline": round(fc_by_wk[ws]["base"], 1),
            "forecast": cur_val,
            "capacity": cap_by_wk.get(ws, avg_wk_cap),
        })

    # 4) 工厂负荷与产线 4 周热力图
    active_aps = aps_ov["active_plan"]
    fac_agg: dict[str, dict[str, float]] = defaultdict(lambda: {"sched": 0.0, "avail": 0.0})
    for ls in (active_aps.get("line_summary") or []):
        f = ls["factory_code"]
        fac_agg[f]["sched"] += ls["scheduled_hours"]
        fac_agg[f]["avail"] += ls["available_hours"]

    fac_names = {str(r["factory_code"]): str(r["factory_name"]) for r in conn.execute("SELECT factory_code, factory_name FROM factories").fetchall()}
    factory_loads = [
        {
            "factory_code": fc,
            "factory_name": fac_names.get(fc, fc),
            "scheduled_hours": round(v["sched"], 1),
            "available_hours": round(v["avail"], 1),
            "load_pct": round((v["sched"] / max(v["avail"], 1e-6)) * 100.0, 1),
        }
        for fc, v in sorted(fac_agg.items())
    ]

    next4_wks = sorted(fc_by_wk.keys())[:4]
    dem_line_wk: dict[tuple[str, str], float] = defaultdict(float)
    for r in weekly_fc:
        if r["week_start"] in next4_wks:
            dem_line_wk[(r["main_line"], r["week_start"])] += float(r["current_qty"])

    cap_line_wk: dict[tuple[str, str], float] = {}
    for r in conn.execute("SELECT line_code, week_start, effective_cap FROM line_weekly_calendar").fetchall():
        cap_line_wk[(str(r["line_code"]), str(r["week_start"]))] = float(r["effective_cap"] or 0.0)

    heatmap: list[dict[str, Any]] = []
    for ls in (active_aps.get("line_summary") or []):
        lc = ls["line_code"]
        cells = []
        for wk in next4_wks:
            d_val = dem_line_wk.get((lc, wk), 0.0)
            c_val = cap_line_wk.get((lc, wk), 1.0)
            pct = round((d_val / max(c_val, 1.0)) * 100.0, 1)
            cells.append({"week": wk, "label": wk[5:], "load_pct": pct})
        heatmap.append({
            "line_code": lc,
            "line_name": ls["line_name"],
            "factory_code": ls["factory_code"],
            "cells": cells,
        })

    # 5) 6 大核心 KPI
    kpi_raw = demand_ov.get("kpis") or {}
    wape_value = kpi_raw.get("baseline_wape") if mode == "base" else kpi_raw.get("adjusted_wape")
    # 含事件 WAPE 在「尚无已到期实绩可核验」时为空，经营总览回退到基线 WAPE，避免整页 500。
    if wape_value is None:
        wape_value = kpi_raw.get("baseline_wape")
    wape = float(wape_value) if wape_value is not None else None
    fg_list = mat_ov["finished_goods"]
    valid_cov = [x["coverage_days"] for x in fg_list if x["avg_wk_demand"] > 0]
    avg_cov_days = round(sum(valid_cov) / len(valid_cov), 1) if valid_cov else 0.0
    # 低水位口径与「通知抽屉」「库存与齐套」严格一致：按用户阈值 inventory_min_days + 有需求判定
    inv_min_days = 7.0
    rule_row = conn.execute("SELECT inventory_min_days FROM alert_rules WHERE id = 1").fetchone()
    if rule_row:
        inv_min_days = float(rule_row["inventory_min_days"] or 7.0)
    low_inv_list = [
        x
        for x in fg_list
        if float(x.get("avg_wk_demand") or 0.0) > 0
        and (999.0 if x.get("coverage_days") is None else float(x["coverage_days"])) < inv_min_days
    ]
    low_inv_skus = len(low_inv_list)
    shortage_mats = sum(1 for m in mat_ov["materials"] if m["status"] == "缺料")

    kpis = {
        # 12 周主口径：与排产页/模拟经营条完全一致，顶部卡 1 只用这一个数
        "forecast_12w_total": forecast_12w_total,
        "forecast_12w_weeks": len(base_by_wk),
        "backtest_accuracy_pct": round(100.0 - wape, 1) if wape is not None else 0.0,
        "backtest_wape_pct": wape if wape is not None else 0.0,
        "fva_pt": float(kpi_raw["fva"]) if kpi_raw.get("fva") is not None else 0.0,
        "plan_achieve_pct": exec_ov["kpis"]["plan_achieve_pct"],
        "aps_otd_pct": active_aps["otd_pct"],
        "aps_load_pct": active_aps["load_pct"],
        "week_load_pct": active_aps["load_pct"],
        "forecast_load_pct": forecast_load_pct,
        "forecast_load_peak_pct": forecast_load_peak_pct,
        "forecast_load_peak_week": forecast_load_peak_week,
        "forecast_load_peak_is_holiday": peak_is_holiday,
        "forecast_load_holiday_peak_pct": round(raw_peak_pct, 1) if peak_is_holiday else 0.0,
        "forecast_load_holiday_peak_week": raw_peak_week if peak_is_holiday else "",
        "forecast_load_holiday_label": holiday_label if peak_is_holiday else "",
        "aps_scheduled_hours": active_aps["scheduled_hours"],
        "aps_available_hours": active_aps["available_hours"],
        "aps_total_jobs": int(active_aps.get("total_jobs") or 0),
        "aps_on_time_jobs": int(active_aps.get("on_time_jobs") or 0),
        "aps_version": str(active_aps.get("plan_id") or ""),
        "aps_late_jobs": int(active_aps.get("late_jobs") or 0),
        "inventory_coverage_days": avg_cov_days,
        "low_inventory_skus": low_inv_skus,
        "shortage_materials": shortage_mats,
        "shortage_work_orders": active_aps["shortage_jobs"],
    }

    # 6) 100% 动态提炼 Top 风险与今日行动建议（零硬编码演示文案）
    pending_reviews = int(conn.execute("SELECT COUNT(*) c FROM review_todos WHERE status='待审核'").fetchone()["c"])
    pending_urgent = conn.execute(
        "SELECT insert_id, sku_id, sku_name, qty FROM urgent_orders WHERE status != '已处理' ORDER BY insert_id LIMIT 1"
    ).fetchone()
    focus_m = sop_ov["focus_month"]
    focus_gap = sop_ov["kpis"]["focus_gap"]
    bn_line = sop_ov["kpis"]["bottleneck_line"]
    bn_load = sop_ov["kpis"]["bottleneck_load_pct"]
    low_cats = sorted({str(x["category"]) for x in low_inv_list if x.get("category")})[:2]
    top_cause = exec_ov["causes"][0] if exec_ov["causes"] else None

    risks = [
        {
            "title": (
                f"{focus_m} 供需缺口 {abs(focus_gap):,.0f} 件，{bn_line}负荷 {bn_load}%"
                if focus_gap < 0
                else f"{focus_m} 整体产能平衡（富余 +{focus_gap:,.0f} 件）"
            ),
            "detail": f"当前策略：{sop_ov['selected_scene']}，可前往产销协同对比扩能与外协方案",
            "level": "高" if focus_gap < 0 or bn_load >= 100 else "低",
            "route": "/sop",
        },
        {
            "title": f"本周生产排程：准时率 {active_aps['otd_pct']}%，缺料待排 {active_aps['shortage_jobs']} 单",
            "detail": f"已排 {active_aps['scheduled_hours']}h / 可用 {active_aps['available_hours']}h，换线 {active_aps['setup_hours']}h",
            "level": "高" if (active_aps["overflow_jobs"] > 0 or active_aps["shortage_jobs"] > 0) else "中",
            "route": "/aps",
        },
        {
            "title": f"待人工拍板异常 {pending_reviews} 项（含销售事件 {demand_ov['kpis']['pending_events']} 条待确认）",
            "detail": "未确认事件不计入生效预测，需在需求预测页集中审阅确认",
            "level": "高" if pending_reviews >= 3 else ("中" if pending_reviews > 0 else "低"),
            "route": "/demand",
        },
        {
            "title": f"近期报工损失工时 {exec_ov['kpis']['lost_hours_total']}h，计划达成率 {exec_ov['kpis']['plan_achieve_pct']}%",
            "detail": (
                f"主要损失来自「{top_cause['category']}」（{top_cause['lost_hours']}h），已回流校准排产参数"
                if top_cause
                else "当前产线执行偏差在可控范围内"
            ),
            "level": "中" if exec_ov["kpis"]["plan_achieve_pct"] < 96 else "低",
            "route": "/aps",
        },
        {
            "title": f"{low_inv_skus} 款成品覆盖低于 {inv_min_days:.0f} 天，{shortage_mats} 种原料存在缺料风险",
            "detail": f"优先核查{'、'.join(low_cats) if low_cats else '低库存品类'}补产计划及物料到货期",
            "level": "中" if (low_inv_skus > 0 or shortage_mats > 0) else "低",
            "route": "/sop",
        },
    ]

    rec_scene = next((s for s in sop_ov["scenarios"] if s["is_recommended"]), None)
    mps_preview = sop.preview_mps_work_orders(conn, version=version, factory=fac, horizon_weeks=1)

    today_actions: list[dict[str, str]] = []
    if focus_gap < 0 and rec_scene:
        today_actions.append({
            "title": f"评估 {focus_m}「{rec_scene['scenario_name']}」以缓解 {bn_line} 瓶颈（缺口 {abs(focus_gap):,.0f} 件）",
            "action_label": "对比扩能方案",
            "route": "/sop",
        })
    if mps_preview["total_suggested_orders"] > 0:
        today_actions.append({
            "title": f"核对并下发本周 {mps_preview['total_suggested_orders']} 张建议补产工单（合计 {mps_preview['total_suggested_qty']:,.0f} 件）",
            "action_label": "核对补产工单",
            "route": "/sop",
        })
    if pending_reviews > 0:
        today_actions.append({
            "title": f"处理 {pending_reviews} 条异常消息，确认后自动联动预测并沉淀规则",
            "action_label": "去确认异常",
            "route": "/demand",
        })
    if pending_urgent:
        today_actions.append({
            "title": f"评估待处理急单（{pending_urgent['sku_name']} {float(pending_urgent['qty']):,.0f} 件）插单方案",
            "action_label": "查看排产插单",
            "route": "/aps",
        })
    elif top_cause:
        today_actions.append({
            "title": f"将「{top_cause['category']}」实测损失 {top_cause['lost_hours']}h 归因回流排产参数并重排",
            "action_label": "查看排产影响",
            "route": "/aps",
        })

    # 产线负荷分布（本周），按负荷从高到低，供总览页右栏直接点进排产页
    line_loads = sorted(
        [
            {
                "line_code": ls["line_code"],
                "line_name": ls["line_name"],
                "factory_code": ls["factory_code"],
                "load_pct": ls["load_pct"],
                "scheduled_hours": ls["scheduled_hours"],
                "available_hours": ls["available_hours"],
                "shortage_count": int(ls.get("shortage_count") or 0),
            }
            for ls in (active_aps.get("line_summary") or [])
        ],
        key=lambda x: x["load_pct"],
        reverse=True,
    )

    # 严重度排序（稳定排序，同级保持原顺序），保证总览页 Top3 先暴露真正高风险项
    level_rank = {"高": 0, "中": 1, "低": 2}
    risks = sorted(risks, key=lambda r: level_rank.get(str(r.get("level")), 3))

    return {
        "version": demand_ov["version"],
        "aps_version": str(active_aps.get("plan_id") or ""),
        "mode": mode,
        "factory": fac,
        "kpis": kpis,
        "trend": trend,
        "category_mix": category_mix,
        "line_loads": line_loads,
        "factory_loads": factory_loads,
        "heatmap_weeks": [w[5:] for w in next4_wks],
        "heatmap": heatmap,
        "risks": risks,
        "today_actions": today_actions[:4],
    }
