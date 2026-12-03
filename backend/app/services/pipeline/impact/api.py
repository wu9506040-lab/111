"""S-PIPE-T03 影响面 API：``GET /v1/pipeline/impact/candidates``。

只导出 ``router``，不注册 main.py（由主理人统一装配）。``as_of`` 必填无默认、
``tenant_id`` 由网关注入；响应统一 ``{code, data, message}``，错误码只取 T01
shared 权威表。候选只呈现「待验证 / 证据不足」，不做结论、不产生 feature_id。
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Header, Query
from fastapi.responses import JSONResponse

from backend.app.core.contracts.requests import LEAK_GUARD_VIOLATION
from backend.app.core.temporal.knowledge_time import require_aware
from backend.app.services.pipeline.impact.impact_service import get_candidates
from backend.app.services.pipeline.shared.errors import PIPE_EVIDENCE_INSUFFICIENT
from backend.app.services.pipeline.shared.response import error_response, ok

router = APIRouter(prefix="/v1/pipeline", tags=["pipeline-impact"])


@router.get("/impact/candidates", response_model=None)
def get_impact_candidates(
    caliber_ref: str = Query(..., min_length=1),
    as_of: datetime | None = None,
    group_ref: str | None = None,
    tenant_id: str = Header(..., alias="X-Tenant-Id", min_length=1),
) -> dict[str, object] | JSONResponse:
    """候选清单查询：``as_of`` 缺失 / naive → 422，不返回候选。"""
    if as_of is None:
        return error_response(LEAK_GUARD_VIOLATION, "as_of 必填，无默认值")
    try:
        require_aware(as_of, field="as_of")
    except ValueError:
        return error_response(LEAK_GUARD_VIOLATION, "as_of 必须为 aware datetime")
    candidates = get_candidates(
        tenant_id, caliber_ref=caliber_ref, group_ref=group_ref, as_of=as_of
    )
    if not candidates:
        return error_response(PIPE_EVIDENCE_INSUFFICIENT, "无可用候选，证据不足")
    return ok(
        {
            "candidates": [candidate.as_dict() for candidate in candidates],
            "verdict": "待验证",
        },
        "候选清单，待验证，非结论",
    )


__all__ = ["router"]
