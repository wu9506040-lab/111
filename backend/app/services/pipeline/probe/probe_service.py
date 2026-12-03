"""S-PIPE-T02 / A1–A2：单表七项探查与探查报告落表。

权威源：施工图纸-终版.md §15.2.1（pipeline_probe_report 字段清单与约束）、
§15.3 #1–#2、§15.5（PIPE_NO_TIMESTAMP / PIPE_PROBE_INSUFFICIENT）、
8步流水线-设计.md §1.1、SDD规格-8步流水线.md A1–A2。

纪律（不可绕过）：
- 七项：字段类型 / 时间粒度 / 时间戳列 / 覆盖率 / 空值率 / 单位 / 行数，缺一
  ``probe_verdict=证据不足``，不进口径确认；
- 无可识别时间戳列或无法推导 ``known_at`` → 直接 ``PIPE_NO_TIMESTAMP``，
  本模块不设豁免字段、不设人工放行入口，探查/口径表不落行；
- ``known_at_basis`` 只允许 ``event_time`` / ``first_ingest``，禁止 ``ingest_at``；
- 探查推断值只做口径卡预填建议，不写成真值、不产生 ``feature_id``；
- 取数前复用 T01 ``shared/known_at_assert`` 的整批双断言，失败零部分结果。
"""

from __future__ import annotations

import math
import re
import statistics
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Final, TypeVar

from backend.app.core.contracts.requests import LEAK_GUARD_VIOLATION
from backend.app.core.temporal.knowledge_time import require_aware
from backend.app.services.pipeline.shared.errors import (
    PIPE_KNOWN_AT_ASSERT,
    PIPE_NO_TIMESTAMP,
    PIPE_PROBE_INSUFFICIENT,
    PipelineError,
)
from backend.app.services.pipeline.shared.known_at_assert import (
    KnownAtAssertionError,
    check_known_at_batch,
)
from backend.app.services.pipeline.shared.state_machine import (
    PIPELINE_EXECUTION,
    STAGE_ACCESS,
    STAGE_PROBE,
    STAGE_TERMINATED,
    VERDICT_INSUFFICIENT,
    VERDICT_PASS,
)

# 七项探查字段（A1 齐全率逐项核对，缺一即证据不足）。
PROBE_FIELDS: Final[tuple[str, ...]] = (
    "field_type",
    "time_granularity",
    "timestamp_column",
    "coverage",
    "null_rate",
    "unit_inferred",
    "row_count",
)

KNOWN_AT_BASIS_EVENT: Final = "event_time"
KNOWN_AT_BASIS_FIRST_INGEST: Final = "first_ingest"
_UNIT_UNDECLARED: Final = "未声明"
_GRANULARITY_UNKNOWN: Final = "未知"

_VALUE_COLUMN_RE: Final = re.compile(
    r"(value|qty|quantity|amount|sales|demand|volume|rate|percent|%|数值|销量|需求量|数量|金额)",
    re.I,
)
_TIME_COLUMN_RE: Final = re.compile(
    r"(known_at|occurred_at|event_time|event_date|business_date|\bdate\b|\btime\b|"
    r"\bday\b|week|month|日期|时间|发生|dt$)",
    re.I,
)
_INGEST_COLUMN_RE: Final = re.compile(r"(ingest|created_at|loaded_at|导入|入库|落库)", re.I)
_EVENT_COLUMN_RE: Final = re.compile(
    r"(event|occurred|business|sale|order|date|日期|发生|业务)", re.I
)
_AMOUNT_HINT_RE: Final = re.compile(r"(元|万元|金额|amount|cny|rmb|sales_value)", re.I)
_QUANTITY_HINT_RE: Final = re.compile(
    r"(件|箱|吨|打|数量|销量|pcs|qty|quantity|units|个)", re.I
)
_RATE_HINT_RE: Final = re.compile(r"(%|percent|率|rate)", re.I)
_ESTIMATE_HINT_RE: Final = re.compile(r"(估算|预估|estimate|forecast|模拟)", re.I)
_NULL_TOKENS: Final[frozenset[str]] = frozenset({"null", "nan", "none", "na", "n/a"})
_T = TypeVar("_T")

# 落表列全集（与 010_pipeline_tables.sql pipeline_probe_report 逐列对齐）。
PROBE_TABLE_COLUMNS: Final[tuple[str, ...]] = (
    "report_id",
    "tenant_id",
    "source_ref",
    "field_type",
    "time_granularity",
    "timestamp_column",
    "known_at_derivable",
    "known_at_basis",
    "coverage",
    "null_rate",
    "unit_inferred",
    "row_count",
    "probe_verdict",
    "as_of",
    "known_at",
    "occurred_at",
    "business_known_at",
    "business_known_approval_ref",
)


@dataclass(frozen=True)
class ProbeReport:
    """探查报告：既是可返回对象，也是 ``pipeline_probe_report`` 的一行。"""

    report_id: str
    tenant_id: str
    source_ref: str
    field_type: str
    time_granularity: str
    timestamp_column: str | None
    known_at_derivable: bool
    known_at_basis: str
    coverage: float | None
    null_rate: float | None
    unit_inferred: str | None
    row_count: int
    probe_verdict: str
    as_of: datetime
    known_at: datetime
    occurred_at: datetime
    business_known_at: datetime | None = None
    business_known_approval_ref: str | None = None
    prefill: dict[str, object] = field(default_factory=dict)

    def as_row(self) -> dict[str, object]:
        """逐列映射到 ``pipeline_probe_report``（只读事实表行，不写特征集）。"""
        return {
            "report_id": self.report_id,
            "tenant_id": self.tenant_id,
            "source_ref": self.source_ref,
            "field_type": self.field_type,
            "time_granularity": self.time_granularity,
            "timestamp_column": self.timestamp_column,
            "known_at_derivable": self.known_at_derivable,
            "known_at_basis": self.known_at_basis,
            "coverage": self.coverage,
            "null_rate": self.null_rate,
            "unit_inferred": self.unit_inferred,
            "row_count": self.row_count,
            "probe_verdict": self.probe_verdict,
            "as_of": self.as_of,
            "known_at": self.known_at,
            "occurred_at": self.occurred_at,
            "business_known_at": self.business_known_at,
            "business_known_approval_ref": self.business_known_approval_ref,
        }

    def as_dict(self) -> dict[str, object]:
        """API 出参：表行 + 预填建议（建议非真值）。"""
        result: dict[str, object] = dict(self.as_row())
        result["prefill_suggestion"] = dict(self.prefill)
        return result


# 进程内报告台账：API 层按 (tenant_id, report_id) 可查；真实落表由 as_row() 提供。
_REPORT_STORE: dict[tuple[str, str], ProbeReport] = {}


def save_report(report: ProbeReport) -> None:
    """把探查报告写入台账（行内容与落表列逐列一致）。"""
    _REPORT_STORE[(report.tenant_id, report.report_id)] = report


def get_report(*, tenant_id: str, report_id: str) -> ProbeReport | None:
    """按租户 + report_id 查询报告；跨域查不到返回 None。"""
    return _REPORT_STORE.get((tenant_id, report_id))


def sql_literal(value: object) -> str:
    """把落表值安全渲染为 SQL 字面量（单引号加倍；只用于真库取证 INSERT）。"""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, datetime):
        return "'" + value.isoformat().replace("+00:00", "+00") + "'::timestamptz"
    text = str(value)
    if "\x00" in text:
        raise ValueError("SQL 字面量不得含 NUL 字节")
    return "'" + text.replace("'", "''") + "'"


def probe_report_insert_sql(report: ProbeReport) -> str:
    """按表列顺序生成 pipeline_probe_report 的 INSERT（真库验落行用）。"""
    row = report.as_row()
    columns = ", ".join(PROBE_TABLE_COLUMNS)
    values = ", ".join(sql_literal(row[column]) for column in PROBE_TABLE_COLUMNS)
    return f"INSERT INTO public.pipeline_probe_report ({columns}) VALUES ({values});"


def _is_null(value: object) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        stripped = value.strip()
        return not stripped or stripped.lower() in _NULL_TOKENS
    if isinstance(value, float):
        return math.isnan(value)
    return False


def _numeric(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip().replace(",", ""))
        except ValueError:
            return None
    return None


def _probe_time(value: object) -> datetime | None:
    """探查推断用时间解析：日期串补 UTC；不作为 known_at 真值。"""
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)
    return None


def _column_names(rows: Sequence[Mapping[str, object]]) -> tuple[str, ...]:
    names: list[str] = []
    for row in rows:
        for name in row:
            if name not in names:
                names.append(name)
    return tuple(names)


def _sample(values: Sequence[_T], limit: int = 2000) -> list[_T]:
    if len(values) <= limit:
        return list(values)
    step = len(values) / limit
    return [values[int(index * step)] for index in range(limit)]


def _infer_field_type(values: Sequence[object]) -> str:
    kinds: set[str] = set()
    for value in _sample(values):
        if _is_null(value):
            continue
        if isinstance(value, bool):
            kinds.add("布尔")
        elif _numeric(value) is not None:
            kinds.add("数值")
        elif _probe_time(value) is not None:
            kinds.add("时间")
        else:
            kinds.add("文本")
    if not kinds:
        return _GRANULARITY_UNKNOWN
    return kinds.pop() if len(kinds) == 1 else "混合"


def _infer_granularity(values: Sequence[object], column_name: str) -> str:
    times = [item for value in _sample(values) if (item := _probe_time(value)) is not None]
    if len(times) >= 2:
        ordered_dates = sorted({item.date() for item in times})
        gaps = [
            (later - earlier).days
            for earlier, later in zip(ordered_dates, ordered_dates[1:], strict=False)
        ]
        if gaps:
            median_gap = statistics.median(gaps)
            if median_gap <= 2:
                return "日"
            if median_gap <= 10:
                return "周"
            return "月"
    lower = column_name.lower()
    if "week" in lower or "周" in column_name:
        return "周"
    if "month" in lower or "月" in column_name:
        return "月"
    if "day" in lower or "日" in column_name:
        return "日"
    return _GRANULARITY_UNKNOWN


def _infer_unit(values: Sequence[object], column_name: str, field_type: str) -> str | None:
    for value in _sample(values, limit=100):
        if isinstance(value, str):
            text = value.strip()
            if _ESTIMATE_HINT_RE.search(text):
                return "估算"
            if _AMOUNT_HINT_RE.search(text):
                return "元"
            if _RATE_HINT_RE.search(text):
                return "%"
            if _QUANTITY_HINT_RE.search(text):
                return "件"
    lower = column_name.lower()
    if _AMOUNT_HINT_RE.search(column_name) or _AMOUNT_HINT_RE.search(lower):
        return "元"
    if _RATE_HINT_RE.search(column_name) or _RATE_HINT_RE.search(lower):
        return "%"
    if _QUANTITY_HINT_RE.search(column_name) or _QUANTITY_HINT_RE.search(lower):
        return "件"
    if _ESTIMATE_HINT_RE.search(column_name) or _ESTIMATE_HINT_RE.search(lower):
        return "估算"
    if field_type == "数值":
        return _UNIT_UNDECLARED
    return None


def _pick_timestamp_column(
    columns: Sequence[str],
    rows: Sequence[Mapping[str, object]],
    declared: str | None,
) -> str | None:
    if declared is not None:
        if declared not in columns or _INGEST_COLUMN_RE.search(declared):
            return None
        return declared
    for name in columns:
        if _INGEST_COLUMN_RE.search(name) or not _TIME_COLUMN_RE.search(name):
            continue
        parsed = [_probe_time(row.get(name)) for row in _sample(list(rows), limit=200)]
        if any(item is not None for item in parsed):
            return name
    return None


def _pick_value_column(columns: Sequence[str], timestamp_column: str | None) -> str | None:
    for name in columns:
        if name != timestamp_column and _VALUE_COLUMN_RE.search(name):
            return name
    for name in columns:
        if name != timestamp_column and not _TIME_COLUMN_RE.search(name):
            return name
    return None


def _prefill(unit: str | None, granularity: str) -> dict[str, object]:
    """只生成预填建议；真值由客户三问确认，不写 feature_id。"""
    quantity_or_amount: str | None = None
    if unit == "元":
        quantity_or_amount = "金额"
    elif unit == "件":
        quantity_or_amount = "数量"
    actual_or_estimated: str | None = None
    if unit == "估算":
        actual_or_estimated = "估算"
    elif unit in ("元", "件", "%"):
        actual_or_estimated = "实测"
    return {
        "quantity_or_amount": quantity_or_amount,
        "terminal_or_distributor": None,
        "actual_or_estimated": actual_or_estimated,
        "time_granularity": granularity,
        "note": "探查建议（非真值）；客户三问确认后才写入口径卡",
    }


def _assert_aware(value: datetime, field_name: str) -> datetime:
    try:
        require_aware(value, field=field_name)
    except ValueError as exc:
        raise PipelineError(LEAK_GUARD_VIOLATION, f"{field_name} 必须带时区且不得缺省") from exc
    return value


def probe_single_table(
    *,
    tenant_id: str,
    source_ref: str,
    rows: Sequence[Mapping[str, object]],
    as_of: datetime,
    row_count: int | None = None,
    declared_time_column: str | None = None,
    known_at: datetime | None = None,
    occurred_at: datetime | None = None,
    business_known_at: datetime | None = None,
    business_known_approval_ref: str | None = None,
) -> ProbeReport:
    """单表七项探查：无时间戳直接拒绝；七项齐全才出 ``通过`` 报告。

    ``as_of`` 必填无默认；tenant_id 由网关注入、不经请求体自报。
    """
    if not tenant_id:
        raise PipelineError(LEAK_GUARD_VIOLATION, "tenant_id 由网关注入，不得为空")
    if not source_ref:
        raise PipelineError(PIPE_PROBE_INSUFFICIENT, "source_ref 必填（batch_id + object + field）")
    _assert_aware(as_of, "as_of")
    PIPELINE_EXECUTION.assert_transition(STAGE_ACCESS, STAGE_PROBE)

    total = row_count if row_count is not None else len(rows)
    if total <= 0 or not rows:
        raise PipelineError(PIPE_PROBE_INSUFFICIENT, "输入行为空，探查七项无证据")

    columns = _column_names(rows)
    timestamp_column = _pick_timestamp_column(columns, rows, declared_time_column)
    if timestamp_column is None:
        PIPELINE_EXECUTION.assert_transition(STAGE_PROBE, STAGE_TERMINATED)
        raise PipelineError(
            PIPE_NO_TIMESTAMP,
            "无可识别时间戳列且 known_at 不可推导：拒绝接入，无人工放行入口",
        )

    time_values = [row.get(timestamp_column) for row in rows]
    parsed_times = [item for value in time_values if (item := _probe_time(value)) is not None]
    if not parsed_times:
        PIPELINE_EXECUTION.assert_transition(STAGE_PROBE, STAGE_TERMINATED)
        raise PipelineError(PIPE_NO_TIMESTAMP, "时间戳列无有效值，known_at 不可推导")

    # 复用 T01 整批双断言：任一行越界即整批拒绝，零部分结果。
    assertion_rows = [
        {"ref": source_ref, "known_at": item, "occurred_at": item} for item in parsed_times
    ]
    assertion = check_known_at_batch(assertion_rows, as_of=as_of, origin=as_of)
    if not assertion.passed:
        raise KnownAtAssertionError(
            assertion.code or PIPE_NO_TIMESTAMP,
            "探查取数前双断言失败：整批拒绝，零部分结果",
            failures=assertion.failures,
        )

    value_column = _pick_value_column(columns, timestamp_column)
    value_values = [row.get(value_column) for row in rows] if value_column else []
    field_type = _infer_field_type(value_values or list(time_values))
    granularity = _infer_granularity(time_values, timestamp_column)
    coverage: float | None = (
        sum(0 if _is_null(value) else 1 for value in value_values) / total
        if value_values
        else None
    )
    all_cells = [item for row in rows for item in row.values()]
    null_rate: float = (
        sum(1 for item in all_cells if _is_null(item)) / len(all_cells) if all_cells else 1.0
    )
    unit = _infer_unit(value_values or list(time_values), value_column or "", field_type)

    missing = [
        name
        for name, value in (
            ("field_type", field_type),
            ("time_granularity", granularity),
            ("timestamp_column", timestamp_column),
            ("coverage", coverage),
            ("null_rate", null_rate),
            ("unit_inferred", unit),
            ("row_count", total),
        )
        if value is None or value == "" or value == _GRANULARITY_UNKNOWN
    ]
    verdict = VERDICT_INSUFFICIENT if missing else VERDICT_PASS

    report_known_at = known_at or min(parsed_times)
    report_occurred_at = occurred_at or min(parsed_times)
    _assert_aware(report_known_at, "known_at")
    _assert_aware(report_occurred_at, "occurred_at")
    if report_known_at > as_of or report_occurred_at > as_of:
        raise PipelineError(PIPE_KNOWN_AT_ASSERT, "known_at / occurred_at 不得晚于 as_of")
    if business_known_at is not None:
        _assert_aware(business_known_at, "business_known_at")
        if (
            business_known_at > report_known_at
            or not (business_known_approval_ref or "").strip()
        ):
            raise PipelineError(
                LEAK_GUARD_VIOLATION, "business_known_at 必带审批引用且 <= known_at"
            )

    basis = (
        KNOWN_AT_BASIS_EVENT
        if _EVENT_COLUMN_RE.search(timestamp_column)
        else KNOWN_AT_BASIS_FIRST_INGEST
    )
    report = ProbeReport(
        report_id=str(uuid.uuid4()),
        tenant_id=tenant_id,
        source_ref=source_ref,
        field_type=field_type,
        time_granularity=granularity,
        timestamp_column=timestamp_column,
        known_at_derivable=True,
        known_at_basis=basis,
        coverage=coverage,
        null_rate=null_rate,
        unit_inferred=unit,
        row_count=total,
        probe_verdict=verdict,
        as_of=as_of,
        known_at=report_known_at,
        occurred_at=report_occurred_at,
        business_known_at=business_known_at,
        business_known_approval_ref=business_known_approval_ref,
        prefill=_prefill(unit, granularity),
    )
    save_report(report)
    return report


__all__ = [
    "PROBE_FIELDS",
    "PROBE_TABLE_COLUMNS",
    "KNOWN_AT_BASIS_EVENT",
    "KNOWN_AT_BASIS_FIRST_INGEST",
    "ProbeReport",
    "save_report",
    "get_report",
    "sql_literal",
    "probe_report_insert_sql",
    "probe_single_table",
]
