"""V8 标准工时产能引擎：以「工艺路线 × SKU/产线节拍」作为唯一物理产能硬通货。

核心原则：
1. 顶层产能不再用产线固定箱/h「均值折箱」：需求按 SKU 完整工艺路线的每一道工序
   （前道/后道，可跨线）分别折算标准工时并归集到对应产线/工序；
2. 有效产能箱数 = 当周真实产品结构下的等效产能（available_hours × mix_throughput），
   产品结构从简单品换成复杂礼盒（同箱数、工时更高）时等效产能箱数与负荷率立即联动；
3. 需求、计划产出、有效产能、瓶颈结构性缺口严格闭合：
   equivalent_capacity_cases = demand_qty × bottleneck_ratio
   planned_output_cases = min(demand_qty, equivalent_capacity_cases)
   bottleneck_gap_cases = demand_qty - planned_output_cases（= max(0, demand - eq_cap)）
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from datetime import date, timedelta
from typing import Any


def load_capacity_base(conn: sqlite3.Connection, *, factory: str | None = None) -> dict[str, Any]:
    """读取产线/周历/SKU 主数据与 SKU×产线节拍，按需合成完整工艺路线（不写库）。"""
    fac = factory or "all"
    lines = {
        str(r["line_code"]): dict(r)
        for r in conn.execute(
            "SELECT * FROM production_lines WHERE COALESCE(status, '启用') != '停用' AND (? = 'all' OR factory_code = ?) ORDER BY line_code",
            (fac, fac),
        ).fetchall()
    }
    all_lines = {
        str(r["line_code"]): dict(r)
        for r in conn.execute("SELECT * FROM production_lines WHERE COALESCE(status, '启用') != '停用' ORDER BY line_code").fetchall()
    }
    skus = {
        str(r["sku_id"]): dict(r)
        for r in conn.execute(
            "SELECT sku_id, sku_name, category, main_line, factory_code, status, unit, shelf_life_days FROM skus WHERE (? = 'all' OR factory_code = ?)",
            (fac, fac),
        ).fetchall()
    }
    rates: dict[tuple[str, str], dict[str, Any]] = {}
    for r in conn.execute("SELECT * FROM sku_line_rates").fetchall():
        rates[(str(r["sku_id"]), str(r["line_code"]))] = dict(r)

    routes: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in conn.execute("SELECT * FROM routing_operations ORDER BY sku_id, op_seq").fetchall():
        routes[str(r["sku_id"])].append(dict(r))

    # 为尚未配置工艺路线的在售 SKU 合成单工序默认路线（企业可在配置中心覆盖为主备产线/多工序）
    for sid, sku in skus.items():
        status = str(sku.get("status") or "")
        if status in ("停产", "半成品"):
            continue
        ops = routes.get(sid) or []
        if ops:
            continue
        primary = next(((lc, rec) for (s, lc), rec in rates.items() if s == sid and int(rec.get("is_primary") or 0) == 1), None)
        lc = primary[0] if primary else str(sku.get("main_line") or (next(iter(lines.keys())) if lines else "L1"))
        if lc not in all_lines:
            lc = next(iter(lines.keys())) if lines else lc
        rate = 0.0
        if primary:
            rate = float(primary[1].get("net_rate") or 0.0)
        if rate <= 0 and (sid, lc) in rates:
            rate = float(rates[(sid, lc)].get("net_rate") or 0.0)
        if rate <= 0:
            rate = float((all_lines.get(lc) or {}).get("net_rate") or 60.0)
        routes[sid] = [
            {
                "sku_id": sid,
                "op_seq": 1,
                "op_name": "主工序（默认）",
                "line_code": lc,
                "std_rate": round(max(1.0, rate), 2),
                "wait_after_hours": 0.0,
                "max_wait_hours": 0.0,
                "station_count": 1,
                "aux_resource": "",
                "crew_count": 0,
                "mold_count": 0,
                "is_primary": 1,
            }
        ]
    # 为每条路线补齐有效 rate
    for sid, ops in routes.items():
        for op in ops:
            lc = str(op.get("line_code") or "")
            rec = rates.get((sid, lc))
            rate = float(op.get("std_rate") or 0.0)
            if rate <= 0 and rec:
                rate = float(rec.get("net_rate") or 0.0)
            if rate <= 0:
                rate = float((all_lines.get(lc) or {}).get("net_rate") or 60.0)
            op["_rate"] = max(1.0, rate)
            op["line_code"] = lc

    return {"lines": lines, "all_lines": all_lines, "skus": skus, "routes": routes, "rates": rates, "factory": fac}


def _calendar_map(conn: sqlite3.Connection, weeks: set[str]) -> dict[tuple[str, str], dict[str, Any]]:
    out: dict[tuple[str, str], dict[str, Any]] = {}
    if not weeks:
        return out
    rows = conn.execute(
        f"SELECT * FROM line_weekly_calendar WHERE week_start IN ({','.join(['?'] * len(weeks))})",
        tuple(sorted(weeks)),
    ).fetchall()
    for r in rows:
        out[(str(r["line_code"]), str(r["week_start"])[:10])] = dict(r)
    return out


def _line_design_hours(avail_h: float, eff_ratio: float) -> float:
    if avail_h <= 0:
        return 0.0
    ratio = max(0.5, min(1.0, float(eff_ratio or 0.95)))
    return avail_h / ratio


def compute_capacity(
    conn: sqlite3.Connection,
    demands: list[dict[str, Any]],
    *,
    factory: str | None = None,
    allowed_skus: set[str] | None = None,
    base: dict[str, Any] | None = None,
    availability_override: dict[tuple[str, str], tuple[float, float]] | None = None,
) -> dict[str, Any]:
    """按 SKU 完整工艺路线折算标准工时并计算周度工时负荷/等效产能/结构性缺口。

    demands 每行须含 sku_id, week_start, qty（箱）。
    availability_override: {(period_key, line_code): (available_hours, design_hours)}，用于月度/自定义周期聚合。
    """
    b = base or load_capacity_base(conn, factory=factory)
    lines = b["lines"]
    all_lines = b["all_lines"]
    skus = b["skus"]
    routes = b["routes"]
    fac = b["factory"]

    by_week_sku: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    weeks: set[str] = set()
    for row in demands or []:
        sid = str(row.get("sku_id") or "")
        ws = str(row.get("week_start") or "")[:10]
        qty = float(row.get("qty") or 0.0)
        if not sid or not ws:
            continue
        if allowed_skus is not None and sid not in allowed_skus:
            continue
        if sid not in skus:
            continue
        weeks.add(ws)
        if qty > 0:
            by_week_sku[ws][sid] += qty
    cal = _calendar_map(conn, weeks)

    # 每线每周产能：优先读取企业周历有效工时（available_hours），缺失时使用产线标准周工时
    def _line_hours(lc: str, ws: str) -> tuple[float, float]:
        if availability_override is not None and (ws, lc) in availability_override:
            ov = availability_override[(ws, lc)]
            return round(max(0.0, float(ov[0])), 2), round(max(float(ov[1]), float(ov[0]), 0.0), 2)
        rec = cal.get((lc, ws))
        linfo = lines.get(lc) or all_lines.get(lc) or {}
        if rec is not None:
            avail = float(rec.get("available_hours") or 0.0)
            eff = float(rec.get("eff_ratio") if rec.get("eff_ratio") is not None else linfo.get("eff_ratio") or 0.95)
            if avail <= 0 and bool(rec.get("is_off")):
                return 0.0, 0.0
        else:
            h_day = float(linfo.get("hours_per_day") or 8.0)
            wk_days = float(linfo.get("workdays_per_wk") or 6)
            avail = h_day * wk_days
            eff = float(linfo.get("eff_ratio") or 0.95)
        design = _line_design_hours(avail, eff)
        return round(max(0.0, avail), 2), round(max(design, avail), 2)

    week_out: dict[str, dict[str, Any]] = {}
    agg_demand_qty = 0.0
    agg_demand_hours = 0.0
    agg_factory_avail_hours = 0.0
    agg_weeks = 0

    for ws in sorted(weeks):
        sku_qty = by_week_sku.get(ws, {})
        total_qty = round(sum(sku_qty.values()), 1)
        req_hours_by_line: dict[str, float] = defaultdict(float)
        line_mix_qty: dict[str, float] = defaultdict(float)
        line_ops: dict[str, set[str]] = defaultdict(set)
        sku_hours_total = 0.0
        for sid, qty in sku_qty.items():
            if qty <= 0:
                continue
            for op in routes.get(sid, []):
                lc = str(op.get("line_code") or "")
                if lc not in lines and fac != "all":
                    # 该工序产线不属于当前筛选工厂时仍按产线存在计入，但若产线表不存在则跳过
                    if lc not in all_lines:
                        continue
                rate = float(op.get("_rate") or 60.0)
                hrs = qty / max(1.0, rate)
                req_hours_by_line[lc] += hrs
                sku_hours_total += hrs
                line_mix_qty[lc] += qty
                line_ops[lc].add(f"{sid}#{op.get('op_seq')}")
        total_hours = round(sum(req_hours_by_line.values()), 2)
        mix_rate = round(total_qty / total_hours, 3) if total_hours > 0 and total_qty > 0 else 0.0

        line_rows: list[dict[str, Any]] = []
        worst_ratio: float | None = None
        worst_line = ""
        worst_load = 0.0
        available_sum = 0.0
        factory_avail_sum = 0.0
        for lc in sorted(lines.keys()):
            av, ds = _line_hours(lc, ws)
            factory_avail_sum += av
            req_h = req_hours_by_line.get(lc, 0.0)
            if req_h > 0 or av > 0:
                pass
            if req_h <= 0:
                continue
            available_sum += av
            ratio = (av / req_h) if av > 0 else 0.0
            load_pct = round((req_h / av) * 100.0, 1) if av > 0 else 999.0
            line_rows.append(
                {
                    "line_code": lc,
                    "line_name": str((lines.get(lc) or all_lines.get(lc) or {}).get("line_name") or lc),
                    "required_hours": round(req_h, 2),
                    "available_hours": round(av, 2),
                    "design_hours": round(ds, 2),
                    "load_pct": load_pct,
                    "equivalent_cases": round(req_h * 0 + (req_h * ratio) * mix_rate, 1) if ratio is not None else 0.0,
                    "mix_qty": round(line_mix_qty.get(lc, 0.0), 1),
                    "op_count": len(line_ops.get(lc, set())),
                }
            )
            if worst_ratio is None or ratio < worst_ratio or (abs(ratio - worst_ratio) < 1e-9 and load_pct > worst_load):
                worst_ratio = ratio
                worst_line = lc
                worst_load = load_pct
        # 无需求：负荷 0，等效产能 0（由上层图表按空档处理）
        if not line_rows or worst_ratio is None:
            bottleneck_ratio = 1.0 if total_qty <= 0 else 0.0
            worst_line = ""
            worst_load = 0.0
        else:
            bottleneck_ratio = max(0.0, worst_ratio)

        eq_cap_cases = round(total_qty * bottleneck_ratio, 1) if total_qty > 0 else 0.0
        if total_qty > 0 and bottleneck_ratio < 1.0:
            # 严格闭合：有效产能不高于需求，缺口 = 需求 − 计划产出
            planned_cases = round(max(0.0, min(total_qty, eq_cap_cases)), 1)
            gap_cases = round(max(0.0, total_qty - planned_cases), 1)
        else:
            planned_cases = round(total_qty, 1)
            gap_cases = 0.0
        if total_qty > 0 and bottleneck_ratio > 1.0:
            eq_cap_cases = round(total_qty * bottleneck_ratio, 1)

        # 设计产能（理论工时口径，保证 >= 有效产能）
        worst_design_ratio: float | None = None
        for lr in line_rows:
            req_h = float(lr["required_hours"])
            d_h = float(lr["design_hours"])
            if req_h <= 0:
                continue
            rr = d_h / req_h if d_h > 0 else 0.0
            worst_design_ratio = rr if worst_design_ratio is None else min(worst_design_ratio, rr)
        design_cases = round(max(eq_cap_cases, total_qty * (worst_design_ratio or 1.0)), 1) if total_qty > 0 else 0.0

        weighted_load = round((total_hours / available_sum) * 100.0, 1) if available_sum > 0 else 0.0
        week_out[ws] = {
            "week": ws,
            "demand_qty": total_qty,
            "demand_hours": total_hours,
            "available_hours": round(available_sum, 2),
            "factory_available_hours": round(factory_avail_sum, 2),
            "effective_capacity_cases": eq_cap_cases,
            "design_capacity_cases": design_cases,
            "planned_output_cases": planned_cases,
            "bottleneck_gap_cases": gap_cases,
            "bottleneck_ratio": round(bottleneck_ratio, 4),
            "bottleneck_line": worst_line,
            "bottleneck_line_name": str((lines.get(worst_line) or all_lines.get(worst_line) or {}).get("line_name") or worst_line),
            "bottleneck_load_pct": round(worst_load, 1),
            "load_pct": round(worst_load, 1),
            "weighted_load_pct": weighted_load,
            "mix_cases_per_hour": mix_rate,
            "lines": line_rows,
            "sku_demand": {k: round(v, 1) for k, v in sku_qty.items()},
        }
        agg_demand_qty += total_qty
        agg_demand_hours += total_hours
        agg_factory_avail_hours += available_sum
        agg_weeks += 1

    agg_hours = sum(v["demand_hours"] for v in week_out.values())
    agg_weighted = round((agg_hours / agg_factory_avail_hours) * 100.0, 1) if agg_factory_avail_hours > 0 else 0.0
    return {
        "weeks": week_out,
        "aggregate": {
            "weeks": agg_weeks,
            "demand_qty": round(agg_demand_qty, 1),
            "demand_hours": round(agg_demand_hours, 2),
            "weighted_load_pct": agg_weighted,
        },
        "base": b,
    }


def capacity_closure_check(week_row: dict[str, Any], tol: float = 0.15) -> bool:
    """闭合校验纯函数：需求 = 计划产出 + 瓶颈结构性缺口，且有效产能 >= 计划产出。"""
    d = float(week_row.get("demand_qty") or 0.0)
    planned = float(week_row.get("planned_output_cases") or 0.0)
    gap = float(week_row.get("bottleneck_gap_cases") or 0.0)
    eff = float(week_row.get("effective_capacity_cases") or 0.0)
    design = float(week_row.get("design_capacity_cases") or 0.0)
    if abs((planned + gap) - d) > tol:
        return False
    if planned > eff + tol and d > eff + tol:
        return False
    if design + tol < eff:
        return False
    return True


def category_capacity_gaps(
    conn: sqlite3.Connection,
    demands: list[dict[str, Any]],
    *,
    factory: str | None = None,
    base: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """按品类分别以标准工时引擎计算等效产能与结构性缺口（跨页统一 SSOT）。"""
    b = base or load_capacity_base(conn, factory=factory)
    cats = sorted({str(s.get("category") or "其他") for s in b["skus"].values()})
    rows: list[dict[str, Any]] = []
    total_gap = 0.0
    for cat in cats:
        c_skus = {sid for sid, s in b["skus"].items() if str(s.get("category") or "其他") == cat}
        c_dem = [d for d in demands if str(d.get("sku_id") or "") in c_skus]
        snap = compute_capacity(conn, c_dem, factory=factory, allowed_skus=c_skus, base=b)
        weeks = snap["weeks"]
        gap = round(sum(float(v.get("bottleneck_gap_cases") or 0.0) for v in weeks.values()), 1)
        total_gap += gap
        rows.append(
            {
                "category": cat,
                "demand_qty": round(sum(float(v.get("demand_qty") or 0.0) for v in weeks.values()), 1),
                "demand_hours": round(sum(float(v.get("demand_hours") or 0.0) for v in weeks.values()), 1),
                "effective_capacity_cases": round(sum(float(v.get("effective_capacity_cases") or 0.0) for v in weeks.values()), 1),
                "bottleneck_gap_cases": gap,
                "peak_load_pct": round(max((float(v.get("bottleneck_load_pct") or 0.0) for v in weeks.values()), default=0.0), 1),
                "bottleneck_line": next((str(v.get("bottleneck_line")) for v in weeks.values() if v.get("bottleneck_line")), ""),
            }
        )
    return {"categories": rows, "capacity_gap_units": round(total_gap, 1)}
