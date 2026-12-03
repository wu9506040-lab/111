"""LightGBM 插件：多序列共享学习 + 分位数回归 + SHAP 输入准备（施工图纸 §5.4/§5.5）。

- 点预测用 quantile alpha=0.5；区间用 alpha=0.1 / 0.9。
- `shap_input()` 只准备特征名 + 对齐矩阵，SHAP 解释本身由 T04 完成。
- 依赖缺失或训练失败时降级到朴素预测，engine 字段诚实标注 "fallback_naive"
  （决策 43：插件崩溃不得中断预测服务）。
- fit 只消费 knowledge_time <= as_of 的观测，杜绝偷看未来。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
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
    ShapInput,
    TrainSpec,
    visible_observations,
)

_PLUGIN_NAME = "lightgbm"
_MODEL_VERSION = "lightgbm-v1"
_MAX_EXOGENOUS = 16


def _feature_names(observations: Sequence[Observation]) -> tuple[str, ...]:
    exo: set[str] = set()
    for obs in observations:
        exo.update(obs.exogenous.keys())
    ordered = sorted(exo)[:_MAX_EXOGENOUS]
    return ("lag1", "lag2", "lag7", "roll7", "dow", "trend", *(f"exo_{name}" for name in ordered))


def _build_matrix(
    observations: Sequence[Observation], names: tuple[str, ...]
) -> tuple[np.ndarray, np.ndarray]:
    """构造 (X, y)：用 i 时刻特征预测 i+1 时刻取值。"""
    rows: list[list[float]] = []
    labels: list[float] = []
    n = len(observations)
    for i in range(n):
        if not np.isfinite(observations[i].value):
            continue
        history = [observations[j].value for j in range(max(0, i - 7), i)]
        lag1 = observations[i - 1].value if i >= 1 else observations[i].value
        lag2 = observations[i - 2].value if i >= 2 else lag1
        lag7 = (
            observations[i - 7].value
            if i >= 7
            else (sum(history) / len(history) if history else lag1)
        )
        roll7 = sum(history) / len(history) if history else lag1
        row: list[float] = [
            float(lag1),
            float(lag2),
            float(lag7),
            float(roll7),
            float(observations[i].occurred_at.weekday()),
            float(i) / max(n, 1),
        ]
        for name in names:
            if not name.startswith("exo_"):
                continue
            key = name.removeprefix("exo_")
            row.append(float(observations[i].exogenous.get(key, 0.0)))
        rows.append(row)
        labels.append(float(observations[i].value))
    if not rows:
        return (np.empty((0, len(names))), np.empty((0,)))
    return (np.asarray(rows, dtype=float), np.asarray(labels, dtype=float))


def _train_quantile_models(x: np.ndarray, y: np.ndarray) -> dict[str, Any]:
    """训练三个分位数模型；任一失败向上抛，由调用方降级。"""
    import lightgbm as lgb

    models: dict[str, Any] = {}
    dataset = lgb.Dataset(x, label=y, free_raw_data=False)
    for alpha in (0.1, 0.5, 0.9):
        params: dict[str, Any] = {
            "objective": "quantile",
            "alpha": alpha,
            "learning_rate": 0.1,
            "num_leaves": 7,
            "min_data_in_leaf": 5,
            "verbosity": -1,
            "seed": 20261202,
            "deterministic": True,
            "num_threads": 1,
        }
        models[str(alpha)] = lgb.train(params, dataset, num_boost_round=40)
    return models


def _naive_points(values: list[float], horizons: tuple[int, ...]) -> list[ScoredPoint]:
    last = values[-1]
    residuals = [values[i] - values[i - 1] for i in range(1, len(values))]
    if residuals:
        arr = np.asarray(residuals, dtype=float)
        spread = max(abs(float(np.quantile(arr, 0.1))), abs(float(np.quantile(arr, 0.9))))
    else:
        spread = 0.0
    points: list[ScoredPoint] = []
    for horizon in horizons:
        point = last
        if len(values) < MIN_EVIDENCE_SAMPLES:
            points.append(ScoredPoint(horizon=horizon, point=float(point)))
        else:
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


class LightGBMPlugin:
    """LightGBM 插件四接口实现。"""

    supports_incremental = True
    supported_frequencies = ["D", "W"]
    supported_horizons = [1, 2, 4, 8]
    requires_exogenous = True
    resource_requirements = ResourceSpec(min_cpu_vcpu=2, min_memory_mb=512, max_latency_ms=2000)
    concurrency_limit = 4
    determinism_guarantee = True
    failure_policy = "fallback_to_naive"

    def fit(self, train_spec: TrainSpec, config: Mapping[str, Any]) -> ArtifactRef:
        raw = config.get("as_of")
        if not isinstance(raw, datetime) or raw.tzinfo is None or raw.utcoffset() is None:
            raise ValueError("LightGBMPlugin.fit 需要 aware datetime 的 as_of")
        visible = visible_observations(train_spec.series, raw)
        values = [obs.value for obs in sorted(visible, key=lambda o: o.occurred_at)]
        if not values:
            raise ValueError("as_of 截断后无可见观测，拒绝训练（fail-closed）")
        names = _feature_names(visible)
        x, y = _build_matrix(visible, names)
        engine = "native"
        models: dict[str, Any] = {}
        if len(y) >= 12:
            try:
                models = _train_quantile_models(x, y)
            except Exception:  # noqa: BLE001 -- 插件崩溃降级是承重墙（决策 43），必须兜住
                engine = "fallback_naive"
        else:
            engine = "fallback_naive"
        payload: dict[str, Any] = {
            "series": train_spec.series,
            "observations": visible,
            "values": tuple(values),
            "feature_names": names,
            "train_matrix": tuple(tuple(float(v) for v in row) for row in x),
            "models": models,
            "engine": engine,
            "as_of": raw,
        }
        return ArtifactRef(
            plugin_name=_PLUGIN_NAME,
            model_version=_MODEL_VERSION,
            payload=payload,
        )

    def predict(self, artifact_ref: ArtifactRef, predict_spec: PredictSpec) -> PredictionFrame:
        values = list(artifact_ref.payload["values"])
        engine = str(artifact_ref.payload["engine"])
        models: dict[str, Any] = artifact_ref.payload["models"]
        names = tuple(artifact_ref.payload["feature_names"])
        observations = artifact_ref.payload["observations"]
        if not isinstance(observations, tuple):
            raise TypeError("artifact_ref.payload['observations'] 必须是 tuple")
        x, _ = _build_matrix(observations, names)
        points: list[ScoredPoint] = []
        if engine == "native" and x.shape[0] > 0:
            row = x[-1].reshape(1, -1)
            for index, horizon in enumerate(predict_spec.horizons):
                forecast_row = row.copy()
                forecast_row[0, 4] = float((predict_spec.origin.weekday() + horizon) % 7)
                if index < len(predict_spec.future_exogenous):
                    future = predict_spec.future_exogenous[index]
                    for col, name in enumerate(names):
                        if col >= 6 and name.startswith("exo_"):
                            forecast_row[0, col] = float(
                                future.get(name.removeprefix("exo_"), 0.0)
                            )
                p10 = float(models["0.1"].predict(forecast_row)[0])
                p50 = float(models["0.5"].predict(forecast_row)[0])
                p90 = float(models["0.9"].predict(forecast_row)[0])
                if len(values) < MIN_EVIDENCE_SAMPLES:
                    points.append(ScoredPoint(horizon=horizon, point=p50))
                else:
                    points.append(
                        ScoredPoint(
                            horizon=horizon,
                            point=p50,
                            p10=min(p10, p50),
                            p50=p50,
                            p90=max(p90, p50),
                        )
                    )
        else:
            points = _naive_points(values, predict_spec.horizons)
        matrix = tuple(tuple(float(v) for v in row) for row in x)
        return PredictionFrame(
            plugin_name=_PLUGIN_NAME,
            model_version=_MODEL_VERSION,
            series_id=str(artifact_ref.payload["series"].series_id),
            points=tuple(points),
            shap_input=ShapInput(feature_names=names, matrix=matrix),
            engine=engine,
        )

    def backtest(self, artifact_ref: ArtifactRef, backtest_spec: BacktestSpec) -> BacktestFrame:
        series = artifact_ref.payload["series"]
        if not isinstance(series, Series):
            raise TypeError("artifact_ref.payload['series'] 必须是 Series")
        errors: list[tuple[datetime, float]] = []
        total_abs_error = 0.0
        total_abs_actual = 0.0
        for origin in backtest_spec.origins:
            train = visible_observations(series, origin)
            if len(train) < backtest_spec.min_train_points:
                continue
            artifact = self.fit(train_spec=TrainSpec(series=series), config={"as_of": origin})
            frame = self.predict(
                artifact,
                PredictSpec(horizons=backtest_spec.horizons, origin=origin),
            )
            origin_abs_error = 0.0
            origin_abs_actual = 0.0
            for point, horizon in zip(frame.points, backtest_spec.horizons, strict=False):
                # 评估标签取真实值；训练输入始终只有 knowledge_time <= origin 的行，
                # 未来观测绝不进入 fit / predict（禁止偷看未来）。
                actual = _label_at(series.observations, origin, horizon)
                if actual is None or point.point is None:
                    continue
                origin_abs_error += abs(point.point - actual)
                origin_abs_actual += abs(actual)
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
            engine="native" if self._available() else "fallback_naive",
        )

    @staticmethod
    def _available() -> bool:
        try:
            import lightgbm  # noqa: F401
        except ImportError:
            return False
        return True


def _label_at(
    observations: tuple[Observation, ...], origin: datetime, horizon: int
) -> float | None:
    target_day = origin.date() + timedelta(days=horizon)
    for obs in observations:
        if obs.occurred_at.date() == target_day:
            return obs.value
    return None
