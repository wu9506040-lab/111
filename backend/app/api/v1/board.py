"""老板总览 API（增量方案 §3.6 / §五 T1）。

GET /v1/board/overview?as_of=... 返回统一信封 {code, data, message}。
as_of 必填且必须 aware（强校验但不按它过滤结果）；tenant_id 只走 Header。
无汇总结果返回 NO_FORECAST_RESULT 空态，不返回假数字。
"""

from __future__ import annotations

from datetime import datetime
from functools import lru_cache
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.app.core.contracts.requests import LEAK_GUARD_VIOLATION, ContractViolation
from backend.app.services.board.overview_service import BoardOverviewService

router = APIRouter(prefix="/v1/board", tags=["board"])


def wrap(code: str, data: object, message: str) -> dict[str, object]:
    """统一三字段响应包络（架构与编码约定 §3.3）。"""
    return {"code": code, "data": data, "message": message}


def _parse_aware(value: str) -> datetime:
    """ISO 8601 → aware datetime；naive / 非法一律防泄漏违规。"""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ContractViolation(LEAK_GUARD_VIOLATION, "as_of 不是合法 ISO 8601 时间") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ContractViolation(LEAK_GUARD_VIOLATION, "as_of 必须是 aware datetime，禁止 naive")
    return parsed


class AsOfQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    as_of: str = Field(..., min_length=1)

    @field_validator("as_of")
    @classmethod
    def _validate_as_of(cls, value: str) -> str:
        _parse_aware(value)
        return value


@lru_cache(maxsize=1)
def get_service() -> BoardOverviewService:
    """汇总服务单例：进程内缓存与编排器复用，真实数据接入后替换此入口。"""
    return BoardOverviewService()


@router.get("/overview", response_model=None)
def get_overview(
    query: Annotated[AsOfQuery, Query()],
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id", min_length=1)],
    service: Annotated[BoardOverviewService, Depends(get_service)],
) -> dict[str, object] | JSONResponse:
    """全公司总量 / 走势 / 风险 / 偏差一次拿全；单 SKU 缺证据不中断整批。"""
    data = service.build_overview(tenant_id=tenant_id, as_of=_parse_aware(query.as_of))
    if data is None:
        return JSONResponse(
            status_code=200,
            content=wrap("NO_FORECAST_RESULT", None, "没有可汇总的预测结果，不返回假数字。"),
        )
    return wrap("OK", data, "")


__all__ = ["router"]
