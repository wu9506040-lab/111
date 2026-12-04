"""五要素假设标注、来源引用与措辞门禁纯函数（R1-T02 / R2 共用）。

权威源：《促销与新品-技术方案.md》§2.1（PromoAssumption / AssumptionRef 字段、
`references` 只存引用与证据标注）、《促销与新品-任务拆解.md》§R1-T02、
《促销与新品-增量PRD.md》§2.5 判据 #5/#6。

边界：
- 证据等级不新增第四档：客户录入→人工假设，历史可溯源→实证，演示数据→模拟
  （`模拟` 是独立水印标记，不进三档枚举）。三档常量只读引用 core/guards/evidence.py。
- `references` 只存引用与证据标注，不存任何业务数值，逐条可展开（`as_dict()`）。
- 措辞门禁是纯函数，不依赖请求上下文，后端构建结果与前端展示共用同一组规则。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from backend.app.core.guards.evidence import (
    EVIDENCE_HYPOTHESIS,
    EVIDENCE_REAL,
    EVIDENCE_SIMULATED,
)

# 来源三态 → 证据等级/水印（不新增第四档）
ORIGIN_CUSTOMER: Final = "客户录入"
ORIGIN_HISTORY: Final = "历史可溯源"
ORIGIN_DEMO: Final = "演示数据"

ORIGIN_TO_GRADE: Final[dict[str, str]] = {
    ORIGIN_CUSTOMER: EVIDENCE_HYPOTHESIS,
    ORIGIN_HISTORY: EVIDENCE_REAL,
    ORIGIN_DEMO: EVIDENCE_SIMULATED,
}

# 促销证据三态（模拟为独立水印，不是第四档可信强度）
PROMO_EVIDENCE_GRADES: Final[frozenset[str]] = frozenset(
    {EVIDENCE_REAL, EVIDENCE_HYPOTHESIS, EVIDENCE_SIMULATED}
)

FIVE_ELEMENTS: Final[tuple[str, ...]] = (
    "discount",
    "activity_weeks",
    "activity_type",
    "evidence_grade",
    "source_ref",
)

# 固定声明与通用文案均不得命中措辞门禁。
DISCLAIMER: Final = "这是情景假设下的点差，不是统计区间，也不是因果结论"

# 拦截 P10/P50/P90 与把握/置信/概率类措辞；忽略大小写，容忍 P 与数字间空格。
_BANNED_RE: Final[re.Pattern[str]] = re.compile(
    r"P\s*10|P\s*50|P\s*90|置信|把握|概率", re.IGNORECASE
)
BANNED_WORDING: Final[tuple[str, ...]] = ("P10", "P50", "P90", "置信", "把握", "概率")


class AnnotationError(ValueError):
    """五要素缺失或证据等级非法。"""


class WordingGateError(ValueError):
    """文案命中统计区间/概率措辞，禁止对外展示。"""


def grade_for_origin(origin_type: str) -> str:
    """来源 → 证据等级；未知来源拒绝，不回落到默认档。"""
    if origin_type not in ORIGIN_TO_GRADE:
        raise AnnotationError(f"未知来源 {origin_type!r}，只允许 {sorted(ORIGIN_TO_GRADE)}")
    return ORIGIN_TO_GRADE[origin_type]


def validate_promo_grade(grade: str) -> None:
    """促销证据等级只允许实证/人工假设/模拟三态，不新增第四档。"""
    if grade not in PROMO_EVIDENCE_GRADES:
        raise AnnotationError(f"未知证据等级 {grade!r}，只允许 {sorted(PROMO_EVIDENCE_GRADES)}")


@dataclass(frozen=True)
class PromoAssumption:
    """单个受影响预测点的促销假设（五要素 + 来源分类）。

    `activity_weeks` 为相对期序（horizon），`activity_iso_weeks` 为 ISO 周双写，
    避免跨周次口径漂移；`source_ref` 是来源引用串，不是金额、不是实验实证引用。
    """

    discount: float
    activity_weeks: tuple[int, ...]
    activity_iso_weeks: tuple[str, ...]
    activity_type: str
    evidence_grade: str
    source_ref: str
    origin_type: str = ORIGIN_CUSTOMER


def require_five_elements(assumption: PromoAssumption) -> None:
    """缺任一要素即拒绝：折扣、活动周次、活动类型、证据等级、来源引用。"""
    missing: list[str] = []
    if not isinstance(assumption.discount, (int, float)) or not 0 < assumption.discount <= 1:
        missing.append("discount")
    if not assumption.activity_weeks:
        missing.append("activity_weeks")
    if not assumption.activity_type or not assumption.activity_type.strip():
        missing.append("activity_type")
    if not assumption.evidence_grade or not assumption.evidence_grade.strip():
        missing.append("evidence_grade")
    if not assumption.source_ref or not assumption.source_ref.strip():
        missing.append("source_ref")
    if missing:
        raise AnnotationError(f"促销假设五要素缺失：{', '.join(missing)}")
    validate_promo_grade(assumption.evidence_grade)
    expected = grade_for_origin(assumption.origin_type)
    if assumption.evidence_grade != expected:
        raise AnnotationError(
            f"来源 {assumption.origin_type!r} 对应 {expected!r}，"
            f"实际标注为 {assumption.evidence_grade!r}"
        )
    if len(assumption.activity_iso_weeks) != len(assumption.activity_weeks):
        raise AnnotationError("活动周次必须相对期序与 ISO 周双写，长度不一致")


@dataclass(frozen=True)
class AssumptionRef:
    """来源引用：只存引用与证据标注，逐条可展开，不含业务数值。"""

    ref_id: str
    origin_type: str
    evidence_grade: str
    note: str

    def as_dict(self) -> dict[str, object]:
        return {
            "ref_id": self.ref_id,
            "origin_type": self.origin_type,
            "evidence_grade": self.evidence_grade,
            "note": self.note,
        }


def build_references(assumptions: tuple[PromoAssumption, ...]) -> tuple[AssumptionRef, ...]:
    """每条假设生成一条可展开引用；只引用与标注，不复制折扣/销量等数值。"""
    return tuple(
        AssumptionRef(
            ref_id=f"promo-ref-{index + 1:02d}",
            origin_type=item.origin_type,
            evidence_grade=item.evidence_grade,
            note=(
                f"来源引用：{item.source_ref}；"
                f"证据等级：{item.evidence_grade}；来源分类：{item.origin_type}"
            ),
        )
        for index, item in enumerate(assumptions)
    )


def render_mode_for_assumptions(assumptions: tuple[PromoAssumption, ...]) -> str:
    """任一假设为人工假设或模拟水印 → ab_guidance；无假设时 fail-closed。"""
    if not assumptions:
        return "ab_guidance"
    if any(
        item.evidence_grade in (EVIDENCE_HYPOTHESIS, EVIDENCE_SIMULATED) for item in assumptions
    ):
        return "ab_guidance"
    return "full"


def find_banned_wording(text: str) -> tuple[str, ...]:
    """返回命中的违禁措辞（去重、保序）；空元组即通过。"""
    hits: list[str] = []
    for match in _BANNED_RE.finditer(text):
        token = re.sub(r"\s+", "", match.group(0))
        token = token.upper() if token[:1] in ("P", "p") else token
        if token not in hits:
            hits.append(token)
    return tuple(hits)


def is_allowed_wording(text: str) -> bool:
    """措辞门禁布尔判定（纯函数，前端可复用同一组规则）。"""
    return not find_banned_wording(text)


def assert_allowed_wording(text: str, field: str = "text") -> None:
    """命中即抛错，禁止进入对外响应。"""
    hits = find_banned_wording(text)
    if hits:
        raise WordingGateError(f"{field} 命中统计区间/概率措辞：{', '.join(hits)}")


def wording_gate_rules() -> dict[str, object]:
    """给前端复用的门禁规则（纯数据，可 JSON 序列化）。"""
    return {
        "banned_patterns": list(BANNED_WORDING),
        "regex": _BANNED_RE.pattern,
        "case_insensitive": True,
    }


__all__ = [
    "BANNED_WORDING",
    "DISCLAIMER",
    "FIVE_ELEMENTS",
    "ORIGIN_CUSTOMER",
    "ORIGIN_DEMO",
    "ORIGIN_HISTORY",
    "ORIGIN_TO_GRADE",
    "PROMO_EVIDENCE_GRADES",
    "AnnotationError",
    "AssumptionRef",
    "PromoAssumption",
    "WordingGateError",
    "assert_allowed_wording",
    "build_references",
    "find_banned_wording",
    "grade_for_origin",
    "is_allowed_wording",
    "render_mode_for_assumptions",
    "require_five_elements",
    "validate_promo_grade",
    "wording_gate_rules",
]
