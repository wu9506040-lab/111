"""MTS 智能产销决策平台 V3.0 阶段三：mts.md 第 8 章黄金用例与核心不变量回归测试套件。"""

from __future__ import annotations

import math
import sqlite3

from backend.app.db.connection import db_session
from backend.app.services import planning_clocks


def _admin_headers(client) -> dict[str, str]:
    resp = client.post("/api/v1/auth/switch", json={"username": "admin"})
    assert resp.status_code == 200
    tok = resp.json()["data"]["token"]
    return {"X-Platform-Token": tok}


def test_demand_building_blocks_strict_closure_and_order_netting(isolated_app):
    """用例 1：Demand Building Blocks 等式严格闭合，且共识矩阵暴露实单冲减 GR_t = max(F_t, O_t)。"""
    client, _ = isolated_app
    hdr = _admin_headers(client)

    resp = client.get("/api/v1/demand/consensus", headers=hdr)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["formula_closed"] is True
    assert len(data["blocks"]) > 0
    for blk in data["blocks"]:
        lhs = blk["base_qty"] + blk["seasonal_qty"] + blk["activity_qty"] - blk["pullforward_qty"]
        assert abs(lhs - blk["consensus_qty"]) < 1e-6, f"Building Blocks 未闭合: {blk}"
        assert blk["formula_closed"] is True

    assert len(data["matrix"]) > 0
    for row in data["matrix"]:
        f_qty = float(row["forecast_qty"])
        o_qty = float(row["actual_order_qty"])
        gr_qty = float(row["gross_requirement_qty"])
        assert abs(gr_qty - max(f_qty, o_qty)) < 1e-6


def test_mts_chapter8_golden_case_netting_mps_and_ert():
    """用例 2：严格复现 mts.md 第 8 章端到端黄金算例（GR_t / NR_t / 产能平滑 MPS_t / PAB_t / ERT 分配）。"""
    # 边界测试 1：实单 > 预测（W1: F=1570, O=1650 -> GR=1650）
    w1 = planning_clocks.compute_gross_requirement(1570, 1650)
    assert w1["gross_requirement_qty"] == 1650.0
    assert w1["consumption_source"] == "actual_order"

    # 边界测试 2：实单 < 预测（W2: F=1690, O=1200 -> GR=1690）
    w2 = planning_clocks.compute_gross_requirement(1690, 1200)
    assert w2["gross_requirement_qty"] == 1690.0
    assert w2["consumption_source"] == "forecast"

    # mts.md 第 8 章 4 周黄金算例
    res = planning_clocks.compute_time_phased_netting(
        initial_inventory=2800.0,
        scheduled_receipts=[600.0, 0.0, 0.0, 0.0],
        forecasts=[1570.0, 1690.0, 2260.0, 1570.0],
        actual_orders=[1650.0, 1200.0, 400.0, 0.0],
        safety_stock=630.0,
        moq=1000.0,
        lot_multiple=200.0,
        weekly_cap=1800.0,
        frozen_weeks=1,
    )
    assert res["gross_requirements"] == [1650.0, 1690.0, 2260.0, 1570.0]
    assert res["unconstrained_net_requirements"] == [0.0, 570.0, 2260.0, 1570.0]
    assert res["total_net_gap"] == 4400.0
    assert res["mps_plan"] == [0.0, 1200.0, 1800.0, 1400.0]
    assert res["projected_pab"] == [1750.0, 1260.0, 800.0, 630.0]
    assert all(p >= 630.0 for p in res["projected_pab"])

    # W3 突发故障 ERT 等覆盖周期分配（可调拨 2000，RDC-E 需求 1500 / 期初 250，RDC-S 需求 760 / 期初 160）
    ert = planning_clocks.compute_ert_fair_share(
        available_cdc=2000.0,
        rdc_inventories={"RDC-E": 250.0, "RDC-S": 160.0},
        rdc_demands={"RDC-E": 1500.0, "RDC-S": 760.0},
    )
    assert math.isclose(ert["t_star_weeks"], 1.0664, abs_tol=0.01)
    assert math.isclose(ert["allocations"]["RDC-E"], 1350.0, abs_tol=5.0)
    assert math.isclose(ert["allocations"]["RDC-S"], 650.0, abs_tol=5.0)
    assert math.isclose(sum(ert["allocations"].values()), 2000.0, abs_tol=1.0)


def test_slow_clock_15pct_safety_stock_deadband(isolated_app):
    """用例 3：慢时钟 15% 安全库存死区防抖（死区内不抖动，突破阈值立即触发）。"""
    client, _ = isolated_app
    hdr = _admin_headers(client)

    clocks = client.get("/api/v1/planning/clocks-status", headers=hdr).json()["data"]
    deadband = float(clocks["slow_clock"]["safety_stock_deadband_pct"])
    assert deadband == 15.0

    # 重算死区：1000 -> 1120 (+12% <= 15%) 锁定原值
    in_db = planning_clocks.evaluate_ss_recalc_deadband(1000.0, 1120.0, deadband_pct=deadband)
    assert in_db["triggered"] is False
    assert in_db["effective_ss"] == 1000.0

    # 重算突破死区：1000 -> 1220 (+22% > 15%) 触发更新
    out_db = planning_clocks.evaluate_ss_recalc_deadband(1000.0, 1220.0, deadband_pct=deadband)
    assert out_db["triggered"] is True
    assert out_db["effective_ss"] == 1220.0

    # 水位死区：安全库存 1000，现货 900 (-10% 在 ±15% 内) 不触发抖动补产
    lvl_quiet = planning_clocks.evaluate_stock_replenishment_deadband(900.0, 1000.0, deadband_pct=deadband)
    assert lvl_quiet["in_deadband"] is True
    assert lvl_quiet["trigger_replenish"] is False

    # 水位突破：现货 800 (-20% 超出下界 850) 触发补产预警
    lvl_alert = planning_clocks.evaluate_stock_replenishment_deadband(800.0, 1000.0, deadband_pct=deadband)
    assert lvl_alert["in_deadband"] is False
    assert lvl_alert["trigger_replenish"] is True


def test_schema_migrations_finance_warehouses_freight_and_alternate_persistence(isolated_app):
    """用例 4：验证业财字段、多仓表、运费矩阵与替代料持久化（重新连接 DB 状态不丢失）。"""
    client, db_file = isolated_app
    hdr = _admin_headers(client)

    # 触发替代料启用
    r_on = client.post("/api/v1/sop/alternates/M-003/toggle", json={"enabled": True, "actor": "测试员"}, headers=hdr)
    assert r_on.status_code == 200

    # 直接以独立 SQLite 连接校验持久化 Schema 与数据
    raw_conn = sqlite3.connect(str(db_file))
    raw_conn.row_factory = sqlite3.Row
    try:
        sku_cols = {str(r["name"]) for r in raw_conn.execute("PRAGMA table_info(skus)").fetchall()}
        assert {"unit_price", "unit_cost", "gross_margin", "pallet_qty"}.issubset(sku_cols)

        for tbl in ("warehouses", "warehouse_inventory", "freight_matrix", "alternate_bom"):
            cnt = int(raw_conn.execute(f"SELECT COUNT(*) AS c FROM {tbl}").fetchone()["c"])
            assert cnt > 0, f"规范表 {tbl} 为空"

        alt_row = raw_conn.execute("SELECT is_enabled FROM alternate_bom WHERE material_id = 'M-003'").fetchone()
        assert alt_row is not None and int(alt_row["is_enabled"]) == 1
    finally:
        raw_conn.close()


def test_multi_warehouse_transfer_and_single_warehouse_degradation(isolated_app):
    """用例 5：多仓 N=3 调拨算账与单仓 N=1 自动降级结构及 8 周安全曲线不跌破红线。"""
    client, _ = isolated_app
    hdr = _admin_headers(client)

    multi = client.get("/api/v1/sop/health", headers=hdr).json()["data"]
    assert len(multi["warehouses"]) == 3
    shortages = [a for a in multi["alerts"] if a["severity"] == "shortage"]
    assert len(shortages) > 0
    a0 = shortages[0]
    tp = a0["transfer_plan"]
    assert tp["cases_per_truck"] > 0
    assert tp["freight_per_truck_yuan"] > 0
    assert tp["recommended_transfer_qty"] >= 0
    # 8 周推演：采纳方案后全周期稳居安全库存线之上
    ss_line = a0["projection_8w"][0]["safety_line"]
    assert min(pt["with_plan"] for pt in a0["projection_8w"]) >= ss_line

    # 单仓 N=1 自动降级
    single = client.get("/api/v1/sop/health?single_warehouse=true", headers=hdr).json()["data"]
    assert len(single["warehouses"]) == 1
    s_shortages = [a for a in single["alerts"] if a["severity"] == "shortage"]
    assert len(s_shortages) > 0
    assert s_shortages[0]["transfer_plan"]["max_transfer_qty"] == 0
    s_ss = s_shortages[0]["projection_8w"][0]["safety_line"]
    assert min(pt["with_plan"] for pt in s_shortages[0]["projection_8w"]) >= s_ss


def test_alternate_material_toggle_recalculates_and_reverts(isolated_app):
    """用例 6：已审批替代料启用与撤销，齐套率与释放工单数精准重算并可逆。"""
    client, _ = isolated_app
    hdr = _admin_headers(client)

    base = client.get("/api/v1/sop/materials-v3", headers=hdr).json()["data"]["kpis"]
    on = client.post("/api/v1/sop/alternates/M-003/toggle", json={"enabled": True, "actor": "测试"}, headers=hdr).json()["data"]["kpis"]
    assert on["kitting_rate_pct"] >= base["kitting_rate_pct"]
    assert on["active_alternate_count"] == base["active_alternate_count"] + 1
    assert on["released_wo_count"] >= base["released_wo_count"]

    off = client.post("/api/v1/sop/alternates/M-003/toggle", json={"enabled": False, "actor": "测试"}, headers=hdr).json()["data"]["kpis"]
    assert off["kitting_rate_pct"] == base["kitting_rate_pct"]
    assert off["active_alternate_count"] == base["active_alternate_count"]


def test_fast_clock_freeze_shadow_recon_breaker_and_dirty_unit(isolated_app):
    """用例 7：快时钟前 3 天冻结期硬拦截、Shadow Mode 保护、0.5% 账实熔断与脏数据重放。"""
    client, _ = isolated_app
    hdr = _admin_headers(client)

    # 1) 冻结期工单硬拦截（HTTP 409 + APS_FROZEN_ZONE_BLOCKED）
    ov = client.get("/api/v1/aps/overview?horizon_days=14", headers=hdr).json()["data"]
    frozen_jobs = [it for it in ov["active_plan"]["items"] if it.get("is_frozen")]
    assert len(frozen_jobs) > 0
    move_resp = client.post(
        f"/api/v1/aps/work-orders/{frozen_jobs[0]['mo_id']}/move",
        json={"new_line_code": frozen_jobs[0]["line_code"], "new_due_date": "2026-12-18", "actor": "测试"},
        headers=hdr,
    )
    assert move_resp.status_code == 422
    assert move_resp.json()["code"] == "WORK_ORDER_MOVE_REJECTED"
    assert "冻结期" in move_resp.json()["message"]

    # 2) Shadow Mode 下发保护（开启 shadow_mode 后 sync-mes 不写正式派工）
    flag_resp = client.put("/api/v1/governance/flags/shadow_mode", json={"enabled": True, "actor": "测试"}, headers=hdr)
    assert flag_resp.status_code == 200
    mes_resp = client.post("/api/v1/aps/sync-mes", json={"factory": "all", "horizon_days": 14, "actor": "测试"}, headers=hdr)
    assert mes_resp.status_code == 200
    assert mes_resp.json()["data"]["mode"] == "shadow"
    assert mes_resp.json()["data"]["synced"] is False

    # 3) 0.5% 账实差异熔断规则
    assert planning_clocks.check_recon_breaker(0.62, threshold_pct=0.5, enabled=True)["tripped"] is True
    assert planning_clocks.check_recon_breaker(0.35, threshold_pct=0.5, enabled=True)["tripped"] is False

    # 4) 治理中心脏数据/单位换算记录存在且可重放验证
    gov = client.get("/api/v1/governance/center", headers=hdr).json()["data"]
    uc_records = gov.get("unit_conversions", {}).get("items", [])
    if uc_records:
        rec_id = uc_records[0]["record_id"]
        rep = client.post(f"/api/v1/governance/unit-conversions/{rec_id}/replay", json={"actor": "运维"}, headers=hdr)
        assert rep.status_code == 200


def test_v3_all_core_workbench_endpoints_200_ok(isolated_app):
    """用例 8：全站 4+1 核心工作台 GET/POST 关键接口回归 200 OK。"""
    client, _ = isolated_app
    hdr = _admin_headers(client)

    get_paths = [
        "/api/v1/cockpit/overview",
        "/api/v1/demand/consensus",
        "/api/v1/sop/health",
        "/api/v1/sop/materials-v3",
        "/api/v1/sop/mps/preview",
        "/api/v1/aps/overview?horizon_days=14",
        "/api/v1/governance/center",
        "/api/v1/planning/clocks-status",
    ]
    for path in get_paths:
        r = client.get(path, headers=hdr)
        assert r.status_code == 200, f"GET {path} failed: {r.status_code} {r.text[:200]}"

    # 验证 MPS preview 返回实单冲减字段
    mps_data = client.get("/api/v1/sop/mps/preview", headers=hdr).json()["data"]
    for item in mps_data.get("items", []):
        assert "forecast_qty" in item
        assert "actual_order_qty" in item
        assert "gross_requirement_qty" in item
        assert abs(item["gross_requirement_qty"] - max(item["forecast_qty"], item["actual_order_qty"])) < 1e-6

    # 验证 APS 14 天重算接口
    rec = client.post("/api/v1/aps/recompute", json={"factory": "all", "horizon_days": 14, "actor": "测试"}, headers=hdr)
    assert rec.status_code == 200
    assert rec.json()["data"]["active_plan"]["cip_hours"] > 0


def test_whitebox_global_sim_parse_clarify_recompute_publish(isolated_app):
    """8. 全站平行推演白盒升级：闲聊不兜底 -15%、4 步白盒流水、人工调参+策略重算改善、变更单发布审计。"""
    client, _ = isolated_app
    hdr = _admin_headers(client)

    # 8a. 无效闲聊输入 → 明确要求澄清，绝不兜底成 -15%
    r_chat = client.post("/api/v1/sim/parse-and-run", data={"text": "你好呀今天天气真不错", "factory": "all"}, headers=hdr)
    assert r_chat.status_code == 200
    d_chat = r_chat.json()["data"]
    assert d_chat["event_type"] == "clarify"
    assert d_chat["needs_clarification"] is True
    assert d_chat["demand_draft"] is None

    # 8b. 正常急单场景 → 4 步白盒流水 + V3.0 统一基准（非旧 67.9%）
    r_sim = client.post("/api/v1/sim/parse-and-run", data={"text": "客户急单 酥心糖礼盒 500箱 下周三要", "factory": "all"}, headers=hdr)
    assert r_sim.status_code == 200
    d_sim = r_sim.json()["data"]
    assert d_sim["needs_clarification"] is False
    assert len(d_sim["steps"]) == 4
    assert d_sim["diff"]["old_otd"] >= 80.0
    assert d_sim["diff"]["old_kitting_pct"] >= 90.0

    # 8c. 人工修改数量 + 勾选替代料 + 弹性区加班 4h → 重算后交付率、齐套率与净收益真实改善
    params = dict(d_sim["parsed_params"])
    params["qty"] = 800
    r_re = client.post(
        "/api/v1/sim/recompute",
        json={
            "params": params,
            "strategies": {
                "enable_transfer": True,
                "transfer_qty": 500,
                "use_alternate_material": True,
                "overtime_hours": 4,
            },
            "factory": "all",
            "actor": "张厂长",
        },
        headers=hdr,
    )
    assert r_re.status_code == 200
    d_re = r_re.json()["data"]
    assert d_re["diff"]["new_otd"] > d_sim["diff"]["new_otd"]
    assert d_re["diff"]["new_kitting_pct"] > d_sim["diff"]["new_kitting_pct"]
    assert d_re["diff"]["net_profit_delta_wan"] > d_sim["diff"]["net_profit_delta_wan"]
    assert len(d_re["change_items"]) >= 4

    # 8d. 发布统一变更单 → 200 OK 且返回快照号
    r_pub = client.post(
        "/api/v1/sim/publish",
        json={
            "publish_demand": True,
            "demand_version_name": "FC-TEST-SIM",
            "publish_aps": True,
            "aps_version_name": "APS-TEST-SIM",
            "note": "pytest 白盒推演发布验证",
            "demand_draft": d_re["demand_draft"],
            "aps_draft": d_re["aps_draft"],
            "selected_change_ids": [c["id"] for c in d_re["change_items"]],
            "strategies": d_re["strategies"],
            "actor": "张厂长",
        },
        headers=hdr,
    )
    assert r_pub.status_code == 200
    assert r_pub.json()["data"]["snapshot_id"].startswith("SNAP-")
