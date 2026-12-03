"""S-PIPE-T08 API：``GET /v1/pipeline/trace/{source_ref}`` 与 ``GET /v1/pipeline/trace``。

只导出 ``router``，不注册 main.py（由主理人统一装配）。两条路由均为客户主动查询：
系统不推送、不弹窗、不占客户决策位（设计 §2 接口 14/15、§8.1）。
``tenant_id`` 由网关注入，``as_of`` 必填无默认且必须 aware；响应统一
``{code, data, message}``；查无卡返回 ``PIPE_TRACE_NOT_FOUND``（404）。
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Header, Query
from fastapi.responses import JSONResponse

from backend.app.services.pipeline.shared.errors import (
    PIPE_KNOWN_AT_ASSERT,
    PIPE_TRACE_NOT_FOUND,
    PipelineError,
    http_status_for,
)
from backend.app.services.pipeline.shared.response import error_response, ok, wrap_response
from backend.app.services.pipeline.trace.trace_service import (
    DELIVERY_MODE,
    PUSH_POLICY,
    get_card,
    get_events,
    list_cards,
    render_answer,
)

router = APIRouter(prefix="/v1/pipeline", tags=["pipeline-trace"])


def _aware_as_of(value: datetime | None) -> datetime | JSONResponse:
    if value is None:
        return error_response(PIPE_KNOWN_AT_ASSERT, "as_of 必填，无默认值")
    if value.tzinfo is None or value.utcoffset() is None:
        return error_response(PIPE_KNOWN_AT_ASSERT, "as_of 必须为 aware datetime")
    return value


@router.get("/trace/{source_ref}", response_model=None)
def trace_card(
    source_ref: str,
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id", min_length=1)],
    as_of: Annotated[datetime | None, Query()] = None,
) -> dict[str, object] | JSONResponse:
    """客户主动查一张表的流水线状态卡与跃迁事件链（问答入口 / 状态卡入口）。"""
    checked = _aware_as_of(as_of)
    if isinstance(checked, JSONResponse):
        return checked
    card = get_card(tenant_id, source_ref)
    if card is None:
        return error_response(PIPE_TRACE_NOT_FOUND, f"按 source_ref 查无状态卡：{source_ref}")
    if card.known_at > checked or card.occurred_at > checked:
        return error_response(PIPE_KNOWN_AT_ASSERT, "known_at / occurred_at 越过 as_of，整批拒绝")
    events = get_events(tenant_id, source_ref)
    return ok(
        {
            **card.as_dict(),
            "answer": render_answer(card),
            "events": [event.as_dict() for event in events],
            "delivery_mode": DELIVERY_MODE,
            "push_policy": PUSH_POLICY,
        },
        "状态卡被动可查：系统不推送状态卡（降级主动通知属另一类）",
    )


@router.get("/trace", response_model=None)
def trace_list(
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id", min_length=1)],
    as_of: Annotated[datetime | None, Query()] = None,
    stage: Annotated[str | None, Query()] = None,
    verdict: Annotated[str | None, Query()] = None,
    stop_reason_code: Annotated[str | None, Query()] = None,
) -> dict[str, object] | JSONResponse:
    """列当前租户全部状态卡，可按 stage / verdict / 五去向原因码筛选。"""
    checked = _aware_as_of(as_of)
    if isinstance(checked, JSONResponse):
        return checked
    try:
        cards = list_cards(
            tenant_id, as_of=checked, stage=stage, verdict=verdict,
            stop_reason_code=stop_reason_code,
        )
    except PipelineError as exc:
        return JSONResponse(
            status_code=http_status_for(exc.code),
            content=wrap_response(exc.code, None, exc.message),
        )
    return ok(
        {
            "tenant_id": tenant_id,
            "as_of": checked.isoformat(),
            "cards": [card.as_dict() for card in cards],
            "delivery_mode": DELIVERY_MODE,
        },
        "租户状态卡清单（五去向筛选；客户主动查，系统不推送）",
    )


__all__ = ["router", "trace_card", "trace_list"]
