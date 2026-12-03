"""SDD-M2-AI-SPEC-§10.6：驳回理由回流、指纹去重、降权与非数据源约束（纯函数）。

权威源：施工图纸 §10.6.1–10.6.4（回流链路/写入/上下文注入/闭环验证）、
§10.11 #14/#15、T10–T12。反馈只提供文本理由，不进入任何数值字段与 evidence_refs。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

from backend.app.core.ai.red_lines import (
    IDEMPOTENT_HIT,
    PAYLOAD_SCHEMA_VIOLATION,
    AIError,
)
from backend.app.core.ai.review_state_machine import REJECT_REASON_CODES, State

MAX_CONTEXT_LIMIT: Final = 50
MAX_CONTEXT_WINDOW: Final = timedelta(days=90)
SCORE_DEGRADE_STEP: Final = 0.1


@dataclass(frozen=True)
class FeedbackRecord:
    """§10.3.4 ai_review_feedback 一行的内存镜像（append-only）。"""

    feedback_id: str
    tenant_id: str
    suggestion_id: str
    suggestion_type: str
    reject_reason_code: str
    reject_reason_text: str
    payload_digest: str
    source_refs: tuple[Mapping[str, object], ...]
    review_by: str
    created_at: datetime


def payload_digest(payload: Mapping[str, object], tenant_id: str) -> str:
    """sha256(规范化业务语义字段 + tenant_id)，与类型组成去重/降权键（§10.6.2）。"""
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(f"{tenant_id}|{canonical}".encode("utf-8")).hexdigest()


class FeedbackStore:
    """append-only 反馈仓；真实 DB 由 009 migration 的 ai_review_feedback 落地。"""

    def __init__(self) -> None:
        self._records: list[FeedbackRecord] = []

    def append(self, record: FeedbackRecord) -> None:
        """无 UPDATE / DELETE 接口：append-only 语义由结构保证。"""
        self._records.append(record)

    def all(self) -> tuple[FeedbackRecord, ...]:
        return tuple(self._records)

    def matching_digest(
        self, *, tenant_id: str, suggestion_type: str, digest: str
    ) -> tuple[FeedbackRecord, ...]:
        return tuple(
            record
            for record in self._records
            if record.tenant_id == tenant_id
            and record.suggestion_type == suggestion_type
            and record.payload_digest == digest
        )

    def context(
        self,
        *,
        tenant_id: str,
        suggestion_type: str,
        limit: int = MAX_CONTEXT_LIMIT,
        since: timedelta = MAX_CONTEXT_WINDOW,
        now: datetime | None = None,
    ) -> list[dict[str, str]]:
        """§10.6.3 prompt 注入：只返回纯文本负向样例，上限 50 条 / 90 天。"""
        if limit <= 0 or limit > MAX_CONTEXT_LIMIT:
            raise AIError(PAYLOAD_SCHEMA_VIOLATION, "limit 必须为 1..50")
        if since > MAX_CONTEXT_WINDOW:
            raise AIError(PAYLOAD_SCHEMA_VIOLATION, "since 不得超过 90 天")
        instant = now or datetime.now().astimezone()
        cutoff = instant - since
        selected = [
            record
            for record in reversed(self._records)
            if record.tenant_id == tenant_id
            and record.suggestion_type == suggestion_type
            and record.created_at >= cutoff
        ][:limit]
        examples = [
            {
                "reject_reason_code": record.reject_reason_code,
                "reason_text": record.reject_reason_text,
            }
            for record in selected
        ]
        assert_feedback_not_data_source(examples)
        return examples


def assert_feedback_not_data_source(context: Sequence[Mapping[str, object]]) -> None:
    """§10.6.4 / #15：反馈结果 100% 不进入数值字段与 evidence_refs。"""
    forbidden = {"evidence_ref", "evidence_refs", "confidence", "value", "score", "numeric"}
    for example in context:
        hit = sorted(forbidden.intersection(example))
        if hit:
            raise AIError(
                PAYLOAD_SCHEMA_VIOLATION,
                f"RAG 反馈非数据源：不得含 {', '.join(hit)}（§10.8.4）",
            )
        for value in example.values():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                raise AIError(PAYLOAD_SCHEMA_VIOLATION, "RAG 反馈不得含数值字面量")


def dedup_decision(
    *,
    digest: str,
    suggestion_type: str,
    tenant_id: str,
    store: FeedbackStore,
    states: Mapping[str, State | str],
) -> str:
    """指纹相同且原建议未撤销 → IDEMPOTENT_HIT；否则返回 OK（可生成）。"""
    for record in store.matching_digest(
        tenant_id=tenant_id, suggestion_type=suggestion_type, digest=digest
    ):
        if State(states.get(record.suggestion_id, State.REJECTED)) is not State.REVOKED:
            return IDEMPOTENT_HIT
    return "OK"


def downgrade_score(base_score: float, matched_count: int) -> float:
    """§10.6.3 语义相近降权固定档位；confidence 不因此改写为证据等级。"""
    if not 0.0 <= base_score <= 1.0:
        raise AIError(PAYLOAD_SCHEMA_VIOLATION, "base_score 须在 0..1")
    return max(0.0, min(1.0, base_score - SCORE_DEGRADE_STEP * matched_count))


def make_feedback_record(
    *,
    tenant_id: str,
    suggestion_id: str,
    suggestion_type: str,
    reject_reason_code: str,
    reject_reason_text: str,
    payload: Mapping[str, object],
    source_refs: Sequence[Mapping[str, object]],
    review_by: str,
    feedback_id: str,
    created_at: datetime,
) -> FeedbackRecord:
    """驳回事务内同步写反馈（§10.6.2），理由码先过七值校验。"""
    if reject_reason_code not in REJECT_REASON_CODES:
        raise AIError(PAYLOAD_SCHEMA_VIOLATION, "驳回理由码必须为七值枚举")
    return FeedbackRecord(
        feedback_id=feedback_id,
        tenant_id=tenant_id,
        suggestion_id=suggestion_id,
        suggestion_type=suggestion_type,
        reject_reason_code=reject_reason_code,
        reject_reason_text=reject_reason_text,
        payload_digest=payload_digest(payload, tenant_id),
        source_refs=tuple(source_refs),
        review_by=review_by,
        created_at=created_at,
    )


__all__ = [
    "MAX_CONTEXT_LIMIT",
    "MAX_CONTEXT_WINDOW",
    "SCORE_DEGRADE_STEP",
    "FeedbackRecord",
    "FeedbackStore",
    "assert_feedback_not_data_source",
    "dedup_decision",
    "downgrade_score",
    "make_feedback_record",
    "payload_digest",
]
