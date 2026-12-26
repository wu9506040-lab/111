"""Pillar 1 永久不变式测试（单一真值工业底座）：
1. 三层节拍解析器（process_base * process_eff * line_eff * sku_maturity）动态联动 capacity & aps_solver；
2. 同工艺跨线负载均衡瀑布（L2 -> L7 等）守恒、不超 100%、每条分流均合法且显著压降虚假净缺口；
3. 多厂-分仓供货拓扑隔离（佛山/苏州厂绝不串出沈阳东北仓）；
4. FVA 算术自洽（baseline - with_events == fva_pp）+ 慢性预测偏差自动阻尼纠偏闭环与精确回滚。
"""

from __future__ import annotations

from backend.app.db.cache import bump_write_version
from backend.app.db.connection import db_session
from backend.app.services import aps_solver, capacity, forecasting


def test_pillar1_three_tier_rate_propagates_to_capacity_and_aps(isolated_app) -> None:
    """仅修改 processes.process_eff_factor（不改 sku_line_rates.net_rate），capacity 与 aps_solver 即时同步 +15%。"""
    _, db_file = isolated_app
    with db_session(db_file) as conn:
        weekly_fc = forecasting.get_three_layer_weekly_rows(conn, factory="all")
        all_ws = sorted({str(r["week_start"])[:10] for r in weekly_fc})[:4]
        w_set = set(all_ws)
        dems = [
            {"sku_id": str(r["sku_id"]), "week_start": str(r["week_start"])[:10], "qty": float(r["current_qty"] or 0.0)}
            for r in weekly_fc
            if str(r["week_start"])[:10] in w_set
        ]

        cap_before = capacity.compute_capacity(conn, dems, factory="all", enable_prebuild=False, enable_alt_line_balancing=False)
        rates_before = aps_solver.get_sku_line_rates(conn)
        l2_before = next(
            float(lr["equivalent_cases"])
            for w in cap_before["weeks"].values()
            for lr in w["lines"]
            if lr["line_code"] == "L2"
        )
        sample_key = next(
            k for k, v in rates_before.items()
            if v["line_code"] == "L2" and v["sku_id"] == "SKU-1001"
        )
        rate_before = float(rates_before[sample_key]["net_rate"])

        # 直接提升工艺效率 15%（不触碰 sku_line_rates.net_rate，证明全站动态走 rate_resolver！）
        conn.execute("UPDATE processes SET process_eff_factor = 1.15 WHERE process_code = 'PROC-PASTRY'")
        bump_write_version(conn)

        cap_after = capacity.compute_capacity(conn, dems, factory="all", enable_prebuild=False, enable_alt_line_balancing=False)
        rates_after = aps_solver.get_sku_line_rates(conn)
        l2_after = next(
            float(lr["equivalent_cases"])
            for w in cap_after["weeks"].values()
            for lr in w["lines"]
            if lr["line_code"] == "L2"
        )
        rate_after = float(rates_after[sample_key]["net_rate"])

        assert abs((rate_after / rate_before) - 1.15) <= 0.02, f"APS 节拍未同步工艺提速: {rate_before} -> {rate_after}"
        assert l2_after > l2_before * 1.10, f"产能引擎 L2 等效产能未同步工艺提速: {l2_before} -> {l2_after}"


def test_pillar1_same_process_alt_line_balancing_waterfall(isolated_app) -> None:
    """未来 8 周同厂同工艺自动将 L2 溢出分流至空闲 L7，严守 100% 产能上限、合法路由与箱数守恒。"""
    _, db_file = isolated_app
    with db_session(db_file) as conn:
        weekly_fc = forecasting.get_three_layer_weekly_rows(conn, factory="all")
        w8 = set(sorted({str(r["week_start"])[:10] for r in weekly_fc})[:8])
        dems = [
            {"sku_id": str(r["sku_id"]), "week_start": str(r["week_start"])[:10], "qty": float(r["current_qty"] or 0.0)}
            for r in weekly_fc
            if str(r["week_start"])[:10] in w8
        ]
        # 1) 真实 8 周全厂预测（含 Pre-build + Alt-line 双层缓冲）严守箱数守恒与合法路由
        res_live = capacity.compute_capacity(conn, dems, factory="all")
        bs_live = res_live["balance_summary"]
        assert bs_live["enabled"] is True
        assert bs_live["net_gap_after_balance"] <= (bs_live["total_raw_gap"] - bs_live["total_prebuild_resolved"]) + 0.1

        # 2) 真实 8 周全厂预测（关闭 prebuild，验证同厂同工艺自动分流瀑布生效）
        res = capacity.compute_capacity(conn, dems, factory="all", enable_prebuild=False, enable_alt_line_balancing=True)
        bs = res["balance_summary"]
        assert bs["total_alt_line_resolved"] > 1000.0, f"预期同厂同工艺跨线分流 >1000 箱，实际: {bs}"
        assert bs["net_gap_after_balance"] < bs["total_raw_gap"]
        assert all(t["same_factory"] is True for t in bs["top_transfers"])

        # 3) 确定性 L2 单工序过载压测（确保 L2 -> L7 合法路由与 100% 负荷红线严格生效）
        syn_res = capacity.compute_capacity(
            conn,
            [{"sku_id": "SKU-1015", "week_start": "2027-03-01", "qty": 35000.0}],
            factory="DG",
            enable_prebuild=False,
            enable_alt_line_balancing=True,
        )
        syn_bs = syn_res["balance_summary"]
        assert any(t["from_line"] == "L2" and t["to_line"] == "L7" for t in syn_bs["top_transfers"]), (
            f"确定性 L2 超载未触发 L2->L7 分流: {syn_bs['top_transfers']}"
        )

        # 验证每笔分流均在 sku_line_rates 中启用，接收线负荷 <= 100.1%，且周度守恒闭合
        enabled_pairs = {
            (str(r["sku_id"]), str(r["line_code"]))
            for r in conn.execute("SELECT sku_id, line_code FROM sku_line_rates WHERE COALESCE(is_enabled, 1) = 1").fetchall()
        }
        for target_res in (res_live, res, syn_res):
            for ws, wrow in target_res["weeks"].items():
                lhs = (
                    float(wrow["planned_output_cases"])
                    + float(wrow["prebuild_use_qty"])
                    + float(wrow["alt_line_resolved_qty"])
                    + float(wrow["net_gap_after_balance"])
                )
                assert abs(lhs - float(wrow["demand_qty"])) <= 1.5, f"{ws} 瀑布守恒失衡: lhs={lhs}, dem={wrow['demand_qty']}"
                for tr in wrow["alt_line_details"]:
                    assert (tr["sku_id"], tr["to_line"]) in enabled_pairs, f"非法分流: {tr}"
                for lr in wrow["lines"]:
                    if "load_pct_after_balance" in lr:
                        assert float(lr["load_pct_after_balance"]) <= 100.1, (
                            f"{ws} 接收线 {lr['line_code']} 均衡后超载: {lr['load_pct_after_balance']}%"
                        )


def test_pillar1_factory_warehouse_topology_no_leak(isolated_app) -> None:
    """佛山二厂（华南）与苏州三厂（华东）绝不可将沈阳东北仓（WH-SY）标为瓶颈仓。"""
    client, _ = isolated_app

    fs_resp = client.get("/api/v1/cockpit/overview?factory=FS&horizon_weeks=12")
    assert fs_resp.status_code == 200, fs_resp.text
    fs_data = fs_resp.json()["data"]
    fs_wh_codes = {w["warehouse_code"] for w in fs_data.get("scoped_warehouses") or []}
    assert "WH-DG" in fs_wh_codes
    assert "WH-SY" not in fs_wh_codes
    for pt in fs_data.get("inventory_trend") or []:
        assert pt.get("bottleneck_wh_code") != "WH-SY"
        assert "沈阳" not in str(pt.get("bottleneck_wh_name") or "")

    sz_resp = client.get("/api/v1/cockpit/overview?factory=SZ&horizon_weeks=12")
    assert sz_resp.status_code == 200, sz_resp.text
    sz_data = sz_resp.json()["data"]
    sz_wh_codes = {w["warehouse_code"] for w in sz_data.get("scoped_warehouses") or []}
    assert "WH-JX" in sz_wh_codes
    assert "WH-SY" not in sz_wh_codes
    for pt in sz_data.get("inventory_trend") or []:
        assert pt.get("bottleneck_wh_code") != "WH-SY"
        assert "沈阳" not in str(pt.get("bottleneck_wh_name") or "")


def test_pillar1_fva_consistency_and_bias_auto_correction(isolated_app) -> None:
    """FVA 算术 100% 闭合（baseline - with_events == fva_pp），且慢性偏差可预览、阻尼纠偏并精确回滚。"""
    client, _ = isolated_app

    fva_resp = client.get("/api/v1/demand/fva-audit")
    assert fva_resp.status_code == 200, fva_resp.text
    s = fva_resp.json()["data"]["summary"]
    assert s["measured_sku_count"] > 0
    assert abs((float(s["avg_wape_baseline"]) - float(s["avg_wape_with_events"])) - float(s["avg_fva_pp"])) <= 0.15
    assert s["adopted_event_count"] > 0
    assert str(s["adopted_event_count"]) in s["headline"]
    assert f"{s['avg_wape_baseline']:.1f}%" in s["headline"]

    dm_resp = client.get("/api/v1/demand/overview")
    assert dm_resp.status_code == 200, dm_resp.text
    dm_kpis = dm_resp.json()["data"]["kpis"]
    assert abs((float(dm_kpis["model_baseline_wape"]) - float(dm_kpis["adjusted_wape"])) - float(dm_kpis["fva"])) <= 0.15

    # 慢性偏差预览 + 执行纠偏 + 精确撤销闭环
    prev_resp = client.get("/api/v1/demand/bias-correction/preview")
    assert prev_resp.status_code == 200, prev_resp.text
    prev = prev_resp.json()["data"]
    assert prev["triggered"] is True
    assert prev["excess_cases_8w"] > 0
    assert prev["freed_capital_yuan"] > 0
    assert len(prev["category_drivers"]) > 0
    orig_8w = float(prev["before_8w_total"])

    apply_resp = client.post("/api/v1/demand/bias-correction/apply", json={"factory": "all", "actor": "测试主管"})
    assert apply_resp.status_code == 200, apply_resp.text
    applied = apply_resp.json()["data"]
    assert applied["after_8w_total"] < orig_8w

    prev_after = client.get("/api/v1/demand/bias-correction/preview").json()["data"]
    assert prev_after["active_correction"] is not None
    assert abs(float(prev_after["before_8w_total"]) - float(applied["after_8w_total"])) <= 5.0

    rev_resp = client.post("/api/v1/demand/bias-correction/revert", json={"factory": "all", "actor": "测试主管"})
    assert rev_resp.status_code == 200, rev_resp.text

    prev_reverted = client.get("/api/v1/demand/bias-correction/preview").json()["data"]
    assert prev_reverted["active_correction"] is None
    assert abs(float(prev_reverted["before_8w_total"]) - orig_8w) <= 5.0
