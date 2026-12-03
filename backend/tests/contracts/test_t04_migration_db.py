"""SDD-T04-VERIFY-11/12 / 契约 #7/#29：004 migration 在真实 PG16 取证 + 幂等。

运行方式：cd E:/xiangmu && python -m pytest backend/tests/contracts/test_t04_migration_db.py -s -v
前置：容器 sft-pg16 healthy。使用独立临时库 sft_t04_verify，跑完清理，
不与 T01 的 sft_mig_verify 或其他并行测试争用同一库。
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[2]
MIGRATION = BACKEND_ROOT / "db" / "migrations" / "004_experiment_explanation.sql"
CONTAINER = "sft-pg16"
DB = "sft_t04_verify"
ADMIN = "postgres"
TENANT = "11111111-1111-1111-1111-111111111111"
RUN_ID = "22222222-2222-2222-2222-222222222222"
POINT_ID = "33333333-3333-3333-3333-333333333333"
EXPL_ID = "44444444-4444-4444-4444-444444444444"
SNAP_ID = "55555555-5555-5555-5555-555555555555"
LOG_ID = "66666666-6666-6666-6666-666666666666"


def psql(sql: str, *, db: str = DB, tuples: bool = False) -> tuple[int, str]:
    cmd = ["docker", "exec", "-i", CONTAINER, "psql", "-U", ADMIN, "-d", db, "-X"]
    if tuples:
        cmd += ["-t", "-A"]
    cmd += ["-v", "ON_ERROR_STOP=1", "-f", "-"]
    proc = subprocess.run(
        cmd, input=sql, text=True, encoding="utf-8", capture_output=True, check=False
    )
    return proc.returncode, proc.stdout + proc.stderr


def scalar(sql: str) -> str:
    rc, out = psql(sql, tuples=True)
    assert rc == 0, out
    return out.strip()


@pytest.fixture(scope="module")
def migrated() -> None:
    """独立临时库从零执行 004；结束时 DROP DATABASE。"""
    rc, out = psql(f"DROP DATABASE IF EXISTS {DB};", db="postgres")
    assert rc == 0, out
    rc, out = psql(f"CREATE DATABASE {DB};", db="postgres")
    assert rc == 0, out
    rc, out = psql(MIGRATION.read_text(encoding="utf-8"))
    assert rc == 0, f"004 执行失败：{out}"
    print(f"[004-EXEC] rc={rc} | {out.strip()}")
    yield
    rc, out = psql(f"DROP DATABASE IF EXISTS {DB};", db="postgres")
    assert rc == 0, out


def test_tables_columns_constraints_exist(migrated: None) -> None:  # noqa: ARG001
    """三张业务表 + 两张父表；tenant_id/as_of/证据等级/冻结外键字段齐全。"""
    expected_columns = {
        "experiment": ("tenant_id", "as_of", "evidence_grade", "snapshot_ref", "verdict"),
        "explanation": (
            "tenant_id",
            "as_of",
            "evidence_grade",
            "evidence_level",
            "snapshot_id",
            "frozen_at",
        ),
        "gate_reject_log": ("tenant_id", "code", "entrypoint", "created_at"),
        "forecast_run": ("tenant_id", "as_of", "model_version", "snapshot_id"),
        "forecast_point": ("tenant_id", "as_of", "run_id", "snapshot_id"),
    }
    for table, columns in expected_columns.items():
        for column in columns:
            count = scalar(
                "SELECT count(*)::text FROM information_schema.columns "
                f"WHERE table_name = '{table}' AND column_name = '{column}';"
            )
            assert count == "1", f"{table}.{column} 不存在"

    constraints = scalar(
        "SELECT count(*)::text FROM pg_constraint WHERE conname IN "
        "('fk_explanation_frozen', 'fk_experiment_frozen', "
        "'ck_explanation_layer4_no_number', 'ck_experiment_evidence_ref');"
    )
    assert constraints == "4", constraints
    triggers = scalar(
        "SELECT count(*)::text FROM pg_trigger WHERE tgname IN "
        "('trg_explanation_frozen', 'trg_gate_reject_append_only') AND NOT tgisinternal;"
    )
    assert triggers == "2", triggers
    print("[004-对象] 5 表 / 关键字段 / 4 约束 / 2 触发器齐全")


def test_frozen_fk_and_not_null(migrated: None) -> None:  # noqa: ARG001
    """删除被引用 run、插入无 snapshot 解释：100% 被 FK / NOT NULL 拒绝。"""
    rc, out = psql(f"""
      INSERT INTO forecast_run (tenant_id, run_id, model_version, snapshot_id, as_of, created_at)
      VALUES ('{TENANT}', '{RUN_ID}', 'lightgbm-v1', '{SNAP_ID}',
              '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z');
      INSERT INTO forecast_point
        (tenant_id, id, run_id, entity_keys, time_bucket, horizon, value,
         snapshot_id, model_version, as_of, created_at)
      VALUES ('{TENANT}', '{POINT_ID}', '{RUN_ID}', '{{"sku":"S1"}}'::jsonb,
              '2026-12-02T00:00:00Z', 1, 12.0, '{SNAP_ID}', 'lightgbm-v1',
              '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z');
      INSERT INTO explanation
        (explanation_id, tenant_id, forecast_point_id, run_id, model_version, snapshot_id,
         as_of, layer, content, evidence_level, evidence_grade, frozen_at, created_at)
      VALUES ('{EXPL_ID}', '{TENANT}', '{POINT_ID}', '{RUN_ID}', 'lightgbm-v1', '{SNAP_ID}',
              '2026-12-01T00:00:00Z', 4,
              '{{"has_numeric": false, "answer": "证据不足 / 情景假设"}}'::jsonb,
              '证据不足', '证据不足', '2026-12-01T00:30:00Z', '2026-12-01T00:30:00Z');
    """)
    assert rc == 0, out

    rc, out = psql(f"DELETE FROM forecast_run WHERE run_id = '{RUN_ID}';")
    assert rc != 0 and "foreign key constraint" in out, out
    print("[004-FK] 删除被引用 run 被 RESTRICT 拒绝")

    rc, out = psql(f"""
      INSERT INTO explanation
        (explanation_id, tenant_id, forecast_point_id, run_id, model_version, snapshot_id,
         as_of, layer, content, evidence_level, evidence_grade, frozen_at, created_at)
      VALUES ('{EXPL_ID}'::uuid, '{TENANT}', '{POINT_ID}', '{RUN_ID}', 'lightgbm-v1', NULL,
              '2026-12-01T00:00:00Z', 4, '{{}}'::jsonb, '证据不足', '证据不足',
              '2026-12-01T00:30:00Z', '2026-12-01T00:30:00Z');
    """)
    assert rc != 0 and "not-null" in out.lower(), out
    print("[004-NOT NULL] 无 snapshot 的解释被拒绝")

    rc, out = psql(
        f"UPDATE explanation SET content = '{{}}'::jsonb WHERE explanation_id = '{EXPL_ID}';"
    )
    assert rc != 0 and "append-only" in out, out
    print("[004-冻结] 解释行 UPDATE 被触发器拒绝")


def test_gate_reject_log_is_append_only(migrated: None) -> None:  # noqa: ARG001
    """门禁拒绝日志 append-only，UPDATE / DELETE 均被拒。"""
    rc, out = psql(f"""
      INSERT INTO gate_reject_log
        (log_id, tenant_id, code, gate, entrypoint, experiment_id, created_at)
      VALUES ('{LOG_ID}', '{TENANT}', 'GATE_FAILED:G8_APPROVAL', 'G8_APPROVAL',
              'api', 'exp-t04-001', '2026-12-01T00:00:00Z');
    """)
    assert rc == 0, out
    for statement in (
        f"UPDATE gate_reject_log SET code = 'OK' WHERE log_id = '{LOG_ID}';",
        f"DELETE FROM gate_reject_log WHERE log_id = '{LOG_ID}';",
    ):
        rc, out = psql(statement)
        assert rc != 0 and "append-only" in out, out
    print("[004-日志] gate_reject_log UPDATE/DELETE 100% 拒绝")


def test_migration_idempotent(migrated: None) -> None:  # noqa: ARG001
    """二次执行零报错、对象计数不增。"""
    sql = (
        "SELECT (SELECT count(*) FROM information_schema.tables "
        "WHERE table_schema = 'public')::text || '|' || "
        "(SELECT count(*) FROM pg_constraint WHERE conrelid IN "
        "('experiment'::regclass, 'explanation'::regclass, "
        "'gate_reject_log'::regclass, 'forecast_run'::regclass))::text || '|' || "
        "(SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal)::text;"
    )
    before = scalar(sql)
    rc, out = psql(MIGRATION.read_text(encoding="utf-8"))
    assert rc == 0, out
    assert "ERROR" not in out.upper(), out
    after = scalar(sql)
    print(f"[004-幂等] before={before} after={after}")
    assert before == after, (before, after)
