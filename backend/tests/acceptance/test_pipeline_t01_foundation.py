"""S-PIPE-T01 地基验收：A21 / A33 / A36 + 010 幂等 + 共享模块契约。

判据来源：SDD规格-8步流水线.md A21（审计 append-only）、A33（泄漏硬拦 15 组）、
A36（九表字段/RLS/索引）；施工图纸-终版.md §15.2 / §15.6.5 / §15.8。

运行：cd E:/xiangmu && python -m pytest backend/tests/acceptance/test_pipeline_t01_foundation.py -v
DB 取证用独立临时库 sft_pipe_t01_verify_<pid>，fixture teardown 清理。
"""

from __future__ import annotations

import os
import subprocess
import uuid
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from backend.app.services.pipeline.shared.errors import (
    INSUFFICIENT_SAMPLE_GATE,
    LEAK_GUARD_VIOLATION,
    PIPE_ADMISSION_LIMITED,
    PIPE_ADMISSION_OBSERVE,
    PIPE_ADMISSION_REJECTED,
    PIPE_ADMISSION_UPGRADE_UNMET,
    PIPE_CALIBER_PENDING,
    PIPE_EVIDENCE_INSUFFICIENT,
    PIPE_GATE_NOT_PASSED,
    PIPE_KNOWN_AT_ASSERT,
    PIPE_NO_TIMESTAMP,
    PIPE_PSEUDO_CORRELATION_ELIMINATED,
    PIPE_REFERENCE_BEFORE_CONFIRM,
    PIPE_TRACE_NOT_FOUND,
    PipelineError,
    gate_failed,
    http_status_for,
    is_bypassable,
)
from backend.app.services.pipeline.shared.known_at_assert import (
    KNOWN_AT_AFTER_AS_OF,
    KNOWN_AT_AFTER_ORIGIN,
    OCCURRED_AFTER_AS_OF,
    KnownAtAssertionError,
    assert_known_at_batch,
    check_known_at_batch,
)
from backend.app.services.pipeline.shared.refs import (
    deterministic_ref,
    idempotency_key,
    new_confirmation_ref,
    new_event_id,
    new_promote_ref,
)
from backend.app.services.pipeline.shared.response import (
    error_response,
    exception_response,
    ok,
)
from backend.app.services.pipeline.shared.state_machine import (
    ADMISSION,
    ADMISSION_ENABLED,
    ADMISSION_LIMITED,
    ADMISSION_OBSERVE,
    ADMISSION_REJECTED,
    FACTOR_LIFECYCLE,
    LIFE_AGREED,
    LIFE_DEMOTED,
    LIFE_PUBLISHED,
    LIFE_TRACKING,
    LIFE_UNREGISTERED,
    PIPELINE_EXECUTION,
    SHORTAGE_COVERAGE_LOW,
    SHORTAGE_DATA_SHORT,
    SHORTAGE_UNRESOLVABLE,
    STAGE_ACCESS,
    STAGE_BACKTEST,
    STAGE_PROBE,
    STAGE_TERMINATED,
    StateMachineError,
    assert_before_confirm,
    assert_promote_ref,
    assert_upgrade_conditions,
    can_enter_prediction,
    map_verdict_to_admission,
)

ROOT = Path(__file__).resolve().parents[3]
CONTAINER = "sft-pg16"
DB = f"sft_pipe_t01_verify_{os.getpid()}"
TENANT = "11111111-1111-1111-1111-111111111111"
UTC = timezone.utc
AS_OF = datetime(2026, 6, 1, tzinfo=UTC)
ORIGIN = datetime(2026, 5, 15, tzinfo=UTC)
KNOWN = datetime(2026, 5, 1, tzinfo=UTC)
OCCURRED = datetime(2026, 4, 1, tzinfo=UTC)

AUDIT_TABLES = (
    "pipeline_elimination_audit",
    "pipeline_factor_lifecycle",
    "pipeline_demotion_alert",
    "pipeline_trace_event",
)
ALL_TABLES = (
    "pipeline_probe_report",
    "pipeline_caliber_confirmation",
    "pipeline_impact_candidate",
    "pipeline_robustness_result",
    "pipeline_elimination_audit",
    "pipeline_factor_lifecycle",
    "pipeline_tracking_weekly",
    "pipeline_demotion_alert",
    "pipeline_trace_card",
    "pipeline_trace_event",
)
EXPECTED_INDEXES: Mapping[str, str] = {
    "pipeline_probe_report": "idx_probe_report_tenant_source_asof",
    "pipeline_caliber_confirmation": "idx_caliber_confirm_tenant_report_status",
    "pipeline_impact_candidate": "idx_impact_cand_tenant_caliber_verdict_lag",
    "pipeline_robustness_result": "idx_robust_result_tenant_candidate_gate",
    "pipeline_elimination_audit": "idx_elim_audit_tenant_candidate_event",
    "pipeline_factor_lifecycle": "idx_factor_life_tenant_feature_state_ver",
    "pipeline_tracking_weekly": "idx_tracking_weekly_tenant_feature_promote_week",
    "pipeline_demotion_alert": "idx_demotion_alert_tenant_feature_type_asof",
    "pipeline_trace_card": "idx_trace_card_tenant_source_asof",
    "pipeline_trace_event": "idx_trace_event_tenant_source_event",
}
# §15.2 字段清单（关键字段全集），A36 逐表核对。
EXPECTED_FIELDS: Mapping[str, tuple[str, ...]] = {
    "pipeline_probe_report": (
        "report_id", "tenant_id", "source_ref", "field_type", "time_granularity",
        "timestamp_column", "known_at_derivable", "known_at_basis", "coverage",
        "null_rate", "unit_inferred", "row_count", "probe_verdict"),
    "pipeline_caliber_confirmation": (
        "confirmation_id", "tenant_id", "report_ref", "factor_set_group",
        "three_answers", "known_at_strategy", "business_known_approval_ref",
        "coverage_sample_n", "confirmation_ref", "outlier_handling", "status"),
    "pipeline_impact_candidate": (
        "candidate_id", "tenant_id", "caliber_ref", "group_ref", "feature_ref",
        "coefficient_type", "detrend_method", "lag_k", "n_comparisons",
        "alpha_family", "ci_lower", "actual_basis", "evidence_grade", "verdict",
        "shift_check", "group_consistency"),
    "pipeline_robustness_result": (
        "result_id", "tenant_id", "candidate_ref", "gate_name", "split_rule",
        "threshold", "measured_ref", "verdict", "protocol_ref", "actual_basis",
        "evidence_grade", "executor"),
    "pipeline_elimination_audit": (
        "event_id", "tenant_id", "candidate_ref", "feature_ref", "version",
        "experiment_id", "failed_gate", "gate_thresholds_ref", "n_comparisons",
        "alpha_family", "evidence_grade", "executor", "reason_code",
        "reason_text", "event_ref"),
    "pipeline_factor_lifecycle": (
        "lifecycle_id", "tenant_id", "feature_id", "version", "state", "from_state",
        "confirmation_ref", "promote_ref", "evidence_grade", "owner_role", "actor",
        "reason_code", "event_ref"),
    "pipeline_tracking_weekly": (
        "track_id", "tenant_id", "feature_id", "version", "promote_ref",
        "week_index", "wape", "baseline_wape", "delta_pp", "ci_lower", "n_points",
        "actual_basis", "evidence_grade", "verdict", "sample_ref"),
    "pipeline_demotion_alert": (
        "alert_id", "tenant_id", "feature_id", "version", "promote_ref",
        "week_index", "delta_pp", "ci_lower", "n_points", "conditions_met",
        "alert_type", "cause_class", "notice_ref", "wording_ref", "event_ref"),
    "pipeline_trace_card": (
        "tenant_id", "source_ref", "probe_report_ref", "stage", "verdict",
        "admission_state", "source_label", "subgroup_scope", "stop_reason_code",
        "stop_reason_human", "next_action", "evidence_ref"),
    "pipeline_trace_event": (
        "event_id", "tenant_id", "source_ref", "from_stage", "to_stage",
        "from_verdict", "to_verdict", "stop_reason_code", "event_ref"),
}


def psql(
    sql: str, *, db: str = DB, tuples: bool = False, stop: bool = True
) -> tuple[int, str]:
    cmd = ["docker", "exec", "-i", CONTAINER, "psql", "-U", "postgres", "-d", db, "-X"]
    if tuples:
        cmd += ["-t", "-A"]
    if stop:
        cmd += ["-v", "ON_ERROR_STOP=1"]
    cmd += ["-f", "-"]
    proc = subprocess.run(
        cmd, input=sql, text=True, encoding="utf-8", capture_output=True, check=False
    )
    return proc.returncode, proc.stdout + proc.stderr


def psql_file(name: str, *, db: str = DB) -> tuple[int, str]:
    text = (ROOT / "backend" / "db" / "migrations" / name).read_text(encoding="utf-8")
    return psql(text, db=db)


def scalar(sql: str) -> str:
    rc, out = psql(sql, tuples=True)
    assert rc == 0, out
    return out.strip()


def snapshot_sql() -> str:
    return """SELECT
      (SELECT count(*) FROM information_schema.tables
        WHERE table_schema='public' AND table_name LIKE 'pipeline_%'),
      (SELECT count(*) FROM information_schema.columns
        WHERE table_schema='public' AND table_name LIKE 'pipeline_%'),
      (SELECT count(*) FROM pg_indexes WHERE schemaname='public' AND tablename LIKE 'pipeline_%'),
      (SELECT count(*) FROM pg_policy),
      (SELECT count(*) FROM pg_trigger WHERE tgname LIKE 'trg_pipeline_%'),
      (SELECT count(*) FROM pg_constraint WHERE conname LIKE 'ck_%' OR conname LIKE 'idx_%');"""


@pytest.fixture(scope="module")
def migrated_db():
    """独立临时库：只执行 010，teardown 删库。"""
    rc, out = psql(
        f"DROP DATABASE IF EXISTS {DB};\nCREATE DATABASE {DB};", db="postgres"
    )
    assert rc == 0, out
    rc, out = psql_file("010_pipeline_tables.sql")
    assert rc == 0, f"010 migration 执行失败: {out}"
    yield
    psql(f"DROP DATABASE IF EXISTS {DB};", db="postgres")


def row(*, known_at: object, occurred_at: object = OCCURRED, ref: str = "r") -> dict[str, object]:
    return {"ref": ref, "known_at": known_at, "occurred_at": occurred_at}


def iso(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


# ── A36：九表字段 / RLS / 索引 / 三时间字段 ──────────────────────────────────────
def test_a36_nine_tables_fields_rls_indexes(migrated_db):  # noqa: ARG001
    for table in ALL_TABLES:
        cols = {
            line.split("|")[0]
            for line in scalar(
                f"SELECT column_name FROM information_schema.columns "
                f"WHERE table_schema='public' AND table_name='{table}';"
            ).splitlines()
            if line
        }
        missing = set(EXPECTED_FIELDS[table]) - cols
        assert not missing, f"{table} 缺字段: {sorted(missing)}"
        for time_col in ("as_of", "known_at", "business_known_at", "occurred_at", "tenant_id"):
            assert time_col in cols, f"{table} 缺租户锚/时间字段 {time_col}"

        nullable, default = scalar(
            f"SELECT is_nullable, COALESCE(column_default,'') FROM information_schema.columns "
            f"WHERE table_schema='public' AND table_name='{table}' AND column_name='as_of';"
        ).split("|")
        assert nullable == "NO", f"{table}.as_of 必须必填"
        assert default == "", f"{table}.as_of 不得有默认值"

        assert scalar(
            f"SELECT relrowsecurity::text FROM pg_class WHERE oid='public.{table}'::regclass;"
        ) == "true", f"{table} 未启用 RLS"
        assert scalar(
            f"SELECT count(*)::text FROM pg_policy WHERE polname='p_{table}_asof' "
            f"AND polrelid='public.{table}'::regclass;"
        ) == "1", f"{table} 缺 as_of RLS 策略"
        assert scalar(
            f"SELECT count(*)::text FROM pg_indexes WHERE schemaname='public' "
            f"AND tablename='{table}' AND indexname='{EXPECTED_INDEXES[table]}';"
        ) == "1", f"{table} 缺设计索引"
    print(f"[A36] {len(ALL_TABLES)} 张表字段/三时间/RLS/索引齐全")


def test_a36_rls_policy_expression(migrated_db):  # noqa: ARG001
    expr = scalar(
        "SELECT pg_get_expr(polqual, polrelid) FROM pg_policy "
        "WHERE polname='p_pipeline_trace_card_asof';"
    )
    assert "known_at" in expr and "app.as_of" in expr, expr
    print(f"[A36-RLS] {expr}")


# ── A21：审计四表 append-only（授权 + 触发闸 + 真库 UPDATE/DELETE 尝试）───────────
def test_a21_no_update_delete_privileges(migrated_db):  # noqa: ARG001
    sql_text = (ROOT / "backend" / "db" / "migrations" / "010_pipeline_tables.sql").read_text(
        encoding="utf-8"
    ).upper()
    assert "GRANT UPDATE" not in sql_text and "GRANT DELETE" not in sql_text

    for table in AUDIT_TABLES:
        # 排除表 owner（postgres 是迁移执行者，PG owner 固有权限不可 REVOKE）。
        grants = {
            line.split("|")[2]
            for line in scalar(
                f"SELECT grantee, table_name, privilege_type FROM information_schema."
                f"role_table_grants WHERE table_schema='public' AND table_name='{table}' "
                f"AND grantee NOT IN (SELECT tableowner FROM pg_tables "
                f"WHERE schemaname='public' AND tablename='{table}');"
            ).splitlines()
            if line
        }
        assert grants <= {"INSERT", "SELECT"}, f"{table} 应用角色越权: {grants}"
        assert {"INSERT", "SELECT"} <= grants, f"{table} 缺 INSERT/SELECT: {grants}"
        for role in ("role_pipeline_writer", "role_pipeline_auditor"):
            update, delete = scalar(
                f"SELECT has_table_privilege('{role}','public.{table}','UPDATE')::text, "
                f"has_table_privilege('{role}','public.{table}','DELETE')::text;"
            ).split("|")
            assert (update, delete) == ("false", "false"), (table, role, update, delete)
    print("[A21-GRANT] 四张审计表应用角色仅 INSERT/SELECT")


def _time_values_sql() -> str:
    return (
        f"'{iso(AS_OF)}'::timestamptz, '{iso(KNOWN)}'::timestamptz, "
        f"'{iso(OCCURRED)}'::timestamptz"
    )


def _audit_cases() -> list[tuple[str, str, str, str]]:
    """(table, id_col, 完整 INSERT, 可更新列)。"""
    times = _time_values_sql()
    tenant = f"'{TENANT}'"
    return [
        (
            "pipeline_elimination_audit", "event_id",
            f"INSERT INTO public.pipeline_elimination_audit "
            f"(event_id, tenant_id, candidate_ref, version, failed_gate, "
            f"gate_thresholds_ref, n_comparisons, alpha_family, evidence_grade, "
            f"reason_code, reason_text, event_ref, as_of, known_at, occurred_at) "
            f"VALUES ('{uuid.uuid4()}', {tenant}, 'cand-1', '1.0.0', 'G1_LEAK', "
            f"'thr-1', 500, 0.05, '品类默认', 'LEAK', '未通过检验', 'evt-1', {times});",
            "reason_code",
        ),
        (
            "pipeline_factor_lifecycle", "lifecycle_id",
            f"INSERT INTO public.pipeline_factor_lifecycle "
            f"(lifecycle_id, tenant_id, feature_id, version, state, evidence_grade, "
            f"owner_role, actor, event_ref, as_of, known_at, occurred_at) "
            f"VALUES ('{uuid.uuid4()}', {tenant}, 'f-1', '1.0.0', '已注册未启用', "
            f"'品类默认', 'owner', 'system', 'evt-1', {times});",
            "event_ref",
        ),
        (
            "pipeline_demotion_alert", "alert_id",
            f"INSERT INTO public.pipeline_demotion_alert "
            f"(alert_id, tenant_id, feature_id, version, promote_ref, week_index, "
            f"n_points, conditions_met, alert_type, cause_class, wording_ref, "
            f"event_ref, as_of, known_at, occurred_at) "
            f"VALUES ('{uuid.uuid4()}', {tenant}, 'f-1', '1.0.0', 'pmt-1', 4, 500, "
            f"'{{\"c\":true}}'::jsonb, '效果预警', '因子失效', 'wording-1', 'evt-1', "
            f"{times});",
            "event_ref",
        ),
        (
            "pipeline_trace_event", "event_id",
            f"INSERT INTO public.pipeline_trace_event "
            f"(event_id, tenant_id, source_ref, to_stage, to_verdict, event_ref, "
            f"as_of, known_at, occurred_at) "
            f"VALUES ('{uuid.uuid4()}', {tenant}, 'src-1', '接入', '通过', 'evt-1', "
            f"{times});",
            "event_ref",
        ),
    ]


def test_a21_update_delete_physically_rejected(migrated_db):  # noqa: ARG001
    for table, _id_col, insert_sql, mutable_col in _audit_cases():
        rc, out = psql(insert_sql)
        assert rc == 0, f"{table} 测试行插入失败: {out}"
        for statement in (
            f"UPDATE public.{table} SET {mutable_col}='X';",
            f"DELETE FROM public.{table};",
        ):
            rc, out = psql(statement)
            assert rc != 0 and "append-only" in out, (table, statement, rc, out)
        assert scalar(
            f"SELECT count(*)::text FROM pg_trigger WHERE tgname='trg_{table}_append_only' "
            f"AND tgrelid='public.{table}'::regclass;"
        ) == "1"
    print("[A21-PHYSICAL] 四表 UPDATE/DELETE 全部被触发闸物理拒绝")


def test_010_migration_idempotent(migrated_db):  # noqa: ARG001
    before = scalar(snapshot_sql())
    rc, out = psql_file("010_pipeline_tables.sql")
    assert rc == 0, out
    after = scalar(snapshot_sql())
    print(f"[010-IDEMPOTENT] before={before} after={after}")
    assert before == after, (before, after)


# ── A33：15 组注入全部整批拒绝、零部分结果 ──────────────────────────────────────
def test_a33_fifteen_leak_injections_batch_rejected() -> None:
    good = row(known_at=KNOWN, ref="good")
    cases: list[tuple[str, list[dict[str, object]], datetime | None, datetime | None,
                       datetime | None, str]] = [
        ("known_at>as_of", [row(known_at=AS_OF + timedelta(seconds=1))], AS_OF, ORIGIN,
         None, PIPE_KNOWN_AT_ASSERT),
        ("known_at>origin", [row(known_at=ORIGIN + timedelta(seconds=1))], AS_OF, ORIGIN,
         None, PIPE_KNOWN_AT_ASSERT),
        ("known_at>as_of&origin", [row(known_at=AS_OF + timedelta(days=30))], AS_OF, ORIGIN,
         None, PIPE_KNOWN_AT_ASSERT),
        ("as_of missing", [good], None, ORIGIN, None, LEAK_GUARD_VIOLATION),
        ("as_of naive", [good], datetime(2026, 6, 1), ORIGIN, None, LEAK_GUARD_VIOLATION),
        ("as_of future", [good], AS_OF + timedelta(days=1), ORIGIN, AS_OF,
         LEAK_GUARD_VIOLATION),
        ("origin missing", [good], AS_OF, None, None, LEAK_GUARD_VIOLATION),
        ("origin naive", [good], AS_OF, datetime(2026, 5, 15), None, LEAK_GUARD_VIOLATION),
        ("upper bound naive", [good], AS_OF, ORIGIN, datetime(2026, 6, 1),
         LEAK_GUARD_VIOLATION),
        ("post-hoc event", [row(known_at=KNOWN, occurred_at=AS_OF + timedelta(seconds=1))],
         AS_OF, ORIGIN, None, PIPE_KNOWN_AT_ASSERT),
        ("known_at missing", [{"ref": "r", "occurred_at": OCCURRED}], AS_OF, ORIGIN,
         None, PIPE_KNOWN_AT_ASSERT),
        ("known_at bad format", [row(known_at="not-a-time")], AS_OF, ORIGIN, None,
         PIPE_KNOWN_AT_ASSERT),
        ("known_at naive str", [row(known_at="2026-05-01T00:00:00")], AS_OF, ORIGIN,
         None, PIPE_KNOWN_AT_ASSERT),
        ("mixed batch one bad", [good, good, row(known_at=AS_OF + timedelta(seconds=1)),
                                  good], AS_OF, ORIGIN, None, PIPE_KNOWN_AT_ASSERT),
        ("bad row at tail", [good, good, good,
                             row(known_at=AS_OF + timedelta(microseconds=1))], AS_OF,
         ORIGIN, None, PIPE_KNOWN_AT_ASSERT),
    ]
    assert len(cases) == 15
    for name, rows, as_of, origin, upper, expected_code in cases:
        result = check_known_at_batch(
            rows, as_of=as_of, origin=origin, as_of_upper_bound=upper
        )
        assert not result.passed, name
        assert result.accepted_row_count == 0, name
        assert result.code == expected_code, (name, result.code, expected_code)
        assert result.failures, name
        with pytest.raises(KnownAtAssertionError) as exc:
            assert_known_at_batch(
                rows, as_of=as_of, origin=origin, as_of_upper_bound=upper
            )
        assert exc.value.code == expected_code, name
        assert exc.value.failures, name
    print("[A33] 15/15 注入整批拒绝、零部分结果、零行可用")


def test_a33_dual_assert_reasons_and_valid_batch() -> None:
    result = check_known_at_batch(
        [row(known_at=AS_OF + timedelta(seconds=1), occurred_at=AS_OF + timedelta(seconds=2))],
        as_of=AS_OF,
        origin=ORIGIN,
    )
    reasons = [item.reason_code for item in result.failures]
    assert KNOWN_AT_AFTER_AS_OF in reasons
    assert OCCURRED_AFTER_AS_OF in reasons

    between = KNOWN + timedelta(days=20)  # 2026-05-21：> origin(05-15) 且 <= as_of(06-01)
    result2 = check_known_at_batch([row(known_at=between)], as_of=AS_OF, origin=ORIGIN)
    assert KNOWN_AT_AFTER_ORIGIN in [item.reason_code for item in result2.failures]

    good_rows = [row(known_at=KNOWN, ref=str(i)) for i in range(3)]
    passed = check_known_at_batch(good_rows, as_of=AS_OF, origin=ORIGIN)
    assert passed.passed and passed.accepted_row_count == 3 and passed.code is None
    returned = assert_known_at_batch(good_rows, as_of=AS_OF, origin=ORIGIN)
    assert returned == tuple(good_rows)


# ── 错误码 / 状态机 / 引用 / 响应：后续任务共用地基契约 ──────────────────────────
def test_error_registry_authoritative() -> None:
    codes = [
        PIPE_NO_TIMESTAMP, PIPE_KNOWN_AT_ASSERT, PIPE_EVIDENCE_INSUFFICIENT,
        PIPE_REFERENCE_BEFORE_CONFIRM, PIPE_GATE_NOT_PASSED,
        PIPE_PSEUDO_CORRELATION_ELIMINATED, PIPE_TRACE_NOT_FOUND,
        PIPE_ADMISSION_REJECTED, PIPE_ADMISSION_OBSERVE, PIPE_ADMISSION_LIMITED,
        PIPE_ADMISSION_UPGRADE_UNMET,
    ]
    assert all(isinstance(code, str) and code for code in codes)
    assert http_status_for(PIPE_KNOWN_AT_ASSERT) == 422
    assert http_status_for(PIPE_REFERENCE_BEFORE_CONFIRM) == 409
    assert http_status_for(PIPE_TRACE_NOT_FOUND) == 404
    assert http_status_for(PIPE_CALIBER_PENDING) == 200
    assert http_status_for(INSUFFICIENT_SAMPLE_GATE) == 422
    assert http_status_for(gate_failed("G1_LEAK")) == 422
    assert gate_failed("G1_LEAK") == "GATE_FAILED:G1_LEAK"
    assert http_status_for("UNKNOWN_CODE") == 422
    assert LEAK_GUARD_VIOLATION == "LEAK_GUARD_VIOLATION"
    assert not any(is_bypassable(code) for code in codes + [LEAK_GUARD_VIOLATION])
    err = PipelineError(PIPE_KNOWN_AT_ASSERT, "拒绝")
    assert err.http_status == 422 and err.as_dict()["code"] == PIPE_KNOWN_AT_ASSERT


def test_state_machines_reject_illegal_transitions() -> None:
    assert PIPELINE_EXECUTION.assert_transition(STAGE_ACCESS, STAGE_PROBE) == STAGE_PROBE
    assert not PIPELINE_EXECUTION.can_transition(STAGE_ACCESS, STAGE_TERMINATED)
    assert not PIPELINE_EXECUTION.can_transition(STAGE_TERMINATED, STAGE_PROBE)
    with pytest.raises(StateMachineError):
        PIPELINE_EXECUTION.assert_transition(STAGE_BACKTEST, STAGE_ACCESS)

    assert FACTOR_LIFECYCLE.can_transition(LIFE_UNREGISTERED, "待确认")
    assert not FACTOR_LIFECYCLE.can_transition(LIFE_UNREGISTERED, LIFE_PUBLISHED)
    assert not FACTOR_LIFECYCLE.can_transition(LIFE_DEMOTED, LIFE_TRACKING)

    assert ADMISSION.can_transition(ADMISSION_OBSERVE, ADMISSION_ENABLED)
    assert ADMISSION.is_terminal(ADMISSION_REJECTED)
    assert not ADMISSION.can_transition(ADMISSION_REJECTED, ADMISSION_OBSERVE)


def test_state_machines_verdict_mapping_and_guards() -> None:
    assert map_verdict_to_admission("通过", hard_block=False) == ADMISSION_ENABLED
    assert map_verdict_to_admission("不通过", hard_block=True) == ADMISSION_REJECTED
    assert map_verdict_to_admission(
        "不通过", hard_block=False, subgroup_persistable=True
    ) == ADMISSION_LIMITED
    assert map_verdict_to_admission(
        "不通过", hard_block=False, subgroup_persistable=False
    ) == ADMISSION_OBSERVE
    assert map_verdict_to_admission(
        "证据不足", hard_block=False, shortage_kind=SHORTAGE_DATA_SHORT
    ) == ADMISSION_OBSERVE
    assert map_verdict_to_admission(
        "证据不足", hard_block=False, shortage_kind=SHORTAGE_COVERAGE_LOW
    ) == ADMISSION_LIMITED
    assert map_verdict_to_admission(
        "证据不足", hard_block=False, shortage_kind=SHORTAGE_UNRESOLVABLE
    ) == ADMISSION_REJECTED
    with pytest.raises(StateMachineError):
        map_verdict_to_admission("自动通过", hard_block=False)

    assert assert_promote_ref(LIFE_PUBLISHED, "pmt-1") == "pmt-1"
    with pytest.raises(StateMachineError):
        assert_promote_ref(LIFE_PUBLISHED, "")
    assert not can_enter_prediction(LIFE_UNREGISTERED)
    assert not can_enter_prediction(LIFE_DEMOTED)
    assert can_enter_prediction(LIFE_PUBLISHED)
    with pytest.raises(StateMachineError):
        assert_before_confirm(LIFE_AGREED)

    assert_upgrade_conditions({"样本量": True, "连续性": True, "显著性": True, "无硬拦": True})
    with pytest.raises(StateMachineError) as exc:
        assert_upgrade_conditions({"样本量": True, "连续性": True, "显著性": False,
                                   "无硬拦": True})
    assert exc.value.code == PIPE_ADMISSION_UPGRADE_UNMET


def test_refs_and_response_envelope() -> None:
    refs = [new_confirmation_ref(), new_promote_ref(), new_event_id()]
    assert len(set(refs)) == 3 and all(ref for ref in refs)
    key1 = idempotency_key("confirm", tenant_id=TENANT, fields={"b": 2, "a": 1})
    key2 = idempotency_key("confirm", tenant_id=TENANT, fields={"a": 1, "b": 2})
    assert key1 == key2
    assert key1 != idempotency_key("confirm", tenant_id="other", fields={"a": 1, "b": 2})
    assert deterministic_ref("event", "src", "1") == deterministic_ref("event", "src", "1")

    envelope = ok({"x": 1})
    assert list(envelope) == ["code", "data", "message"] and envelope["code"] == "OK"
    bad = error_response(PIPE_KNOWN_AT_ASSERT, "拒绝")
    assert bad.status_code == 422
    assert bad.body is not None
    import json

    assert json.loads(bad.body)["code"] == PIPE_KNOWN_AT_ASSERT
    terminal = exception_response(PipelineError("PIPE_CALIBER_PENDING", "待确认"))
    assert terminal.status_code == 200
