"""F-T03 需求感知 API（施工图纸-终版.md §16.3 #5–#7 / §16.5）。

只导出 ``router``，不改 main.py（由主理人统一装配）。
- tenant_id 由网关注入（Header），请求体传值一律拒绝；
- as_of 必填无默认、必须 aware，缺失 / naive → LEAK_GUARD_VIOLATION；
- 响应统一 {code, data, message}；无新观测返回「证据不足」且 after_curve=null；
- 同 origin_date 幂等，修正只生成新 sense_run，不改写原预测批次。
"""

from __future__ import annotations

from datetime import date, datetime
from functools import lru_cache
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.app.core.contracts.requests import (
    EXTRA_FIELD_FORBIDDEN,
    LEAK_GUARD_VIOLATION,
    ContractViolation,
)
from backend.app.services.demand_sensing.service import (
    CsvDemoRepository,
    DemandSignalRepository,
    SenseError,
    get_comparison,
    get_status,
    http_status_for,
    run_sensing,
)
from backend.app.services.demand_sensing.calculator import CurvePoint, DemandSignal

router = APIRouter(prefix="/v1/demand-sensing", tags=["demand-sensing"])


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


@lru_cache(maxsize=1)
def get_repository() -> DemandSignalRepository:
    """演示数据仓库单例；真实数据接入后替换此依赖，接口不变。"""
    return CsvDemoRepository()


class CurvePointIn(BaseModel):
    horizon: int = Field(..., gt=0)
    point: float | None = None


class SignalIn(BaseModel):
    occurred_at: datetime
    value: float
    known_at: datetime


class AdjustRequest(BaseModel):
    """POST /adjust 入参；before_curve 逐字继承基批次，signals 可空（空则从 CSV 读）。"""

    model_config = ConfigDict(extra="forbid")

    forecast_run_ref: str = Field(..., min_length=1)
    origin_date: date
    as_of: datetime
    sku_id: str = Field(..., min_length=1)
    signal_source: Literal["POS", "早期销售", "模拟信号"] = "模拟信号"
    before_curve: list[CurvePointIn]
    signals: list[SignalIn] = Field(default_factory=list)
    protocol_ref: str = ""
    location_id: str = "LOC-274"

    @model_validator(mode="before")
    @classmethod
    def _guard(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        if "as_of" not in data:
            raise ContractViolation(LEAK_GUARD_VIOLATION, "as_of 必填无默认值：缺失视为防泄漏违规")
        if "tenant_id" in data:
            raise ContractViolation(
                EXTRA_FIELD_FORBIDDEN, "tenant_id 仅由网关注入，不接受请求体传值"
            )
        updated = dict(data)
        updated["as_of"] = _parse_aware(updated["as_of"], "as_of")
        signals = updated.get("signals") or []
        normalized: list[object] = []
        for index, signal in enumerate(signals):
            if not isinstance(signal, dict):
                normalized.append(signal)
                continue
            item = dict(signal)
            for key in ("occurred_at", "known_at"):
                if key in item:
                    item[key] = _parse_aware(item[key], f"signals[{index}].{key}")
            normalized.append(item)
        updated["signals"] = normalized
        return updated


class StatusQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    as_of: str = Field(..., min_length=1)
    forecast_run_ref: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _guard(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        if "as_of" not in data:
            raise ContractViolation(LEAK_GUARD_VIOLATION, "as_of 必填无默认值：缺失视为防泄漏违规")
        return data

    @field_validator("as_of")
    @classmethod
    def _validate_as_of(cls, value: str) -> str:
        _parse_aware(value, "as_of")
        return value


class ComparisonQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sense_run_id: str = Field(..., min_length=1)
    as_of: str = Field(..., min_length=1)

    @model_validator(mode="before")
    @classmethod
    def _guard(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        if "as_of" not in data:
            raise ContractViolation(LEAK_GUARD_VIOLATION, "as_of 必填无默认值：缺失视为防泄漏违规")
        return data

    @field_validator("as_of")
    @classmethod
    def _validate_as_of(cls, value: str) -> str:
        _parse_aware(value, "as_of")
        return value


@router.post("/adjust", response_model=None)
def post_adjust(
    payload: AdjustRequest,
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id", min_length=1)],
    repository: Annotated[DemandSignalRepository, Depends(get_repository)],
) -> dict[str, object] | JSONResponse:
    """用早期销售观测修正基批次曲线；无新观测诚实返回证据不足。"""
    try:
        return run_sensing(
            repository,
            tenant_id=tenant_id,
            forecast_run_ref=payload.forecast_run_ref,
            origin_date=payload.origin_date,
            as_of=payload.as_of,
            sku_id=payload.sku_id,
            signal_source=payload.signal_source,
            before_curve=tuple(
                CurvePoint(horizon=item.horizon, point=item.point)
                for item in payload.before_curve
            ),
            provided_signals=tuple(
                DemandSignal(
                    occurred_at=item.occurred_at, value=item.value, known_at=item.known_at
                )
                for item in payload.signals
            ),
            protocol_ref=payload.protocol_ref,
            location_id=payload.location_id,
        )
    except SenseError as exc:
        return error_response(exc.code, exc.message, http_status_for(exc.code))


@router.get("/status", response_model=None)
def get_sensing_status(
    query: Annotated[StatusQuery, Query()],
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id", min_length=1)],
) -> dict[str, object]:
    """查询「每日更新」状态：最近修正时间与今日有无新观测。"""
    del tenant_id  # tenant_id 由网关注入；as_of 已在 query 模型中强校验。
    return get_status(forecast_run_ref=query.forecast_run_ref)


@router.get("/comparison", response_model=None)
def get_sensing_comparison(
    query: Annotated[ComparisonQuery, Query()],
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id", min_length=1)],
) -> dict[str, object] | JSONResponse:
    """查询修正前后对比曲线；证据不足的运行 after_curve 为 null。"""
    del tenant_id  # tenant_id 由网关注入，台账按 sense_run_id 定位。
    try:
        return get_comparison(sense_run_id=query.sense_run_id)
    except SenseError as exc:
        return error_response(exc.code, exc.message, http_status_for(exc.code))


__all__ = ["router"]
