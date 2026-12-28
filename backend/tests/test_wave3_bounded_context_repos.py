"""Wave 3 限界上下文仓储收口验收测试：
1. enterprise_config / system_kv / system_seed_flags 在全部非种子服务层写入数为 0；
2. work_orders 非 APS 核服务写入数为 0（全站总写入服务从 15 收口至 <= 3，且仅限 APS 域内）；
3. enterprise_config_repo 与 work_order_repo 核心读写、幂等、冻结保护与非法列名拒绝行为验证。
"""

from __future__ import annotations

import sqlite3

import pytest

from backend.app.db.repositories import enterprise_config_repo, work_order_repo
from backend.tests.test_wave0_ratchets import scan_multi_writer_tables


def test_wave3_zero_service_writers_for_config_kv_and_seed_flags() -> None:
    mw = scan_multi_writer_tables()
    for tbl in ("enterprise_config", "system_kv", "system_seed_flags"):
        assert tbl not in mw, f"表 {tbl} 仍存在多服务直写 SQL：{mw.get(tbl)}"


def test_wave3_work_orders_writers_strictly_inside_aps_domain() -> None:
    mw = scan_multi_writer_tables()
    writers = mw.get("work_orders", [])
    allowed_aps_owners = {
        "aps.py",
        "aps_closed_loop.py",
        "aps_enterprise_constraints.py",
    }
    assert set(writers) <= allowed_aps_owners, (
        f"非 APS 核心服务禁止直写 work_orders：{sorted(set(writers) - allowed_aps_owners)}"
    )
    assert len(writers) <= 3


def test_enterprise_config_repo_roundtrip() -> None:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE enterprise_config (
            id INTEGER PRIMARY KEY,
            enterprise_name TEXT DEFAULT '',
            industry_tpl TEXT DEFAULT '',
            as_of_date TEXT DEFAULT '',
            active_batch_id TEXT DEFAULT '',
            active_version TEXT DEFAULT '',
            active_sop_scene TEXT DEFAULT '',
            active_aps_plan TEXT DEFAULT '',
            updated_at TEXT DEFAULT ''
        )
        """
    )
    conn.execute("CREATE TABLE system_kv (k TEXT PRIMARY KEY, val TEXT, updated_at TEXT)")
    conn.execute("CREATE TABLE system_seed_flags (flag_key TEXT PRIMARY KEY, applied_at TEXT, done_at TEXT)")

    enterprise_config_repo.upsert_enterprise_identity(
        conn, enterprise_name="测试食品厂", industry_tpl="食品饮料", as_of_date="2027-01-04", updated_at="2027-01-04"
    )
    # 传空企业名不得覆盖已有名称
    enterprise_config_repo.upsert_enterprise_identity(
        conn, enterprise_name="", industry_tpl="冷链乳品", as_of_date="", updated_at="2027-01-05"
    )
    row = conn.execute("SELECT * FROM enterprise_config WHERE id = 1").fetchone()
    assert row["enterprise_name"] == "测试食品厂"
    assert row["industry_tpl"] == "冷链乳品"
    assert row["as_of_date"] == "2027-01-04"

    enterprise_config_repo.set_active_aps_plan(conn, "方案C", updated_at="2027-01-05")
    assert conn.execute("SELECT active_aps_plan FROM enterprise_config WHERE id = 1").fetchone()[0] == "方案C"

    enterprise_config_repo.set_kv(conn, "k1", "v1", updated_at="2027-01-05", on_conflict="ignore")
    enterprise_config_repo.set_kv(conn, "k1", "v2", updated_at="2027-01-05", on_conflict="ignore")
    assert conn.execute("SELECT val FROM system_kv WHERE k = 'k1'").fetchone()[0] == "v1"
    enterprise_config_repo.set_kv(conn, "k1", "v3", updated_at="2027-01-05", on_conflict="update")
    assert conn.execute("SELECT val FROM system_kv WHERE k = 'k1'").fetchone()[0] == "v3"
    enterprise_config_repo.delete_kv_keys(conn, ["k1"])
    assert conn.execute("SELECT COUNT(*) FROM system_kv").fetchone()[0] == 0

    enterprise_config_repo.mark_seed_flag(conn, "flag_a", applied_at="2027-01-05")
    enterprise_config_repo.mark_seed_flag(conn, "flag_a", done_at="2027-01-06", on_conflict="update")
    frow = conn.execute("SELECT * FROM system_seed_flags WHERE flag_key = 'flag_a'").fetchone()
    assert frow["done_at"] == "2027-01-06"
    conn.close()


def test_work_order_repo_validation_freeze_and_restore() -> None:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE work_orders (
            mo_id TEXT PRIMARY KEY,
            sku_id TEXT,
            line_code TEXT,
            plan_qty REAL,
            plan_hours REAL,
            is_frozen INTEGER DEFAULT 0,
            notes TEXT DEFAULT ''
        )
        """
    )
    work_order_repo.insert_work_order(
        conn,
        {"mo_id": "MO-1", "sku_id": "SKU-1", "line_code": "L1", "plan_qty": 100.0, "plan_hours": 2.0, "is_frozen": 1},
    )
    work_order_repo.insert_work_order(
        conn,
        {"mo_id": "MO-2", "sku_id": "SKU-1", "line_code": "L1", "plan_qty": 200.0, "plan_hours": 4.0, "is_frozen": 0},
    )

    # 非法列名必须拒绝
    with pytest.raises(ValueError, match="非法列名"):
        work_order_repo.update_work_order_fields(conn, "MO-2", {"not_a_column": 1})

    # only_unfrozen 保护冻结单
    assert work_order_repo.update_work_order_fields(conn, "MO-1", {"line_code": "L2"}, only_unfrozen=True) == 0
    assert work_order_repo.update_work_order_fields(conn, "MO-2", {"line_code": "L2"}, only_unfrozen=True) == 1
    assert conn.execute("SELECT line_code FROM work_orders WHERE mo_id = 'MO-1'").fetchone()[0] == "L1"
    assert conn.execute("SELECT line_code FROM work_orders WHERE mo_id = 'MO-2'").fetchone()[0] == "L2"

    # 快照恢复自动删除多余工单并还原原值
    cnt = work_order_repo.restore_work_orders_snapshot(
        conn,
        [{"mo_id": "MO-1", "sku_id": "SKU-1", "line_code": "L1", "plan_qty": 120.0, "plan_hours": 2.4, "is_frozen": 1}],
    )
    assert cnt == 1
    assert conn.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0] == 1
    assert conn.execute("SELECT plan_qty FROM work_orders WHERE mo_id = 'MO-1'").fetchone()[0] == 120.0
    conn.close()
