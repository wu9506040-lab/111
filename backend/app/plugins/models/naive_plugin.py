"""永远陪练的朴素基线插件（施工图纸 §5.4 决策 40 / §5.5）。

Naive / Seasonal Naive 常驻系统：任何模型必须打败它才允许上线。
插件崩溃时 worker 降级到本插件（决策 43），故本实现不依赖任何第三方算法库。

防偷看未来：fit 只消费 knowledge_time <= as_of 的观测（T01 口径），
回测的「未来观测」只作评估标签，绝不进入训练输入。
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

_PLUGIN_NAME = "naive"
_MODEL_VERSION = "naive-v1"


def _as_of_from_config(config: Mapping[str, Any]) -> datetime:
    """as_of 必填，缺即拒绝（fail-closed，不允许默认取全量数据）。"""
    raw = config.get("as_of")
    if not isinstance(raw, datetime):
        raise ValueError("NaivePlugin.fit 需要 aware datetime 类型的 as_of")
    if raw.tzinfo is None or raw.utcoffset() is None:
        raise ValueError("as_of 必须是 aware datetime，禁止 naive")
    return raw


def _seasonal_value(values: list[float], period: int, horizon: int) -> float:
    """季节性朴素：第 h 步取最近一个同周期位置的值。"""
    if len(values) <= period:
        return values[-1]
    offset = (horizon - 1) % period
    return values[-period + offset]


def _quantiles(residuals: list[float], point: float, horizon: int) -> tuple[float, float, float]:
    """用残差分位数做朴素区间；样本不足时调用方负责置 None。"""
    if not residuals:
        return (point, point, point)
    q10 = float(np.quantile(np.asarray(residuals, dtype=float), 0.1))
    q90 = float(np.quantile(np.asarray(residuals, dtype=float), 0.9))
    scale = float(np.sqrt(max(horizon, 1)))
    spread = max(abs(q10), abs(q90))
    return (point - spread * scale, point, point + spread * scale)


class NaivePlugin:
    """Naive / Seasonal Naive 基线，四接口实现。"""

    supports_incremental = True
    supported_frequencies = ["D", "W"]
    supported_horizons = [1, 2, 4, 8]
    requires_exogenous = False
    resource_requirements = ResourceSpec(min_cpu_vcpu=1, min_memory_mb=64, max_latency_ms=50)
    concurrency_limit = 16
    determinism_guarantee = True
    failure_policy = "fallback_to_self"

    def fit(self, train_spec: TrainSpec, config: Mapping[str, Any]) -> ArtifactRef:
        as_of = _as_of_from_config(config)
        period = int(config.get("seasonal_period", 7))
        visible = visible_observations(train_spec.series, as_of)
        values = [obs.value for obs in sorted(visible, key=lambda o: o.occurred_at)]
        if not values:
            raise ValueError("as_of 截断后无可见观测，拒绝训练（fail-closed）")
        residuals = [
            values[i] - values[i - 1]
            for i in range(1, len(values))
            if np.isfinite(values[i]) and np.isfinite(values[i - 1])
        ]
        payload: dict[str, Any] = {
            "series": train_spec.series,
            "values": tuple(values),
            "residuals": tuple(residuals),
            "period": period,
            "as_of": as_of,
        }
        return ArtifactRef(plugin_name=_PLUGIN_NAME, model_version=_MODEL_VERSION, payload=payload)

    def predict(self, artifact_ref: ArtifactRef, predict_spec: PredictSpec) -> PredictionFrame:
        values = list(artifact_ref.payload["values"])
        residuals = list(artifact_ref.payload["residuals"])
        period = int(artifact_ref.payload["period"])
        sample_count = len(values)
        points: list[ScoredPoint] = []
        for horizon in predict_spec.horizons:
            point = _seasonal_value(values, period, horizon)
            p10, p50, p90 = _quantiles(residuals, point, horizon)
            if sample_count < MIN_EVIDENCE_SAMPLES:
                # 承重墙：证据不足时不出数字位，分位数与覆盖率由编排器置 None。
                points.append(ScoredPoint(horizon=horizon, point=point))
            else:
                points.append(
                    ScoredPoint(horizon=horizon, point=point, p10=p10, p50=p50, p90=p90)
                )
        return PredictionFrame(
            plugin_name=_PLUGIN_NAME,
            model_version=_MODEL_VERSION,
            series_id=str(artifact_ref.payload["series"].series_id),
            points=tuple(points),
            engine="native",
        )

    def backtest(self, artifact_ref: ArtifactRef, backtest_spec: BacktestSpec) -> BacktestFrame:
        series = artifact_ref.payload["series"]
        if not isinstance(series, Series):
            raise TypeError("artifact_ref.payload['series'] 必须是 Series")
        period = int(artifact_ref.payload["period"])
        errors: list[tuple[datetime, float]] = []
        abs_error = 0.0
        abs_actual = 0.0
        for origin in backtest_spec.origins:
            train = visible_observations(series, origin)
            if len(train) < backtest_spec.min_train_points:
                continue
            train_values = [obs.value for obs in sorted(train, key=lambda o: o.occurred_at)]
            residuals = [train_values[i] - train_values[i - 1] for i in range(1, len(train_values))]
            artifact = ArtifactRef(
                plugin_name=_PLUGIN_NAME,
                model_version=_MODEL_VERSION,
                payload={
                    "series": series,
                    "values": tuple(train_values),
                    "residuals": tuple(residuals),
                    "period": period,
                    "as_of": origin,
                },
            )
            pred_frame = self.predict(
                artifact,
                PredictSpec(horizons=backtest_spec.horizons, origin=origin),
            )
            # 未来观测只作评估标签：不进入 fit / predict 的任何输入。
            origin_abs_error = 0.0
            origin_abs_actual = 0.0
            for point, horizon in zip(
                pred_frame.points, backtest_spec.horizons, strict=False
            ):
                target = _label_at(series.observations, origin, horizon)
                if target is None or point.point is None:
                    continue
                origin_abs_error += abs(point.point - target)
                origin_abs_actual += abs(target)
            abs_error += origin_abs_error
            abs_actual += origin_abs_actual
            if origin_abs_actual > 0:
                errors.append((origin, origin_abs_error / origin_abs_actual))
        wape = abs_error / max(abs_actual, 1e-9)
        return BacktestFrame(
            plugin_name=_PLUGIN_NAME,
            wape=float(wape),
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
            engine="native",
        )


def _label_at(
    observations: tuple[Observation, ...], origin: datetime, horizon: int
) -> float | None:
    """取原点后第 horizon 天的真实值作评估标签（仅评估用，不进训练）。"""
    target_day = origin.date() + timedelta(days=horizon)
    for obs in observations:
        if obs.occurred_at.date() == target_day:
            return obs.value
    return None
