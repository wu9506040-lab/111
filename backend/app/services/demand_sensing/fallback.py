"""R2-T03 无相似品诚实退回（促销与新品-技术方案 §2.2/§3.2；任务拆解 §R2-T03；
增量 PRD §3.2 #6、§3.3、§3.5 #3/#5）。

职责边界：
- 相似品集合为空或全部低于门槛时，退回仅自身短历史参考值，标注「无可借相似品」；
  不虚构来源、不编造借用区间，参考值原样取自真实模型，不在包装层加工或放大。
- 来源标记只有 `仅自身` / `借历史` 二值互斥，结构层校验杜绝第三种状态。
- C 档（历史不足 1 个月）仍拒绝出数（reference_point 恒为 None），提示
  「满 1 个月后可借相似品建基线」；三档判定只读 ForecastResult，不在此重算、不放开。
- 只依赖 R2-T01 的 SimilarityResult 与只读 ForecastResult；不改 core/、不改
  forecast_orchestrator.py / similarity.py / R2-T02 的任何文件；无 I/O、无副作用。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime

from backend.app.core.temporal.knowledge_time import require_aware
from backend.app.services.business_shared.annotation import (
    assert_allowed_wording,
    find_banned_wording,
)
from backend.app.services.demand_sensing.similarity import (
    NO_SIMILAR_SOURCE,
    ProductContext,
    SimilarityResult,
    ThresholdPolicy,
    find_similar_products,
)
from backend.app.services.forecast_orchestrator import (
    TIER_FORMAL,
    TIER_REFERENCE,
    TIER_REJECTED,
    ForecastOrchestrator,
    ForecastRequest,
    ForecastResult,
)

# 来源标记二值：与 convergence.py 的 SOURCE_MARK_OWN / SOURCE_MARK_BORROWED 同值，
# 本模块本地定义以保持 R2-T03 仅依赖 R2-T01（依赖图 D→F），不引入 R2-T02 依赖。
SOURCE_MARK_OWN = "仅自身"
SOURCE_MARK_BORROWED = "借历史"
ALLOWED_SOURCE_MARKS: tuple[str, ...] = (SOURCE_MARK_OWN, SOURCE_MARK_BORROWED)

# 用户可见标签：退回字样必须是「无可借相似品」原文。
C_TIER_HINT = "历史不足 1 个月，拒绝出数；满 1 个月后可借相似品建基线"
HAS_SIMILAR_NOTE = "存在过门槛相似品，借历史参考值由 R2-T02 产出，本模块不造数"
A_TIER_NOTE = "A 档正式区间不经借历史链路，本模块不改写正式区间"
FALLBACK_REASON = (
    "无可借相似品，诚实退回仅自身短历史参考值：不虚构来源、不编造借用区间、"
    "不加工也不放大真实模型算出的参考点"
)
NO_SIMILAR_SOURCES_NOTE = "相似品集合为空或全部低于门槛，仅自身短历史参考值原样透出"


@dataclass(frozen=True)
class FallbackResult:
    """一次诚实退回判定结果。结构层保证来源二值、C 档无数字位、退回不编造区间。"""

    series_id: str
    tier: str
    source_mark: str
    note: str
    reference_point: float | None
    own_reference: float | None
    reason: str = ""
    upgrade_condition: str = ""
    evidence_grade: str = ""
    watermark: str = "参考值"
    range_label: str = ""
    fallback_reason: str = ""
    fallback_applied: bool = False
    similar_items: tuple[str, ...] = ()
    borrowed_interval: tuple[datetime, ...] = ()
    source_grade: str = ""
    own_credibility: str = ""
    threshold_note: str = ""
    reject_reason: str = ""
    as_of: datetime | None = None
    horizons: tuple[int, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        # 二值互斥：任何第三值在构造期即拒绝，杜绝模糊状态流入前端。
        if self.source_mark not in ALLOWED_SOURCE_MARKS:
            raise ValueError(
                f"来源标记只允许 {list(ALLOWED_SOURCE_MARKS)}，收到 {self.source_mark!r}"
            )
        # C 档硬门槛：拒绝出数，一点不画；数字位必须恒为 None。
        if self.tier == TIER_REJECTED and self.reference_point is not None:
            raise ValueError("C 档拒绝出数，reference_point 必须为 None")
        # 诚实退回不编造借用区间。
        if self.fallback_applied and self.borrowed_interval:
            raise ValueError("退回路径不得编造借用区间")

    @property
    def has_number(self) -> bool:
        """是否存在对外数字位（C 档恒 False）。"""
        return self.reference_point is not None

    def as_dict(self) -> dict[str, object]:
        return {
            "series_id": self.series_id,
            "tier": self.tier,
            "source_mark": self.source_mark,
            "note": self.note,
            "reference_point": self.reference_point,
            "own_reference": self.own_reference,
            "reason": self.reason,
            "upgrade_condition": self.upgrade_condition,
            "evidence_grade": self.evidence_grade,
            "watermark": self.watermark,
            "range_label": self.range_label,
            "fallback_reason": self.fallback_reason,
            "fallback_applied": self.fallback_applied,
            "similar_items": list(self.similar_items),
            "borrowed_interval": [item.isoformat() for item in self.borrowed_interval],
            "source_grade": self.source_grade,
            "own_credibility": self.own_credibility,
            "threshold_note": self.threshold_note,
            "reject_reason": self.reject_reason,
            "has_number": self.has_number,
            "as_of": self.as_of.isoformat() if self.as_of is not None else None,
            "horizons": list(self.horizons),
        }


def _tier_of(own_result: ForecastResult) -> str:
    """档位只读 ForecastResult 的三档判定结果，不在此重算、不放开 C 档。"""
    if own_result.min_history_rejected:
        return TIER_REJECTED
    if own_result.references:
        return TIER_REFERENCE
    return TIER_FORMAL


def _first_reference(own_result: ForecastResult) -> Mapping[str, object]:
    """取真实模型在仅自身短历史上的第一条 B 档参考行。"""
    return own_result.references[0] if own_result.references else {}


def _point_of(row: Mapping[str, object]) -> float | None:
    """真实参考点原样读取：不加工、不放大、不用合成值替换。"""
    value = row.get("reference_point")
    return float(value) if isinstance(value, (int, float)) else None


def _check_wording(result: FallbackResult) -> None:
    """对外文本一律不得出现统计区间 / 概率类措辞。"""
    for key in ("note", "reason", "upgrade_condition", "watermark", "range_label",
                "fallback_reason", "threshold_note", "reject_reason", "source_grade"):
        assert_allowed_wording(str(getattr(result, key)), field=key)


def honest_fallback(
    *,
    series_id: str,
    similar: SimilarityResult,
    own_result: ForecastResult,
    horizons: tuple[int, ...] | None = None,
) -> FallbackResult:
    """按三档与相似品集合产出诚实退回结果。

    - C 档：拒绝出数（reference_point=None），提示满 1 个月后可借相似品建基线；
      即使 similar.has_similar 为真也不放开。
    - A 档：正式区间不经借历史链路，不产出参考值。
    - B 档无相似品/全低于门槛：参考值原样等于仅自身短历史值，标注「无可借相似品」，
      来源标记 `仅自身`，不产生第三种状态、不编造借用区间。
    - B 档有相似品：本模块不造借历史数，来源标记 `借历史`，由 R2-T02 产出真实借历史值。
    """
    tier = _tier_of(own_result)
    own_row = _first_reference(own_result)
    own_point = _point_of(own_row)
    threshold_note = str(similar.as_dict().get("threshold_note", ""))

    if tier == TIER_REJECTED:
        result = FallbackResult(
            series_id=series_id,
            tier=tier,
            source_mark=SOURCE_MARK_OWN,
            note=C_TIER_HINT,
            reference_point=None,
            own_reference=None,
            reason=own_result.reject_reason or C_TIER_HINT,
            reject_reason=own_result.reject_reason or C_TIER_HINT,
            fallback_reason=C_TIER_HINT,
            similar_items=(),
            borrowed_interval=(),
            source_grade=similar.source_grade,
            own_credibility=similar.own_credibility,
            threshold_note=threshold_note,
            as_of=own_result.as_of,
            horizons=horizons or own_result.horizons,
        )
        _check_wording(result)
        return result

    if tier == TIER_FORMAL:
        result = FallbackResult(
            series_id=series_id,
            tier=tier,
            source_mark=SOURCE_MARK_OWN,
            note=A_TIER_NOTE,
            reference_point=None,
            own_reference=None,
            watermark="",  # A 档不挂「参考值」水印，避免被误读为参考档
            threshold_note=threshold_note,
            as_of=own_result.as_of,
            horizons=horizons or own_result.horizons,
        )
        _check_wording(result)
        return result

    # B 档：reason / upgrade_condition / evidence_grade / range_label 原文保留。
    reason = str(own_row.get("reason", ""))
    upgrade = str(own_row.get("upgrade_condition", ""))
    grade = str(own_row.get("evidence_grade", ""))
    range_label = str(own_row.get("range_label", ""))

    if similar.has_similar:
        result = FallbackResult(
            series_id=series_id,
            tier=tier,
            source_mark=SOURCE_MARK_BORROWED,
            note=HAS_SIMILAR_NOTE,
            reference_point=None,
            own_reference=own_point,
            reason=reason,
            upgrade_condition=upgrade,
            evidence_grade=grade,
            range_label=range_label,
            similar_items=tuple(item.series_id for item in similar.candidates),
            borrowed_interval=(),
            source_grade=similar.source_grade,
            own_credibility=similar.own_credibility,
            threshold_note=threshold_note,
            as_of=own_result.as_of,
            horizons=horizons or own_result.horizons,
        )
        _check_wording(result)
        return result

    # 无可匹配相似品 / 全低于门槛 → 诚实退回：参考值原样等于仅自身短历史值。
    result = FallbackResult(
        series_id=series_id,
        tier=tier,
        source_mark=SOURCE_MARK_OWN,
        note=NO_SIMILAR_SOURCE,
        reference_point=own_point,
        own_reference=own_point,
        reason=reason,
        upgrade_condition=upgrade,
        evidence_grade=grade,
        range_label=range_label,
        fallback_reason=FALLBACK_REASON,
        fallback_applied=True,
        similar_items=(),
        borrowed_interval=(),
        source_grade=similar.source_grade,
        own_credibility=similar.own_credibility,
        threshold_note=threshold_note,
        as_of=own_result.as_of,
        horizons=horizons or own_result.horizons,
    )
    _check_wording(result)
    return result


def fallback_for_short_history(
    *,
    target: ProductContext,
    candidates: Sequence[ProductContext],
    as_of: datetime,
    horizons: tuple[int, ...] = (1, 2, 4, 8),
    policy: ThresholdPolicy | None = None,
    orchestrator: ForecastOrchestrator | None = None,
) -> FallbackResult:
    """便捷入口：真实模型跑自身短历史 + R2-T01 相似品计算 → 诚实退回判定。

    参考值只取自 ForecastResult.references[] 的真实模型点；本函数不合成、不放大。
    """
    boundary = require_aware(as_of, field="as_of")
    active = orchestrator or ForecastOrchestrator()
    own_result = active.run(
        ForecastRequest(as_of=boundary, horizons=horizons, series=(target.series,))
    )
    similar = find_similar_products(target, candidates, as_of=boundary, policy=policy)
    return honest_fallback(
        series_id=target.series_id,
        similar=similar,
        own_result=own_result,
        horizons=horizons,
    )


def banned_wording_of(result: FallbackResult) -> tuple[str, ...]:
    """对外文本违禁措辞审计：供验收测试证伪区间 / 概率表述。"""
    hits: list[str] = []
    for key in ("note", "reason", "upgrade_condition", "watermark", "range_label",
                "fallback_reason", "threshold_note", "reject_reason"):
        for token in find_banned_wording(str(getattr(result, key))):
            if token not in hits:
                hits.append(token)
    return tuple(hits)


__all__ = [
    "ALLOWED_SOURCE_MARKS",
    "A_TIER_NOTE",
    "C_TIER_HINT",
    "FALLBACK_REASON",
    "HAS_SIMILAR_NOTE",
    "NO_SIMILAR_SOURCE",
    "NO_SIMILAR_SOURCES_NOTE",
    "SOURCE_MARK_BORROWED",
    "SOURCE_MARK_OWN",
    "FallbackResult",
    "banned_wording_of",
    "fallback_for_short_history",
    "honest_fallback",
]
