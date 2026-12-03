"""S-PIPE-T02 / A3–A7：口径卡三问 + 知识边界硬约束 + 冲突阻断 + 按群确认。

权威源：施工图纸-终版.md §15.2.2（pipeline_caliber_confirmation 字段与约束）、
§15.3 #3、§15.5（PIPE_CALIBER_CONFLICT / KNOWN_AT_STRATEGY_INVALID /
KNOWN_AT_APPROVAL_MISSING）、8步流水线-设计.md §1.2、SDD规格-8步流水线.md A3–A7。

知识边界硬约束（产品评估强调，不可绕过）：
- 探查预填只给建议，客户三问才写真值；答案与探查单位 / 粒度冲突即
  ``PIPE_CALIBER_CONFLICT``，附差异提示，不允许带矛盾前进；
- ``known_at_strategy`` 由系统按探查结果确定，客户不可自由填：
  ``ingest_at`` 物理拒绝，与探查依据不符的物理拒绝；
  ``business_declared`` 必须携带非空审批引用，系统不代填；
- ``coverage_sample_n >= 30``、``confirmation_ref`` 非空才成 ``已确认``；
  未确认零 ``feature_id``；重复提交幂等返回既有确认单；
- 按群确认一次，群内继承；异类 SKU 走单独确认引用（复用 M2 群模板常量）。
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final

from backend.app.core.contracts.requests import LEAK_GUARD_VIOLATION
from backend.app.core.features.group_template import (
    REVIEW_CONFIRMED,
    REVIEW_INHERITED,
    REVIEW_OUTLIER,
)
from backend.app.core.temporal.knowledge_time import require_aware
from backend.app.services.pipeline.probe.probe_service import (
    KNOWN_AT_BASIS_EVENT,
    ProbeReport,
    get_report,
    sql_literal,
)
from backend.app.services.pipeline.shared.errors import (
    KNOWN_AT_APPROVAL_MISSING,
    KNOWN_AT_STRATEGY_INVALID,
    PIPE_CALIBER_CONFLICT,
    PIPE_PROBE_INSUFFICIENT,
    PipelineError,
)
from backend.app.services.pipeline.shared.refs import (
    idempotency_key,
    new_confirmation_ref,
)
from backend.app.services.pipeline.shared.state_machine import (
    PIPELINE_EXECUTION,
    STAGE_CALIBER,
    STAGE_PROBE,
    VERDICT_PASS,
)

QTY: Final = "数量"
AMOUNT: Final = "金额"
STORE: Final = "门店"
DISTRIBUTOR: Final = "经销商"
ACTUAL: Final = "实测"
ESTIMATED: Final = "估算"

STRATEGY_EVENT_TIME: Final = "event_time"
STRATEGY_FIRST_INGEST: Final = "first_ingest"
STRATEGY_BUSINESS_DECLARED: Final = "business_declared"
_STRATEGY_INGEST_AT: Final = "ingest_at"
_ALLOWED_STRATEGIES: Final[frozenset[str]] = frozenset(
    {STRATEGY_EVENT_TIME, STRATEGY_FIRST_INGEST, STRATEGY_BUSINESS_DECLARED}
)

STATUS_DRAFT: Final = "草稿"
STATUS_PENDING: Final = "待确认"
STATUS_CONFIRMED: Final = "已确认"
MIN_SAMPLE_N: Final = 30

_AMOUNT_UNITS: Final[frozenset[str]] = frozenset({"元", "万元", "金额", "人民币"})
_QUANTITY_UNITS: Final[frozenset[str]] = frozenset(
    {"件", "箱", "吨", "打", "数量", "销量", "个"}
)

CALIBER_TABLE_COLUMNS: Final[tuple[str, ...]] = (
    "confirmation_id",
    "tenant_id",
    "report_ref",
    "factor_set_group",
    "three_answers",
    "known_at_strategy",
    "business_known_approval_ref",
    "coverage_sample_n",
    "confirmation_ref",
    "outlier_handling",
    "status",
    "as_of",
    "known_at",
    "occurred_at",
    "business_known_at",
)


@dataclass(frozen=True)
class ThreeAnswers:
    """客户三问：数量/金额、门店/经销商、实测/估算。"""

    quantity_or_amount: str
    terminal_or_distributor: str
    actual_or_estimated: str

    @classmethod
    def from_mapping(cls, values: Mapping[str, object]) -> ThreeAnswers:
        quantity = str(values.get("quantity_or_amount", ""))
        terminal = str(values.get("terminal_or_distributor", ""))
        actual = str(values.get("actual_or_estimated", ""))
        if quantity not in (QTY, AMOUNT) or terminal not in (STORE, DISTRIBUTOR) \
                or actual not in (ACTUAL, ESTIMATED):
            raise PipelineError(
                PIPE_CALIBER_CONFLICT,
                "三问答案非法：只允许 数量/金额、门店/经销商、实测/估算",
            )
        return cls(quantity, terminal, actual)

    def as_dict(self) -> dict[str, str]:
        return {
            "quantity_or_amount": self.quantity_or_amount,
            "terminal_or_distributor": self.terminal_or_distributor,
            "actual_or_estimated": self.actual_or_estimated,
        }


@dataclass(frozen=True)
class CaliberConfirmation:
    """口径确认单：落表行 + 差异提示 + 群确认摘要；``feature_id`` 恒为空。"""

    confirmation_id: str
    tenant_id: str
    report_ref: str
    factor_set_group: str
    three_answers: ThreeAnswers
    known_at_strategy: str
    business_known_approval_ref: str | None
    coverage_sample_n: int
    confirmation_ref: str
    outlier_handling: dict[str, object]
    status: str
    as_of: datetime
    known_at: datetime
    occurred_at: datetime
    business_known_at: datetime | None = None
    differences: tuple[dict[str, str], ...] = ()
    group_confirm_count: int = 0
    outlier_count: int = 0
    feature_id: str | None = field(default=None)

    def as_row(self) -> dict[str, object]:
        """逐列映射到 ``pipeline_caliber_confirmation``（不写 feature_id）。"""
        return {
            "confirmation_id": self.confirmation_id,
            "tenant_id": self.tenant_id,
            "report_ref": self.report_ref,
            "factor_set_group": self.factor_set_group,
            "three_answers": self.three_answers.as_dict(),
            "known_at_strategy": self.known_at_strategy,
            "business_known_approval_ref": self.business_known_approval_ref,
            "coverage_sample_n": self.coverage_sample_n,
            "confirmation_ref": self.confirmation_ref,
            "outlier_handling": self.outlier_handling,
            "status": self.status,
            "as_of": self.as_of,
            "known_at": self.known_at,
            "occurred_at": self.occurred_at,
            "business_known_at": self.business_known_at,
        }

    def as_dict(self) -> dict[str, object]:
        result: dict[str, object] = dict(self.as_row())
        result["differences"] = [dict(item) for item in self.differences]
        result["group_confirm_count"] = self.group_confirm_count
        result["outlier_count"] = self.outlier_count
        result["feature_id"] = self.feature_id
        return result


_CONFIRM_STORE: dict[tuple[str, str], CaliberConfirmation] = {}
_IDEMPOTENCY_STORE: dict[tuple[str, str], CaliberConfirmation] = {}


def save_confirmation(confirm: CaliberConfirmation) -> None:
    """写入口径确认台账（行内容与落表列逐列一致）。"""
    key = (confirm.tenant_id, confirm.confirmation_id)
    _CONFIRM_STORE[key] = confirm
    idempotency = idempotency_key(
        "pipeline_caliber_confirm",
        tenant_id=confirm.tenant_id,
        fields={
            "report_ref": confirm.report_ref,
            "factor_set_group": confirm.factor_set_group,
            "answers": confirm.three_answers.as_dict(),
            "strategy": confirm.known_at_strategy,
            "as_of": confirm.as_of.isoformat(),
            "confirmation_ref": confirm.confirmation_ref,
        },
    )
    _IDEMPOTENCY_STORE[(confirm.tenant_id, idempotency)] = confirm


def get_confirmation(*, tenant_id: str, confirmation_id: str) -> CaliberConfirmation | None:
    return _CONFIRM_STORE.get((tenant_id, confirmation_id))


def caliber_confirmation_insert_sql(confirm: CaliberConfirmation) -> str:
    """按表列顺序生成 ``pipeline_caliber_confirmation`` 的 INSERT（真库验落行用）。"""
    row = confirm.as_row()
    columns = ", ".join(CALIBER_TABLE_COLUMNS)
    placeholders = ", ".join(
        sql_literal(row[column]) if column not in ("three_answers", "outlier_handling")
        else _jsonb_literal(row[column])
        for column in CALIBER_TABLE_COLUMNS
    )
    return (
        f"INSERT INTO public.pipeline_caliber_confirmation ({columns}) "
        f"VALUES ({placeholders});"
    )


def _jsonb_literal(value: object) -> str:
    import json

    return "'" + json.dumps(value, ensure_ascii=False, separators=(",", ":")).replace(
        "'", "''"
    ) + "'::jsonb"


def detect_conflicts(answers: ThreeAnswers, report: ProbeReport) -> tuple[dict[str, str], ...]:
    """三问答案与探查单位 / 粒度冲突 → 差异列表（非空即阻断）。"""
    differences: list[dict[str, str]] = []
    unit = report.unit_inferred or ""
    if answers.quantity_or_amount == AMOUNT and unit in _QUANTITY_UNITS:
        differences.append(
            {
                "field": "quantity_or_amount",
                "probe": unit,
                "answer": answers.quantity_or_amount,
                "reason": "探查单位指向数量，答案却选金额",
            }
        )
    if answers.quantity_or_amount == QTY and unit in _AMOUNT_UNITS:
        differences.append(
            {
                "field": "quantity_or_amount",
                "probe": unit,
                "answer": answers.quantity_or_amount,
                "reason": "探查单位指向金额，答案却选数量",
            }
        )
    if answers.actual_or_estimated == ACTUAL and "估算" in unit:
        differences.append(
            {
                "field": "actual_or_estimated",
                "probe": unit,
                "answer": answers.actual_or_estimated,
                "reason": "探查单位含估算标记，答案却选实测",
            }
        )
    if answers.actual_or_estimated == ESTIMATED and "实测" in unit:
        differences.append(
            {
                "field": "actual_or_estimated",
                "probe": unit,
                "answer": answers.actual_or_estimated,
                "reason": "探查单位含实测标记，答案却选估算",
            }
        )
    prefill = report.prefill.get("quantity_or_amount")
    if isinstance(prefill, str) and prefill != answers.quantity_or_amount and not differences:
        differences.append(
            {
                "field": "quantity_or_amount",
                "probe": prefill,
                "answer": answers.quantity_or_amount,
                "reason": "与探查预填建议不一致",
            }
        )
    return tuple(differences)


def resolve_known_at_strategy(
    report: ProbeReport,
    requested: str | None,
    approval_ref: str | None,
) -> str:
    """系统按探查结果定策略；客户不可自由填，不代填审批引用。"""
    if requested == _STRATEGY_INGEST_AT:
        raise PipelineError(
            KNOWN_AT_STRATEGY_INVALID, "ingest_at 不作知识边界，物理拒绝"
        )
    if requested is not None and requested not in _ALLOWED_STRATEGIES:
        raise PipelineError(KNOWN_AT_STRATEGY_INVALID, f"非法策略 {requested!r}")
    derived = (
        STRATEGY_EVENT_TIME
        if report.known_at_basis == KNOWN_AT_BASIS_EVENT
        else STRATEGY_FIRST_INGEST
    )
    if requested in (STRATEGY_EVENT_TIME, STRATEGY_FIRST_INGEST) and requested != derived:
        raise PipelineError(
            KNOWN_AT_STRATEGY_INVALID,
            f"known_at_strategy 由探查结果确定为 {derived}，不接受客户自由指定",
        )
    strategy = requested or derived
    if strategy == STRATEGY_BUSINESS_DECLARED and not (approval_ref or "").strip():
        raise PipelineError(
            KNOWN_AT_APPROVAL_MISSING, "business_declared 必带非空 business_known_approval_ref"
        )
    return strategy


def _draft(
    *,
    tenant_id: str,
    report: ProbeReport,
    answers: ThreeAnswers,
    strategy: str,
    approval_ref: str | None,
    sample_n: int,
    as_of: datetime,
    differences: tuple[dict[str, str], ...],
) -> CaliberConfirmation:
    """未满足门槛：停在草稿态，零 confirmation_ref 落表、零 feature_id。"""
    return CaliberConfirmation(
        confirmation_id=str(uuid.uuid4()),
        tenant_id=tenant_id,
        report_ref=report.report_id,
        factor_set_group="",
        three_answers=answers,
        known_at_strategy=strategy,
        business_known_approval_ref=approval_ref,
        coverage_sample_n=sample_n,
        confirmation_ref="",
        outlier_handling={},
        status=STATUS_DRAFT,
        as_of=as_of,
        known_at=report.known_at,
        occurred_at=report.occurred_at,
        business_known_at=report.business_known_at,
        differences=differences,
    )


def confirm_caliber(
    *,
    tenant_id: str,
    report_ref: str,
    group_ref: str,
    three_answers: Mapping[str, object],
    as_of: datetime,
    coverage_sample_n: int,
    confirmation_ref: str,
    factor_set_group: str | None = None,
    known_at_strategy: str | None = None,
    business_known_approval_ref: str | None = None,
    outlier_refs: Sequence[str] = (),
    sku_count: int = 0,
) -> CaliberConfirmation:
    """客户第 1 次点击：三问 + 硬约束 + 按群确认；任何冲突不前进。"""
    if not tenant_id:
        raise PipelineError(LEAK_GUARD_VIOLATION, "tenant_id 由网关注入，不得为空")
    try:
        require_aware(as_of, field="as_of")
    except ValueError as exc:
        raise PipelineError(LEAK_GUARD_VIOLATION, "as_of 必须是 aware datetime") from exc

    report = get_report(tenant_id=tenant_id, report_id=report_ref)
    if report is None or report.probe_verdict != VERDICT_PASS:
        raise PipelineError(
            PIPE_PROBE_INSUFFICIENT, "探查报告缺失或证据不足，不进口径确认"
        )
    answers = ThreeAnswers.from_mapping(three_answers)
    differences = detect_conflicts(answers, report)
    if differences:
        raise PipelineError(PIPE_CALIBER_CONFLICT, "三问答案与探查冲突，已阻断")

    strategy = resolve_known_at_strategy(report, known_at_strategy, business_known_approval_ref)

    idem_key = idempotency_key(
        "pipeline_caliber_confirm",
        tenant_id=tenant_id,
        fields={
            "report_ref": report_ref,
            "factor_set_group": factor_set_group or group_ref,
            "answers": answers.as_dict(),
            "strategy": strategy,
            "as_of": as_of.isoformat(),
            "confirmation_ref": confirmation_ref,
        },
    )
    existing = _IDEMPOTENCY_STORE.get((tenant_id, idem_key))
    if existing is not None:
        return existing

    if coverage_sample_n < MIN_SAMPLE_N or not (confirmation_ref or "").strip():
        return _draft(
            tenant_id=tenant_id,
            report=report,
            answers=answers,
            strategy=strategy,
            approval_ref=business_known_approval_ref,
            sample_n=coverage_sample_n,
            as_of=as_of,
            differences=differences,
        )

    # 客户三问 + 一硬约束全部通过，才允许从「探查」跃迁到「口径确认」。
    PIPELINE_EXECUTION.assert_transition(STAGE_PROBE, STAGE_CALIBER)

    outliers = tuple(dict.fromkeys(item for item in outlier_refs if item.strip()))
    outlier_handling: dict[str, object] = {
        "group_ref": group_ref,
        "review_state": REVIEW_INHERITED,
        "inherited_sku_count": max(sku_count - len(outliers), 0),
        "outliers": [
            {
                "sku_ref": item,
                "review_state": REVIEW_OUTLIER,
                "confirmation_ref": new_confirmation_ref(),
                "next_state": REVIEW_CONFIRMED,
            }
            for item in outliers
        ],
        "note": "按群确认一次，群内继承；异类单独确认引用，不逐 SKU 确认",
    }
    confirm = CaliberConfirmation(
        confirmation_id=str(uuid.uuid4()),
        tenant_id=tenant_id,
        report_ref=report_ref,
        factor_set_group=factor_set_group or group_ref,
        three_answers=answers,
        known_at_strategy=strategy,
        business_known_approval_ref=business_known_approval_ref,
        coverage_sample_n=coverage_sample_n,
        confirmation_ref=confirmation_ref,
        outlier_handling=outlier_handling,
        status=STATUS_CONFIRMED,
        as_of=as_of,
        known_at=report.known_at,
        occurred_at=report.occurred_at,
        business_known_at=report.business_known_at,
        differences=differences,
        group_confirm_count=1,
        outlier_count=len(outliers),
        feature_id=None,
    )
    save_confirmation(confirm)
    return confirm


__all__ = [
    "QTY",
    "AMOUNT",
    "STORE",
    "DISTRIBUTOR",
    "ACTUAL",
    "ESTIMATED",
    "STRATEGY_EVENT_TIME",
    "STRATEGY_FIRST_INGEST",
    "STRATEGY_BUSINESS_DECLARED",
    "STATUS_DRAFT",
    "STATUS_PENDING",
    "STATUS_CONFIRMED",
    "MIN_SAMPLE_N",
    "CALIBER_TABLE_COLUMNS",
    "ThreeAnswers",
    "CaliberConfirmation",
    "save_confirmation",
    "get_confirmation",
    "caliber_confirmation_insert_sql",
    "detect_conflicts",
    "resolve_known_at_strategy",
    "confirm_caliber",
]
