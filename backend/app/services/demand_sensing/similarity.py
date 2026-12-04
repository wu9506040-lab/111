"""R2-T01 相似品聚类（促销与新品-技术方案 §2.2 / §3.2；任务拆解 §3 R2-T01）。

职责边界：
- 只读引用 core/routing/profile.build_profile 的 lifecycle_stage 与
  core/routing/cluster.assign_clusters 的分群结论，不改动 core/ 下任何文件。
- 按生命周期阶段、分群、品类、价格带、属性五个维度算相似度，逐项给出依据，
  默认门槛 0.6 且按品类可覆盖；门槛值在来源说明中标注「经验值」或「标定值」。
- 防泄漏：所有画像只用 knowledge_time(known_at/business_known_at) <= as_of 的观测；
  as_of 之后才可知的相似品观测被计数并丢弃，不进入任何相似度计算。
- 来源等级（source_grade）与商品自身可信度（own_credibility）分别输出，不合并。
- 纯计算模块：无 I/O、无副作用、不写台账、不合成历史数值（借历史属 R2-T02）。
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime

from backend.app.core.routing.cluster import assign_clusters
from backend.app.core.routing.profile import build_profile
from backend.app.core.temporal.knowledge_time import require_aware
from backend.app.plugins.models.base import (
    EVIDENCE_CATEGORY_DEFAULT,
    EVIDENCE_HYPOTHESIS,
    EVIDENCE_REAL,
    EVIDENCE_SIMULATED,
    Series,
    visible_observations,
)

# 默认门槛：初始经验值（技术方案 §5 裁定 2），真实客户品类数据到达后标定。
DEFAULT_SIMILARITY_THRESHOLD = 0.6
THRESHOLD_BASIS_EMPIRICAL = "经验值"
THRESHOLD_BASIS_CALIBRATED = "标定值"
NO_SIMILAR_SOURCE = "无可借相似品"

# 五个维度权重之和恒为 1.0；逐项 contribution = weight × match_score。
# 品类取 0.45 是强维度：跨品类时非品类满分 0.55 < 默认门槛 0.6，默认不会借到
# 完全不同品类的历史；同品类/同首段则按 1.0/0.5 计分，需另有维度支撑才过门槛。
DIMENSION_WEIGHTS: Mapping[str, float] = {
    "lifecycle_stage": 0.20,
    "cluster": 0.10,
    "category": 0.45,
    "price_band": 0.15,
    "attributes": 0.10,
}

# 证据强度由强到弱；source_grade 取候选中最弱的一档，避免夸大借来历史的可信度。
_GRADE_STRENGTH: tuple[str, ...] = (
    EVIDENCE_REAL,
    EVIDENCE_CATEGORY_DEFAULT,
    EVIDENCE_HYPOTHESIS,
    EVIDENCE_SIMULATED,
)


@dataclass(frozen=True)
class ThresholdOverride:
    """某一品类的门槛覆盖值；basis 明示该值是经验值还是标定值。"""

    threshold: float
    basis: str = THRESHOLD_BASIS_CALIBRATED

    def __post_init__(self) -> None:
        if not 0.0 <= self.threshold <= 1.0:
            raise ValueError("相似度门槛必须落在 [0, 1]")


@dataclass(frozen=True)
class ThresholdPolicy:
    """门槛策略：默认经验值 + 按品类覆盖；两者各自带 basis。"""

    default_threshold: float = DEFAULT_SIMILARITY_THRESHOLD
    default_basis: str = THRESHOLD_BASIS_EMPIRICAL
    by_category: Mapping[str, ThresholdOverride] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not 0.0 <= self.default_threshold <= 1.0:
            raise ValueError("默认相似度门槛必须落在 [0, 1]")

    def resolve(self, category: str) -> tuple[float, str]:
        """返回该品类实际使用的（门槛，basis）。"""
        override = self.by_category.get(category)
        if override is None:
            return self.default_threshold, self.default_basis
        return override.threshold, override.basis


@dataclass(frozen=True)
class ProductContext:
    """一个商品的静态属性 + 销量序列；静态属性来自主数据，不随 as_of 变化。

    evidence_grade 描述该商品观测的证据等级（演示数据为「模拟」），用于来源等级
    与商品自身可信度的分别输出，不合并成一个笼统结论。
    """

    series: Series
    category: str
    price: float
    attributes: Mapping[str, str | float] = field(default_factory=dict)
    evidence_grade: str = EVIDENCE_SIMULATED

    def __post_init__(self) -> None:
        if not math.isfinite(self.price) or self.price <= 0.0:
            raise ValueError("price 必须是有限正数")
        if not self.category:
            raise ValueError("category 必填")
        if self.evidence_grade not in _GRADE_STRENGTH:
            raise ValueError(f"evidence_grade 必须是三档证据等级或模拟之一：{self.evidence_grade}")

    @property
    def series_id(self) -> str:
        """序列标识取自 Series，避免在调用方重复写 .series.series_id。"""
        return self.series.series_id


@dataclass(frozen=True)
class SimilarityDimension:
    """单个相似维度的逐项依据。"""

    name: str
    weight: float
    target_value: str
    candidate_value: str
    match_score: float
    contribution: float
    note: str

    def as_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "weight": self.weight,
            "target_value": self.target_value,
            "candidate_value": self.candidate_value,
            "match_score": self.match_score,
            "contribution": self.contribution,
            "note": self.note,
        }


@dataclass(frozen=True)
class SimilarCandidate:
    """一个相似品候选：相似度 + 逐项依据 + 该候选自身的来源证据等级。"""

    series_id: str
    similarity: float
    basis: tuple[SimilarityDimension, ...]
    evidence_grade: str
    visible_observation_count: int
    filtered_future_count: int
    borrowed_interval: tuple[datetime, ...] = ()

    def as_dict(self) -> dict[str, object]:
        return {
            "series_id": self.series_id,
            "similarity": self.similarity,
            "similarity_basis": [item.as_dict() for item in self.basis],
            "evidence_grade": self.evidence_grade,
            "visible_observation_count": self.visible_observation_count,
            "filtered_future_count": self.filtered_future_count,
            # R2-T02 借历史合成时填充；R2-T01 不编造借用区间。
            "borrowed_interval": [value.isoformat() for value in self.borrowed_interval],
        }


@dataclass(frozen=True)
class SimilarityResult:
    """一次相似品计算的全量结果：过门槛清单 + 来源/自身可信度分离 + 审计轨迹。"""

    target_series_id: str
    as_of: datetime
    threshold: float
    threshold_basis: str
    source_grade: str
    own_credibility: str
    own_credibility_basis: str
    candidates: tuple[SimilarCandidate, ...]
    scored_candidates: tuple[SimilarCandidate, ...]
    filtered_future_count: int

    @property
    def has_similar(self) -> bool:
        """是否存在过门槛相似品（无则 R2-T03 诚实退回仅自身）。"""
        return bool(self.candidates)

    def as_dict(self) -> dict[str, object]:
        return {
            "target_series_id": self.target_series_id,
            "as_of": self.as_of.astimezone().isoformat(),
            "threshold": self.threshold,
            "threshold_basis": self.threshold_basis,
            "threshold_note": (
                f"相似度门槛 {self.threshold:g}（{self.threshold_basis}）："
                "默认 0.6 为经验值，按品类覆盖需标注标定值，真实客户品类数据到达后标定。"
            ),
            "source_grade": self.source_grade,
            "own_credibility": self.own_credibility,
            "own_credibility_basis": self.own_credibility_basis,
            "has_similar": self.has_similar,
            "similar_items": [item.series_id for item in self.candidates],
            "candidates": [item.as_dict() for item in self.candidates],
            "scored_candidates": [item.as_dict() for item in self.scored_candidates],
            "filtered_future_count": self.filtered_future_count,
        }


def _visibility(series: Series, as_of: datetime) -> tuple[int, int]:
    """返回 (可见观测数, 被知识边界过滤的观测数)。"""
    visible_count = len(visible_observations(series, as_of))
    return visible_count, len(series.observations) - visible_count


def _dimension(
    name: str,
    target_value: str,
    candidate_value: str,
    match_score: float,
    note: str,
) -> SimilarityDimension:
    """统一构造维度依据，权重取自 DIMENSION_WEIGHTS。"""
    score = min(1.0, max(0.0, match_score))
    weight = DIMENSION_WEIGHTS[name]
    return SimilarityDimension(
        name=name,
        weight=weight,
        target_value=target_value,
        candidate_value=candidate_value,
        match_score=score,
        contribution=round(weight * score, 6),
        note=note,
    )


def _category_score(target: str, candidate: str) -> float:
    """品类精确匹配满分；斜杠分级编码的阶段一一致给半分；否则 0 分。"""
    if target == candidate:
        return 1.0
    if "/" in target and "/" in candidate and target.split("/")[0] == candidate.split("/")[0]:
        return 0.5
    return 0.0


def _price_score(target: float, candidate: float) -> float:
    """价格带：相对偏差 <= 50% 线性给分，超出判不同带。"""
    relative_gap = abs(target - candidate) / max(target, candidate)
    return max(0.0, 1.0 - relative_gap / 0.5)


def _attribute_score(
    target: Mapping[str, str | float], candidate: Mapping[str, str | float]
) -> float:
    """属性键值 Jaccard；两边均无属性视为一致。"""
    target_pairs = frozenset(f"{key}={value}" for key, value in target.items())
    candidate_pairs = frozenset(f"{key}={value}" for key, value in candidate.items())
    union = target_pairs | candidate_pairs
    if not union:
        return 1.0
    return len(target_pairs & candidate_pairs) / len(union)


def _source_grade(grades: Sequence[str]) -> str:
    """取候选中最弱的证据等级；无候选时返回「无可借相似品」。"""
    if not grades:
        return NO_SIMILAR_SOURCE
    weakest = max(grades, key=lambda grade: _GRADE_STRENGTH.index(grade))
    return weakest


def find_similar_products(
    target: ProductContext,
    candidates: Sequence[ProductContext],
    *,
    as_of: datetime,
    policy: ThresholdPolicy | None = None,
) -> SimilarityResult:
    """按阶段/分群/品类/价格带/属性算相似度，返回过门槛清单与逐项依据。

    只读引用 build_profile / assign_clusters；只用 as_of 之前可知的观测；不合成
    任何历史数值。candidates 中 series_id 重复者只取第一条，保证结果确定。
    """
    boundary = require_aware(as_of, field="as_of")
    active_policy = policy or ThresholdPolicy()
    threshold, threshold_basis = active_policy.resolve(target.category)

    deduped: dict[str, ProductContext] = {}
    for item in candidates:
        # 目标自身不进相似品候选：借自己的历史不叫借历史。
        if item.series_id == target.series_id:
            continue
        deduped.setdefault(item.series_id, item)
    unique_candidates = tuple(deduped.values())

    contexts = (target, *unique_candidates)
    profiles = tuple(build_profile(context.series, boundary) for context in contexts)
    assignments = {
        assignment.series_id: assignment
        for assignment in assign_clusters(profiles)
    }
    target_profile = profiles[0]

    target_visible, target_future = _visibility(target.series, boundary)
    scored: list[SimilarCandidate] = []
    future_filtered = target_future
    for index, candidate in enumerate(unique_candidates, start=1):
        candidate_profile = profiles[index]
        candidate_visible, candidate_future = _visibility(candidate.series, boundary)
        future_filtered += candidate_future

        basis = (
            _dimension(
                "lifecycle_stage",
                str(target_profile.metric("lifecycle_stage")),
                str(candidate_profile.metric("lifecycle_stage")),
                1.0
                if target_profile.metric("lifecycle_stage")
                == candidate_profile.metric("lifecycle_stage")
                else 0.0,
                "复用 build_profile 的 lifecycle_stage，仅取 as_of 可见观测",
            ),
            _dimension(
                "cluster",
                assignments[target.series_id].cluster_id,
                assignments[candidate.series_id].cluster_id,
                1.0
                if assignments[target.series_id].cluster_id
                == assignments[candidate.series_id].cluster_id
                else 0.0,
                "复用 assign_clusters 的分群结论作为行为形态匹配基础",
            ),
            _dimension(
                "category",
                target.category,
                candidate.category,
                _category_score(target.category, candidate.category),
                "品类编码精确匹配；分级编码同首段给半分",
            ),
            _dimension(
                "price_band",
                f"{target.price:.4f}",
                f"{candidate.price:.4f}",
                _price_score(target.price, candidate.price),
                "相对偏差 <= 50% 的价格带线性给分，超出判不同带",
            ),
            _dimension(
                "attributes",
                ", ".join(f"{key}={value}" for key, value in sorted(target.attributes.items())),
                ", ".join(
                    f"{key}={value}" for key, value in sorted(candidate.attributes.items())
                ),
                _attribute_score(target.attributes, candidate.attributes),
                "属性键值 Jaccard 匹配；两边均无属性视为一致",
            ),
        )
        similarity = round(sum(item.contribution for item in basis), 6)
        scored.append(
            SimilarCandidate(
                series_id=candidate.series_id,
                similarity=similarity,
                basis=basis,
                evidence_grade=candidate.evidence_grade,
                visible_observation_count=candidate_visible,
                filtered_future_count=candidate_future,
            )
        )

    scored.sort(key=lambda item: (-item.similarity, item.series_id))
    candidates_over_threshold = tuple(
        item for item in scored if item.similarity >= threshold
    )
    own_credibility_basis = (
        f"自身证据等级={target.evidence_grade}；as_of 前可见观测 {target_visible} 条；"
        f"画像判定={target_profile.verdict}（{target_profile.reason}）。"
        "该字段描述商品自身可信度，与相似品来源等级分栏输出，不合并。"
    )
    return SimilarityResult(
        target_series_id=target.series_id,
        as_of=boundary,
        threshold=threshold,
        threshold_basis=threshold_basis,
        source_grade=_source_grade(
            [item.evidence_grade for item in candidates_over_threshold]
        ),
        own_credibility=target.evidence_grade,
        own_credibility_basis=own_credibility_basis,
        candidates=candidates_over_threshold,
        scored_candidates=tuple(scored),
        filtered_future_count=future_filtered,
    )


__all__ = [
    "DEFAULT_SIMILARITY_THRESHOLD",
    "DIMENSION_WEIGHTS",
    "NO_SIMILAR_SOURCE",
    "THRESHOLD_BASIS_CALIBRATED",
    "THRESHOLD_BASIS_EMPIRICAL",
    "ProductContext",
    "SimilarCandidate",
    "SimilarityDimension",
    "SimilarityResult",
    "ThresholdOverride",
    "ThresholdPolicy",
    "find_similar_products",
]
