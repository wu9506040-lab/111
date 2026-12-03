"""M2 因子域证据门禁：复用 T04 唯一权威定义，不自造等级或错误码。

权威源：施工图纸 §8.6.2 / 决策 71（人工假设不进预测输入）、§6.11（三档单向升级）、
架构与编码约定 §3.5（证据等级一套定义、三处复用）。

本模块只做两件事：
1. 把 guards.evidence 的 EvidenceError 桥接为 contracts.requests.ContractViolation，
   使 T05 的 violation_codes() 能把权威错误码写进 422 响应体；
2. 提供"能否进预测输入"的单一判定，供特征集组装与群模板继承共用。
"""

from __future__ import annotations

from backend.app.core.contracts.requests import ContractViolation
from backend.app.core.guards.evidence import (
    EVIDENCE_CATEGORY_DEFAULT,
    EVIDENCE_HYPOTHESIS,
    EVIDENCE_REAL,
    VALID_GRADES,
    EvidenceError,
    validate_evidence_grade,
    validate_grade_transition,
)

__all__ = [
    "GRADE_ORDER",
    "STATUS_DISABLED",
    "STATUS_ENABLED",
    "STATUS_PENDING",
    "STATUS_REJECTED",
    "EVIDENCE_CATEGORY_DEFAULT",
    "EVIDENCE_HYPOTHESIS",
    "EVIDENCE_REAL",
    "VALID_GRADES",
    "enforce_evidence",
    "enforce_grade_transition",
    "is_prediction_eligible",
    "minimum_grade",
]

STATUS_ENABLED = "启用"
STATUS_PENDING = "待确认"
STATUS_DISABLED = "停用"
STATUS_REJECTED = "驳回"

# 由权威常量派生的唯一顺序表；群模板取成员最低档时复用，不新造等级字面量。
GRADE_ORDER: tuple[str, ...] = (
    EVIDENCE_HYPOTHESIS,
    EVIDENCE_CATEGORY_DEFAULT,
    EVIDENCE_REAL,
)


def enforce_evidence(grade: str, evidence_ref: str | None) -> None:
    """实证必带引用、人工假设禁带引用；权威判定来自 guards.evidence。"""
    try:
        validate_evidence_grade(grade, evidence_ref)
    except EvidenceError as exc:
        raise ContractViolation(exc.code, exc.message) from exc


def enforce_grade_transition(old: str, new: str) -> None:
    """只允许 人工假设 → 品类默认 → 实证 逐级单向；越级/降级一律拒绝。"""
    try:
        validate_grade_transition(old, new)
    except EvidenceError as exc:
        raise ContractViolation(exc.code, exc.message) from exc


def is_prediction_eligible(*, evidence_grade: str, status: str) -> bool:
    """决策 71：人工假设级或非启用因子不得进入预测输入。"""
    return evidence_grade in VALID_GRADES and evidence_grade != EVIDENCE_HYPOTHESIS \
        and status == STATUS_ENABLED


def minimum_grade(grades: tuple[str, ...] | list[str]) -> str:
    """群模板证据等级取成员最低档，继承不升档（§8.14.2 / 决策 75）。"""
    if not grades:
        raise ContractViolation("EMPTY_FACTOR_MEMBERS", "群模板因子成员不得为空")
    result = grades[0]
    for grade in grades[1:]:
        if grade not in GRADE_ORDER:
            raise ContractViolation(
                "EVIDENCE_REF_MISSING", f"未知证据等级 {grade!r}，拒绝参与最低档计算"
            )
        if GRADE_ORDER.index(grade) < GRADE_ORDER.index(result):
            result = grade
    return result
