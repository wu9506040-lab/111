"""F-T05 What-if 场景并排 API（施工图纸-终版.md §16.3 #8 / §16.5 / §16.7 F-3）。

只导出 ``router``，不改 main.py（由主理人统一装配）。
- tenant_id 由网关注入（X-Tenant-Id Header）；请求体出现即拒绝。
- as_of 必填无默认、必须 aware；缺失 / naive → LEAK_GUARD_VIOLATION（422）。
- 响应统一 {code, data, message}；无实证分布 → code=SCEN_NO_DISTRIBUTION（200 业务
  终态码，区间显示「不可计算」），不评价统计正确性。
- 请求含排名 / 金额诉求 → SCEN_ARTIFICIAL_RANKING_REJECTED（422，不可人工绕过）。
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Header, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.app.api.v1.forecast import ForecastRunRequest
from backend.app.core.contracts.requests import (
    EXTRA_FIELD_FORBIDDEN,
    LEAK_GUARD_VIOLATION,
    ContractViolation,
)
from backend.app.plugins.models.base import Observation, Series
from backend.app.services.business_shared.annotation import PromoAssumption
from backend.app.services.forecast_orchestrator import ForecastRequest
from backend.app.services.scenario.whatif.promo_forecast import (
    PromoRoutingError,
    forecast_with_promo,
)
from backend.app.services.scenario.whatif.promo_result import (
    build_promo_assumption,
    build_promo_compare_result,
)
from backend.app.services.scenario.whatif.service import (
    DEFAULT_HORIZONS,
    ScenarioError,
    evaluate_whatif,
    get_scenario,
    list_scenarios,
)

router = APIRouter(tags=["what-if"])


def wrap(code: str, data: object, message: str) -> dict[str, object]:
    """统一三字段响应包络（架构与编码约定 §3.3）。"""
    return {"code": code, "data": data, "message": message}


def error_response(code: str, message: str, status: int = 422) -> JSONResponse:
    return JSONResponse(status_code=status, content=wrap(code, None, message))


def _parse_aware(value: object, field: str) -> datetime:
    """ISO 8601 → aware datetime；naive / 非法一律防泄漏违规。"""
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ContractViolation(
                LEAK_GUARD_VIOLATION, f"{field} 不是合法 ISO 8601 时间"
            ) from exc
    else:
        raise ContractViolation(LEAK_GUARD_VIOLATION, f"{field} 必填且必须为 aware datetime")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ContractViolation(LEAK_GUARD_VIOLATION, f"{field} 必须是 aware datetime，禁止 naive")
    return parsed


class EvaluateRequest(BaseModel):
    """POST /v1/whatif/evaluate：场景假设只接受数值参数与证据等级，不接受金额。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    as_of: str = Field(..., min_length=1)
    scenario_type: Literal["促销", "延迟", "天气"]
    sku: str = "ALL-PRODUCTS"
    version: str = ""
    params: dict[str, float] = Field(default_factory=dict)
    param_grades: dict[str, str] = Field(default_factory=dict)
    param_refs: dict[str, str | None] = Field(default_factory=dict)
    distribution: list[float] | None = None
    direction_hint: str = ""
    ranking_requested: bool = False

    @model_validator(mode="before")
    @classmethod
    def _guard(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        if "as_of" not in data:
            raise ContractViolation(LEAK_GUARD_VIOLATION, "as_of 必填无默认值")
        if "tenant_id" in data:
            raise ContractViolation(EXTRA_FIELD_FORBIDDEN, "tenant_id 仅由网关注入")
        return data

    @field_validator("as_of")
    @classmethod
    def _aware(cls, value: str) -> str:
        _parse_aware(value, "as_of")
        return value


class AsOfQuery(BaseModel):
    """GET 查询：as_of 必填，无默认值。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    as_of: str = Field(..., min_length=1)
    sku: str = "ALL-PRODUCTS"

    @field_validator("as_of")
    @classmethod
    def _aware(cls, value: str) -> str:
        _parse_aware(value, "as_of")
        return value


@router.post("/v1/whatif/evaluate", response_model=None)
def evaluate(
    request: EvaluateRequest,
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id", min_length=1)],
) -> dict[str, object] | JSONResponse:
    """基线 / 假设曲线并排：有分布给区间，无分布只给方向，全程不落金额。"""
    try:
        return evaluate_whatif(
            tenant_id=tenant_id,
            as_of=_parse_aware(request.as_of, "as_of"),
            scenario_type=request.scenario_type,
            sku=request.sku,
            version=request.version,
            params=request.params,
            param_grades=request.param_grades,
            param_refs=request.param_refs,
            distribution=request.distribution,
            direction_hint=request.direction_hint,
            ranking_requested=request.ranking_requested,
            horizons=DEFAULT_HORIZONS,
        )
    except ScenarioError as exc:
        return error_response(exc.code, exc.message, exc.status)


@router.get("/v1/whatif/scenarios", response_model=None)
def scenarios(
    query: Annotated[AsOfQuery, Query()],
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id", min_length=1)],
) -> dict[str, object] | JSONResponse:
    """版本选择：列出同租户 + SKU + as_of 的既有场景版本。"""
    try:
        return list_scenarios(
            tenant_id=tenant_id,
            as_of=_parse_aware(query.as_of, "as_of"),
            sku=query.sku,
        )
    except ScenarioError as exc:
        return error_response(exc.code, exc.message, exc.status)


@router.get("/v1/whatif/scenarios/{scenario_id}", response_model=None)
def scenario_detail(
    scenario_id: str,
    query: Annotated[AsOfQuery, Query()],
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id", min_length=1)],
) -> dict[str, object] | JSONResponse:
    """按 scenario_id 取完整曲线；as_of 仍按项目约定必填强校验。"""
    del query, tenant_id
    try:
        return get_scenario(scenario_id=scenario_id)
    except ScenarioError as exc:
        return error_response(exc.code, exc.message, exc.status)


@router.post("/v1/whatif/promo-forecast", response_model=None)
def promo_forecast(
    request: ForecastRunRequest,
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id", min_length=1)],
) -> dict[str, object] | JSONResponse:
    """R1-T01 促销感知预测：无促销计划原样委托，有计划走能力候选集重算。

    as_of 必填且 aware、tenant_id 只走 Header，均复用 ForecastRunRequest 的强校验。
    响应只给基线 / 含促销点、真实选中模型与回测证据，不出金额字段。
    """
    try:
        series = tuple(
            Series(
                series_id=item.series_id,
                observations=tuple(
                    Observation(
                        occurred_at=obs.occurred_at,
                        value=obs.value,
                        known_at=obs.known_at,
                        business_known_at=obs.business_known_at,
                        exogenous=dict(obs.exogenous),
                    )
                    for obs in item.observations
                ),
                group_id=item.group_id,
                level=item.level,
            )
            for item in request.series
        )
        result = forecast_with_promo(
            ForecastRequest(
                as_of=request.as_of,
                horizons=tuple(request.horizons),
                series=series,
                tenant_id=tenant_id,
                future_exogenous=tuple(dict(plan) for plan in (request.future_exogenous or [])),
            )
        )
        return wrap("OK", result.as_dict(), "")
    except (PromoRoutingError, ValueError) as exc:
        return error_response(LEAK_GUARD_VIOLATION, str(exc))


def _assumptions_from_exogenous(
    request: ForecastRunRequest, as_of: datetime
) -> tuple[PromoAssumption, ...]:
    """客户录入的促销计划 → 人工假设五要素；无促销计划则无假设。"""
    active = [
        (index, plan)
        for index, plan in enumerate(request.future_exogenous or ())
        if float(plan.get("is_promo", 0.0)) == 1.0 or float(plan.get("discount", 1.0)) < 1.0
    ]
    horizons = tuple(
        request.horizons[index] for index, _ in active if index < len(request.horizons)
    )
    if not horizons:
        return ()
    discount = min(float(plan.get("discount", 1.0)) for _, plan in active)
    return (
        build_promo_assumption(
            discount=discount,
            activity_weeks=horizons,
            as_of=as_of,
            activity_type="折扣",
            origin_type="客户录入",
            source_ref=f"请求 future_exogenous 第 {active[0][0] + 1} 期（客户录入）",
        ),
    )


@router.post("/v1/whatif/promo-uplift", response_model=None)
def promo_uplift(
    request: ForecastRunRequest,
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id", min_length=1)],
) -> dict[str, object] | JSONResponse:
    """R1-T02 促销 uplift 与基线分离：返回逐期限点差、五要素假设与来源引用。

    复用 ForecastRunRequest 的 as_of / tenant_id 强校验；响应体为
    PromoCompareResult.as_dict()，无统计分位字段、无金额字段。
    """
    try:
        series = tuple(
            Series(
                series_id=item.series_id,
                observations=tuple(
                    Observation(
                        occurred_at=obs.occurred_at,
                        value=obs.value,
                        known_at=obs.known_at,
                        business_known_at=obs.business_known_at,
                        exogenous=dict(obs.exogenous),
                    )
                    for obs in item.observations
                ),
                group_id=item.group_id,
                level=item.level,
            )
            for item in request.series
        )
        forecast = forecast_with_promo(
            ForecastRequest(
                as_of=request.as_of,
                horizons=tuple(request.horizons),
                series=series,
                tenant_id=tenant_id,
                future_exogenous=tuple(dict(plan) for plan in (request.future_exogenous or [])),
            )
        )
        compared = build_promo_compare_result(
            forecast, _assumptions_from_exogenous(request, forecast.baseline.as_of)
        )
        return wrap("OK", compared.as_dict(), "")
    except (PromoRoutingError, ValueError) as exc:
        return error_response(LEAK_GUARD_VIOLATION, str(exc))


__all__ = ["router"]
