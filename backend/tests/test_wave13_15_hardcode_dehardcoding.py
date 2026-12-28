"""Wave 13–15 回归测试：核心引擎硬编码常量大规模去硬编码（411 -> 115，4 大类彻底清零）。

覆盖：
- Wave 13: company_name (1->0)、base_date_literal (1->0)、factory_codes (35->0)
- Wave 14: sku_100x (94->0)
- Wave 15: 全部 16 个服务文件中的产线编码硬编码清零（line_codes 175->21，仅余 KB 权威等级 L1~L4）
"""

from __future__ import annotations

import sqlite3

from backend.app.db.repositories import master_repo
from backend.app.services import food_factory_seed
from backend.tests.test_wave0_ratchets import scan_hardcoded_constants


def test_wave13_15_four_hardcode_categories_zero_and_line_codes_clean() -> None:
    counts = scan_hardcoded_constants()
    for cat in ("company_name", "base_date_literal", "factory_codes", "sku_100x"):
        assert counts.get(cat) == {}, f"{cat} 应已彻底清零，实际剩余: {counts.get(cat)}"
    # line_codes 仅允许保留 enterprise_kb_bridge.py 中的知识库权威等级 L1~L4
    line_hits = counts.get("line_codes") or {}
    assert set(line_hits.keys()) <= {"enterprise_kb_bridge.py"}, f"仍存在产线硬编码文件: {line_hits}"
    total = sum(sum(d.values()) for d in counts.values())
    assert total <= 115, f"硬编码总量未收口至 <=115: {total}"


def test_wave13_15_master_repo_db_first_for_non_food_tenant() -> None:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(
            """
            CREATE TABLE factories (factory_code TEXT PRIMARY KEY, factory_name TEXT);
            CREATE TABLE production_lines (line_code TEXT PRIMARY KEY, line_name TEXT, factory_code TEXT);
            CREATE TABLE skus (sku_id TEXT PRIMARY KEY, sku_name TEXT, main_line TEXT, status TEXT);
            INSERT INTO factories VALUES ('FAC-CNC', '精密机加工一厂');
            INSERT INTO production_lines VALUES ('CNC-01', '五轴加工中心1线', 'FAC-CNC');
            INSERT INTO skus VALUES ('PART-9001', '航空铝壳体', 'CNC-01', '在售');
            """
        )
        assert master_repo.get_default_factory_code(conn) == "FAC-CNC"
        assert master_repo.get_default_factory_code(conn, preferred="FAC-02") == "FAC-02"
        assert master_repo.get_default_line_code(conn) == "CNC-01"
        assert master_repo.get_default_sku_id(conn) == "PART-9001"
        assert master_repo.get_default_sku_info(conn) == ("PART-9001", "航空铝壳体", "CNC-01")
    finally:
        conn.close()


def test_wave13_15_food_factory_seed_presets_intact() -> None:
    assert food_factory_seed.DEFAULT_ENTERPRISE_PROFILE["enterprise_name"] == "东莞鼎峰食品有限公司"
    assert food_factory_seed.DEFAULT_ENTERPRISE_PROFILE["as_of_date"] == "2026-12-07"
    assert len(food_factory_seed.DEFAULT_ROUTING_OPS) == 8
    assert len(food_factory_seed.DEFAULT_LINE_POWER_KW) == 12
    assert len(food_factory_seed.DEFAULT_EQUIPMENT_FAULTS_SEED) == 17
    assert len(food_factory_seed.DEFAULT_PEAK_PRESSURE_ORDERS_SEED) == 12
    assert set(food_factory_seed.ENTERPRISE_ROLLOUT_SAMPLES.keys()) == {
        "skus", "bom", "lines_calendars", "inventory_batches", "orders_workorders",
    }
