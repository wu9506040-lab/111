"""future_exogenous 链路验收：预测收到未来促销、默认向后兼容、回测不偷看未来。

真跑命令：python -m pytest backend/tests/acceptance/test_future_exogenous.py -v
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

from backend.app.api.v1.forecast import router
from backend.app.main import request_validation_exception_handler
from backend.app.plugins.models.base import (
    ArtifactRef,
    BacktestFrame,
    BacktestSpec,
    ModelCard,
    Observation,
    PredictSpec,
    PredictionFrame,
    Series,
    TrainSpec,
)
from backend.app.plugins.models.lightgbm_plugin import LightGBMPlugin
from backend.app.plugins.models.naive_plugin import NaivePlugin
from backend.app.services.forecast_orchestrator import ForecastOrchestrator, ForecastRequest

UTC = timezone.utc
BASE = datetime(2024, 1, 1, tzinfo=UTC)
PLANS: tuple[Mapping[str, float], ...] = (
    {"discount": 0.8, "is_promo": 1.0},
    {"discount": 1.0, "is_promo": 0.0},
)


def make_series(count: int = 420) -> Series:
    observations = tuple(
        Observation(
            occurred_at=BASE + timedelta(days=index),
            value=float(10 + index % 7),
            known_at=BASE + timedelta(days=index + 2),
            exogenous={"discount": 1.0, "is_promo": 0.0},
        )
        for index in range(count)
    )
    return Series(series_id="SPY-EXO", observations=observations, level="agg")


def as_of_for(series: Series) -> datetime:
    return series.observations[-1].occurred_at + timedelta(days=30)


class RecordingLightGBM:
    """记录 predict / backtest 收到的 spec，模型行为仍由真实 LightGBMPlugin 承担。"""

    def __init__(self) -> None:
        self.inner = LightGBMPlugin()
        self.predict_specs: list[PredictSpec] = []
        self.backtest_specs: list[BacktestSpec] = []

    def fit(self, train_spec: TrainSpec, config: Mapping[str, Any]) -> ArtifactRef:
        return self.inner.fit(train_spec, config)

    def predict(self, artifact_ref: ArtifactRef, predict_spec: PredictSpec) -> PredictionFrame:
        self.predict_specs.append(predict_spec)
        return self.inner.predict(artifact_ref, predict_spec)

    def backtest(self, artifact_ref: ArtifactRef, backtest_spec: BacktestSpec) -> BacktestFrame:
        # 固定零 WAPE，确保路由稳定选中 lightgbm，避免测试依赖真实分数波动。
        del artifact_ref
        self.backtest_specs.append(backtest_spec)
        return BacktestFrame(
            plugin_name="lightgbm",
            wape=0.0,
            per_origin=(),
            execution_semantics="retrain",
            sample_count=0,
        )

    def describe(self) -> ModelCard:
        return self.inner.describe()


def make_orchestrator(spy: RecordingLightGBM) -> ForecastOrchestrator:
    return ForecastOrchestrator(plugins={"naive": NaivePlugin(), "lightgbm": spy})


def make_client() -> TestClient:
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, request_validation_exception_handler)
    app.include_router(router)
    return TestClient(app)


def test_predict_receives_future_exogenous() -> None:
    """主预测链路把未来促销传到插件；不破坏原有调用签名。"""
    spy = RecordingLightGBM()
    series = make_series()
    result = make_orchestrator(spy).run(
        ForecastRequest(
            as_of=as_of_for(series),
            horizons=(1, 2),
            series=(series,),
            future_exogenous=PLANS,
        )
    )
    assert result.routes[0]["selected_model"] == "lightgbm"
    assert spy.predict_specs
    assert all(spec.future_exogenous == PLANS for spec in spy.predict_specs)
    assert result.as_dict()["future_exogenous"] == [dict(plan) for plan in PLANS]


def test_default_is_empty_and_backward_compatible() -> None:
    """不传 future_exogenous 时行为与改动前一致。"""
    spy = RecordingLightGBM()
    series = make_series()
    result = make_orchestrator(spy).run(
        ForecastRequest(as_of=as_of_for(series), horizons=(1, 2), series=(series,))
    )
    assert result.verdict == "通过"
    assert spy.predict_specs
    assert all(spec.future_exogenous == () for spec in spy.predict_specs)
    assert result.as_dict()["future_exogenous"] == []


def test_backtest_never_reads_future_exogenous() -> None:
    """回测路径不接收未来促销，防止偷看未来污染 WAPE 证据。"""
    spy = RecordingLightGBM()
    series = make_series()
    result = make_orchestrator(spy).run_backtest(
        ForecastRequest(
            as_of=as_of_for(series),
            horizons=(1, 2),
            series=(series,),
            future_exogenous=PLANS,
        )
    )
    assert result["leak_check_passed"] is True
    assert result["verdict"] == "通过"
    assert spy.predict_specs
    assert all(spec.future_exogenous == () for spec in spy.predict_specs)


@pytest.mark.parametrize("plans", [None, [{"discount": 0.8, "is_promo": 1.0}]])
def test_api_accepts_optional_future_exogenous(plans: list[dict[str, float]] | None) -> None:
    """API 层接受该可选字段；extra=forbid 仍拒绝其他未知字段。"""
    client = make_client()
    series = make_series()
    payload: dict[str, Any] = {
        "as_of": as_of_for(series).isoformat(),
        "horizons": [1, 2],
        "series": [
            {
                "series_id": series.series_id,
                "observations": [
                    {
                        "occurred_at": obs.occurred_at.isoformat(),
                        "value": obs.value,
                        "known_at": obs.known_at.isoformat() if obs.known_at else None,
                        "exogenous": dict(obs.exogenous),
                    }
                    for obs in series.observations
                ],
                "level": series.level,
            }
        ],
    }
    if plans is not None:
        payload["future_exogenous"] = plans
    assert client.post("/v1/forecast/runs", json=payload).status_code == 202
    payload["unexpected_field"] = 1
    assert client.post("/v1/forecast/runs", json=payload).status_code == 422
