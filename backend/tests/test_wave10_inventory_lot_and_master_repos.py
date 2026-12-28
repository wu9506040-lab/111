"""Wave 10 回归测试：库存/批次/DRP/仓配与主数据支撑 9 表仓储收口（28 -> 19）。"""

from __future__ import annotations

import sqlite3

from backend.app.db.repositories import capacity_repo, inventory_repo, mfg_engineering_repo, sku_repo
from backend.tests.test_wave0_ratchets import scan_multi_writer_tables


def _make_memory_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE skus (sku_id TEXT PRIMARY KEY, factory_code TEXT);
        INSERT INTO skus VALUES ('SKU-1001', 'DG');
        CREATE TABLE inventory_lots (
            lot_id TEXT PRIMARY KEY,
            sku_id TEXT,
            warehouse_code TEXT,
            lot_no TEXT,
            mfg_date TEXT,
            expire_date TEXT,
            qty REAL,
            qc_status TEXT,
            release_available_at TEXT,
            source_mo TEXT,
            notes TEXT,
            created_at TEXT,
            updated_at TEXT
        );
        CREATE TABLE finished_goods_batches (
            batch_no TEXT PRIMARY KEY,
            sku_id TEXT,
            sku_name TEXT,
            mo_id TEXT,
            line_code TEXT,
            warehouse_code TEXT,
            production_date TEXT,
            expiry_date TEXT,
            total_shelf_life_days INTEGER,
            qty REAL,
            remaining_qty REAL,
            status TEXT,
            qa_release_at TEXT,
            qa_checked_at TEXT,
            created_at TEXT,
            updated_at TEXT
        );
        CREATE TABLE drp_transit_orders (
            transit_id TEXT PRIMARY KEY,
            proposal_id TEXT,
            route_id TEXT,
            sku_id TEXT,
            sku_name TEXT,
            from_warehouse_code TEXT,
            to_warehouse_code TEXT,
            qty REAL,
            transit_days INTEGER,
            ship_date TEXT,
            eta_date TEXT,
            status TEXT,
            freight_yuan REAL,
            actor TEXT,
            created_at TEXT,
            received_at TEXT,
            received_by TEXT
        );
        CREATE TABLE safety_stock_schedules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sku_id TEXT,
            warehouse_code TEXT,
            safety_stock_qty REAL,
            red_min_qty REAL,
            yellow_reorder_qty REAL,
            green_max_qty REAL,
            effective_from TEXT,
            effective_to TEXT,
            source TEXT DEFAULT 'manual',
            calc_json TEXT DEFAULT '',
            expires_at TEXT DEFAULT '',
            reason TEXT DEFAULT '',
            actor TEXT DEFAULT '',
            created_at TEXT DEFAULT ''
        );
        CREATE TABLE warehouses (
            warehouse_code TEXT PRIMARY KEY,
            warehouse_name TEXT,
            role TEXT,
            region TEXT,
            capacity_cases REAL,
            freight_per_truck REAL,
            cases_per_truck REAL,
            is_active INTEGER DEFAULT 1
        );
        CREATE TABLE customer_shelf_life_rules (
            rule_id TEXT PRIMARY KEY,
            customer_name TEXT,
            channel TEXT,
            min_accept_pct REAL,
            qa_hold_hours REAL,
            priority INTEGER,
            notes TEXT,
            updated_at TEXT
        );
        CREATE TABLE material_alternates (
            material_id TEXT PRIMARY KEY,
            alt_material_id TEXT,
            alt_material_name TEXT,
            supplier TEXT,
            available_qty REAL,
            unit TEXT,
            conversion_ratio REAL,
            cost_delta_pct REAL,
            is_enabled INTEGER DEFAULT 0,
            approved_by TEXT,
            updated_at TEXT
        );
        CREATE TABLE shifts_calendar (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_type TEXT,
            name TEXT,
            time_span TEXT,
            scope TEXT,
            overtime_ok TEXT,
            status TEXT,
            notes TEXT
        );
        CREATE TABLE sku_unit_conversions (
            sku_id TEXT NOT NULL,
            unit_name TEXT NOT NULL,
            factor_to_base REAL NOT NULL,
            is_base INTEGER DEFAULT 0,
            notes TEXT DEFAULT '',
            updated_at TEXT DEFAULT '',
            PRIMARY KEY (sku_id, unit_name)
        );
        """
    )
    return conn


def test_wave10_nine_tables_consolidated_and_ratchet_at_19() -> None:
    counts = scan_multi_writer_tables()
    for tbl in (
        "inventory_lots",
        "finished_goods_batches",
        "drp_transit_orders",
        "safety_stock_schedules",
        "warehouses",
        "customer_shelf_life_rules",
        "material_alternates",
        "shifts_calendar",
        "sku_unit_conversions",
    ):
        assert tbl not in counts, f"{tbl} 仍存在跨服务直写: {counts.get(tbl)}"
    assert len(counts) <= 19, f"多写表总数未收口至 <=19: {len(counts)}"


def test_wave10_inventory_lot_batch_drp_ss_wh_shelf_life_lifecycle() -> None:
    conn = _make_memory_db()
    try:
        # 1. inventory_lots
        assert inventory_repo.insert_inventory_lot_filtered(
            conn,
            {
                "lot_id": "LOT-W10-1",
                "lot_no": "LOT-W10-1",
                "sku_id": "SKU-1001",
                "warehouse_code": "WH-DG",
                "mfg_date": "2026-12-07",
                "expire_date": "2027-06-07",
                "qty": 500.0,
                "qc_status": "qc_hold",
                "source_mo": "MO-1",
                "nonexistent_col": "ignored",
            },
        )
        assert inventory_repo.release_inventory_lot(
            conn, "LOT-W10-1", release_available_at="2026-12-08", updated_at="2026-12-08T10:00:00"
        ) == 1
        assert conn.execute("SELECT qc_status FROM inventory_lots WHERE lot_id='LOT-W10-1'").fetchone()["qc_status"] == "released"

        # 2. finished_goods_batches
        b = {
            "batch_no": "B-W10-1", "sku_id": "SKU-1001", "sku_name": "沙琪玛", "mo_id": "MO-1",
            "line_code": "L2", "warehouse_code": "WH-DG", "production_date": "2026-12-07",
            "expiry_date": "2027-06-07", "total_shelf_life_days": 180, "qty": 300.0,
            "remaining_qty": 300.0, "status": "待检", "qa_release_at": "2026-12-08",
            "qa_checked_at": "", "created_at": "2026-12-07", "updated_at": "2026-12-07",
        }
        inventory_repo.insert_fg_batch(conn, b)
        inventory_repo.update_fg_batch_qa(conn, "B-W10-1", status="已放行", remaining_qty=300.0, qa_checked_at="2026-12-08", updated_at="2026-12-08")
        inventory_repo.update_fg_batch_remaining(conn, "B-W10-1", remaining_qty=120.0, status="已放行", updated_at="2026-12-09")
        assert float(conn.execute("SELECT remaining_qty FROM finished_goods_batches WHERE batch_no='B-W10-1'").fetchone()["remaining_qty"]) == 120.0

        # 3. drp_transit_orders
        tr = {
            "transit_id": "TRN-W10-1", "proposal_id": "P-1", "route_id": "WH-DG->WH-SH",
            "sku_id": "SKU-1001", "sku_name": "沙琪玛", "from_warehouse_code": "WH-DG",
            "to_warehouse_code": "WH-SH", "qty": 200.0, "transit_days": 2,
            "ship_date": "2026-12-07", "eta_date": "2026-12-09", "status": "in_transit",
            "freight_yuan": 1200.0, "actor": "planner", "created_at": "2026-12-07",
        }
        inventory_repo.upsert_drp_transit_order(conn, tr)
        assert inventory_repo.mark_drp_transit_received(conn, "TRN-W10-1", received_at="2026-12-09", received_by="wh_mgr") == 1
        assert conn.execute("SELECT status FROM drp_transit_orders WHERE transit_id='TRN-W10-1'").fetchone()["status"] == "received"

        # 4. safety_stock_schedules
        inventory_repo.replace_manual_ss_schedule(
            conn, sku_id="SKU-1001", warehouse_code="WH-DG", safety_stock_qty=400.0,
            red_min_qty=200.0, yellow_reorder_qty=400.0, green_max_qty=600.0,
            effective_from="2026-12-01", effective_to="2026-12-05", calc_json="{}",
            expires_at="2026-12-05", reason="过期测试", actor="planner", created_at="2026-12-01",
        )
        assert inventory_repo.delete_expired_manual_ss_schedules(conn, "2026-12-07") == 1

        # 5. warehouses
        inventory_repo.upsert_warehouse(
            conn, warehouse_code="WH-W10", warehouse_name="测试仓", role="RDC", region="华南",
            capacity_cases=5000.0, freight_per_truck=8000.0, cases_per_truck=1500.0, is_active=1,
        )
        assert inventory_repo.update_warehouse_capacity(conn, "WH-W10", 6500.0) == 1
        assert inventory_repo.delete_warehouse(conn, "WH-W10") == 1

        # 6. customer_shelf_life_rules
        inventory_repo.upsert_customer_shelf_life_rule(
            conn, rule_id="R-W10", customer_name="山姆", channel="KA", min_accept_pct=66.7,
            qa_hold_hours=24.0, priority=1, notes="测试", updated_at="2026-12-07",
        )
        assert inventory_repo.delete_customer_shelf_life_rule(conn, "R-W10") == 1
    finally:
        conn.close()


def test_wave10_material_alternates_shifts_and_unit_conversions_lifecycle() -> None:
    conn = _make_memory_db()
    try:
        # 1. material_alternates
        mfg_engineering_repo.insert_material_alternate_ignore(
            conn, material_id="M-001", alt_material_id="M-001-ALT", alt_material_name="替代白糖",
            supplier="S1", available_qty=100.0, unit="kg", conversion_ratio=1.0,
            cost_delta_pct=2.0, approved_by="QA", updated_at="2026-12-07", is_enabled=0,
        )
        assert mfg_engineering_repo.set_material_alternate_enabled(conn, "M-001", enabled=True, updated_at="2026-12-08") == 1
        assert mfg_engineering_repo.deduct_material_alternate_qty(conn, "M-001", 35.5, updated_at="2026-12-08") == 1
        r = conn.execute("SELECT is_enabled, available_qty FROM material_alternates WHERE material_id='M-001'").fetchone()
        assert int(r["is_enabled"]) == 1 and float(r["available_qty"]) == 64.5

        # 2. shifts_calendar
        sid = capacity_repo.insert_shift_item(
            conn, item_type="班次", name="白班12h", time_span="08:00-20:00",
            scope="全厂", overtime_ok="是", status="生效", notes="",
        )
        assert sid > 0
        assert capacity_repo.update_shift_item(
            conn, sid, item_type="班次", name="白班12h", time_span="08:00-20:00",
            scope="DG", overtime_ok="是", status="生效", notes="updated",
        ) == 1
        assert capacity_repo.delete_shift_item(conn, sid) == 1

        # 3. sku_unit_conversions
        sku_repo.insert_unit_conversion_ignore(
            conn, sku_id="SKU-1001", unit_name="箱", factor_to_base=1.0, is_base=1, notes="基础", updated_at="2026-12-07"
        )
        sku_repo.upsert_unit_conversion(
            conn, sku_id="SKU-1001", unit_name="托", factor_to_base=50.0, is_base=0, notes="整托", updated_at="2026-12-08"
        )
        assert sku_repo.replace_unit_conversions_for_sku(
            conn, "SKU-1001", [{"unit_name": "箱", "factor_to_base": 1.0, "is_base": 1, "notes": "基础"}], updated_at="2026-12-09"
        ) == 1
        assert sku_repo.delete_unit_conversion(conn, "SKU-1001", "箱") == 1
    finally:
        conn.close()
