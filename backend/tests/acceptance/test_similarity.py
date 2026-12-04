"""R2-T01 验收：相似品聚类（任务拆解 §3 R2-T01 / PRD §3.5 #1）。

真跑命令：python -m pytest backend/tests/acceptance/test_similarity.py -v
可证伪判据：
- 17 周 / n=120 且有高相似品 → 返回清单 + 逐项依据；
- 低于门槛不进候选；按品类覆盖生效；
- known_at > as_of 的相似品观测不进计算（复用 knowledge_time 口径）；
- 来源等级与商品自身可信度分别输出，不合并；
- core/routing 只读引用，不造假相似度。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from backend.app.plugins.models.base import (
    EVIDENCE_REAL,
    EVIDENCE_SIMULATED,
    Observation,
    Series,
)
from backend.app.services.demand_sensing.similarity import (
    DIMENSION_WEIGHTS,
    NO_SIMILAR_SOURCE,
    THRESHOLD_BASIS_CALIBRATED,
    THRESHOLD_BASIS_EMPIRICAL,
    ProductContext,
    ThresholdOverride,
    ThresholdPolicy,
    find_similar_products,
)

UTC = timezone.utc
BASE_MONDAY = datetime(2023, 1, 2, tzinfo=UTC)


def _series(days: int, *, extra: int, series_id: str) -> Series:
    """17 周 = 119 天；extra 条观测落在首日凑 n=120，不增加周数。"""
    observations = [
        Observation(
            occurred_at=BASE_MONDAY + timedelta(days=index),
            value=1000.0 if index % 7 == 0 else 0.0,
            known_at=BASE_MONDAY + timedelta(days=index),
        )
        for index in range(days)
    ]
    observations.extend(
        Observation(occurred_at=BASE_MONDAY, value=7.0, known_at=BASE_MONDAY)
        for _ in range(extra)
    )
    return Series(series_id=series_id, observations=tuple(observations))


def _as_of(series: Series) -> datetime:
    known = [obs.known_at for obs in series.observations if obs.known_at is not None]
    assert known
    return max(known) + timedelta(days=5)


def _context(
    series_id: str,
    *,
    category: str = "CAT-A",
    price: float = 18.4,
    attributes: dict[str, str | float] | None = None,
    evidence_grade: str = EVIDENCE_SIMULATED,
) -> ProductContext:
    return ProductContext(
        series=_series(119, extra=1, series_id=series_id),
        category=category,
        price=price,
        attributes=attributes or {"channel": "offline", "flavor": "grape"},
        evidence_grade=evidence_grade,
    )


def test_high_similarity_17w_120n_returns_candidates_with_basis() -> None:
    """构造 17 周/n=120 + 高相似品：返回清单、相似度与五维逐项依据。"""
    target = _context("NEW-001")
    assert len(target.series.observations) == 120
    weeks = {obs.occurred_at.strftime("%G-W%V") for obs in target.series.observations}
    assert len(weeks) == 17

    candidates = (
        _context("SIM-HIGH"),  # 五维全一致 → 1.0
        _context("SIM-MED", price=18.4 * 1.25),  # 价格带偏差 25% → 0.9
        _context(
            "SIM-LOW",
            category="CAT-Z",
            price=18.4 * 3,
            attributes={"channel": "online", "flavor": "lemon"},
        ),  # 品类/价格/属性全不同 → 0.35
    )
    result = find_similar_products(target, candidates, as_of=_as_of(target.series))

    assert result.target_series_id == "NEW-001"
    assert result.threshold == 0.6
    assert result.threshold_basis == THRESHOLD_BASIS_EMPIRICAL
    assert result.has_similar is True
    assert [item.series_id for item in result.candidates] == ["SIM-HIGH", "SIM-MED"]
    assert "SIM-LOW" not in [item.series_id for item in result.scored_candidates][:2]

    top = result.candidates[0]
    assert top.similarity == 1.0
    assert [dim.name for dim in top.basis] == list(DIMENSION_WEIGHTS)
    assert sum(dim.weight for dim in top.basis) == pytest.approx(1.0)
    for dim in top.basis:
        assert dim.contribution == pytest.approx(dim.weight * dim.match_score)
        assert dim.note  # 逐项依据非空

    low = next(item for item in result.scored_candidates if item.series_id == "SIM-LOW")
    # 跨品类（category=0）、价格带×3（price=0）、属性全不同（attributes=0），
    # 只剩生命周期 0.20 + 分群 0.10 = 0.30 < 默认门槛 0.6。
    assert low.similarity == pytest.approx(0.30)
    assert low.similarity < result.threshold

    payload = result.as_dict()
    assert payload["similar_items"] == ["SIM-HIGH", "SIM-MED"]
    assert payload["candidates"][0]["similarity_basis"][0]["name"] == "lifecycle_stage"
    assert "经验值" in str(payload["threshold_note"])


def test_below_threshold_excluded_and_category_override_applies() -> None:
    """门槛按品类覆盖生效；覆盖值标注为标定值。"""
    target = _context("NEW-002")
    candidates = (
        _context("SIM-HIGH"),
        _context("SIM-MED", price=18.4 * 1.25),  # 0.9，默认过门槛
    )
    as_of = _as_of(target.series)

    default_result = find_similar_products(target, candidates, as_of=as_of)
    assert [item.series_id for item in default_result.candidates] == ["SIM-HIGH", "SIM-MED"]

    policy = ThresholdPolicy(
        by_category={"CAT-A": ThresholdOverride(threshold=0.95, basis=THRESHOLD_BASIS_CALIBRATED)}
    )
    overridden = find_similar_products(target, candidates, as_of=as_of, policy=policy)
    assert overridden.threshold == 0.95
    assert overridden.threshold_basis == THRESHOLD_BASIS_CALIBRATED
    assert [item.series_id for item in overridden.candidates] == ["SIM-HIGH"]
    assert "标定值" in str(overridden.as_dict()["threshold_note"])


def test_leak_guard_future_and_approved_late_observations_filtered() -> None:
    """known_at > as_of 与 business_known_at > as_of 的相似品观测都不进计算。"""
    target = _context("NEW-003")
    as_of = _as_of(target.series)
    base_candidate = _context("SIM-BASE")
    clean = find_similar_products(target, (base_candidate,), as_of=as_of)

    future_observations = tuple(
        Observation(
            occurred_at=BASE_MONDAY + timedelta(days=200 + index),
            value=1e9,
            known_at=as_of + timedelta(days=365),
        )
        for index in range(400)
    )
    leaked_series = Series(
        series_id=base_candidate.series.series_id,
        observations=(*base_candidate.series.observations, *future_observations),
    )
    leaked = ProductContext(
        series=leaked_series,
        category=base_candidate.category,
        price=base_candidate.price,
        attributes=base_candidate.attributes,
        evidence_grade=base_candidate.evidence_grade,
    )
    with_future = find_similar_products(target, (leaked,), as_of=as_of)
    assert with_future.candidates[0].similarity == clean.candidates[0].similarity
    assert with_future.candidates[0].visible_observation_count == 120
    assert with_future.candidates[0].filtered_future_count == 400
    assert with_future.filtered_future_count == 400
    # 若未来观测偷进画像，lifecycle_stage 会从 intro 变 mature，相似度随之掉到 0.8。
    assert with_future.candidates[0].similarity == 1.0

    late_approved = Observation(
        occurred_at=BASE_MONDAY + timedelta(days=30),
        value=1e9,
        known_at=BASE_MONDAY + timedelta(days=30),
        business_known_at=as_of + timedelta(days=10),
    )
    approved_series = Series(
        series_id=base_candidate.series.series_id,
        observations=(*base_candidate.series.observations, late_approved),
    )
    approved = ProductContext(
        series=approved_series,
        category=base_candidate.category,
        price=base_candidate.price,
        attributes=base_candidate.attributes,
        evidence_grade=base_candidate.evidence_grade,
    )
    with_approved = find_similar_products(target, (approved,), as_of=as_of)
    assert with_approved.candidates[0].similarity == 1.0
    assert with_approved.candidates[0].filtered_future_count == 1


def test_source_grade_separate_from_own_credibility() -> None:
    """来源等级取候选中最弱一档，且与商品自身可信度分栏输出。"""
    target = _context("NEW-004", evidence_grade=EVIDENCE_SIMULATED)
    candidates = (
        _context("SIM-REAL", evidence_grade=EVIDENCE_REAL),
        _context("SIM-SIMULATED", evidence_grade=EVIDENCE_SIMULATED),
    )
    result = find_similar_products(target, candidates, as_of=_as_of(target.series))

    assert result.own_credibility == EVIDENCE_SIMULATED
    assert result.source_grade == EVIDENCE_SIMULATED  # 最弱一档，不夸大
    assert result.source_grade != EVIDENCE_REAL
    assert "自身证据等级" in result.own_credibility_basis
    assert "不合并" in result.own_credibility_basis
    payload = result.as_dict()
    assert set(["source_grade", "own_credibility", "own_credibility_basis"]) <= set(payload)


def test_no_similar_honestly_returns_empty_source() -> None:
    """全部低于门槛 → 无相似品清单，来源标记为「无可借相似品」，不虚构来源。"""
    target = _context("NEW-005")
    candidates = (
        target,  # 目标自身混入候选池也不得自借历史
        _context(
            "SIM-FAR",
            category="CAT-Z",
            price=18.4 * 4,
            attributes={"channel": "online", "flavor": "lemon"},
        ),
    )
    result = find_similar_products(target, candidates, as_of=_as_of(target.series))
    assert "NEW-005" not in [item.series_id for item in result.scored_candidates]
    assert result.has_similar is False
    assert result.candidates == ()
    assert result.source_grade == NO_SIMILAR_SOURCE
    assert result.own_credibility == EVIDENCE_SIMULATED
    assert result.scored_candidates[0].similarity < result.threshold


def test_naive_as_of_rejected() -> None:
    """as_of 必须 aware；naive 输入拒绝，杜绝无时区的知识边界。"""
    target = _context("NEW-006")
    with pytest.raises(ValueError):
        find_similar_products(target, (), as_of=datetime(2023, 2, 10))


def test_no_core_side_effect_and_pure_repeatability() -> None:
    """纯函数：同输入重复调用结果一致；不修改传入的序列与属性。"""
    target = _context("NEW-007")
    candidates = (_context("SIM-HIGH"), _context("SIM-MED", price=18.4 * 1.25))
    as_of = _as_of(target.series)
    before: dict[str, Any] = {
        "target_obs": len(target.series.observations),
        "candidate_obs": [len(item.series.observations) for item in candidates],
    }
    first = find_similar_products(target, candidates, as_of=as_of)
    second = find_similar_products(target, candidates, as_of=as_of)
    assert first == second
    assert before == {
        "target_obs": len(target.series.observations),
        "candidate_obs": [len(item.series.observations) for item in candidates],
    }


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
