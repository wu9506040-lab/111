"""Phase 1 stability gates: MPS preview NameError, CP-SAT windowed recursion, APS 12h midnight invariant."""

from __future__ import annotations

import shutil
import sqlite3
import time
from datetime import date
from pathlib import Path

from backend.app.services import aps, aps_cpsat, sop_mps_and_safety_stock

REPO_ROOT = Path(__file__).resolve().parents[2]
LIVE_DB = REPO_ROOT / "var" / "platform.db"


def _copy_live_db(tmp_path: Path) -> sqlite3.Connection:
    assert LIVE_DB.exists(), f"Missing live DB for stability gate: {LIVE_DB}"
    dst = tmp_path / "platform_phase1.db"
    shutil.copy2(LIVE_DB, dst)
    conn = sqlite3.connect(str(dst))
    conn.row_factory = sqlite3.Row
    return conn


def test_mps_preview_no_nameerror_and_fast(tmp_path: Path):
    conn = _copy_live_db(tmp_path)
    try:
        for fac in ("all", "DG"):
            t0 = time.perf_counter()
            res = sop_mps_and_safety_stock.preview_mps_work_orders(conn, factory=fac, horizon_weeks=2)
            elapsed = time.perf_counter() - t0
            assert isinstance(res.get("items"), list)
            assert elapsed < 1.5, f"MPS preview ({fac}) too slow: {elapsed:.2f}s >= 1.5s"
    finally:
        conn.close()


def test_cpsat_windowed_recursion_no_as_of_date_nameerror():
    jobs = [
        {
            "mo_id": f"MO-{i:03d}",
            "sku_id": f"SKU-{1000 + (i % 5)}",
            "plan_qty": 200.0,
            "plan_hours": 2.0,
            "due_date": f"2026-12-{10 + (i % 10):02d}",
            "is_frozen": False,
        }
        for i in range(20)
    ]
    out, meta = aps_cpsat.optimize_line_order_cpsat(
        jobs,
        line_code="L1",
        asym_map={},
        week_start=date(2026, 12, 7),
        hours_per_day=12.0,
        workdays_per_wk=6,
        time_limit_sec=1.5,
    )
    assert len(out) == 20
    assert meta.get("solver") == "ortools_cpsat_windowed"


def test_aps_12h_day_shift_zero_midnight_overflow(tmp_path: Path):
    conn = _copy_live_db(tmp_path)
    try:
        for opt_chg in (False, True):
            ov = aps.get_aps_overview(
                conn,
                factory="all",
                horizon_days=14,
                include_alternatives=False,
                optimize_changeover=opt_chg,
            )
            bad_mid: list[tuple[str, str, float, str, str, str]] = []
            overlaps: list[tuple[str, str, int, float, float, str]] = []
            mat = ov.get("daily_calendar_matrix") or {}
            assert mat, "daily_calendar_matrix should not be empty"
            for lc, days in mat.items():
                for d in days:
                    cap_h = float(d.get("cap_hours") or 0.0)
                    prev_end: dict[int, float] = {}
                    for sl in d.get("slices") or []:
                        sc = str(sl.get("start_clock") or "")
                        ec = str(sl.get("end_clock") or "")
                        if cap_h <= 12.5 and ("次日" in sc or "次日" in ec):
                            bad_mid.append((lc, str(d["plan_date"]), cap_h, sc, ec, str(sl.get("mo_id") or "")))
                        slot = int(sl.get("station_slot") or 1)
                        sh = float(sl.get("start_hour") or 0.0)
                        eh = float(sl.get("end_hour") or 0.0)
                        if slot in prev_end and sh < prev_end[slot] - 0.05:
                            overlaps.append((lc, str(d["plan_date"]), slot, prev_end[slot], sh, str(sl.get("mo_id") or "")))
                        prev_end[slot] = max(prev_end.get(slot, 0.0), eh)
            assert not bad_mid, f"12h midnight overflow (opt_chg={opt_chg}): {bad_mid[:5]}"
            assert not overlaps, f"same-slot overlap (opt_chg={opt_chg}): {overlaps[:5]}"
    finally:
        conn.close()
