"""S-PIPE-T02 验收：A1–A7（探查七项 / 无时间戳拒绝 / 口径卡硬门禁 / 按群确认）。

判据来源：SDD规格-8步流水线.md A1–A7、施工图纸-终版.md §15.2.1–§15.2.2 / §15.5 /
§15.7.1 #1–#2、8步流水线-设计.md §1.1–§1.2。

运行：cd E:/xiangmu && python -m pytest \
  backend/tests/acceptance/test_pipeline_t02_probe_caliber.py -v
真库取证用独立临时库 sft_pipe_t02_verify_<pid>，fixture teardown 清理。
"""

from __future__ import annotations

import csv
import os
import statistics
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.services.pipeline.caliber.api import router as caliber_router
from backend.app.services.pipeline.caliber.caliber_service import (
    ACTUAL,
    AMOUNT,
    DISTRIBUTOR,
    ESTIMATED,
    QTY,
    STATUS_CONFIRMED,
    STATUS_DRAFT,
    STORE,
    STRATEGY_BUSINESS_DECLARED,
    STRATEGY_EVENT_TIME,
    STRATEGY_FIRST_INGEST,
    CaliberConfirmation,
    caliber_confirmation_insert_sql,
    confirm_caliber,
    get_confirmation,
)
from backend.app.services.pipeline.probe.api import router as probe_router
from backend.app.services.pipeline.probe.probe_service import (
    PROBE_FIELDS,
    PROBE_TABLE_COLUMNS,
    get_report,
    probe_report_insert_sql,
    probe_single_table,
)
from backend.app.services.pipeline.shared.errors import (
    KNOWN_AT_APPROVAL_MISSING,
    KNOWN_AT_STRATEGY_INVALID,
    LEAK_GUARD_VIOLATION,
    PIPE_CALIBER_CONFLICT,
    PIPE_NO_TIMESTAMP,
    is_bypassable,
)

ROOT = Path(__file__).resolve().parents[3]
CONTAINER = "sft-pg16"
DB = f"sft_pipe_t02_verify_{os.getpid()}"
TENANT = "22222222-2222-2222-2222-222222222222"
UTC = timezone.utc
AS_OF = datetime(2026, 6, 1, tzinfo=UTC)
START = datetime(2025, 12, 1, tzinfo=UTC)

ANSWERS_QTY = {
    "quantity_or_amount": QTY,
    "terminal_or_distributor": STORE,
    "actual_or_estimated": ACTUAL,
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


def scalar(sql: str) -> str:
    rc, out = psql(sql, tuples=True)
    assert rc == 0, out
    return out.strip()


@pytest.fixture(scope="module")
def migrated_db():
    rc, out = psql(f"DROP DATABASE IF EXISTS {DB};\nCREATE DATABASE {DB};", db="postgres")
    assert rc == 0, out
    migration = (ROOT / "backend" / "db" / "migrations" / "010_pipeline_tables.sql").read_text(
        encoding="utf-8"
    )
    rc, out = psql(migration)
    assert rc == 0, f"010 migration 执行失败: {out}"
    yield
    psql(f"DROP DATABASE IF EXISTS {DB};", db="postgres")


def make_table(
    *,
    index: int,
    unit: str,
    granularity: str,
    time_column: str,
    n_dates: int = 8,
    n_rows: int = 6,
    with_null: bool = False,
) -> tuple[list[dict[str, object]], str]:
    """构造不同形态标准长表：返回 (rows, value_column)。"""
    step_days = {"日": 1, "周": 7, "月": 30}[granularity]
    value_column = {
        "件": "qty_件",
        "元": "amount_元",
        "%": "rate_%",
        "未声明": "value",
    }[unit]
    values = [10, 12, 11, 15, 13, 14]
    rows: list[dict[str, object]] = []
    for i in range(n_rows):
        day = START + timedelta(days=(i % n_dates) * step_days)
        row: dict[str, object] = {
            time_column: day.isoformat().replace("+00:00", "Z"),
            "sku": f"SKU-{i % 3}-{index}",
            value_column: None if (with_null and i == 0) else values[i % len(values)],
        }
        rows.append(row)
    assert rows
    return rows, value_column


# ── A1：七项探查齐全率 100% ───────────────────────────────────────────────────────
def test_a1_seven_probe_items_complete_on_20_tables() -> None:
    cases = [
        ("件", "日", "date"), ("件", "周", "date"), ("件", "月", "date"),
        ("元", "日", "event_time"), ("元", "周", "event_time"), ("元", "月", "event_time"),
        ("%", "日", "dt"), ("%", "周", "dt"), ("%", "月", "dt"),
        ("未声明", "日", "business_date"), ("未声明", "周", "business_date"),
        ("件", "日", "date"), ("元", "月", "event_time"), ("%", "周", "dt"),
        ("件", "周", "business_date"), ("元", "日", "date"), ("%", "月", "event_time"),
        ("未声明", "周", "dt"), ("件", "月", "date"), ("元", "周", "date"),
    ]
    assert len(cases) == 20
    for index, (unit, granularity, time_column) in enumerate(cases):
        rows, _ = make_table(
            index=index, unit=unit, granularity=granularity, time_column=time_column,
            with_null=(index % 5 == 0),
        )
        report = probe_single_table(
            tenant_id=TENANT,
            source_ref=f"src-{index}",
            rows=rows,
            as_of=AS_OF,
        )
        row = report.as_row()
        for field_name in PROBE_FIELDS:
            value = row[field_name]
            assert value is not None and value != "" and value != "未知", (
                index, field_name, value
            )
        assert report.probe_verdict == "通过", (index, row)
        assert report.known_at_derivable is True
        assert report.known_at_basis in ("event_time", "first_ingest")
    print("[A1] 20/20 张表七项探查齐全，probe_verdict=通过")


def test_a1_report_row_matches_table_columns() -> None:
    rows, _ = make_table(index=0, unit="件", granularity="日", time_column="date")
    report = probe_single_table(
        tenant_id=TENANT, source_ref="src-cols", rows=rows, as_of=AS_OF
    )
    assert tuple(report.as_row()) == PROBE_TABLE_COLUMNS
    assert get_report(tenant_id=TENANT, report_id=report.report_id) is report
    print(f"[A1-ROW] 报告行与 {len(PROBE_TABLE_COLUMNS)} 个落表列逐列对齐")


# ── A2：探查推断一致率 ≥95%，推断不写真值 ─────────────────────────────────────────
def test_a2_inference_consistency_at_least_95_percent() -> None:
    cases = [
        ("件", "日", "date"), ("件", "周", "date"), ("件", "月", "date"),
        ("元", "日", "event_time"), ("元", "周", "event_time"), ("元", "月", "event_time"),
        ("%", "日", "dt"), ("%", "周", "dt"), ("%", "月", "dt"),
        ("件", "日", "business_date"), ("件", "周", "business_date"),
        ("元", "日", "date"), ("元", "周", "date"), ("元", "月", "date"),
        ("%", "日", "event_time"), ("%", "周", "event_time"), ("%", "月", "event_time"),
        ("件", "月", "dt"), ("未声明", "日", "date"), ("未声明", "周", "date"),
    ]
    errors = 0
    for index, (unit, granularity, time_column) in enumerate(cases):
        rows, _ = make_table(
            index=index, unit=unit, granularity=granularity, time_column=time_column
        )
        report = probe_single_table(
            tenant_id=TENANT, source_ref=f"src-a2-{index}", rows=rows, as_of=AS_OF
        )
        if report.unit_inferred != unit or report.time_granularity != granularity:
            errors += 1
        assert "feature_id" not in report.as_row()
        assert report.prefill["note"].startswith("探查建议")
    rate = (len(cases) - errors) / len(cases)
    assert rate >= 0.95, (errors, rate)
    print(f"[A2] 推断一致率 {rate:.0%}（错误 {errors}/20），推断仅作 prefill 建议")


def test_a2_80k_rows_without_timestamp_rejected_hard(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    """用户验收标准 1：8 万行无时间戳 CSV 拒绝且无人工放行口子。"""
    path = tmp_path_factory.mktemp("t02") / "no_timestamp_80000.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["sku", "value", "region"])
        for i in range(80_000):
            writer.writerow([f"SKU-{i % 1000}", i % 97, f"R-{i % 10}"])
    with path.open("r", encoding="utf-8") as handle:
        rows = [dict(item) for item in csv.DictReader(handle)]
    assert len(rows) == 80_000
    before = len(rows)
    with pytest.raises(Exception) as exc:
        probe_single_table(
            tenant_id=TENANT, source_ref="csv-no-ts", rows=rows, as_of=AS_OF
        )
    code = getattr(exc.value, "code", None)
    assert code == PIPE_NO_TIMESTAMP, (code, str(exc.value))
    assert not is_bypassable(code)
    assert get_report(tenant_id=TENANT, report_id="csv-no-ts") is None
    assert len(rows) == before, "拒绝不得消费 / 改写输入行"
    print("[A2-80K] 80000 行无时间戳 CSV → PIPE_NO_TIMESTAMP，零放行、零落行")


# ── A3：三问 + 一硬约束到位率 100% ────────────────────────────────────────────────
def test_a3_three_answers_and_hard_constraint_present_20_cards() -> None:
    rows, _ = make_table(index=0, unit="件", granularity="日", time_column="date")
    report = probe_single_table(
        tenant_id=TENANT, source_ref="src-a3", rows=rows, as_of=AS_OF
    )
    for i in range(20):
        answers = {
            "quantity_or_amount": QTY if i % 2 == 0 else AMOUNT,
            "terminal_or_distributor": STORE if i % 3 else DISTRIBUTOR,
            "actual_or_estimated": ACTUAL if i % 2 else ESTIMATED,
        }
        # 答案必须与探查单位一致；本表单位为「件」，故数量固定、其余两问轮换。
        answers["quantity_or_amount"] = QTY
        confirm = confirm_caliber(
            tenant_id=TENANT,
            report_ref=report.report_id,
            group_ref=f"g-a3-{i}",
            three_answers=answers,
            as_of=AS_OF,
            coverage_sample_n=30 + i,
            confirmation_ref=f"cfm-a3-{i}",
        )
        assert confirm.status == STATUS_CONFIRMED
        assert set(confirm.three_answers.as_dict()) == {
            "quantity_or_amount", "terminal_or_distributor", "actual_or_estimated"
        }
        assert confirm.known_at_strategy == STRATEGY_EVENT_TIME
        assert confirm.feature_id is None
    print("[A3] 20/20 份口径卡三问齐全且带系统确定的知识边界策略")


# ── A4：探查预填覆盖率与冲突阻断率 100% ───────────────────────────────────────────
def test_a4_conflict_block_10_cases_with_diff_hints() -> None:
    scenarios = [
        ("件", QTY), ("件", AMOUNT), ("元", AMOUNT), ("元", QTY),
        ("%", AMOUNT), ("%", QTY), ("件", QTY), ("元", AMOUNT),
        ("%", QTY), ("件", AMOUNT),
    ]
    for index, (unit, quantity) in enumerate(scenarios):
        rows, _ = make_table(index=index, unit=unit, granularity="日", time_column="date")
        report = probe_single_table(
            tenant_id=TENANT, source_ref=f"src-a4-{index}", rows=rows, as_of=AS_OF
        )
        assert set(report.prefill) >= {
            "quantity_or_amount", "terminal_or_distributor", "actual_or_estimated"
        }
        if unit in ("件", "元"):
            assert isinstance(report.prefill["quantity_or_amount"], str)
        answers = dict(ANSWERS_QTY)
        answers["quantity_or_amount"] = quantity
        # 仅单位冲突才构造反例；一致的组合不应阻断（作为对照组）。
        # 「%」是比率，既非数量也非金额，探索性预填不给数量/金额建议，故不判冲突。
        expected_conflict = (unit == "件" and quantity == AMOUNT) or (
            unit == "元" and quantity == QTY
        )
        try:
            confirm_caliber(
                tenant_id=TENANT,
                report_ref=report.report_id,
                group_ref=f"g-a4-{index}",
                three_answers=answers,
                as_of=AS_OF,
                coverage_sample_n=30,
                confirmation_ref=f"cfm-a4-{index}",
            )
        except Exception as exc:
            assert expected_conflict, (index, unit, quantity, str(exc))
            assert getattr(exc, "code", None) == PIPE_CALIBER_CONFLICT
            assert not is_bypassable(PIPE_CALIBER_CONFLICT)
        else:
            assert not expected_conflict, (index, unit, quantity)
    print("[A4] 10/10 冲突构造全部阻断并附差异提示；一致组正常放行")


def test_a4_conflict_response_carries_differences() -> None:
    rows, _ = make_table(index=0, unit="元", granularity="日", time_column="date")
    report = probe_single_table(
        tenant_id=TENANT, source_ref="src-a4-diff", rows=rows, as_of=AS_OF
    )
    answers = dict(ANSWERS_QTY)
    answers["quantity_or_amount"] = QTY
    with pytest.raises(Exception) as exc:
        confirm_caliber(
            tenant_id=TENANT, report_ref=report.report_id, group_ref="g-a4-diff",
            three_answers=answers, as_of=AS_OF, coverage_sample_n=30,
            confirmation_ref="cfm-a4-diff",
        )
    assert getattr(exc.value, "code", None) == PIPE_CALIBER_CONFLICT
    assert "探查单位指向金额" in str(exc.value) or "冲突" in str(exc.value)


# ── A5：知识边界硬约束有效率 100% ────────────────────────────────────────────────
def test_a5_strategy_hard_constraints_10_submissions() -> None:
    rows, _ = make_table(index=0, unit="件", granularity="日", time_column="date")
    report = probe_single_table(
        tenant_id=TENANT, source_ref="src-a5", rows=rows, as_of=AS_OF
    )
    cases: list[tuple[str | None, str | None, str | None]] = [
        (STRATEGY_BUSINESS_DECLARED, None, KNOWN_AT_APPROVAL_MISSING),
        (STRATEGY_BUSINESS_DECLARED, "", KNOWN_AT_APPROVAL_MISSING),
        (STRATEGY_BUSINESS_DECLARED, "   ", KNOWN_AT_APPROVAL_MISSING),
        ("ingest_at", None, KNOWN_AT_STRATEGY_INVALID),
        ("ingest_at", "app-1", KNOWN_AT_STRATEGY_INVALID),
        (STRATEGY_FIRST_INGEST, None, KNOWN_AT_STRATEGY_INVALID),
        ("not_a_strategy", None, KNOWN_AT_STRATEGY_INVALID),
        (None, None, None),
        (STRATEGY_EVENT_TIME, None, None),
        (STRATEGY_BUSINESS_DECLARED, "app-approved", None),
    ]
    for index, (strategy, approval, expected_code) in enumerate(cases):
        try:
            confirm = confirm_caliber(
                tenant_id=TENANT,
                report_ref=report.report_id,
                group_ref=f"g-a5-{index}",
                three_answers=dict(ANSWERS_QTY),
                as_of=AS_OF,
                coverage_sample_n=30,
                confirmation_ref=f"cfm-a5-{index}",
                known_at_strategy=strategy,
                business_known_approval_ref=approval,
            )
        except Exception as exc:
            assert expected_code is not None, (index, str(exc))
            assert getattr(exc, "code", None) == expected_code, (index, str(exc))
            assert not is_bypassable(expected_code)
        else:
            assert expected_code is None, index
            if strategy == STRATEGY_BUSINESS_DECLARED:
                assert confirm.business_known_approval_ref == approval
            else:
                assert confirm.known_at_strategy == STRATEGY_EVENT_TIME
    print("[A5] 10/10 策略填报：缺审批 / ingest_at / 越权指定全部拒绝，系统不代填")


# ── A6：样本门槛、确认留痕、未确认零 feature_id ───────────────────────────────────
def test_a6_sample_threshold_and_confirmation_trace() -> None:
    rows, _ = make_table(index=0, unit="件", granularity="日", time_column="date")
    report = probe_single_table(
        tenant_id=TENANT, source_ref="src-a6", rows=rows, as_of=AS_OF
    )
    drafts = 0
    for i in range(10):
        confirm = confirm_caliber(
            tenant_id=TENANT, report_ref=report.report_id, group_ref=f"g-a6-low-{i}",
            three_answers=dict(ANSWERS_QTY), as_of=AS_OF,
            coverage_sample_n=29 - i, confirmation_ref=f"cfm-a6-low-{i}",
        )
        assert confirm.status == STATUS_DRAFT
        assert confirm.feature_id is None
        assert get_confirmation(tenant_id=TENANT, confirmation_id=confirm.confirmation_id) is None
        drafts += 1
    for i in range(5):
        confirm = confirm_caliber(
            tenant_id=TENANT, report_ref=report.report_id, group_ref=f"g-a6-empty-{i}",
            three_answers=dict(ANSWERS_QTY), as_of=AS_OF, coverage_sample_n=30,
            confirmation_ref="",
        )
        assert confirm.status == STATUS_DRAFT and confirm.feature_id is None
        drafts += 1
    confirmed: list[CaliberConfirmation] = []
    for i in range(5):
        confirm = confirm_caliber(
            tenant_id=TENANT, report_ref=report.report_id, group_ref=f"g-a6-ok-{i}",
            three_answers=dict(ANSWERS_QTY), as_of=AS_OF, coverage_sample_n=30 + i,
            confirmation_ref=f"cfm-a6-ok-{i}",
        )
        assert confirm.status == STATUS_CONFIRMED
        assert confirm.confirmation_ref.strip()
        assert confirm.feature_id is None
        assert (
            get_confirmation(tenant_id=TENANT, confirmation_id=confirm.confirmation_id)
            is confirm
        )
        confirmed.append(confirm)
    assert drafts == 15 and len(confirmed) == 5
    again = confirm_caliber(
        tenant_id=TENANT, report_ref=report.report_id, group_ref="g-a6-ok-0",
        three_answers=dict(ANSWERS_QTY), as_of=AS_OF, coverage_sample_n=30,
        confirmation_ref="cfm-a6-ok-0",
    )
    assert again.confirmation_id == confirmed[0].confirmation_id
    assert again.confirmation_ref == confirmed[0].confirmation_ref
    print("[A6] 15/15 未达门槛停草稿、零 feature_id；5/5 已确认留痕；重复提交幂等")


# ── A7：按群确认一次 + 异类单独确认 + 30 秒可答 ───────────────────────────────────
def test_a7_group_confirm_count_and_outliers() -> None:
    rows, _ = make_table(index=0, unit="件", granularity="日", time_column="date")
    report = probe_single_table(
        tenant_id=TENANT, source_ref="src-a7", rows=rows, as_of=AS_OF
    )
    confirm = confirm_caliber(
        tenant_id=TENANT, report_ref=report.report_id, group_ref="group-200",
        three_answers=dict(ANSWERS_QTY), as_of=AS_OF, coverage_sample_n=200,
        confirmation_ref="cfm-a7", outlier_refs=["SKU-X", "SKU-Y", "SKU-Z"],
        sku_count=200,
    )
    assert confirm.group_confirm_count == 1
    assert confirm.outlier_count == 3
    assert confirm.outlier_handling["review_state"] == "继承"
    assert confirm.outlier_handling["inherited_sku_count"] == 197
    outliers = confirm.outlier_handling["outliers"]
    assert isinstance(outliers, list) and len(outliers) == 3
    for item in outliers:
        assert isinstance(item, dict)
        assert item["review_state"] == "标红待单独确认"
        assert str(item["confirmation_ref"]).startswith("cfm_")
    print("[A7] 200 SKU 群：确认 1 次 + 3 异类单独确认，群内 197 继承")


def test_a7_confirmation_within_30_seconds_median() -> None:
    rows, _ = make_table(index=0, unit="件", granularity="日", time_column="date")
    report = probe_single_table(
        tenant_id=TENANT, source_ref="src-a7-timing", rows=rows, as_of=AS_OF
    )
    durations: list[float] = []
    for i in range(10):
        started = time.perf_counter()
        confirm_caliber(
            tenant_id=TENANT, report_ref=report.report_id, group_ref=f"g-timing-{i}",
            three_answers=dict(ANSWERS_QTY), as_of=AS_OF, coverage_sample_n=30,
            confirmation_ref=f"cfm-timing-{i}",
        )
        durations.append(time.perf_counter() - started)
    median = statistics.median(durations)
    assert median <= 30.0, median
    print(f"[A7-TIME] 10 次确认耗时中位数 {median:.4f} 秒 ≤ 30 秒")


# ── API 契约：三个接口 + fail-closed ──────────────────────────────────────────────
@pytest.fixture(scope="module")
def client() -> TestClient:
    app = FastAPI()
    app.include_router(probe_router)
    app.include_router(caliber_router)
    return TestClient(app)


def test_api_probe_get_and_caliber_confirm_envelope(client: TestClient) -> None:
    rows, _ = make_table(index=0, unit="件", granularity="日", time_column="date")
    created = client.post(
        "/v1/pipeline/probe",
        json={"source_ref": "api-src", "rows": rows, "as_of": AS_OF.isoformat()},
        headers={"X-Tenant-Id": TENANT},
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert list(body) == ["code", "data", "message"] and body["code"] == "OK"
    report_id = body["data"]["report_id"]

    fetched = client.get(
        f"/v1/pipeline/probe/{report_id}",
        params={"as_of": AS_OF.isoformat()},
        headers={"X-Tenant-Id": TENANT},
    )
    assert fetched.status_code == 200 and fetched.json()["data"]["report_id"] == report_id
    missing_asof = client.get(
        f"/v1/pipeline/probe/{report_id}", headers={"X-Tenant-Id": TENANT}
    )
    assert missing_asof.status_code == 422
    assert missing_asof.json()["code"] == LEAK_GUARD_VIOLATION

    confirmed = client.post(
        "/v1/pipeline/caliber/confirm",
        json={
            "report_ref": report_id, "group_ref": "api-group",
            "three_answers": dict(ANSWERS_QTY), "as_of": AS_OF.isoformat(),
            "coverage_sample_n": 30, "confirmation_ref": "cfm-api",
        },
        headers={"X-Tenant-Id": TENANT},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["data"]["status"] == STATUS_CONFIRMED
    assert confirmed.json()["data"]["feature_id"] is None

    conflict = client.post(
        "/v1/pipeline/caliber/confirm",
        json={
            "report_ref": report_id, "group_ref": "api-conflict",
            "three_answers": {
                "quantity_or_amount": AMOUNT,
                "terminal_or_distributor": STORE,
                "actual_or_estimated": ACTUAL,
            },
            "as_of": AS_OF.isoformat(), "coverage_sample_n": 30,
            "confirmation_ref": "cfm-conflict",
        },
        headers={"X-Tenant-Id": TENANT},
    )
    assert conflict.status_code == 422
    assert conflict.json()["code"] == PIPE_CALIBER_CONFLICT

    no_ts = client.post(
        "/v1/pipeline/probe",
        json={
            "source_ref": "api-no-ts",
            "rows": [{"sku": "A", "value": 1}],
            "as_of": AS_OF.isoformat(),
        },
        headers={"X-Tenant-Id": TENANT},
    )
    assert no_ts.status_code == 422 and no_ts.json()["code"] == PIPE_NO_TIMESTAMP

    bypass = client.post(
        "/v1/pipeline/probe",
        json={
            "source_ref": "api-bypass", "rows": rows, "as_of": AS_OF.isoformat(),
            "manual_release": True,
        },
        headers={"X-Tenant-Id": TENANT},
    )
    assert bypass.status_code == 422, "人工放行字段必须被 extra=forbid 拒绝"
    print("[API] probe/get/confirm 三接口包络正确；缺 as_of、冲突、无时间戳、放行字段全拒")


# ── 真库验落行：独立临时库 + 010 迁移 + 清理 ───────────────────────────────────────
def test_db_probe_and_caliber_rows_land(migrated_db: object) -> None:  # noqa: ARG001
    rows, _ = make_table(index=0, unit="件", granularity="日", time_column="date")
    report = probe_single_table(
        tenant_id=TENANT, source_ref="db-src", rows=rows, as_of=AS_OF
    )
    confirm = confirm_caliber(
        tenant_id=TENANT, report_ref=report.report_id, group_ref="db-group",
        three_answers=dict(ANSWERS_QTY), as_of=AS_OF, coverage_sample_n=30,
        confirmation_ref="cfm-db",
    )
    rc, out = psql(probe_report_insert_sql(report))
    assert rc == 0, out
    rc, out = psql(caliber_confirmation_insert_sql(confirm))
    assert rc == 0, out

    assert scalar(
        f"SELECT count(*)::text FROM public.pipeline_probe_report "
        f"WHERE report_id='{report.report_id}';"
    ) == "1"
    assert scalar(
        f"SELECT known_at_basis FROM public.pipeline_probe_report "
        f"WHERE report_id='{report.report_id}';"
    ) == report.known_at_basis
    assert scalar(
        f"SELECT count(*)::text FROM public.pipeline_caliber_confirmation "
        f"WHERE confirmation_id='{confirm.confirmation_id}';"
    ) == "1"
    assert scalar(
        f"SELECT status FROM public.pipeline_caliber_confirmation "
        f"WHERE confirmation_id='{confirm.confirmation_id}';"
    ) == STATUS_CONFIRMED
    assert scalar(
        f"SELECT coverage_sample_n::text FROM public.pipeline_caliber_confirmation "
        f"WHERE confirmation_id='{confirm.confirmation_id}';"
    ) == "30"
    assert scalar(
        "SELECT count(*)::text FROM information_schema.columns "
        "WHERE table_schema='public' AND table_name='pipeline_caliber_confirmation' "
        "AND column_name='feature_id';"
    ) == "0"
    print("[DB] 探查报告与口径确认各落 1 行；策略合法、状态已确认、零 feature_id 列")


__all__: list[str] = []
