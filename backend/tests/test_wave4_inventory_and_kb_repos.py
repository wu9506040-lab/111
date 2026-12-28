"""Wave 4 架构演进回归：知识规则仓储与库存核心三表仓储收口。

验证：
1. knowledge_rules / material_inventory / warehouse_sku_stock / finished_goods_inventory
   在 backend/app/services/ 下已无多文件直写（全部归口至 repositories）；
2. knowledge_rule_repo 的 insert_rule / upsert_rule / increment_hit_count / set_rule_status 行为正确；
3. inventory_repo 的列名白名单校验、在途增减与收货、分仓库存防负与非防负扣减、
   以及成品/分仓/原料 UPSERT 正值保留语义均严格成立。
"""

from __future__ import annotations

import sqlite3

import pytest

from backend.app.db.repositories import inventory_repo, knowledge_rule_repo
from backend.tests.test_wave0_ratchets import scan_multi_writer_tables


def _make_memory_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE knowledge_rules (
            rule_id TEXT PRIMARY KEY,
            category TEXT,
            description TEXT,
            condition TEXT,
            action TEXT,
            source TEXT,
            created_at TEXT,
            status TEXT,
            hit_count INTEGER,
            notes TEXT
        );
        CREATE TABLE material_inventory (
            material_id TEXT PRIMARY KEY,
            material_name TEXT,
            material_type TEXT,
            unit TEXT,
            on_hand REAL,
            safety_stock REAL,
            in_transit REAL,
            eta_date TEXT,
            lead_time_days INTEGER,
            supplier TEXT,
            status TEXT,
            plan_week_gap REAL DEFAULT 0
        );
        CREATE TABLE warehouse_sku_stock (
            warehouse_code TEXT NOT NULL,
            sku_id TEXT NOT NULL,
            on_hand REAL DEFAULT 0,
            in_transit REAL DEFAULT 0,
            safety_stock REAL DEFAULT 0,
            avg_wk_demand REAL DEFAULT 0,
            min_shelf_life_days INTEGER DEFAULT 90,
            total_shelf_life_days INTEGER DEFAULT 180,
            PRIMARY KEY (warehouse_code, sku_id)
        );
        CREATE TABLE finished_goods_inventory (
            sku_id TEXT PRIMARY KEY,
            sku_name TEXT,
            on_hand REAL DEFAULT 0,
            in_transit REAL DEFAULT 0,
            safety_stock REAL DEFAULT 0,
            avg_wk_demand REAL DEFAULT 0,
            coverage_weeks REAL DEFAULT 0,
            status TEXT,
            notes TEXT
        );
        """
    )
    return conn


def test_wave4_four_tables_zero_multi_writer_in_services() -> None:
    mw = scan_multi_writer_tables()
    for tbl in (
        "knowledge_rules",
        "material_inventory",
        "warehouse_sku_stock",
        "finished_goods_inventory",
    ):
        assert tbl not in mw, f"{tbl} 仍存在多服务直写: {mw.get(tbl)}"


def test_knowledge_rule_repo_crud_and_hit_count() -> None:
    conn = _make_memory_db()
    knowledge_rule_repo.insert_rule(
        conn,
        rule_id="KB-901",
        category="排产",
        description="冻结期禁止移动",
        condition="start_day <= 2",
        action="拦截并提示",
        source="测试沉淀",
        created_at="2026-12-07",
        status="生效",
        hit_count=1,
        notes="init",
    )
    assert knowledge_rule_repo.increment_hit_count(conn, "KB-901") == 1
    assert knowledge_rule_repo.set_rule_status(conn, "KB-901", "停用") == 1

    row = conn.execute("SELECT * FROM knowledge_rules WHERE rule_id = 'KB-901'").fetchone()
    assert row["hit_count"] == 2
    assert row["status"] == "停用"

    knowledge_rule_repo.upsert_rule(
        conn,
        rule_id="KB-901",
        category="数据质量",
        description="更新后描述",
        condition="always",
        action="记录",
        source="导入",
        created_at="2026-12-08",
        status="生效",
        hit_count=5,
        notes="updated",
    )
    row2 = conn.execute("SELECT * FROM knowledge_rules WHERE rule_id = 'KB-901'").fetchone()
    assert row2["category"] == "数据质量"
    assert row2["hit_count"] == 5
    assert row2["status"] == "生效"


def test_inventory_repo_material_whitelist_and_transit() -> None:
    conn = _make_memory_db()
    inventory_repo.upsert_material_inventory(
        conn,
        material_id="M-100",
        material_name="白砂糖",
        unit="kg",
        on_hand=500.0,
        safety_stock=200.0,
        in_transit=100.0,
        eta_date="2026-12-15",
        lead_time_days=5,
        supplier="粤糖集团",
    )
    with pytest.raises(ValueError, match="非法列名"):
        inventory_repo.update_material_fields(conn, "M-100", {"non_existent_col": 1})

    # 更早 ETA 应覆盖旧 ETA，在途累加
    inventory_repo.add_material_in_transit(conn, "M-100", 50.5, "2026-12-10")
    row = conn.execute("SELECT * FROM material_inventory WHERE material_id = 'M-100'").fetchone()
    assert row["in_transit"] == pytest.approx(150.5)
    assert row["eta_date"] == "2026-12-10"

    # 撤销超出在途量时应截断至 0
    inventory_repo.subtract_material_in_transit(conn, "M-100", 999.0)
    row2 = conn.execute("SELECT * FROM material_inventory WHERE material_id = 'M-100'").fetchone()
    assert row2["in_transit"] == pytest.approx(0.0)


def test_inventory_repo_warehouse_and_fg_semantics() -> None:
    conn = _make_memory_db()
    inventory_repo.insert_warehouse_stock(
        conn,
        warehouse_code="WH-DG",
        sku_id="SKU-1001",
        on_hand=100.0,
        in_transit=40.0,
        safety_stock=30.0,
        avg_wk_demand=80.0,
        min_shelf_life_days=120,
        total_shelf_life_days=180,
    )
    # preserve_positive_demand=True 时，导入 0 不应覆盖原有正值
    inventory_repo.upsert_warehouse_stock(
        conn,
        warehouse_code="WH-DG",
        sku_id="SKU-1001",
        on_hand=110.0,
        in_transit=20.0,
        safety_stock=35.0,
        avg_wk_demand=0.0,
        min_shelf_life_days=0,
        total_shelf_life_days=0,
        preserve_positive_demand=True,
    )
    wh = conn.execute(
        "SELECT * FROM warehouse_sku_stock WHERE warehouse_code = 'WH-DG' AND sku_id = 'SKU-1001'"
    ).fetchone()
    assert wh["on_hand"] == pytest.approx(110.0)
    assert wh["avg_wk_demand"] == pytest.approx(80.0)
    assert wh["min_shelf_life_days"] == 120
    assert wh["total_shelf_life_days"] == 180

    # 在途收货：in_transit - 20 -> 0, on_hand + 20 -> 130
    inventory_repo.receive_warehouse_in_transit(conn, "WH-DG", "SKU-1001", 20.0, has_in_transit_col=True)
    wh2 = conn.execute(
        "SELECT * FROM warehouse_sku_stock WHERE warehouse_code = 'WH-DG' AND sku_id = 'SKU-1001'"
    ).fetchone()
    assert wh2["in_transit"] == pytest.approx(0.0)
    assert wh2["on_hand"] == pytest.approx(130.0)

    # clamp_zero=True 超扣截断为 0
    inventory_repo.subtract_warehouse_on_hand(conn, "WH-DG", "SKU-1001", 500.0, clamp_zero=True)
    wh3 = conn.execute(
        "SELECT on_hand FROM warehouse_sku_stock WHERE warehouse_code = 'WH-DG' AND sku_id = 'SKU-1001'"
    ).fetchone()
    assert wh3["on_hand"] == pytest.approx(0.0)

    # FG 冷启动建账 + 正值保留 UPSERT
    inventory_repo.insert_fg_cold_start_if_missing(
        conn, sku_id="SKU-NEW", sku_name="新品", safety_stock=50.0, avg_wk_demand=200.0
    )
    inventory_repo.upsert_fg_inventory(
        conn,
        sku_id="SKU-NEW",
        sku_name="新品",
        on_hand=300.0,
        in_transit=10.0,
        safety_stock=0.0,
        avg_wk_demand=0.0,
        coverage_weeks=0.0,
        status="充足",
    )
    fg = conn.execute("SELECT * FROM finished_goods_inventory WHERE sku_id = 'SKU-NEW'").fetchone()
    assert fg["on_hand"] == pytest.approx(300.0)
    assert fg["safety_stock"] == pytest.approx(50.0)
    assert fg["avg_wk_demand"] == pytest.approx(200.0)
