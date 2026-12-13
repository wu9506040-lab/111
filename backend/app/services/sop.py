"""S&OP 产销协同引擎：有效产能计算、月度/品类供需缺口、场景试算、BOM 展开与按交期齐套判定。"""

from __future__ import annotations

import math
import sqlite3
import uuid
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from backend.app.db.connection import append_audit, now_iso
from backend.app.services import aps
from backend.app.services import forecasting


def _build_inventory_products(conn: sqlite3.Connection, factory: str | None = None) -> list[dict[str, Any]]:
    """成品库存看板：安全库存、近期预测、当前排产、最短剩余保质期与处置建议。"""
    rows = conn.execute(
        """
        SELECT f.sku_id, COALESCE(NULLIF(f.sku_name, ''), s.sku_name, f.sku_id) AS sku_name,
               f.on_hand, f.in_transit, f.safety_stock, f.avg_wk_demand, f.coverage_weeks,
               COALESCE(f.min_shelf_life_days, 90) AS min_shelf_life_days,
               COALESCE(s.unit, '件') AS unit, COALESCE(s.factory_code, '') AS factory_code,
               COALESCE(s.category, '') AS category
        FROM finished_goods_inventory f
        LEFT JOIN skus s ON s.sku_id = f.sku_id
        WHERE (? = 'all' OR s.factory_code = ?)
        ORDER BY (f.on_hand - f.safety_stock) ASC, f.coverage_weeks ASC
        """,
        (factory or "all", factory or "all"),
    ).fetchall()

    # 当前排产量严格取「唯一生效排程表」中真正排上的工单（缺料待排/排不下不计入），并按工厂过滤
    scheduled: dict[str, float] = {}
    sched_rows = conn.execute(
        """
        SELECT sku_id, SUM(plan_qty) AS qty
        FROM active_aps_schedule
        WHERE status = '已排产' AND (? = 'all' OR factory_code = ?)
        GROUP BY sku_id
        """,
        (factory or "all", factory or "all"),
    ).fetchall()
    for r in sched_rows:
        scheduled[str(r["sku_id"])] = float(r["qty"] or 0.0)
    if not scheduled:
        # 兼容尚未发布生效排程的数据库：以已下达且不缺料的工单计划量兜底，避免全表显示 0
        for r in conn.execute(
            """
            SELECT sku_id, SUM(plan_qty) AS qty
            FROM work_orders
            WHERE kitting_status != '缺料' AND (? = 'all' OR factory_code = ?)
            GROUP BY sku_id
            """,
            (factory or "all", factory or "all"),
        ).fetchall():
            scheduled[str(r["sku_id"])] = float(r["qty"] or 0.0)

    out: list[dict[str, Any]] = []
    for r in rows:
        on_hand = float(r["on_hand"] or 0.0)
        safety = float(r["safety_stock"] or 0.0)
        shelf = int(r["min_shelf_life_days"] or 90)
        avg_wk = float(r["avg_wk_demand"] or 0.0)
        cov_wk = float(r["coverage_weeks"] or 0.0)
        if on_hand < safety:
            alert_type = "shortage"
            status_text = "低于安全库存"
            suggestion = f"缺口 {safety - on_hand:,.0f}，建议补排或紧急采购"
        elif shelf <= 30:
            alert_type = "expiry"
            status_text = "临期风险"
            suggestion = f"剩余保质期 {shelf} 天，建议优先出货或促销"
        else:
            alert_type = "ok"
            status_text = "正常"
            suggestion = "水位正常，按计划生产"
        out.append(
            {
                "sku_id": str(r["sku_id"]),
                "sku_name": str(r["sku_name"]),
                "category": str(r["category"]),
                "factory_code": str(r["factory_code"]),
                "unit": str(r["unit"]),
                "stock_qty": round(on_hand, 1),
                "in_transit": round(float(r["in_transit"] or 0.0), 1),
                "safety_stock": round(safety, 1),
                "forecast_qty": round(avg_wk * 4.0, 1),
                "scheduled_qty": round(scheduled.get(str(r["sku_id"]), 0.0), 1),
                "coverage_weeks": round(cov_wk, 1),
                "coverage_days": round(cov_wk * 7.0, 1),
                "min_shelf_life_days": shelf,
                "alert_type": alert_type,
                "status_text": status_text,
                "suggestion": suggestion,
            }
        )
    return out


def get_sop_overview(
    conn: sqlite3.Connection,
    *,
    version: str | None = None,
    factory: str | None = None,
    focus_month: str | None = None,
) -> dict[str, Any]:
    """实时聚合三层预测需求 vs 产线日历有效产能，动态识别峰值月与瓶颈产线并计算 S0-S3 场景。"""
    weekly_demand = forecasting.get_three_layer_weekly_rows(conn, version=version, factory=factory)

    dem_mc: dict[tuple[str, str], float] = defaultdict(float)
    dem_m: dict[str, float] = defaultdict(float)
    for row in weekly_demand:
        m = row["month_key"]
        c = row["category"]
        q = float(row["current_qty"])
        dem_mc[(m, c)] += q
        dem_m[m] += q

    cap_sql = """
        SELECT c.month_key, c.factory_code, c.line_code, c.line_name, l.category, l.net_rate,
               SUM(c.available_hours) AS avail_h,
               SUM(c.theoretical_cap) AS theo_cap,
               SUM(c.effective_cap) AS eff_cap
        FROM line_weekly_calendar c
        JOIN production_lines l ON l.line_code = c.line_code
        WHERE (? = 'all' OR c.factory_code = ?)
        GROUP BY c.month_key, c.factory_code, c.line_code, c.line_name, l.category, l.net_rate
        ORDER BY c.month_key, c.line_code
    """
    cap_rows = conn.execute(cap_sql, (factory or "all", factory or "all")).fetchall()
    cap_mc: dict[tuple[str, str], dict[str, Any]] = {}
    cap_m: dict[str, float] = defaultdict(float)
    for r in cap_rows:
        m = str(r["month_key"])
        cat = str(r["category"])
        eff = round(float(r["eff_cap"] or 0.0), 1)
        cap_mc[(m, cat)] = {
            "line_code": str(r["line_code"]),
            "line_name": str(r["line_name"]),
            "factory_code": str(r["factory_code"]),
            "net_rate": float(r["net_rate"] or 65.0),
            "avail_hours": round(float(r["avail_h"] or 0.0), 1),
            "effective_cap": eff,
        }
        cap_m[m] += eff

    months = sorted(set(dem_m.keys()) | set(cap_m.keys()))
    monthly_balance: list[dict[str, Any]] = []
    for m in months:
        d = round(dem_m.get(m, 0.0), 1)
        c = round(cap_m.get(m, 0.0), 1)
        gap = round(c - d, 1)
        gap_rate = round((gap / d) * 100.0, 1) if d > 0 else 0.0
        if gap >= 0:
            st, note = "产能充足", f"{m} 产能整体富余 {gap:+,.0f} 件，可作为提前备货或检修窗口"
        elif gap_rate >= -5.0:
            st, note = "轻微缺口", f"{m} 缺口仅 {abs(gap_rate):.1f}%，班后小幅加班即可消化"
        else:
            st, note = "缺口需处置", f"{m} 为需求高峰月（缺口 {abs(gap):,.0f} 件），需提前锁料并启动加班/外协方案"
        monthly_balance.append({
            "month": m,
            "demand_qty": d,
            "capacity_qty": c,
            "gap_qty": gap,
            "gap_rate_pct": gap_rate,
            "status": st,
            "note": note,
        })

    # 若未传或月份不存在，自动聚焦缺口最大的峰值月
    if not focus_month or focus_month not in months:
        peak = min(monthly_balance, key=lambda x: x["gap_qty"]) if monthly_balance else None
        resolved_focus = peak["month"] if peak else (months[0] if months else "")
    else:
        resolved_focus = focus_month

    cats = sorted({k[1] for k in dem_mc.keys()} | {k[1] for k in cap_mc.keys()})
    category_gaps: list[dict[str, Any]] = []
    rccp_focus: list[dict[str, Any]] = []
    for m in months:
        for cat in cats:
            d = round(dem_mc.get((m, cat), 0.0), 1)
            cinfo = cap_mc.get((m, cat), {"line_code": "—", "line_name": "—", "factory_code": "", "net_rate": 65.0, "avail_hours": 0.0, "effective_cap": 0.0})
            c = cinfo["effective_cap"]
            gap = round(c - d, 1)
            gap_rate = round((gap / d) * 100.0, 1) if d > 0 else 0.0
            util = round((d / c) * 100.0, 1) if c > 0 else 0.0
            if gap >= 0:
                st, action = "富余", "产能富余，可承接提前备货或预防保养"
            elif gap_rate >= -5.0:
                st, action = "轻微缺口", "班后小幅加班即可覆盖"
            else:
                st, action = "缺口需处置", "加班扩能 / 外协包装 / 提前备货"
            item = {
                "month": m,
                "category": cat,
                "line_code": cinfo["line_code"],
                "line_name": cinfo["line_name"],
                "net_rate": cinfo["net_rate"],
                "demand_qty": d,
                "capacity_qty": c,
                "gap_qty": gap,
                "gap_rate_pct": gap_rate,
                "load_pct": util,
                "status": st,
                "advice": action,
            }
            category_gaps.append(item)
            if m == resolved_focus:
                rccp_focus.append(item)

    rccp_focus.sort(key=lambda x: -x["load_pct"])
    bottleneck = rccp_focus[0] if rccp_focus else None

    # 动态推导 S0-S3 场景指标（完全由当前聚焦月需求、瓶颈线节拍、缺口量与下月富余产能真实计算）
    focus_dem = round(dem_m.get(resolved_focus, 0.0), 1)
    focus_cap = round(cap_m.get(resolved_focus, 0.0), 1)
    raw_gap_abs = max(0.0, round(focus_dem - focus_cap, 1))
    bn_code = bottleneck["line_code"] if bottleneck else "瓶颈线"
    bn_name = bottleneck["line_name"] if bottleneck else "核心瓶颈线"
    bn_net = float(bottleneck["net_rate"]) if bottleneck else 65.0

    # 找到聚焦月之后的下一个月评估延交可行性
    f_idx = months.index(resolved_focus) if resolved_focus in months else -1
    next_m = months[f_idx + 1] if (0 <= f_idx < len(months) - 1) else None
    next_m_gap = round(cap_m.get(next_m, 0.0) - dem_m.get(next_m, 0.0), 1) if next_m else 0.0

    cost_params = aps.load_planning_cost_params(conn)
    ot_rate = float(cost_params["overtime_cost_per_hour"])
    sub_rate = float(cost_params["subcontract_cost_per_unit"])
    delay_rate = float(cost_params["delay_cost_per_unit"])
    # 按企业可配置加班口径估算单月瓶颈线最大可扩加班小时（不再拍脑袋固定 120h）
    bn_wkdays = 6
    if bottleneck and bottleneck.get("line_code") and bottleneck["line_code"] != "—":
        lrow = conn.execute("SELECT workdays_per_wk FROM production_lines WHERE line_code = ?", (bottleneck["line_code"],)).fetchone()
        if lrow:
            bn_wkdays = int(lrow["workdays_per_wk"] or 6)
    wknd_days = max(0, 7 - bn_wkdays)
    monthly_ot_cap = round(
        4.0 * (
            bn_wkdays * float(cost_params["daily_ot_cap_h"])
            + (wknd_days * float(cost_params["weekend_ot_cap_h"]) if cost_params["allow_weekend_ot"] else 0.0)
        ),
        1,
    )
    ot_hours = min(max(monthly_ot_cap, 16.0), round(raw_gap_abs / max(bn_net, 1.0), 1)) if raw_gap_abs > 0 else min(monthly_ot_cap, 40.0)
    ot_gain = round(ot_hours * bn_net, 1)
    ot_cost_wan = round((ot_hours * ot_rate) / 10000.0, 1)

    sub_qty = round(min(raw_gap_abs, max(2000.0, raw_gap_abs * 0.75)), 0) if raw_gap_abs > 0 else 2000.0
    sub_cost_wan = round((sub_qty * sub_rate) / 10000.0, 1)

    shift_qty = round(min(raw_gap_abs, 6000.0), 0) if raw_gap_abs > 0 else 2000.0
    shift_cost_wan = round((shift_qty * delay_rate) / 10000.0, 1)
    shift_feasible = next_m is not None and next_m_gap >= shift_qty

    # 基于历史 MES 报工实测按期达成率校准 OTD 锚点，而非写死 62 + 36.5*cov
    rep_stats = conn.execute(
        "SELECT COUNT(*) AS total, SUM(CASE WHEN on_time_flag = '是' THEN 1 ELSE 0 END) AS ok_n FROM work_order_reports"
    ).fetchone()
    if rep_stats and int(rep_stats["total"] or 0) > 0:
        hist_otd_anchor = round(max(75.0, min(99.0, (int(rep_stats["ok_n"] or 0) / int(rep_stats["total"])) * 100.0)), 1)
        otd_basis = f"基于历史 {int(rep_stats['total'])} 张 MES 报工实测按期率（{hist_otd_anchor}%）按产能覆盖率折算"
    else:
        hist_otd_anchor = 95.0
        otd_basis = "无历史 MES 报工，暂以默认基准 95% 按产能覆盖率折算"

    def _est_otd(dem_v: float, cap_v: float, shift_penalty: float = 0.0) -> float:
        if dem_v <= 0:
            return hist_otd_anchor
        cov = min(1.0, max(0.0, cap_v / dem_v))
        # 当产能完全覆盖需求时趋近历史实测按期率；存在缺口时按缺口比例线性折损
        return round(max(40.0, min(99.0, hist_otd_anchor * cov - shift_penalty)), 1)

    cfg = conn.execute("SELECT active_sop_scene FROM enterprise_config WHERE id = 1").fetchone()
    selected_scene = str(cfg["active_sop_scene"]) if cfg else "S1 加班扩能"

    s0_otd = _est_otd(focus_dem, focus_cap)
    s1_otd = _est_otd(focus_dem, focus_cap + ot_gain)
    s2_otd = _est_otd(focus_dem, focus_cap + sub_qty)
    s3_otd = _est_otd(max(1.0, focus_dem - shift_qty), focus_cap, shift_penalty=8.0 if not shift_feasible else 2.5)

    raw_scenarios = [
        (
            "S0 基准",
            "按当前班次与有效产能，不做干预",
            focus_dem,
            focus_cap,
            "基准",
            f"{resolved_focus} 缺口 {focus_cap - focus_dem:+,.0f} 件，{bn_name}（负荷 {bottleneck['load_pct'] if bottleneck else 0}%）为核心瓶颈",
            0.0,
            s0_otd,
        ),
        (
            "S1 加班扩能",
            f"{bn_name} 班后与周末加班，月增 {ot_hours:.0f}h",
            focus_dem,
            round(focus_cap + ot_gain, 1),
            f"{bn_code} 月增 {ot_hours:.0f}h（+{ot_gain:,.0f} 件）",
            "单位扩能成本最低、质量与交期可控，综合性价比最高",
            ot_cost_wan,
            s1_otd,
        ),
        (
            "S2 外协装盒",
            f"瓶颈工序外协分流，月外协 {sub_qty:,.0f} 件",
            focus_dem,
            round(focus_cap + sub_qty, 1),
            f"外协 {sub_qty:,.0f} 件（仅后道/瓶颈工序）",
            "缺口消化幅度大、OTD 最高，但外协单件成本偏高且需质量检验",
            sub_cost_wan,
            s2_otd,
        ),
        (
            "S3 需求延交",
            f"协商将 {resolved_focus} 部分订单（{shift_qty:,.0f} 件）延至 {next_m or '下月'}",
            max(0.0, round(focus_dem - shift_qty, 1)),
            focus_cap,
            f"{resolved_focus} -{shift_qty:,.0f} 件 → {next_m or '下月'}",
            (
                f"{next_m} 富余产能足够承接，可低成本平滑高峰"
                if shift_feasible
                else (
                    f"{next_m or '下月'} 自身已有缺口 {abs(next_m_gap):,.0f} 件，延交将加剧次月爆载，不建议"
                    if next_m_gap < 0
                    else f"{next_m or '下月'} 仅富余 {next_m_gap:,.0f} 件（不足承接 {shift_qty:,.0f} 件），延交将引发次月爆载，不建议"
                )
            ),
            shift_cost_wan,
            s3_otd,
        ),
    ]
    rec_name = "S0 基准" if raw_gap_abs <= 0 else "S1 加班扩能"
    scenarios: list[dict[str, Any]] = []
    for name, desc, d, c, chg, concl, cost, otd in raw_scenarios:
        g = round(c - d, 1)
        gr = round((g / d) * 100.0, 1) if d > 0 else 0.0
        scenarios.append({
            "scenario_name": name,
            "description": desc,
            "demand_qty": d,
            "capacity_qty": c,
            "gap_qty": g,
            "gap_rate_pct": gr,
            "key_change": chg,
            "conclusion": concl,
            "extra_cost_wan": cost,
            "est_otd_pct": otd,
            "is_recommended": name == rec_name,
            "is_selected": name == selected_scene,
        })

    advices = [dict(r) for r in conn.execute("SELECT * FROM sop_advices ORDER BY advice_id").fetchall()]
    focus_bal = next((x for x in monthly_balance if x["month"] == resolved_focus), None)

    return {
        "focus_month": resolved_focus,
        "available_months": months,
        "selected_scene": selected_scene,
        "kpis": {
            "focus_demand": focus_bal["demand_qty"] if focus_bal else 0.0,
            "focus_capacity": focus_bal["capacity_qty"] if focus_bal else 0.0,
            "focus_gap": focus_bal["gap_qty"] if focus_bal else 0.0,
            "bottleneck_line": bottleneck["line_name"] if bottleneck else "—",
            "bottleneck_load_pct": bottleneck["load_pct"] if bottleneck else 0.0,
        },
        "monthly_balance": monthly_balance,
        "category_gaps": category_gaps,
        "rccp_focus": rccp_focus,
        "scenarios": scenarios,
        "advices": advices,
        "cost_params": cost_params,
        "sandbox_params": {
            "bn_net_rate": round(float(bn_net), 2),
            "monthly_ot_cap_h": monthly_ot_cap,
            "hist_otd_anchor": hist_otd_anchor,
            "next_month": next_m or "",
            "next_month_gap": round(float(next_m_gap), 1),
        },
        "otd_calibration_basis": otd_basis,
        "products": _build_inventory_products(conn, factory),
    }


def _explode_bom_recursive(
    bom_by_parent: dict[str, list[dict[str, Any]]],
    parent_code: str,
    qty: float,
    *,
    max_depth: int = 10,
    _visited: set[str] | None = None,
) -> list[dict[str, Any]]:
    """多级 BOM 递归展开（支持 成品 -> 半成品 -> 原料/包材，带环路检测、负用量过滤与最大深度保护）。"""
    if qty <= 0 or max_depth <= 0:
        return []
    visited = set(_visited or ())
    if parent_code in visited:
        return []
    visited.add(parent_code)
    leaves: list[dict[str, Any]] = []
    for edge in bom_by_parent.get(parent_code, []):
        usage = float(edge.get("usage_per_unit") or 0.0)
        if usage <= 0:
            continue
        mid = str(edge["material_id"])
        if mid in visited:
            # 检测到 BOM 循环引用，安全截断防止死循环
            continue
        scrap = max(0.0, min(0.5, float(edge.get("scrap_rate") or 0.0)))
        child_qty = qty * usage * (1.0 + scrap)
        child_type = str(edge.get("child_type") or "raw")
        sub_edges = bom_by_parent.get(mid, [])
        if (child_type == "semi_finished" or sub_edges) and max_depth > 1:
            leaves.extend(
                _explode_bom_recursive(
                    bom_by_parent, mid, child_qty, max_depth=max_depth - 1, _visited=visited
                )
            )
        else:
            leaves.append({
                "material_id": mid,
                "material_name": str(edge.get("material_name") or mid),
                "unit": str(edge.get("unit") or ""),
                "req_qty": child_qty,
                "level": 11 - max_depth,
            })
    return leaves


def detect_bom_cycles(bom_by_parent: dict[str, list[dict[str, Any]]]) -> list[list[str]]:
    """DFS 环检测：返回所有 BOM 循环引用路径（如 ['SEMI-A', 'SEMI-B', 'SEMI-A']），防止脏数据入库崩溃。"""
    cycles: list[list[str]] = []
    global_visited: set[str] = set()

    def _dfs(node: str, stack: list[str], in_stack: set[str]) -> None:
        global_visited.add(node)
        in_stack.add(node)
        stack.append(node)
        for edge in bom_by_parent.get(node, []):
            nxt = str(edge["material_id"])
            if nxt in in_stack:
                idx = stack.index(nxt)
                cycles.append(stack[idx:] + [nxt])
            elif nxt not in global_visited and nxt in bom_by_parent:
                _dfs(nxt, stack, in_stack)
        stack.pop()
        in_stack.remove(node)

    for root in list(bom_by_parent.keys()):
        if root not in global_visited:
            _dfs(root, [], set())
    return cycles


def _load_bom_graph(conn: sqlite3.Connection) -> dict[str, list[dict[str, Any]]]:
    rows = conn.execute("SELECT * FROM bom_items ORDER BY sku_id, material_id").fetchall()
    by_parent: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for b in rows:
        d = dict(b)
        parent = str(d.get("parent_code") or "").strip() or str(d["sku_id"])
        by_parent[parent].append(d)
    return by_parent


def get_materials_and_kitting(
    conn: sqlite3.Connection,
    *,
    version: str | None = None,
    factory: str | None = None,
) -> dict[str, Any]:
    """多级 BOM 递归展开 + 齐套分配 + 成品 FEFO 保质期临期预警。"""
    weekly_demand = forecasting.get_three_layer_weekly_rows(conn, version=version, factory=factory)
    dem_ms: dict[tuple[str, str], float] = defaultdict(float)
    for row in weekly_demand:
        dem_ms[(row["month_key"], row["sku_id"])] += float(row["current_qty"])

    bom_by_parent = _load_bom_graph(conn)

    # 月度物料毛需求（多级 BOM 递归展开）
    mat_month_req: dict[tuple[str, str], float] = defaultdict(float)
    for (m, sid), qty in dem_ms.items():
        for leaf in _explode_bom_recursive(bom_by_parent, sid, qty):
            mat_month_req[(m, leaf["material_id"])] += leaf["req_qty"]

    # 按工单交期先后执行真实齐套分配：
    # 1) 保留安全库存底线（常规仅分配 max(0, on_hand - safety_stock)）；
    # 2) 在途仅当 eta_date <= due_date 时可用；
    # 3) BOM 物料在库存表缺失时严格判缺料（严禁 continue 当齐套）；
    # 4) 记录分时实际缺口 allocated_shortage 供 pw_gap 真实汇总。
    inv_rows = conn.execute("SELECT * FROM material_inventory ORDER BY material_id").fetchall()
    inv_state: dict[str, dict[str, Any]] = {}
    for r in inv_rows:
        mid = str(r["material_id"])
        oh = float(r["on_hand"] or 0.0)
        ss = float(r["safety_stock"] or 0.0)
        inv_state[mid] = {
            "material_id": mid,
            "material_name": str(r["material_name"]),
            "material_type": str(r["material_type"]),
            "unit": str(r["unit"]),
            "on_hand": oh,
            "safety_stock": ss,
            "in_transit": float(r["in_transit"] or 0.0),
            "eta_date": str(r["eta_date"] or ""),
            "lead_time_days": int(r["lead_time_days"] or 7),
            "supplier": str(r["supplier"]),
            "min_shelf_life_days": int(r["min_shelf_life_days"] or 90),
            "seed_plan_demand": float(r["plan_week_demand"] or 0.0),
            "rem_on_hand": max(0.0, oh - ss),
            "alloc_on_hand": oh,
            "bom_demand": 0.0,
            "safety_buffer": min(oh, ss),
            "rem_in_transit": float(r["in_transit"] or 0.0),
            "plan_week_demand": 0.0,
            "allocated_shortage": 0.0,
            "safety_stock_touched": False,
            "affected_mos": set(),
        }

    prio_rank = {"急": 0, "高": 1, "中": 2, "低": 3}
    wo_rows = conn.execute(
        "SELECT * FROM work_orders WHERE (? = 'all' OR factory_code = ?) ORDER BY due_date, mo_id",
        (factory or "all", factory or "all"),
    ).fetchall()
    wo_sorted = sorted(wo_rows, key=lambda r: (str(r["due_date"]), prio_rank.get(str(r["priority"]), 2), str(r["mo_id"])))

    work_order_kitting: list[dict[str, Any]] = []
    missing_ledger_materials: dict[str, dict[str, Any]] = {}
    for wo in wo_sorted:
        sid = str(wo["sku_id"])
        qty = float(wo["plan_qty"] or 0.0)
        due = str(wo["due_date"])
        shortages: list[str] = []
        total_req = 0.0
        total_gap = 0.0
        max_ratio = 0.0

        for leaf in _explode_bom_recursive(bom_by_parent, sid, qty):
            mid = leaf["material_id"]
            req = round(float(leaf["req_qty"]), 2)
            total_req += req
            st = inv_state.get(mid)
            if not st:
                # 缺失库存台账绝不静默当齐套，严格按 100% 缺料拦截并暴露缺口
                max_ratio = 1.0
                total_gap += req
                shortages.append(f"{leaf['material_name']}({mid}) 缺少库存台账，缺 {req:.0f}{leaf['unit']}")
                ml = missing_ledger_materials.setdefault(
                    mid,
                    {
                        "material_id": mid,
                        "material_name": str(leaf["material_name"]),
                        "unit": str(leaf["unit"]),
                        "plan_week_demand": 0.0,
                        "affected_mos": set(),
                    },
                )
                ml["plan_week_demand"] += req
                ml["affected_mos"].add(str(wo["mo_id"]))
                continue
            st["plan_week_demand"] += req
            st["bom_demand"] += req
            # 当前排产需求对应的受影响工单：按交期先后用现货 on_hand 真实冲抵（不预扣安全库存，安全库存只用于状态判定）
            take_alloc = min(st["alloc_on_hand"], req)
            st["alloc_on_hand"] -= take_alloc
            if req - take_alloc > 1e-6:
                st["affected_mos"].add(str(wo["mo_id"]))
            # 齐套判定仍保留安全库存红线（不动用安全库存）
            take_oh = min(st["rem_on_hand"], req)
            st["rem_on_hand"] -= take_oh
            rem = req - take_oh
            # 若在途到货日 <= 交期，可继续使用在途
            if rem > 0 and st["rem_in_transit"] > 0 and st["eta_date"] and st["eta_date"] <= due:
                take_tr = min(st["rem_in_transit"], rem)
                st["rem_in_transit"] -= take_tr
                rem -= take_tr
            if rem > 1e-6:
                st["allocated_shortage"] += rem
                st["affected_mos"].add(str(wo["mo_id"]))
                if st["safety_buffer"] > 0:
                    st["safety_stock_touched"] = True
                ratio = rem / max(req, 1e-6)
                max_ratio = max(max_ratio, ratio)
                total_gap += rem
                eta_hint = f"（在途 {st['eta_date']} 到货）" if st["eta_date"] else ""
                ss_hint = "（不动用安全库存红线）" if st["safety_stock"] > 0 else ""
                shortages.append(f"{st['material_name']} 缺 {rem:.0f}{st['unit']}{eta_hint}{ss_hint}")

        computed_status = "缺料" if max_ratio > 0.20 else ("部分齐套" if total_gap > 0 else "齐套")
        work_order_kitting.append({
            "mo_id": str(wo["mo_id"]),
            "sku_id": sid,
            "sku_name": str(wo["sku_name"]),
            "line_code": str(wo["line_code"]),
            "due_date": due,
            "plan_qty": qty,
            "kitting_status": str(wo["kitting_status"]),
            "computed_kitting_status": computed_status,
            "max_gap_ratio_pct": round(max_ratio * 100.0, 1),
            "shortage_detail": "；".join(shortages) if shortages else str(wo["shortage_detail"] or "—"),
        })

    # 动态聚焦峰值需求月（替代写死 2027-01）
    month_totals: dict[str, float] = defaultdict(float)
    for (m_k, _), req_v in mat_month_req.items():
        month_totals[m_k] += req_v
    peak_month = max(month_totals.items(), key=lambda x: x[1])[0] if month_totals else ""

    materials_summary: list[dict[str, Any]] = []
    for mid, st in inv_state.items():
        # 排产需求以 ERP 计划周需求快照为准（与 /aps 工单口径同源）；缺失时退回 BOM 展开值
        pw_dem = round(st["seed_plan_demand"] if st["seed_plan_demand"] > 0 else st["bom_demand"], 1)
        # 硬缺口严格 = max(0, 排产需求 - 现货)，绝不把「未扣 on_hand 的需求」直接当缺口，也不预扣安全库存
        pw_gap = round(max(0.0, pw_dem - st["on_hand"]), 1)
        usable_total = max(0.0, st["on_hand"] - st["safety_stock"]) + st["in_transit"]
        jan_dem = round(mat_month_req.get((peak_month, mid), 0.0), 1) if peak_month else 0.0
        jan_gap = max(0.0, round(jan_dem - usable_total, 1))
        if pw_gap > 0:
            # 红标：现货已不够本周排产，真缺料
            status = "缺料"
        elif st["on_hand"] < st["safety_stock"] or (st["on_hand"] - pw_dem) < st["safety_stock"]:
            # 橙标：能排上，但吃掉后水位已贴近/低于安全库存红线
            status = "触及安全库存"
        else:
            status = "充足"
        materials_summary.append({
            "material_id": mid,
            "material_name": st["material_name"],
            "material_type": st["material_type"],
            "unit": st["unit"],
            "supplier": st["supplier"],
            "lead_time_days": st["lead_time_days"],
            "min_shelf_life_days": st["min_shelf_life_days"],
            "on_hand": st["on_hand"],
            "safety_stock": st["safety_stock"],
            "usable_on_hand": round(max(0.0, st["on_hand"] - st["safety_stock"]), 1),
            "in_transit": st["in_transit"],
            "eta_date": st["eta_date"] or "—",
            "focus_month": peak_month,
            "plan_week_demand": pw_dem,
            "bom_demand": round(st["bom_demand"], 1),
            "plan_week_gap": pw_gap,
            "affected_mo": sorted(st["affected_mos"]),
            "jan_demand": jan_dem,
            "jan_gap": jan_gap,
            "status": status,
        })

    fg_rows = conn.execute(
        """
        SELECT fg.*, s.category, s.main_line, s.factory_code, s.unit, s.shelf_life_days
        FROM finished_goods_inventory fg
        JOIN skus s ON s.sku_id = fg.sku_id
        WHERE (? = 'all' OR s.factory_code = ?)
        ORDER BY fg.coverage_weeks ASC
        """,
        (factory or "all", factory or "all"),
    ).fetchall()
    fg_list = []
    fefo_warning_cnt = 0
    for r in fg_rows:
        cov_wk = float(r["coverage_weeks"] or 0.0)
        cov_days = round(cov_wk * 7.0, 1)
        shelf_life = int(r["shelf_life_days"] or 180)
        life_usage_pct = round((cov_days / max(shelf_life, 1)) * 100.0, 1)
        if life_usage_pct >= 60.0:
            fefo_status = "临期风险"
            fefo_warning_cnt += 1
        elif life_usage_pct >= 40.0:
            fefo_status = "效期关注"
        else:
            fefo_status = "效期安全"
        on_hand = float(r["on_hand"] or 0.0)
        safety = float(r["safety_stock"] or 0.0)
        if on_hand < safety:
            alert_type = "shortage"
            suggestion = f"低于安全库存 {safety - on_hand:,.0f}，建议补排或紧急采购"
        elif life_usage_pct >= 60.0:
            alert_type = "expiry"
            suggestion = f"库存已吃掉保质期 {life_usage_pct:.0f}%，建议优先出货或促销"
        else:
            alert_type = "ok"
            suggestion = "水位正常，按计划生产"
        fg_list.append({
            "sku_id": str(r["sku_id"]),
            "sku_name": str(r["sku_name"]),
            "category": str(r["category"]),
            "main_line": str(r["main_line"]),
            "unit": str(r["unit"]),
            "on_hand": on_hand,
            "in_transit": float(r["in_transit"]),
            "safety_stock": safety,
            "avg_wk_demand": float(r["avg_wk_demand"]),
            "coverage_weeks": cov_wk,
            "coverage_days": cov_days,
            "shelf_life_days": shelf_life,
            "life_usage_pct": life_usage_pct,
            "fefo_status": fefo_status,
            "status": str(r["status"]),
            "alert_type": alert_type,
            "suggestion": suggestion,
        })

    return {
        "materials": materials_summary,
        "work_order_kitting": work_order_kitting,
        "finished_goods": fg_list,
        "fefo_warning_count": fefo_warning_cnt,
    }


def generate_procurement_requisitions(
    conn: sqlite3.Connection,
    *,
    version: str | None = None,
    factory: str | None = None,
) -> dict[str, Any]:
    """根据多级 BOM 净需求、现有+在途、安全库存、供应商交期(Lead Time)与起订量(MOQ)自动生成采购紧急请购单。"""
    mat_data = get_materials_and_kitting(conn, version=version, factory=factory)
    week_start = aps._resolve_plan_week_start(conn)
    ent = conn.execute("SELECT as_of_date FROM enterprise_config WHERE id = 1").fetchone()
    try:
        today_d = date.fromisoformat(str(ent["as_of_date"])[:10]) if (ent and ent["as_of_date"]) else week_start
    except ValueError:
        today_d = week_start

    moq_map = {
        str(r["material_id"]): float(r["moq"] or 100.0)
        for r in conn.execute("SELECT material_id, moq FROM material_inventory").fetchall()
    }
    requisitions: list[dict[str, Any]] = []
    for m in mat_data["materials"]:
        mid = m["material_id"]
        target_need = float(m["plan_week_demand"]) + float(m["safety_stock"])
        supply = float(m["on_hand"]) + float(m["in_transit"])
        net_shortage = round(max(0.0, target_need - supply), 1)
        jan_gap = float(m.get("jan_gap") or 0.0)
        if net_shortage <= 0 and jan_gap <= 0:
            continue
        base_qty = net_shortage if net_shortage > 0 else round(jan_gap * 0.4, 1)
        moq = max(1.0, moq_map.get(mid, 100.0))
        order_qty = float(math.ceil(base_qty / moq) * moq) if base_qty > 0 else 0.0
        lead_days = int(m.get("lead_time_days") or 7)
        need_date = week_start if net_shortage > 0 else (week_start + timedelta(days=14))
        latest_order_dt = need_date - timedelta(days=lead_days)
        days_left = (latest_order_dt - today_d).days
        if days_left < 0 or float(m["plan_week_gap"]) > 0:
            urgency = "紧急催料"
            advice = f"已超最晚下单日 {abs(days_left)} 天，须立刻联系 {m['supplier']} 紧急插单或走加急物流"
        elif days_left <= 3:
            urgency = "本周必下"
            advice = f"距最晚下单日仅剩 {days_left} 天，建议今日下发采购单"
        else:
            urgency = "常规请购"
            advice = f"按交期 {lead_days} 天提前锁料，保障下月旺季齐套"
        requisitions.append({
            "req_id": f"PR-{mid}",
            "material_id": mid,
            "material_name": m["material_name"],
            "material_type": m["material_type"],
            "unit": m["unit"],
            "supplier": m["supplier"],
            "lead_time_days": lead_days,
            "moq": moq,
            "on_hand": m["on_hand"],
            "in_transit": m["in_transit"],
            "safety_stock": m["safety_stock"],
            "plan_week_demand": m["plan_week_demand"],
            "net_shortage": net_shortage,
            "suggested_order_qty": order_qty,
            "need_by_date": need_date.isoformat(),
            "latest_order_date": latest_order_dt.isoformat(),
            "urgency": urgency,
            "advice": advice,
        })

    urgency_rank = {"紧急催料": 0, "本周必下": 1, "常规请购": 2}
    requisitions.sort(key=lambda x: (urgency_rank.get(x["urgency"], 9), -x["net_shortage"], x["material_id"]))
    return {
        "as_of_date": today_d.isoformat(),
        "total_requisitions": len(requisitions),
        "urgent_count": sum(1 for x in requisitions if x["urgency"] == "紧急催料"),
        "this_week_count": sum(1 for x in requisitions if x["urgency"] == "本周必下"),
        "items": requisitions,
    }


def select_sop_scenario(conn: sqlite3.Connection, scenario_name: str, *, actor: str = "计划员") -> dict[str, Any]:
    row = conn.execute("SELECT active_sop_scene, active_aps_plan FROM enterprise_config WHERE id = 1").fetchone()
    old = str(row["active_sop_scene"]) if row else ""
    # S&OP 方案真实联动 APS 排产默认策略：S1 加班扩能 → 方案C(加班扩能)，S0 基准/其他不加班 → 方案A(交期优先)
    linked_aps = "方案C" if ("S1" in scenario_name or "加班" in scenario_name) else "方案A"
    conn.execute(
        "UPDATE enterprise_config SET active_sop_scene = ?, active_aps_plan = ?, updated_at = ? WHERE id = 1",
        (scenario_name, linked_aps, now_iso()),
    )
    conn.execute("UPDATE sop_scenarios SET is_selected = CASE WHEN scenario_name = ? THEN 1 ELSE 0 END", (scenario_name,))
    append_audit(
        conn, actor=actor, action_type="S&OP方案选定", target_obj=scenario_name,
        before_val=old, after_val=f"{scenario_name}（联动 APS → {linked_aps}）", approval_status="已生效",
        notes="S&OP 产销方案自动联动 APS 产能策略",
    )
    return {"selected_scene": scenario_name, "linked_aps_plan": linked_aps}


def adopt_sop_advice(conn: sqlite3.Connection, advice_id: str, *, actor: str = "计划员") -> dict[str, Any]:
    row = conn.execute("SELECT * FROM sop_advices WHERE advice_id = ?", (advice_id,)).fetchone()
    if row is None:
        raise ValueError(f"未找到 S&OP 建议：{advice_id}")
    conn.execute(
        "UPDATE sop_advices SET status = '已采纳', adopted_at = ? WHERE advice_id = ?",
        (now_iso(), advice_id),
    )
    append_audit(
        conn, actor=actor, action_type="采纳S&OP建议", target_obj=f"{advice_id} {row['title']}",
        before_val=str(row["status"]), after_val="已采纳", approval_status="已采纳",
        notes=str(row["gain_text"]),
    )
    return {"advice_id": advice_id, "status": "已采纳"}


# ============================================================================
# S&OP 净需求 → MPS 建议生产工单 → BOM 齐套 → 下发 APS 有限产能排产闭环
# ============================================================================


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
        raw_as_of = str(ent["as_of_date"] or "").strip()[:10] if ent else ""
        try:
            fallback_due = (date.fromisoformat(raw_as_of) + timedelta(days=6)).isoformat() if raw_as_of else (date.today() + timedelta(days=6)).isoformat()
        except ValueError:
            fallback_due = (date.today() + timedelta(days=6)).isoformat()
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

    ph_wks = ",".join("?" for _ in target_weeks)
    items: list[dict[str, Any]] = []
    for s in skus:
        sid = str(s["sku_id"])
        fc_r = conn.execute(
            f"""
            SELECT SUM(fb.baseline_qty
                       + COALESCE((SELECT SUM(fc.delta_qty) FROM factor_contributions fc WHERE fc.sku_id=fb.sku_id AND fc.week_start=fb.week_start), 0)
                       + COALESCE((SELECT SUM(ei.delta_qty) FROM event_weekly_impacts ei WHERE ei.sku_id=fb.sku_id AND ei.week_start=fb.week_start AND ei.status='已采纳'), 0)
                   ) AS dem
            FROM forecast_baseline fb
            WHERE fb.version = ? AND fb.sku_id = ? AND fb.week_start IN ({ph_wks})
            """,
            [ver, sid, *target_weeks],
        ).fetchone()
        forecast_qty = round(float(fc_r["dem"] or 0.0), 1) if fc_r else 0.0
        fg = fg_map.get(sid) or {}
        on_hand = round(float(fg.get("on_hand") or 0.0), 1)
        in_transit = round(float(fg.get("in_transit") or 0.0), 1)
        safety = round(float(fg.get("safety_stock") or 0.0), 1)
        open_mo = round(existing_wo.get(sid, 0.0), 1)

        net_gap = round(max(0.0, forecast_qty + safety - on_hand - in_transit - open_mo), 1)
        suggested_qty = float(math.ceil(net_gap / 50.0) * 50) if net_gap >= 25.0 else 0.0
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
                "fefo_capped": fefo_capped,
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
        conn.execute(
            """
            INSERT INTO work_orders
            (mo_id, sku_id, sku_name, line_code, line_name, factory_code, plan_qty, plan_hours,
             setup_hours, net_rate, due_date, priority, is_frozen, kitting_status, shortage_detail, notes)
            VALUES (?,?,?,?,?,?,?,?,0.25,100,?,?,0,?,?,?)
            """,
            (
                mo_id, it["sku_id"], it["sku_name"], it["line_code"], it["line_name"],
                it["factory_code"], it["suggested_qty"], it["est_hours"],
                it["due_date"], it["priority"], it["kitting_status"],
                it["shortage_detail"],
                f"MPS闭环下发({preview['version']} · 净缺口 {it['net_gap']})",
            ),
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
        target_obj=f"新建 {len(created_mos)} 张工单 ({total_qty:.0f} 件)",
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
