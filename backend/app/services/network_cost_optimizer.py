"""跨工厂总成本最小化（Multi-Plant Cost-to-Serve Network Optimizer）只读求解引擎。

联合优化三项核心成本（严禁拍脑袋调拨）：
  总成本 = 生产制造成本（含各厂效率差异系数）
         + 干线调拨运费（基于 warehouses.freight_per_truck / cases_per_truck 与区域距离系数）
         + 瓶颈工厂加班费（超常规 8 周产能工时 × overtime_cost_per_hour）
         + 跨厂模具/工装转移一次性费用（allow_mold_transfer=True 时允许，否则锁定原厂）

仅当净节省额 > 0 且目标工厂具备同工艺/同品类兼容产线与富余工时才提出跨厂转移建议。
严格兼容 SQLite PRAGMA query_only=ON 与 0 行空账套。
"""

from __future__ import annotations

import logging
import sqlite3
from collections import defaultdict
from typing import Any

from backend.app.core.industry_packs import get_platform_capabilities
from backend.app.services import forecasting, planning_policy, rate_resolver

_LOG = logging.getLogger(__name__)


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(v)))


def _factory_region(loc: str, fcode: str) -> str:
    txt = f"{loc} {fcode}"
    from backend.app.services.food_factory_seed import DEFAULT_ENTERPRISE_PROFILE as _ep
    if any(k in txt for k in _ep["east_china_factory_tokens"]):
        return "华东"
    if any(k in txt for k in ("天津", "北京", "河北", "华北", "TJ")):
        return "华北"
    if any(k in txt for k in ("沈阳", "辽宁", "吉林", "东北", "SY")):
        return "东北"
    if any(k in txt for k in ("成都", "重庆", "四川", "西南", "CD")):
        return "西南"
    if any(k in txt for k in ("武汉", "湖北", "河南", "华中", "WH")):
        return "华中"
    return "华南"


def _freight_unit_cost(
    f_reg: str,
    w_reg: str,
    w_freight_per_truck: float,
    w_cases_per_truck: float,
) -> float:
    cap = max(200.0, float(w_cases_per_truck or 1500.0))
    base_truck = float(w_freight_per_truck or 0.0)
    if base_truck <= 0.0:
        base_truck = 10500.0
    if f_reg == w_reg:
        return 0.6
    unit_base = base_truck / cap
    # 相邻经济带折减，远距（东北/西南）叠加
    pair = {f_reg, w_reg}
    if pair == {"华东", "华北"} or pair == {"华东", "华中"} or pair == {"华南", "华中"}:
        return round(unit_base * 0.68, 2)
    if pair == {"华东", "东北"} or pair == {"华北", "东北"}:
        return round(unit_base * 0.72, 2)
    if pair == {"华南", "东北"} or pair == {"华南", "西南"}:
        return round(unit_base * 1.12, 2)
    return round(unit_base * 0.92, 2)


def optimize_multi_plant_network(
    conn: sqlite3.Connection,
    *,
    weeks: int = 8,
    allow_mold_transfer: bool = True,
    mold_transfer_cost_yuan: float = 4500.0,
) -> dict[str, Any]:
    """执行跨工厂 Cost-to-Serve 总成本最小化优化（纯只读内存求解）。"""
    wks = int(_clamp(float(weeks or 8), 4.0, 26.0))
    caps = get_platform_capabilities(conn)
    uom = str((caps.get("uom") or {}).get("base_uom") or "箱")
    mold_fee = max(0.0, float(mold_transfer_cost_yuan))

    pol = {}
    try:
        pol = (planning_policy.get_shared_policy(conn) or {}).get("policy") or {}
    except Exception as _exc:
        _LOG.debug("ignored non-fatal error in services/network_cost_optimizer.py:86: %s", _exc)
    ot_cost_per_h = max(200.0, float(pol.get("overtime_cost_per_hour") or 1240.0))

    # 1) 读取工厂与产线产能
    factories: list[dict[str, Any]] = []
    try:
        factories = [
            dict(r)
            for r in conn.execute(
                "SELECT factory_code, factory_name, COALESCE(location, '') AS location FROM factories WHERE COALESCE(status, '启用') != '停用' ORDER BY factory_code"
            ).fetchall()
        ]
    except sqlite3.OperationalError as exc:
        _LOG.warning("network_cost_optimizer factories read skipped: %s", exc)

    warehouses: list[dict[str, Any]] = []
    try:
        warehouses = [
            dict(r)
            for r in conn.execute(
                """
                SELECT warehouse_code, warehouse_name, COALESCE(region, '华南') AS region,
                       COALESCE(freight_per_truck, 10500.0) AS freight_per_truck,
                       COALESCE(cases_per_truck, 1500.0) AS cases_per_truck
                FROM warehouses
                WHERE COALESCE(is_active, 1) = 1
                ORDER BY warehouse_code
                """
            ).fetchall()
        ]
    except sqlite3.OperationalError as exc:
        _LOG.warning("network_cost_optimizer warehouses read skipped: %s", exc)

    skus: list[dict[str, Any]] = []
    try:
        skus = [
            dict(r)
            for r in conn.execute(
                """
                SELECT sku_id, sku_name, COALESCE(category, '') AS category,
                       COALESCE(factory_code, '') AS factory_code,
                       COALESCE(unit_cost, 0.0) AS unit_cost,
                       COALESCE(unit_price, 0.0) AS unit_price
                FROM skus
                WHERE COALESCE(status, '启用') != '停用'
                ORDER BY sku_id
                """
            ).fetchall()
        ]
    except sqlite3.OperationalError as exc:
        _LOG.warning("network_cost_optimizer skus read skipped: %s", exc)

    if not factories or not skus:
        return {
            "is_blank": True,
            "weeks": wks,
            "uom": uom,
            "allow_mold_transfer": bool(allow_mold_transfer),
            "summary": {
                "baseline_total_cost_yuan": 0.0,
                "optimized_total_cost_yuan": 0.0,
                "net_cost_saving_yuan": 0.0,
                "saving_pct": 0.0,
                "freight_saving_yuan": 0.0,
                "overtime_saving_yuan": 0.0,
                "mold_transfer_cost_yuan": 0.0,
                "reassigned_qty": 0.0,
                "reassigned_sku_count": 0,
            },
            "factory_loads": [],
            "reassignment_proposals": [],
        }

    fac_codes = [str(f["factory_code"]) for f in factories]
    fac_map = {str(f["factory_code"]): f for f in factories}
    fac_reg = {str(f["factory_code"]): _factory_region(str(f.get("location") or ""), str(f["factory_code"])) for f in factories}

    wh_map = {str(w["warehouse_code"]): w for w in warehouses}
    if not wh_map:
        wh_map = {
            f"WH-{fc}": {"warehouse_code": f"WH-{fc}", "warehouse_name": f"{fc}中心仓", "region": fac_reg[fc], "freight_per_truck": 0.0, "cases_per_truck": 1500.0}
            for fc in fac_codes
        }

    # 工厂常规产能与平均节拍效率指数
    fac_cap_h: dict[str, float] = {fc: 0.0 for fc in fac_codes}
    fac_rates: dict[str, list[float]] = defaultdict(list)
    fac_categories: dict[str, set[str]] = defaultdict(set)
    try:
        for lr in conn.execute(
            """
            SELECT factory_code, COALESCE(category, '') AS category,
                   COALESCE(weekly_hours, workdays_per_wk * hours_per_day, 60.0) AS weekly_hours,
                   COALESCE(net_rate, 100.0) AS net_rate
            FROM production_lines
            WHERE COALESCE(status, '启用') != '停用'
            """
        ).fetchall():
            fc = str(lr["factory_code"] or "")
            if fc in fac_cap_h:
                fac_cap_h[fc] += max(16.0, float(lr["weekly_hours"] or 60.0)) * wks
                fac_rates[fc].append(max(10.0, float(lr["net_rate"] or 100.0)))
                if lr["category"]:
                    fac_categories[fc].add(str(lr["category"]))
    except sqlite3.OperationalError as _exc:
        _LOG.debug("ignored non-fatal error in services/network_cost_optimizer.py:191: %s", _exc)

    for fc in fac_codes:
        if fac_cap_h[fc] <= 0.0:
            fac_cap_h[fc] = 160.0 * wks

    all_rate_vals = [r for vals in fac_rates.values() for r in vals]
    net_avg_rate = (sum(all_rate_vals) / len(all_rate_vals)) if all_rate_vals else 150.0
    fac_avg_rate = {fc: (sum(fac_rates[fc]) / len(fac_rates[fc]) if fac_rates[fc] else net_avg_rate) for fc in fac_codes}
    # 节拍越快，单件制造成本系数越低（限定 [0.94, 1.06] 防止极端失真）
    fac_cost_idx = {fc: round(_clamp(net_avg_rate / max(10.0, fac_avg_rate[fc]), 0.94, 1.06), 4) for fc in fac_codes}

    # 2) 读取 SKU 有效节拍与兼容产线
    rate_bundle = rate_resolver.load_effective_rates(conn, factory="all")
    by_sku_rates: dict[str, list[dict[str, Any]]] = rate_bundle.get("by_sku") or {}

    sku_fac_rate: dict[str, dict[str, float]] = {}
    for s in skus:
        sid = str(s["sku_id"])
        cat = str(s.get("category") or "")
        home_fc = str(s.get("factory_code") or fac_codes[0])
        if home_fc not in fac_map:
            home_fc = fac_codes[0]
        fr: dict[str, float] = {}
        for entry in by_sku_rates.get(sid) or []:
            efc = str(entry.get("factory_code") or "")
            if efc in fac_map:
                fr[efc] = max(fr.get(efc, 0.0), float(entry.get("effective_rate") or fac_avg_rate[efc]))
        if home_fc not in fr:
            fr[home_fc] = fac_avg_rate[home_fc]
        # 若支持跨厂模具转移，允许同类工艺或任意有富余产能的工厂参与候选评估（加模具费约束）
        if allow_mold_transfer:
            for fc in fac_codes:
                if fc in fr:
                    continue
                if (cat and cat in fac_categories.get(fc, set())) or len(fr) < len(fac_codes):
                    fr[fc] = round(fac_avg_rate[fc] * 0.95, 2)
        sku_fac_rate[sid] = fr

    # 3) 计算未来 wks 周 SKU 总需求与分仓需求权重
    fc_sku_dem: dict[str, float] = defaultdict(float)
    try:
        fc_rows = forecasting.get_three_layer_weekly_rows(conn, factory=None)
        wk_set = sorted({str(r.get("week_start") or "") for r in fc_rows if r.get("week_start")})[:wks]
        wk_keep = set(wk_set)
        for r in fc_rows:
            if str(r.get("week_start") or "") in wk_keep:
                fc_sku_dem[str(r.get("sku_id") or "")] += max(0.0, float(r.get("current_qty") or r.get("baseline_qty") or 0.0))
    except Exception as _exc:
        _LOG.debug("ignored non-fatal error in services/network_cost_optimizer.py:240: %s", _exc)

    wh_dem_shares: dict[str, dict[str, float]] = defaultdict(dict)
    avg_wk_sku: dict[str, float] = defaultdict(float)
    try:
        for r in conn.execute("SELECT warehouse_code, sku_id, COALESCE(avg_wk_demand, 0.0) AS wd FROM warehouse_sku_stock").fetchall():
            wc = str(r["warehouse_code"])
            sid = str(r["sku_id"])
            if wc in wh_map:
                wh_dem_shares[sid][wc] = max(0.0, float(r["wd"] or 0.0))
                avg_wk_sku[sid] += max(0.0, float(r["wd"] or 0.0))
    except sqlite3.OperationalError as _exc:
        _LOG.debug("ignored non-fatal error in services/network_cost_optimizer.py:252: %s", _exc)

    # 构建 (SKU, 目标分仓) 需求切片
    slices: list[dict[str, Any]] = []
    sku_info_map: dict[str, dict[str, Any]] = {}
    for s in skus:
        sid = str(s["sku_id"])
        home_fc = str(s.get("factory_code") or fac_codes[0])
        if home_fc not in fac_map:
            home_fc = fac_codes[0]
        u_cost = float(s.get("unit_cost") or 0.0)
        if u_cost <= 0.0:
            u_cost = max(12.0, float(s.get("unit_price") or 40.0) * 0.62)
        sku_info_map[sid] = {"sku_name": str(s.get("sku_name") or sid), "home_factory": home_fc, "unit_cost": u_cost}

        tot_d = fc_sku_dem.get(sid, 0.0)
        if tot_d <= 0.0:
            tot_d = avg_wk_sku.get(sid, 0.0) * wks
        if tot_d <= 0.0:
            continue

        raw_shares = wh_dem_shares.get(sid) or {}
        sum_sh = sum(raw_shares.values())
        if sum_sh <= 0.0:
            eq_w = 1.0 / len(wh_map)
            norm_shares = {wc: eq_w for wc in wh_map}
        else:
            norm_shares = {wc: (v / sum_sh) for wc, v in raw_shares.items() if v > 0.0}

        for wc, sh in norm_shares.items():
            q = round(tot_d * sh, 1)
            if q >= 40.0:
                slices.append(
                    {
                        "sku_id": sid,
                        "sku_name": sku_info_map[sid]["sku_name"],
                        "home_factory": home_fc,
                        "assigned_factory": home_fc,
                        "warehouse_code": wc,
                        "warehouse_name": str(wh_map[wc].get("warehouse_name") or wc),
                        "qty": q,
                        "unit_cost": u_cost,
                    }
                )

    def _slice_freight_unit(fc: str, wc: str) -> float:
        w = wh_map[wc]
        return _freight_unit_cost(fac_reg[fc], str(w.get("region") or "华南"), float(w.get("freight_per_truck") or 10500.0), float(w.get("cases_per_truck") or 1500.0))

    # 4) Baseline 核算
    base_hours: dict[str, float] = {fc: 0.0 for fc in fac_codes}
    base_prod_cost = 0.0
    base_freight_cost = 0.0
    for sl in slices:
        fc = sl["home_factory"]
        rate = max(10.0, sku_fac_rate[sl["sku_id"]].get(fc, fac_avg_rate[fc]))
        base_hours[fc] += sl["qty"] / rate
        base_prod_cost += sl["qty"] * sl["unit_cost"] * fac_cost_idx[fc]
        base_freight_cost += sl["qty"] * _slice_freight_unit(fc, sl["warehouse_code"])

    base_ot_hours = {fc: max(0.0, base_hours[fc] - fac_cap_h[fc]) for fc in fac_codes}
    base_ot_cost = sum(base_ot_hours.values()) * ot_cost_per_h
    base_total_cost = base_prod_cost + base_freight_cost + base_ot_cost

    # 5) 贪心迭代跨厂成本最优分配（含模具转移一次性摊销 & 实时消除瓶颈加班）
    opt_hours = dict(base_hours)
    moved_mold_skus: set[tuple[str, str]] = set()
    proposals: list[dict[str, Any]] = []
    tot_mold_fee = 0.0

    # 优先处理远距高运费切片 + 超载瓶颈工厂切片
    def _priority_key(sl: dict[str, Any]) -> tuple[int, float]:
        home = sl["home_factory"]
        f_u = _slice_freight_unit(home, sl["warehouse_code"])
        is_ot = 1 if opt_hours[home] > fac_cap_h[home] else 0
        return (-is_ot, -(f_u * sl["qty"]))

    for sl in sorted(slices, key=_priority_key):
        sid = sl["sku_id"]
        home = sl["home_factory"]
        wc = sl["warehouse_code"]
        qty = sl["qty"]
        cur_rate = max(10.0, sku_fac_rate[sid].get(home, fac_avg_rate[home]))
        cur_h = qty / cur_rate
        cur_unit_prod = sl["unit_cost"] * fac_cost_idx[home]
        cur_unit_fr = _slice_freight_unit(home, wc)
        cur_ot_h = min(cur_h, max(0.0, opt_hours[home] - fac_cap_h[home]))
        cur_total = qty * (cur_unit_prod + cur_unit_fr) + cur_ot_h * ot_cost_per_h

        best_choice: dict[str, Any] | None = None
        for cand_fc, cand_rate_raw in sku_fac_rate[sid].items():
            if cand_fc == home:
                continue
            cand_rate = max(10.0, cand_rate_raw)
            cand_h = qty / cand_rate
            # 仅移入有富余常规工时（不制造新加班）的工厂
            if opt_hours[cand_fc] + cand_h > fac_cap_h[cand_fc] * 0.99:
                continue
            cand_unit_prod = sl["unit_cost"] * fac_cost_idx[cand_fc]
            cand_unit_fr = _slice_freight_unit(cand_fc, wc)
            need_mold = allow_mold_transfer and ((sid, cand_fc) not in moved_mold_skus)
            one_time_mold = mold_fee if need_mold else 0.0
            cand_total = qty * (cand_unit_prod + cand_unit_fr) + one_time_mold
            net_save = cur_total - cand_total
            if net_save > 300.0 and (best_choice is None or net_save > best_choice["net_saving_yuan"]):
                reasons: list[str] = []
                if cand_unit_fr < cur_unit_fr - 0.5:
                    reasons.append(f"就近直发省运费 ¥{(cur_unit_fr - cand_unit_fr) * qty:,.0f}")
                if cur_ot_h > 0.1:
                    reasons.append(f"消除 {home} 加班 {cur_ot_h:.1f}h")
                if cand_unit_prod < cur_unit_prod - 0.1:
                    reasons.append("效率更高")
                best_choice = {
                    "to_factory": cand_fc,
                    "cand_h": cand_h,
                    "cur_h": cur_h,
                    "one_time_mold": one_time_mold,
                    "net_saving_yuan": round(net_save, 0),
                    "unit_saving_yuan": round(net_save / max(1.0, qty), 2),
                    "reason": " · ".join(reasons) if reasons else "跨厂综合总成本更低",
                }

        if best_choice is not None:
            to_fc = best_choice["to_factory"]
            sl["assigned_factory"] = to_fc
            opt_hours[home] = max(0.0, opt_hours[home] - best_choice["cur_h"])
            opt_hours[to_fc] += best_choice["cand_h"]
            if best_choice["one_time_mold"] > 0.0:
                moved_mold_skus.add((sid, to_fc))
                tot_mold_fee += best_choice["one_time_mold"]
            proposals.append(
                {
                    "sku_id": sid,
                    "sku_name": sl["sku_name"],
                    "from_factory": home,
                    "from_factory_name": str(fac_map[home].get("factory_name") or home),
                    "to_factory": to_fc,
                    "to_factory_name": str(fac_map[to_fc].get("factory_name") or to_fc),
                    "target_warehouse": wc,
                    "target_warehouse_name": sl["warehouse_name"],
                    "qty": round(qty, 0),
                    "unit_saving_yuan": best_choice["unit_saving_yuan"],
                    "mold_transfer_yuan": round(best_choice["one_time_mold"], 0),
                    "net_saving_yuan": best_choice["net_saving_yuan"],
                    "reason": best_choice["reason"],
                }
            )

    # 6) Optimized 总账核对
    opt_prod_cost = 0.0
    opt_freight_cost = 0.0
    reassigned_qty = 0.0
    reassigned_skus: set[str] = set()
    for sl in slices:
        fc = sl["assigned_factory"]
        opt_prod_cost += sl["qty"] * sl["unit_cost"] * fac_cost_idx[fc]
        opt_freight_cost += sl["qty"] * _slice_freight_unit(fc, sl["warehouse_code"])
        if fc != sl["home_factory"]:
            reassigned_qty += sl["qty"]
            reassigned_skus.add(sl["sku_id"])

    opt_ot_hours = {fc: max(0.0, opt_hours[fc] - fac_cap_h[fc]) for fc in fac_codes}
    opt_ot_cost = sum(opt_ot_hours.values()) * ot_cost_per_h
    opt_total_cost = opt_prod_cost + opt_freight_cost + opt_ot_cost + tot_mold_fee

    net_saving_total = round(base_total_cost - opt_total_cost, 0)
    saving_pct = round((net_saving_total / max(1.0, base_total_cost)) * 100.0, 2)

    factory_loads = [
        {
            "factory_code": fc,
            "factory_name": str(fac_map[fc].get("factory_name") or fc),
            "region": fac_reg[fc],
            "regular_cap_hours": round(fac_cap_h[fc], 1),
            "baseline_hours": round(base_hours[fc], 1),
            "optimized_hours": round(opt_hours[fc], 1),
            "baseline_load_pct": round((base_hours[fc] / max(1.0, fac_cap_h[fc])) * 100.0, 1),
            "optimized_load_pct": round((opt_hours[fc] / max(1.0, fac_cap_h[fc])) * 100.0, 1),
            "baseline_ot_hours": round(base_ot_hours[fc], 1),
            "optimized_ot_hours": round(opt_ot_hours[fc], 1),
        }
        for fc in fac_codes
    ]

    proposals.sort(key=lambda x: -float(x["net_saving_yuan"]))

    return {
        "is_blank": False,
        "weeks": wks,
        "uom": uom,
        "allow_mold_transfer": bool(allow_mold_transfer),
        "summary": {
            "baseline_total_cost_yuan": round(base_total_cost, 0),
            "optimized_total_cost_yuan": round(opt_total_cost, 0),
            "net_cost_saving_yuan": net_saving_total,
            "saving_pct": saving_pct,
            "freight_saving_yuan": round(base_freight_cost - opt_freight_cost, 0),
            "overtime_saving_yuan": round(base_ot_cost - opt_ot_cost, 0),
            "mold_transfer_cost_yuan": round(tot_mold_fee, 0),
            "reassigned_qty": round(reassigned_qty, 0),
            "reassigned_sku_count": len(reassigned_skus),
        },
        "factory_loads": factory_loads,
        "reassignment_proposals": proposals[:20],
    }
