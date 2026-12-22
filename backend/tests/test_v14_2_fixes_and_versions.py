"""v14.2.0 回归测试：同线拖拽工时不缩水、总览口径与自然产线序、断货一键补产自动排产、全站统一计划版本管理。"""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.db import security
from backend.app.main import app


def _client() -> TestClient:
    return TestClient(app, headers={"X-Platform-Token": security.issue_session_token("U-ADMIN", "admin", "管理层")})


def test_v142_cockpit_metrics_and_natural_line_order() -> None:
    c = _client()
    r = c.get("/api/v1/cockpit/overview")
    assert r.status_code == 200
    data = r.json()["data"]
    k = data["kpis"]

    # F-08: WAPE must be realistic and aligned with category models
    assert 0 < float(k["wape_4w"]) <= 18.0, f"WAPE still abnormal: {k['wape_4w']}"
    # F-06: low_inventory_skus must be distinct SKUs (<= 80)
    assert int(k["low_inventory_skus"]) <= 80
    assert "low_inventory_sku_wh_pairs" in k
    # F-05: 14-day on-time revenue must be real 14d MO revenue, NOT 8w revenue * OTIF
    rev_14d = float(k["aps_14d_on_time_revenue"])
    rev_8w = float(k["revenue_8w"])
    assert 0 < rev_14d < rev_8w * 0.45, f"14d revenue {rev_14d} looks inflated vs 8w {rev_8w}"

    # F-07 / WP-06 SSOT: line_loads natural numeric order L1..L12 & bottleneck matches APS Card 2 (risk_jobs DESC, load_pct DESC)
    lls = data["line_loads"]
    nums = [int(re.sub(r"\D", "", str(x["line_code"])) or 999) for x in lls]
    assert nums == sorted(nums), f"line_loads not in natural numeric order: {[x['line_code'] for x in lls]}"
    aps_bn = c.get("/api/v1/aps/overview?horizon_days=14").json()["data"]["bottleneck_line"]
    assert aps_bn is not None
    assert k["bottleneck_line_code"] == aps_bn["line_code"]
    assert float(k["bottleneck_load_pct"]) == round(float(aps_bn["load_pct"]), 1)


def test_v142_same_line_drag_preserves_hours() -> None:
    from backend.app.db.connection import db_session
    from backend.app.services import aps, aps_closed_loop

    with db_session() as conn:
        ov = aps.get_aps_overview(conn, factory="all", horizon_days=14)
        freeze_days = int(ov.get("freeze_days") or 3)
        draggable = next(
            (
                it
                for it in (ov["active_plan"].get("items") or [])
                if it.get("status") == "已排产"
                and not it.get("is_frozen")
                and not it.get("is_locked")
                and int(it.get("start_day") or 0) >= freeze_days
                and it.get("kitting_status") == "齐套"
            ),
            None,
        )
        assert draggable is not None, "应存在前 3 天冻结区外可拖拽的齐套工单"
        d = aps_closed_loop.drag_move_work_order(
            conn,
            mo_id=str(draggable["mo_id"]),
            target_line_code=str(draggable["line_code"]),
            target_start_date="2026-12-16",
            target_start_hour=2.0,
        )
        assert abs(float(d["new_hours"]) - float(d["old_hours"])) < 0.05, f"Same-line drag altered hours: {d}"


def test_v142_plan_versions_publish_diff_rollback() -> None:
    c = _client()
    # 1. List initial seeded baseline version
    r1 = c.get("/api/v1/versions?domain=aps")
    assert r1.status_code == 200
    vlist = r1.json()["data"]["versions"]
    assert len(vlist) >= 1
    base_id = vlist[-1]["version_id"]

    # 2. Trigger shortage auto-schedule (F-03) and publish a new version
    r_repl = c.post("/api/v1/sop/shortage-auto-schedule", json={"top_n": 2})
    assert r_repl.status_code == 200, r_repl.text
    repl_data = r_repl.json()["data"]
    assert repl_data["created_count"] >= 1
    assert repl_data["after_total_jobs"] >= repl_data["before_total_jobs"]

    r_pub = c.post(
        "/api/v1/versions/publish",
        json={"domain": "aps", "version_tag": "v2026.12-T1", "freeze": True, "notes": "补产后发布测试版"},
    )
    assert r_pub.status_code == 200
    target_id = r_pub.json()["data"]["version"]["version_id"]

    # 3. Diff base vs target
    r_diff = c.get(f"/api/v1/versions/diff?base_id={base_id}&target_id={target_id}")
    assert r_diff.status_code == 200
    diff = r_diff.json()["data"]
    assert len(diff["kpi_diffs"]) >= 3
    assert diff["detail_change_count"] >= 1

    # 4. Rollback to base_id to restore clean DB state
    r_rb = c.post(f"/api/v1/versions/{base_id}/rollback")
    assert r_rb.status_code == 200
    assert r_rb.json()["data"]["rolled_back_to"] == base_id
