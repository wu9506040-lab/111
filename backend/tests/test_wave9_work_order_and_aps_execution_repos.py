"""Wave 9 回归测试：工单与 APS 执行域 5 表仓储收口（全库 3-writer 表清零）。"""

from __future__ import annotations

import sqlite3

from backend.app.db.repositories import aps_schedule_repo, work_order_repo
from backend.tests.test_wave0_ratchets import scan_multi_writer_tables


def _make_memory_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE work_orders (
            mo_id TEXT PRIMARY KEY,
            sku_id TEXT,
            sku_name TEXT,
            line_code TEXT,
            line_name TEXT,
            factory_code TEXT,
            plan_qty REAL,
            plan_hours REAL,
            setup_hours REAL,
            net_rate REAL,
            due_date TEXT,
            priority TEXT,
            is_frozen INTEGER DEFAULT 0,
            pinned_start_date TEXT DEFAULT '',
            pinned_start_hour REAL,
            is_locked INTEGER DEFAULT 0,
            station_slot INTEGER DEFAULT 1,
            manual_override_note TEXT DEFAULT '',
            ss_borrow_qty REAL DEFAULT 0,
            ss_replenish_date TEXT DEFAULT ''
        );
        CREATE TABLE aps_wo_interventions (
            mo_id TEXT PRIMARY KEY,
            check_status TEXT DEFAULT '',
            expedite_note TEXT DEFAULT '',
            replenish_warning TEXT DEFAULT '',
            overtime_hours REAL DEFAULT 0,
            override_reason TEXT DEFAULT '',
            updated_by TEXT DEFAULT '',
            updated_at TEXT DEFAULT ''
        );
        CREATE TABLE work_order_reports (
            mo_id TEXT PRIMARY KEY,
            sku_id TEXT,
            sku_name TEXT,
            line_code TEXT,
            line_name TEXT,
            week_start TEXT,
            week_end TEXT,
            plan_hours REAL,
            actual_hours REAL,
            dev_hours REAL,
            plan_qty REAL,
            actual_qty REAL,
            achieve_rate REAL,
            dev_cause TEXT,
            on_time_flag TEXT,
            on_time_label TEXT,
            notes TEXT
        );
        CREATE TABLE aps_constraints (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_name TEXT UNIQUE,
            item_type TEXT,
            value_num REAL,
            unit TEXT,
            description TEXT,
            is_editable INTEGER DEFAULT 1,
            is_enabled INTEGER DEFAULT 1,
            impact_note TEXT
        );
        CREATE TABLE shortage_allocations (
            sku_id TEXT NOT NULL,
            channel_name TEXT NOT NULL,
            priority_rank INTEGER NOT NULL,
            share_pct REAL NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (sku_id, channel_name)
        );
        """
    )
    return conn


def test_wave9_zero_three_plus_writers_and_five_tables_consolidated() -> None:
    counts = scan_multi_writer_tables()
    three_plus = {tbl: sorted(files) for tbl, files in counts.items() if len(files) >= 3}
    assert three_plus == {}, f"全库仍有 >=3 写手的表未收口: {three_plus}"
    for tbl in (
        "work_orders",
        "aps_wo_interventions",
        "work_order_reports",
        "aps_constraints",
        "shortage_allocations",
    ):
        assert tbl not in counts, f"{tbl} 仍存在跨服务直写: {counts.get(tbl)}"
    assert len(counts) <= 28, f"多写表总数未收口至 <=28: {len(counts)}"


def test_wave9_work_order_intervention_and_report_repo_lifecycle() -> None:
    conn = _make_memory_db()
    try:
        # 1. work_orders: upsert DO NOTHING rowcount + reset_unfrozen_pins + ss_borrow + tree delete
        base_row = {
            "mo_id": "MO-W9-001",
            "sku_id": "SKU-1001",
            "sku_name": "沙琪玛 480g",
            "line_code": "L2",
            "line_name": "L2 糕点线",
            "factory_code": "DG",
            "plan_qty": 1000.0,
            "plan_hours": 10.0,
            "setup_hours": 0.5,
            "net_rate": 100.0,
            "due_date": "2026-12-15",
            "priority": "高",
            "is_frozen": 0,
            "pinned_start_date": "2026-12-10",
            "pinned_start_hour": 8.0,
            "is_locked": 1,
            "station_slot": 2,
            "manual_override_note": "钉单测试",
        }
        assert work_order_repo.upsert_work_order(conn, base_row, conflict_update_cols=()) == 1
        assert work_order_repo.upsert_work_order(conn, base_row, conflict_update_cols=()) == 0

        cleared = work_order_repo.reset_unfrozen_pins(conn, factory="DG")
        assert cleared == 1
        r = conn.execute(
            "SELECT pinned_start_date, pinned_start_hour, is_locked, station_slot FROM work_orders WHERE mo_id = 'MO-W9-001'"
        ).fetchone()
        assert r["pinned_start_date"] == ""
        assert r["pinned_start_hour"] is None
        assert r["is_locked"] == 0
        assert r["station_slot"] == 1

        work_order_repo.apply_ss_borrow_on_work_order(
            conn,
            "MO-W9-001",
            plan_qty=800.0,
            plan_hours=8.0,
            borrow_qty=200.0,
            replenish_date="2026-12-20",
            manual_override_note="借用安全库存",
        )
        work_order_repo.apply_ss_borrow_on_work_order(
            conn,
            "MO-W9-001",
            plan_qty=700.0,
            plan_hours=7.0,
            borrow_qty=100.0,
            replenish_date="2026-12-21",
            manual_override_note="二次借用",
        )
        r2 = conn.execute(
            "SELECT plan_qty, ss_borrow_qty, ss_replenish_date FROM work_orders WHERE mo_id = 'MO-W9-001'"
        ).fetchone()
        assert float(r2["plan_qty"]) == 700.0
        assert float(r2["ss_borrow_qty"]) == 300.0
        assert r2["ss_replenish_date"] == "2026-12-21"

        # 2. aps_wo_interventions: full upsert + partial conflict update (preserve check_status) + tree delete
        work_order_repo.upsert_wo_intervention(
            conn,
            {
                "mo_id": "MO-W9-001",
                "check_status": "green",
                "expedite_note": "加急到位",
                "updated_by": "planner",
                "updated_at": "2026-12-10T09:00:00",
            },
        )
        work_order_repo.upsert_wo_intervention(
            conn,
            {
                "mo_id": "MO-W9-001",
                "check_status": "red",
                "replenish_warning": "欠料提醒",
                "updated_by": "planner",
                "updated_at": "2026-12-10T10:00:00",
            },
            conflict_update_cols=("replenish_warning", "updated_by", "updated_at"),
        )
        iv = conn.execute(
            "SELECT check_status, expedite_note, replenish_warning FROM aps_wo_interventions WHERE mo_id = 'MO-W9-001'"
        ).fetchone()
        assert iv["check_status"] == "green"
        assert iv["expedite_note"] == "加急到位"
        assert iv["replenish_warning"] == "欠料提醒"

        child_row = dict(base_row, mo_id="MO-W9-001-B")
        work_order_repo.insert_work_order(conn, child_row)
        work_order_repo.upsert_wo_intervention(
            conn,
            {
                "mo_id": "MO-W9-001-B",
                "check_status": "red",
                "updated_by": "planner",
                "updated_at": "2026-12-10T10:00:00",
            },
        )
        assert work_order_repo.delete_work_order_tree(conn, "MO-W9-001") == 2
        assert work_order_repo.delete_wo_intervention_tree(conn, "MO-W9-001") == 2

        # 3. work_order_reports: upsert + conflict update
        rep = {
            "mo_id": "MO-W9-002",
            "sku_id": "SKU-1001",
            "sku_name": "沙琪玛 480g",
            "line_code": "L2",
            "line_name": "L2 糕点线",
            "week_start": "2026-12-07",
            "week_end": "2026-12-13",
            "plan_hours": 10.0,
            "actual_hours": 9.5,
            "dev_hours": -0.5,
            "plan_qty": 1000.0,
            "actual_qty": 980.0,
            "achieve_rate": 0.98,
            "dev_cause": "正常",
            "on_time_flag": "是",
            "on_time_label": "准时",
            "notes": "首次报工",
        }
        work_order_repo.upsert_work_order_report(conn, rep)
        rep2 = dict(rep, actual_qty=1000.0, achieve_rate=1.0, notes="二次更新")
        work_order_repo.upsert_work_order_report(
            conn,
            rep2,
            conflict_update_cols=("actual_qty", "achieve_rate", "notes"),
        )
        rr = conn.execute(
            "SELECT actual_qty, achieve_rate, notes FROM work_order_reports WHERE mo_id = 'MO-W9-002'"
        ).fetchone()
        assert float(rr["actual_qty"]) == 1000.0
        assert rr["notes"] == "二次更新"
    finally:
        conn.close()


def test_wave9_aps_constraints_and_shortage_allocations_repo_lifecycle() -> None:
    conn = _make_memory_db()
    try:
        # 1. aps_constraints: doc upsert + COALESCE preserve + mirror upsert
        assert (
            aps_schedule_repo.upsert_constraint_from_doc(
                conn,
                "W9测试约束",
                value_num=12.5,
                is_enabled=True,
                description="来自文档测试",
                impact_note="doc-1",
            )
            == "inserted"
        )
        assert (
            aps_schedule_repo.upsert_constraint_from_doc(
                conn,
                "W9测试约束",
                value_num=None,
                is_enabled=False,
                description="忽略",
                impact_note="doc-2",
            )
            == "updated"
        )
        c1 = conn.execute(
            "SELECT value_num, is_enabled, impact_note FROM aps_constraints WHERE item_name = 'W9测试约束'"
        ).fetchone()
        assert float(c1["value_num"]) == 12.5
        assert int(c1["is_enabled"]) == 0
        assert c1["impact_note"] == "doc-2"

        assert (
            aps_schedule_repo.upsert_constraint_mirror(
                conn,
                "W9镜像约束",
                item_type="硬约束",
                value_num=3.0,
                unit="天",
                description="锁定期",
                impact_note="mirror-1",
            )
            == "inserted"
        )
        assert (
            aps_schedule_repo.upsert_constraint_mirror(
                conn,
                "W9镜像约束",
                item_type="硬约束",
                value_num=5.0,
                unit="天",
                description="锁定期更新",
                impact_note="mirror-2",
            )
            == "updated"
        )
        c2 = conn.execute(
            "SELECT value_num, description, impact_note FROM aps_constraints WHERE item_name = 'W9镜像约束'"
        ).fetchone()
        assert float(c2["value_num"]) == 5.0
        assert c2["description"] == "锁定期更新"

        # 2. shortage_allocations: upsert + atomic replace per SKU
        aps_schedule_repo.upsert_shortage_allocation(
            conn,
            sku_id="*",
            channel_name="KA商超",
            priority_rank=1,
            share_pct=50.0,
            updated_at="2026-12-10T08:00:00",
        )
        aps_schedule_repo.upsert_shortage_allocation(
            conn,
            sku_id="*",
            channel_name="KA商超",
            priority_rank=1,
            share_pct=60.0,
            updated_at="2026-12-10T09:00:00",
        )
        sa = conn.execute(
            "SELECT share_pct FROM shortage_allocations WHERE sku_id = '*' AND channel_name = 'KA商超'"
        ).fetchone()
        assert float(sa["share_pct"]) == 60.0

        n = aps_schedule_repo.replace_shortage_allocations_for_sku(
            conn,
            "SKU-1001",
            [("KA商超", 1, 70.0), ("电商", 2, 30.0)],
            updated_at="2026-12-10T10:00:00",
        )
        assert n == 2
        rows = conn.execute(
            "SELECT channel_name, share_pct FROM shortage_allocations WHERE sku_id = 'SKU-1001' ORDER BY priority_rank"
        ).fetchall()
        assert [(r["channel_name"], float(r["share_pct"])) for r in rows] == [("KA商超", 70.0), ("电商", 30.0)]
    finally:
        conn.close()
