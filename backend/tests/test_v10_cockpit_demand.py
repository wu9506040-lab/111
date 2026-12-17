"""v10 Track B 回归测试：经营总览(C-01/C-02) + 销售预测(D-01/D-02/D-03) + 路由起止日期透传 + 通知中心。"""

from __future__ import annotations

import json

from backend.app.db.connection import get_connection
from backend.app.services import capacity, notifications, planning_policy


def test_route_date_range_passthrough(isolated_app):
    """验证 5 条核心路由均支持 start_date/end_date 与放宽后的 horizon 参数。"""
    client, _ = isolated_app

    r_ck = client.get(
        "/api/v1/cockpit/overview",
        params={"start_date": "2026-10-12", "end_date": "2027-03-08"},
    )
    assert r_ck.status_code == 200, r_ck.text
    ck = r_ck.json()["data"]
    assert ck["filter_meta"]["updated_at"]
    assert ck["range_summary"]["active"] is True
    assert ck["range_summary"]["total_weeks"] >= 16

    r_sc = client.get(
        "/api/v1/demand/scope",
        params={"start_date": "2026-10-12", "end_date": "2027-03-08", "horizon_weeks": 18},
    )
    assert r_sc.status_code == 200, r_sc.text
    sc = r_sc.json()["data"]
    assert sc["range_meta"]["is_custom"] is True
    assert len(sc["range_meta"]["hist_weeks"]) >= 4
    assert len(sc["range_meta"]["forecast_weeks"]) >= 12

    r_cs = client.get(
        "/api/v1/demand/consensus",
        params={"start_date": "2026-10-12", "end_date": "2027-03-08", "horizon_weeks": 20},
    )
    assert r_cs.status_code == 200, r_cs.text
    cs = r_cs.json()["data"]
    assert len(cs["weeks"]) >= 12

    r_sop = client.get(
        "/api/v1/sop/health",
        params={"start_date": "2026-12-07", "end_date": "2027-02-22", "horizon_weeks": 12},
    )
    assert r_sop.status_code == 200, r_sop.text

    r_aps = client.get(
        "/api/v1/aps/overview",
        params={"start_date": "2026-12-07", "end_date": "2026-12-28", "horizon_days": 21},
    )
    assert r_aps.status_code == 200, r_aps.text


def test_c01_capacity_independent_sum_and_category_closure(isolated_app):
    """C-01: 按产线/SKU 独立计算有限产能再求和，品类缺口之和 == 集团总缺口，且第 8 周库存不崩盘归零。"""
    client, _ = isolated_app
    sc = client.get("/api/v1/demand/scope", params={"horizon_weeks": 8}).json()["data"]
    demands = [
        {
            "week_start": r["week_start"],
            "sku_id": r["sku_id"],
            "qty": float(r["current_qty"]),
        }
        for r in sc["flat_forecast"]
    ]
    with get_connection() as conn:
        cap = capacity.compute_capacity(conn, demands)
        cat_gaps = capacity.category_capacity_gaps(conn, demands)

    company_gap = sum(w["bottleneck_gap_cases"] for w in cap["weeks"].values())
    cat_gap_sum = sum(c["bottleneck_gap_cases"] for c in cat_gaps["categories"])
    assert abs(company_gap - cat_gap_sum) <= 2.0, (
        f"品类缺口之和({cat_gap_sum})应与集团总缺口({company_gap})严格闭合"
    )
    # 消除旧版拿最差单线 L2 等比压缩全公司产能导致的 3.2 倍缺口失真（旧版 ~100,000+ 箱）
    total_demand = sum(d["qty"] for d in demands)
    assert company_gap < total_demand * 0.4, f"全公司缺口异常放大: {company_gap} vs demand {total_demand}"

    ck = client.get("/api/v1/cockpit/overview").json()["data"]
    inv_fc = [p for p in ck["inventory_trend"] if p["phase"] == "forecast"]
    assert inv_fc, "应返回未来库存轨迹"
    assert inv_fc[-1]["inventory"] > 0, "第 8 周预测库存不应崩盘归零"


def test_c01_aps_label_bottleneck_consistency_and_safety_policy(isolated_app):
    """C-01: 仅前 2 周标 APS 实排，第 3 周起标粗产能规划；ALT-CAP 瓶颈线一致且无荒谬百分比；安全库存读共享策略。"""
    client, _ = isolated_app
    ck = client.get("/api/v1/cockpit/overview").json()["data"]

    fc_cap = [p for p in ck["balance_trend"] if p["phase"] == "forecast"]
    assert len(fc_cap) >= 4
    assert fc_cap[0]["plan_source_label"] == "APS 实排"
    assert fc_cap[1]["plan_source_label"] == "APS 实排"
    for p in fc_cap[2:]:
        assert p["plan_source_label"] == "粗产能规划", f"第3周及以后不应标 APS 实排: {p}"

    # 检查 ALT-CAP 与瓶颈线一致且不含 >100% 下调文案
    gap_weeks = [p for p in fc_cap if float(p.get("bottleneck_gap") or 0) > 0]
    alt_caps = [a for a in ck["alerts"] if a.get("alert_id") == "ALT-CAP"]
    if gap_weeks and alt_caps:
        peak_gap = max(gap_weeks, key=lambda x: float(x["bottleneck_gap"] or 0))
        combined = f"{alt_caps[0].get('title', '')} {alt_caps[0].get('summary', '')}"
        assert peak_gap["bottleneck_line"] in combined
        assert "217%" not in combined

    # 安全库存天数读取共享配置中心策略，不再硬编码 35%/18%
    default_ss = ck["kpis"]["safety_stock_days"]
    assert default_ss > 0
    with get_connection() as conn:
        planning_policy.update_shared_policy(conn, patch={"default_safety_stock_days": 11}, actor="test")
        conn.commit()
    ck2 = client.get("/api/v1/cockpit/overview").json()["data"]
    assert ck2["kpis"]["safety_stock_days"] == 11


def test_c02_cockpit_arbitrary_date_range_recomputes_kpis(isolated_app):
    """C-02: 经营总览传入自定义起止日期时，真正按区间查历史并延伸未来周，实时重算 KPI。"""
    client, _ = isolated_app
    base_ck = client.get("/api/v1/cockpit/overview").json()["data"]
    ext_ck = client.get(
        "/api/v1/cockpit/overview",
        params={"start_date": "2026-10-05", "end_date": "2027-04-05"},
    ).json()["data"]

    assert ext_ck["range_summary"]["active"] is True
    assert ext_ck["range_summary"]["future_weeks"] > 8
    assert ext_ck["range_summary"]["history_weeks"] >= 8
    assert len(ext_ck["balance_trend"]) > len(base_ck["balance_trend"])
    assert ext_ck["kpis"]["revenue_8w"] > base_ck["kpis"]["revenue_8w"]


def test_d02_single_sku_preview_denominator(isolated_app):
    """D-02: POST /demand/consensus/preview 传入 sku_id 时以该 SKU 周基准作分母，不再拿全集团 21,732 箱误报。"""
    client, _ = isolated_app
    sc = client.get("/api/v1/demand/scope").json()["data"]
    fc_rows = [r for r in sc["flat_forecast"] if r["sku_id"] == "SKU-1001"]
    assert fc_rows
    wk = fc_rows[0]["week_start"]
    sku_auto = float(fc_rows[0]["current_qty"])
    target_val = round(sku_auto * 1.10)

    r = client.post(
        "/api/v1/demand/consensus/preview",
        json={"week_start": wk, "sku_id": "SKU-1001", "consensus_qty": target_val},
    )
    assert r.status_code == 200, r.text
    pv = r.json()["data"]
    assert abs(pv["auto_qty"] - sku_auto) <= 2.0, f"单 SKU 分母应为 {sku_auto}，实得 {pv['auto_qty']}"
    assert 5.0 <= pv["delta_pct_vs_auto"] <= 15.0, f"调增 +10% 不应误报为 {pv['delta_pct_vs_auto']}%"
    assert pv["threshold_exceeded"] is False


def test_d03_stockout_restore_bias_and_whitebox_recalc(isolated_app):
    """D-03: /demand/scope 断货还原与单品一致；/demand/overview 补齐 14 SKU bias；白盒参数修改触发真实重算。"""
    client, _ = isolated_app

    # 1. SKU-1004 断货周还原一致
    sc = client.get("/api/v1/demand/scope").json()["data"]
    detail = client.get("/api/v1/demand/skus/SKU-1004").json()["data"]
    scope_1004 = {r["week_start"]: r for r in sc["flat_history"] if r["sku_id"] == "SKU-1004"}
    detail_stockout_weeks = [h for h in detail["history"] if h.get("stockout_days", 0) > 0]
    for h in detail_stockout_weeks:
        ws = h["week_start"]
        if ws in scope_1004:
            assert scope_1004[ws]["restored_qty"] > 0, f"SKU-1004 断货周 {ws} 在 scope 中不应归零"
            assert abs(scope_1004[ws]["restored_qty"] - h["restored_qty"]) <= 1.0

    # 2. /demand/overview 所有 SKU 均含 bias 字段
    ov = client.get("/api/v1/demand/overview").json()["data"]
    assert len(ov["skus"]) >= 14
    for s in ov["skus"]:
        assert "bias" in s
        assert "bias_4w" in s

    # 3. 白盒参数修改触发真实重算（ci_level 80 vs 95 改变置信区间宽度）
    r80 = client.put(
        "/api/v1/demand/forecast-config",
        json={
            "sku_id": "SKU-1001",
            "forced_model": "ETS",
            "enable_stockout_restore": True,
            "enable_outlier_3sigma": True,
            "pullforward_ratio": 0.15,
            "ci_level": 80,
            "actor": "test",
        },
    )
    assert r80.status_code == 200, r80.text
    sc80 = client.get("/api/v1/demand/scope").json()["data"]
    w80 = [r for r in sc80["flat_forecast"] if r["sku_id"] == "SKU-1001"][0]
    span80 = w80["ci_upper"] - w80["ci_lower"]

    r95 = client.put(
        "/api/v1/demand/forecast-config",
        json={
            "sku_id": "SKU-1001",
            "forced_model": "ETS",
            "enable_stockout_restore": True,
            "enable_outlier_3sigma": True,
            "pullforward_ratio": 0.15,
            "ci_level": 95,
            "actor": "test",
        },
    )
    assert r95.status_code == 200, r95.text
    sc95 = client.get("/api/v1/demand/scope").json()["data"]
    w95 = [r for r in sc95["flat_forecast"] if r["sku_id"] == "SKU-1001"][0]
    span95 = w95["ci_upper"] - w95["ci_lower"]
    assert span95 > span80, f"95% 置信区间宽度({span95})应大于 80%({span80})"


def test_notifications_dynamic_aps_plan_and_forecast_drift(isolated_app):
    """通知中心：动态读取 active_aps_plan（非硬编码方案C）+ 读取 forecast_drift_pct 生成真实预测漂移告警。"""
    client, _ = isolated_app
    with get_connection() as conn:
        conn.execute(
            "UPDATE enterprise_config SET active_aps_plan = 'PLAN-B' WHERE id = 1",
        )
        conn.execute(
            "UPDATE alert_rules SET forecast_drift_pct = 1.0 WHERE id = 1",
        )
        conn.commit()
        res = notifications.list_notifications(conn, factory="all")

    assert res["rules"]["forecast_drift_pct"] == 1.0
    drift_items = [x for x in res["items"] if str(x.get("notif_key", "")).startswith("FORECAST_DRIFT_")]
    assert len(drift_items) >= 1, "预测漂移阈值设为 1% 时应触发真实预测漂移告警"

    # 不应硬编码 "方案C"
    for item in res["items"]:
        if item.get("notif_key") == "APS_LOCK_REMINDER" or "当前生效排产" in item.get("detail", ""):
            assert "方案C" not in item.get("detail", "")
            assert "方案B" in item.get("detail", "") or "PLAN-B" in item.get("detail", "")
