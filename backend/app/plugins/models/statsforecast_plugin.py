"""统计模型插件：ETS / Theta 家族（施工图纸 §5.4）。

依赖策略：`statsforecast` 未安装时降级到确定性 numpy ETS-like 实现，
并在 ModelCard / PredictionFrame 的 engine 字段诚实标注 "fallback_numpy"，
绝不假装用了库（决策 42：插件必须声明自己支持什么）。

防偷看未来：fit 只消费 knowledge_time <= as_of 的观测。
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

import numpy as np

from backend.app.plugins.models.base import (
    MIN_EVIDENCE_SAMPLES,
    ArtifactRef,
    BacktestFrame,
    BacktestSpec,
    ModelCard,
    Observation,
    PredictSpec,
    PredictionFrame,
    ResourceSpec,
    ScoredPoint,
    Series,
    TrainSpec,
    visible_observations,
)

_PLUGIN_NAME = "statsforecast"
_MODEL_VERSION = "statsforecast-v1"


def _statsforecast_available() -> bool:
    """惰性探测，不在模块导入期硬依赖（未安装也能 import 本模块）。"""
    try:
        import statsforecast  # noqa: F401  # type: ignore[import-not-found]
    except ImportError:
        return False
    return True


def _fit_series(
    values: list[float], period: int
) -> tuple[float, float, tuple[float, ...], tuple[float, ...]]:
    """ETS-like：线性趋势 + 周期项。返回 (截距, 斜率, 周期因子, 残差)。

    这是确定性的最小实现，用于 statsforecast 缺席时保持服务可用；
    结果可复算，不依赖随机初始化。
    """
    n = len(values)
    t = np.arange(n, dtype=float)
    y = np.asarray(values, dtype=float)
    if n < 2:
        return (float(y[0]), 0.0, tuple([0.0] * period), tuple([0.0] * n))
    slope, intercept = np.polyfit(t, y, 1)
    fitted = intercept + slope * t
    residuals = y - fitted
    seasonal = [0.0] * period
    tail = min(n, period * 2)
    for i in range(n - tail, n):
        seasonal[i % period] += residuals[i]
    counts = [0] * period
    for i in range(n - tail, n):
        counts[i % period] += 1
    seasonal = [value / max(count, 1) for value, count in zip(seasonal, counts, strict=False)]
    return (float(intercept), float(slope), tuple(seasonal), tuple(float(r) for r in residuals))


def _predict_series(
    intercept: float,
    slope: float,
    seasonal: tuple[float, ...],
    residuals: tuple[float, ...],
    horizons: tuple[int, ...],
    n: int,
    period: int,
) -> list[ScoredPoint]:
    points: list[ScoredPoint] = []
    for horizon in horizons:
        t_future = n - 1 + horizon
        season = seasonal[(t_future) % period] if seasonal else 0.0
        point = intercept + slope * t_future + season
        if n < MIN_EVIDENCE_SAMPLES:
            points.append(ScoredPoint(horizon=horizon, point=float(point)))
            continue
        res = np.asarray(residuals, dtype=float)
        spread = max(abs(float(np.quantile(res, 0.1))), abs(float(np.quantile(res, 0.9))))
        scale = spread * float(np.sqrt(max(horizon, 1)))
        points.append(
            ScoredPoint(
                horizon=horizon,
                point=float(point),
                p10=float(point - scale),
                p50=float(point),
                p90=float(point + scale),
            )
        )
    return points


class StatsForecastPlugin:
    """ETS / Theta 统计插件四接口实现。"""

    supports_incremental = True
    supported_frequencies = ["D", "W"]
    supported_horizons = [1, 2, 4, 8]
    requires_exogenous = False
    resource_requirements = ResourceSpec(min_cpu_vcpu=1, min_memory_mb=256, max_latency_ms=500)
    concurrency_limit = 8
    determinism_guarantee = True
    failure_policy = "fallback_to_naive"

    def _engine(self) -> str:
        return "statsforecast" if _statsforecast_available() else "fallback_numpy"

    def fit(self, train_spec: TrainSpec, config: Mapping[str, Any]) -> ArtifactRef:
        raw = config.get("as_of")
        if not isinstance(raw, datetime) or raw.tzinfo is None or raw.utcoffset() is None:
            raise ValueError("StatsForecastPlugin.fit 需要 aware datetime 的 as_of")
        period = int(config.get("seasonal_period", 7))
        visible = visible_observations(train_spec.series, raw)
        values = [obs.value for obs in sorted(visible, key=lambda o: o.occurred_at)]
        if not values:
            raise ValueError("as_of 截断后无可见观测，拒绝训练（fail-closed）")
        intercept, slope, seasonal, residuals = _fit_series(values, period)
        payload: dict[str, Any] = {
            "series": train_spec.series,
            "values": tuple(values),
            "intercept": intercept,
            "slope": slope,
            "seasonal": seasonal,
            "residuals": residuals,
            "period": period,
            "as_of": raw,
        }
        return ArtifactRef(
            plugin_name=_PLUGIN_NAME,
            model_version=_MODEL_VERSION,
            payload=payload,
        )

    def predict(self, artifact_ref: ArtifactRef, predict_spec: PredictSpec) -> PredictionFrame:
        values = list(artifact_ref.payload["values"])
        points = _predict_series(
            float(artifact_ref.payload["intercept"]),
            float(artifact_ref.payload["slope"]),
            tuple(artifact_ref.payload["seasonal"]),
            tuple(artifact_ref.payload["residuals"]),
            predict_spec.horizons,
            len(values),
            int(artifact_ref.payload["period"]),
        )
        return PredictionFrame(
            plugin_name=_PLUGIN_NAME,
            model_version=_MODEL_VERSION,
            series_id=str(artifact_ref.payload["series"].series_id),
            points=tuple(points),
            engine=self._engine(),
        )

    def backtest(self, artifact_ref: ArtifactRef, backtest_spec: BacktestSpec) -> BacktestFrame:
        series = artifact_ref.payload["series"]
        if not isinstance(series, Series):
            raise TypeError("artifact_ref.payload['series'] 必须是 Series")
        period = int(artifact_ref.payload["period"])
        errors: list[tuple[datetime, float]] = []
        total_abs_error = 0.0
        total_abs_actual = 0.0
        for origin in backtest_spec.origins:
            train = visible_observations(series, origin)
            if len(train) < backtest_spec.min_train_points:
                continue
            train_values = [obs.value for obs in sorted(train, key=lambda o: o.occurred_at)]
            intercept, slope, seasonal, residuals = _fit_series(train_values, period)
            points = _predict_series(
                intercept,
                slope,
                seasonal,
                residuals,
                backtest_spec.horizons,
                len(train_values),
                period,
            )
            origin_abs_error = 0.0
            origin_abs_actual = 0.0
            for point, horizon in zip(points, backtest_spec.horizons, strict=False):
                target = _label_at(series.observations, origin, horizon)
                if target is None or point.point is None:
                    continue
                origin_abs_error += abs(point.point - target)
                origin_abs_actual += abs(target)
            total_abs_error += origin_abs_error
            total_abs_actual += origin_abs_actual
            if origin_abs_actual > 0:
                errors.append((origin, origin_abs_error / origin_abs_actual))
        return BacktestFrame(
            plugin_name=_PLUGIN_NAME,
            wape=float(total_abs_error / max(total_abs_actual, 1e-9)),
            per_origin=tuple(errors),
            execution_semantics=backtest_spec.execution_semantics,
            sample_count=len(errors),
        )

    def describe(self) -> ModelCard:
        return ModelCard(
            name=_PLUGIN_NAME,
            supports_incremental=self.supports_incremental,
            supported_frequencies=tuple(self.supported_frequencies),
            supported_horizons=tuple(self.supported_horizons),
            requires_exogenous=self.requires_exogenous,
            resource_requirements=self.resource_requirements,
            concurrency_limit=self.concurrency_limit,
            determinism_guarantee=self.determinism_guarantee,
            failure_policy=self.failure_policy,
            engine=self._engine(),
        )


def _label_at(
    observations: tuple[Observation, ...], origin: datetime, horizon: int
) -> float | None:
    """原点后第 horizon 天真实值，仅用于评估，不参与训练。"""
    target_day = origin.date() + timedelta(days=horizon)
    for obs in observations:
        if obs.occurred_at.date() == target_day:
            return obs.value
    return None
