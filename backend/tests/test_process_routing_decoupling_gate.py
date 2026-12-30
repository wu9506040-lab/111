"""Wave P1 Gate: 工艺—产线—SKU 彻底解耦 5 组对抗测试（脱离 category 隐式耦合）。

覆盖反例：
1. 同品类、不同工艺严格隔离（不串线）
2. 跨品类、同工艺自动共享产线池并触发跨线合批识别
3. 柔性产线一机多能（多工艺共池有序返回）
4. 多工序独立跨线池 + 三层节拍提速精准隔离（前道提速不污染后道）
5. 严格外键 HTTP 422 校验 + 现有演示库幂等零漂移回填
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.db.connection import db_read_session, db_session
from backend.app.db.migrations import ensure_v15_3_process_routing_schema
from backend.app.main import app
from backend.app.services import aps_pegging, aps_smart_batching, aps_solver, master_data, rate_resolver


def _make_mem_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE factories (factory_code TEXT PRIMARY KEY, factory_name TEXT, location TEXT DEFAULT '', lines_text TEXT DEFAULT '', planner TEXT DEFAULT '', timezone TEXT DEFAULT 'Asia/Shanghai', status TEXT DEFAULT '启用');
        CREATE TABLE processes (process_code TEXT PRIMARY KEY, process_name TEXT, category TEXT DEFAULT '', default_rate REAL DEFAULT 100.0, notes TEXT DEFAULT '', process_eff_factor REAL DEFAULT 1.0, updated_at TEXT DEFAULT '');
        CREATE TABLE production_lines (line_code TEXT PRIMARY KEY, line_name TEXT, factory_code TEXT, category TEXT DEFAULT '', shift_text TEXT DEFAULT '', workdays_per_wk INTEGER DEFAULT 6, hours_per_day REAL DEFAULT 12.0, weekly_hours REAL DEFAULT 72.0, std_rate REAL DEFAULT 100.0, eff_ratio REAL DEFAULT 1.0, net_rate REAL DEFAULT 100.0, changeover_min REAL DEFAULT 15.0, status TEXT DEFAULT '启用', notes TEXT DEFAULT '');
        CREATE TABLE process_line_compat (process_code TEXT NOT NULL, line_code TEXT NOT NULL, priority INTEGER DEFAULT 1, eff_factor REAL DEFAULT 1.0, is_enabled INTEGER DEFAULT 1, PRIMARY KEY (process_code, line_code));
        CREATE TABLE skus (sku_id TEXT PRIMARY KEY, sku_name TEXT, brand TEXT DEFAULT '', category TEXT DEFAULT '', main_channel TEXT DEFAULT '', main_line TEXT DEFAULT '', factory_code TEXT DEFAULT 'F1', unit TEXT DEFAULT '件', shelf_life_days INTEGER, demand_class TEXT DEFAULT 'A-X', status TEXT DEFAULT '在售', unit_price REAL DEFAULT 10.0, unit_cost REAL DEFAULT 5.0, gross_margin REAL DEFAULT 0.5, owner TEXT DEFAULT '', primary_process_code TEXT DEFAULT '', pallet_qty REAL DEFAULT 50);
        CREATE TABLE sku_line_rates (sku_id TEXT NOT NULL, line_code TEXT NOT NULL, net_rate REAL DEFAULT 100.0, eff_factor REAL DEFAULT 1.0, is_primary INTEGER DEFAULT 0, updated_at TEXT DEFAULT '', is_enabled INTEGER DEFAULT 1, process_code TEXT DEFAULT '', sku_maturity_factor REAL DEFAULT 1.0, manual_rate_override INTEGER DEFAULT 0, PRIMARY KEY (sku_id, line_code));
        CREATE TABLE routing_operations (id INTEGER PRIMARY KEY AUTOINCREMENT, sku_id TEXT NOT NULL, op_seq INTEGER DEFAULT 1, op_name TEXT DEFAULT '', line_code TEXT DEFAULT '', process_code TEXT DEFAULT '', std_rate REAL DEFAULT 100.0, wait_after_hours REAL DEFAULT 0.0, max_wait_hours REAL DEFAULT 0.0, notes TEXT DEFAULT '', station_count INTEGER DEFAULT 1, aux_resource TEXT DEFAULT '', crew_count INTEGER DEFAULT 0, mold_count INTEGER DEFAULT 0, is_primary INTEGER DEFAULT 1);
        CREATE TABLE audit_logs (id INTEGER PRIMARY KEY AUTOINCREMENT, logged_at TEXT, actor TEXT, action_type TEXT, target_obj TEXT, before_val TEXT, after_val TEXT, approval_status TEXT, notes TEXT);
        CREATE TABLE system_kv (k TEXT PRIMARY KEY, val TEXT, updated_at TEXT DEFAULT '');
        CREATE TABLE sales_orders (order_id TEXT PRIMARY KEY, customer TEXT, channel TEXT, sku_id TEXT, qty REAL, due_date TEXT, priority TEXT, status TEXT, linked_mo TEXT);
        CREATE TABLE bom_items (id INTEGER PRIMARY KEY AUTOINCREMENT, sku_id TEXT, material_id TEXT, material_name TEXT, usage_per_unit REAL, scrap_rate REAL DEFAULT 0, unit TEXT DEFAULT 'kg');
        CREATE TABLE materials (material_id TEXT PRIMARY KEY, material_name TEXT, unit TEXT DEFAULT 'kg', supplier TEXT DEFAULT '', lead_time_days INTEGER DEFAULT 7);
        CREATE TABLE material_inventory (material_id TEXT PRIMARY KEY, on_hand REAL DEFAULT 0, in_transit REAL DEFAULT 0, eta_date TEXT DEFAULT '');
        CREATE TABLE warehouse_sku_stock (warehouse_code TEXT, sku_id TEXT, on_hand REAL DEFAULT 0, in_transit REAL DEFAULT 0, safety_stock REAL DEFAULT 0, avg_wk_demand REAL DEFAULT 100, min_shelf_life_days INTEGER DEFAULT 90, total_shelf_life_days INTEGER DEFAULT 180, PRIMARY KEY (warehouse_code, sku_id));
        CREATE TABLE work_orders (mo_id TEXT PRIMARY KEY, sku_id TEXT, sku_name TEXT, line_code TEXT, line_name TEXT, factory_code TEXT, plan_qty REAL, plan_hours REAL, setup_hours REAL DEFAULT 0.25, net_rate REAL DEFAULT 100.0, due_date TEXT, priority TEXT DEFAULT '中', is_frozen INTEGER DEFAULT 0, is_locked INTEGER DEFAULT 0, kitting_status TEXT DEFAULT '齐套', parent_mo_id TEXT DEFAULT '');
        """
    )
    conn.execute("INSERT INTO factories (factory_code, factory_name) VALUES ('F1', '测试一厂')")
    return conn


def test_anti_example_1_same_category_different_process_isolation():
    conn = _make_mem_db()
    conn.executemany(
        "INSERT INTO processes (process_code, process_name, category, default_rate, process_eff_factor) VALUES (?,?,?,?,?)",
        [("PROC-SNACK", "膨化", "零食", 120.0, 1.0), ("PROC-PASTRY", "烘焙", "糕点", 180.0, 1.0)],
    )
    conn.executemany(
        "INSERT INTO production_lines (line_code, line_name, factory_code, category, net_rate) VALUES (?,?,?,?,?)",
        [("LN-SNACK", "膨化线", "F1", "零食", 120.0), ("LN-BAKE", "烘焙线", "F1", "零食", 180.0)],
    )
    conn.executemany(
        "INSERT INTO process_line_compat (process_code, line_code, priority, eff_factor, is_enabled) VALUES (?,?,?,?,1)",
        [("PROC-SNACK", "LN-SNACK", 1, 1.0), ("PROC-PASTRY", "LN-BAKE", 1, 1.0)],
    )
    # 两个 SKU 同属商业品类「零食」，但制造工艺完全不同
    conn.executemany(
        "INSERT INTO skus (sku_id, sku_name, category, main_line, factory_code, primary_process_code) VALUES (?,?,?,?,?,?)",
        [("S-A", "膨化薯条", "零食", "LN-SNACK", "F1", "PROC-SNACK"), ("S-B", "烘烤脆饼", "零食", "LN-BAKE", "F1", "PROC-PASTRY")],
    )
    rates = aps_solver.get_sku_line_rates(conn)
    assert "S-A@LN-SNACK" in rates and "S-A@LN-BAKE" not in rates
    assert "S-B@LN-BAKE" in rates and "S-B@LN-SNACK" not in rates
    assert rates["S-A@LN-SNACK"]["process_code"] == "PROC-SNACK"
    assert rates["S-B@LN-BAKE"]["process_code"] == "PROC-PASTRY"


def test_anti_example_2_cross_category_same_process_sharing_and_batching():
    conn = _make_mem_db()
    conn.execute("INSERT INTO processes (process_code, process_name, category, default_rate, process_eff_factor) VALUES ('PROC-CNC', '五轴CNC', '', 100.0, 1.0)")
    conn.executemany(
        "INSERT INTO production_lines (line_code, line_name, factory_code, category, net_rate, hours_per_day) VALUES (?,?,?,?,?,12.0)",
        [("CNC-1", "CNC一号机", "F1", "通用", 100.0), ("CNC-2", "CNC二号机", "F1", "通用", 100.0)],
    )
    conn.executemany(
        "INSERT INTO process_line_compat (process_code, line_code, priority, eff_factor, is_enabled) VALUES ('PROC-CNC',?,?,?,1)",
        [("CNC-1", 1, 1.0), ("CNC-2", 2, 0.9)],
    )
    conn.executemany(
        "INSERT INTO skus (sku_id, sku_name, category, main_line, factory_code, primary_process_code) VALUES (?,?,?,?,?,?)",
        [("AUTO-1", "汽车支架", "汽配", "CNC-1", "F1", "PROC-CNC"), ("MED-1", "骨科钛板", "医疗", "CNC-2", "F1", "PROC-CNC")],
    )
    rates = aps_solver.get_sku_line_rates(conn)
    # 跨品类共享同工艺产线池
    assert "AUTO-1@CNC-1" in rates and "AUTO-1@CNC-2" in rates
    assert "MED-1@CNC-1" in rates and "MED-1@CNC-2" in rates
    assert rates["AUTO-1@CNC-2"]["net_rate"] == 90.0  # 100 * 1.0 * 0.9 * 1.0
    # 跨品类同工艺工单在 2 天窗口内触发跨线合批候选
    conn.executemany(
        "INSERT INTO work_orders (mo_id, sku_id, sku_name, line_code, line_name, factory_code, plan_qty, plan_hours, setup_hours, net_rate, due_date) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        [
            ("MO-A", "AUTO-1", "汽车支架", "CNC-1", "CNC一号机", "F1", 300, 3.0, 0.5, 100.0, "2026-12-10"),
            ("MO-M", "MED-1", "骨科钛板", "CNC-2", "CNC二号机", "F1", 200, 2.2, 0.5, 90.0, "2026-12-10"),
        ],
    )
    res = aps_smart_batching.evaluate_smart_batching(conn, factory="F1", horizon_days=14)
    assert isinstance(res, dict) and "cross_line_campaigns" in res
    assert len(res["cross_line_campaigns"]) >= 1
    assert res["cross_line_campaigns"][0]["process_code"] == "PROC-CNC"


def test_anti_example_3_flexible_multi_process_line_pool():
    conn = _make_mem_db()
    conn.executemany(
        "INSERT INTO processes (process_code, process_name, default_rate, process_eff_factor) VALUES (?,?,?,1.0)",
        [("P-LIGHT", "轻食", 120.0), ("P-POWDER", "冲调", 100.0), ("P-SNACK", "零食", 140.0)],
    )
    conn.execute("INSERT INTO production_lines (line_code, line_name, factory_code, net_rate) VALUES ('FLEX-10', '柔性10号线', 'F1', 120.0)")
    conn.executemany(
        "INSERT INTO process_line_compat (process_code, line_code, priority, eff_factor, is_enabled) VALUES (?,'FLEX-10',?,?,1)",
        [("P-LIGHT", 1, 1.0), ("P-POWDER", 2, 0.86), ("P-SNACK", 3, 0.85)],
    )
    lp_map = rate_resolver.get_line_processes_map(conn)
    assert [p["process_code"] for p in lp_map["FLEX-10"]] == ["P-LIGHT", "P-POWDER", "P-SNACK"]
    summary = [{"line_code": "FLEX-10", "line_name": "柔性10号线"}]
    rate_resolver.enrich_line_summary(conn, summary)
    assert summary[0]["primary_process_code"] == "P-LIGHT"
    assert len(summary[0]["supported_processes"]) == 3


def test_anti_example_4_multi_op_independent_pool_and_speedup_isolation():
    conn = _make_mem_db()
    conn.executemany(
        "INSERT INTO processes (process_code, process_name, default_rate, process_eff_factor) VALUES (?,?,?,?)",
        [("PROC-BAKE", "前道烘焙", 200.0, 1.0), ("PROC-PACK", "后道装盒", 100.0, 1.0)],
    )
    conn.executemany(
        "INSERT INTO production_lines (line_code, line_name, factory_code, net_rate) VALUES (?,?,?,?)",
        [("L2", "烘焙主线", "F1", 200.0), ("L7", "烘焙备线", "F1", 190.0), ("L4", "装盒主线", "F1", 100.0), ("L9", "装盒备线", "F1", 105.0)],
    )
    conn.executemany(
        "INSERT INTO process_line_compat (process_code, line_code, priority, eff_factor, is_enabled) VALUES (?,?,?,?,1)",
        [("PROC-BAKE", "L2", 1, 1.0), ("PROC-BAKE", "L7", 2, 0.95), ("PROC-PACK", "L4", 1, 1.0), ("PROC-PACK", "L9", 2, 1.05)],
    )
    conn.execute("INSERT INTO skus (sku_id, sku_name, main_line, factory_code, primary_process_code) VALUES ('GIFT-1', '礼盒组合', 'L4', 'F1', 'PROC-PACK')")
    conn.executemany(
        "INSERT INTO routing_operations (sku_id, op_seq, op_name, line_code, process_code, std_rate, wait_after_hours) VALUES (?,?,?,?,?,?,?)",
        [("GIFT-1", 1, "前道烘焙", "L2", "PROC-BAKE", 200.0, 1.0), ("GIFT-1", 2, "后道装盒", "L4", "PROC-PACK", 100.0, 0.0)],
    )
    c1 = rate_resolver.resolve_operation_candidates(conn, "GIFT-1", {"process_code": "PROC-BAKE", "line_code": "L2"})
    c2 = rate_resolver.resolve_operation_candidates(conn, "GIFT-1", {"process_code": "PROC-PACK", "line_code": "L4"})
    assert [x["line_code"] for x in c1] == ["L2", "L7"]
    assert [x["line_code"] for x in c2] == ["L4", "L9"]

    # 仅将前道烘焙工艺提速 15%，后道装盒工时绝不漂移
    conn.execute("UPDATE processes SET process_eff_factor = 1.15 WHERE process_code = 'PROC-BAKE'")
    proc_eff = {"PROC-BAKE": 1.15, "PROC-PACK": 1.0}
    r1 = rate_resolver.get_operation_effective_rate("GIFT-1", {"line_code": "L2", "process_code": "PROC-BAKE", "std_rate": 200.0}, proc_eff_map=proc_eff)
    r2 = rate_resolver.get_operation_effective_rate("GIFT-1", {"line_code": "L4", "process_code": "PROC-PACK", "std_rate": 100.0}, proc_eff_map=proc_eff)
    assert round(r1, 2) == 230.0
    assert round(r2, 2) == 100.0


def test_anti_example_5_strict_422_fk_and_live_backfill():
    import pytest
    with db_session() as conn:
        ensure_v15_3_process_routing_schema(conn)
        cnt_filled = int(conn.execute("SELECT COUNT(*) FROM skus WHERE COALESCE(primary_process_code, '') != ''").fetchone()[0])
        assert cnt_filled > 0
        ro_filled = int(conn.execute("SELECT COUNT(*) FROM routing_operations WHERE COALESCE(process_code, '') != ''").fetchone()[0])
        assert ro_filled > 0

        # 服务层严格外键校验（router 将 ValueError 统一映射为 HTTP 422 INVALID_REFERENCE）
        with pytest.raises(ValueError, match="工艺编码"):
            master_data.upsert_sku(conn, {"sku_id": "BAD-PROC-SKU", "sku_name": "非法工艺", "factory_code": "DG", "primary_process_code": "PROC-DOES-NOT-EXIST"})
        with pytest.raises(ValueError, match="工艺编码"):
            master_data.upsert_process_line_compat(conn, {"process_code": "PROC-DOES-NOT-EXIST", "line_code": "L1", "priority": 1, "eff_factor": 1.0, "is_enabled": True})
        with pytest.raises(ValueError, match="工艺编码"):
            master_data.replace_sku_routing_operations(conn, "SKU-1002", [{"op_seq": 1, "op_name": "错工艺", "process_code": "PROC-FAKE", "line_code": "L2"}])

    # 未鉴权写路由强制 401，鉴权通过后非法外键返回 422
    from unittest.mock import patch
    client = TestClient(app)
    assert client.post("/api/v1/master-data/skus", json={"sku_id": "BAD-PROC-SKU", "sku_name": "非法工艺", "factory_code": "DG", "primary_process_code": "PROC-DOES-NOT-EXIST"}).status_code == 401
    with patch(
        "backend.app.api.auth_guard.resolve_request_user",
        return_value={"user_id": "TEST", "username": "admin", "display_name": "管理员", "role": "管理层", "authenticated": True},
    ):
        assert client.post("/api/v1/master-data/skus", json={"sku_id": "BAD-PROC-SKU", "sku_name": "非法工艺", "factory_code": "DG", "primary_process_code": "PROC-DOES-NOT-EXIST"}).status_code == 422
        assert client.post("/api/v1/master-data/process-line-compat", json={"process_code": "PROC-DOES-NOT-EXIST", "line_code": "L1", "priority": 1, "eff_factor": 1.0, "is_enabled": True}).status_code == 422
        assert client.put("/api/v1/master-data/routings/SKU-1002", json={"operations": [{"op_seq": 1, "op_name": "错工艺", "process_code": "PROC-FAKE", "line_code": "L2"}]}).status_code == 422
