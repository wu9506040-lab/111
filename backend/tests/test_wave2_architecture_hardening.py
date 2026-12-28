"""Wave 2 架构全面加固验收测试（2A 统一仓储 + 2B Schema-on-Write 触发器 + 2C 零壁钟确定性）。"""

from __future__ import annotations

import sqlite3

import pytest

from backend.app.db.connection import get_as_of_date_obj
from backend.app.db.repositories import aps_schedule_repo
from backend.app.db.schema_guards import ensure_schema_on_write_triggers
from backend.tests.test_wave0_ratchets import (
    scan_determinism_and_silent_except,
    scan_multi_writer_tables,
)


def _make_guarded_memory_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE enterprise_config (id INTEGER PRIMARY KEY, as_of_date TEXT);
        CREATE TABLE skus (sku_id TEXT PRIMARY KEY, sku_name TEXT, unit_price REAL);
        CREATE TABLE materials (material_id TEXT PRIMARY KEY, material_name TEXT, safety_stock REAL DEFAULT 0, moq REAL DEFAULT 0, lead_time_days INTEGER DEFAULT 0);
        CREATE TABLE material_inventory (material_id TEXT PRIMARY KEY, on_hand REAL, in_transit REAL);
        CREATE TABLE inventory_lots (lot_id TEXT PRIMARY KEY, sku_id TEXT, qty REAL);
        CREATE TABLE work_orders (mo_id TEXT PRIMARY KEY, sku_id TEXT, plan_qty REAL);
        CREATE TABLE bom_items (id INTEGER PRIMARY KEY AUTOINCREMENT, sku_id TEXT, material_id TEXT, usage_per_unit REAL);
        CREATE TABLE active_aps_meta (id INTEGER PRIMARY KEY, plan_id TEXT);
        CREATE TABLE active_aps_schedule (mo_id TEXT PRIMARY KEY, sku_id TEXT);
        """
    )
    installed = ensure_schema_on_write_triggers(conn)
    assert len(installed) == 12
    conn.execute("INSERT INTO skus (sku_id, sku_name, unit_price) VALUES ('SKU-A', 'Demo A', 25.0)")
    conn.execute("INSERT INTO materials (material_id, material_name, safety_stock, moq, lead_time_days) VALUES ('MAT-A', 'Flour', 100.0, 50.0, 7)")
    conn.commit()
    return conn


# ── Wave 2A: Bounded Context 统一仓储 ──

def test_wave2a_aps_schedule_tables_consolidated_to_single_writer() -> None:
    """active_aps_schedule 与 active_aps_meta 不再出现在多写者列表中（services 层 <= 1 处写入）。"""
    mw = scan_multi_writer_tables()
    assert "active_aps_schedule" not in mw, f"active_aps_schedule 仍存在多写者：{mw.get('active_aps_schedule')}"
    assert "active_aps_meta" not in mw, f"active_aps_meta 仍存在多写者：{mw.get('active_aps_meta')}"


def test_wave2a_aps_schedule_repo_atomic_roundtrip() -> None:
    conn = _make_guarded_memory_db()
    aps_schedule_repo.replace_active_schedule(
        conn,
        meta_sql_cols=("id", "plan_id"),
        meta_values=(1, "PLAN-C"),
        schedule_sql_cols=("mo_id", "sku_id"),
        schedule_rows=[("MO-1", "SKU-A"), ("MO-2", "SKU-A")],
    )
    assert conn.execute("SELECT plan_id FROM active_aps_meta").fetchone()[0] == "PLAN-C"
    assert conn.execute("SELECT COUNT(*) FROM active_aps_schedule").fetchone()[0] == 2

    aps_schedule_repo.restore_active_schedule_rows(
        conn,
        meta_dicts=[{"id": 1, "plan_id": "PLAN-RESTORED"}],
        schedule_dicts=[{"mo_id": "MO-9", "sku_id": "SKU-A"}],
    )
    assert conn.execute("SELECT plan_id FROM active_aps_meta").fetchone()[0] == "PLAN-RESTORED"
    assert conn.execute("SELECT COUNT(*) FROM active_aps_schedule").fetchone()[0] == 1

    aps_schedule_repo.invalidate_active_schedule(conn, reason="unit_test")
    assert conn.execute("SELECT COUNT(*) FROM active_aps_meta").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM active_aps_schedule").fetchone()[0] == 0
    conn.close()


# ── Wave 2B: Schema-on-Write 强约束触发器对抗测试 ──

def test_wave2b_schema_guards_block_negative_quantities_and_prices() -> None:
    conn = _make_guarded_memory_db()
    with pytest.raises(sqlite3.IntegrityError, match="SCHEMA_GUARD"):
        conn.execute("INSERT INTO skus (sku_id, sku_name, unit_price) VALUES ('SKU-BAD', 'Bad', -1.0)")
    with pytest.raises(sqlite3.IntegrityError, match="SCHEMA_GUARD"):
        conn.execute("INSERT INTO materials (material_id, material_name, safety_stock) VALUES ('MAT-BAD', 'Bad', -5.0)")
    with pytest.raises(sqlite3.IntegrityError, match="SCHEMA_GUARD"):
        conn.execute("INSERT INTO material_inventory (material_id, on_hand, in_transit) VALUES ('MAT-A', -10.0, 0.0)")
    with pytest.raises(sqlite3.IntegrityError, match="SCHEMA_GUARD"):
        conn.execute("INSERT INTO inventory_lots (lot_id, sku_id, qty) VALUES ('LOT-1', 'SKU-A', -0.5)")
    with pytest.raises(sqlite3.IntegrityError, match="SCHEMA_GUARD"):
        conn.execute("INSERT INTO work_orders (mo_id, sku_id, plan_qty) VALUES ('MO-NEG', 'SKU-A', -100.0)")
    with pytest.raises(sqlite3.IntegrityError, match="SCHEMA_GUARD"):
        conn.execute("INSERT INTO bom_items (sku_id, material_id, usage_per_unit) VALUES ('SKU-A', 'MAT-A', -0.2)")
    conn.close()


def test_wave2b_schema_guards_block_orphan_foreign_keys() -> None:
    conn = _make_guarded_memory_db()
    with pytest.raises(sqlite3.IntegrityError, match="SCHEMA_GUARD"):
        conn.execute("INSERT INTO work_orders (mo_id, sku_id, plan_qty) VALUES ('MO-ORPHAN', 'SKU-GHOST', 100.0)")
    with pytest.raises(sqlite3.IntegrityError, match="SCHEMA_GUARD"):
        conn.execute("INSERT INTO bom_items (sku_id, material_id, usage_per_unit) VALUES ('SKU-GHOST', 'MAT-A', 1.0)")
    with pytest.raises(sqlite3.IntegrityError, match="SCHEMA_GUARD"):
        conn.execute("INSERT INTO bom_items (sku_id, material_id, usage_per_unit) VALUES ('SKU-A', 'MAT-GHOST', 1.0)")

    # 合法记录可正常写入
    conn.execute("INSERT INTO work_orders (mo_id, sku_id, plan_qty) VALUES ('MO-OK', 'SKU-A', 120.0)")
    conn.execute("INSERT INTO bom_items (sku_id, material_id, usage_per_unit) VALUES ('SKU-A', 'MAT-A', 0.5)")
    assert conn.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM bom_items").fetchone()[0] == 1
    conn.close()


# ── Wave 2C: 零壁钟确定性守卫 ──

def test_wave2c_core_engines_have_zero_wall_clock_and_zero_random() -> None:
    """12 个核心确定性引擎中 wall_clock_calls、random_calls、silent_excepts 全部归零。"""
    metrics = scan_determinism_and_silent_except()
    bad_clock = {k: v["wall_clock_calls"] for k, v in metrics.items() if v["wall_clock_calls"] > 0}
    bad_rand = {k: v["random_calls"] for k, v in metrics.items() if v["random_calls"] > 0}
    bad_exc = {k: v["silent_excepts"] for k, v in metrics.items() if v["silent_excepts"] > 0}
    assert not bad_clock, f"存在壁钟系统时钟依赖的核心引擎：{bad_clock}"
    assert not bad_rand, f"存在 random 调用的核心引擎：{bad_rand}"
    assert not bad_exc, f"存在静默吞异常的核心引擎：{bad_exc}"


def test_wave2c_get_as_of_date_obj_reads_enterprise_config() -> None:
    conn = _make_guarded_memory_db()
    conn.execute("INSERT INTO enterprise_config (id, as_of_date) VALUES (1, '2028-05-01')")
    assert get_as_of_date_obj(conn).isoformat() == "2028-05-01"
    conn.close()
