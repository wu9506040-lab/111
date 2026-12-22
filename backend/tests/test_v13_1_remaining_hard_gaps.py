"""v13.1 Remaining 3 Industrial Hard Gaps E2E Tests (QMS Hold & Scrap Replenish, Transfer Batch Overlap, Subcontracting Calendar)."""
from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app.db import security
from backend.app.main import app
from backend.app.db.connection import db_session
from backend.app.services import aps as aps_svc, aps_enterprise_constraints as ec


client = TestClient(app, headers={"X-Platform-Token": security.issue_session_token("U-ADMIN", "admin", "管理层")})


def test_p1_4_qms_quality_hold_kitting_deduction_and_scrap_replenish() -> None:
    """P1-4: QMS 质量隔离实时扣减齐套可用库 + 制程报废自动生成补产工单 MO-xxx-RPL。"""
    hold_id = "QMS-H-TEST-999"
    test_mo = "MO-V131-SCRAP-TEST"
    rpl_mo = f"{test_mo}-RPL"
    with db_session() as conn:
        ec.ensure_v13_tables(conn)
        conn.execute("DELETE FROM qms_quality_holds WHERE hold_id = ?", (hold_id,))
        conn.execute("DELETE FROM work_orders WHERE mo_id IN (?, ?)", (test_mo, rpl_mo))
        conn.execute("DELETE FROM scrap_replenish_orders WHERE source_mo_id = ?", (test_mo,))
        conn.execute(
            """
            INSERT INTO work_orders (mo_id, sku_id, sku_name, line_code, line_name, factory_code, plan_qty, plan_hours, setup_hours, net_rate, due_date, priority, is_frozen, wip_status)
            VALUES (?, 'SKU-1002', '坚果大礼盒 1.5kg', 'L4', 'L4 礼盒线', 'DG', 1000, 10.0, 0.5, 100.0, '2026-12-12', 1, 0, 'IN_PROGRESS')
            """,
            (test_mo,),
        )

    try:
        # 1. 新建大额 QMS 隔离单，验证齐套引擎真实扣减并报“含QMS质量隔离”
        r_hold = client.post(
            "/api/v1/aps/qms/holds",
            json={
                "action": "create",
                "hold_id": hold_id,
                "item_code": "M-021",
                "item_name": "礼盒内托(食品级吸塑)",
                "quarantine_qty": 999999.0,
                "unit": "套",
                "reason": "v13.1自动化测试隔离",
            },
        )
        assert r_hold.status_code == 200
        assert r_hold.json()["data"]["status"] == "QUARANTINED"

        with db_session() as conn:
            hmap = ec.get_quarantined_qty_map(conn)
            assert hmap.get("M-021", 0.0) >= 999999.0
            status_str, detail_str, _ratio = aps_svc._check_urgent_kitting(conn, "SKU-1002", 500.0)
            assert status_str in ("缺料", "部分齐套")
            assert "QMS质量隔离" in detail_str

        # 放行该测试隔离单
        r_rel = client.post("/api/v1/aps/qms/holds", json={"action": "release", "hold_id": hold_id})
        assert r_rel.status_code == 200
        assert r_rel.json()["data"]["status"] == "RELEASED"

        # 2. 登记工单制程报废 120 箱，验证自动生成补产工单 MO-xxx-RPL
        r_scrap = client.post(
            f"/api/v1/aps/work-orders/{test_mo}/report-scrap",
            json={"scrap_qty": 120, "reason": "封口热合不良报废", "auto_replenish": True},
        )
        assert r_scrap.status_code == 200
        d_s = r_scrap.json()["data"]
        assert d_s["replenish_mo_id"] == rpl_mo
        assert float(d_s["total_scrap_qty"]) == 120.0

        with db_session() as conn:
            rpl_row = conn.execute("SELECT plan_qty, parent_mo_id FROM work_orders WHERE mo_id = ?", (rpl_mo,)).fetchone()
            assert rpl_row is not None
            assert float(rpl_row["plan_qty"]) == 120.0
            assert str(rpl_row["parent_mo_id"]) == test_mo
    finally:
        with db_session() as conn:
            conn.execute("DELETE FROM qms_quality_holds WHERE hold_id = ?", (hold_id,))
            conn.execute("DELETE FROM work_orders WHERE mo_id IN (?, ?)", (test_mo, rpl_mo))
            conn.execute("DELETE FROM scrap_replenish_orders WHERE source_mo_id = ?", (test_mo,))


def test_p1_5_transfer_batch_real_overlap() -> None:
    """P1-5: 转运批搭接比例持久化与真实压缩前置周期小时数计算。"""
    resp0 = client.get("/api/v1/aps/enterprise-constraints?factory=all")
    assert resp0.status_code == 200
    snap0 = resp0.json()["data"]["snapshot"]
    rules = snap0["bom_stage_precedence"].get("rules") or []
    assert len(rules) >= 1
    rid = int(rules[0]["id"])
    orig_ratio = float(rules[0].get("transfer_batch_ratio") or 0.35)

    try:
        r_upd = client.post(
            f"/api/v1/aps/bom-precedence/{rid}/transfer-batch",
            json={"transfer_batch_ratio": 0.4},
        )
        assert r_upd.status_code == 200
        assert float(r_upd.json()["data"]["transfer_batch_ratio"]) == 0.4

        resp1 = client.get("/api/v1/aps/enterprise-constraints?factory=all")
        snap1 = resp1.json()["data"]["snapshot"]
        assert "total_transfer_batch_saved_hours" in snap1["bom_stage_precedence"]
        assert float(snap1["maturity_score_summary"]["current_v13_1_pct"]) == 87.5
    finally:
        client.post(f"/api/v1/aps/bom-precedence/{rid}/transfer-batch", json={"transfer_batch_ratio": orig_ratio})


def test_p1_6_subcontracting_finite_calendar_and_truck_cutoff() -> None:
    """P1-6: 委外有限日产能、16:00 物流截单顺延与厂内瓶颈工单工时真实释放。"""
    test_mo = "MO-V131-SUB-TEST"
    sub_id = ""
    with db_session() as conn:
        ec.ensure_v13_tables(conn)
        conn.execute("DELETE FROM work_orders WHERE mo_id = ?", (test_mo,))
        conn.execute(
            """
            INSERT INTO work_orders (mo_id, sku_id, sku_name, line_code, line_name, factory_code, plan_qty, plan_hours, setup_hours, net_rate, due_date, priority, is_frozen, wip_status)
            VALUES (?, 'SKU-1002', '坚果大礼盒 1.5kg', 'L4', 'L4 礼盒线', 'DG', 1000, 10.0, 0.5, 100.0, '2026-12-14', 1, 0, 'PLANNED')
            """,
            (test_mo,),
        )

    try:
        # 18:00 发料超过 SUB-DG-PACK 16:00 截单时间 -> 自动顺延至次日 2026-12-11
        r_sub = client.post(
            "/api/v1/aps/subcontract/orders",
            json={
                "vendor_code": "SUB-DG-PACK",
                "sku_id": "SKU-1002",
                "sku_name": "坚果大礼盒 1.5kg",
                "qty": 400,
                "dispatch_date": "2026-12-10",
                "dispatch_hour": 18,
                "source_mo_id": test_mo,
                "notes": "v13.1自动化委外测试",
            },
        )
        assert r_sub.status_code == 200
        d = r_sub.json()["data"]
        sub_id = d["sub_mo_id"]
        assert d["cutoff_met"] is False
        assert d["effective_dispatch_date"] == "2026-12-11"
        assert d["expected_return_date"] > "2026-12-11"
        assert float(d["inhouse_freed_hours"]) > 0.0

        with db_session() as conn:
            row = conn.execute("SELECT plan_qty, plan_hours FROM work_orders WHERE mo_id = ?", (test_mo,)).fetchone()
            assert float(row["plan_qty"]) == 600.0
            assert float(row["plan_hours"]) < 10.0
    finally:
        with db_session() as conn:
            if sub_id:
                conn.execute("DELETE FROM subcontract_orders WHERE sub_mo_id = ?", (sub_id,))
            conn.execute("DELETE FROM work_orders WHERE mo_id = ?", (test_mo,))
