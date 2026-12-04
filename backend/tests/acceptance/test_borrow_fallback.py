"""R2-T03 验收：无相似品诚实退回（任务拆解 §R2-T03 / PRD §3.5 #3/#5）。

真跑命令：python -m pytest backend/tests/acceptance/test_borrow_fallback.py -v
可证伪判据：
- 无可匹配相似品 → 参考值等于仅自身短历史真实模型值 +「无可借相似品」字样；
  出现虚构来源 / 编造借用区间 / 加工放大参考值即判不通过；
- 3 周商品 → 拒绝出数、无数字位，提示满 1 个月后可借相似品建基线；
- 来源标记只有「仅自身」与「借历史」二值，无第三种状态；
- 三档判定未被借历史放开：有相似品的 C 档仍拒绝，A 档不改写正式区间。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from backend.app.plugins.models.base import (
    EVIDENCE_SIMULATED,
    Observation,
    PredictionFrame,
    ScoredPoint,
    Series,
)
from backend.app.plugins.models.naive_plugin import NaivePlugin
from backend.app.services.business_shared.annotation import find_banned_wording
from backend.app.services.demand_sensing.fallback import (
    ALLOWED_SOURCE_MARKS,
    C_TIER_HINT,
    NO_SIMILAR_SOURCE,
    SOURCE_MARK_BORROWED,
    SOURCE_MARK_OWN,
    FallbackResult,
    banned_wording_of,
    fallback_for_short_history,
)
from backend.app.services.demand_sensing.similarity import (
    ProductContext,
    find_similar_products,
)
from backend.app.services.forecast_orchestrator import (
    _BACKTEST_POINT_CACHE,
    ForecastOrchestrator,
    ForecastRequest,
)

UTC = timezone.utc
BASE_MONDAY = datetime(2023, 1, 2, tzinfo=UTC)
HORIZONS = (1, 2, 4, 8)


@pytest.fixture(autouse=True)
def _clear_prediction_cache() -> None:
    _BACKTEST_POINT_CACHE.clear()


def _series(
    days: int, *, series_id: str, base: float = 1000.0, extra: int = 1, step_days: int = 1
) -> Series:
    observations = [
        Observation(
            occurred_at=BASE_MONDAY + timedelta(days=index * step_days),
            value=base if index % 7 == 0 else 0.0,
            known_at=BASE_MONDAY + timedelta(days=index * step_days),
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
    base: float = 1000.0,
    days: int = 119,
    extra: int = 1,
    step_days: int = 1,
    category: str = "CAT-A",
    price: float = 18.4,
    attributes: dict[str, str | float] | None = None,
) -> ProductContext:
    return ProductContext(
        series=_series(days, series_id=series_id, base=base, extra=extra, step_days=step_days),
        category=category,
        price=price,
        attributes=attributes or {"channel": "offline", "flavor": "grape"},
        evidence_grade=EVIDENCE_SIMULATED,
    )


def _orchestrator() -> ForecastOrchestrator:
    return ForecastOrchestrator(plugins={"naive": NaivePlugin()})


def _own_reference(series: Series, boundary: datetime) -> dict[str, object]:
    """独立取真实模型在仅自身短历史上的参考行，用于逐值比对。"""
    result = _orchestrator().run(
        ForecastRequest(as_of=boundary, horizons=HORIZONS, series=(series,))
    )
    assert result.references
    return result.references[0]


def test_no_similar_returns_own_reference_with_honest_note() -> None:
    """无可匹配相似品：参考值等于仅自身真实值 +「无可借相似品」，不虚构来源。"""
    target = _context("NEW-NO-SIM")
    far = _context(
        "SIM-FAR",
        base=1250.0,
        category="CAT-Z",
        price=18.4 * 4,
        attributes={"channel": "online", "flavor": "lemon"},
    )
    boundary = _as_of(target.series)
    own_row = _own_reference(target.series, boundary)

    result = fallback_for_short_history(
        target=target,
        candidates=(far,),
        as_of=boundary,
        horizons=HORIZONS,
        orchestrator=_orchestrator(),
    )

    assert result.tier == "B"
    assert result.fallback_applied is True
    assert result.source_mark == SOURCE_MARK_OWN
    assert NO_SIMILAR_SOURCE in result.note
    # 真实数字：仅自身短历史的模型参考点原样透出，不加工、不放大。
    assert result.reference_point == own_row["reference_point"]
    assert result.reference_point == result.own_reference
    assert result.reference_point == pytest.approx(1000.0)
    # 来源等级与自身可信度分离呈现；相似品来源不带虚构等级。
    assert result.source_grade == NO_SIMILAR_SOURCE
    assert result.own_credibility == EVIDENCE_SIMULATED
    # B 档水印、人话原因、升级条件原文保留。
    assert result.watermark == "参考值"
    assert "攒够 52 周历史 + 400 样本后升为正式区间" in result.upgrade_condition
    assert result.reason
    assert banned_wording_of(result) == ()


def test_no_fabricated_source_or_borrowed_interval() -> None:
    """诚实退回不得编造借用区间或相似品来源：候选 ID 不出现在结果序列里。"""
    target = _context("NEW-NO-SIM-2")
    far = _context(
        "SIM-FABRICATE", category="CAT-Z", price=18.4 * 4,
        attributes={"channel": "online", "flavor": "lemon"},
    )
    result = fallback_for_short_history(
        target=target,
        candidates=(far,),
        as_of=_as_of(target.series),
        horizons=HORIZONS,
        orchestrator=_orchestrator(),
    )

    assert result.similar_items == ()
    assert result.borrowed_interval == ()
    payload = json.dumps(result.as_dict(), ensure_ascii=False)
    assert "SIM-FABRICATE" not in payload
    assert "借历史" not in payload  # 来源标记仅自身，不混入借历史字样
    # 结构层守卫：退回态若被塞入借用区间，构造即拒绝。
    with pytest.raises(ValueError, match="不得编造借用区间"):
        FallbackResult(
            series_id="X", tier="B", source_mark=SOURCE_MARK_OWN, note=NO_SIMILAR_SOURCE,
            reference_point=1.0, own_reference=1.0, fallback_applied=True,
            borrowed_interval=(BASE_MONDAY,),
        )


def test_three_week_rejects_without_any_number() -> None:
    """3 周商品：拒绝出数、无数字位，提示满 1 个月后可借相似品建基线。"""
    target = _context("NEW-3W", days=3, step_days=7)
    boundary = _as_of(target.series)
    weeks = {obs.occurred_at.strftime("%G-W%V") for obs in target.series.observations}
    assert len(weeks) == 3

    own_result = _orchestrator().run(
        ForecastRequest(as_of=boundary, horizons=HORIZONS, series=(target.series,))
    )
    similar = find_similar_products(target, (), as_of=boundary)
    result = fallback_for_short_history(
        target=target,
        candidates=(),
        as_of=boundary,
        horizons=HORIZONS,
        orchestrator=_orchestrator(),
    )

    assert own_result.min_history_rejected is True
    assert own_result.references == ()
    assert all(row["point"] is None for row in own_result.points)
    assert result.tier == "C"
    assert result.reference_point is None
    assert result.own_reference is None
    assert result.has_number is False
    assert "满 1 个月后可借相似品建基线" in C_TIER_HINT
    assert result.note == C_TIER_HINT
    assert "3 周" in result.reject_reason
    assert similar.has_similar is False
    assert banned_wording_of(result) == ()


def test_source_mark_is_binary_without_third_state() -> None:
    """来源标记二值互斥：仅自身 / 借历史；第三值在构造期即判不通过。"""
    assert ALLOWED_SOURCE_MARKS == (SOURCE_MARK_OWN, SOURCE_MARK_BORROWED)
    assert set(ALLOWED_SOURCE_MARKS) == {"仅自身", "借历史"}

    # 构造期拒绝第三种来源状态。
    with pytest.raises(ValueError, match="来源标记只允许"):
        FallbackResult(
            series_id="X", tier="B", source_mark="仅自身/借历史",
            note="混合来源", reference_point=1.0, own_reference=1.0,
        )
    with pytest.raises(ValueError, match="来源标记只允许"):
        FallbackResult(
            series_id="X", tier="B", source_mark="", note="",
            reference_point=None, own_reference=None,
        )

    target = _context("NEW-BINARY")
    high = _context("SIM-HIGH")
    far = _context(
        "SIM-FAR", category="CAT-Z", price=18.4 * 4,
        attributes={"channel": "online", "flavor": "lemon"},
    )
    three_week = _context("NEW-3W-BIN", days=3, step_days=7)
    formal = _context("NEW-A", days=420, extra=30)

    results = [
        fallback_for_short_history(target=target, candidates=(far,),
                                   as_of=_as_of(target.series), orchestrator=_orchestrator()),
        fallback_for_short_history(target=target, candidates=(high,),
                                   as_of=_as_of(target.series), orchestrator=_orchestrator()),
        fallback_for_short_history(target=three_week, candidates=(high,),
                                   as_of=_as_of(three_week.series), orchestrator=_orchestrator()),
        fallback_for_short_history(target=formal, candidates=(high,),
                                   as_of=_as_of(formal.series), orchestrator=_orchestrator()),
    ]
    assert {item.source_mark for item in results} <= set(ALLOWED_SOURCE_MARKS)
    payload = json.dumps([item.as_dict() for item in results], ensure_ascii=False)
    assert "第三种" not in payload
    assert "未知来源" not in payload
    assert results[0].source_mark == SOURCE_MARK_OWN  # 无相似品 → 仅自身
    # 有高相似品 → 来源标记借历史，但本模块不造借历史数（由 R2-T02 产出）。
    assert results[1].source_mark == SOURCE_MARK_BORROWED
    assert results[1].reference_point is None


def test_three_tier_not_opened_by_similar_products() -> None:
    """有高相似品的 3 周商品仍拒绝出数：三档判定不被借历史放开。"""
    target = _context("NEW-3W-WITH-SIM", days=3, step_days=7)
    high = _context("SIM-HIGH-C")
    boundary = _as_of(target.series)

    similar = find_similar_products(target, (high,), as_of=boundary)
    assert similar.has_similar is True  # 确有高相似品，但 C 档不放开

    result = fallback_for_short_history(
        target=target,
        candidates=(high,),
        as_of=boundary,
        horizons=HORIZONS,
        orchestrator=_orchestrator(),
    )
    assert result.tier == "C"
    assert result.reference_point is None
    assert result.has_number is False
    assert result.own_reference is None
    assert result.similar_items == ()
    assert result.borrowed_interval == ()
    assert "满 1 个月后可借相似品建基线" in result.note


def test_a_tier_formal_interval_not_rewritten() -> None:
    """A 档正式区间不被退回链路改写：不出参考值、不挂「参考值」水印。"""
    target = _context("NEW-A-FORMAL", days=420, extra=30)
    boundary = _as_of(target.series)
    high = _context("SIM-HIGH-A")

    result = fallback_for_short_history(
        target=target,
        candidates=(high,),
        as_of=boundary,
        horizons=HORIZONS,
        orchestrator=_orchestrator(),
    )
    assert result.tier == "A"
    assert result.source_mark == SOURCE_MARK_OWN
    assert result.reference_point is None
    assert result.watermark == ""
    assert "参考" not in result.note
    assert find_banned_wording(json.dumps(result.as_dict(), ensure_ascii=False)) == ()


def test_fixed_model_point_is_passed_through_unchanged() -> None:
    """固定插件输出 123.5：退回路径原样透出真实模型点，包装层不造数。"""

    class _FixedPlugin(NaivePlugin):
        def predict(self, artifact_ref: Any, predict_spec: Any) -> PredictionFrame:
            return PredictionFrame(
                plugin_name="naive",
                model_version=artifact_ref.model_version,
                series_id=predict_spec.origin.isoformat(),
                points=tuple(
                    ScoredPoint(horizon=h, point=123.5, p10=100.0, p50=123.5, p90=180.0)
                    for h in predict_spec.horizons
                ),
            )

    target = _context("NEW-FIXED")
    far = _context(
        "SIM-FAR", category="CAT-Z", price=18.4 * 4,
        attributes={"channel": "online", "flavor": "lemon"},
    )
    result = fallback_for_short_history(
        target=target,
        candidates=(far,),
        as_of=_as_of(target.series),
        horizons=HORIZONS,
        orchestrator=ForecastOrchestrator(plugins={"naive": _FixedPlugin()}),
    )
    assert result.reference_point == pytest.approx(123.5)
    assert result.own_reference == pytest.approx(123.5)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
