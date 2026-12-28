"""Wave 12 终局回归测试：全库最后 9 张跨服务多写表收口（9 -> 0 彻底清零）。"""

from __future__ import annotations

import sqlite3

from backend.app.db.repositories import knowledge_rule_repo, platform_ops_repo
from backend.tests.test_wave0_ratchets import scan_multi_writer_tables


def _make_memory_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE kb_chunks (
            chunk_id TEXT PRIMARY KEY,
            doc_id TEXT,
            filename TEXT,
            section_title TEXT,
            page_no INTEGER,
            chunk_index INTEGER,
            content TEXT,
            keywords TEXT,
            embedding_json TEXT,
            created_at TEXT
        );
        CREATE TABLE audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            actor TEXT,
            action TEXT,
            target TEXT,
            detail TEXT,
            created_at TEXT,
            logged_at TEXT,
            action_type TEXT,
            target_obj TEXT,
            before_val TEXT,
            after_val TEXT,
            approval_status TEXT,
            notes TEXT
        );
        CREATE TABLE autonomy_policy (
            id INTEGER PRIMARY KEY,
            autonomy_mode TEXT,
            auto_clean_low_risk INTEGER,
            max_demand_total_delta_pct REAL,
            max_aps_ot_cost_increase REAL,
            auto_adopt_clean_factors INTEGER,
            auto_merge_delay_minutes INTEGER,
            auto_merge_clock_mode TEXT,
            auto_merge_work_start TEXT,
            auto_merge_work_end TEXT,
            auto_merge_risk_ceiling TEXT,
            revert_window_hours INTEGER,
            max_auto_merges_per_day INTEGER,
            trust_window_days INTEGER,
            trust_min_samples INTEGER,
            trust_adoption_threshold REAL,
            updated_at TEXT
        );
        CREATE TABLE auto_plan_schedule (
            id INTEGER PRIMARY KEY,
            is_enabled INTEGER,
            cadence TEXT,
            run_weekday INTEGER,
            run_time TEXT,
            run_times_json TEXT,
            run_weekdays_json TEXT,
            timezone TEXT,
            interval_hours INTEGER,
            factory TEXT,
            notify_mode TEXT,
            notify_time TEXT,
            quiet_hours_start TEXT,
            quiet_hours_end TEXT,
            notify_channels_json TEXT,
            remind_before_auto_merge_minutes INTEGER,
            escalate_after_minutes INTEGER,
            escalate_target_role TEXT,
            last_run_at TEXT,
            next_run_at TEXT,
            last_run_id TEXT,
            updated_at TEXT,
            lock_token TEXT DEFAULT '',
            locked_until TEXT DEFAULT ''
        );
        CREATE TABLE external_connectors (
            connector_id TEXT PRIMARY KEY,
            name TEXT,
            system_type TEXT,
            direction TEXT,
            endpoint_url TEXT,
            auth_header_enc TEXT,
            target_table TEXT,
            schedule_cron TEXT,
            is_enabled INTEGER,
            last_sync_at TEXT,
            last_status TEXT,
            created_at TEXT
        );
        CREATE TABLE gov_change_requests (
            cr_no TEXT PRIMARY KEY,
            created_at TEXT,
            scenario TEXT,
            scope TEXT,
            kpi_preview_json TEXT,
            status TEXT,
            actor TEXT,
            note TEXT,
            kind TEXT DEFAULT '',
            before_json TEXT DEFAULT '',
            after_json TEXT DEFAULT '',
            diff_json TEXT DEFAULT '',
            payload_json TEXT DEFAULT '',
            decided_by TEXT DEFAULT '',
            decided_at TEXT DEFAULT '',
            snapshot_id TEXT DEFAULT ''
        );
        CREATE TABLE gov_quarantine (
            item_id TEXT PRIMARY KEY,
            detected_at TEXT,
            source_system TEXT,
            entity TEXT,
            issue TEXT,
            raw_value TEXT,
            expected_value TEXT,
            affected_rows INTEGER,
            status TEXT,
            owner TEXT,
            note TEXT,
            resolved_at TEXT,
            resolved_by TEXT DEFAULT '',
            fixed_json TEXT DEFAULT '',
            raw_json TEXT DEFAULT '',
            target_table TEXT DEFAULT '',
            batch_ref TEXT DEFAULT ''
        );
        CREATE TABLE review_todos (
            todo_id TEXT PRIMARY KEY,
            category TEXT,
            priority TEXT,
            title TEXT,
            detail TEXT,
            related_id TEXT,
            status TEXT,
            created_at TEXT,
            due_date TEXT,
            owner TEXT,
            handler TEXT,
            handled_at TEXT,
            conclusion TEXT
        );
        CREATE TABLE trace_spans (
            span_id TEXT PRIMARY KEY,
            trace_id TEXT,
            parent_span_id TEXT,
            span_kind TEXT,
            name TEXT,
            status TEXT,
            started_at TEXT,
            elapsed_ms INTEGER,
            attributes_json TEXT
        );
        """
    )
    return conn


def test_wave12_zero_multi_writer_tables_across_entire_codebase() -> None:
    counts = scan_multi_writer_tables()
    for tbl in (
        "audit_logs",
        "auto_plan_schedule",
        "autonomy_policy",
        "external_connectors",
        "gov_change_requests",
        "gov_quarantine",
        "kb_chunks",
        "review_todos",
        "trace_spans",
    ):
        assert tbl not in counts, f"{tbl} 仍存在跨服务直写: {counts.get(tbl)}"
    assert counts == {}, f"全库多写表应已彻底清零，实际剩余: {counts}"


def test_wave12_kb_chunks_repo_lifecycle() -> None:
    conn = _make_memory_db()
    try:
        knowledge_rule_repo.insert_kb_chunk(
            conn,
            chunk_id="CHK-W12-1",
            doc_id="DOC-W12",
            filename="sop_manual.pdf",
            section_title="产销协同规则",
            page_no=1,
            chunk_index=0,
            content="高峰期提前备库上限 6 周。",
            keywords="备库,高峰期",
            embedding_json="[0.1, 0.2]",
            created_at="2026-12-07T08:00:00",
        )
        assert int(conn.execute("SELECT COUNT(*) FROM kb_chunks WHERE doc_id='DOC-W12'").fetchone()[0]) == 1
        assert knowledge_rule_repo.delete_kb_chunks_by_doc(conn, "DOC-W12") == 1
        assert int(conn.execute("SELECT COUNT(*) FROM kb_chunks WHERE doc_id='DOC-W12'").fetchone()[0]) == 0
    finally:
        conn.close()


def test_wave12_platform_ops_final_eight_tables_lifecycle() -> None:
    conn = _make_memory_db()
    try:
        # 1. audit_logs
        platform_ops_repo.insert_audit_log_simple(
            conn,
            actor="planner",
            action="toggle_feature",
            target="mold_constraint",
            detail="enabled=true",
            created_at="2026-12-07T08:00:00",
        )
        platform_ops_repo.insert_audit_log_imported(
            conn,
            logged_at="2026-12-07T08:05:00",
            actor="planner",
            action_type="文件导入",
            target_obj="sales.csv",
            before_val="0",
            after_val="10",
            approval_status="已生效",
            notes="w12",
        )
        assert int(conn.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0]) == 2

        # 2. autonomy_policy
        platform_ops_repo.seed_default_autonomy_policy(conn, updated_at="2026-12-07T08:00:00")
        assert platform_ops_repo.update_autonomy_policy_fields(
            conn, {"autonomy_mode": "auto_low_risk", "max_auto_merges_per_day": 5}, updated_at="2026-12-07T09:00:00"
        ) == 1
        assert conn.execute("SELECT autonomy_mode FROM autonomy_policy WHERE id=1").fetchone()["autonomy_mode"] == "auto_low_risk"

        # 3. auto_plan_schedule
        platform_ops_repo.seed_default_auto_plan_schedule(
            conn, next_run_at="2026-12-08T06:30:00", updated_at="2026-12-07T08:00:00"
        )
        assert platform_ops_repo.enable_schedule_v15_1_upgrade(
            conn, next_run_at="2026-12-08T06:30:00", updated_at="2026-12-07T08:10:00"
        ) == 1
        assert platform_ops_repo.update_auto_plan_schedule_fields(
            conn, {"cadence": "daily", "factory": "DG"}, updated_at="2026-12-07T08:20:00"
        ) == 1
        assert platform_ops_repo.acquire_auto_plan_schedule_lock(
            conn, token="TOK-1", lease_until="2026-12-07T09:00:00", now_str="2026-12-07T08:30:00"
        ) == 1
        assert platform_ops_repo.release_auto_plan_schedule_lock(conn, token="TOK-1") == 1

        # 4. external_connectors
        platform_ops_repo.insert_external_connector(
            conn,
            connector_id="CONN-W12",
            name="ERP连接器",
            system_type="ERP",
            direction="inbound",
            endpoint_url="https://erp.example.local/api",
            auth_header_enc="enc_tok",
            target_table="sales_history",
            schedule_cron="0 6 * * *",
            is_enabled=1,
            created_at="2026-12-07T08:00:00",
        )
        assert platform_ops_repo.update_external_connector(
            conn,
            "CONN-W12",
            name="ERP连接器v2",
            system_type="ERP",
            direction="inbound",
            endpoint_url="https://erp.example.local/v2",
            target_table="sales_history",
            schedule_cron="0 7 * * *",
            is_enabled=1,
        ) == 1
        assert platform_ops_repo.update_external_connector_sync_status(
            conn, "CONN-W12", last_sync_at="2026-12-07T09:00:00", last_status="成功"
        ) == 1

        # 5. gov_change_requests
        platform_ops_repo.insert_change_request_simple(
            conn,
            cr_no="CR-LEGACY",
            created_at="2026-12-06",
            scenario="旧变更",
            scope="全厂",
            kpi_preview_json="{}",
            status="待审批",
            actor="planner",
            note="旧单",
        )
        assert platform_ops_repo.archive_legacy_change_requests(conn) == 1
        platform_ops_repo.insert_change_request_full(
            conn,
            cr_no="CR-W12",
            created_at="2026-12-07",
            scenario="产线参数变更",
            scope="L1",
            kpi_preview_json="{}",
            status="待审批",
            actor="planner",
            note="w12",
            kind="config",
            before_json="{}",
            after_json="{}",
            diff_json='[{"field":"shift"}]',
            payload_json="{}",
        )
        assert platform_ops_repo.decide_change_request(
            conn, "CR-W12", status="已批准", decided_by="admin", decided_at="2026-12-07T10:00:00", snapshot_id="SNAP-1"
        ) == 1
        assert platform_ops_repo.rename_change_request_no(conn, "CR-W12", "CR-W12-FINAL") == 1

        # 6. gov_quarantine
        assert platform_ops_repo.upsert_quarantine_item(
            conn,
            item_id="Q-W12-1",
            detected_at="2026-12-07T08:00:00",
            source_system="ERP/CSV上传",
            entity="sales.csv",
            issue="负销量",
            raw_value="-10",
            expected_value=">=0",
            affected_rows=1,
            owner="数据管理员",
            note="首次",
            has_ext=True,
            raw_json='{"qty":-10}',
            target_table="sales_history",
            batch_ref="B-W12",
        ) == "inserted"
        assert platform_ops_repo.resolve_quarantine_item(
            conn, "Q-W12-1", status="已修复", resolved_at="2026-12-07T09:00:00", resolved_by="planner", fixed_json='{"qty":10}'
        ) == 1
        assert platform_ops_repo.delete_quarantine_by_sources(conn, ("ERP/CSV上传",)) == 1

        # 7. review_todos
        platform_ops_repo.insert_review_todo(
            conn,
            (
                "TODO-W12", "事件审核", "高", "审核促销事件", "详情", "E-1",
                "待处理", "2026-12-07", "2026-12-09", "计划员", "", "", "",
            ),
        )
        assert platform_ops_repo.update_review_todo_status(
            conn, "TODO-W12", status="已完成", handler="admin", handled_at="2026-12-07T10:00:00", conclusion="已确认"
        ) == 1

        # 8. trace_spans
        platform_ops_repo.insert_trace_span(
            conn,
            span_id="SPN-DEMO-W12",
            trace_id="TR-W12",
            parent_span_id="",
            span_kind="tool",
            name="demo_span",
            status="ok",
            started_at="2026-12-07T08:00:00",
            elapsed_ms=12,
            attributes_json="{}",
        )
        assert platform_ops_repo.delete_demo_trace_spans(conn) == 1
    finally:
        conn.close()
