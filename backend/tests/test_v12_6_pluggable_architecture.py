"""v12.6 可插拔通用内核架构与四大企业级闭环端到端测试。"""

from __future__ import annotations

from datetime import date, timedelta
from fastapi.testclient import TestClient

from backend.app.db import security
from backend.app.main import app


client = TestClient(app, headers={"X-Platform-Token": security.issue_session_token("U-ADMIN", "admin", "管理层")})


def test_platform_capabilities_and_industry_pack_switch() -> None:
    r0 = client.get("/api/v1/platform/capabilities")
    assert r0.status_code == 200
    d0 = r0.json()["data"]
    assert d0["active_pack_id"] in {"fmcg_food", "discrete_mfg", "process_chem"}
    assert "capabilities" in d0 and "uom" in d0 and "terminology" in d0
    assert len(d0["available_packs"]) == 3
    assert len(d0["capability_catalog"]) >= 8

    # 切换为通用离散制造 / 3C 电子行业包
    r1 = client.put("/api/v1/platform/industry-pack", json={"pack_id": "discrete_mfg", "actor": "架构测试"})
    assert r1.status_code == 200
    d1 = r1.json()["data"]
    assert d1["active_pack_id"] == "discrete_mfg"
    assert d1["uom"]["base_uom"] == "件"
    assert d1["capabilities"]["cap_lot_lifecycle"] is False
    assert d1["capabilities"]["cap_secondary_resources"] is True

    # 单独打开一个可插拔能力并自定义单位
    r2 = client.put(
        "/api/v1/platform/capabilities",
        json={
            "capabilities": {"cap_transit_drp": True, "cap_soft_peg": True},
            "uom_overrides": {"base_uom": "套"},
            "actor": "架构测试",
        },
    )
    assert r2.status_code == 200
    d2 = r2.json()["data"]
    assert d2["uom"]["base_uom"] == "套"
    assert d2["capabilities"]["cap_transit_drp"] is True

    # 切换为流程化工 / 注塑行业包
    r3 = client.put("/api/v1/platform/industry-pack", json={"pack_id": "process_chem", "actor": "架构测试"})
    assert r3.status_code == 200
    d3 = r3.json()["data"]
    assert d3["active_pack_id"] == "process_chem"
    assert d3["uom"]["base_uom"] == "吨"
    assert d3["capabilities"]["cap_campaign_lot"] is True

    # 切回快消食品行业包，恢复默认状态
    r4 = client.put("/api/v1/platform/industry-pack", json={"pack_id": "fmcg_food", "actor": "架构测试"})
    assert r4.status_code == 200
    assert r4.json()["data"]["active_pack_id"] == "fmcg_food"
    assert r4.json()["data"]["uom"]["base_uom"] == "箱"


def test_lot_lifecycle_and_qa_release_gate() -> None:
    r = client.get("/api/v1/sop/lots")
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["summary"]["total_lots"] > 0
    assert len(data["eligibility_rules"]) >= 3

    # 放行一个待检批次（若存在）
    qa_lots = [x for x in data["lots"] if x.get("qc_status") == "qc_hold"]
    if qa_lots:
        lot_id = qa_lots[0]["lot_id"]
        rel = client.post(f"/api/v1/sop/lots/{lot_id}/release", json={"actor": "品控测试"})
        assert rel.status_code == 200
        assert rel.json()["data"]["qc_status"] == "released"

    # 更新渠道效期门槛
    rule_name = data["eligibility_rules"][0]["channel_name"]
    upd = client.put(
        "/api/v1/sop/eligibility-rules",
        json={"channel_name": rule_name, "min_remaining_ratio": 0.65, "actor": "品控测试"},
    )
    assert upd.status_code == 200
    assert upd.json()["data"]["min_remaining_ratio"] == 0.65


def test_atp_soft_peg_lifecycle() -> None:
    # 创建 24h 意向单软预占
    c = client.post(
        "/api/v1/orders/soft-pegs",
        json={
            "sku_id": "SKU-1001",
            "qty": 50,
            "customer_name": "测试重点客户",
            "ttl_hours": 24,
            "actor": "销售测试",
        },
    )
    assert c.status_code == 200
    peg = c.json()["data"]
    peg_id = peg["peg_id"]
    assert peg["status"] == "reserved"

    # 列表可见
    lst = client.get("/api/v1/orders/soft-pegs?status=reserved")
    assert lst.status_code == 200
    assert any(p["peg_id"] == peg_id for p in lst.json()["data"]["items"])

    # 释放预占
    rel = client.post(f"/api/v1/orders/soft-pegs/{peg_id}/release", json={"actor": "销售测试"})
    assert rel.status_code == 200
    assert rel.json()["data"]["status"] == "released"


def test_drp_transit_orders_api() -> None:
    r = client.get("/api/v1/sop/drp/transit")
    assert r.status_code == 200
    data = r.json()["data"]
    assert "items" in data and "summary" in data


def test_cross_department_accountability_scorecard() -> None:
    r = client.get("/api/v1/cockpit/accountability")
    assert r.status_code == 200
    data = r.json()["data"]
    assert len(data["pillars"]) == 4
    assert 0 <= data["overall_score"] <= 100
    assert all("dept" in p and "score" in p and "metrics" in p for p in data["pillars"])


def test_aps_cpsat_pluggable_secondary_resources_and_release_gate() -> None:
    from backend.app.services import aps_cpsat

    ws = date(2026, 12, 21)
    line_jobs = {
        "L1": [
            {"mo_id": "MO-T1", "sku_id": "SKU-A", "sku_name": "测试品A", "plan_hours": 14.0, "due_date": (ws + timedelta(days=3)).isoformat(), "crew_required": 4, "mold_group": "MOLD-1", "mold_count": 1},
            {"mo_id": "MO-T2", "sku_id": "SKU-B", "sku_name": "测试品B", "plan_hours": 14.0, "due_date": (ws + timedelta(days=4)).isoformat(), "crew_required": 4, "mold_group": "MOLD-1", "mold_count": 1},
        ],
        "L2": [
            {"mo_id": "MO-T3", "sku_id": "SKU-C", "sku_name": "测试品C", "plan_hours": 10.0, "due_date": (ws + timedelta(days=3)).isoformat(), "crew_required": 4, "mold_group": "MOLD-1", "mold_count": 1},
        ],
    }
    ordered, _, meta = aps_cpsat.optimize_cross_line_precedence_cpsat(
        line_jobs,
        routing_map={},
        asym_map={},
        week_start=ws,
        hours_per_day_map={"L1": 16.0, "L2": 16.0},
        enable_secondary_resources=True,
        crew_pool_capacity=6,
        enable_periodic_reset=True,
        reset_interval_hours=20.0,
        reset_duration_hours=1.5,
        enable_release_gate=True,
        default_qa_hold_hours=24.0,
    )
    assert meta["status"] in {"OPTIMAL", "FEASIBLE"}
    assert meta["secondary_constraints_applied"] >= 2
    assert meta["release_gate_enabled"] is True
    assert len(meta["periodic_resets"]) >= 1
    assert all("shippable_date" in j and "qa_hold_hours" in j for j in ordered["L1"])
