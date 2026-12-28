"""Wave 5 架构演进回归：产能与产线日历三表仓储收口。

验证：
1. production_lines / line_weekly_calendar / downtime_events 在 backend/app/services/ 下均已 0 多写；
2. capacity_repo 对三张表的列名白名单校验、物理产能 1.15x 理论上限不变量、
   历史周历保护（from_week 边界）、并行工位单调扩展以及停机事件全生命周期操作均严格成立。
"""

from __future__ import annotations

import sqlite3

import pytest

from backend.app.db.repositories import capacity_repo
from backend.tests.test_wave0_ratchets import scan_multi_writer_tables


def _make_memory_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE production_lines (
            line_code TEXT PRIMARY KEY,
            line_name TEXT,
            factory_code TEXT,
            category TEXT,
            shift_text TEXT,
            workdays_per_wk INTEGER,
            hours_per_day REAL,
            weekly_hours REAL,
            std_rate REAL,
            eff_ratio REAL,
            net_rate REAL,
            changeover_min REAL,
            status TEXT,
            notes TEXT,
            continuous_ops INTEGER DEFAULT 0,
            rest_weekday INTEGER DEFAULT 6,
            parallel_stations INTEGER DEFAULT 1
        );
        CREATE TABLE line_weekly_calendar (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            factory_code TEXT,
            line_code TEXT,
            line_name TEXT,
            week_start TEXT,
            week_end TEXT,
            shift_text TEXT,
            hours_per_day REAL,
            base_workdays INTEGER,
            holiday_off_days INTEGER,
            actual_workdays INTEGER,
            planned_downtime_h REAL,
            unplanned_down_h REAL,
            available_hours REAL,
            std_rate REAL,
            eff_ratio REAL,
            net_rate REAL,
            theoretical_cap REAL,
            effective_cap REAL,
            month_key TEXT,
            notes TEXT,
            UNIQUE(line_code, week_start)
        );
        CREATE TABLE downtime_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id TEXT UNIQUE,
            line_code TEXT,
            line_name TEXT,
            factory_code TEXT,
            down_type TEXT,
            start_date TEXT,
            end_date TEXT,
            impact_h REAL,
            reason TEXT,
            is_planned TEXT,
            approver TEXT,
            notes TEXT,
            event_category TEXT,
            status TEXT,
            degraded_speed_pct INTEGER,
            source TEXT
        );
        """
    )
    return conn


def test_wave5_capacity_triad_zero_multi_writer_in_services() -> None:
    mw = scan_multi_writer_tables()
    for tbl in ("production_lines", "line_weekly_calendar", "downtime_events"):
        assert tbl not in mw, f"{tbl} 仍存在多服务直写: {mw.get(tbl)}"


def test_capacity_repo_production_lines_crud_and_whitelist() -> None:
    conn = _make_memory_db()
    capacity_repo.insert_line(
        conn,
        line_code="L99",
        line_name="测试产线",
        factory_code="DG",
        category="糖果",
        shift_text="08:00-20:00",
        workdays_per_wk=6,
        hours_per_day=12.0,
        weekly_hours=72.0,
        std_rate=120.0,
        eff_ratio=0.85,
        net_rate=102.0,
        changeover_min=30.0,
    )
    with pytest.raises(ValueError, match="非法列名"):
        capacity_repo.update_line_fields(conn, "L99", {"bad_col": 123})

    capacity_repo.add_line_hours(conn, "L99", 2.0, 12.0)
    capacity_repo.ensure_min_parallel_stations(conn, "L99", 3)
    capacity_repo.ensure_min_parallel_stations(conn, "L99", 2)  # 不应降回 2
    row = conn.execute("SELECT * FROM production_lines WHERE line_code = 'L99'").fetchone()
    assert row["hours_per_day"] == pytest.approx(14.0)
    assert row["weekly_hours"] == pytest.approx(84.0)
    assert row["parallel_stations"] == 3

    assert capacity_repo.delete_line(conn, "L99") == 1
    assert conn.execute("SELECT 1 FROM production_lines WHERE line_code = 'L99'").fetchone() is None


def test_capacity_repo_calendar_future_guard_and_physics_floor() -> None:
    conn = _make_memory_db()
    for wk, we in [("2026-11-30", "2026-12-06"), ("2026-12-07", "2026-12-13")]:
        capacity_repo.insert_calendar_week_if_missing(
            conn,
            factory_code="DG",
            line_code="L1",
            line_name="L1 糖果线",
            week_start=wk,
            week_end=we,
            shift_text="常规班 12h×6天",
            hours_per_day=12.0,
            base_workdays=6,
            actual_workdays=6,
            available_hours=72.0,
            std_rate=120.0,
            eff_ratio=0.85,
            net_rate=100.0,
            theoretical_cap=7500.0,
            effective_cap=7200.0,
            month_key=wk[:7],
        )

    # 仅更新 2026-12-07 及以后周历，历史周 2026-11-30 应冻结不变
    capacity_repo.update_line_calendar_rate(
        conn,
        "L1",
        net_rate=110.0,
        eff_ratio=0.92,
        from_week="2026-12-07",
        enforce_theoretical_floor=True,
    )
    past = conn.execute("SELECT * FROM line_weekly_calendar WHERE week_start = '2026-11-30'").fetchone()
    curr = conn.execute("SELECT * FROM line_weekly_calendar WHERE week_start = '2026-12-07'").fetchone()
    assert past["net_rate"] == pytest.approx(100.0)
    assert curr["net_rate"] == pytest.approx(110.0)
    assert curr["effective_cap"] == pytest.approx(7920.0)
    assert curr["theoretical_cap"] == pytest.approx(round(7920.0 * 1.15, 1))

    # 全表 1.15x 理论上限兜底（修正历史行 7500 < 7200*1.15=8280）
    capacity_repo.enforce_global_theoretical_cap_floor(conn, floor_multiplier=1.15)
    past2 = conn.execute("SELECT theoretical_cap FROM line_weekly_calendar WHERE week_start = '2026-11-30'").fetchone()
    assert past2["theoretical_cap"] == pytest.approx(8280.0)


def test_capacity_repo_downtime_lifecycle_and_whitelist() -> None:
    conn = _make_memory_db()
    dt_id = capacity_repo.insert_downtime_event(
        conn,
        {
            "event_id": "DT-TEST-01",
            "line_code": "L2",
            "down_type": "突发故障",
            "start_date": "2026-12-09",
            "end_date": "2026-12-09",
            "impact_h": 4.0,
            "reason": "测试",
            "status": "active",
        },
    )
    assert dt_id > 0

    with pytest.raises(ValueError, match="非法列名"):
        capacity_repo.update_downtime_fields(conn, dt_id, {"ghost_col": "x"})

    assert capacity_repo.update_downtime_fields(conn, dt_id, {"impact_h": 2.5, "status": "recovered"}) == 1
    row = conn.execute("SELECT impact_h, status FROM downtime_events WHERE id = ?", (dt_id,)).fetchone()
    assert row["impact_h"] == pytest.approx(2.5)
    assert row["status"] == "recovered"

    assert capacity_repo.delete_test_downtime_events(conn) == 1
    assert conn.execute("SELECT COUNT(*) FROM downtime_events").fetchone()[0] == 0
