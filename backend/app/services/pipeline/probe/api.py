"""S-PIPE-T02 探查 API：``POST /v1/pipeline/probe`` 与 ``GET /v1/pipeline/probe/{id}``。

只导出 ``router``，不注册 main.py（由主理人收口装配）。请求体 ``extra=forbid``：
不接受 ``tenant_id`` 自报（由网关注入）、不接受任何人工放行字段；``as_of`` 必填无默认。
响应统一 ``{code, data, message}``（T01 shared/response），错误码只取权威表。
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Header, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from backend.app.core.temporal.knowledge_time import require_aware
from backend.app.services.pipeline.shared.errors import (
    LEAK_GUARD_VIOLATION,
    PIPE_PROBE_INSUFFICIENT,
    PipelineError,
)
from backend.app.services.pipeline.shared.known_at_assert import KnownAtAssertionError
from backend.app.services.pipeline.shared.response import error_response, ok
from backend.app.services.pipeline.probe.probe_service import (
    get_report,
    probe_single_table,
)

router = APIRouter(prefix="/v1/pipeline", tags=["pipeline-probe"])


class ProbeRequest(BaseModel):
    """单表接入请求；人工放行 / 租户自报字段一律 extra=forbid。"""

    model_config = ConfigDict(extra="forbid")

    source_ref: str = Field(..., min_length=1)
    rows: list[dict[str, object]] = Field(..., min_length=1)
    row_count: int | None = Field(default=None, ge=0)
    declared_time_column: str | None = None
    as_of: datetime | None = None
    known_at: datetime | None = None
    occurred_at: datetime | None = None
    business_known_at: datetime | None = None
    business_known_approval_ref: str | None = None


def _reject(exc: Exception) -> JSONResponse:
    """异常 → 权威码包络；未知异常 fail-closed 到 LEAK_GUARD_VIOLATION。"""
    if isinstance(exc, (PipelineError, KnownAtAssertionError)):
        return error_response(exc.code, exc.message)
    return error_response(LEAK_GUARD_VIOLATION, str(exc))


@router.post("/probe", response_model=None)
def create_probe_report(
    payload: ProbeRequest,
    tenant_id: str = Header(..., alias="X-Tenant-Id", min_length=1),
) -> dict[str, object] | JSONResponse:
    """单表接入与七项探查；无时间戳不可人工绕过。"""
    try:
        as_of = payload.as_of
        if as_of is None:
            raise PipelineError(LEAK_GUARD_VIOLATION, "as_of 必填，无默认值")
        report = probe_single_table(
            tenant_id=tenant_id,
            source_ref=payload.source_ref,
            rows=payload.rows,
            row_count=payload.row_count,
            declared_time_column=payload.declared_time_column,
            as_of=as_of,
            known_at=payload.known_at,
            occurred_at=payload.occurred_at,
            business_known_at=payload.business_known_at,
            business_known_approval_ref=payload.business_known_approval_ref,
        )
    except (PipelineError, KnownAtAssertionError) as exc:
        return _reject(exc)
    return ok(report.as_dict())


@router.get("/probe/{report_id}", response_model=None)
def read_probe_report(
    report_id: str,
    as_of: Annotated[datetime | None, Query()] = None,
    tenant_id: str = Header(..., alias="X-Tenant-Id", min_length=1),
) -> dict[str, object] | JSONResponse:
    """查询探查报告；``as_of`` 必填（缺 / naive 一律 422 权威码）。"""
    if as_of is None:
        return error_response(LEAK_GUARD_VIOLATION, "as_of 必填，无默认值")
    try:
        require_aware(as_of, field="as_of")
    except ValueError:
        return error_response(LEAK_GUARD_VIOLATION, "as_of 必须是 aware datetime")
    report = get_report(tenant_id=tenant_id, report_id=report_id)
    if report is None:
        return error_response(PIPE_PROBE_INSUFFICIENT, "查无探查报告")
    return ok(report.as_dict())


__all__ = ["router", "ProbeRequest"]
