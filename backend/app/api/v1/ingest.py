"""T02 路由层：数据接入 / 批次查询 / 语义映射 / 血缘反查。

只解析 Pydantic 请求、调服务层、包 `{code,data,message}`；不写 SQL、不做业务判断。
本文件只导出 `router`，不注册到 app（路由注册由 T01 主理人统一完成）。
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.app.core.contracts.requests import (
    EXTRA_FIELD_FORBIDDEN,
    ContractViolation,
)
from backend.app.core.profiling.error_codes import CleaningError
from backend.app.core.profiling.models import RawRow
from backend.app.services import cleaning_service

router = APIRouter()


def wrap_response(code: str, data: object, message: str) -> dict[str, object]:
    """统一 {code,data,message} 三字段响应体（架构与编码约定 §3.3）。"""
    return {"code": code, "data": data, "message": message}


def fail(exc: CleaningError, status: int = 422) -> JSONResponse:
    """把携带权威错误码的服务层异常映射为统一响应体。"""
    return JSONResponse(
        status_code=status,
        content=wrap_response(exc.code, None, exc.message),
    )


class IngestBatchRequest(BaseModel):
    """POST /v1/ingest/batches 入参：M1 的 rows 为临时数据输入，将来替换为真实文件解析。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    source_type: Literal["database", "api", "file", "mail"]
    source_ref: str
    expected_schema_version: str
    files: list[str] = Field(default_factory=list)
    rows: list[RawRow] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _reject_di_fields(cls, data: object) -> object:
        """tenant_id 只由网关注入，出现在请求体即拒绝。"""
        if isinstance(data, dict) and "tenant_id" in data:
            raise ContractViolation(
                EXTRA_FIELD_FORBIDDEN,
                "tenant_id 仅由依赖注入提供，不接受请求体传值",
            )
        return data


class MappingRequest(BaseModel):
    """POST /v1/semantics/mappings 入参：建议 + 人工确认两段式。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    source_fields: list[str]
    source_schema_version: str
    target_entity_version: str
    source_field: str | None = None
    confirm_by: str | None = None
    evidence_ref: str | None = None


@router.post("/v1/ingest/batches", response_model=None)
def create_batch(request: IngestBatchRequest) -> dict[str, object] | JSONResponse:
    """导入数据，返回 batch_id + sha256（异步语义在 M1 以同步完成态返回）。"""
    try:
        batch = cleaning_service.create_batch(
            request.rows,
            source_type=request.source_type,
            source_ref=request.source_ref,
            expected_schema_version=request.expected_schema_version,
        )
    except CleaningError as exc:
        return fail(exc)
    return wrap_response("OK", batch.model_dump(mode="json"), "")


@router.get("/v1/ingest/batches")
def list_batches() -> dict[str, object]:
    """批次列表，供治理页渲染。"""
    batches = cleaning_service.list_batches()
    return wrap_response("OK", [item.model_dump(mode="json") for item in batches], "")


@router.get("/v1/ingest/batches/{batch_id}", response_model=None)
def get_batch(batch_id: str) -> dict[str, object] | JSONResponse:
    """查批次状态、行数与指纹。"""
    try:
        batch = cleaning_service.get_batch(batch_id)
    except CleaningError as exc:
        return fail(exc, status=404)
    return wrap_response("OK", batch.model_dump(mode="json"), "")


@router.post("/v1/semantics/mappings", response_model=None)
def create_mapping(request: MappingRequest) -> dict[str, object] | JSONResponse:
    """AI 建议 + 人工确认：未确认一律 proposed，不生效。"""
    suggestions = cleaning_service.suggest_semantic_mappings(request.source_fields)
    target = request.source_field
    if target is not None and request.confirm_by and request.evidence_ref:
        chosen = next(
            (item for item in suggestions if item.source_field == target), None
        )
        if chosen is None:
            return fail(
                CleaningError("NOT_FOUND", f"字段 {target} 无映射建议"), status=404
            )
        try:
            confirmed = cleaning_service.confirm_semantic_mapping(
                chosen,
                confirm_by=request.confirm_by,
                evidence_ref=request.evidence_ref,
            )
        except CleaningError as exc:
            return fail(exc, status=403)
        suggestions = [
            confirmed if item.source_field == target else item for item in suggestions
        ]
    return wrap_response(
        "OK",
        {
            "mapping_version": f"{request.source_schema_version}->{request.target_entity_version}",
            "suggestions": [item.model_dump(mode="json") for item in suggestions],
            "status": "confirmed" if any(
                item.status == "confirmed" for item in suggestions
            ) else "proposed",
        },
        "",
    )


@router.get("/v1/provenance/{forecast_point_id}", response_model=None)
def get_provenance(forecast_point_id: str) -> dict[str, object] | JSONResponse:
    """八级血缘反查；M1 以 batch_id 作为 forecast_point_id 的追溯锚点。"""
    try:
        lineage = cleaning_service.get_lineage(forecast_point_id)
    except CleaningError as exc:
        return fail(exc, status=404)
    return wrap_response("OK", lineage.model_dump(mode="json"), "")
