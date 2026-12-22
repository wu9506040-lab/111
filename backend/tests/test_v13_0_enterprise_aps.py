"""v13.0 Industrial Hard-Constraint APS & Closed-Loop Execution Engine E2E Tests."""
from __future__ import annotations

from datetime import date
from fastapi.testclient import TestClient

from backend.app.db import security
from backend.app.main import app
from backend.app.db.connection import db_session
from backend.app.services import aps_cpsat, aps_enterprise_constraints as ec


client = TestClient(app, headers={"X-Platform-Token": security.issue_session_token("U-ADMIN", "admin", "管理层")})


def test_p0_1_mttr_profile_and_t0_t3_lifecycle_feedback() -> None:
    """P0-1: 历史 MTTR 档案驱动三档时长 + T0→T1→T2→T3 状态机流转并反哺单机维修档案。"""
    resp = client.get("/api/v1/aps/mttr-profile/L4")
    assert resp.status_code == 200
    prof = resp.json()["data"]
    assert prof["line_code"] == "L4"
    assert prof["sample_count"] >= 3
    assert prof["p50_hours"] > 0
    assert prof["p80_hours"] >= prof["p50_hours"]
    assert len(prof["tiers"]) == 3
    assert prof["tiers"][0]["hours"] < prof["tiers"][1]["hours"] < prof["tiers"][2]["hours"]

    with db_session() as conn:
        ec.ensure_v13_tables(conn)
        cur = conn.execute(
            """
            INSERT INTO downtime_events (line_code, down_type, start_date, end_date, impact_h, reason, status, confirm_stage)
            VALUES ('L4', '突发故障', '2026-12-07', '2026-12-07', 6.0, 'v13测试伺服驱动异常', '生效中', 'T0_REPORTED')
            """
        )
        dt_id = int(cur.lastrowid)
        before_cnt = int(
            conn.execute("SELECT COUNT(*) FROM equipment_mttr_history WHERE line_code = 'L4'").fetchone()[0]
        )

    try:
        r1 = client.post(
            f"/api/v1/aps/downtimes/{dt_id}/stage",
            json={"stage": "T1_TRIAGED", "confirmed_hours": 5.5, "fault_category": "电气/伺服"},
        )
        assert r1.status_code == 200
        d1 = r1.json()["data"]
        assert d1["confirm_stage"] == "T1_TRIAGED"
        assert float(d1["impact_h"]) == 5.5

        r2 = client.post(
            f"/api/v1/aps/downtimes/{dt_id}/stage",
            json={"stage": "T2_PARTS_WAIT", "spare_in_stock": False, "reason": "待仓库调拨伺服备件"},
        )
        assert r2.status_code == 200
        d2 = r2.json()["data"]
        assert d2["confirm_stage"] == "T2_PARTS_WAIT"

        r3 = client.post(
            f"/api/v1/aps/downtimes/{dt_id}/stage",
            json={"stage": "T3_RESOLVED", "actual_hours": 6.2, "mwt_hours": 1.0, "reason": "更换伺服并校准完成"},
        )
        assert r3.status_code == 200
        d3 = r3.json()["data"]
        assert d3["confirm_stage"] == "T3_RESOLVED"
        assert d3["mttr_feedback_recorded"] is True

        with db_session() as conn:
            after_cnt = int(
                conn.execute("SELECT COUNT(*) FROM equipment_mttr_history WHERE line_code = 'L4'").fetchone()[0]
            )
            assert after_cnt == before_cnt + 1
    finally:
        with db_session() as conn:
            conn.execute("DELETE FROM downtime_events WHERE id = ?", (dt_id,))
            conn.execute("DELETE FROM equipment_mttr_history WHERE line_code = 'L4' AND id = (SELECT MAX(id) FROM equipment_mttr_history WHERE line_code = 'L4')")


def test_p0_2_wip_progress_and_auto_split_work_order() -> None:
    """P0-2: WIP 在制报工实绩更新 + 故障自动拆单续做（生成 -DONE 结案子单并缩减原单剩余数量与工时）。"""
    test_mo = "MO-V13-WIP-TEST"
    done_mo = f"{test_mo}-DONE"
    with db_session() as conn:
        ec.ensure_v13_tables(conn)
        conn.execute("DELETE FROM work_orders WHERE mo_id IN (?, ?)", (test_mo, done_mo))
        conn.execute(
            """
            INSERT INTO work_orders (mo_id, sku_id, sku_name, line_code, line_name, factory_code, plan_qty, plan_hours, setup_hours, net_rate, due_date, priority, is_frozen, completed_qty, wip_status)
            VALUES (?, 'SKU-1002', '坚果大礼盒 1.5kg', 'L4', 'L4 礼盒线', 'F1', 1000, 10.0, 0.5, 100.0, '2026-12-10', 1, 1, 0, 'PLANNED')
            """,
            (test_mo,),
        )

    try:
        r_wip = client.post(
            f"/api/v1/aps/work-orders/{test_mo}/wip-progress",
            json={"completed_qty": 400, "wip_status": "IN_PROGRESS"},
        )
        assert r_wip.status_code == 200
        d_wip = r_wip.json()["data"]
        assert float(d_wip["completed_qty"]) == 400.0
        assert float(d_wip["remaining_qty"]) == 600.0
        assert d_wip["wip_status"] == "IN_PROGRESS"

        r_split = client.post(
            f"/api/v1/aps/work-orders/{test_mo}/split-wip",
            json={},
        )
        assert r_split.status_code == 200
        d_split = r_split.json()["data"]
        assert d_split["closed_done_mo_id"] == done_mo
        assert float(d_split["completed_qty"]) == 400.0
        assert float(d_split["remaining_qty"]) == 600.0

        with db_session() as conn:
            rem_row = conn.execute("SELECT plan_qty, plan_hours, completed_qty FROM work_orders WHERE mo_id = ?", (test_mo,)).fetchone()
            done_row = conn.execute("SELECT plan_qty, wip_status FROM work_orders WHERE mo_id = ?", (done_mo,)).fetchone()
            assert rem_row is not None and float(rem_row["plan_qty"]) == 600.0
            assert float(rem_row["plan_hours"]) < 10.0
            assert float(rem_row["completed_qty"]) == 0.0
            assert done_row is not None and float(done_row["plan_qty"]) == 400.0
            assert str(done_row["wip_status"]) == "已拆单结案"
    finally:
        with db_session() as conn:
            conn.execute("DELETE FROM work_orders WHERE mo_id IN (?, ?)", (test_mo, done_mo))


def test_p0_3_stability_kpi_and_4h_lock() -> None:
    """P0-3: 重排稳定性 KPI（schedule_stability_pct / nervousness_level）与 4 小时防抖锁。"""
    r_lock = client.post(
        "/api/v1/aps/stability-lock",
        json={"factory": "all", "hours": 4.0, "reason": "v13自动化测试防抖锁"},
    )
    assert r_lock.status_code == 200
    lk = r_lock.json()["data"]
    assert bool(lk.get("locked_until")) and float(lk.get("cooldown_hours") or 0) == 4.0

    r_mttr = client.post(
        "/api/v1/sandbox/mttr-scenarios",
        json={"line_code": "L4", "start_date": "2026-12-07", "factory": "all"},
    )
    assert r_mttr.status_code == 200
    mttr_data = r_mttr.json()["data"]
    # 验证三档 MTTR 真正由 L4 历史维修档案 + 备件缺货动态生成（5.0 / 7.6 / 25.6h）
    hrs = [float(t["hours"]) for t in mttr_data["tiers"]]
    assert hrs[0] < hrs[1] < hrs[2]
    assert hrs[2] > 15.0  # L4 视觉主控板缺件调拨 18h 生效
    for t in mttr_data["tiers"]:
        assert 0.0 <= float(t["schedule_stability_pct"]) <= 100.0
        assert t["nervousness_level"] in ("稳定", "中度波动", "剧烈抖动", "轻度抖动", "高抖动告警", "STABLE", "MODERATE", "NERVOUS")


def test_p1_1_p1_2_p1_3_enterprise_constraints_snapshot_and_cpsat_hooks() -> None:
    """P1-1 次要资源(模具/技能工) + P1-2 多级BOM先序间隔 + P1-3 冷库/暂存容积上限 + CP-SAT 偏离惩罚与先序下界。"""
    resp = client.get("/api/v1/aps/enterprise-constraints?factory=all")
    assert resp.status_code == 200
    payload = resp.json()["data"]
    snap = payload["snapshot"]

    sec = snap["secondary_resources"]
    assert sec["total_resources"] >= 4
    assert isinstance(sec["resources"], list) and len(sec["resources"]) >= 4

    bom = snap["bom_stage_precedence"]
    assert bom["rule_count"] >= 2
    assert isinstance(bom["links"], list)

    buf = snap["storage_buffers"]
    assert buf["total_buffers"] >= 2
    assert all(float(b["max_capacity_cases"]) > 0 for b in buf["buffers"])
    assert all("peak_utilization_pct" in b for b in buf["buffers"])

    assert "stability_lock" in snap

    sample_jobs = [
        {"mo_id": "J1", "sku_id": "SKU-1001", "sku_name": "A", "plan_hours": 3.0, "due_date": "2026-12-10", "baseline_start_tenths": 0},
        {"mo_id": "J2", "sku_id": "SKU-1002", "sku_name": "B", "plan_hours": 3.0, "due_date": "2026-12-10", "min_start_tenths": 40, "baseline_start_tenths": 40},
        {"mo_id": "J3", "sku_id": "SKU-1003", "sku_name": "C", "plan_hours": 2.0, "due_date": "2026-12-11", "baseline_start_tenths": 80},
    ]
    ordered, meta = aps_cpsat.optimize_line_order_cpsat(
        sample_jobs,
        line_code="L4",
        asym_map={},
        week_start=date(2026, 12, 7),
        deviation_weight=0.15,
    )
    assert len(ordered) == 3
    assert meta["precedence_bounds_applied"] == 1
    assert float(meta["deviation_weight"]) == 0.15
    assert ordered[0]["mo_id"] != "J2"
