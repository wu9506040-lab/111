"""M2 事件子闸 3 验收（施工图纸 §9.8 #8–#10、#13–#16，§9.9 退出标准）。

判据：12 原点断言 100%、隔离审计 100% 完整、20 次事后事件声明拦截 100%、
类别只读 100%；008 migration 在独立临时库可执行且幂等。
运行：cd E:/xiangmu && python -m pytest backend/tests/acceptance/test_events_m2.py -s -v
DB 取证用独立临时库 sft_events_m2_verify，fixture teardown 清理。
"""

from __future__ import annotations

import os
import subprocess
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

from backend.app.api.v1.events import router as events_router
from backend.app.core.events.approval import ApprovalRegistry
from backend.app.core.events.backtest_assert import (
    EXPECTED_ORIGIN_COUNT,
    EventIsolationError,
    assert_all_origins,
    assert_event_known_time,
)
from backend.app.core.events.event_asof import (
    is_event_visible,
    known_time_source,
)
from backend.app.core.events.event_categories import (
    EXCLUSION_BIZ_KNOWN_AFTER_ORIGIN,
    EXCLUSION_KNOWN_AFTER_ORIGIN,
    derived_category,
    event_known_time,
)
from backend.app.core.events.isolation_audit import (
    IsolationAuditLog,
    build_audit_entry,
)
from backend.app.core.explanation.event_attribution import build_event_cards
from backend.app.core.temporal.knowledge_time import require_aware
from backend.app.main import request_validation_exception_handler

import backend.app.api.v1.events as events_api

ROOT = Path(__file__).resolve().parents[3]
MIGRATIONS = ["001_ods.sql", "002_fact_demand.sql", "005_asof_views_rls.sql",
              "008_event_governance.sql"]
CONTAINER = "sft-pg16"
# 进程级唯一库名：避免与并发跑全量 pytest 的其他进程互相 DROP 同一临时库。
DB = f"sft_events_m2_verify_{os.getpid()}"
TENANT = "11111111-1111-1111-1111-111111111111"
UTC = timezone.utc
ORIGIN = datetime(2026, 5, 1, tzinfo=UTC)
_OCCURRED_COUNTER = 0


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


def fmt(value: datetime) -> str:
    return require_aware(value, field="datetime").astimezone(UTC).isoformat().replace("+00:00", "Z")


def reset_events() -> None:
    rc, out = psql("TRUNCATE event;")
    assert rc == 0, out


def ts_literal(value: datetime | None) -> str:
    return "NULL" if value is None else f"'{fmt(value)}'::timestamptz"


def event_uuid(label: str) -> str:
    """把可读标签稳定映射为 uuid（event_id 列是 uuid 类型）。"""
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, label))


def insert_event(
    *,
    event_id: str,
    known_at: datetime,
    ingest_at: datetime,
    occurred_at: datetime | None = None,
    end_at: datetime | None = None,
    business_known_at: datetime | None = None,
    source: str | None = None,
    approval: str | None = None,
    strength: float = 0.5,
    version_seq: int = 1,
    category: str | None = None,
) -> str:
    """构造一条事件 INSERT；category 非 None 时故意携带生成列用于只读测试。"""
    global _OCCURRED_COUNTER  # noqa: PLW0603 -- 测试构造数据用单调序号保证唯一键不碰撞
    event_id = event_uuid(event_id)
    if occurred_at is None:
        # uq_event_version 含 occurred_at：单调递增错开生效日，避免构造数据互相撞唯一键。
        _OCCURRED_COUNTER += 1
        occurred_at = datetime(2026, 4, 1, tzinfo=UTC) + timedelta(days=_OCCURRED_COUNTER)

    columns = [
        "event_id", "tenant_id", "event_type", "entity_keys", "occurred_at",
        "event_end_at", "impact_strength", "source_system", "created_by",
        "known_at", "business_known_at", "business_known_source",
        "business_known_approval_ref", "ingest_at", "version_seq", "source_ref",
    ]
    values = [
        f"'{event_id}'", f"'{TENANT}'", "'促销'",
        "'{\"sku\": \"SKU-0182\"}'::jsonb", f"'{fmt(occurred_at)}'",
        "NULL" if end_at is None else f"'{fmt(end_at)}'", str(strength),
        "'市场部 PROMO_PLAN'", "'role_event_writer'", f"'{fmt(known_at)}'",
        "NULL" if business_known_at is None else f"'{fmt(business_known_at)}'",
        "NULL" if source is None else f"'{source}'",
        "NULL" if approval is None else f"'{approval}'", f"'{fmt(ingest_at)}'",
        str(version_seq), f"'ods.raw_snapshot#{event_id}'",
    ]
    if category is not None:
        columns.append("derived_category")
        values.append(f"'{category}'")
    return (
        f"INSERT INTO event ({', '.join(columns)}) "
        f"VALUES ({', '.join(values)});"
    )


@pytest.fixture(scope="module")
def migrated_db():
    """独立临时库：001 → 002 → 005 → 008，teardown 删库。"""
    rc, out = psql(f"DROP DATABASE IF EXISTS {DB}; CREATE DATABASE {DB};", db="postgres")
    assert rc == 0, out
    for name in MIGRATIONS:
        rc, out = psql_file(name)
        assert rc == 0, f"{name} 执行失败: {out}"
    yield
    psql(f"DROP DATABASE IF EXISTS {DB};", db="postgres")


@pytest.fixture
def api_client():
    """事件 router 单独装配 FastAPI；不修改 main.py 的路由注册。"""
    events_api._approvals = ApprovalRegistry()
    events_api._event_versions.clear()
    app = FastAPI()
    app.include_router(events_router)
    app.add_exception_handler(RequestValidationError, request_validation_exception_handler)
    with TestClient(app) as client:
        yield client
    events_api._approvals = ApprovalRegistry()
    events_api._event_versions.clear()


def base_event_body(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "event_type": "促销",
        "entity_keys": {"sku": "SKU-0182"},
        "event_start_at": "2026-06-01T00:00:00Z",
        "impact_strength": 0.7,
        "source_system": "市场部 PROMO_PLAN",
    }
    body.update(overrides)
    return body


# ---------- migration 008：独立临时库执行 + 幂等 ----------
def test_008_migration_idempotent(migrated_db):  # noqa: ARG001
    objects_sql = """SELECT
      (SELECT count(*) FROM pg_constraint WHERE conrelid='event'::regclass),
      (SELECT count(*) FROM pg_indexes WHERE tablename='event'),
      (SELECT count(*) FROM pg_proc WHERE proname IN
        ('fn_event_known_time','fn_event_available_at','fn_event_exclusion_reason','v_event_asof')),
      (SELECT count(*) FROM pg_policy WHERE polname='event_asof_guard'),
      (SELECT count(*) FROM information_schema.views WHERE table_name='v_event_calendar');"""
    before = scalar(objects_sql)
    rc, out = psql_file("008_event_governance.sql")
    print(f"[008-REPLAY] rc={rc} | {out.strip()[-200:]}")
    assert rc == 0 and "ERROR" not in out.upper(), out
    after = scalar(objects_sql)
    print(f"[008-IDEMPOTENT] before={before} after={after}")
    assert before == after, (before, after)
    assert scalar(
        "SELECT attgenerated FROM pg_attribute WHERE attrelid='event'::regclass "
        "AND attname='derived_category';"
    ) == "s"
    assert scalar(
        "SELECT relrowsecurity::text FROM pg_class WHERE oid='event'::regclass;"
    ) == "true"


# ---------- 类别生成列 + 三函数一致性（§9.8 #6/#7） ----------
def test_db_generated_category_and_functions_50(migrated_db):  # noqa: ARG001
    reset_events()
    ingest = datetime(2026, 1, 2, tzinfo=UTC)
    statements: list[str] = []
    for index in range(50):
        known = datetime(2026, 3, 1, tzinfo=UTC) + timedelta(days=index)
        business = known - timedelta(days=5) if index % 2 else None
        source = "declared" if business is not None else None
        approval = f"APV-{index}" if business is not None else None
        statements.append(insert_event(
            event_id=f"EV-CAT-{index:03d}", known_at=known, ingest_at=ingest,
            business_known_at=business, source=source, approval=approval,
        ))
    rc, out = psql("\n".join(statements))
    assert rc == 0, out

    rc, out = psql(f"""SELECT event_id, known_at, COALESCE(business_known_at, known_at),
      derived_category,
      fn_event_available_at(known_at, business_known_at, {ts_literal(ORIGIN)}),
      fn_event_exclusion_reason(known_at, business_known_at, {ts_literal(ORIGIN)})
      FROM event ORDER BY event_id;""", tuples=True)
    assert rc == 0, out
    rows = [line for line in out.strip().splitlines() if "|" in line]
    assert len(rows) == 50
    consistent = 0
    for line in rows:
        event_id, known_raw, boundary_raw, category, sql_available, sql_reason = line.split("|")
        known = datetime.fromisoformat(known_raw.replace("Z", "+00:00"))
        boundary = datetime.fromisoformat(boundary_raw.replace("Z", "+00:00"))
        business = boundary if boundary != known else None
        expected = derived_category(business)
        assert category == expected, (event_id, category, expected)
        assert event_known_time(known, business) == boundary
        assert (sql_available == "可用") == is_event_visible(
            known_at=known, business_known_at=business, as_of=ORIGIN
        )
        expected_reason = (
            None if boundary <= ORIGIN else
            EXCLUSION_BIZ_KNOWN_AFTER_ORIGIN if business is not None else
            EXCLUSION_KNOWN_AFTER_ORIGIN
        )
        assert sql_reason == (expected_reason or ""), (event_id, sql_reason)
        consistent += 1
    print(f"[CATEGORY-#6] 50/50 生成列与 Python 判定一致：{consistent}")
    assert consistent == 50


def test_db_generated_category_rejects_manual_write(migrated_db):  # noqa: ARG001
    reset_events()
    ingest = datetime(2026, 1, 2, tzinfo=UTC)
    known = datetime(2026, 3, 1, tzinfo=UTC)
    rejected = 0
    for index in range(10):
        rc, out = psql(insert_event(
            event_id=f"EV-RO-{index:03d}", known_at=known, ingest_at=ingest,
            category="已知计划事件",
        ))
        hit = rc != 0 and "generated" in out.lower()
        rejected += int(hit)
        print(f"[CATEGORY-#7-{index}] 生成列直写拒绝={hit}")
    assert rejected == 10
    rc, out = psql(
        "UPDATE event SET derived_category='已知计划事件' WHERE true;"
    )
    assert rc != 0 and "generated" in out.lower(), out
    assert scalar("SELECT count(*)::text FROM event;") == "0"


# ---------- 20 次事后事件声明拦截 100%（§9.8 #1、事件子闸3 退出标准） ----------
def test_late_declaration_blocked_20(migrated_db, api_client):  # noqa: ARG001
    reset_events()
    ingest = datetime(2026, 1, 2, tzinfo=UTC)
    known = datetime(2026, 3, 1, tzinfo=UTC)
    business = known - timedelta(days=10)
    blocked = 0
    for index in range(20):
        route = index % 3
        if route == 0:  # 无审批引用
            response = api_client.post("/v1/events", json=base_event_body(
                business_known_at=fmt(business),
                business_known_source=f"邮件 MKT-{index}",
            ))
            code = response.json().get("code")
            # 无引用既可由三字段同生共死闸拒，也可由审批引用闸拒，两者都是权威 422。
            hit = response.status_code == 422 and code in {
                "KNOWN_AT_APPROVAL_MISSING", "BIZ_KNOWN_TRIO_INCOMPLETE"
            }
        elif route == 1:  # 伪造引用
            response = api_client.post("/v1/events", json=base_event_body(
                business_known_at=fmt(business),
                business_known_source=f"邮件 MKT-{index}",
                business_known_approval_ref="APV-FORGED",
            ))
            code = response.json().get("code")
            hit = response.status_code == 422 and code == "APPROVAL_NOT_GRANTED"
        else:  # 越过前端直写库：录入角色无 business_known_at 写权限
            label = f"EV-LATE-{index:03d}"
            rc, out = psql(insert_event(
                event_id=label, known_at=known, ingest_at=ingest,
            ))
            assert rc == 0, out
            rc, out = psql(f"""
              BEGIN;
              SET LOCAL ROLE role_event_writer;
              UPDATE event SET business_known_at='{fmt(business)}',
                business_known_source='forged', business_known_approval_ref='APV-FORGED'
                WHERE event_id='{event_uuid(label)}';
              COMMIT;
            """)
            hit = rc != 0 and "permission denied" in out.lower()
            code = "COLUMN_PRIVILEGE_DENIED"
        blocked += int(hit)
        print(f"[LATE-DECL-{index:02d}] route={route} code={code} 拦截={hit}")
    assert blocked == 20
    assert scalar("SELECT count(*)::text FROM event WHERE business_known_at IS NOT NULL;") == "0"


def test_db_checks_reject_business_known_violations(migrated_db):  # noqa: ARG001
    reset_events()
    ingest = datetime(2026, 1, 2, tzinfo=UTC)
    known = datetime(2026, 3, 1, tzinfo=UTC)
    cases = []
    for index in range(10):
        cases.append((f"order-{index}", insert_event(
            event_id=f"EV-CHK-ORD-{index}", known_at=known, ingest_at=ingest,
            business_known_at=known + timedelta(days=1),
            source="declared", approval="APV-X",
        ), "ck_biz_known_order"))
        cases.append((f"approval-{index}", insert_event(
            event_id=f"EV-CHK-APR-{index}", known_at=known, ingest_at=ingest,
            business_known_at=known - timedelta(days=1), source="declared",
        ), "ck_biz_known_approval"))
        cases.append((f"source-{index}", insert_event(
            event_id=f"EV-CHK-SRC-{index}", known_at=known, ingest_at=ingest,
            business_known_at=known - timedelta(days=1), approval="APV-X",
        ), "ck_biz_known_source"))
        cases.append((f"ingest-{index}", insert_event(
            event_id=f"EV-CHK-ING-{index}", known_at=known,
            ingest_at=known + timedelta(days=1),
        ), "ck_known_after_ingest"))
    rc, out = psql("\n".join(sql for _, sql, _ in cases), stop=False)
    assert "ERROR" in out.upper(), out
    for label, _, check in cases:
        # 每类各 10 条，逐类核对被对应 CHECK 拒绝的次数。
        assert out.count(check) == 10, f"{label} 未被 {check} 拒绝 10 次: {out[:500]}"
    assert scalar("SELECT count(*)::text FROM event;") == "0"
    print(f"[CHECK-#4/#5] {len(cases)}/{len(cases)} 被四条 CHECK 拒绝，零行落库")


# ---------- 12 原点断言 100% + 隔离审计 100% 完整（§9.8 #8/#9） ----------
def test_12_origins_assertions_100(migrated_db):  # noqa: ARG001
    reset_events()
    ingest = datetime(2026, 1, 2, tzinfo=UTC)
    candidates = []
    statements: list[str] = []
    for index in range(24):
        known = ORIGIN + timedelta(days=index - 11)
        business = known - timedelta(days=3) if index % 4 == 0 else None
        event_id = f"EV-ORIGIN-{index:02d}"
        candidates.append({
            "event_id": event_uuid(event_id),
            "known_at": fmt(known),
            "business_known_at": fmt(business) if business else None,
        })
        statements.append(insert_event(
            event_id=event_id, known_at=known, ingest_at=ingest,
            business_known_at=business,
            source="declared" if business else None,
            approval=f"APV-{index}" if business else None,
        ))
    rc, out = psql("\n".join(statements))
    assert rc == 0, out

    origins = [ORIGIN + timedelta(days=30 * offset) for offset in range(EXPECTED_ORIGIN_COUNT)]
    audit = IsolationAuditLog()
    results = assert_all_origins(
        origins=origins, candidates=candidates, audit_log=audit,
        tenant_id=TENANT, request_source="pytest-12-origins", fail_fast=False,
    )
    assert len(results) == EXPECTED_ORIGIN_COUNT
    sql_crosscheck = 0
    for result in results:
        # Python 断言：失败集合中的每一个 known_time 都严格晚于该原点。
        assert all(failure.known_time > result.origin for failure in result.failures)
        rc, out = psql(f"""
          SELECT e.event_id FROM event e
          WHERE e.tenant_id='{TENANT}'
            AND fn_event_known_time(e.known_at, e.business_known_at)
                > {ts_literal(result.origin)};
        """, tuples=True)
        assert rc == 0, out
        sql_ids = {line.strip() for line in out.splitlines() if line.strip()}
        py_ids = {item.event_id for item in result.failures}
        assert sql_ids == py_ids, (result.origin, sql_ids, py_ids)
        sql_crosscheck += 1
    print(f"[ORIGIN-#8] 12/12 原点断言与 SQL 逐条一致：{sql_crosscheck}")
    assert sql_crosscheck == EXPECTED_ORIGIN_COUNT

    # 失败路径：fail_fast 先写全审计再抛 LEAK_GUARD_VIOLATION。
    failing_audit = IsolationAuditLog()
    with pytest.raises(EventIsolationError) as raised:
        assert_all_origins(
            origins=[ORIGIN], candidates=candidates, audit_log=failing_audit,
            tenant_id=TENANT, request_source="pytest-failfast",
        )
    assert raised.value.code == "LEAK_GUARD_VIOLATION"
    assert len(failing_audit.entries()) == len(raised.value.failures) > 0
    audit_count = len(failing_audit.entries())
    print(f"[ORIGIN-#8-FAIL] 回测中止 code={raised.value.code}，审计 {audit_count} 条")


def test_isolation_audit_20_complete():  # 无 DB 依赖：审计四要素纯函数校验
    origin = ORIGIN
    audit = IsolationAuditLog()
    reasons = (EXCLUSION_BIZ_KNOWN_AFTER_ORIGIN, EXCLUSION_KNOWN_AFTER_ORIGIN)
    for index in range(20):
        known = origin + timedelta(days=index + 1)
        business = known - timedelta(days=1) if index % 2 else None
        candidate = {
            "event_id": f"EV-AUDIT-{index:02d}",
            "known_at": fmt(known),
            "business_known_at": fmt(business) if business else None,
        }
        result = assert_event_known_time(
            origin=origin, candidates=[candidate], tenant_id=TENANT,
            request_source="pytest-audit-redteam",
        )
        assert not result.passed
        failure = result.failures[0]
        expected_reason = reasons[1] if business is None else reasons[0]
        assert failure.reason == expected_reason
        audit.append(build_audit_entry(
            event_id=failure.event_id, origin=failure.origin,
            known_time=failure.known_time, reason=failure.reason,
            request_source=failure.request_source, tenant_id=TENANT,
        ))
    entries = audit.as_dicts()
    assert len(entries) == 20
    required = ("event_id", "origin", "known_time", "reason", "request_source")
    for entry in entries:
        assert all(entry[field] for field in required)
        assert entry["reason"] in reasons
    print(f"[AUDIT-#9] 20/20 隔离审计四要素齐全，原因码仅取权威枚举：{len(entries)}")


# ---------- 强制 as_of / 裸查拒绝 / 保守性 / 来源可查（§9.8 #10–#13） ----------
def test_as_of_required_and_bare_table_blocked_20(migrated_db, api_client):  # noqa: ARG001
    for _index in range(20):
        response = api_client.get("/v1/events")
        assert response.status_code == 422, response.text
        assert response.json()["code"] == "LEAK_GUARD_VIOLATION"
    reset_events()
    ingest = datetime(2026, 1, 2, tzinfo=UTC)
    statements = [
        insert_event(
            event_id=f"EV-ASOF-{index:02d}",
            known_at=ORIGIN + timedelta(days=index + 1), ingest_at=ingest,
        )
        for index in range(20)
    ]
    rc, out = psql("\n".join(statements))
    assert rc == 0, out
    assert scalar(f"SELECT count(*)::text FROM v_event_asof('{fmt(ORIGIN)}'::timestamptz);") == "0"
    # 第一道：应用默认角色对基表无 SELECT 权限（裸查直接拒绝）。
    assert scalar(
        "SELECT has_table_privilege('role_app_default','event','SELECT')::text;"
    ) == "false"
    rc, out = psql("""
      BEGIN;
      SET LOCAL ROLE role_app_default;
      SELECT count(*) FROM event;
      COMMIT;
    """, tuples=True)
    assert rc != 0 and "permission denied" in out.lower(), out
    # 第二道：即便临时授予 SELECT，RLS 在 app.as_of 未放宽时仍零行可见（fail-closed）。
    psql("GRANT SELECT ON event TO role_app_default;")
    rc, out = psql(f"""
      BEGIN;
      SET LOCAL ROLE role_app_default;
      SET LOCAL app.as_of = '{fmt(ORIGIN)}';
      SELECT count(*) FROM event;
      COMMIT;
    """, tuples=True)
    assert rc == 0, out
    bare_count = next(int(line) for line in out.splitlines() if line.strip().isdigit())
    assert bare_count == 0, out
    rc, out = psql(f"""
      BEGIN;
      SET LOCAL ROLE role_app_default;
      SET LOCAL app.as_of = '{fmt(ORIGIN + timedelta(days=25))}';
      SELECT count(*) FROM event;
      COMMIT;
    """, tuples=True)
    assert rc == 0, out
    visible = next(int(line) for line in out.splitlines() if line.strip().isdigit())
    assert visible == 20, out
    psql("REVOKE SELECT ON event FROM role_app_default;")
    print(f"[ASOF-#11/#12] 缺参 20/20 拒绝；裸查原点可见 {bare_count}，放宽后可见 {visible}")


def test_conservative_and_source_traceable_20(migrated_db):  # noqa: ARG001
    reset_events()
    ingest = datetime(2026, 1, 2, tzinfo=UTC)
    statements = [
        insert_event(
            event_id=f"EV-SRC-{index:02d}",
            known_at=datetime(2026, 3, 1, tzinfo=UTC) + timedelta(days=index),
            ingest_at=ingest,
        )
        for index in range(20)
    ]
    rc, out = psql("\n".join(statements))
    assert rc == 0, out
    as_of = ORIGIN + timedelta(days=60)
    rc, out = psql(f"""
      SELECT event_id, known_time, known_time_source, source_system
      FROM v_event_asof('{fmt(as_of)}'::timestamptz) ORDER BY event_id;
    """, tuples=True)
    assert rc == 0, out
    rows = [line for line in out.strip().splitlines() if "|" in line]
    assert len(rows) == 20
    rc, out = psql(
        "SELECT event_id, known_at::text, created_by, source_ref FROM event;", tuples=True
    )
    assert rc == 0, out
    base_by_id = {
        parts[0]: (parts[1], parts[2], parts[3])
        for parts in (line.split("|") for line in out.strip().splitlines() if "|" in line)
    }
    for line in rows:
        event_id, known_time, source, system = line.split("|")
        known_at, creator, source_ref = base_by_id[event_id]
        assert source == "first_ingest"
        assert system and creator and source_ref.startswith("ods.raw_snapshot#")
        assert known_time.startswith(known_at[:10]), (event_id, known_time, known_at)
    print("[CONSERVATIVE-#10/#13] 20/20 未审批事件取 known_at / first_ingest，来源与录入人齐全")


# ---------- 审批留痕可点开 + 归因卡标注（§9.8 #14/#15） ----------
def test_api_approval_flow_and_audit(api_client, migrated_db):  # noqa: ARG001
    created = api_client.post("/v1/events", json=base_event_body())
    assert created.status_code == 201, created.text
    payload = created.json()["data"]
    event_id = payload["event_id"]
    assert payload["derived_category"] == derived_category(None)
    assert payload["known_time_source"] == known_time_source(None)

    declared = api_client.post(f"/v1/events/{event_id}/declare-business-known", json={
        "business_known_at": "2026-03-20T00:00:00Z",
        "business_known_source": "3/20 市场部邮件确认，附件 MKT-0320",
    })
    assert declared.status_code == 200, declared.text
    approval_ref = declared.json()["data"]["approval_ref"]
    assert declared.json()["data"]["status"] == "PENDING"

    pending = api_client.get("/v1/events", params={"as_of": payload["known_at"]})
    assert pending.json()["data"][0]["derived_category"] == derived_category(None)

    decided = api_client.post(f"/v1/events/approvals/{approval_ref}/decide", json={
        "decision": "APPROVED",
    })
    assert decided.status_code == 200, decided.text
    detail = api_client.get(f"/v1/events/{event_id}", params={"as_of": fmt(ORIGIN)})
    assert detail.json()["data"]["derived_category"] == derived_category(
        datetime(2026, 3, 20, tzinfo=UTC)
    )
    assert detail.json()["data"]["business_known_approval_ref"] == approval_ref
    assert detail.json()["data"]["version_seq"] == 2

    audit = api_client.get(f"/v1/events/approvals/{approval_ref}/audit")
    records = audit.json()["data"]
    actions = {record["action"] for record in records}
    assert {"DECLARE", "DECIDE"} <= actions
    assert any(record.get("decision") == "APPROVED" for record in records)
    print(f"[AUDIT-#14] 引用 {approval_ref} 可点开，审批审计 {len(records)} 条且与绑定载荷一致")


def test_event_attribution_cards_30_keep_non_causal_note():
    events = []
    for index in range(30):
        known = ORIGIN - timedelta(days=index)
        events.append({
            "event_type": "促销",
            "occurred_at": fmt(known - timedelta(days=1)),
            "known_at": fmt(known),
            "narrative": f"618 大促区间共变样本 {index}",
        })
    cards = build_event_cards(events, ORIGIN)
    assert len(cards) == 1
    card = cards[0]
    assert "模型归因，非因果" in card.disclaimer
    assert "观察性（非实验）" in card.evidence_level
    assert len(card.known_times) == 30
    future = [{
        "event_type": "促销",
        "occurred_at": fmt(ORIGIN),
        "known_at": fmt(ORIGIN + timedelta(days=1)),
        "narrative": "事后事件",
    }]
    assert build_event_cards(future, ORIGIN) == ()
    print("[ATTRIBUTION-#15] 30/30 归因卡固定标注模型归因非因果且携带可知时间；事后事件零卡")
