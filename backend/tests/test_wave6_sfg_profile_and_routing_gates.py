"""Wave 6 gates: Semi-Finished Goods (SFG), 360° SKU Profile, Line Processes, V-type divergent groups & overlap cleanup."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from backend.app.db.connection import db_session
from backend.app.services import aps, sku_profile_sfg


def test_sfg_schema_seed_and_legacy_overlap_cleanup() -> None:
    with db_session() as conn:
        sku_profile_sfg.ensure_sfg_and_vtype_schema(conn)
        sfg_list = sku_profile_sfg.list_semi_finished_goods(conn)
        assert len(sfg_list) >= 2, f"Expected >=2 semi-finished goods, got {len(sfg_list)}"
        assert any(str(x["sku_id"]).startswith("SFG-") and x.get("item_type") == "semi_finished" for x in sfg_list)

        fake_cnt = conn.execute(
            "SELECT COUNT(*) FROM work_orders WHERE ABS(COALESCE(overlap_ratio, 0.0) - 0.35) < 0.001 "
            "AND COALESCE(manual_override_note, '') = '' AND COALESCE(station_slot, 1) = 1"
        ).fetchone()[0]
        assert int(fake_cnt) == 0, f"Expected 0 unedited legacy overlap_ratio=0.35 rows, got {fake_cnt}"


def test_sku_profile_finished_and_sfg_bidirectional() -> None:
    with db_session() as conn:
        sfg_list = sku_profile_sfg.list_semi_finished_goods(conn)
        sfg = next(x for x in sfg_list if str(x["sku_id"]).startswith("SFG-"))
        sfg_id = str(sfg["sku_id"])

        sfg_prof = sku_profile_sfg.get_sku_profile(conn, sfg_id)
        assert sfg_prof["sku"]["item_type"] == "semi_finished"
        assert sfg_prof["sku"]["is_decoupling_point"] is True
        assert len(sfg_prof["downstream_finished"]) >= 2

        fg_id = str(sfg_prof["downstream_finished"][0]["sku_id"])
        fg_prof = sku_profile_sfg.get_sku_profile(conn, fg_id)
        assert fg_prof["sku"]["item_type"] == "finished"
        assert any(u["semi_sku_id"] == sfg_id for u in fg_prof["sfg_upstream"])
        assert len(fg_prof["divergent_peers"]) >= 1


def test_line_processes_and_profile_roundtrip_isolated(tmp_path: Path) -> None:
    tmp_db = tmp_path / "wave6_profile.sqlite"
    with db_session() as src:
        dst = sqlite3.connect(str(tmp_db))
        try:
            src.backup(dst)
        finally:
            dst.close()

    conn = sqlite3.connect(str(tmp_db))
    conn.row_factory = sqlite3.Row
    try:
        sfg = next(x for x in sku_profile_sfg.list_semi_finished_goods(conn) if str(x["sku_id"]).startswith("SFG-"))
        sfg_id = str(sfg["sku_id"])
        sfg_prof = sku_profile_sfg.get_sku_profile(conn, sfg_id)
        fg_id = str(sfg_prof["downstream_finished"][0]["sku_id"])
        fg_proc = str(sfg["primary_process_code"])
        fg_line = str(sfg["main_line"])

        lp = sku_profile_sfg.update_line_processes(
            conn,
            fg_line,
            {
                "parallel_stations": 2,
                "processes": [{"process_code": fg_proc, "is_enabled": True, "priority": 1, "eff_factor": 1.0}],
            },
            actor="wave6-test",
        )
        assert int(lp["line"]["parallel_stations"]) == 2
        assert any(p["process_code"] == fg_proc and int(p["is_enabled"]) == 1 for p in lp["processes"])

        prof = sku_profile_sfg.update_sku_profile(
            conn,
            fg_id,
            {
                "item_type": "finished",
                "primary_process_code": fg_proc,
                "main_line": fg_line,
                "fulfillment_mode": "MTS",
                "routing_operations": [
                    {"op_seq": 1, "op_name": "前道基料", "process_code": fg_proc, "line_code": fg_line, "std_rate": 210, "wait_after_hours": 1.5},
                    {"op_seq": 2, "op_name": "后道分装", "process_code": fg_proc, "line_code": fg_line, "std_rate": 190, "wait_after_hours": 0.0},
                ],
                "sfg_upstream": [
                    {"semi_sku_id": sfg_id, "min_lag_hours": 2.0, "max_lag_hours": 24.0, "transfer_batch_ratio": 0.3, "stage_note": "波次6测试"},
                ],
            },
            actor="wave6-test",
        )
        assert len(prof["routing_operations"]) == 2
        assert prof["routing_operations"][0]["op_name"] == "前道基料"
        assert prof["sfg_upstream"][0]["stage_note"] == "波次6测试"
    finally:
        conn.close()


def test_aps_overview_exposes_divergent_groups_and_real_op_names() -> None:
    with db_session() as conn:
        ov = aps.get_aps_overview(conn, factory="all", horizon_days=14, include_alternatives=False)
        net = ov.get("fjsp_network") or {}
        dgs = net.get("divergent_groups") or []
        cgs = net.get("convergent_groups") or []
        assert len(dgs) >= 2, f"Expected >=2 divergent_groups, got {len(dgs)}"
        assert len(cgs) >= 1, f"Expected >=1 convergent_groups, got {len(cgs)}"
        assert int(cgs[0]["upstream_count"]) >= 2
        assert any(bool(u.get("is_critical_path")) for u in cgs[0]["upstream_inputs"])
        items = (ov.get("active_plan") or {}).get("items") or []
        assert len(items) > 0
        sample = items[0]
        assert "op_name" in sample and "process_name" in sample and "item_type" in sample
        assert float(sample.get("overlap_ratio") or 0.0) == 0.0
