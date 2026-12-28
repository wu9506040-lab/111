"""Wave 1 架构加固验收测试：统一基准日 SSOT、核心引擎零静默异常与数据库完整性守卫。"""

from __future__ import annotations

import sqlite3
from datetime import date

from backend.app.db.connection import db_session, get_as_of_date
from backend.app.services import inventory_truth, safety_stock_engine
from backend.tests.test_wave0_ratchets import scan_determinism_and_silent_except


def test_core_engines_have_zero_silent_excepts() -> None:
    """12 个核心确定性引擎中禁止出现任何 except: pass/continue/return {}|[] 静默吞异常。"""
    metrics = scan_determinism_and_silent_except()
    offenders = {
        name: m["silent_excepts"]
        for name, m in metrics.items()
        if m["silent_excepts"] > 0
    }
    assert not offenders, f"存在静默吞异常的核心引擎：{offenders}"


def test_as_of_date_ssot_propagates_dynamically() -> None:
    """修改 enterprise_config.as_of_date 后，全站核心日期解析必须同步切换（无 2026-12-07 硬编码残留）。"""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute(
        "CREATE TABLE enterprise_config (id INTEGER PRIMARY KEY, as_of_date TEXT)"
    )
    conn.execute(
        "INSERT INTO enterprise_config (id, as_of_date) VALUES (1, '2027-03-15')"
    )
    assert get_as_of_date(conn)[:10] == "2027-03-15"
    assert inventory_truth._as_of_date(conn) == date(2027, 3, 15)
    assert safety_stock_engine._as_of_date(conn) == date(2027, 3, 15)
    conn.close()


def test_seeded_database_integrity_and_no_negative_core_values() -> None:
    """干净种子库必须满足 PRAGMA integrity_check=ok、外键检查 0 异常、核心数量与单价非负且无孤儿记录。"""
    with db_session() as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute("SELECT COUNT(*) FROM sales_history WHERE actual_qty < 0").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM material_inventory WHERE on_hand < 0").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM skus WHERE unit_price < 0").fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM work_orders w LEFT JOIN skus s ON s.sku_id = w.sku_id WHERE s.sku_id IS NULL"
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM bom_items b LEFT JOIN skus s ON s.sku_id = b.sku_id WHERE s.sku_id IS NULL"
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM bom_items b LEFT JOIN materials m ON m.material_id = b.material_id WHERE m.material_id IS NULL"
        ).fetchone()[0] == 0
