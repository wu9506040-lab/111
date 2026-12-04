"""F-T05 What-if 场景并排验收（实施方案 §F-T05 / 施工图纸-终版.md §16.2.5）。

真跑命令：python -m pytest backend/tests/acceptance/test_whatif.py -v
判据：有参数给区间、无参数只给方向、金额字段=0、假设不进实证结论。
测试用可控的编排器替身固定曲线，真实链路的取证由起服务调接口完成。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

from backend.app.core.contracts.requests import LEAK_GUARD_VIOLATION
from backend.app.core.routing.combination import ReconciliationReport
from backend.app.main import request_validation_exception_handler
from backend.app.plugins.models.base import Observation, Series
from backend.app.services.forecast_orchestrator import ForecastRequest, ForecastResult
from backend.app.services.scenario.whatif.api import router
from backend.app.services.scenario.whatif.calculator import (
    CurvePoint,
    apply_delay_rule,
    apply_weather_rule,
    build_promo_future_exogenous,
    compute_impact_range,
    direction_from_curves,
    semantic_direction,
)
from backend.app.services.scenario.whatif.service import (
    DISCLAIMER,
    SCEN_ARTIFICIAL_RANKING_REJECTED,
    SCEN_NO_DISTRIBUTION,
    ScenarioError,
    ScenarioLedger,
    SeriesRepository,
    evaluate_whatif,
    get_scenario,
    list_scenarios,
)

UTC = timezone.utc
AS_OF = datetime(2025, 7, 21, tzinfo=UTC)
TENANT = "tenant-whatif-test"
SKU = "ALL-PRODUCTS"
FORBIDDEN_AMOUNT_KEYS = {
    "amount", "net_profit", "profit", "roi", "revenue", "cost", "gross_margin",
    "净损益", "净利润", "金额", "收益", "省钱",
}


def curve(points: tuple[tuple[int, float | None], ...]) -> tuple[dict[str, object], ...]:
    return tuple({"horizon": h, "point": p} for h, p in points)


class StubRunner:
    """只替换真实编排器的输出；future_exogenous 原样记录，便于核对促销计划确实传下去。"""

    def __init__(
        self,
        baseline: tuple[dict[str, object], ...],
        promo: tuple[dict[str, object], ...],
    ) -> None:
        self.baseline = baseline
        self.promo = promo
        self.requests: list[ForecastRequest] = []

    def run(self, request: ForecastRequest) -> ForecastResult:
        self.requests.append(request)
        points = self.promo if request.future_exogenous else self.baseline
        return ForecastResult(
            run_id="stub-run",
            as_of=request.as_of,
            horizons=request.horizons,
            profiles=(),
            clusters=(),
            routes=(),
            points=points,
            intervals=(),
            reconciliation=ReconciliationReport(0.0, 0.0, 0.0, 0.0, "none", "通过"),
            backtests={},
            shap_inputs=(),
            degradation_events=(),
            verdict="通过",
            model_version="stub-v1",
            snapshot_id="stub-snap",
            frozen_at=request.as_of.isoformat(),
            future_exogenous=request.future_exogenous,
        )


class StubRepository(SeriesRepository):
    def __init__(self) -> None:
        super().__init__(csv_path=None)

    def get_series(self, sku: str, as_of: datetime) -> Series | None:
        del sku, as_of
        return Series(
            series_id=SKU,
            observations=(
                Observation(
                    occurred_at=AS_OF - timedelta(days=30),
                    value=100.0,
                    known_at=AS_OF - timedelta(days=28),
                    exogenous={"discount": 1.0, "is_promo": 0.0},
                ),
            ),
            level="agg",
        )


def make_env(
    baseline: tuple[tuple[int, float | None], ...] = (
        (1, 100.0), (2, 110.0), (3, 120.0), (4, 130.0)
    ),
    promo: tuple[tuple[int, float | None], ...] = (
        (1, 90.0), (2, 100.0), (3, 110.0), (4, 120.0)
    ),
) -> tuple[StubRunner, StubRepository, ScenarioLedger]:
    return StubRunner(curve(baseline), curve(promo)), StubRepository(), ScenarioLedger()


def make_client() -> TestClient:
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, request_validation_exception_handler)
    app.include_router(router)
    return TestClient(app)


def assert_no_amount_keys(value: object) -> None:
    """递归扫描：响应体任何层级都不落金额 / 净损益 / ROI 字段。"""
    if isinstance(value, dict):
        for key, nested in value.items():
            assert key not in FORBIDDEN_AMOUNT_KEYS, f"响应体出现金额字段：{key}"
            assert_no_amount_keys(nested)
    elif isinstance(value, list):
        for item in value:
            assert_no_amount_keys(item)


# --- 纯算法层 ---

def test_promo_plan_reaches_exogenous_shape() -> None:
    plan = build_promo_future_exogenous(0.8, 3)
    assert plan == (
        {"discount": 0.8, "is_promo": 1.0},
        {"discount": 1.0, "is_promo": 0.0},
        {"discount": 1.0, "is_promo": 0.0},
    )


def test_delay_and_weather_rules_with_explicit_mechanism() -> None:
    base = tuple(CurvePoint(h, float(h * 10)) for h in range(1, 5))
    delayed = apply_delay_rule(base, 2)
    assert [point.point for point in delayed] == [0.0, 0.0, 10.0, 20.0]
    assert direction_from_curves(base, delayed) == "下降"
    warmed = apply_weather_rule(base, 5.0)
    assert [point.point for point in warmed] == [11.0, 22.0, 33.0, 44.0]
    assert direction_from_curves(base, warmed) == "上升"
    assert semantic_direction("促销") == "上升"
    assert semantic_direction("天气", "下降") == "下降"


def test_distribution_only_with_enough_samples() -> None:
    low, high, basis, reason = compute_impact_range([0.94, 1.01, 1.06, 1.12])
    assert basis == "实证分布"
    assert low is not None and high is not None and low < high
    assert compute_impact_range([1.02, 1.05])[2] == "不可计算"
    assert "样本" in compute_impact_range([1.02, 1.05])[3]


# --- 服务层 ---

def test_promo_with_params_gives_curves_and_interval() -> None:
    runner, repo, ledger = make_env()
    result = evaluate_whatif(
        tenant_id=TENANT,
        as_of=AS_OF,
        scenario_type="促销",
        sku=SKU,
        version="v1-促销8折",
        params={"discount": 0.8},
        param_grades={
            "lift": "品类默认", "baseline_uplift": "品类默认",
            "carryover": "品类默认", "cannibalization": "品类默认",
        },
        param_refs={
            "lift": "cat-default-promo-2025", "baseline_uplift": "cat-default-promo-2025",
            "carryover": "cat-default-promo-2025", "cannibalization": "cat-default-promo-2025",
        },
        distribution=[0.94, 1.01, 1.06, 1.12],
        runner=runner,
        repository=repo,
        ledger=ledger,
    )
    assert result["code"] == "OK"
    data = result["data"]
    assert isinstance(data, dict)
    assert data["render_mode"] == "full"
    assert data["range_basis"] == "实证分布"
    assert data["impact_range_low"] is not None and data["impact_range_high"] is not None
    assert data["impact_direction"] == "下降"
    baseline = data["baseline_curve"]
    scenario = data["scenario_curve"]
    assert isinstance(baseline, list) and isinstance(scenario, list)
    assert [point["point"] for point in baseline] == [100.0, 110.0, 120.0, 130.0]
    assert [point["point"] for point in scenario] == [90.0, 100.0, 110.0, 120.0]
    # 假设曲线明确标假设，不混入实证结论。
    assert all(point["label"] == "假设" for point in scenario)
    assert data["disclaimer"] == DISCLAIMER
    assert runner.requests[0].future_exogenous == ()
    assert runner.requests[1].future_exogenous == (
        {"discount": 0.8, "is_promo": 1.0},
        {"discount": 1.0, "is_promo": 0.0},
        {"discount": 1.0, "is_promo": 0.0},
        {"discount": 1.0, "is_promo": 0.0},
    )
    assert data["amount_field_count"] == 0 and data["ranking_rendered"] is False
    assert_no_amount_keys(data)


def test_no_params_only_direction_no_scenario_curve() -> None:
    runner, repo, ledger = make_env()
    result = evaluate_whatif(
        tenant_id=TENANT,
        as_of=AS_OF,
        scenario_type="天气",
        sku=SKU,
        version="v0-无参数",
        direction_hint="上升",
        runner=runner,
        repository=repo,
        ledger=ledger,
    )
    assert result["code"] == SCEN_NO_DISTRIBUTION
    data = result["data"]
    assert isinstance(data, dict)
    assert data["scenario_curve"] is None
    assert data["impact_direction"] == "上升"
    assert data["range_basis"] == "不可计算"
    assert data["impact_range_low"] is None and data["impact_range_high"] is None
    assert "无数值参数" in data["note"]
    assert len(runner.requests) == 1  # 只算基线，不硬造假设曲线
    assert_no_amount_keys(data)


def test_hypothesis_grade_blocks_interval_and_keeps_assumption_flag() -> None:
    runner, repo, ledger = make_env()
    result = evaluate_whatif(
        tenant_id=TENANT,
        as_of=AS_OF,
        scenario_type="促销",
        sku=SKU,
        version="v2-人工假设",
        params={"discount": 0.7},
        param_grades={"lift": "人工假设"},
        distribution=[0.94, 1.01, 1.06, 1.12],
        runner=runner,
        repository=repo,
        ledger=ledger,
    )
    data = result["data"]
    assert isinstance(data, dict)
    assert data["render_mode"] == "ab_guidance"
    assert data["range_basis"] == "不可计算"
    assert data["impact_range_low"] is None
    assert data["evidence_grade"] != "实证"
    assert data["simulation_flag"] is True
    assert "人工假设" in data["note"]
    assert_no_amount_keys(data)


def test_ranking_request_rejected_even_with_real_params() -> None:
    runner, repo, ledger = make_env()
    with pytest.raises(ScenarioError) as exc:
        evaluate_whatif(
            tenant_id=TENANT,
            as_of=AS_OF,
            scenario_type="促销",
            params={"discount": 0.8},
            runner=runner,
            repository=repo,
            ledger=ledger,
            ranking_requested=True,
        )
    assert exc.value.code == SCEN_ARTIFICIAL_RANKING_REJECTED
    assert not runner.requests  # 拒绝发生在任何曲线计算之前


def test_version_ledger_lists_and_returns_full_curve() -> None:
    runner, repo, ledger = make_env()
    for version in ("v1", "v2"):
        evaluate_whatif(
            tenant_id=TENANT,
            as_of=AS_OF,
            scenario_type="延迟",
            sku=SKU,
            version=version,
            params={"delay_days": 2},
            runner=runner,
            repository=repo,
            ledger=ledger,
        )
    listed = list_scenarios(tenant_id=TENANT, as_of=AS_OF, sku=SKU, ledger=ledger)
    assert listed["code"] == "OK"
    assert isinstance(listed["data"], dict)
    assert listed["data"]["total"] == 2
    versions = listed["data"]["versions"]
    assert isinstance(versions, list)
    assert {item["version"] for item in versions} == {"v1", "v2"}
    assert all("baseline_curve" not in item for item in versions)
    target = versions[0]["scenario_id"]
    detail = get_scenario(scenario_id=str(target), ledger=ledger)
    assert isinstance(detail["data"], dict)
    assert detail["data"]["impact_direction"] == "下降"


# --- HTTP 契约层 ---

def test_api_requires_as_of_and_tenant_header() -> None:
    client = make_client()
    no_as_of = client.post(
        "/v1/whatif/evaluate",
        headers={"X-Tenant-Id": TENANT},
        json={"scenario_type": "促销"},
    )
    assert no_as_of.status_code == 422
    assert no_as_of.json()["code"] == LEAK_GUARD_VIOLATION
    naive = client.post(
        "/v1/whatif/evaluate",
        headers={"X-Tenant-Id": TENANT},
        json={"as_of": "2025-07-21T00:00:00", "scenario_type": "促销"},
    )
    assert naive.status_code == 422
    no_tenant = client.post(
        "/v1/whatif/evaluate",
        json={"as_of": AS_OF.isoformat(), "scenario_type": "促销"},
    )
    assert no_tenant.status_code == 422


def test_api_rejects_ranking_and_accepts_no_param_scenario() -> None:
    client = make_client()
    rank = client.post(
        "/v1/whatif/evaluate",
        headers={"X-Tenant-Id": TENANT},
        json={
            "as_of": AS_OF.isoformat(),
            "scenario_type": "促销",
            "sku": "NO-SUCH-SKU",
            "ranking_requested": True,
        },
    )
    assert rank.status_code == 422
    assert rank.json()["code"] == SCEN_ARTIFICIAL_RANKING_REJECTED
    plain = client.post(
        "/v1/whatif/evaluate",
        headers={"X-Tenant-Id": TENANT},
        json={
            "as_of": AS_OF.isoformat(),
            "scenario_type": "天气",
            "sku": "NO-SUCH-SKU",
            "direction_hint": "下降",
        },
    )
    assert plain.status_code == 200
    payload: dict[str, Any] = plain.json()
    assert payload["code"] == SCEN_NO_DISTRIBUTION
    assert payload["data"]["impact_direction"] == "下降"
    assert payload["data"]["scenario_curve"] is None
    assert_no_amount_keys(payload["data"])
