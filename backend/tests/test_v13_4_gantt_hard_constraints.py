"""v13.4.0 阶段二回归测试：主甘特图硬约束透传（QMS隔离/共享模具冲突/冷库爆仓/委外泳道）。"""
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)


def test_v13_4_gantt_items_carry_qms_mold_and_subcontract_badges():
    resp = client.get("/api/v1/aps/overview?horizon_days=14")
    assert resp.status_code == 200
    ap = resp.json()["data"]["active_plan"]
    items = ap["items"]
    assert len(items) > 0

    # 1. SKU-1002 uses M-021 (礼盒内托), which has 350套 quarantined in QMS
    qms_flagged = [x for x in items if (x.get("qms_quarantined_qty") or 0) > 0]
    assert len(qms_flagged) > 0, "Expected SKU-1002 orders to carry QMS quarantine badge"
    assert any("M-021" in str(x.get("qms_quarantined_item") or "") for x in qms_flagged)

    # 2. Mold/skill conflicts from secondary_resources must surface on conflicting MOs
    ec = ap["enterprise_constraints"]
    if (ec.get("secondary_resources") or {}).get("conflict_count", 0) > 0:
        mold_flagged = [x for x in items if len(x.get("secondary_conflict_names") or []) > 0]
        assert len(mold_flagged) > 0, "Expected conflicting MOs to carry secondary_conflict_names"

    # 3. Storage buffers & subcontracting orders available directly in aps/overview for swimlanes
    assert len((ec.get("storage_buffers") or {}).get("buffers") or []) >= 2
    assert len((ec.get("subcontracting") or {}).get("orders") or []) >= 1
