"""S-PIPE-T04 建因子草稿 API：``POST /v1/pipeline/draft``。

只导出 ``router``，不注册 main.py（由主理人统一装配）。``tenant_id`` 由网关注入，
``as_of`` 必填无默认；响应统一 ``{code, data, message}``，错误码只取 T01 shared 权威表
与 ``factor_registry`` 既有码。本接口只产出草稿，不产生 ``feature_id``、不生效。
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from backend.app.core.contracts.requests import ContractViolation, LEAK_GUARD_VIOLATION
from backend.app.core.features.factor_registry import FeatureDomainError
from backend.app.core.temporal.knowledge_time import require_aware
from backend.app.services.pipeline.draft.draft_service import (
    DraftInput,
    generate_draft,
)
from backend.app.services.pipeline.shared.errors import PipelineError
from backend.app.services.pipeline.shared.response import error_response, ok

router = APIRouter(prefix="/v1/pipeline", tags=["pipeline-draft"])


class PluginCardRequest(BaseModel):
    """既有插件 ``describe()`` 声明；缺省时由配方声明补齐，显式传值参与差异核对。"""

    model_config = ConfigDict(extra="forbid")

    plugin_ref: str = ""
    semantic_name: str = ""
    grain: str = ""
    unit: str = ""
    known_at_strategy: str = ""
    value_domain: dict[str, object] = Field(default_factory=dict)


class DraftCreateRequest(BaseModel):
    """单条候选建草稿请求体；``tenant_id`` 只在 header，请求体出现即拒绝。"""

    model_config = ConfigDict(extra="forbid")

    candidate_ref: str = Field(..., min_length=1)
    confirmation_ref: str = Field(..., min_length=1)
    recipe_ref: str = Field(..., min_length=1)
    source_system: str = Field(..., min_length=1)
    source_ref: str = Field(..., min_length=1)
    as_of: datetime | None = None
    known_at: datetime | None = None
    occurred_at: datetime | None = None
    coverage: float = Field(..., ge=0.0, le=1.0)
    coverage_sample_n: int = Field(..., ge=0)
    known_at_strategy: Literal["event_time", "first_ingest", "business_declared"]
    business_known_approval_ref: str | None = None
    owner_role: str = "algorithm_engineer"
    display_name: str | None = None
    table_shape: str = "long"
    dimensions: list[str] = Field(default_factory=list)
    date_column: str | None = None
    value_column: str | None = None
    plugin_card: PluginCardRequest = Field(default_factory=PluginCardRequest)


@router.post("/draft", response_model=None)
def create_draft(
    payload: DraftCreateRequest,
    tenant_id: str = Header(..., alias="X-Tenant-Id", min_length=1),
) -> dict[str, object] | JSONResponse:
    """建草稿：非标准表返回 200 人工轨道；入场券缺失 / describe 不一致返回 422。"""
    if payload.as_of is None:
        return error_response(LEAK_GUARD_VIOLATION, "as_of 必填，无默认值")
    try:
        require_aware(payload.as_of, field="as_of")
    except ValueError:
        return error_response(LEAK_GUARD_VIOLATION, "as_of 必须为 aware datetime")
    if payload.known_at is None or payload.occurred_at is None:
        return error_response(LEAK_GUARD_VIOLATION, "known_at / occurred_at 必填")

    inp = DraftInput(
        tenant_id=tenant_id,
        candidate_ref=payload.candidate_ref,
        confirmation_ref=payload.confirmation_ref,
        recipe_ref=payload.recipe_ref,
        source_system=payload.source_system,
        source_ref=payload.source_ref,
        as_of=payload.as_of,
        known_at=payload.known_at,
        occurred_at=payload.occurred_at,
        coverage=payload.coverage,
        coverage_sample_n=payload.coverage_sample_n,
        known_at_strategy=payload.known_at_strategy,
        business_known_approval_ref=payload.business_known_approval_ref,
        owner_role=payload.owner_role,
        display_name=payload.display_name,
        table_shape=payload.table_shape,
        dimensions=tuple(payload.dimensions),
        date_column=payload.date_column,
        value_column=payload.value_column,
        plugin_ref=payload.plugin_card.plugin_ref,
        plugin_semantic_name=payload.plugin_card.semantic_name,
        plugin_grain=payload.plugin_card.grain,
        plugin_unit=payload.plugin_card.unit,
        plugin_known_at_strategy=payload.plugin_card.known_at_strategy,
        value_domain=payload.plugin_card.value_domain,
    )
    try:
        result = generate_draft(inp)
    except (FeatureDomainError, PipelineError, ContractViolation, ValidationError) as exc:
        code = getattr(exc, "code", "FEATURE_ADMISSION_INCOMPLETE")
        return error_response(str(code), str(exc))
    return ok(result.as_dict(), "因子草稿：未启用、零预测影响")


__all__ = ["router", "DraftCreateRequest", "PluginCardRequest"]
