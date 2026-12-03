"""S-PIPE-T02 口径确认 API：``POST /v1/pipeline/caliber/confirm``。

只导出 ``router``，不注册 main.py。请求体 ``extra=forbid``：``tenant_id`` 由网关注入，
``as_of`` 必填无默认；错误码只取 T01 shared 权威表，响应统一 ``{code,data,message}``。
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from backend.app.core.contracts.requests import LEAK_GUARD_VIOLATION
from backend.app.core.temporal.knowledge_time import require_aware
from backend.app.services.pipeline.caliber.caliber_service import confirm_caliber
from backend.app.services.pipeline.shared.errors import PipelineError
from backend.app.services.pipeline.shared.response import error_response, ok

router = APIRouter(prefix="/v1/pipeline", tags=["pipeline-caliber"])


class CaliberConfirmRequest(BaseModel):
    """客户第 1 次点击请求体；无批量同意、无跳过确认、无人工放行字段。"""

    model_config = ConfigDict(extra="forbid")

    report_ref: str = Field(..., min_length=1)
    group_ref: str = Field(..., min_length=1)
    three_answers: dict[str, object]
    as_of: datetime | None = None
    coverage_sample_n: int = Field(..., ge=0)
    confirmation_ref: str = Field(..., min_length=1)
    factor_set_group: str | None = None
    known_at_strategy: str | None = None
    business_known_approval_ref: str | None = None
    outlier_refs: list[str] = Field(default_factory=list)
    sku_count: int = Field(default=0, ge=0)


@router.post("/caliber/confirm", response_model=None)
def confirm_caliber_endpoint(
    payload: CaliberConfirmRequest,
    tenant_id: str = Header(..., alias="X-Tenant-Id", min_length=1),
) -> dict[str, object] | JSONResponse:
    """口径卡确认：冲突 / 硬约束违例一律 422，不产生 feature_id。"""
    if payload.as_of is None:
        return error_response(LEAK_GUARD_VIOLATION, "as_of 必填，无默认值")
    try:
        require_aware(payload.as_of, field="as_of")
        confirmation = confirm_caliber(
            tenant_id=tenant_id,
            report_ref=payload.report_ref,
            group_ref=payload.group_ref,
            three_answers=payload.three_answers,
            as_of=payload.as_of,
            coverage_sample_n=payload.coverage_sample_n,
            confirmation_ref=payload.confirmation_ref,
            factor_set_group=payload.factor_set_group,
            known_at_strategy=payload.known_at_strategy,
            business_known_approval_ref=payload.business_known_approval_ref,
            outlier_refs=payload.outlier_refs,
            sku_count=payload.sku_count,
        )
    except PipelineError as exc:
        return error_response(exc.code, exc.message)
    return ok(confirmation.as_dict())


__all__ = ["router", "CaliberConfirmRequest"]
