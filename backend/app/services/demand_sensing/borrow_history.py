"""R2-T02 借历史合成：从过门槛相似品借同阶段历史，产出 B 档带来源说明的参考值。

权威源：《促销与新品-技术方案.md》§2.2（SourceNote / EnrichedReference 字段）、
§3.2 时序图、§5 裁定 2/3；《促销与新品-任务拆解.md》§R2-T02；
《促销与新品-增量PRD.md》§3.3（B 档增强，不推翻三档）、§3.5 #1/#2/#7/#8。

职责边界：
- 借来的数值只来自真实模型：把借历史窗口按相对期序对齐到目标自身时间轴，
  用收敛权重合成输入序列，再调用 ForecastOrchestrator.run() 取 references[]
  里的 reference_point；本模块不在包装层另造参考点、不写死系数。
- 来源四项（相似品清单 / 相似度依据 / 借用历史区间 / 合成方法）缺一不出借历史数，
  诚实退回仅自身短历史（引用同一真实模型的输出）。
- 保留 B 档 reason / upgrade_condition / evidence_grade / 参考值水印原文，
  结构内不存在 P10/P50/P90 字段，措辞门禁拦截区间与概率类表述。
- A / C 档不经此链路；三档条件、阈值、升级条件全部不变；core/ 与既有服务零改动。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime

from backend.app.core.routing.profile import build_profile
from backend.app.core.temporal.knowledge_time import require_aware
from backend.app.plugins.models.base import (
    MIN_PROFILE_HISTORY,
    Observation,
    Series,
    visible_observations,
)
from backend.app.services.business_shared.annotation import assert_allowed_wording
from backend.app.services.demand_sensing.convergence import (
    REFERENCE_WATERMARK,
    SOURCE_MARK_BORROWED,
    SOURCE_MARK_OWN,
    ConvergenceState,
    compute_convergence,
    own_only_convergence,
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

# 合成方法原文：只描述如何合成输入序列，不含任何统计区间措辞。
SYNTHESIS_METHOD = (
    "同阶段对齐加权填充：取过门槛且与目标生命周期阶段相同的相似品历史窗口，"
    "按相对期序对齐到目标自身时间轴；每期合成值 = 自身权重×自身观测 + "
    "借历史权重×相似品同期观测，目标缺失期以相似品同期值补齐；"
    "合成序列只送真实模型产出参考点，不在包装层生成数值。"
)
NO_BORROW_REASON = "无可借相似品或来源说明不完整，退回仅自身短历史参考值"
A_TIER_NOT_APPLICABLE = "A 档正式区间不经借历史链路，本模块不处理"
C_TIER_NOT_APPLICABLE = "C 档历史不足 1 个月，拒绝出数，不经借历史链路"

# 目标自身样本量低于该值时不做借历史合成（仍由 B 档自身短历史出参考值）。
MIN_OWN_SAMPLES_FOR_BORROW = 1


@dataclass(frozen=True)
class SourceNote:
    """来源四项 + 来源证据等级；四项缺任一即不得出借历史数。"""

    similar_items: tuple[str, ...]
    similarity_basis: Mapping[str, object]
    borrowed_interval: tuple[datetime, ...]
    synthesis_method: str
    source_grade: str
    borrowed_from: str = ""
    target_stage: str = ""

    @property
    def complete(self) -> bool:
        return bool(
            self.similar_items
            and self.similarity_basis
            and self.borrowed_interval
            and self.synthesis_method.strip()
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "similar_items": list(self.similar_items),
            "similarity_basis": dict(self.similarity_basis),
            "borrowed_interval": [value.isoformat() for value in self.borrowed_interval],
            "synthesis_method": self.synthesis_method,
            "source_grade": self.source_grade,
            "borrowed_from": self.borrowed_from,
            "target_stage": self.target_stage,
            "complete": self.complete,
        }


def _empty_source_note(similar: SimilarityResult | None, reason: str) -> SourceNote:
    """诚实退回时的来源说明：四项不伪装，明确标注未借历史。"""
    basis: dict[str, object] = {
        "reason": reason,
        "source_mark": SOURCE_MARK_OWN,
    }
    if similar is not None:
        basis["threshold"] = similar.threshold
        basis["threshold_basis"] = similar.threshold_basis
        basis["source_grade"] = similar.source_grade
        basis["own_credibility"] = similar.own_credibility
        basis["scored_candidates"] = [item.as_dict() for item in similar.scored_candidates]
    return SourceNote(
        similar_items=(),
        similarity_basis=basis,
        borrowed_interval=(),
        synthesis_method="未合成：无可用同阶段历史窗口",
        source_grade=similar.source_grade if similar is not None else NO_SIMILAR_SOURCE,
    )


@dataclass(frozen=True)
class EnrichedReference:
    """B 档参考值增强结果：真实模型点 + 来源四项 + 收敛状态 + 水印原文。"""

    series_id: str
    tier: str
    source_mark: str
    reference_point: float | None
    reason: str
    upgrade_condition: str
    evidence_grade: str
    source_note: SourceNote
    convergence: ConvergenceState
    watermark: str = REFERENCE_WATERMARK
    range_label: str = ""
    own_reference: float | None = None
    fallback_reason: str = ""
    as_of: datetime | None = None
    horizons: tuple[int, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, object]:
        return {
            "series_id": self.series_id,
            "tier": self.tier,
            "source_mark": self.source_mark,
            "reference_point": self.reference_point,
            "reason": self.reason,
            "upgrade_condition": self.upgrade_condition,
            "evidence_grade": self.evidence_grade,
            "watermark": self.watermark,
            "range_label": self.range_label,
            "own_reference": self.own_reference,
            "fallback_reason": self.fallback_reason,
            "as_of": self.as_of.isoformat() if self.as_of is not None else None,
            "horizons": list(self.horizons),
            "source_note": self.source_note.as_dict(),
            "convergence": self.convergence.as_dict(),
        }

    @property
    def has_borrowed(self) -> bool:
        return self.source_mark == SOURCE_MARK_BORROWED and self.reference_point is not None


@dataclass(frozen=True)
class BorrowSynthesisRequest:
    """借历史合成输入：目标 / 候选 / 知识边界 / 期限 / 门槛策略 / 上一期样本量。"""

    target: ProductContext
    candidates: Sequence[ProductContext]
    as_of: datetime
    horizons: tuple[int, ...] = (1, 2, 4, 8)
    policy: ThresholdPolicy | None = None
    previous_own_sample_size: int | None = None


def _stage_of(series: Series, boundary: datetime) -> str:
    """生命周期阶段只读引用 build_profile，不改动 core。"""
    return str(build_profile(series, boundary).metric("lifecycle_stage"))


def _same_stage_window(
    series: Series, boundary: datetime, target_stage: str
) -> tuple[Observation, ...]:
    """取相似品与目标同阶段的历史窗口，按相对周序截取。

    intro 阶段取前 52 周（不足则全取），成长 / 衰退取 52 周之后，
    成熟阶段取全部可见观测；所有输入都已经过 visible_observations 防泄漏。
    """
    visible = tuple(sorted(visible_observations(series, boundary), key=lambda o: o.occurred_at))
    if not visible:
        return ()
    first = visible[0].occurred_at

    def week_index(obs: Observation) -> int:
        return (obs.occurred_at - first).days // 7

    if target_stage == "intro":
        return tuple(obs for obs in visible if week_index(obs) < MIN_PROFILE_HISTORY)
    if target_stage in ("growth", "decline"):
        later = tuple(obs for obs in visible if week_index(obs) >= MIN_PROFILE_HISTORY)
        return later or visible
    return visible


def _build_synthesized_series(
    target: Series,
    borrowed_window: Sequence[Observation],
    convergence: ConvergenceState,
    boundary: datetime,
) -> Series:
    own = tuple(sorted(visible_observations(target, boundary), key=lambda o: o.occurred_at))
    result: list[Observation] = []
    for index, own_obs in enumerate(own):
        if index < len(borrowed_window):
            value = (
                convergence.own_weight * own_obs.value
                + convergence.borrow_weight * borrowed_window[index].value
            )
        else:
            value = own_obs.value
        result.append(
            Observation(
                occurred_at=own_obs.occurred_at,
                value=value,
                known_at=own_obs.known_at,
                business_known_at=own_obs.business_known_at,
                exogenous=own_obs.exogenous,
            )
        )
    return Series(
        series_id=target.series_id,
        observations=tuple(result),
        group_id=target.group_id,
        level=target.level,
    )


def _run_forecast(
    orchestrator: ForecastOrchestrator,
    series: Series,
    boundary: datetime,
    horizons: tuple[int, ...],
) -> ForecastResult:
    return orchestrator.run(
        ForecastRequest(as_of=boundary, horizons=horizons, series=(series,))
    )


def _first_reference(result: ForecastResult) -> Mapping[str, object]:
    """取真实模型在第一期限上的 B 档参考行；不存在则返回空映射。"""
    if not result.references:
        return {}
    return result.references[0]


def _original_fields(
    own_reference_row: Mapping[str, object],
) -> tuple[str, str, str]:
    """原样保留 B 档人话原因、升级条件与证据等级。"""
    reason = str(own_reference_row.get("reason", ""))
    upgrade = str(own_reference_row.get("upgrade_condition", ""))
    grade = str(own_reference_row.get("evidence_grade", ""))
    return reason, upgrade, grade


def _fallback(
    *,
    request: BorrowSynthesisRequest,
    tier: str,
    own_reference_row: Mapping[str, object],
    source_note: SourceNote,
    fallback_reason: str,
    boundary: datetime,
) -> EnrichedReference:
    """诚实退回：不出借历史数，仅自身短历史参考值来自同一真实模型。"""
    reason, upgrade, grade = _original_fields(own_reference_row)
    sample_size = len(visible_observations(request.target.series, boundary))
    reference_point = own_reference_row.get("reference_point")
    point = float(reference_point) if isinstance(reference_point, (int, float)) else None
    return EnrichedReference(
        series_id=request.target.series_id,
        tier=tier,
        source_mark=SOURCE_MARK_OWN,
        reference_point=point,
        reason=reason,
        upgrade_condition=upgrade,
        evidence_grade=grade,
        source_note=source_note,
        convergence=own_only_convergence(sample_size),
        watermark=REFERENCE_WATERMARK,
        range_label=str(own_reference_row.get("range_label", "")),
        own_reference=point,
        fallback_reason=fallback_reason,
        as_of=boundary,
        horizons=request.horizons,
    )


def synthesize_borrowed_reference(
    request: BorrowSynthesisRequest,
    *,
    orchestrator: ForecastOrchestrator | None = None,
) -> EnrichedReference:
    """产出 B 档参考值增强结果；A/C 档直接标记不经链路。

    真实模型被调用两次：一次在目标自身短历史上（own_reference），一次在
    借历史合成序列上（reference_point）。两次都取 references[] 的真实点，
    不在包装层造数；来源四项不全时只返回 own_reference。
    """
    boundary = require_aware(request.as_of, field="as_of")
    active_orchestrator = orchestrator or ForecastOrchestrator()

    own_result = _run_forecast(
        active_orchestrator, request.target.series, boundary, request.horizons
    )
    own_row = _first_reference(own_result)

    if own_result.min_history_rejected:
        # C 档：拒绝出数，不经借历史链路。
        return EnrichedReference(
            series_id=request.target.series_id,
            tier=TIER_REJECTED,
            source_mark=SOURCE_MARK_OWN,
            reference_point=None,
            reason=own_result.reject_reason or C_TIER_NOT_APPLICABLE,
            upgrade_condition="",
            evidence_grade="",
            source_note=_empty_source_note(None, C_TIER_NOT_APPLICABLE),
            convergence=own_only_convergence(
                len(visible_observations(request.target.series, boundary))
            ),
            watermark=REFERENCE_WATERMARK,
            fallback_reason=C_TIER_NOT_APPLICABLE,
            as_of=boundary,
            horizons=request.horizons,
        )
    if not own_row:
        # A 档（或模型未出 B 档参考）：不经借历史链路，不碰正式区间。
        return EnrichedReference(
            series_id=request.target.series_id,
            tier=TIER_FORMAL,
            source_mark=SOURCE_MARK_OWN,
            reference_point=None,
            reason=A_TIER_NOT_APPLICABLE,
            upgrade_condition="",
            evidence_grade="",
            source_note=_empty_source_note(None, A_TIER_NOT_APPLICABLE),
            convergence=own_only_convergence(
                len(visible_observations(request.target.series, boundary))
            ),
            watermark=REFERENCE_WATERMARK,
            fallback_reason=A_TIER_NOT_APPLICABLE,
            as_of=boundary,
            horizons=request.horizons,
        )

    similar = find_similar_products(
        request.target,
        request.candidates,
        as_of=boundary,
        policy=request.policy,
    )
    if not similar.has_similar:
        return _fallback(
            request=request,
            tier=TIER_REFERENCE,
            own_reference_row=own_row,
            source_note=_empty_source_note(similar, NO_BORROW_REASON),
            fallback_reason=NO_BORROW_REASON,
            boundary=boundary,
        )

    target_stage = _stage_of(request.target.series, boundary)
    by_id = {item.series_id: item for item in request.candidates}
    eligible = tuple(
        item
        for item in similar.candidates
        if _stage_of(by_id[item.series_id].series, boundary) == target_stage
    )
    if not eligible:
        reason = "过门槛相似品均非同生命周期阶段，不借历史"
        return _fallback(
            request=request,
            tier=TIER_REFERENCE,
            own_reference_row=own_row,
            source_note=_empty_source_note(similar, reason),
            fallback_reason=reason,
            boundary=boundary,
        )

    best = eligible[0]
    borrowed_window = _same_stage_window(by_id[best.series_id].series, boundary, target_stage)
    borrowed_interval = (
        (borrowed_window[0].occurred_at, borrowed_window[-1].occurred_at)
        if borrowed_window
        else ()
    )
    similarity_basis: dict[str, object] = {
        "threshold": similar.threshold,
        "threshold_basis": similar.threshold_basis,
        "threshold_note": similar.as_dict()["threshold_note"],
        "source_grade": similar.source_grade,
        "own_credibility": similar.own_credibility,
        "source_grade_separate_from_own_credibility": True,
        "candidates": [
            {
                "series_id": item.series_id,
                "similarity": item.similarity,
                "dimensions": [dim.as_dict() for dim in item.basis],
                "evidence_grade": item.evidence_grade,
                "visible_observation_count": item.visible_observation_count,
                "filtered_future_count": item.filtered_future_count,
                "same_lifecycle_stage": item.series_id in {row.series_id for row in eligible},
            }
            for item in similar.candidates
        ],
    }
    source_note = SourceNote(
        similar_items=tuple(item.series_id for item in eligible),
        similarity_basis=similarity_basis,
        borrowed_interval=borrowed_interval,
        synthesis_method=SYNTHESIS_METHOD,
        source_grade=similar.source_grade,
        borrowed_from=best.series_id,
        target_stage=target_stage,
    )
    if not source_note.complete:
        # 来源四项缺一不出数：不构造合成序列，也不产生借历史参考点。
        return _fallback(
            request=request,
            tier=TIER_REFERENCE,
            own_reference_row=own_row,
            source_note=source_note,
            fallback_reason="来源四项不齐，不出借历史参考值",
            boundary=boundary,
        )

    sample_size = len(visible_observations(request.target.series, boundary))
    if sample_size < MIN_OWN_SAMPLES_FOR_BORROW:
        return _fallback(
            request=request,
            tier=TIER_REFERENCE,
            own_reference_row=own_row,
            source_note=source_note,
            fallback_reason="自身无可观测样本，不借历史",
            boundary=boundary,
        )

    convergence = compute_convergence(
        sample_size,
        previous_own_sample_size=request.previous_own_sample_size,
        source_mark=SOURCE_MARK_BORROWED,
    )
    synthesized = _build_synthesized_series(
        request.target.series, borrowed_window, convergence, boundary
    )
    synthesized_result = _run_forecast(active_orchestrator, synthesized, boundary, request.horizons)
    synthesized_row = _first_reference(synthesized_result)
    borrowed_point = synthesized_row.get("reference_point")
    if not isinstance(borrowed_point, (int, float)) or not synthesized_result.references:
        # 真实模型未产出 B 档参考点时同样不造数，退回仅自身。
        return _fallback(
            request=request,
            tier=TIER_REFERENCE,
            own_reference_row=own_row,
            source_note=source_note,
            fallback_reason="真实模型未对合成序列产出参考点，不出借历史数",
            boundary=boundary,
        )

    reason, upgrade, grade = _original_fields(own_row)
    own_point = own_row.get("reference_point")
    enriched = EnrichedReference(
        series_id=request.target.series_id,
        tier=TIER_REFERENCE,
        source_mark=SOURCE_MARK_BORROWED,
        reference_point=float(borrowed_point),
        reason=reason,
        upgrade_condition=upgrade,
        evidence_grade=grade,
        source_note=source_note,
        convergence=convergence,
        watermark=REFERENCE_WATERMARK,
        range_label=str(synthesized_row.get("range_label", "")),
        own_reference=float(own_point) if isinstance(own_point, (int, float)) else None,
        as_of=boundary,
        horizons=request.horizons,
    )
    # 措辞门禁：对外文本一律不得出现统计区间 / 概率表述。
    payload = enriched.as_dict()
    for key in ("reason", "upgrade_condition", "evidence_grade", "watermark", "range_label"):
        assert_allowed_wording(str(payload[key]), field=key)
    for key in ("synthesis_method", "source_grade", "borrowed_from", "target_stage"):
        assert_allowed_wording(str(getattr(source_note, key)), field=f"source_note.{key}")
    assert_allowed_wording(convergence.threshold_note, field="convergence.threshold_note")
    return enriched


__all__ = [
    "A_TIER_NOT_APPLICABLE",
    "C_TIER_NOT_APPLICABLE",
    "MIN_OWN_SAMPLES_FOR_BORROW",
    "NO_BORROW_REASON",
    "SYNTHESIS_METHOD",
    "BorrowSynthesisRequest",
    "EnrichedReference",
    "SourceNote",
    "synthesize_borrowed_reference",
]
