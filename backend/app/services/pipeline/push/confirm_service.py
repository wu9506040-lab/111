"""S-PIPE-T06 / A23 + A24 + A30：客户第 2 次点击（推送确认）。

权威源：8步流水线-设计.md §2 接口 10、SDD规格-8步流水线.md A23/A24/A30、
需求评估-8步流水线-产品视角.md §1.3 责任边界 / §4.2 第 7 步最小可用设计。

纪律：
- 默认值恒为「暂不启用」，逐条确认，无批量同意入参（批量字段物理拒绝）；
- 只问业务语义：真实需求驱动 vs 人为压货 / 一次性活动；不请客户为统计结论背书；
- 同意与暂不启用都留痕，含理由码与 ``confirmation_ref``；同意前零预测影响；
- A30：同意前三项前置验证（入场券 12 项 / 12 原点回测 / 三道稳健性）必须齐全，
  责任边界随记录返回；
- 所有输入证据来自服务端 ``PushCard``，客户不能自带四态结论来确认。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from backend.app.core.temporal.knowledge_time import require_aware
from backend.app.services.pipeline.push.push_card import (
    BUSINESS_SEMANTIC_QUESTION,
    RESPONSIBILITY_BOUNDARY,
    Prerequisites,
    PushCard,
)
from backend.app.services.pipeline.shared.errors import (
    PIPE_GATE_NOT_PASSED,
    PIPE_KNOWN_AT_ASSERT,
    PipelineError,
)
from backend.app.services.pipeline.shared.refs import new_confirmation_ref
from backend.app.services.pipeline.shared.state_machine import (
    FACTOR_LIFECYCLE,
    LIFE_AGREED,
    can_enter_prediction,
)

DECISION_AGREE: Final = "同意"
DECISION_HOLD: Final = "暂不启用"
DEFAULT_DECISION: Final = DECISION_HOLD
DECISIONS: Final[frozenset[str]] = frozenset({DECISION_AGREE, DECISION_HOLD})
REASON_AGREE: Final = "BUSINESS_SEMANTIC_CONFIRMED"

# 批量同意字段封闭集合：出现任一字段即物理拒绝，无「全部同意」第二条路径。
BATCH_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "all_agree",
        "agree_all",
        "batch_agree",
        "confirm_all",
        "bulk",
        "decisions",
        "items",
        "全部同意",
        "批量同意",
        "同意全部",
    }
)

_CONFIRMATIONS: list[dict[str, object]] = []


@dataclass(frozen=True)
class ConfirmationRecord:
    """一次逐条确认的 append-only 留痕；只记引用与码，不记业务数值。"""

    tenant_id: str
    feature_id: str
    version: str
    decision: Literal["同意", "暂不启用"]
    business_semantic_ref: str
    reason_code: str
    confirmation_ref: str
    from_state: str
    state: str
    as_of: datetime
    evidence_grade: str
    prediction_eligible: bool
    prerequisites: Prerequisites
    responsibility_boundary: str
    business_semantic_question: str

    def as_dict(self) -> dict[str, object]:
        return {
            "tenant_id": self.tenant_id,
            "feature_id": self.feature_id,
            "version": self.version,
            "decision": self.decision,
            "business_semantic_ref": self.business_semantic_ref,
            "reason_code": self.reason_code,
            "confirmation_ref": self.confirmation_ref,
            "from_state": self.from_state,
            "state": self.state,
            "as_of": self.as_of.isoformat(),
            "evidence_grade": self.evidence_grade,
            "prediction_eligible": self.prediction_eligible,
            "prerequisites": self.prerequisites.as_dict(),
            "responsibility_boundary": self.responsibility_boundary,
            "business_semantic_question": self.business_semantic_question,
        }


def assert_no_batch_field(payload: Mapping[str, object]) -> None:
    """批量同意字段物理拒绝：无批量入口、无默认同意。"""
    injected = sorted(BATCH_FIELDS.intersection(payload))
    if injected:
        raise PipelineError(
            PIPE_GATE_NOT_PASSED,
            f"逐条确认，不提供批量同意：禁止字段 {', '.join(injected)}",
        )


def default_decision() -> str:
    """默认值工厂：恒为「暂不启用」，不随上下文变化。"""
    return DEFAULT_DECISION


def record_confirmation(
    card: PushCard,
    *,
    decision: str,
    business_semantic_ref: str,
    reason_code: str,
    as_of: datetime,
    prerequisites: Prerequisites,
    confirmation_ref: str | None = None,
) -> ConfirmationRecord:
    """客户第 2 次点击：逐条决策 + 业务语义引用 + 理由码 + 确认引用留痕。"""
    assert_no_batch_field({"decision": decision})
    if decision not in DECISIONS:
        raise PipelineError(
            PIPE_GATE_NOT_PASSED,
            f"非法决策 {decision!r}：只允许 同意 / 暂不启用，默认 {DEFAULT_DECISION}",
        )
    if decision == DECISION_AGREE and not prerequisites.all_met():
        raise PipelineError(
            PIPE_GATE_NOT_PASSED,
            "A30：同意前必须完成入场券 12 项、12 原点回测、三道稳健性三项前置验证",
        )
    if decision == DECISION_AGREE and not card.can_directly_agree:
        raise PipelineError(
            PIPE_GATE_NOT_PASSED,
            "人工假设 / 模拟因子标「不建议启用」，默认不可直接同意",
        )
    if not business_semantic_ref.strip():
        raise PipelineError(
            PIPE_GATE_NOT_PASSED, "business_semantic_ref 必填：请补业务语义判断，不代客户填"
        )
    if not reason_code.strip():
        raise PipelineError(
            PIPE_GATE_NOT_PASSED, "reason_code 必填：同意与暂不启用都要留理由码"
        )

    try:
        checked_as_of = require_aware(as_of, field="as_of")
    except ValueError as exc:
        raise PipelineError(
            PIPE_KNOWN_AT_ASSERT, "as_of 必填且为 aware datetime，无默认值"
        ) from exc
    if checked_as_of < card.as_of:
        raise PipelineError(PIPE_KNOWN_AT_ASSERT, "确认时点早于推送评估时点，拒绝")

    from_state = card.lifecycle_state
    # 确认前 / 已同意态均不在预测输入内（can_enter_prediction 物理限定）。
    if decision == DECISION_AGREE:
        state = FACTOR_LIFECYCLE.assert_transition(from_state, LIFE_AGREED)
        effective_reason = reason_code.strip() or REASON_AGREE
    else:
        state = from_state  # 暂不启用留在待确认 / 候选池，状态不跃迁
        effective_reason = reason_code.strip()

    ref = confirmation_ref.strip() if isinstance(confirmation_ref, str) else ""
    record = ConfirmationRecord(
        tenant_id=card.tenant_id,
        feature_id=card.feature_id,
        version=card.version,
        decision=decision,  # type: ignore[arg-type]
        business_semantic_ref=business_semantic_ref.strip(),
        reason_code=effective_reason,
        confirmation_ref=ref or new_confirmation_ref(),
        from_state=from_state,
        state=state,
        as_of=checked_as_of,
        evidence_grade=card.evidence_grade,
        prediction_eligible=can_enter_prediction(state),
        prerequisites=prerequisites,
        responsibility_boundary=RESPONSIBILITY_BOUNDARY,
        business_semantic_question=BUSINESS_SEMANTIC_QUESTION,
    )
    # 幂等：同租户 / 同因子版本 / 同业务语义引用 / 同确认引用只留一条。
    for row in _CONFIRMATIONS:
        if (
            row["confirmation_ref"] == record.confirmation_ref
            and row["tenant_id"] == record.tenant_id
            and row["feature_id"] == record.feature_id
            and row["version"] == record.version
        ):
            existing = row["_record"]
            return existing if isinstance(existing, ConfirmationRecord) else record
    _CONFIRMATIONS.append({**record.as_dict(), "_record": record})
    return record


def get_confirmations(tenant_id: str | None = None) -> tuple[dict[str, object], ...]:
    """逐条确认留痕只读快照（append-only）。"""
    return tuple(
        {key: value for key, value in row.items() if not key.startswith("_")}
        for row in _CONFIRMATIONS
        if tenant_id is None or row["tenant_id"] == tenant_id
    )


def get_last_confirmation(
    tenant_id: str, feature_id: str, version: str
) -> ConfirmationRecord | None:
    """查某因子版本的最后一次逐条确认（生效前置：必须是「同意」）。"""
    for row in reversed(_CONFIRMATIONS):
        if (
            row["tenant_id"] == tenant_id
            and row["feature_id"] == feature_id
            and row["version"] == version
        ):
            record = row["_record"]
            return record if isinstance(record, ConfirmationRecord) else None
    return None


def clear_confirmations() -> None:
    """仅供测试隔离；生产代码不得调用（确认留痕只追加）。"""
    _CONFIRMATIONS.clear()


__all__ = [
    "DECISION_AGREE",
    "DECISION_HOLD",
    "DEFAULT_DECISION",
    "DECISIONS",
    "REASON_AGREE",
    "BATCH_FIELDS",
    "Prerequisites",
    "ConfirmationRecord",
    "assert_no_batch_field",
    "default_decision",
    "record_confirmation",
    "get_confirmations",
    "get_last_confirmation",
    "clear_confirmations",
]
