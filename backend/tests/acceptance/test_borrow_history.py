"""R2-T02 验收：借历史合成 + 来源四项 + 收敛状态（任务拆解 §R2-T02）。

真跑命令：python -m pytest backend/tests/acceptance/test_borrow_history.py -v
可证伪判据（PRD §3.5 #1/#2/#6/#7/#8、技术方案 §3.2、任务拆解 §R2-T02）：
- 17 周 / n=120 且有高相似品 → 借历史参考值 ≠ 仅自身短历史值，来源四项齐全；
- 逐周追加自身数据 → 借历史权重单调降、自身权重单调升，权重不变化判不通过；
- 阈值跳变一次性说明，前后同水印；措辞门禁拦截统计区间 / 概率表述；
- A / C 档不经借历史链路，三档条件与升级条件原文不变；
- 来源四项缺一不出数（诚实退回仅自身短历史），不虚构来源。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from backend.app.plugins.models.base import (
    EVIDENCE_HYPOTHESIS,
    EVIDENCE_SIMULATED,
    PredictionFrame,
    ScoredPoint,
    Series,
    Observation,
)
from backend.app.plugins.models.naive_plugin import NaivePlugin
from backend.app.services.business_shared.annotation import find_banned_wording
from backend.app.services.demand_sensing.borrow_history import (
    SYNTHESIS_METHOD,
    BorrowSynthesisRequest,
    synthesize_borrowed_reference,
)
from backend.app.services.demand_sensing.convergence import (
    DEFAULT_LADDER,
    REFERENCE_WATERMARK,
    SOURCE_MARK_BORROWED,
    SOURCE_MARK_OWN,
    compute_convergence,
    validate_ladder,
)
from backend.app.services.demand_sensing.similarity import (
    NO_SIMILAR_SOURCE,
    ProductContext,
)
from backend.app.services.forecast_orchestrator import (
    REFERENCE_UPGRADE_CONDITION,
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
    days: int,
    *,
    series_id: str,
    base: float = 1000.0,
    extra: int = 1,
    step_days: int = 1,
) -> Series:
    """按天构造周期序列；extra 条观测落在首日，用于凑观测数而不增加周数。"""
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
    category: str = "CAT-A",
    price: float = 18.4,
    attributes: dict[str, str | float] | None = None,
    evidence_grade: str = EVIDENCE_SIMULATED,
) -> ProductContext:
    return ProductContext(
        series=_series(days, series_id=series_id, base=base, extra=extra),
        category=category,
        price=price,
        attributes=attributes or {"channel": "offline", "flavor": "grape"},
        evidence_grade=evidence_grade,
    )


def _run(series: Series) -> dict[str, object]:
    orchestrator = ForecastOrchestrator(plugins={"naive": NaivePlugin()})
    return orchestrator.run(
        ForecastRequest(as_of=_as_of(series), horizons=HORIZONS, series=(series,))
    ).as_dict()


class _FixedPlugin(NaivePlugin):
    """固定模型输出：证明参考点取自真实模型，不是包装层编造。"""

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


def test_borrowed_reference_differs_from_own_and_has_four_source_items() -> None:
    """17 周/n=120 + 高相似品：参考值 ≠ 仅自身值，来源四项齐全且真实取证。"""
    target = _context("NEW-BORROW")
    similar = _context("SIM-HIGH", base=1250.0)  # 属性值不变 → 相似度仍为 1.0
    assert len(target.series.observations) == 120
    weeks = {obs.occurred_at.strftime("%G-W%V") for obs in target.series.observations}
    assert len(weeks) == 17

    result = synthesize_borrowed_reference(
        BorrowSynthesisRequest(
            target=target,
            candidates=(similar,),
            as_of=_as_of(target.series),
            horizons=HORIZONS,
        ),
        orchestrator=ForecastOrchestrator(plugins={"naive": NaivePlugin()}),
    )

    assert result.tier == "B"
    assert result.has_borrowed is True
    assert result.source_mark == SOURCE_MARK_BORROWED
    assert result.own_reference is not None
    assert result.reference_point is not None
    # 真跑数字：合成序列（0.2×1000 + 0.8×1250 = 1200）与仅自身（1000）不同。
    assert result.reference_point != result.own_reference
    assert result.reference_point == pytest.approx(1200.0)
    assert result.own_reference == pytest.approx(1000.0)

    source = result.source_note
    assert source.complete is True
    assert "SIM-HIGH" in source.similar_items
    assert source.similarity_basis["threshold"] == 0.6
    assert source.similarity_basis["candidates"][0]["similarity"] == 1.0
    assert len(source.borrowed_interval) == 2
    assert source.borrowed_from == "SIM-HIGH"
    assert source.synthesis_method == SYNTHESIS_METHOD
    assert source.source_grade == EVIDENCE_SIMULATED
    # 来源等级与商品自身可信度分别呈现，不合并。
    assert source.similarity_basis["source_grade_separate_from_own_credibility"] is True
    assert source.similarity_basis["own_credibility"] == EVIDENCE_SIMULATED

    # 真实模型逐期限输出，包装层未合成新数。
    own_points = [row["point"] for row in _run(target.series)["points"]]
    assert own_points[0] == pytest.approx(result.own_reference)


def test_weekly_accumulation_weights_change_monotonically() -> None:
    """逐周追加自身数据：借历史权重单调降、自身权重单调升，且确实发生变化。"""
    rungs = validate_ladder(DEFAULT_LADDER)
    sizes = [120 + 7 * week for week in range(12)]
    states = [compute_convergence(size) for size in sizes]
    borrow_weights = [state.borrow_weight for state in states]
    own_weights = [state.own_weight for state in states]

    assert all(
        later <= earlier
        for earlier, later in zip(borrow_weights, borrow_weights[1:], strict=False)
    )
    assert all(
        later >= earlier for earlier, later in zip(own_weights, own_weights[1:], strict=False)
    )
    assert borrow_weights[0] == pytest.approx(0.80)
    assert borrow_weights[-1] < borrow_weights[0]
    assert own_weights[-1] > own_weights[0]
    # 权重不变化判不通过：本序列至少跨过三个档位。
    assert len({state.step for state in states}) >= 3
    assert all(
        a + b == pytest.approx(1.0)
        for a, b in zip(borrow_weights, own_weights, strict=True)
    )
    assert [rung.borrow_weight for rung in rungs] == sorted(
        [rung.borrow_weight for rung in rungs], reverse=True
    )
    assert [rung.own_weight for rung in rungs] == sorted(
        [rung.own_weight for rung in rungs]
    )

    # 真跑端到端：追加 12 周后权重切到 0.20 / 0.80，借历史数朝自身收敛。
    early = synthesize_borrowed_reference(
        BorrowSynthesisRequest(
            target=_context("NEW-CONV-EARLY"),
            candidates=(_context("SIM-CONV-EARLY", base=1250.0),),
            as_of=_as_of(_context("NEW-CONV-EARLY").series),
            horizons=HORIZONS,
        ),
        orchestrator=ForecastOrchestrator(plugins={"naive": NaivePlugin()}),
    )
    late_target = _context("NEW-CONV-LATE", days=203)  # 120 + 12×7 = 204 观测
    late = synthesize_borrowed_reference(
        BorrowSynthesisRequest(
            target=late_target,
            candidates=(_context("SIM-CONV-LATE", base=1250.0, days=203),),
            as_of=_as_of(late_target.series),
            horizons=HORIZONS,
        ),
        orchestrator=ForecastOrchestrator(plugins={"naive": NaivePlugin()}),
    )
    assert early.convergence.borrow_weight == pytest.approx(0.80)
    assert late.convergence.borrow_weight == pytest.approx(0.20)
    assert late.convergence.own_weight == pytest.approx(0.80)
    assert early.reference_point is not None and late.reference_point is not None
    assert early.reference_point > late.reference_point > 1000.0


def test_threshold_jump_has_one_time_note_and_same_watermark() -> None:
    """阈值跳变：只在跨档当周出一次性说明，切换前后同水印。"""
    sizes = [120 + 7 * week for week in range(13)]
    previous: int | None = None
    notes: list[str] = []
    watermarks: list[str] = []
    for size in sizes:
        state = compute_convergence(size, previous_own_sample_size=previous)
        notes.append(state.threshold_note)
        watermarks.append(state.watermark)
        previous = size

    crossings = [
        index
        for index, (a, b) in enumerate(zip(sizes, sizes[1:], strict=False))
        if compute_convergence(b).step != compute_convergence(a).step
    ]
    assert len([note for note in notes if note]) == len(crossings)
    assert all(notes[index + 1] for index in crossings)
    jump_indices = {c + 1 for c in crossings}
    assert all(
        not note for index, note in enumerate(notes) if index not in jump_indices
    )
    assert "自身样本达到 140" in notes[crossings[0] + 1]
    assert "一次性说明" in notes[crossings[0] + 1]
    assert set(watermarks) == {REFERENCE_WATERMARK}

    # 单期查询：档位处给出跳变说明，首档不给。
    assert compute_convergence(120).threshold_note == ""
    assert "自身样本达到 140" in compute_convergence(141).threshold_note


def test_borrowed_reference_keeps_watermark_and_blocks_interval_wording() -> None:
    """借历史参考值带水印与人话原因，不出现 P10/P50/P90 正式区间措辞。"""
    target = _context("NEW-WATERMARK")
    result = synthesize_borrowed_reference(
        BorrowSynthesisRequest(
            target=target,
            candidates=(_context("SIM-WATERMARK", base=1250.0),),
            as_of=_as_of(target.series),
            horizons=HORIZONS,
        ),
        orchestrator=ForecastOrchestrator(plugins={"naive": NaivePlugin()}),
    )
    payload = result.as_dict()
    assert payload["watermark"] == "参考值"
    assert payload["evidence_grade"] == EVIDENCE_HYPOTHESIS
    assert payload["upgrade_condition"] == REFERENCE_UPGRADE_CONDITION
    assert "历史仅 17 周" in payload["reason"]
    assert "不作承诺" in payload["reason"]
    assert "攒够" in payload["upgrade_condition"]
    assert not {"p10", "p50", "p90"} & set(payload)
    assert not {"p10", "p50", "p90"} & set(payload["source_note"])
    assert not {"p10", "p50", "p90"} & set(payload["convergence"])
    for text in (
        str(payload["reason"]),
        str(payload["upgrade_condition"]),
        str(payload["source_note"]["synthesis_method"]),
        str(payload["convergence"]["threshold_note"]),
    ):
        assert find_banned_wording(text) == ()
    assert find_banned_wording(str(result.fallback_reason)) == ()


def test_reference_point_comes_from_real_model_output() -> None:
    """固定插件输出 123.5：借历史链路的原样透出，证明是真实模型输出。"""
    target = _context("NEW-REAL")
    result = synthesize_borrowed_reference(
        BorrowSynthesisRequest(
            target=target,
            candidates=(_context("SIM-REAL", base=1250.0),),
            as_of=_as_of(target.series),
            horizons=HORIZONS,
        ),
        orchestrator=ForecastOrchestrator(plugins={"naive": _FixedPlugin()}),
    )
    assert result.reference_point == pytest.approx(123.5)
    assert result.own_reference == pytest.approx(123.5)


def test_a_and_c_tiers_not_routed_through_borrow_chain() -> None:
    """A/C 档不经借历史链路；三档条件与正式区间不变。"""
    formal = _series(420, series_id="A-FORMAL", extra=30)  # 60 周 / n=450
    formal_data = _run(formal)
    assert formal_data["references"] == []
    assert formal_data["min_history_rejected"] is False
    assert formal_data["points"][0]["p10"] is not None
    a_result = synthesize_borrowed_reference(
        BorrowSynthesisRequest(
            target=ProductContext(
                series=formal,
                category="CAT-A",
                price=18.4,
                attributes={"channel": "offline", "flavor": "grape"},
            ),
            candidates=(_context("SIM-A", base=1250.0),),
            as_of=_as_of(formal),
            horizons=HORIZONS,
        ),
        orchestrator=ForecastOrchestrator(plugins={"naive": NaivePlugin()}),
    )
    assert a_result.tier == "A"
    assert a_result.source_mark == SOURCE_MARK_OWN
    assert a_result.reference_point is None
    assert a_result.convergence.borrow_weight == pytest.approx(0.0)
    assert a_result.source_note.complete is False

    rejected = _series(3, series_id="C-REJECT", step_days=7)
    c_data = _run(rejected)
    assert c_data["min_history_rejected"] is True
    assert c_data["references"] == []
    assert all(row["point"] is None for row in c_data["points"])
    c_result = synthesize_borrowed_reference(
        BorrowSynthesisRequest(
            target=ProductContext(
                series=rejected,
                category="CAT-A",
                price=18.4,
                attributes={"channel": "offline", "flavor": "grape"},
            ),
            candidates=(_context("SIM-C", base=1250.0),),
            as_of=_as_of(rejected),
            horizons=HORIZONS,
        ),
        orchestrator=ForecastOrchestrator(plugins={"naive": NaivePlugin()}),
    )
    assert c_result.tier == "C"
    assert c_result.source_mark == SOURCE_MARK_OWN
    assert c_result.reference_point is None
    assert "3 周" in c_result.reason


def test_missing_source_items_honestly_fall_back_to_own() -> None:
    """无相似品 / 低于门槛 / 来源四项不全 → 仅自身参考值，不虚构来源。"""
    target = _context("NEW-NO-SIM")
    far = _context(
        "SIM-FAR",
        category="CAT-Z",
        price=18.4 * 4,
        base=1250.0,
        attributes={"channel": "online", "flavor": "lemon"},
    )
    result = synthesize_borrowed_reference(
        BorrowSynthesisRequest(
            target=target,
            candidates=(far,),
            as_of=_as_of(target.series),
            horizons=HORIZONS,
        ),
        orchestrator=ForecastOrchestrator(plugins={"naive": NaivePlugin()}),
    )
    assert result.has_borrowed is False
    assert result.source_mark == SOURCE_MARK_OWN
    assert result.source_note.complete is False
    assert result.source_note.similar_items == ()
    assert result.source_note.borrowed_interval == ()
    assert result.source_note.source_grade == NO_SIMILAR_SOURCE
    assert result.reference_point == result.own_reference
    assert result.own_reference is not None
    assert result.convergence.borrow_weight == pytest.approx(0.0)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
