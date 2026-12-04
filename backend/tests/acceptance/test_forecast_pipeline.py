"""T03 预测流水线验收测试（SDD规格-T03 §2 验收判据 A1–A12）。

真跑命令：python -m pytest backend/tests/acceptance/test_forecast_pipeline.py -v
所有时间均为 aware datetime；模拟字段恒带 evidence_grade=模拟。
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
from backend.app.core.routing.cluster import assign_clusters
from backend.app.core.routing.combination import (
    IncompleteReconciliationError,
    calibrate_interval,
    combine_predictions,
    derive_weights,
    reconcile,
    validate_reconciliation,
)
from backend.app.core.routing.profile import build_profile
from backend.app.core.routing.router import ROUTING_RULE_VERSION, route
from backend.app.core.temporal.knowledge_time import is_knowledge_visible, require_aware
from backend.app.main import request_validation_exception_handler
from backend.app.plugins.models.base import (
    EVIDENCE_HYPOTHESIS,
    MIN_EVIDENCE_SAMPLES,
    ArtifactRef,
    ModelCard,
    ModelPlugin,
    Observation,
    PredictSpec,
    ResourceSpec,
    Series,
    TrainSpec,
    visible_observations,
)
from backend.app.plugins.models.lightgbm_plugin import LightGBMPlugin
from backend.app.plugins.models.naive_plugin import NaivePlugin
from backend.app.plugins.models.statsforecast_plugin import StatsForecastPlugin
from backend.app.services.forecast_orchestrator import (
    REFERENCE_UPGRADE_CONDITION,
    ForecastOrchestrator,
    ForecastRequest,
    _assert_no_future_leak,
    _safe_predict,
)

UTC = timezone.utc
BASE = datetime(2024, 1, 1, tzinfo=UTC)


def make_series(
    count: int,
    *,
    series_id: str = "SKU-001",
    level: str = "base",
    lag_days: int = 2,
    business_known: bool = False,
) -> Series:
    observations: list[Observation] = []
    for index in range(count):
        occurred = BASE + timedelta(days=index)
        known = occurred + timedelta(days=lag_days)
        observations.append(
            Observation(
                occurred_at=occurred,
                value=float(10 + index % 7),
                known_at=known,
                business_known_at=(
                    occurred + timedelta(days=1) if business_known else None
                ),
                exogenous={"price": 1.0, "is_stockout": 0.0},
            )
        )
    return Series(series_id=series_id, observations=tuple(observations), level=level)


def as_of_for(series: Series) -> datetime:
    return series.observations[-1].occurred_at + timedelta(days=30)


def make_client() -> TestClient:
    """本地挂载 router + T01 异常处理器，不改 main.py（主理人最后统一注册）。"""
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, request_validation_exception_handler)
    app.include_router(router)
    return TestClient(app)


def payload_for(series: Series, *, days: int | None = None) -> dict[str, Any]:
    boundary = as_of_for(series)
    observations = [
        {
            "occurred_at": obs.occurred_at.isoformat(),
            "value": obs.value,
            "known_at": obs.known_at.isoformat() if obs.known_at else None,
            "business_known_at": (
                obs.business_known_at.isoformat() if obs.business_known_at else None
            ),
            "exogenous": dict(obs.exogenous),
        }
        for obs in series.observations
    ]
    if days is not None:
        observations = observations[:days]
    return {
        "as_of": boundary.isoformat(),
        "horizons": [1, 2, 4, 8],
        "series": [
            {
                "series_id": series.series_id,
                "observations": observations,
                "level": series.level,
            }
        ],
    }


class BrokenPlugin:
    """故意在 predict 崩溃的插件，用于验证降级到 Naive（决策 43）。"""

    supports_incremental = False
    supported_frequencies = ["D"]
    supported_horizons = [1, 2, 4, 8]
    requires_exogenous = False
    resource_requirements = ResourceSpec()
    concurrency_limit = 1
    determinism_guarantee = True
    failure_policy = "fallback_to_naive"

    def fit(
        self,
        train_spec: TrainSpec,  # noqa: ARG002 -- 故意崩溃的测试替身
        config: Mapping[str, Any],  # noqa: ARG002
    ) -> ArtifactRef:
        return ArtifactRef(plugin_name="broken", model_version="broken-v1", payload={})

    def predict(
        self,
        artifact_ref: ArtifactRef,  # noqa: ARG002 -- 故意崩溃的测试替身
        predict_spec: PredictSpec,  # noqa: ARG002
    ) -> Any:
        raise RuntimeError("插件进程被 kill")

    def backtest(
        self,
        artifact_ref: ArtifactRef,  # noqa: ARG002 -- 故意崩溃的测试替身
        backtest_spec: Any,  # noqa: ARG002
    ) -> Any:
        raise RuntimeError("插件进程被 kill")

    def describe(self) -> ModelCard:
        return ModelCard(
            name="broken",
            supports_incremental=False,
            supported_frequencies=("D",),
            supported_horizons=(1, 2, 4, 8),
            requires_exogenous=False,
            resource_requirements=ResourceSpec(),
            concurrency_limit=1,
            determinism_guarantee=True,
            failure_policy="fallback_to_naive",
        )


class TestA1PluginInterfaces:
    def test_three_plugins_implement_four_interfaces(self) -> None:
        plugins: list[ModelPlugin] = [NaivePlugin(), StatsForecastPlugin(), LightGBMPlugin()]
        for plugin in plugins:
            assert isinstance(plugin, ModelPlugin)
            for method in ("fit", "predict", "backtest", "describe"):
                assert callable(getattr(plugin, method))
            card = plugin.describe()
            assert card.supported_frequencies
            assert card.supported_horizons
            assert card.failure_policy
            assert card.resource_requirements.min_memory_mb > 0

    def test_statsforecast_fallback_is_declared_honestly(self) -> None:
        card = StatsForecastPlugin().describe()
        assert card.engine in {"statsforecast", "fallback_numpy"}

    def test_lightgbm_prepares_shap_input(self) -> None:
        series = make_series(420)
        plugin = LightGBMPlugin()
        artifact = plugin.fit(TrainSpec(series=series), {"as_of": as_of_for(series)})
        frame = plugin.predict(
            artifact, PredictSpec(horizons=(1, 2, 4, 8), origin=as_of_for(series))
        )
        assert frame.shap_input is not None
        assert frame.shap_input.sample_count > 0
        assert "lag1" in frame.shap_input.feature_names


class TestA2A3Routing:
    def test_naive_is_always_baseline(self) -> None:
        series = make_series(420)
        result = ForecastOrchestrator().run(
            ForecastRequest(
                as_of=as_of_for(series), horizons=(1, 2, 4, 8), series=(series,)
            )
        )
        for decision in result.routes:
            assert decision["baseline_model"] == "naive"
            assert decision["rule_version"] == ROUTING_RULE_VERSION

    def test_route_explains_selected_and_rejected(self) -> None:
        series = make_series(420)
        profile = build_profile(series, as_of_for(series))
        cluster = assign_clusters((profile,))[0]
        cards = {
            name: plugin.describe()
            for name, plugin in ForecastOrchestrator().plugins.items()
        }
        decision = route(
            profile,
            cluster,
            cards,
            {"naive": 0.30, "statsforecast": 0.29, "lightgbm": 0.25},
            exogenous_available=True,
        )
        assert decision.selected_model
        assert decision.selected_reason
        assert len(decision.rejected) >= 1
        for item in decision.rejected:
            assert item.gate in {"gate1", "gate2", "gate3", "gate4", "priority"}
            assert item.reason

    def test_hard_constraint_rejects_missing_exogenous(self) -> None:
        series = make_series(420)
        profile = build_profile(series, as_of_for(series))
        cluster = assign_clusters((profile,))[0]
        cards = {
            name: plugin.describe()
            for name, plugin in ForecastOrchestrator().plugins.items()
        }
        decision = route(
            profile, cluster, cards, {}, exogenous_available=False
        )
        lightgbm = [item for item in decision.rejected if item.model == "lightgbm"]
        assert lightgbm and lightgbm[0].gate == "gate1"


class TestA4ShortHistory:
    def test_50_rows_degrade_without_digits(self) -> None:
        series = make_series(50)
        profile = build_profile(series, as_of_for(series))
        assert profile.verdict == "证据不足"
        assert "降级" in profile.reason
        result = ForecastOrchestrator().run(
            ForecastRequest(as_of=as_of_for(series), horizons=(1,), series=(series,))
        )
        assert result.verdict == "证据不足"
        # P0-9a：统计区间仍 fail-closed，但 B 档给真实参考值 + 人工假设标 + 人话原因 + 升级条件。
        sample_size = result.intervals[0]["sample_size"]
        for point in result.points:
            # 四要素：① point 真实非 null；② 人工假设标；③ 真实值人话原因；④ 升级条件。
            assert point["point"] is not None
            assert point["evidence_grade"] == EVIDENCE_HYPOTHESIS
            assert "周" in point["reason"] and "52 周" in point["reason"]
            assert f"n={sample_size}" in point["reason"] and "400" in point["reason"]
            assert "不作承诺" in point["reason"]
            assert point["upgrade_condition"] == REFERENCE_UPGRADE_CONDITION
            upgrade = point["upgrade_condition"]
            assert "52 周" in upgrade and "400 样本" in upgrade


class TestA5IntervalWall:
    def test_n_below_400_emits_no_digits(self) -> None:
        series = make_series(400)  # 400 观测 → 399 残差 < 400
        result = ForecastOrchestrator().run(
            ForecastRequest(as_of=as_of_for(series), horizons=(1, 2), series=(series,))
        )
        assert result.intervals
        for interval in result.intervals:
            assert interval["verdict"] == "证据不足"
            assert interval["coverage"] is None
            assert interval["p10"] is None
            assert interval["p50"] is None
            assert interval["p90"] is None

    def test_n_at_400_emits_interval(self) -> None:
        series = make_series(401)  # 400 残差
        interval = calibrate_interval(
            series_id=series.series_id,
            horizon=1,
            point=10.0,
            residuals=[float(i % 5) - 2 for i in range(MIN_EVIDENCE_SAMPLES)],
            sample_size=MIN_EVIDENCE_SAMPLES,
        )
        assert interval.verdict == "通过"
        assert interval.p10 is not None
        assert interval.coverage is not None

    def test_combination_uses_validation_weights_only(self) -> None:
        weights = derive_weights({"naive": 0.4, "lightgbm": 0.2})
        assert weights["lightgbm"] > weights["naive"]
        assert abs(sum(weights.values()) - 1.0) < 1e-9


class TestA6A7LeakAndReconciliation:
    def test_knowledge_time_uses_business_known_at(self) -> None:
        series = make_series(10, business_known=True)
        as_of = BASE + timedelta(days=3)
        visible = visible_observations(series, as_of)
        # business_known_at = occurred+1，known_at = occurred+2；两者都不晚于 as_of 的行可见。
        assert all(
            is_knowledge_visible(
                business_known_at=obs.business_known_at,
                known_at=obs.known_at,
                as_of=as_of,
            )
            for obs in visible
        )
        assert len(visible) == 3

    def test_future_known_rows_are_truncated(self) -> None:
        series = make_series(10)
        as_of = BASE + timedelta(days=3)
        visible = visible_observations(series, as_of)
        assert len(visible) == 2  # index 0 的 known_at=BASE+2，index 1 的 known_at=BASE+3
        assert all(obs.occurred_at <= as_of + timedelta(days=2) for obs in visible)

    def test_naive_datetime_rejected(self) -> None:
        with pytest.raises(ValueError):
            require_aware(datetime(2024, 1, 1), field="as_of")
        with pytest.raises(ValueError):
            ForecastRequest(
                as_of=datetime(2024, 1, 1), horizons=(1,), series=(make_series(10),)
            )

    def test_reconciliation_four_fields_required(self) -> None:
        report = reconcile(
            agg_wape_before=0.2,
            agg_wape_after=0.19,
            base_wape_before=0.3,
            base_wape_after=0.31,
        )
        assert validate_reconciliation(report) is report
        with pytest.raises(IncompleteReconciliationError):
            reconcile(
                agg_wape_before=None,
                agg_wape_after=0.19,
                base_wape_before=0.3,
                base_wape_after=0.31,
            )

    def test_reconciliation_rejects_base_degradation(self) -> None:
        report = reconcile(
            agg_wape_before=0.2,
            agg_wape_after=0.19,
            base_wape_before=0.30,
            base_wape_after=0.32,
        )
        assert report.verdict == "不通过"


class TestA8FallbackAndBacktest:
    def test_plugin_crash_falls_back_to_naive(self) -> None:
        degradation: list[dict[str, str]] = []
        series = make_series(420)
        broken = BrokenPlugin()
        artifact = broken.fit(TrainSpec(series=series), {"as_of": as_of_for(series)})
        frame = _safe_predict(
            broken,
            artifact,
            (1,),
            as_of_for(series),
            degradation,
            TrainSpec(series=series),
            {"as_of": as_of_for(series)},
        )
        assert frame.plugin_name == "naive"
        assert degradation and degradation[0]["fallback"] == "naive"

    def test_backtest_asserts_no_future_leak(self) -> None:
        series = make_series(420)
        origin = BASE + timedelta(days=100)
        train = visible_observations(series, origin)
        _assert_no_future_leak(series, origin, train)
        with pytest.raises(ValueError, match="防泄漏违规"):
            _assert_no_future_leak(series, origin, (series.observations[-1],))

    def test_backtest_uses_knowledge_boundary(self) -> None:
        series = make_series(420)
        result = ForecastOrchestrator().run_backtest(
            ForecastRequest(
                as_of=as_of_for(series), horizons=(1, 2, 4, 8), series=(series,)
            )
        )
        assert result["leak_check_passed"] is True
        assert result["verdict"] == "通过"
        for name, value in result["results"].items():
            assert value["execution_semantics"] == "retrain"
            assert name in {"naive", "statsforecast", "lightgbm"}


class TestA9A10API:
    @pytest.mark.parametrize("_", range(20))
    def test_missing_as_of_is_leak_guard_violation(self, _: int) -> None:
        client = make_client()
        response = client.post("/v1/forecast/runs", json={"horizons": [1], "series": []})
        assert response.status_code == 422
        assert response.json()["code"] == "LEAK_GUARD_VIOLATION"

    def test_tenant_id_in_body_is_rejected(self) -> None:
        client = make_client()
        series = make_series(50)
        payload = payload_for(series)
        payload["tenant_id"] = "should-be-injected"
        response = client.post("/v1/forecast/runs", json=payload)
        assert response.status_code == 422
        assert response.json()["code"] == "extra_forbidden"

    def test_full_flow_envelope_and_cards(self) -> None:
        client = make_client()
        series = make_series(400)
        payload = payload_for(series)
        created = client.post("/v1/forecast/runs", json=payload)
        assert created.status_code == 202
        envelope = created.json()
        assert set(envelope) == {"code", "data", "message"}
        run_id = envelope["data"]["run_id"]
        detail_response = client.get(
            f"/v1/forecast/{run_id}/detail",
            params={"as_of": payload["as_of"]},
        )
        assert detail_response.status_code == 200
        detail = detail_response.json()
        assert set(detail) == {"code", "data", "message"}
        data = detail["data"]
        for key in (
            "profiles",
            "clusters",
            "routes",
            "points",
            "intervals",
            "reconciliation",
            "backtests",
            "shap_inputs",
        ):
            assert key in data
        assert all(item["coverage"] is None for item in data["intervals"])

    def test_idempotency_key_returns_same_run(self) -> None:
        client = make_client()
        series = make_series(50)
        payload = payload_for(series)
        payload["idempotency_key"] = "idem-001"
        first = client.post("/v1/forecast/runs", json=payload).json()
        second = client.post("/v1/forecast/runs", json=payload).json()
        assert first["data"]["run_id"] == second["data"]["run_id"]
        assert second["data"]["idempotent_hit"] is True

    def test_naive_datetime_query_rejected(self) -> None:
        client = make_client()
        response = client.get("/v1/forecast/whatever/detail", params={"as_of": "2024-01-01"})
        assert response.status_code == 422
        assert response.json()["code"] == "LEAK_GUARD_VIOLATION"

    def test_combine_predictions_handles_missing_quantiles(self) -> None:
        series = make_series(420)
        origin = as_of_for(series)
        naive = NaivePlugin()
        artifact = naive.fit(TrainSpec(series=series), {"as_of": origin})
        frame = naive.predict(artifact, PredictSpec(horizons=(1,), origin=origin))
        combined = combine_predictions((frame,), {"naive": 1.0})
        assert combined and combined[0].point is not None
