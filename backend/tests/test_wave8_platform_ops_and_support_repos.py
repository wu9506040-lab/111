"""Wave 8 架构演进回归：平台运维三表与需求/工程支撑四表仓储收口。

验证：
1. aps_orchestration_operators / operation_snapshots / connector_outbox / cleaning_logs /
   factor_contributions / forecast_versions / sku_changeover_matrix 在 backend/app/services/ 下均已 0 多写；
2. platform_ops_repo 对编排算子（含 is_locked 保护）、操作快照状态流转与 Outbox 投递/死信/重放全生命周期均严格成立；
3. demand_forecast_repo 新增三表方法与 mfg_engineering_repo.sku_changeover_matrix 方法均严格成立。
"""

from __future__ import annotations

import sqlite3

import pytest

from backend.app.db.repositories import demand_forecast_repo, mfg_engineering_repo, platform_ops_repo
from backend.tests.test_wave0_ratchets import scan_multi_writer_tables


def _make_memory_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE aps_orchestration_operators (
            op_id TEXT PRIMARY KEY,
            name TEXT,
            stage TEXT,
            description TEXT,
            is_enabled INTEGER DEFAULT 1,
            is_locked INTEGER DEFAULT 0,
            seq_order INTEGER DEFAULT 10,
            params_json TEXT DEFAULT '{}',
            kb_binding TEXT DEFAULT '',
            updated_at TEXT DEFAULT ''
        );
        CREATE TABLE operation_snapshots (
            snapshot_id TEXT PRIMARY KEY,
            domain TEXT,
            action_label TEXT,
            target_ref TEXT,
            payload_json TEXT,
            status TEXT,
            actor TEXT,
            version_name TEXT DEFAULT '',
            module_type TEXT DEFAULT '',
            note TEXT DEFAULT '',
            created_at TEXT,
            rolled_back_at TEXT DEFAULT ''
        );
        CREATE TABLE connector_outbox (
            outbox_id TEXT PRIMARY KEY,
            connector_id TEXT,
            idempotency_key TEXT UNIQUE,
            payload_json TEXT,
            status TEXT,
            retry_count INTEGER DEFAULT 0,
            max_retries INTEGER DEFAULT 3,
            next_retry_at TEXT DEFAULT '',
            last_http_code INTEGER DEFAULT 0,
            last_error TEXT DEFAULT '',
            created_at TEXT,
            delivered_at TEXT DEFAULT ''
        );
        CREATE TABLE cleaning_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id TEXT,
            step_name TEXT,
            target_obj TEXT,
            rule_name TEXT,
            row_count INTEGER,
            before_val TEXT,
            after_val TEXT,
            adj_val TEXT,
            status TEXT,
            logged_at TEXT,
            notes TEXT
        );
        CREATE TABLE factor_contributions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            version TEXT DEFAULT '',
            week_start TEXT,
            sku_id TEXT,
            sku_name TEXT DEFAULT '',
            factor_name TEXT,
            factor_type TEXT,
            delta_qty REAL,
            direction TEXT DEFAULT '',
            notes TEXT DEFAULT ''
        );
        CREATE TABLE enterprise_config (
            id INTEGER PRIMARY KEY,
            active_version TEXT DEFAULT 'v1.0'
        );
        INSERT INTO enterprise_config (id, active_version) VALUES (1, 'v2.0');
        CREATE TABLE forecast_versions (
            version TEXT PRIMARY KEY,
            batch_id TEXT,
            published_at TEXT,
            trigger_by TEXT,
            scope_text TEXT,
            event_count INTEGER DEFAULT 0,
            baseline_wape REAL,
            adjusted_wape REAL,
            fva REAL,
            status TEXT,
            notes TEXT
        );
        CREATE TABLE sku_changeover_matrix (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            line_code TEXT,
            from_tag TEXT,
            to_tag TEXT,
            duration_min REAL,
            needs_cip INTEGER DEFAULT 0,
            notes TEXT DEFAULT '',
            UNIQUE(line_code, from_tag, to_tag)
        );
        """
    )
    return conn


def test_wave8_seven_tables_zero_multi_writer_in_services() -> None:
    mw = scan_multi_writer_tables()
    for tbl in (
        "aps_orchestration_operators",
        "cleaning_logs",
        "connector_outbox",
        "factor_contributions",
        "forecast_versions",
        "operation_snapshots",
        "sku_changeover_matrix",
    ):
        assert tbl not in mw, f"{tbl} 仍存在多服务直写: {mw.get(tbl)}"


def test_platform_ops_repo_operators_snapshots_and_outbox() -> None:
    conn = _make_memory_db()
    assert platform_ops_repo.insert_operator_if_absent(
        conn,
        op_id="op_locked_1",
        name="冻结区硬锁",
        stage="基础约束",
        description="不可关闭",
        is_enabled=1,
        is_locked=1,
        seq_order=10,
        params_json="{}",
        kb_binding="冻结",
        updated_at="2026-12-07T08:00:00",
    ) is True
    # only_unlocked=True 时不得改写锁定算子
    platform_ops_repo.update_operator(conn, "op_locked_1", is_enabled=0, only_unlocked=True)
    assert int(conn.execute("SELECT is_enabled FROM aps_orchestration_operators WHERE op_id='op_locked_1'").fetchone()[0]) == 1

    platform_ops_repo.insert_operation_snapshot(
        conn,
        snapshot_id="SNAP-001",
        domain="aps",
        action_label="重排",
        target_ref="方案C",
        payload_json="{}",
        actor="undefined",
        created_at="2026-12-07T08:00:00",
    )
    platform_ops_repo.normalize_invalid_snapshot_actors(conn)
    platform_ops_repo.mark_snapshot_rolled_back(conn, "SNAP-001", "2026-12-07T09:00:00")
    snap = conn.execute("SELECT actor, status, rolled_back_at FROM operation_snapshots WHERE snapshot_id='SNAP-001'").fetchone()
    assert snap["actor"] == "系统"
    assert snap["status"] == "已回滚"
    assert snap["rolled_back_at"] == "2026-12-07T09:00:00"

    platform_ops_repo.insert_outbox_pending(
        conn,
        outbox_id="OBX-1",
        connector_id="ERP-1",
        idempotency_key="k1",
        payload_json="{}",
        max_retries=2,
        created_at="2026-12-07T08:00:00",
    )
    platform_ops_repo.mark_outbox_dead_letter(conn, "OBX-1", retry_count=2, http_code=504, last_error="timeout")
    assert conn.execute("SELECT status FROM connector_outbox WHERE outbox_id='OBX-1'").fetchone()[0] == "dead_letter"
    platform_ops_repo.replay_outbox_pending(conn, "OBX-1")
    assert conn.execute("SELECT status, retry_count FROM connector_outbox WHERE outbox_id='OBX-1'").fetchone()[:] == ("pending", 0)
    platform_ops_repo.mark_outbox_delivered(conn, "OBX-1", http_code=200, delivered_at="2026-12-07T09:10:00", retry_count=1)
    assert conn.execute("SELECT status, last_http_code FROM connector_outbox WHERE outbox_id='OBX-1'").fetchone()[:] == ("delivered", 200)


def test_demand_and_mfg_support_tables_lifecycle() -> None:
    conn = _make_memory_db()
    demand_forecast_repo.insert_cleaning_log_row(
        conn, ("B1", "去重", "SKU-1", "KB-001", 1, "10", "0", "0", "已处理", "2026-12-07", "ok")
    )
    assert conn.execute("SELECT COUNT(*) FROM cleaning_logs").fetchone()[0] == 1

    demand_forecast_repo.insert_factor_contribution(
        conn,
        version="v2.0",
        week_start="2026-12-07",
        sku_id="SKU-1",
        sku_name="酥心糖",
        factor_name="实时天气修正",
        factor_type="外部天气",
        delta_qty=12.5,
        notes="降温",
    )
    demand_forecast_repo.delete_factor_contributions_for_factor_weeks(
        conn, factor_name="实时天气修正", version="v2.0", weeks=["2026-12-07"]
    )
    assert conn.execute("SELECT COUNT(*) FROM factor_contributions").fetchone()[0] == 0

    demand_forecast_repo.publish_forecast_version(
        conn,
        version="v1.0",
        batch_id="B1",
        published_at="2026-12-07",
        trigger_by="auto",
        scope_text="10 SKU",
        event_count=0,
        baseline_wape=12.0,
        adjusted_wape=11.0,
        fva=1.0,
        notes="init",
    )
    demand_forecast_repo.publish_forecast_version(
        conn,
        version="v2.0",
        batch_id="B2",
        published_at="2026-12-08",
        trigger_by="auto",
        scope_text="10 SKU",
        event_count=0,
        baseline_wape=11.5,
        adjusted_wape=10.5,
        fva=1.0,
        notes="v2",
    )
    demand_forecast_repo.update_active_forecast_version_event_count(conn, 5)
    assert conn.execute("SELECT status FROM forecast_versions WHERE version='v1.0'").fetchone()[0] == "已归档"
    assert conn.execute("SELECT status, event_count FROM forecast_versions WHERE version='v2.0'").fetchone()[:] == ("已发布", 5)
    demand_forecast_repo.rollback_published_forecast_version(conn, "v1.0")
    assert conn.execute("SELECT status FROM forecast_versions WHERE version='v1.0'").fetchone()[0] == "已发布"

    mfg_engineering_repo.insert_sku_changeover_if_absent(
        conn, line_code="L1", from_tag="坚果", to_tag="水果", duration_min=45.0, needs_cip=1, notes="深洗"
    )
    rid = int(conn.execute("SELECT id FROM sku_changeover_matrix WHERE line_code='L1'").fetchone()[0])
    mfg_engineering_repo.upsert_sku_changeover(
        conn, line_code="L1", from_tag="坚果", to_tag="水果", duration_min=50.0, needs_cip=1, notes="升级", existing_id=rid
    )
    assert float(conn.execute("SELECT duration_min FROM sku_changeover_matrix WHERE id=?", (rid,)).fetchone()[0]) == pytest.approx(50.0)
    mfg_engineering_repo.delete_sku_changeover_by_id(conn, rid)
    assert conn.execute("SELECT COUNT(*) FROM sku_changeover_matrix").fetchone()[0] == 0
