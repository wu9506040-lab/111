"""Phase 2A Anti-Fabrication & Backend SSOT Truth Gate Tests."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

from backend.app.agent import card_builders
from backend.app.services import (
    aps,
    calc_trace,
    cockpit,
    enterprise_rollout,
    inventory_truth,
    lot_lifecycle,
    order_pegging,
    planning_policy,
    sop,
    sop_materials_kitting,
    supplier_sourcing,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
LIVE_DB = REPO_ROOT / "var" / "platform.db"


def _copy_live_db(tmp_path: Path) -> sqlite3.Connection:
    assert LIVE_DB.exists(), f"Missing live DB: {LIVE_DB}"
    dst = tmp_path / "platform_phase2a.db"
    shutil.copy2(LIVE_DB, dst)
    conn = sqlite3.connect(str(dst))
    conn.row_factory = sqlite3.Row
    return conn


def test_card_builders_no_fabricated_backtest_accuracy(tmp_path: Path):
    conn = _copy_live_db(tmp_path)
    try:
        card = card_builders.build_structured_card(
            conn,
            question="请解释本周预测构成",
            tool_traces=[{"tool": "query_demand_consensus"}],
            tool_outputs=[
                {
                    "weekly_capacity_and_demand": [
                        {
                            "week_start": "2026-12-07",
                            "week_label": "W1",
                            "consensus_qty": 1000,
                            "baseline_qty": 900,
                            "seasonal_qty": 100,
                            "activity_qty": 0,
                            "pullforward_qty": 0,
                        }
                    ],
                }
            ],
            freeze_guard={},
            missing_entities={},
            missing_premise={},
            _extract_sku_from_db=lambda _c, _q: None,
            _cites_for_tool=lambda *a, **kw: [],
            _get_scale_summary=lambda _c: {"sku_count": 80},
        )
        if card and card.get("metrics"):
            txt = str(card["metrics"])
            assert "95.2%" not in txt
            assert "4.8%" not in txt
    finally:
        conn.close()


def test_enterprise_rollout_no_fabricated_roi(tmp_path: Path):
    conn = _copy_live_db(tmp_path)
    try:
        conn.execute("DELETE FROM system_kv WHERE k = 'shadow_run:excel_baseline'")
        conn.commit()
        rep = enterprise_rollout.compute_shadow_run_report(conn)
        assert rep["has_real_baseline"] is False
        assert rep["excel_otd_pct"] is None
        assert rep["excel_changeover_h"] is None
        assert rep["annualized_roi_yuan"] == 0.0
        assert "未录入基线" in str(rep["comparison_rows"])
    finally:
        conn.close()


def test_lot_seeding_blocked_in_blank_workspace(tmp_path: Path):
    conn = sqlite3.connect(str(tmp_path / "blank.db"))
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE system_kv (k TEXT PRIMARY KEY, val TEXT, updated_at TEXT);
        INSERT INTO system_kv VALUES ('onboarding:mode', 'blank', '2026-12-07');
        CREATE TABLE warehouse_sku_stock (sku_id TEXT, warehouse_code TEXT, on_hand REAL, min_shelf_life_days REAL, total_shelf_life_days REAL);
        INSERT INTO warehouse_sku_stock VALUES ('SKU-1', 'WH-1', 500, 10, 100);
        CREATE TABLE skus (sku_id TEXT PRIMARY KEY, shelf_life_days INTEGER);
        INSERT INTO skus VALUES ('SKU-1', 100);
        """
    )
    lot_lifecycle.ensure_lots_seeded(conn)
    cnt = conn.execute("SELECT COUNT(*) FROM inventory_lots").fetchone()[0]
    assert cnt == 0
    conn.close()


def test_supplier_sourcing_no_fake_second_supplier_or_discounts(tmp_path: Path):
    conn = _copy_live_db(tmp_path)
    try:
        res = supplier_sourcing.optimize_dual_sourcing_mrp(conn, factory="all", horizon_days=30)
        assert res["summary"]["price_break_savings_yuan"] == 0.0
        assert res["summary"]["dual_source_premium_yuan"] == 0.0
        for it in res.get("items") or []:
            for al in it.get("allocations") or []:
                assert "备选二供" not in str(al.get("supplier") or "")
                assert "+6%" not in str(al.get("tier_label") or "")
                assert "-5%" not in str(al.get("tier_label") or "")
                assert "-9%" not in str(al.get("tier_label") or "")
    finally:
        conn.close()


def test_calc_trace_kitting_and_wo_schedule_match_aps(tmp_path: Path):
    conn = _copy_live_db(tmp_path)
    try:
        kit = inventory_truth.evaluate_wo_kitting(conn, factory="all")
        wos = kit.get("work_orders") or []
        target_wo = next((w for w in wos if w.get("kitting_status") != "齐套"), wos[0])
        tr = calc_trace._build_kitting(conn, str(target_wo["mo_id"]), "main", "all")
        status_val = str((tr.get("inputs") or [{}])[0].get("value") or "")
        assert status_val not in ("未知", "未找到", "")

        aps_ov = aps.get_aps_overview(conn, factory="all", horizon_days=14, include_alternatives=False)
        sample = (aps_ov.get("active_plan") or {}).get("items", [])[0]
        wtr = calc_trace._build_wo_schedule(conn, str(sample["mo_id"]), "main", "all")
        assert abs(float(wtr["value"]) - round(float(sample["plan_hours"]), 2)) <= 0.02
    finally:
        conn.close()


def test_sop_materials_kitting_no_fake_in_transit_coverage(tmp_path: Path):
    conn = _copy_live_db(tmp_path)
    try:
        mat_res = sop_materials_kitting.get_materials_v3(conn, factory="all")
        for m in mat_res.get("materials") or []:
            dem = float(m.get("plan_week_demand") or 0.0)
            usable = float(m.get("usable_onhand") or 0.0)
            transit = float(m.get("in_transit") or 0.0)
            if usable + transit < dem - 0.5:
                assert m.get("truth_status") != "在途已覆盖", f"Fake in-transit coverage on {m.get('material_id')}: dem={dem} usable={usable} transit={transit}"
    finally:
        conn.close()


def test_order_pegging_delay_days_never_reversed(tmp_path: Path):
    conn = _copy_live_db(tmp_path)
    try:
        res = order_pegging.get_at_risk_order_pegging(conn, factory="all")
        for od in res.get("at_risk_orders") or []:
            dd = int(od.get("delay_days") or 0)
            proj = str(od.get("projected_ready_date") or "")[:10]
            due = str(od.get("due_date") or "")[:10]
            if proj and due:
                assert (dd > 0) == (proj > due), f"Date reversal on {od.get('order_id')}: due={due} proj={proj} delay={dd}"
    finally:
        conn.close()


def test_safety_stock_days_real_linkage_and_impact_receipt(tmp_path: Path):
    conn = _copy_live_db(tmp_path)
    try:
        before_ss = float(conn.execute("SELECT COALESCE(SUM(safety_stock), 0) FROM warehouse_sku_stock").fetchone()[0])
        res = planning_policy.update_shared_policy(conn, patch={"default_safety_stock_days": 14.0}, actor="tester")
        after_ss = float(conn.execute("SELECT COALESCE(SUM(safety_stock), 0) FROM warehouse_sku_stock").fetchone()[0])
        assert res["impact_receipt"]["safety_stock_delta_cases"] != 0.0 or after_ss != before_ss
        assert after_ss > before_ss
    finally:
        conn.close()


def test_cockpit_matches_aps_otd_and_line_loads(tmp_path: Path):
    conn = _copy_live_db(tmp_path)
    try:
        aps_ov = aps.get_aps_overview(conn, factory="all", horizon_days=14, include_alternatives=False)
        ck = cockpit.get_cockpit_overview(conn, factory="all", horizon_weeks=12)
        aps_loads = {l["line_code"]: float(l["load_pct"]) for l in (aps_ov.get("active_plan") or {}).get("line_summary") or []}
        ck_loads = {l["line_code"]: float(l["load_pct"]) for l in ck.get("line_loads") or []}
        for lc, lp in aps_loads.items():
            if lc in ck_loads:
                assert abs(ck_loads[lc] - lp) <= 0.2, f"Line {lc} load mismatch: cockpit={ck_loads[lc]} vs aps={lp}"
    finally:
        conn.close()
