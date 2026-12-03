"""SDD-T04-SPEC-W6 / SDD-T04-VERIFY-05/06：证据等级唯一权威实现（一张表三处复用）。

权威源：施工图纸 §6.11.1（三档定义与统一校验）、§11.8.2（R11 展示门禁）、
§11.1.2（错误码唯一表）；架构与编码约定 §3.5（人工假设不进数值结论）。

本模块是三档枚举与校验逻辑的单一落点：方案评估 R11、因子池、AI 审核、
本任务解释区均映射到这里，不新造同义标签、不自造等价错误码。
错误码常量逐字取自 §11.1.2；`模拟` 是字段来源标记（不是可信强度档位），
单列并禁止进入数值结论。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

EvidenceGrade = Literal["实证", "品类默认", "人工假设"]
ExplanationEvidenceLevel = Literal["恒等式", "模型归因", "观察性", "反事实", "证据不足"]
RenderMode = Literal["full", "ab_guidance"]

EVIDENCE_REAL: EvidenceGrade = "实证"
EVIDENCE_CATEGORY_DEFAULT: EvidenceGrade = "品类默认"
EVIDENCE_HYPOTHESIS: EvidenceGrade = "人工假设"
EVIDENCE_SIMULATED = "模拟"

VALID_GRADES: frozenset[str] = frozenset(
    {EVIDENCE_REAL, EVIDENCE_CATEGORY_DEFAULT, EVIDENCE_HYPOTHESIS}
)
VALID_EXPLANATION_LEVELS: frozenset[str] = frozenset(
    {"恒等式", "模型归因", "观察性", "反事实", "证据不足"}
)

# §11.1.2 权威错误码（逐字引用，不自造）
EVIDENCE_REF_MISSING = "EVIDENCE_REF_MISSING"
HYPOTHESIS_REF_FORBIDDEN = "HYPOTHESIS_REF_FORBIDDEN"
ILLEGAL_GRADE_JUMP = "ILLEGAL_GRADE_JUMP"

# §11.8.2：方案评估关键参数；任一为人工假设 → render_mode=ab_guidance
CRITICAL_PARAMS: tuple[str, ...] = (
    "lift",
    "baseline_uplift",
    "carryover",
    "cannibalization",
)

_GRADE_ORDER: dict[str, int] = {
    EVIDENCE_HYPOTHESIS: 0,
    EVIDENCE_CATEGORY_DEFAULT: 1,
    EVIDENCE_REAL: 2,
}


class EvidenceError(ValueError):
    """携带 §11.1.2 权威错误码的证据等级拒绝异常。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def __repr__(self) -> str:
        """便于测试与日志定位的可读表示。"""
        return f"EvidenceError(code={self.code!r}, message={self.message!r})"


def validate_evidence_grade(
    grade: str, evidence_ref: str | Mapping[str, object] | None
) -> None:
    """三处共用同一段校验：实证必带引用，人工假设禁止带引用。

    `evidence_ref` 为空字符串、空映射与 None 等价（缺引用）。
    等级不在三档枚举内一律拒绝，不回落到默认值。
    """
    if grade not in VALID_GRADES:
        raise EvidenceError(
            HYPOTHESIS_REF_FORBIDDEN,
            f"未知证据等级 {grade!r}，只允许 {sorted(VALID_GRADES)}",
        )
    has_ref = evidence_ref is not None and evidence_ref != "" and evidence_ref != {}
    if grade == EVIDENCE_REAL and not has_ref:
        raise EvidenceError(
            EVIDENCE_REF_MISSING,
            'evidence_grade="实证" 必须带 evidence_ref（实验 ID + 对照组样本量 + 时间窗）',
        )
    if grade == EVIDENCE_HYPOTHESIS and has_ref:
        raise EvidenceError(
            HYPOTHESIS_REF_FORBIDDEN,
            'evidence_grade="人工假设" 禁止填实证引用（§6.11.1）',
        )


def validate_grade_transition(old: str, new: str) -> None:
    """单向升级：人工假设 → 品类默认 → 实证；实证不可降级、不可跨级跳升。"""
    if old not in _GRADE_ORDER or new not in _GRADE_ORDER:
        raise EvidenceError(
            ILLEGAL_GRADE_JUMP, f"证据等级非法取值：{old!r} → {new!r}"
        )
    if _GRADE_ORDER[new] - _GRADE_ORDER[old] not in (0, 1):
        raise EvidenceError(
            ILLEGAL_GRADE_JUMP,
            f"证据等级只能单向逐级升级：{old!r} → {new!r} 被拒（§6.11.1）",
        )


def render_mode_for_params(param_grades: Mapping[str, str]) -> RenderMode:
    """R11：任一关键参数为人工假设 → ab_guidance；否则 full。"""
    for name in CRITICAL_PARAMS:
        grade = param_grades.get(name)
        if grade is not None and grade not in VALID_GRADES:
            raise EvidenceError(
                HYPOTHESIS_REF_FORBIDDEN, f"参数 {name} 的证据等级 {grade!r} 非法"
            )
        if grade == EVIDENCE_HYPOTHESIS:
            return "ab_guidance"
    return "full"


def validate_explanation_level(level: str) -> None:
    """四层解释的证据边界枚举；不允许域内新造同义标签。"""
    if level not in VALID_EXPLANATION_LEVELS:
        raise EvidenceError(
            HYPOTHESIS_REF_FORBIDDEN,
            f"解释证据等级 {level!r} 非法，只允许 {sorted(VALID_EXPLANATION_LEVELS)}",
        )


def simulated_tag() -> str:
    """演示数据价格 / 成本 / 渠道 / 双时间的统一来源标记。"""
    return EVIDENCE_SIMULATED


__all__ = [
    "CRITICAL_PARAMS",
    "EVIDENCE_CATEGORY_DEFAULT",
    "EVIDENCE_HYPOTHESIS",
    "EVIDENCE_REAL",
    "EVIDENCE_REF_MISSING",
    "EVIDENCE_SIMULATED",
    "HYPOTHESIS_REF_FORBIDDEN",
    "ILLEGAL_GRADE_JUMP",
    "VALID_EXPLANATION_LEVELS",
    "VALID_GRADES",
    "EvidenceError",
    "ExplanationEvidenceLevel",
    "RenderMode",
    "render_mode_for_params",
    "simulated_tag",
    "validate_explanation_level",
    "validate_evidence_grade",
    "validate_grade_transition",
]
