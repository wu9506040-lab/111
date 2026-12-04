"""R1-T01 验收：路由默认路径触达促销重算（四条可证伪判据）。

真跑命令：python -m pytest backend/tests/acceptance/test_promo_routing.py -v
判据对应：促销与新品-增量PRD §2.5 的 #1 / #2 / #7 / #8。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from typing import cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.plugins.models.base import ModelPlugin, Observation, Series
from backend.app.plugins.models.lightgbm_plugin import LightGBMPlugin
from backend.app.plugins.models.naive_plugin import NaivePlugin
from backend.app.plugins.models.statsforecast_plugin import StatsForecastPlugin
from backend.app.services.forecast_orchestrator import ForecastOrchestrator, ForecastRequest
from backend.app.services.scenario.whatif.api import router as whatif_router
from backend.app.services.scenario.whatif.capability import (
    can_consume_exogenous,
    select_capable_plugins,
    verify_exogenous_capability,
)
from backend.app.services.scenario.whatif.promo_forecast import (
    PromoForecastResult,
    build_promo_plan_at,
    forecast_with_promo,
)

UTC = timezone.utc
BASE = datetime(2024, 1, 1, tzinfo=UTC)
HORIZONS = (1, 2, 4, 8)
ACTIVITY_INDEX = 3  # 第 4 个预测期（horizon=8）
PLAN = build_promo_plan_at(0.8, len(HORIZONS), ACTIVITY_INDEX)


def make_series(count: int = 420) -> Series:
    """历史含促销：低折扣日销量显著抬升，让模型从数据里学到关联（不写死系数）。"""
    observations = tuple(
        Observation(
            occurred_at=BASE + timedelta(days=index),
            value=100.0
            + (index % 7) * 0.5
            + (25.0 if index % 7 == 4 else 0.0)
            + index / count * 5.0,
            known_at=BASE + timedelta(days=index + 2),
            exogenous={
                "discount": 0.8 if index % 7 == 4 else 1.0,
                "is_promo": 1.0 if index % 7 == 4 else 0.0,
            },
        )
        for index in range(count)
    )
    return Series(series_id="R1-PROMO-SKU", observations=observations, level="base")


SERIES = make_series()
AS_OF = SERIES.observations[-1].occurred_at + timedelta(days=2)
REQUEST = ForecastRequest(as_of=AS_OF, horizons=HORIZONS, series=(SERIES,), future_exogenous=PLAN)


@pytest.fixture(scope="module")
def promo_result() -> PromoForecastResult:
    """两轮真实编排共用同一 as_of / 序列 / horizons，模块内只算一次。"""
    return forecast_with_promo(REQUEST)


def _point(curve: object, horizon: int) -> float | None:
    assert isinstance(curve, Sequence)
    for row in curve:
        if row["horizon"] == horizon:
            value = row["point"]
            return float(value) if isinstance(value, (int, float)) else None
    return None


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(whatif_router)
    return TestClient(app)


def _http_payload(plan: Sequence[Mapping[str, float]] | None) -> dict[str, object]:
    return {
        "as_of": AS_OF.isoformat(),
        "horizons": list(HORIZONS),
        "series": [
            {
                "series_id": SERIES.series_id,
                "level": SERIES.level,
                "observations": [
                    {
                        "occurred_at": obs.occurred_at.isoformat(),
                        "value": obs.value,
                        "known_at": obs.known_at.isoformat() if obs.known_at else None,
                        "exogenous": dict(obs.exogenous),
                    }
                    for obs in SERIES.observations
                ],
            }
        ],
        "future_exogenous": [dict(item) for item in plan] if plan else None,
    }


def test_1_promo_changes_4th_period_point(promo_result: PromoForecastResult) -> None:
    """判据1：第4期折扣 0.8 → 含促销点 ≠ 无促销基线同周点；相等即判不通过。"""
    baseline_point = _point(promo_result.baseline_curve, HORIZONS[ACTIVITY_INDEX])
    promo_point = _point(promo_result.promo_curve, HORIZONS[ACTIVITY_INDEX])
    assert baseline_point is not None and promo_point is not None
    assert promo_point != baseline_point, (
        f"促销空转：无促销={baseline_point}，含促销={promo_point}，两数相等"
    )


def test_2_http_and_direct_points_equal_and_differ_from_baseline(
    promo_result: PromoForecastResult,
) -> None:
    """判据2：HTTP 与直调两路点预测相等，且都不等于基线。"""
    response = _client().post(
        "/v1/whatif/promo-forecast",
        json=_http_payload(PLAN),
        headers={"X-Tenant-Id": "r1-t01-tenant"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["code"] == "OK", body
    data = body["data"]
    assert data["promo_applied"] is True
    assert list(data["promo_curve"]) == list(promo_result.promo_curve or ())

    horizon = HORIZONS[ACTIVITY_INDEX]
    baseline_point = _point(promo_result.baseline_curve, horizon)
    http_point = _point(data["promo_curve"], horizon)
    direct_point = _point(promo_result.promo_curve, horizon)
    assert baseline_point is not None
    assert http_point == pytest.approx(direct_point)
    assert http_point != baseline_point


def test_3_selected_model_can_consume_exogenous(
    promo_result: PromoForecastResult,
) -> None:
    """判据3：带促销计划时选中的模型具备外生消费能力；不具备即判不通过。"""
    assert promo_result.promo_applied is True
    assert can_consume_exogenous(promo_result.selected_model)
    assert promo_result.selected_model == "lightgbm"
    assert promo_result.capable_models == ("lightgbm",)


def test_4_backtest_identical_with_and_without_promo(
    promo_result: PromoForecastResult,
) -> None:
    """判据4：回测注入与不注入未来促销，WAPE 与区间覆盖率完全相同。"""
    assert promo_result.baseline_backtests == promo_result.promo_backtests
    coverage_rows = cast("list[dict[str, object]]", promo_result.as_dict()["interval_coverage"])
    baseline_coverage = [row["coverage"] for row in coverage_rows]
    promo_coverage = [row["coverage"] for row in promo_result.promo.intervals]  # type: ignore[union-attr]
    assert promo_coverage == baseline_coverage


def test_capability_registry_rejects_non_consumers() -> None:
    """注册表显式登记 + 运行时反证：只有真消费外生的插件能进入候选集。"""
    assert can_consume_exogenous("lightgbm") is True
    assert can_consume_exogenous("statsforecast") is False
    assert can_consume_exogenous("naive") is False
    plugins: dict[str, ModelPlugin] = {
        "naive": NaivePlugin(),
        "statsforecast": StatsForecastPlugin(),
        "lightgbm": LightGBMPlugin(),
    }
    assert tuple(select_capable_plugins(plugins)) == ("naive", "lightgbm")
    assert verify_exogenous_capability(LightGBMPlugin()) is True
    assert verify_exogenous_capability(StatsForecastPlugin()) is False


def test_no_promo_plan_delegates_without_change() -> None:
    """无促销计划时直接委托既有编排器：点、路由、区间逐项一致。"""
    request = ForecastRequest(as_of=AS_OF, horizons=HORIZONS, series=(SERIES,))
    delegated = forecast_with_promo(request)
    existing = ForecastOrchestrator().run(request)
    assert delegated.promo_applied is False
    assert delegated.promo is None
    assert delegated.baseline.points == existing.points
    assert delegated.baseline.routes == existing.routes
    assert delegated.baseline.intervals == existing.intervals
