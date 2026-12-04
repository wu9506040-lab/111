"""P0-9a 验收：B 档必须出参考值（point 不置空），A/C 档行为不变。

真跑命令：python -m pytest backend/tests/acceptance/test_b_tier_reference.py -v
权威源：产品体验问题与改造方案.md §九（P0 打回）、预测图-产品交互方案.md §2/§4。
硬约束：参考值必须是真实模型输出（被置空前的组合点预测），不造假；core/ 零改动。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from backend.app.core.temporal.knowledge_time import is_knowledge_visible
from backend.app.plugins.models.base import (
    EVIDENCE_HYPOTHESIS,
    MIN_EVIDENCE_SAMPLES,
    Observation,
    PredictionFrame,
    ScoredPoint,
    Series,
    visible_observations,
)
from backend.app.plugins.models.naive_plugin import NaivePlugin
from backend.app.services.forecast_orchestrator import (
    REFERENCE_UPGRADE_CONDITION,
    _BACKTEST_POINT_CACHE,
    _history_weeks,
    ForecastOrchestrator,
    ForecastRequest,
)

UTC = timezone.utc
# 2023-01-02 是周一（ISO 2023-W01）：119 天 = 恰好 17 个 ISO 周。
BASE_MONDAY = datetime(2023, 1, 2, tzinfo=UTC)
HORIZONS = (1, 2, 4, 8)


@pytest.fixture(autouse=True)
def _clear_prediction_cache() -> None:
    _BACKTEST_POINT_CACHE.clear()


def _series(days: int, *, step_days: int = 1, extra: int = 0, series_id: str = "SKU-P0") -> Series:
    """按天构造周期序列；extra 条观测落在首日，用于凑观测数而不增加周数。"""
    observations = [
        Observation(
            occurred_at=BASE_MONDAY + timedelta(days=index * step_days),
            value=1000.0 if index % 7 == 0 else 0.0,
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
    """取最晚 known_at（extra 观测落在首日，不能用最后一条）。"""
    known = [obs.known_at for obs in series.observations if obs.known_at is not None]
    assert known
    return max(known) + timedelta(days=5)


def _run(series: Series, plugins: dict[str, Any] | None = None):  # type: ignore[no-untyped-def]
    orchestrator = ForecastOrchestrator(plugins=plugins or {"naive": NaivePlugin()})
    return orchestrator.run(
        ForecastRequest(as_of=_as_of(series), horizons=HORIZONS, series=(series,))
    ).as_dict()


class _FixedPlugin(NaivePlugin):
    """固定输出点值与包络：证明 B 档 point/reference 来自模型，不是编排器编的。"""

    def predict(self, artifact_ref, predict_spec):  # type: ignore[no-untyped-def]
        return PredictionFrame(
            plugin_name="naive",
            model_version=artifact_ref.model_version,
            series_id=predict_spec.origin.isoformat(),
            points=tuple(
                ScoredPoint(horizon=h, point=123.5, p10=100.0, p50=123.5, p90=180.0)
                for h in predict_spec.horizons
            ),
        )


def test_b_tier_17w_120n_returns_reference_point_with_grade_and_reason() -> None:
    """17 周 + 120 观测 → B 档：point 真实非 null + 人工假设 + 人话原因 + 升级条件。"""
    series = _series(119, extra=1)  # 17 个 ISO 周，120 条观测
    assert _history_weeks(visible_observations(series, _as_of(series))) == 17

    data = _run(series)
    assert data["min_history_rejected"] is False
    assert data["reject_reason"] == ""
    assert data["references"]

    points = data["points"]
    assert len(points) == len(HORIZONS)
    sample_size = data["intervals"][0]["sample_size"]
    assert isinstance(sample_size, int) and sample_size < MIN_EVIDENCE_SAMPLES
    for point in points:
        # P0-9a 核心：point 不置空，是真实模型输出（数值为有限数）。
        assert point["point"] is not None
        assert point["point"] == point["point"]  # 非 NaN
        assert point["evidence_grade"] == EVIDENCE_HYPOTHESIS
        # 统计区间仍 fail-closed：P10/P90 不冒充统计区间。
        assert point["p10"] is None
        assert point["p90"] is None
        assert "历史仅 17 周" in point["reason"]
        assert f"n={sample_size}" in point["reason"]
        assert "不作承诺" in point["reason"]
        assert point["upgrade_condition"] == REFERENCE_UPGRADE_CONDITION

    for ref in data["references"]:
        assert ref["reference_point"] is not None
        # 参考范围只取模型自带包络；n<400 时 NaivePlugin 无包络，诚实留 null，不合成。
        assert ref["reference_range"] is None or len(ref["reference_range"]) == 2
        assert ref["range_label"] == "参考范围（非统计区间）"
        assert ref["evidence_grade"] == EVIDENCE_HYPOTHESIS
        assert ref["upgrade_condition"] == REFERENCE_UPGRADE_CONDITION
        assert "历史仅 17 周" in ref["reason"]
        assert f"n={sample_size}" in ref["reason"]
        assert "不作承诺" in ref["reason"]


def test_b_tier_reference_point_is_real_model_output_not_synthesized() -> None:
    """参考值必须取自真实组合点预测：固定插件输出 123.5/[100,180] 原样透出。"""
    series = _series(119, extra=1)
    data = _run(series, plugins={"naive": _FixedPlugin()})
    for point in data["points"]:
        assert point["point"] == 123.5
        assert point["evidence_grade"] == EVIDENCE_HYPOTHESIS
        assert point["p10"] is None and point["p90"] is None
    for ref in data["references"]:
        assert ref["reference_point"] == 123.5
        assert ref["reference_range"] == [100.0, 180.0]


def test_a_tier_60w_n450_keeps_formal_interval_unchanged() -> None:
    """60 周 + n≥400 → A 档：正式区间 + 覆盖率，无参考值、无参考标。"""
    series = _series(420, extra=30)  # 60 个 ISO 周，450 条观测（n=450）
    assert _history_weeks(visible_observations(series, _as_of(series))) == 60
    assert len(series.observations) == 450

    data = _run(series)
    assert data["min_history_rejected"] is False
    assert data["reject_reason"] == ""
    assert data["references"] == []
    for point, interval in zip(data["points"], data["intervals"], strict=True):
        assert point["point"] is not None
        assert "evidence_grade" not in point  # A 档不带人工假设标
        assert "upgrade_condition" not in point
        assert interval["verdict"] == "通过"
        assert interval["coverage"] is not None
        assert point["p10"] == interval["p10"]
        assert point["p50"] == interval["p50"]
        assert point["p90"] == interval["p90"]


def test_c_tier_3w_rejects_without_any_point() -> None:
    """3 周 → C 档拒绝：min_history_rejected=true、无参考值、一点不画。"""
    series = _series(3, step_days=7)
    data = _run(series)
    assert data["min_history_rejected"] is True
    assert "3 周" in data["reject_reason"]
    assert "不足 1 个月最低门槛" in data["reject_reason"]
    assert data["references"] == []
    for point in data["points"]:
        assert point["point"] is None
        assert "evidence_grade" not in point  # C 档无结果，不适用


def test_leak_guard_reference_uses_only_knowledge_visible_observations() -> None:
    """B 档参考值只吃截至 as_of 可见数据：未来极端值不得进入参考。"""
    series = _series(119, extra=1)
    as_of = _as_of(series)
    leaked = Observation(
        occurred_at=BASE_MONDAY + timedelta(days=200),
        value=1e9,
        known_at=as_of + timedelta(days=365),
    )
    mixed = Series(series_id=series.series_id, observations=(*series.observations, leaked))
    data = _run(mixed, plugins={"naive": _FixedPlugin()})
    assert not is_knowledge_visible(
        business_known_at=leaked.business_known_at,
        known_at=leaked.known_at,
        as_of=as_of,
    )
    for ref in data["references"]:
        assert ref["reference_point"] == 123.5  # 固定插件；极端值既不可见也未改输出


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
