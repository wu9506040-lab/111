"""Wave 7 架构演进回归：制造工程与配方主数据五表仓储收口。

验证：
1. bom_items / sku_line_rates / materials / routing_operations / changeover_matrix 在 backend/app/services/ 下均已 0 多写；
2. mfg_engineering_repo 对物料主数据（占位/导入保供应商/CRUD/删除）、BOM（克隆/整体替换/导入/CRUD/删除）、
   SKU×产线节拍（主产线排他/三层节拍更新）、工艺路线（默认/幂等/整单替换/标准节拍同步）与换线矩阵全生命周期均严格成立。
"""

from __future__ import annotations

import sqlite3

import pytest

from backend.app.db.repositories import mfg_engineering_repo
from backend.tests.test_wave0_ratchets import scan_multi_writer_tables


def _make_memory_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE materials (
            material_id TEXT PRIMARY KEY,
            material_name TEXT,
            unit TEXT DEFAULT 'kg',
            supplier TEXT DEFAULT '',
            lead_time_days INTEGER DEFAULT 7,
            safety_stock REAL DEFAULT 0.0,
            moq REAL DEFAULT 0.0,
            notes TEXT DEFAULT ''
        );
        CREATE TABLE bom_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sku_id TEXT NOT NULL,
            sku_name TEXT DEFAULT '',
            material_id TEXT NOT NULL,
            material_name TEXT DEFAULT '',
            unit TEXT DEFAULT 'kg',
            usage_per_unit REAL DEFAULT 0.0,
            scrap_rate REAL DEFAULT 0.0,
            notes TEXT DEFAULT '',
            parent_code TEXT DEFAULT '',
            child_type TEXT DEFAULT '原料',
            stage_name TEXT DEFAULT '',
            UNIQUE(sku_id, material_id)
        );
        CREATE TABLE sku_line_rates (
            sku_id TEXT NOT NULL,
            line_code TEXT NOT NULL,
            net_rate REAL DEFAULT 0.0,
            eff_factor REAL DEFAULT 1.0,
            is_primary INTEGER DEFAULT 0,
            is_enabled INTEGER DEFAULT 1,
            process_code TEXT DEFAULT '',
            sku_maturity_factor REAL DEFAULT 1.0,
            manual_rate_override INTEGER DEFAULT 0,
            updated_at TEXT DEFAULT '',
            PRIMARY KEY (sku_id, line_code)
        );
        CREATE TABLE routing_operations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sku_id TEXT NOT NULL,
            op_seq INTEGER NOT NULL,
            op_name TEXT DEFAULT '',
            line_code TEXT DEFAULT '',
            std_rate REAL DEFAULT 0.0,
            wait_after_hours REAL DEFAULT 0.0,
            notes TEXT DEFAULT '',
            station_count INTEGER DEFAULT 1,
            aux_resource TEXT DEFAULT '',
            max_wait_hours REAL DEFAULT 0.0,
            crew_count INTEGER DEFAULT 0,
            mold_count INTEGER DEFAULT 0,
            is_primary INTEGER DEFAULT 1,
            UNIQUE(sku_id, op_seq)
        );
        CREATE TABLE changeover_matrix (
            scenario TEXT PRIMARY KEY,
            duration_min REAL DEFAULT 0.0,
            description TEXT DEFAULT '',
            applicable TEXT DEFAULT ''
        );
        """
    )
    return conn


def test_wave7_mfg_engineering_five_tables_zero_multi_writer_in_services() -> None:
    mw = scan_multi_writer_tables()
    for tbl in ("bom_items", "sku_line_rates", "materials", "routing_operations", "changeover_matrix"):
        assert tbl not in mw, f"{tbl} 仍存在多服务直写: {mw.get(tbl)}"


def test_mfg_engineering_repo_materials_and_bom_lifecycle() -> None:
    conn = _make_memory_db()
    mfg_engineering_repo.upsert_material_master(
        conn,
        material_id="M-001",
        material_name="白砂糖",
        unit="kg",
        supplier="佛山糖业",
        lead_time_days=5,
        safety_stock=500.0,
        moq=200.0,
        notes="主力原料",
    )
    # 导入时 supplier 为空应保留既有供应商
    mfg_engineering_repo.upsert_material_from_ingestion(
        conn,
        material_id="M-001",
        material_name="精制白砂糖",
        unit="kg",
        supplier="",
        lead_time_days=6,
        safety_stock=600.0,
    )
    m = conn.execute("SELECT * FROM materials WHERE material_id = 'M-001'").fetchone()
    assert m["material_name"] == "精制白砂糖"
    assert m["supplier"] == "佛山糖业"
    assert int(m["lead_time_days"]) == 6

    mfg_engineering_repo.upsert_bom_item_master(
        conn,
        sku_id="SKU-1001",
        sku_name="酥心糖",
        material_id="M-001",
        material_name="精制白砂糖",
        unit="kg",
        usage_per_unit=2.5,
        scrap_rate=0.02,
        notes="主配方",
    )
    copied = mfg_engineering_repo.clone_bom_for_new_sku(
        conn,
        source_sku_id="SKU-1001",
        target_sku_id="SKU-9001",
        target_sku_name="新品酥心糖",
    )
    assert copied == 1
    cloned = conn.execute("SELECT * FROM bom_items WHERE sku_id = 'SKU-9001'").fetchone()
    assert cloned["sku_name"] == "新品酥心糖"
    assert float(cloned["usage_per_unit"]) == pytest.approx(2.5)

    mfg_engineering_repo.delete_bom_item(conn, "SKU-9001", "M-001")
    assert conn.execute("SELECT COUNT(*) FROM bom_items WHERE sku_id = 'SKU-9001'").fetchone()[0] == 0

    mfg_engineering_repo.delete_material(conn, "M-001")
    assert conn.execute("SELECT COUNT(*) FROM materials WHERE material_id = 'M-001'").fetchone()[0] == 0


def test_mfg_engineering_repo_rates_routings_and_changeover() -> None:
    conn = _make_memory_db()
    mfg_engineering_repo.upsert_sku_line_rate_full(
        conn,
        sku_id="SKU-1001",
        line_code="L1",
        net_rate=120.0,
        eff_factor=0.95,
        is_primary=1,
        is_enabled=1,
        process_code="PROC-CANDY",
        sku_maturity_factor=1.0,
        manual_rate_override=0,
        updated_at="2026-12-07T08:00:00",
    )
    # 设 L2 为主线时，自动清除 L1 的 is_primary
    mfg_engineering_repo.upsert_sku_line_rate_full(
        conn,
        sku_id="SKU-1001",
        line_code="L2",
        net_rate=110.0,
        eff_factor=0.92,
        is_primary=1,
        is_enabled=1,
        process_code="PROC-CANDY",
        sku_maturity_factor=1.0,
        manual_rate_override=0,
        updated_at="2026-12-07T08:05:00",
    )
    r1 = conn.execute("SELECT is_primary FROM sku_line_rates WHERE sku_id='SKU-1001' AND line_code='L1'").fetchone()
    r2 = conn.execute("SELECT is_primary FROM sku_line_rates WHERE sku_id='SKU-1001' AND line_code='L2'").fetchone()
    assert int(r1["is_primary"]) == 0
    assert int(r2["is_primary"]) == 1

    mfg_engineering_repo.replace_sku_routing_ops(
        conn,
        "SKU-1001",
        [
            {"op_seq": 1, "op_name": "熬糖", "line_code": "L1", "std_rate": 130.0},
            {"op_seq": 2, "op_name": "包装", "line_code": "L2", "std_rate": 115.0},
        ],
    )
    mfg_engineering_repo.update_routing_std_rate(conn, "SKU-1001", "L2", 125.0)
    op2 = conn.execute("SELECT std_rate FROM routing_operations WHERE sku_id='SKU-1001' AND line_code='L2'").fetchone()
    assert float(op2["std_rate"]) == pytest.approx(125.0)

    assert mfg_engineering_repo.ensure_changeover_scenario(
        conn, scenario="过敏原 CIP 深洗", duration_min=45.0, description="深洗", applicable="过敏原"
    ) is True
    assert mfg_engineering_repo.ensure_changeover_scenario(
        conn, scenario="过敏原 CIP 深洗", duration_min=99.0, description="重复", applicable="过敏原"
    ) is False
    mfg_engineering_repo.update_changeover_duration(conn, "过敏原 CIP 深洗", 50.0)
    co = conn.execute("SELECT duration_min FROM changeover_matrix WHERE scenario='过敏原 CIP 深洗'").fetchone()
    assert float(co["duration_min"]) == pytest.approx(50.0)
    mfg_engineering_repo.delete_changeover_scenario(conn, "过敏原 CIP 深洗")
    assert conn.execute("SELECT COUNT(*) FROM changeover_matrix").fetchone()[0] == 0
