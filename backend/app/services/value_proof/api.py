"""F-T04 价值看板 API（施工图纸-终版.md §16.3 #10 / §16.5 / §16.7.1 F-4）。

只导出 ``router``，不改 main.py（由主理人统一装配）。
- tenant_id 由网关注入（Header），请求体不接受；
- as_of 必填无默认、必须 aware，缺失 / naive → LEAK_GUARD_VIOLATION；
- 响应统一 {code, data, message}；Before/After 缺一 → code=VALUE_PAIR_INCOMPLETE（200 业务
  终态码），该指标三列皆空，前端不渲染；
- 只给指标百分比变化，不提供任何金额类字段或排名入口。
"""

from __future__ import annotations

from datetime import datetime
from functools import lru_cache
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.app.core.contracts.requests import LEAK_GUARD_VIOLATION, ContractViolation
from backend.app.services.value_proof.service import (
    CsvDemoRepository,
    ValueDataRepository,
    ValueProofError,
    get_value_metrics,
)

router = APIRouter(prefix="/v1/value", tags=["value-proof"])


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
def get_repository() -> ValueDataRepository:
    """演示数据仓库单例；真实数据接入后替换此依赖，接口不变（F-T09）。"""
    return CsvDemoRepository()


class MetricsQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    as_of: str = Field(..., min_length=1)
    scope: str = "LOC-274"

    @model_validator(mode="before")
    @classmethod
    def _guard(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        if "as_of" not in data:
            raise ContractViolation(
                LEAK_GUARD_VIOLATION, "as_of 必填无默认值：缺失视为防泄漏违规"
            )
        return data

    @field_validator("as_of")
    @classmethod
    def _validate_as_of(cls, value: str) -> str:
        _parse_aware(value, "as_of")
        return value


@router.get("/metrics", response_model=None)
def get_metrics(
    query: Annotated[MetricsQuery, Query()],
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id", min_length=1)],
    repository: Annotated[ValueDataRepository, Depends(get_repository)],
) -> dict[str, object] | JSONResponse:
    """三类指标 Before-After 对照；缺一不成对时该指标不渲染。"""
    try:
        return get_value_metrics(
            repository,
            tenant_id=tenant_id,
            as_of=_parse_aware(query.as_of, "as_of"),
            scope=query.scope,
        )
    except (ValueError, ValueProofError) as exc:
        if isinstance(exc, ValueProofError):
            return error_response(exc.code, exc.message, exc.status)
        return error_response(LEAK_GUARD_VIOLATION, str(exc), 422)


__all__ = ["router"]
