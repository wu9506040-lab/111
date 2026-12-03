"""SDD-T01-VERIFY-A9 / A10 / A11 / A12 / A13：在真实 PG16 上取证 S-T01-T04 三个 migration。

运行前置：Docker 容器 sft-pg16（hub.rat.dev/library/postgres:16）healthy。
运行方式：cd E:/xiangmu && python -m pytest backend/tests/test_migrations_db.py -s -v
判定依据：SDD规格-T01.md 第三部分 A9-A13；口径来源 T03 knowledge_time.py docstring。
"""

from __future__ import annotations

import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[1]
MIG_DIR = BACKEND_ROOT / "db" / "migrations"
sys.path.insert(0, str(BACKEND_ROOT))

from backend.app.core.temporal.knowledge_time import (  # noqa: E402
    is_knowledge_visible,
    knowledge_time,
)

CONTAINER = "sft-pg16"
DB = "sft_mig_verify"
ADMIN = "postgres"
MIGRATIONS = ["001_ods.sql", "002_fact_demand.sql", "005_asof_views_rls.sql"]
TENANT = "11111111-1111-1111-1111-111111111111"
UTC = timezone.utc

CHECK_NAMES = (
    "ck_known_after_ingest",
    "ck_biz_known_order",
    "ck_biz_known_approval",
    "ck_biz_known_source",
)
VIEW_NAMES = ("v_fact_asof", "v_feature_asof", "v_event_asof", "v_actual_asof")


def psql(
    sql: str,
    *,
    db: str = DB,
    user: str = ADMIN,
    stop: bool = True,
    tuples: bool = False,
) -> tuple[int, str]:
    cmd = ["docker", "exec", "-i", CONTAINER, "psql", "-U", user, "-d", db, "-X"]
    if tuples:
        cmd += ["-t", "-A"]
    if stop:
        cmd += ["-v", "ON_ERROR_STOP=1"]
    cmd += ["-f", "-"]
    proc = subprocess.run(
        cmd, input=sql, text=True, encoding="utf-8", capture_output=True, check=False
    )
    return proc.returncode, proc.stdout + proc.stderr


def psql_file(path: Path, **kwargs) -> tuple[int, str]:
    return psql(path.read_text(encoding="utf-8"), **kwargs)


def scalar(sql: str) -> str:
    rc, out = psql("SELECT " + sql if not sql.lstrip().upper().startswith("SELECT") else sql,
                   tuples=True)
    assert rc == 0, out
    return out.strip()


def fmt(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def first_int(out: str) -> int:
    """从 psql -tA 输出中取第一条独立数字行（跳过 BEGIN/SET/COMMIT 回显）。"""
    match = re.search(r"^\s*(\d+)\s*$", out, re.M)
    assert match, out
    return int(match.group(1))


def insert_row(
    *,
    sku: str,
    known_at: datetime,
    ingest_at: datetime,
    occurred_at: datetime | None = None,
    business_known_at: datetime | None = None,
    source: str | None = None,
    approval: str | None = None,
    version_seq: int = 1,
) -> str:
    """生成一条符合 NOT NULL 形状的 INSERT；业务可知三字段按参数显式构造。"""
    occurred_at = occurred_at or datetime(2024, 1, 1, tzinfo=UTC)
    src_sql = "NULL" if source is None else f"'{source}'"
    appr_sql = "NULL" if approval is None else f"'{approval}'"
    biz_sql = "NULL" if business_known_at is None else f"'{fmt(business_known_at)}'"
    return f"""
INSERT INTO fact_demand (
  tenant_id, entity_keys, time_bucket, measure, value, unit, currency, status,
  quality_flag, occurred_at, known_at, business_known_at, business_known_source,
  business_known_approval_ref, version_seq, source_ref, mapping_version,
  cleaning_rule_version, ingest_at
) VALUES (
  '{TENANT}', '{{\"sku\": \"{sku}\"}}'::jsonb, '2024-01-01T00:00:00Z', 'sales',
  100.0, 'CNY', 'CNY', '正常', '实测', '{fmt(occurred_at)}', '{fmt(known_at)}',
  {biz_sql}, {src_sql}, {appr_sql}, {version_seq}, 'ods.raw_snapshot#1',
  'map-v1', 'clean-v1', '{fmt(ingest_at)}'
);
"""


@pytest.fixture(scope="module")
def migrated_db():
    """A10：空库从零顺序执行 001 -> 002 -> 005。"""
    rc, out = psql(f"DROP DATABASE IF EXISTS {DB};", db="postgres")
    assert rc == 0, out
    rc, out = psql(f"CREATE DATABASE {DB};", db="postgres")
    assert rc == 0, out
    for name in MIGRATIONS:
        rc, out = psql_file(MIG_DIR / name)
        print(f"[A10-EXEC] {name}: rc={rc} | {out.strip()}")
        assert rc == 0, f"{name} 执行失败: {out}"
    yield
    psql(f"DROP DATABASE IF EXISTS {DB};", db="postgres")


def object_counts() -> dict[str, int]:
    views = ",".join(f"'{n}'" for n in VIEW_NAMES)
    checks = ",".join(f"'{n}'" for n in CHECK_NAMES)
    sql = f"""SELECT
      (SELECT count(*) FROM information_schema.tables
        WHERE table_schema IN ('ods','public')) AS tables,
      (SELECT count(*) FROM pg_indexes
        WHERE schemaname IN ('ods','public')) AS indexes,
      (SELECT count(*) FROM pg_proc WHERE proname IN ({views})) AS functions,
      (SELECT count(*) FROM pg_policy WHERE polname = 'asof_guard') AS policies,
      (SELECT count(*) FROM pg_constraint WHERE conname IN ({checks})) AS checks;"""
    rc, out = psql(sql, tuples=True)
    assert rc == 0, out
    parts = out.strip().split("|")
    return dict(zip(("tables", "indexes", "functions", "policies", "checks"),
                    map(int, parts), strict=True))


def test_a10_empty_db_ordered_execution(migrated_db):  # noqa: ARG001
    """A10：顺序执行成功且表/索引/四函数/策略/四 CHECK 齐全。"""
    rc, out = psql("\\dt ods.*\n\\d fact_demand\n\\df v_*_asof\n")
    print("[A10-\\d 取证]\n" + out)
    assert rc == 0, out
    counts = object_counts()
    print(f"[A10-对象计数] {counts}")
    assert counts == {
        "tables": 2, "indexes": 3, "functions": 4, "policies": 1, "checks": 4
    }, counts  # 3 索引 = 两表主键各 1 + idx_fact_asof 1
    assert scalar(
        "SELECT relrowsecurity::text FROM pg_class WHERE oid = 'fact_demand'::regclass;"
    ) == "true"
    # 列级权限：录入角色不可写五列，审批角色可写业务可知三字段
    for col in ("business_known_at", "business_known_source", "business_known_approval_ref",
                "known_at", "ingest_at"):
        sql = (
            "SELECT has_column_privilege('role_demand_writer','fact_demand',"
            f"'{col}','UPDATE')::text;"
        )
        assert scalar(sql) == "false", col
    for col in ("business_known_at", "business_known_source", "business_known_approval_ref"):
        assert scalar(
            f"SELECT has_column_privilege('role_approver','fact_demand','{col}','UPDATE')::text;"
        ) == "true", col
    # 正向校验：录入角色仍能写基础列（白名单生效，不是全表撤销）
    assert scalar(
        "SELECT has_column_privilege('role_demand_writer','fact_demand','value','UPDATE')::text;"
    ) == "true"
    print("[A10-列级权限] role_demand_writer 五列 UPDATE=false/基础列 UPDATE=true；"
          "role_approver 三列 UPDATE=true")


def test_a11_four_checks_reject_20(migrated_db):  # noqa: ARG001
    """A11：20 条非法数据（四类各 5 条）全部被对应 CHECK 拒绝，零行落库。"""
    psql("TRUNCATE fact_demand;")
    ingest = datetime(2024, 1, 2, tzinfo=UTC)
    known_ok = datetime(2024, 3, 1, tzinfo=UTC)
    cases: list[tuple[str, str, str]] = []
    for i in range(5):
        # 1) business_known_at > known_at，但 source/approval 齐全 -> 仅触发 order
        cases.append((
            f"order-{i}",
            insert_row(sku=f"A11-order-{i}", known_at=known_ok, ingest_at=ingest,
                       business_known_at=known_ok + timedelta(days=1),
                       source="declared", approval="APR-ORDER"),
            "ck_biz_known_order",
        ))
        # 2) business_known_at 非空但缺审批引用 -> 仅触发 approval
        cases.append((
            f"approval-{i}",
            insert_row(sku=f"A11-approval-{i}", known_at=known_ok, ingest_at=ingest,
                       business_known_at=known_ok - timedelta(days=1),
                       source="declared", approval=None),
            "ck_biz_known_approval",
        ))
        # 3) business_known_at 非空但缺来源 -> 仅触发 source
        cases.append((
            f"source-{i}",
            insert_row(sku=f"A11-source-{i}", known_at=known_ok, ingest_at=ingest,
                       business_known_at=known_ok - timedelta(days=1),
                       source=None, approval="APR-SOURCE"),
            "ck_biz_known_source",
        ))
        # 4) known_at < ingest_at -> 仅触发 ingest 顺序
        cases.append((
            f"ingest-{i}",
            insert_row(sku=f"A11-ingest-{i}",
                       known_at=ingest - timedelta(days=1), ingest_at=ingest),
            "ck_known_after_ingest",
        ))

    rejected = 0
    for label, sql, expected in cases:
        rc, out = psql(sql, stop=True)  # ON_ERROR_STOP=1：违反 CHECK 时 rc 非 0
        hit = rc != 0 and expected in out
        rejected += int(hit)
        detail = re.search(r'check constraint "([^"]+)"', out)
        actual = detail.group(1) if detail else 'rc=' + str(rc)
        print(f"[A11] {label:<12} 期望={expected:<24} 拒绝={hit} 实际={actual}")
        assert hit, f"{label} 未被 {expected} 拒绝: {out}"
    assert rejected == 20
    assert scalar("SELECT count(*)::text FROM fact_demand;") == "0"
    print("[A11-结果] 20/20 被 CHECK 拒绝，落库行数=0")


def test_a12_asof_view_and_rls_block_20(migrated_db):  # noqa: ARG001
    """A12：20 条 known_at 晚于历史原点的穿越数据，视图与裸查 RLS 全部拦截。"""
    origin = datetime(2024, 6, 1, tzinfo=UTC)
    psql("TRUNCATE fact_demand;")
    rc, out = psql("""
      DROP ROLE IF EXISTS sft_leak_probe;
      CREATE ROLE sft_leak_probe NOLOGIN;
      GRANT SELECT ON fact_demand TO sft_leak_probe;
    """)
    assert rc == 0, out
    for i in range(20):
        known = origin + timedelta(days=10 + i)
        rc, out = psql(insert_row(sku=f"A12-travel-{i}", known_at=known,
                                  ingest_at=datetime(2024, 1, 2, tzinfo=UTC)))
        assert rc == 0, out
    assert scalar("SELECT count(*)::text FROM fact_demand;") == "20"

    origin_sql = fmt(origin)
    # 1) 超级用户（绕过 RLS）经视图查询：只靠视图 WHERE 截断
    view_count = scalar(
        f"SELECT count(*)::text FROM v_fact_asof('{origin_sql}'::timestamptz);"
    )
    print(f"[A12-视图/超级用户] v_fact_asof({origin_sql}) 返回行数={view_count}")
    assert view_count == "0"

    # 2) 非特权角色直连裸查：RLS asof_guard 拦截
    bare_sql = f"""
      BEGIN;
      SET LOCAL ROLE sft_leak_probe;
      SET LOCAL app.as_of = '{origin_sql}';
      SELECT count(*) AS bare_count FROM fact_demand;
      COMMIT;
    """
    rc, out = psql(bare_sql, tuples=True)
    print(f"[A12-裸查/RLS] rc={rc} 输出={out.strip()}")
    assert rc == 0, out
    assert first_int(out) == 0, out

    # 3) 非特权角色经视图查询：视图 WHERE + RLS 双闸
    rc, out = psql(f"""
      BEGIN;
      SET LOCAL ROLE sft_leak_probe;
      SET LOCAL app.as_of = '{origin_sql}';
      SELECT count(*) AS view_count FROM v_fact_asof('{origin_sql}'::timestamptz);
      COMMIT;
    """, tuples=True)
    print(f"[A12-视图/非特权] rc={rc} 输出={out.strip()}")
    assert rc == 0, out
    assert first_int(out) == 0, out
    print("[A12-结果] 20/20 穿越行被视图与 RLS 全部拦下")


def test_a9_view_matches_t03_python_20(migrated_db):  # noqa: ARG001
    """A9：20 条'发生早、入库晚'行，SQL 视图可见性与 T03 Python 口径逐条交叉验证。"""
    psql("TRUNCATE fact_demand;")
    ingest = datetime(2024, 1, 2, tzinfo=UTC)
    passed = 0
    for i in range(20):
        known = datetime(2024, 3, 1, tzinfo=UTC) + timedelta(days=i)
        if i % 2 == 0:
            biz = None
            source, approval = None, None
        else:
            biz = datetime(2024, 2, 1, tzinfo=UTC) + timedelta(days=i)
            source, approval = "declared", f"APR-A9-{i}"
        boundary = biz if biz is not None else known
        sku = f"A9-cross-{i}"
        rc, out = psql(insert_row(sku=sku, known_at=known, ingest_at=ingest,
                                  business_known_at=biz, source=source, approval=approval))
        assert rc == 0, out
        # 同一输入重复调用 2 次，验证纯函数幂等（与 A8 同口径）
        assert knowledge_time(biz, known) == knowledge_time(biz, known)
        for as_of in (boundary - timedelta(days=1), boundary + timedelta(days=1)):
            py_visible = is_knowledge_visible(
                business_known_at=biz, known_at=known, as_of=as_of
            )
            sql_count = scalar(
                f"SELECT count(*)::text FROM v_fact_asof('{fmt(as_of)}'::timestamptz) "
                f"WHERE entity_keys = '{{\"sku\": \"{sku}\"}}'::jsonb;"
            )
            sql_visible = sql_count == "1"
            ok = py_visible == sql_visible
            passed += int(ok)
            print(
                f"[A9] {sku:<12} biz={'NULL' if biz is None else fmt(biz):<22} "
                f"known={fmt(known):<22} as_of={fmt(as_of):<22} "
                f"Python={str(py_visible):<5} SQL={str(sql_visible):<5} 一致={ok}"
            )
            assert ok, f"{sku} @ {fmt(as_of)}：Python={py_visible} SQL={sql_visible}"
    assert passed == 40
    print("[A9-结果] 20 条行 × 2 个 as_of = 40/40 与 T03 Python 口径一致")


def test_a13_migration_idempotent(migrated_db):  # noqa: ARG001
    """A13：对已初始化库重复执行三个脚本，零报错且对象数量不增。"""
    before = object_counts()
    for name in MIGRATIONS:
        rc, out = psql_file(MIG_DIR / name)
        print(f"[A13-EXEC] {name}: rc={rc} | {out.strip()}")
        assert rc == 0, f"{name} 重复执行报错: {out}"
        assert "ERROR" not in out.upper(), out
    after = object_counts()
    print(f"[A13-对象计数] before={before} after={after}")
    assert before == after, (before, after)
    print("[A13-结果] 重复执行零报错，表/索引/函数/策略/约束数量均未增长")
