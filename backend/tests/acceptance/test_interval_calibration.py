"""区间校准修复验收：用回测误差替代相邻日差分（prediction - actual）。

真跑命令：python -m pytest backend/tests/acceptance/test_interval_calibration.py -v
承重墙：n<400 fail-closed；不泄漏未来；core/calibrate_interval 不改动。
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import cast

import numpy as np
import pytest

from backend.app.core.routing.combination import calibrate_interval
from backend.app.plugins.models.base import (
    MIN_EVIDENCE_SAMPLES,
    Observation,
    PredictionFrame,
    ScoredPoint,
    Series,
    visible_observations,
)
from backend.app.plugins.models.naive_plugin import NaivePlugin
from backend.app.services.forecast_orchestrator import (
    _BACKTEST_POINT_CACHE,
    ForecastOrchestrator,
    ForecastRequest,
    _calibration_origins,
)

UTC = timezone.utc
BASE = datetime(2023, 1, 1, tzinfo=UTC)
HORIZONS = (1, 2, 4, 8)


@pytest.fixture(autouse=True)
def _clear_prediction_cache() -> None:
    """测试间隔离进程内回测预测缓存，避免自定义插件串味。"""
    _BACKTEST_POINT_CACHE.clear()


def _periodic_series(count: int, amplitude: float = 1000.0) -> Series:
    """周周期序列：相邻日差分 ±1000，但季节朴素在 h=1/2/4/8 上预测精确。"""
    observations = tuple(
        Observation(
            occurred_at=BASE + timedelta(days=index),
            value=amplitude if index % 7 == 0 else 0.0,
            known_at=BASE + timedelta(days=index),
        )
        for index in range(count)
    )
    return Series(series_id="PERIODIC", observations=observations)


def _as_of(series: Series) -> datetime:
    known = series.observations[-1].known_at
    assert known is not None
    return known + timedelta(days=5)


def _width(interval: dict[str, object]) -> float:
    """区间宽度；证据不足时不存在数字位，调用方需先断言 verdict。"""
    low = interval["p10"]
    high = interval["p90"]
    assert low is not None and high is not None
    return cast(float, high) - cast(float, low)


class _BiasedNaivePlugin(NaivePlugin):
    """测试插件：在精确季节预测上叠加已知的 horizon 偏差，用于验证误差来源与按 h 分组。"""

    def __init__(self, bias_by_h: Mapping[int, float]) -> None:
        self._bias_by_h = dict(bias_by_h)

    def predict(self, artifact_ref, predict_spec):  # type: ignore[no-untyped-def]
        frame = super().predict(artifact_ref, predict_spec)
        points = tuple(
            ScoredPoint(
                horizon=point.horizon,
                point=(
                    None
                    if point.point is None
                    else point.point + self._bias_by_h.get(point.horizon, 0.0)
                ),
            )
            for point in frame.points
        )
        return PredictionFrame(
            plugin_name="naive",
            model_version=frame.model_version,
            series_id=frame.series_id,
            points=points,
            engine=frame.engine,
        )


class _SpreadBiasedPlugin(NaivePlugin):
    """测试插件：误差幅度随 horizon 放大（每原点不同），用于验证按 h 分组的区间宽度。"""

    def __init__(self, amplitude_by_h: Mapping[int, float]) -> None:
        self._amplitude_by_h = dict(amplitude_by_h)

    def predict(self, artifact_ref, predict_spec):  # type: ignore[no-untyped-def]
        frame = super().predict(artifact_ref, predict_spec)
        phase = predict_spec.origin.toordinal() % 5 - 2
        points = tuple(
            ScoredPoint(
                horizon=point.horizon,
                point=(
                    None
                    if point.point is None
                    else point.point + self._amplitude_by_h.get(point.horizon, 0.0) * phase
                ),
            )
            for point in frame.points
        )
        return PredictionFrame(
            plugin_name="naive",
            model_version=frame.model_version,
            series_id=frame.series_id,
            points=points,
            engine=frame.engine,
        )


def test_errors_are_prediction_minus_actual_grouped_by_horizon() -> None:
    """回测误差 = 预测 - 实际，按 h 分组；不是相邻日差分。"""
    series = _periodic_series(900)
    bias = {1: 2.0, 2: 4.0, 4: 8.0, 8: 16.0}
    orchestrator = ForecastOrchestrator(
        plugins={"naive": _BiasedNaivePlugin(bias)}
    )
    origins = _calibration_origins(series, _as_of(series), HORIZONS)
    errors_by_h = orchestrator._collect_backtest_errors_by_h(
        series,
        visible_observations(series, _as_of(series)),
        origins,
        HORIZONS,
        ("naive",),
        {"naive": 1.0},
    )
    for horizon in HORIZONS:
        values = np.asarray(errors_by_h[horizon], dtype=float)
        assert values.size >= MIN_EVIDENCE_SAMPLES
        # 预测精确 + 已知偏差 → 误差恰为偏差；差分是 ±1000，绝不可能得到该值。
        assert np.allclose(values, bias[horizon], atol=1e-9)


def test_interval_widths_differ_by_horizon() -> None:
    """同一编排器下 h 不同，区间不同；误差越大的 h 区间越宽。"""
    series = _periodic_series(900)
    orchestrator = ForecastOrchestrator(
        plugins={"naive": _SpreadBiasedPlugin({1: 1.0, 2: 2.0, 4: 4.0, 8: 8.0})}
    )
    errors_by_h = orchestrator._collect_backtest_errors_by_h(
        series,
        visible_observations(series, _as_of(series)),
        _calibration_origins(series, _as_of(series), HORIZONS),
        HORIZONS,
        ("naive",),
        {"naive": 1.0},
    )
    widths: dict[int, float] = {}
    for horizon in HORIZONS:
        residuals = errors_by_h[horizon]
        interval = calibrate_interval(
            series_id=series.series_id,
            horizon=horizon,
            point=100.0,
            residuals=residuals,
            sample_size=len(residuals),
        )
        assert interval.verdict == "通过"
        assert interval.p10 is not None and interval.p90 is not None
        widths[horizon] = interval.p90 - interval.p10
    assert widths[8] > widths[4] > widths[2] > widths[1]


def test_run_uses_calibrated_interval_not_plugin_difference_quantiles() -> None:
    """端到端：对外 P10/P90 取回测误差校准结果，不是插件基于差分的宽分位数。"""
    series = _periodic_series(900)  # 差分 ±1000
    result = ForecastOrchestrator(plugins={"naive": NaivePlugin()}).run(
        ForecastRequest(as_of=_as_of(series), horizons=HORIZONS, series=(series,))
    )
    assert result.verdict == "通过"
    assert len(result.points) == len(result.intervals) == len(HORIZONS)
    for point, interval in zip(result.points, result.intervals, strict=True):
        assert interval["verdict"] == "通过"
        assert cast(int, interval["sample_size"]) >= MIN_EVIDENCE_SAMPLES
        width = _width(interval)
        assert width < 1.0  # 回测误差≈0；差分口径会是 2000
        # points 对外暴露的区间必须与校准结果一致，不再暴露插件差分分位数。
        assert point["p10"] == interval["p10"]
        assert point["p50"] == point["point"]
        assert point["p90"] == interval["p90"]


def test_below_400_stays_fail_closed() -> None:
    """样本不足仍 fail-closed：不出数字位，承重墙不破。"""
    series = _periodic_series(400)
    result = ForecastOrchestrator(plugins={"naive": NaivePlugin()}).run(
        ForecastRequest(as_of=_as_of(series), horizons=HORIZONS, series=(series,))
    )
    assert result.intervals
    for point, interval in zip(result.points, result.intervals, strict=True):
        assert interval["verdict"] == "证据不足"
        assert cast(int, interval["sample_size"]) < MIN_EVIDENCE_SAMPLES
        for key in ("p10", "p50", "p90", "coverage"):
            assert interval[key] is None
        for key in ("p10", "p50", "p90"):
            assert point[key] is None


def test_no_future_leak_in_calibration() -> None:
    """回测原点与评估标签都不越过 as_of：不可见的极端未来值不得进入校准。"""
    series = _periodic_series(900)
    observations = list(series.observations)
    # 在第 400 天插入一条同日但 knowledge_time 晚于 as_of 的极端值（不可见）。
    hidden_day = BASE + timedelta(days=400)
    observations.append(
        Observation(
            occurred_at=hidden_day,
            value=1e9,
            known_at=_as_of(series) + timedelta(days=365),
        )
    )
    leaky = Series(series_id=series.series_id, observations=tuple(observations))
    as_of = _as_of(series)
    visible = visible_observations(leaky, as_of)
    assert len(visible) == 900  # 极端值不可见

    origins = _calibration_origins(leaky, as_of, HORIZONS)
    last_visible_day = visible[-1].occurred_at.date()
    assert origins
    for origin in origins:
        # 原点 + 最大期限仍落在可见窗口内，标签不可能来自 as_of 之后。
        assert origin.date() + timedelta(days=max(HORIZONS)) <= last_visible_day

    result = ForecastOrchestrator(plugins={"naive": NaivePlugin()}).run(
        ForecastRequest(as_of=as_of, horizons=HORIZONS, series=(leaky,))
    )
    for interval in result.intervals:
        assert interval["verdict"] == "通过"
        assert _width(interval) < 1.0  # 1e9 若泄漏，区间必然爆炸


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
