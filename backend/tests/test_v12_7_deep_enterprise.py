"""v12.7 深度企业化闭环与 10 项可插拔能力自动化回归测试"""
from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app.db import security
from backend.app.main import app


def _client() -> TestClient:
    return TestClient(app, headers={"X-Platform-Token": security.issue_session_token("U-ADMIN", "admin", "管理层")})


def test_v127_ten_capabilities_and_full_terminology():
    client = _client()
    r = client.get("/api/v1/platform/capabilities")
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert len(data["capability_catalog"]) == 10
    assert "cap_allocation" in data["capabilities"]
    assert "cap_multilevel_bom" in data["capabilities"]
    terms = data["terminology"]
    for k in ("shelf_life_label", "changeover_label", "sample_category_hint", "pack_unit_label"):
        assert terms.get(k), f"Missing terminology key: {k}"

    # Switch to discrete_mfg and confirm terminology & UOM transform cleanly
    r2 = client.put("/api/v1/platform/industry-pack", json={"pack_id": "discrete_mfg"})
    assert r2.status_code == 200
    d2 = r2.json()["data"]
    assert d2["uom"]["base_uom"] == "件"
    assert "换模" in d2["terminology"]["changeover_label"]

    # Restore fmcg_food
    r3 = client.put("/api/v1/platform/industry-pack", json={"pack_id": "fmcg_food"})
    assert r3.status_code == 200
    assert r3.json()["data"]["uom"]["base_uom"] == "箱"


def test_v127_allocation_rules_simulation_and_atp_cap():
    client = _client()
    r = client.get("/api/v1/allocation/rules?sku_id=*")
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["rules"], "Default allocation rules should be auto-seeded"
    assert abs(data["total_share_pct"] - 100.0) <= 0.5

    # Reject invalid sum != 100%
    bad = client.put(
        "/api/v1/allocation/rules",
        json={"sku_id": "*", "rules": [{"channel_name": "KA", "priority_rank": 1, "share_pct": 50.0}]},
    )
    assert bad.status_code == 422

    # Simulate tight supply shortage allocation
    sim = client.post(
        "/api/v1/allocation/simulate",
        json={
            "sku_id": "SKU-1001",
            "total_available_qty": 600,
            "channel_demands": {r["channel_name"]: 400 for r in data["rules"]},
        },
    )
    assert sim.status_code == 200, sim.text
    sdata = sim.json()["data"]
    assert sdata["total_allocated_qty"] == 600.0
    assert sdata["overall_fill_rate_pct"] < 100.0

    # Verify ATP order feasibility includes allocation_info
    feas = client.post(
        "/api/v1/aps/urgent/feasibility-check",
        json={"sku_id": "SKU-1001", "qty": 5000, "due_date": "2026-12-28", "channel": data["rules"][0]["channel_name"]},
    )
    assert feas.status_code == 200, feas.text
    assert "allocation_info" in feas.json()["data"]["inventory_check"]


def test_v127_multilevel_bom_explosion_and_alt_options():
    client = _client()
    exp = client.get("/api/v1/aps/bom-explode?sku_id=SKU-1001&order_qty=5000")
    assert exp.status_code == 200, exp.text
    edata = exp.json()["data"]
    assert edata["sku_id"] == "SKU-1001"
    assert edata["component_count"] > 0
    assert isinstance(edata["nodes"], list)

    opts = client.get("/api/v1/aps/alt-bom/options")
    assert opts.status_code == 200, opts.text
    assert "options" in opts.json()["data"] or isinstance(opts.json()["data"], dict)


def test_v127_fva_audit_and_accountability_integration():
    client = _client()
    r = client.get("/api/v1/demand/fva-audit")
    assert r.status_code == 200, r.text
    fdata = r.json()["data"]
    assert "summary" in fdata
    assert fdata["summary"]["total_skus"] > 0
    assert 0 <= fdata["summary"]["fva_score"] <= 100
    # Ensure no raw baseline forecast curve leaked
    assert "baseline_qty" not in str(fdata)

    # Confirm accountability scorecard now embeds FVA summary & metric
    acc = client.get("/api/v1/cockpit/accountability")
    assert acc.status_code == 200, acc.text
    adata = acc.json()["data"]
    assert "fva_summary" in adata
    sales_metrics = [m["label"] for m in adata["pillars"][0]["metrics"]]
    assert any("FVA" in m for m in sales_metrics)


def test_v127_connectors_outbox_enqueue_dispatch_and_replay():
    client = _client()
    # Trigger DRP plan -> approve first proposal (or enqueue directly) -> verify Outbox
    dash0 = client.get("/api/v1/connectors/dashboard")
    assert dash0.status_code == 200, dash0.text
    d0 = dash0.json()["data"]
    assert len(d0["connectors"]) >= 1

    # Enqueue a test event via connectors service directly & test dispatch + replay APIs
    from backend.app.db.connection import db_session
    from backend.app.services import connectors as conn_svc

    cid = d0["connectors"][0]["connector_id"]
    with db_session() as conn:
        oid = conn_svc.enqueue_outbox(
            conn,
            connector_id=cid,
            idempotency_key="TEST-V127-OUTBOX-001",
            payload={"event": "aps_locked_release", "mo_count": 5},
        )
        # Simulate dead_letter first to test replay endpoint
        conn.execute("UPDATE connector_outbox SET status = 'dead_letter', retry_count = 3 WHERE outbox_id = ?", (oid,))

    rep = client.post(f"/api/v1/connectors/outbox/{oid}/replay")
    assert rep.status_code == 200, rep.text
    assert rep.json()["data"]["status"] == "pending"

    disp = client.post("/api/v1/connectors/outbox/dispatch", json={"sandbox_mode": True, "limit": 10})
    assert disp.status_code == 200, disp.text
    assert disp.json()["data"]["delivered"] >= 1

    dash1 = client.get("/api/v1/connectors/dashboard").json()["data"]
    assert dash1["outbox_summary"]["delivered"] >= 1
    assert len(dash1["recent_logs"]) >= 1
