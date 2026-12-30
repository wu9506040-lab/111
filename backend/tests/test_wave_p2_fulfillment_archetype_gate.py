"""Wave P2 Gate: 混合生产与履约原型（MTS/MTO/ATO/ETO + 解耦点 + 联副产 + 替代/委外路由）6 组验证。"""

from __future__ import annotations

import sqlite3
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from backend.app.db.connection import db_session
from backend.app.db.migrations import ensure_v15_4_fulfillment_archetype_schema
from backend.app.main import app
from backend.app.services import fulfillment_archetype, master_data


def _make_mem_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE processes (process_code TEXT PRIMARY KEY, process_name TEXT, category TEXT DEFAULT '', default_rate REAL DEFAULT 100.0, process_eff_factor REAL DEFAULT 1.0, updated_at TEXT DEFAULT '');
        CREATE TABLE production_lines (line_code TEXT PRIMARY KEY, line_name TEXT, factory_code TEXT, net_rate REAL DEFAULT 100.0, status TEXT DEFAULT '启用');
        CREATE TABLE process_line_compat (process_code TEXT, line_code TEXT, priority INTEGER DEFAULT 1, eff_factor REAL DEFAULT 1.0, is_enabled INTEGER DEFAULT 1, PRIMARY KEY (process_code, line_code));
        CREATE TABLE skus (sku_id TEXT PRIMARY KEY, sku_name TEXT, main_line TEXT DEFAULT '', factory_code TEXT DEFAULT 'F1', primary_process_code TEXT DEFAULT '', fulfillment_mode TEXT DEFAULT 'MTS', is_decoupling_point INTEGER DEFAULT 0);
        CREATE TABLE sku_line_rates (sku_id TEXT, line_code TEXT, net_rate REAL DEFAULT 100.0, eff_factor REAL DEFAULT 1.0, is_primary INTEGER DEFAULT 0, is_enabled INTEGER DEFAULT 1, process_code TEXT DEFAULT '', sku_maturity_factor REAL DEFAULT 1.0, PRIMARY KEY (sku_id, line_code));
        CREATE TABLE bom_items (id INTEGER PRIMARY KEY AUTOINCREMENT, sku_id TEXT, material_id TEXT, usage_per_unit REAL DEFAULT 1.0);
        CREATE TABLE finished_goods_inventory (sku_id TEXT PRIMARY KEY, on_hand REAL DEFAULT 0.0, in_transit REAL DEFAULT 0.0);
        CREATE TABLE warehouse_sku_stock (warehouse_code TEXT, sku_id TEXT, on_hand REAL DEFAULT 0.0, in_transit REAL DEFAULT 0.0);
        CREATE TABLE bom_outputs (id INTEGER PRIMARY KEY AUTOINCREMENT, parent_sku_id TEXT, output_sku_id TEXT, output_type TEXT DEFAULT 'co_product', yield_ratio REAL DEFAULT 0.1, cost_alloc_ratio REAL DEFAULT 0.0, notes TEXT DEFAULT '', updated_at TEXT DEFAULT '', UNIQUE(parent_sku_id, output_sku_id));
        CREATE TABLE routing_operations (id INTEGER PRIMARY KEY AUTOINCREMENT, sku_id TEXT, op_seq INTEGER DEFAULT 1, op_name TEXT DEFAULT '', line_code TEXT DEFAULT '', process_code TEXT DEFAULT '', std_rate REAL DEFAULT 100.0, wait_after_hours REAL DEFAULT 0.0, routing_group_id TEXT DEFAULT 'PRIMARY', is_subcontract INTEGER DEFAULT 0, vendor_code TEXT DEFAULT '', subcontract_lead_days INTEGER DEFAULT 0, unit_subcontract_fee REAL DEFAULT 0.0);
        """
    )
    return conn


def test_case_1_mixed_mts_mto_ato_and_decoupling_point():
    conn = _make_mem_db()
    conn.executemany(
        "INSERT INTO skus (sku_id, sku_name, fulfillment_mode, is_decoupling_point) VALUES (?,?,?,?)",
        [("SEMI-1", "通用白坯", "ATO", 1), ("FG-ATO", "定制礼盒", "ATO", 0)],
    )
    conn.execute("INSERT INTO bom_items (sku_id, material_id, usage_per_unit) VALUES ('FG-ATO', 'SEMI-1', 2.0)")
    conn.execute("INSERT INTO finished_goods_inventory (sku_id, on_hand, in_transit) VALUES ('SEMI-1', 100.0, 20.0)")

    # MTS: max(forecast, order) + safety - stock
    mts = fulfillment_archetype.compute_archetype_requirement(
        mode="MTS", is_decoupling_point=False, forecast_qty=500, actual_order_qty=100, safety_stock=200, on_hand=100, in_transit=0, open_mo=0
    )
    assert mts["gross_requirement_qty"] == 500.0 and mts["effective_safety_stock"] == 200.0 and mts["net_gap"] == 600.0

    # MTO: zero forecast drive, zero safety buffer
    mto = fulfillment_archetype.compute_archetype_requirement(
        mode="MTO", is_decoupling_point=False, forecast_qty=900, actual_order_qty=120, safety_stock=300, on_hand=20, in_transit=0, open_mo=0
    )
    assert mto["gross_requirement_qty"] == 120.0 and mto["effective_safety_stock"] == 0.0 and mto["net_gap"] == 100.0

    # ATO final assembly pulls from orders only; decoupling semi-finished buffers via MTS
    ato_fg = fulfillment_archetype.compute_archetype_requirement(
        mode="ATO", is_decoupling_point=False, forecast_qty=600, actual_order_qty=150, safety_stock=80, on_hand=0, in_transit=0, open_mo=0
    )
    assert ato_fg["gross_requirement_qty"] == 150.0 and ato_fg["effective_safety_stock"] == 0.0
    ato_dp = fulfillment_archetype.compute_archetype_requirement(
        mode="ATO", is_decoupling_point=True, forecast_qty=400, actual_order_qty=100, safety_stock=80, on_hand=100, in_transit=0, open_mo=0
    )
    assert ato_dp["gross_requirement_qty"] == 400.0 and ato_dp["effective_safety_stock"] == 80.0 and ato_dp["net_gap"] == 380.0

    # ATO decoupling stock check (need 100 * 2 = 200, available 120 -> shortage 80)
    dec = fulfillment_archetype.evaluate_ato_decoupling_supply(conn, "FG-ATO", 100.0)
    assert dec["has_decoupling_parent"] is True and dec["semi_required_qty"] == 200.0 and dec["semi_available_qty"] == 120.0 and dec["semi_shortage_qty"] == 80.0


def test_case_2_coproduct_supply_credit():
    conn = _make_mem_db()
    conn.execute("INSERT INTO bom_outputs (parent_sku_id, output_sku_id, output_type, yield_ratio, cost_alloc_ratio) VALUES ('SKU-P', 'SKU-CO', 'co_product', 0.25, 0.2)")
    credits = fulfillment_archetype.aggregate_coproduct_supply_credits(conn, {"SKU-P": 1000.0})
    assert credits["SKU-CO"] == 250.0
    req = fulfillment_archetype.compute_archetype_requirement(
        mode="MTS", is_decoupling_point=False, forecast_qty=400, actual_order_qty=0, safety_stock=50, on_hand=100, in_transit=0, open_mo=0, coproduct_credit_qty=credits["SKU-CO"]
    )
    assert req["net_gap"] == 100.0  # 400 + 50 - 100 - 250


def test_case_3_alternative_and_subcontract_routing():
    conn = _make_mem_db()
    conn.execute("INSERT INTO processes (process_code, process_name, default_rate, process_eff_factor) VALUES ('P-MILL', '铣削', 100.0, 1.0)")
    conn.execute("INSERT INTO production_lines (line_code, line_name, factory_code, net_rate) VALUES ('M1', '铣床1', 'F1', 100.0)")
    conn.execute("INSERT INTO process_line_compat (process_code, line_code, priority, eff_factor, is_enabled) VALUES ('P-MILL', 'M1', 1, 1.0, 1)")
    conn.executemany(
        "INSERT INTO routing_operations (sku_id, op_seq, op_name, line_code, process_code, std_rate, routing_group_id, is_subcontract, vendor_code, subcontract_lead_days, unit_subcontract_fee) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        [
            ("PART-1", 1, "厂内精铣", "M1", "P-MILL", 100.0, "PRIMARY", 0, "", 0, 0.0),
            ("PART-1", 1, "委外精铣", "", "", 100.0, "SUBCON-1", 1, "V-EXT", 5, 18.5),
        ],
    )
    res = fulfillment_archetype.list_sku_routing_alternatives(conn, "PART-1")
    assert res["primary_group"] == "PRIMARY" and len(res["routes"]) == 2
    sub = next(r for r in res["routes"] if r["routing_group_id"] == "SUBCON-1")
    assert sub["has_subcontract"] is True and sub["total_subcontract_lead_days"] == 5 and sub["total_subcontract_fee_per_unit"] == 18.5


def test_case_4_and_6_live_zero_drift_migration_and_422_validation():
    with db_session() as conn:
        ensure_v15_4_fulfillment_archetype_schema(conn)
        cnt_mts = int(conn.execute("SELECT COUNT(*) FROM skus WHERE COALESCE(fulfillment_mode, 'MTS') = 'MTS'").fetchone()[0])
        assert cnt_mts > 0
        with pytest.raises(ValueError, match="非法履约模式"):
            master_data.upsert_sku(conn, {"sku_id": "BAD-MODE", "sku_name": "X", "factory_code": "DG", "fulfillment_mode": "INVALID"})
        with pytest.raises(ValueError, match="不能与主产品相同"):
            master_data.upsert_bom_output(conn, {"parent_sku_id": "SKU-1001", "output_sku_id": "SKU-1001", "yield_ratio": 0.2})

    client = TestClient(app)
    assert client.post("/api/v1/master-data/bom-outputs", json={"parent_sku_id": "SKU-1001", "output_sku_id": "SKU-1002", "yield_ratio": 0.2}).status_code == 401
    with patch(
        "backend.app.api.auth_guard.resolve_request_user",
        return_value={"user_id": "TEST", "username": "admin", "display_name": "管理员", "role": "管理层", "authenticated": True},
    ):
        assert client.post("/api/v1/master-data/skus", json={"sku_id": "BAD-MODE", "sku_name": "X", "factory_code": "DG", "fulfillment_mode": "BOGUS"}).status_code == 422
        assert client.post("/api/v1/master-data/bom-outputs", json={"parent_sku_id": "SKU-1001", "output_sku_id": "NO-SUCH-SKU", "yield_ratio": 0.2}).status_code == 422
        assert client.post("/api/v1/master-data/bom-outputs", json={"parent_sku_id": "SKU-1001", "output_sku_id": "SKU-1002", "yield_ratio": -0.1}).status_code == 422
        assert client.put("/api/v1/master-data/routings/SKU-1002", json={"operations": [
            {"op_seq": 1, "op_name": "厂内烘焙", "process_code": "PROC-GIFT", "line_code": "L4", "routing_group_id": "PRIMARY"},
            {"op_seq": 1, "op_name": "委外礼盒装", "process_code": "", "line_code": "", "routing_group_id": "SUBCON-1", "is_subcontract": True, "vendor_code": "V-BOX", "subcontract_lead_days": 3, "unit_subcontract_fee": 12.0},
        ]}).status_code == 200
        r_alt = client.get("/api/v1/master-data/routings/SKU-1002/alternatives")
        assert r_alt.status_code == 200 and len(r_alt.json()["data"]["routes"]) == 2
