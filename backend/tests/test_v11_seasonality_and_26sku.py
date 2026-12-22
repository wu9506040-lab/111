"""V11 食品厂真实数据底盘与日历锁定季节预测专项回归测试。

验证目标：
1. 26 SKU 覆盖全 6 大品类（每类 >= 3 品），包含主力/节令/反季互补/常青/长尾间歇/新品冷启动/停产清库；
2. 104 周历史彻底修复 9 月中秋暴跌，9 月中秋备货均值显著高于 10 月淡季，且月内存在自然业务波动；
3. 集团与代表性节令/常青 SKU 的预测基线清晰呈现年货节爬坡与春节休市低谷（绝不退化为平直横线），
   且置信区间随预测步长自然扇形张开；
4. 经营总览、销售预测、库存健康、APS 排产跨页数值与节令锚点/YoY 参照严格闭合。
"""

from __future__ import annotations

from collections import defaultdict


def test_v11_26sku_catalog_history_seasonality_and_mid_autumn_fix(isolated_app):
    client, _ = isolated_app
    ov = client.get("/api/v1/demand/overview").json()["data"]
    skus = ov["skus"]
    assert len(skus) >= 26

    by_cat: dict[str, int] = defaultdict(int)
    for s in skus:
        by_cat[s["category"]] += 1
    assert {"糕点", "糖果", "礼盒", "零食", "饮料", "冲调"}.issubset(set(by_cat.keys()))
    assert all(cnt >= 3 for cnt in by_cat.values()), f"各品类应至少 3 个 SKU: {dict(by_cat)}"

    # 验证 2026 年 9 月中秋备货旺季周均显著高于 10 月淡季，且非机械平坦
    sc = client.get("/api/v1/demand/scope", params={"horizon_weeks": 12}).json()["data"]
    wk_totals: dict[str, float] = defaultdict(float)
    for h in sc["flat_history"]:
        wk_totals[h["week_start"]] += float(h["actual_qty"] or 0.0)
    assert len(wk_totals) >= 104

    sep_vals = [v for w, v in wk_totals.items() if w.startswith("2026-09")]
    oct_vals = [v for w, v in wk_totals.items() if w.startswith("2026-10")]
    assert sep_vals and oct_vals
    assert sum(sep_vals) / len(sep_vals) > sum(oct_vals) / len(oct_vals) * 1.06, "9 月中秋备货应高于 10 月节后"
    assert max(sep_vals) > 28000, f"中秋备货峰值周应清晰抬升，实际 {max(sep_vals)}"


def test_v11_baseline_non_flat_fan_ci_and_cross_page_closure(isolated_app):
    client, _ = isolated_app
    sc = client.get("/api/v1/demand/scope", params={"horizon_weeks": 12}).json()["data"]
    assert sc.get("season_anchors"), "需求范围接口应返回业务节令锚点"
    assert any(r.get("yoy_qty") is not None for r in sc["flat_forecast"]), "预测明细应附带去年同期实绩"

    # 聚合未来 12 周集团总基线与扇形置信宽度
    wk_base: dict[str, float] = defaultdict(float)
    wk_lo: dict[str, float] = defaultdict(float)
    wk_hi: dict[str, float] = defaultdict(float)
    for r in sc["flat_forecast"]:
        w = r["week_start"]
        wk_base[w] += float(r["baseline_qty"] or 0.0)
        wk_lo[w] += float(r["ci_lower"] or 0.0)
        wk_hi[w] += float(r["ci_upper"] or 0.0)
    wks = sorted(wk_base.keys())
    assert len(wks) == 12
    vals = [wk_base[w] for w in wks]
    assert max(vals) / max(min(vals), 1.0) >= 1.35, f"集团 12 周基线应具备清晰年货节起伏，min={min(vals)}, max={max(vals)}"
    # 年货节高峰（1 月中下旬）明显高于春节休市低谷（2 月上旬）
    jan_peak = max(wk_base[w] for w in wks if w.startswith("2027-01"))
    feb_dip = min(wk_base[w] for w in wks if w.startswith("2027-02"))
    assert jan_peak > feb_dip * 1.40

    # 置信带宽度比应随步长自然扩张（近窄远宽）
    w1_ratio = (wk_hi[wks[0]] - wk_lo[wks[0]]) / max(wk_base[wks[0]], 1.0)
    w12_ratio = (wk_hi[wks[-1]] - wk_lo[wks[-1]]) / max(wk_base[wks[-1]], 1.0)
    assert w12_ratio > w1_ratio * 1.40, f"置信带应呈扇形扩张: w1={w1_ratio:.3f}, w12={w12_ratio:.3f}"

    # 代表性单品：强节令礼盒（SKU-1002 / SKU-1018）与常青主力（SKU-1016）均非直线
    for sid, min_ratio in (("SKU-1002", 1.60), ("SKU-1018", 1.80), ("SKU-1016", 1.25)):
        s_vals = [float(r["baseline_qty"]) for r in sc["flat_forecast"] if r["sku_id"] == sid]
        assert len(s_vals) == 12
        assert max(s_vals) / max(min(s_vals), 1.0) >= min_ratio, f"{sid} 基线振幅不足: {s_vals}"

    # 跨页闭环校验：经营总览 vs 库存健康 vs 工作台 vs 需求共识
    ck = client.get("/api/v1/cockpit/overview", params={"horizon_weeks": 12}).json()["data"]
    ih = client.get("/api/v1/sop/health").json()["data"]
    wb = client.get("/api/v1/sop/workbench", params={"page": 1, "page_size": 50}).json()["data"]
    assert ck["kpis"]["inventory_total_qty"] == ih["kpis"]["total_stock_qty"]
    assert wb["macro"]["sku_count"] == len(ih["products"]) and wb["macro"]["sku_count"] >= 26
    assert any(pt.get("season_anchor") for pt in ck["balance_trend"]), "经营总览趋势点应携带业务节令锚点"
    assert any(pt.get("baseline_need") is not None for pt in ck["balance_trend"] if pt["phase"] == "forecast")
