"""Wave 11 回归测试：需求/预测/因子与版本分支域 10 表仓储收口（19 -> 9）。"""

from __future__ import annotations

import sqlite3

from backend.app.db.repositories import demand_forecast_repo, platform_ops_repo
from backend.tests.test_wave0_ratchets import scan_multi_writer_tables


def _make_memory_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE event_weekly_impacts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id TEXT,
            week_start TEXT,
            week_end TEXT,
            sku_id TEXT,
            delta_qty REAL,
            status TEXT,
            event_type TEXT,
            notes TEXT
        );
        CREATE TABLE factor_definitions (
            factor_id TEXT PRIMARY KEY,
            factor_name TEXT UNIQUE,
            factor_type TEXT,
            source_mode TEXT,
            future_availability TEXT,
            applicable_categories_json TEXT,
            lag_weeks INTEGER,
            corr_threshold REAL,
            vif_threshold REAL,
            formula_spec_json TEXT,
            description TEXT,
            is_enabled INTEGER,
            is_builtin INTEGER,
            owner TEXT,
            updated_at TEXT
        );
        CREATE TABLE factor_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            logged_at TEXT,
            factor_name TEXT,
            correlation REAL,
            vif REAL,
            verdict TEXT,
            reason TEXT,
            trigger_by TEXT,
            owner TEXT,
            batch_id TEXT
        );
        CREATE TABLE factor_values (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            week_start TEXT,
            week_end TEXT,
            sku_id TEXT,
            sku_name TEXT,
            factor_name TEXT,
            value REAL,
            unit TEXT,
            data_source TEXT,
            is_missing TEXT,
            notes TEXT
        );
        CREATE TABLE sku_consensus_overrides (
            version TEXT NOT NULL,
            week_start TEXT NOT NULL,
            sku_id TEXT NOT NULL,
            override_qty REAL,
            note TEXT,
            updated_by TEXT,
            updated_at TEXT,
            PRIMARY KEY (version, week_start, sku_id)
        );
        CREATE TABLE sku_model_selection (
            sku_id TEXT PRIMARY KEY,
            sku_name TEXT,
            selected_model TEXT,
            wape_baseline REAL,
            wape_with_events REAL,
            fva REAL,
            mae REAL,
            runner_up_model TEXT,
            runner_up_wape REAL,
            selection_reason TEXT,
            history_weeks INTEGER,
            bias_baseline REAL,
            bias_with_events REAL,
            degrade_note TEXT,
            notes TEXT
        );
        CREATE TABLE pipeline_batches (
            batch_id TEXT PRIMARY KEY,
            batch_type TEXT,
            started_at TEXT,
            ended_at TEXT,
            duration TEXT,
            status TEXT,
            input_desc TEXT,
            output_desc TEXT,
            anomaly_cnt INTEGER,
            notes TEXT
        );
        CREATE TABLE pipeline_steps (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id TEXT,
            step_no INTEGER,
            step_name TEXT,
            status TEXT,
            duration_ms INTEGER,
            input_rows INTEGER,
            output_rows INTEGER,
            anomaly_msg TEXT,
            notes TEXT
        );
        CREATE TABLE plan_branches (
            branch_id TEXT PRIMARY KEY,
            parent_branch_id TEXT,
            base_version_id TEXT,
            kind TEXT,
            source TEXT,
            status TEXT,
            risk_level TEXT,
            owner_role TEXT,
            title TEXT,
            trigger_reason TEXT,
            payload_json TEXT,
            options_json TEXT,
            chosen_option TEXT,
            impact_json TEXT,
            diff_summary_json TEXT,
            snapshot_id TEXT,
            merged_version_id TEXT,
            auto_merge_paused INTEGER,
            notify_at TEXT,
            notified_at TEXT,
            pre_merge_reminded_at TEXT,
            auto_merge_at TEXT,
            escalate_at TEXT,
            escalated_at TEXT,
            actor TEXT,
            trace_id TEXT,
            created_at TEXT,
            merged_at TEXT
        );
        CREATE TABLE plan_versions (
            version_id TEXT PRIMARY KEY,
            domain TEXT,
            version_tag TEXT,
            status TEXT,
            is_active INTEGER,
            created_by TEXT,
            created_at TEXT,
            notes TEXT,
            kpi_summary_json TEXT,
            snapshot_payload_json TEXT
        );
        """
    )
    return conn


def test_wave11_ten_tables_consolidated_and_ratchet_at_9() -> None:
    counts = scan_multi_writer_tables()
    for tbl in (
        "event_weekly_impacts",
        "factor_definitions",
        "factor_logs",
        "factor_values",
        "pipeline_batches",
        "pipeline_steps",
        "plan_branches",
        "plan_versions",
        "sku_consensus_overrides",
        "sku_model_selection",
    ):
        assert tbl not in counts, f"{tbl} 仍存在跨服务直写: {counts.get(tbl)}"
    assert len(counts) <= 9, f"多写表总数未收口至 <=9: {len(counts)}"


def test_wave11_demand_and_factor_six_tables_lifecycle() -> None:
    conn = _make_memory_db()
    try:
        # 1. event_weekly_impacts
        demand_forecast_repo.insert_event_weekly_impact(
            conn, event_id="E-W11", week_start="2026-12-07", week_end="2026-12-13",
            sku_id="SKU-1001", delta_qty=120.0, status="待审核", event_type="促销", notes="初始",
        )
        assert demand_forecast_repo.update_event_weekly_impacts_notes(conn, "E-W11", "补填原因") == 1
        assert demand_forecast_repo.update_event_weekly_impacts_status(conn, "E-W11", "已采纳") == 1
        assert demand_forecast_repo.delete_event_weekly_impacts(conn, "E-W11") == 1

        # 2. factor_definitions
        demand_forecast_repo.insert_factor_definition(
            conn,
            {
                "factor_id": "F-W11", "factor_name": "测试因子", "factor_type": "外部",
                "source_mode": "imported_table", "future_availability": "known_future",
                "applicable_categories_json": '["all"]', "lag_weeks": 0, "corr_threshold": 0.3,
                "vif_threshold": 5.0, "formula_spec_json": "{}", "description": "desc",
                "is_enabled": 0, "is_builtin": 0, "owner": "planner", "updated_at": "2026-12-07",
            },
        )
        assert demand_forecast_repo.enable_factor_definition_by_name(conn, "测试因子", updated_at="2026-12-08") == 1
        assert int(conn.execute("SELECT is_enabled FROM factor_definitions WHERE factor_id='F-W11'").fetchone()["is_enabled"]) == 1

        # 3. factor_logs & factor_values
        demand_forecast_repo.insert_factor_log(
            conn, logged_at="2026-12-07", factor_name="测试因子", correlation=0.55, vif=1.2,
            verdict="白名单", reason="显著", trigger_by="自动", owner="planner", batch_id="B-1",
        )
        demand_forecast_repo.insert_factor_value(
            conn, sku_id="SKU-1001", week_start="2026-12-07", factor_name="测试因子",
            value=1.5, is_missing="否", data_source="auto_derived",
        )
        assert demand_forecast_repo.delete_factor_values(conn, "测试因子", data_source="auto_derived") == 1

        # 4. sku_consensus_overrides
        demand_forecast_repo.upsert_sku_consensus_override(
            conn, version="v1.0", week_start="2026-12-14", sku_id="SKU-1001",
            override_qty=500.0, note="人工调整", updated_by="planner", updated_at="2026-12-07",
        )
        assert demand_forecast_repo.update_sku_consensus_override_qty(
            conn, version="v1.0", week_start="2026-12-14", sku_id="SKU-1001",
            override_qty=520.0, updated_by="planner", updated_at="2026-12-08",
        ) == 1
        assert demand_forecast_repo.delete_future_sku_consensus_overrides(conn, "SKU-1001", "2026-12-07") == 1

        # 5. sku_model_selection
        demand_forecast_repo.upsert_sku_model_selection_full(
            conn,
            {
                "sku_id": "SKU-1001", "sku_name": "沙琪玛", "selected_model": "LightGBM",
                "wape_baseline": 12.1, "wape_with_events": 10.5, "fva": 1.6, "mae": 45.0,
                "runner_up_model": "Prophet", "runner_up_wape": 13.4, "selection_reason": "最优",
                "history_weeks": 104, "bias_baseline": 1.2, "bias_with_events": 0.4,
                "degrade_note": "", "notes": "w11",
            },
        )
        assert demand_forecast_repo.update_sku_model_selection_override(
            conn, sku_id="SKU-1001", selected_model="SARIMA", selection_reason="人工覆盖", notes="override"
        ) == 1
        assert conn.execute("SELECT selected_model FROM sku_model_selection WHERE sku_id='SKU-1001'").fetchone()["selected_model"] == "SARIMA"
    finally:
        conn.close()


def test_wave11_pipeline_and_plan_branch_version_lifecycle() -> None:
    conn = _make_memory_db()
    try:
        platform_ops_repo.insert_pipeline_batch(
            conn, batch_id="B-W11", batch_type="自动", started_at="2026-12-07", ended_at="2026-12-07",
            duration="2s", status="成功", input_desc="in", output_desc="out", anomaly_cnt=0, notes="",
        )
        platform_ops_repo.insert_pipeline_step(
            conn, batch_id="B-W11", step_no=1, step_name="清洗", status="成功",
            duration_ms=120, input_rows=100, output_rows=100, anomaly_msg="", notes="",
        )
        assert int(conn.execute("SELECT COUNT(*) FROM pipeline_steps WHERE batch_id='B-W11'").fetchone()[0]) == 1

        platform_ops_repo.insert_plan_branch(
            conn,
            {
                "branch_id": "BR-W11", "parent_branch_id": "main", "base_version_id": "PV-1",
                "kind": "demand_override", "source": "manual", "status": "awaiting_confirm",
                "risk_level": "yellow", "owner_role": "需求计划员", "title": "测试分支",
                "trigger_reason": "test", "payload_json": "{}", "options_json": "[]",
                "chosen_option": "", "impact_json": "{}", "diff_summary_json": "{}",
                "snapshot_id": "", "merged_version_id": "", "auto_merge_paused": 0,
                "notify_at": "", "notified_at": "", "pre_merge_reminded_at": "",
                "auto_merge_at": "", "escalate_at": "", "escalated_at": "",
                "actor": "planner", "trace_id": "t1", "created_at": "2026-12-07", "merged_at": "",
            },
        )
        assert platform_ops_repo.update_plan_branch_fields(
            conn, "BR-W11", {"status": "merged", "chosen_option": "确认合并", "merged_at": "2026-12-08"}
        ) == 1

        platform_ops_repo.insert_plan_version(
            conn, version_id="PV-W11-1", domain="demand", version_tag="v1", status="published",
            is_active=1, created_by="planner", created_at="2026-12-07", notes="",
            kpi_summary_json="{}", snapshot_payload_json="{}",
        )
        assert platform_ops_repo.deactivate_plan_versions_for_domain(conn, "demand") == 1
        assert platform_ops_repo.set_plan_version_active(conn, "PV-W11-1", 1) == 1
    finally:
        conn.close()
