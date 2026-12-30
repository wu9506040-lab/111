"""Wave 5 gates: CST plan version timestamps, CTP==urgent kitting SSOT, recompute receipt & auto-versioning."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from backend.app.db.connection import db_session
from backend.app.services import aps, aps_closed_loop, aps_solver, plan_versions


def test_plan_versions_timestamp_is_cst() -> None:
    cst = ZoneInfo("Asia/Shanghai")
    now_cst = datetime.now(cst)
    stamp = plan_versions._now_iso()
    parsed = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S").replace(tzinfo=cst)
    delta_s = abs((now_cst - parsed).total_seconds())
    assert delta_s < 120, f"plan_versions._now_iso()={stamp} differs from CST {now_cst} by {delta_s:.1f}s (expected <120s)"


def test_ctp_and_urgent_insert_kitting_ssot_match() -> None:
    with db_session() as conn:
        due = (datetime.now(ZoneInfo("Asia/Shanghai")).date() + timedelta(days=10)).isoformat()
        for qty in (800, 1200):
            ctp_status, ctp_detail, _ = aps_solver._check_urgent_kitting(conn, "SKU-1001", qty, due_date=due)
            ins_res = aps_closed_loop.evaluate_wo_kitting(conn, "SKU-1001", qty, due_date=due)
            ins_status = str(ins_res.get("kitting_status") or "")
            assert ctp_status == ins_status, (
                f"Kitting SSOT mismatch for SKU-1001 qty={qty} due={due}: "
                f"CTP={ctp_status} ({ctp_detail}) vs insert={ins_status} ({ins_res.get('shortage_detail')})"
            )


def test_recompute_returns_structured_receipt_and_records_version(tmp_path: Path) -> None:
    tmp_db = tmp_path / "wave5_recompute.sqlite"
    with db_session() as src_conn:
        dst_conn = sqlite3.connect(str(tmp_db))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()

    conn = sqlite3.connect(str(tmp_db))
    conn.row_factory = sqlite3.Row
    try:
        plan_versions.ensure_plan_versions_table(conn)
        conn.commit()
        res = aps.recompute_aps_v3(
            conn,
            factory="all",
            horizon_days=14,
            mode="keep_locked",
            actor="wave5-test",
        )
        conn.commit()

        rs = res.get("regenerate_summary")
        assert isinstance(rs, dict), "recompute_aps_v3 must return regenerate_summary dict"
        for key in (
            "before_kpi",
            "after_kpi",
            "changed_count",
            "no_change",
            "moved_mo_ids",
            "frozen_preserved_count",
            "headline",
            "version_tag",
        ):
            assert key in rs, f"Missing key {key!r} in regenerate_summary"
        assert isinstance(rs["moved_mo_ids"], list)
        assert isinstance(rs["headline"], str) and rs["headline"].strip()
        assert str(rs["version_tag"]).strip(), "version_tag must be recorded"

        versions = plan_versions.list_versions(conn, domain="aps")
        matched = [v for v in versions if str(v.get("version_tag") or "") == str(rs["version_tag"])]
        assert matched, f"Recorded recompute version {rs['version_tag']} not found in plan_versions"
        assert matched[0].get("status") != "frozen", "Auto-recorded recompute version must not be frozen"

        cst = ZoneInfo("Asia/Shanghai")
        created_at = str(matched[0].get("created_at") or "")
        parsed = datetime.strptime(created_at, "%Y-%m-%d %H:%M:%S").replace(tzinfo=cst)
        assert abs((datetime.now(cst) - parsed).total_seconds()) < 120
    finally:
        conn.close()
