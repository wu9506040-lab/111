"""SDD-M2-AI-SPEC-§10.4：审核状态机 + 确认即契约（纯函数，无 SQL / 无 FastAPI）。

权威源：施工图纸 §10.4.1 状态枚举、§10.4.2 状态图、§10.4.3 合法/非法转移表、
§10.4.4 确认契约五必带、§10.4.6 撤销契约。构造测试 T3/T4/T9/T10 在此证伪。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Final, cast

from backend.app.core.ai.red_lines import (
    CONFLICT,
    CONFIRM_CONTRACT_INCOMPLETE,
    INVALID_TRANSITION,
    REJECT_REASON_REQUIRED,
    REVOKE_CONTRACT_INCOMPLETE,
    AIError,
)


class State(str, Enum):
    """§10.4.1 五态。"""

    PENDING = "PENDING"
    CONFIRMED = "CONFIRMED"
    MODIFIED_CONFIRMED = "MODIFIED_CONFIRMED"
    REJECTED = "REJECTED"
    REVOKED = "REVOKED"


class Action(str, Enum):
    """§10.3.3 action 枚举 / §10.4.2 触发动作。"""

    GENERATE = "GENERATE"
    CONFIRM = "CONFIRM"
    MODIFY_CONFIRM = "MODIFY_CONFIRM"
    REJECT = "REJECT"
    REVOKE = "REVOKE"


LEGAL_TRANSITIONS: Final[dict[tuple[State, Action], State]] = {
    (State.PENDING, Action.CONFIRM): State.CONFIRMED,
    (State.PENDING, Action.MODIFY_CONFIRM): State.MODIFIED_CONFIRMED,
    (State.PENDING, Action.REJECT): State.REJECTED,
    (State.CONFIRMED, Action.REVOKE): State.REVOKED,
    (State.MODIFIED_CONFIRMED, Action.REVOKE): State.REVOKED,
}

# §10.6.2 驳回理由码固定七值。
REJECT_REASON_CODES: Final[frozenset[str]] = frozenset(
    {
        "SOURCE_UNRELIABLE",
        "SEMANTIC_MISMATCH",
        "SUSPECT_POST_HOC",
        "GRAIN_MISMATCH",
        "INSUFFICIENT_EVIDENCE",
        "DUPLICATE",
        "OTHER",
    }
)


def action_for_confirm(amendments: Mapping[str, object] | None) -> Action:
    """amendments 非空走 MODIFY_CONFIRM，否则 CONFIRM。"""
    return Action.MODIFY_CONFIRM if amendments else Action.CONFIRM


def transition(current: State | str, action: Action | str) -> State:
    """§10.4.3 唯一状态转移判定；非法转移 INVALID_TRANSITION，重复确认 CONFLICT。"""
    state = State(current)
    act = Action(action)
    if act in {Action.CONFIRM, Action.MODIFY_CONFIRM} and state in {
        State.CONFIRMED,
        State.MODIFIED_CONFIRMED,
    }:
        raise AIError(CONFLICT, f"重复确认：当前 {state.value} 不可再次确认（T10）")
    target = LEGAL_TRANSITIONS.get((state, act))
    if target is None:
        raise AIError(
            INVALID_TRANSITION, f"非法转移 {state.value} --{act.value}--> ? （§10.4.3 / T9）"
        )
    return target


def assert_expected_state(current: State | str, expected: State | str = State.PENDING) -> None:
    """乐观锁：expected_state != 当前态即 CONFLICT（§10.4.3）。"""
    if State(current) != State(expected):
        raise AIError(
            CONFLICT,
            f"乐观锁不匹配：expected={State(expected).value}, "
            f"current={State(current).value}",
        )


@dataclass(frozen=True)
class ConfirmContract:
    """确认即契约五必带的规范化结果。"""

    review_by: str
    review_at: datetime
    review_reason: str
    review_evidence_ref: str
    business_ref: str
    business_table: str


def validate_confirm_contract(
    *,
    review_by: object,
    review_at: object,
    review_reason: object,
    review_evidence_ref: object,
    business_ref: object,
    business_table: object,
) -> ConfirmContract:
    """T3：五必带缺一即 CONFIRM_CONTRACT_INCOMPLETE（应用层 + DB CHECK 双层）。"""
    missing: list[str] = []
    if not isinstance(review_by, str) or not review_by.strip():
        missing.append("review_by")
    if not isinstance(review_at, datetime):
        missing.append("review_at")
    if not isinstance(review_reason, str) or len(review_reason.strip()) < 8:
        missing.append("review_reason(>=8字符)")
    if not isinstance(review_evidence_ref, str) or not review_evidence_ref.strip():
        missing.append("review_evidence_ref")
    if not isinstance(business_ref, str) or not business_ref.strip():
        missing.append("business_ref")
    if not isinstance(business_table, str) or not business_table.strip():
        missing.append("business_table")
    if missing:
        raise AIError(
            CONFIRM_CONTRACT_INCOMPLETE,
            f"确认契约缺字段：{', '.join(missing)}（§10.4.4 / T3）",
        )
    # missing 为空意味着下列窄化已由上面的 isinstance / strip 校验保证。
    return ConfirmContract(
        review_by=cast(str, review_by),
        review_at=cast(datetime, review_at),
        review_reason=cast(str, review_reason),
        review_evidence_ref=cast(str, review_evidence_ref),
        business_ref=cast(str, business_ref),
        business_table=cast(str, business_table),
    )


def validate_reject_contract(reason_code: object, reason_text: object) -> None:
    """T3/§10.6.2：驳回理由码 + 理由文本必填。"""
    if (
        reason_code not in REJECT_REASON_CODES
        or not isinstance(reason_text, str)
        or not reason_text.strip()
    ):
        raise AIError(
            REJECT_REASON_REQUIRED, "驳回须带七值理由码与非空理由文本（§10.6.2）"
        )


def validate_revoke_contract(reason: object) -> None:
    """§10.4.6：撤销理由必填。"""
    if not isinstance(reason, str) or not reason.strip():
        raise AIError(REVOKE_CONTRACT_INCOMPLETE, "撤销理由必填（§10.4.6）")


def build_state_event(
    *,
    suggestion_id: str,
    action: Action | str,
    from_state: State | str | None,
    actor: str,
    actor_role: str,
    reason: str | None = None,
    evidence_ref: str | None = None,
    business_ref: str | None = None,
    payload_before: Mapping[str, object] | None = None,
    payload_after: Mapping[str, object],
) -> dict[str, object]:
    """构造 append-only 轨迹行；先过状态机校验，保证 ck_ai_event_transition 不被绕过。"""
    act = Action(action)
    if from_state is None:
        if act is not Action.GENERATE:
            raise AIError(INVALID_TRANSITION, "只有 GENERATE 的 from_state 可为 None")
        old_value = None
        new = State.PENDING
    else:
        old = State(from_state)
        old_value = old.value
        new = transition(old, act)
    return {
        "suggestion_id": suggestion_id,
        "action": act.value,
        "from_state": old_value,
        "to_state": new.value,
        "actor": actor,
        "actor_role": actor_role,
        "reason": reason,
        "evidence_ref": evidence_ref,
        "business_ref": business_ref,
        "payload_before": dict(payload_before) if payload_before is not None else None,
        "payload_after": dict(payload_after),
    }


__all__ = [
    "Action",
    "ConfirmContract",
    "LEGAL_TRANSITIONS",
    "REJECT_REASON_CODES",
    "State",
    "action_for_confirm",
    "assert_expected_state",
    "build_state_event",
    "transition",
    "validate_confirm_contract",
    "validate_reject_contract",
    "validate_revoke_contract",
]
