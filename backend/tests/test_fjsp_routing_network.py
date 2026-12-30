"""Unit tests for FJSP multi-op routing, multi-level BOM pegging, and work centers."""

from __future__ import annotations

import ast
import sqlite3
from pathlib import Path

from backend.app.services import aps_fjsp_network


def _make_memory_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE processes (
            process_code TEXT PRIMARY KEY,
            process_name TEXT,
            category TEXT,
            default_rate REAL
        );
        CREATE TABLE production_lines (
            line_code TEXT PRIMARY KEY,
            line_name TEXT,
            factory_code TEXT,
            category TEXT,
            hours_per_day REAL,
            net_rate REAL
        );
        CREATE TABLE process_line_compat (
            process_code TEXT,
            line_code TEXT,
            priority INTEGER,
            eff_factor REAL,
            is_enabled INTEGER
        );
        CREATE TABLE skus (
            sku_id TEXT PRIMARY KEY,
            sku_name TEXT,
            category TEXT
        );
        CREATE TABLE sku_line_rates (
            sku_id TEXT,
            line_code TEXT,
            net_rate REAL,
            eff_factor REAL,
            is_primary INTEGER,
            is_enabled INTEGER,
            process_code TEXT
        );
        CREATE TABLE routing_operations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sku_id TEXT,
            op_seq INTEGER,
            op_name TEXT,
            line_code TEXT,
            std_rate REAL,
            wait_after_hours REAL,
            max_wait_hours REAL,
            process_code TEXT,
            aux_resource TEXT,
            notes TEXT
        );
        CREATE TABLE bom_stage_precedence (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fg_sku_id TEXT,
            semi_sku_id TEXT,
            min_lag_hours REAL,
            max_lag_hours REAL,
            stage_note TEXT,
            transfer_batch_ratio REAL
        );
        CREATE TABLE bom_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sku_id TEXT,
            material_id TEXT,
            material_name TEXT,
            unit TEXT,
            usage_per_unit REAL,
            scrap_rate REAL,
            child_type TEXT,
            stage_name TEXT
        );
        CREATE TABLE material_inventory (
            material_id TEXT PRIMARY KEY,
            material_name TEXT,
            on_hand REAL,
            in_transit REAL,
            eta_date TEXT
        );
        """
    )
    conn.executemany(
        "INSERT INTO processes VALUES (?,?,?,?)",
        [
            ("PROC-BAKE", "烘焙工序", "糕点", 150.0),
            ("PROC-PACK", "礼盒组装", "礼盒", 120.0),
        ],
    )
    conn.executemany(
        "INSERT INTO production_lines VALUES (?,?,?,?,?,?)",
        [
            ("L1", "主烘焙线", "DG", "糕点", 12.0, 180.0),
            ("L2", "备烘焙线", "DG", "糕点", 12.0, 150.0),
            ("L4", "礼盒包装线", "DG", "礼盒", 12.0, 120.0),
        ],
    )
    conn.executemany(
        "INSERT INTO process_line_compat VALUES (?,?,?,?,?)",
        [
            ("PROC-BAKE", "L1", 1, 1.0, 1),
            ("PROC-BAKE", "L2", 2, 0.85, 1),
            ("PROC-PACK", "L4", 1, 1.0, 1),
        ],
    )
    conn.executemany(
        "INSERT INTO skus VALUES (?,?,?)",
        [
            ("SKU-1002", "酥心糖礼盒", "礼盒"),
            ("SKU-1004", "糖果内芯半成品", "糖果"),
        ],
    )
    conn.executemany(
        "INSERT INTO sku_line_rates VALUES (?,?,?,?,?,?,?)",
        [
            ("SKU-1002", "L4", 120.0, 1.0, 1, 1, "PROC-PACK"),
            ("SKU-1004", "L1", 180.0, 1.0, 1, 1, "PROC-BAKE"),
        ],
    )
    conn.executemany(
        "INSERT INTO routing_operations (sku_id, op_seq, op_name, line_code, std_rate, wait_after_hours, max_wait_hours, process_code, aux_resource, notes) VALUES (?,?,?,?,?,?,?,?,?,?)",
        [
            ("SKU-1002", 1, "前道焙烤", "L2", 150.0, 1.0, 0.0, "PROC-BAKE", "", ""),
            ("SKU-1002", 2, "后道装盒", "L4", 120.0, 0.0, 0.0, "PROC-PACK", "", ""),
        ],
    )
    conn.execute(
        "INSERT INTO bom_stage_precedence (fg_sku_id, semi_sku_id, min_lag_hours, max_lag_hours, stage_note, transfer_batch_ratio) VALUES (?,?,?,?,?,?)",
        ("SKU-1002", "SKU-1004", 2.0, 48.0, "内芯冷却后装盒", 0.35),
    )
    conn.execute(
        "INSERT INTO material_inventory VALUES (?,?,?,?,?)",
        ("M-01", "外盒彩印", 100.0, 50.0, "2026-12-10"),
    )
    conn.execute(
        "INSERT INTO bom_items (sku_id, material_id, material_name, unit, usage_per_unit, scrap_rate, child_type, stage_name) VALUES (?,?,?,?,?,?,?,?)",
        ("SKU-1002", "M-01", "外盒彩印", "个", 1.0, 0.0, "原料", "后道包装"),
    )
    return conn


def test_fjsp_network_multi_op_bom_and_lot_streaming_invariants():
    conn = _make_memory_db()
    day_labels = [(f"D{i+1}", f"2026-12-{7+i:02d}") for i in range(14)]
    plan = {
        "line_summary": [
            {"line_code": "L1", "scheduled_hours": 10.0, "available_hours": 132.0, "load_pct": 7.6, "job_count": 1},
            {"line_code": "L2", "scheduled_hours": 4.0, "available_hours": 132.0, "load_pct": 3.0, "job_count": 1},
            {"line_code": "L4", "scheduled_hours": 5.0, "available_hours": 132.0, "load_pct": 3.8, "job_count": 1},
        ],
        "items": [
            {
                "mo_id": "MO-SEMI",
                "sku_id": "SKU-1004",
                "sku_name": "糖果内芯半成品",
                "line_code": "L1",
                "plan_qty": 900.0,
                "plan_hours": 5.0,
                "duration_hours": 5.0,
                "axis_hours_per_day": 12.0,
                "axis_start_hour": 0.0,
                "start_date": "2026-12-07",
                "end_date": "2026-12-07",
                "due_date": "2026-12-08",
                "status": "已排产",
                "on_time": True,
                "overlap_ratio": 0.0,
            },
            {
                "mo_id": "MO-FG",
                "sku_id": "SKU-1002",
                "sku_name": "酥心糖礼盒",
                "line_code": "L4",
                "plan_qty": 600.0,
                "plan_hours": 5.0,
                "duration_hours": 5.0,
                "axis_hours_per_day": 12.0,
                "axis_start_hour": 12.0,
                "start_date": "2026-12-08",
                "end_date": "2026-12-08",
                "due_date": "2026-12-10",
                "status": "已排产",
                "on_time": True,
                "overlap_ratio": 0.35,
            },
        ],
    }

    net = aps_fjsp_network.build_fjsp_routing_network(conn, plan, day_labels, factory="all")
    assert net["summary"]["work_center_count"] == 2
    assert net["summary"]["multi_op_sku_count"] == 1
    assert net["summary"]["multi_level_bom_sku_count"] == 1
    assert net["summary"]["total_pegging_links"] == 1

    # Shared process pool: PROC-BAKE serves both SKU-1004 (L1) and SKU-1002 Op1 (L2)
    bake_wc = next(w for w in net["work_centers"] if w["process_code"] == "PROC-BAKE")
    assert bake_wc["line_count"] == 2
    assert bake_wc["sku_count"] == 2

    # Multi-op lot streaming completion invariant
    fg_net = next(n for n in net["order_networks"] if n["sku_id"] == "SKU-1002")
    ops = fg_net["mo_chains"][0]["operations"]
    assert len(ops) == 2
    assert ops[0]["line_code"] == "L2"
    assert ops[1]["line_code"] == "L4"
    assert ops[1]["axis_end_hour"] >= ops[0]["axis_end_hour"] + ops[0]["wait_after_hours"] - 1e-6

    # mo_network_map symmetry
    assert "MO-SEMI" in net["mo_network_map"]["MO-FG"]
    assert "MO-FG" in net["mo_network_map"]["MO-SEMI"]

    # Zero food_factory_seed import in module
    src = Path(aps_fjsp_network.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            assert "food_factory_seed" not in node.module
