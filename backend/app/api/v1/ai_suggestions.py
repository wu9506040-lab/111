"""SDD-M2-AI-SPEC-§10.9：AI 建议箱 API（只解析、鉴权、调服务、包装响应）。

严格边界：不写 SQL、不做业务判断、**不注册到 main.py**（由主理人统一装配）；
响应统一 {code,data,message}，错误码取 §10.9.2 唯一表，域内不自造。
tenant_id / review_by 只由网关注入，请求体出现即 422（Pydantic extra=forbid）。
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import Annotated, TypeVar, cast

from fastapi import APIRouter, Header, Query
from fastapi.responses import JSONResponse
from pydantic import Field

from backend.app.core.ai.credentials import (
    Operation,
    Credential,
    authorize,
    credential_for_scope,
)
from backend.app.core.ai.four_scenarios import TriggerKind
from backend.app.core.ai.red_lines import (
    AI_WRITE_DENIED,
    CONFLICT,
    CONFIRM_CONTRACT_INCOMPLETE,
    EVIDENCE_REF_MISSING,
    FORBIDDEN,
    INVALID_TRANSITION,
    LEAK_GUARD_VIOLATION,
    NOT_FOUND,
    PAYLOAD_SCHEMA_VIOLATION,
    REJECT_REASON_REQUIRED,
    REVOKE_CONTRACT_INCOMPLETE,
    AIError,
)
from backend.app.core.ai.suggestion_box import (
    ConfirmRequest,
    GenerationRequest,
    RejectRequest,
    RevokeRequest,
    SuggestionBox,
    parse_as_of,
)

router = APIRouter(prefix="/v1/ai", tags=["ai-suggestions"])
_box = SuggestionBox()


class TriggerRequest(GenerationRequest):
    """§10.7.1 手动/定时/事件触发统一载荷（继承 GenerationRequest 的强校验）。"""

    trigger_kind: TriggerKind
    scope: str = Field(min_length=1)
    actor: str = Field(min_length=1)


def _wrap(code: str, data: object, message: str = "") -> dict[str, object]:
    return {"code": code, "data": data, "message": message}


def _status_for(code: str) -> int:
    """§10.9.2 权威错误码 → HTTP 状态。"""
    if code in {FORBIDDEN, AI_WRITE_DENIED, LEAK_GUARD_VIOLATION}:
        return 403
    if code == NOT_FOUND:
        return 404
    if code in {CONFLICT, INVALID_TRANSITION}:
        return 409
    if code in {
        CONFIRM_CONTRACT_INCOMPLETE,
        REJECT_REASON_REQUIRED,
        REVOKE_CONTRACT_INCOMPLETE,
        PAYLOAD_SCHEMA_VIOLATION,
        EVIDENCE_REF_MISSING,
    }:
        return 422
    return 200


def _credential(scope: Annotated[str, Header(alias="X-AI-Scope")]) -> Credential:
    """网关 scope → 凭据；未知 scope fail-closed。"""
    return credential_for_scope(scope)


def _tenant(tenant_id: Annotated[str, Header(alias="X-Tenant-Id")]) -> str:
    return tenant_id


def _fail(exc: AIError) -> JSONResponse:
    return JSONResponse(
        status_code=_status_for(exc.code),
        content=_wrap(exc.code, {}, exc.message),
    )


_T = TypeVar("_T")


def _safe(call: Callable[..., _T], *args: object, **kwargs: object) -> _T | JSONResponse:
    try:
        return call(*args, **kwargs)
    except AIError as exc:
        return _fail(exc)


@router.post("/suggestions", response_model=None)
def create_suggestion(
    body: GenerationRequest,
    scope: Annotated[str, Header(alias="X-AI-Scope")],
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id")],
) -> dict[str, object] | JSONResponse:
    """POST /v1/ai/suggestions — scope ai:generate，AI 只 INSERT 建议。"""
    return _safe(
        _box.generate,
        body,
        tenant_id=_tenant(tenant_id),
        credential=_credential(scope),
    )


@router.get("/suggestions", response_model=None)
def list_suggestions(
    scope: Annotated[str, Header(alias="X-AI-Scope")],
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id")],
    state: Annotated[str | None, Query()] = None,
    suggestion_type: Annotated[str | None, Query(alias="type")] = None,
) -> dict[str, object] | JSONResponse:
    """GET /v1/ai/suggestions — scope ai:review，按 SLA 排序。"""
    rows = _safe(
        _box.list_suggestions,
        tenant_id=_tenant(tenant_id),
        credential=_credential(scope),
        state=state,
        suggestion_type=suggestion_type,
    )
    if isinstance(rows, JSONResponse):
        return rows
    return _wrap("OK", {"items": rows, "total": len(rows)})


@router.get("/suggestions/{suggestion_id}", response_model=None)
def get_suggestion(
    suggestion_id: str,
    scope: Annotated[str, Header(alias="X-AI-Scope")],
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id")],
) -> dict[str, object] | JSONResponse:
    result = _safe(
        _box.get_suggestion,
        suggestion_id,
        tenant_id=_tenant(tenant_id),
        credential=_credential(scope),
    )
    if isinstance(result, JSONResponse):
        return result
    return _wrap("OK", result)


@router.get("/suggestions/{suggestion_id}/history", response_model=None)
def get_history(
    suggestion_id: str,
    scope: Annotated[str, Header(alias="X-AI-Scope")],
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id")],
) -> dict[str, object] | JSONResponse:
    events = _safe(
        _box.history,
        suggestion_id,
        tenant_id=_tenant(tenant_id),
        credential=_credential(scope),
    )
    if isinstance(events, JSONResponse):
        return events
    return _wrap("OK", {"items": events})


@router.post("/suggestions/{suggestion_id}/confirm", response_model=None)
def confirm_suggestion(
    suggestion_id: str,
    body: ConfirmRequest,
    scope: Annotated[str, Header(alias="X-AI-Scope")],
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id")],
    reviewer: Annotated[str, Header(alias="X-Reviewer-Id")],
) -> dict[str, object] | JSONResponse:
    """POST .../confirm — scope ai:confirm（仅审核服务），review_by 网关注入。"""
    result = _safe(
        _box.confirm,
        suggestion_id,
        body,
        tenant_id=_tenant(tenant_id),
        credential=_credential(scope),
        review_by=reviewer,
    )
    if isinstance(result, JSONResponse):
        return result
    return _wrap(cast(str, result["code"]), result["data"])


@router.post("/suggestions/{suggestion_id}/reject", response_model=None)
def reject_suggestion(
    suggestion_id: str,
    body: RejectRequest,
    scope: Annotated[str, Header(alias="X-AI-Scope")],
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id")],
    reviewer: Annotated[str, Header(alias="X-Reviewer-Id")],
) -> dict[str, object] | JSONResponse:
    result = _safe(
        _box.reject,
        suggestion_id,
        body,
        tenant_id=_tenant(tenant_id),
        credential=_credential(scope),
        review_by=reviewer,
    )
    if isinstance(result, JSONResponse):
        return result
    return _wrap(cast(str, result["code"]), result["data"])


@router.post("/suggestions/{suggestion_id}/revoke", response_model=None)
def revoke_suggestion(
    suggestion_id: str,
    body: RevokeRequest,
    scope: Annotated[str, Header(alias="X-AI-Scope")],
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id")],
) -> dict[str, object] | JSONResponse:
    result = _safe(
        _box.revoke,
        suggestion_id,
        body,
        tenant_id=_tenant(tenant_id),
        credential=_credential(scope),
    )
    if isinstance(result, JSONResponse):
        return result
    return _wrap(cast(str, result["code"]), result["data"])


@router.get("/feedback", response_model=None)
def list_feedback(
    scope: Annotated[str, Header(alias="X-AI-Scope")],
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id")],
    suggestion_type: Annotated[str | None, Query(alias="type")] = None,
) -> dict[str, object] | JSONResponse:
    """GET /v1/ai/feedback — scope ai:review。"""
    credential = _credential(scope)
    try:
        authorize(credential, Operation.SELECT_FEEDBACK)
        records = [
            record.__dict__
            for record in _box.feedback_store.all()
            if record.tenant_id == _tenant(tenant_id)
            and (suggestion_type is None or record.suggestion_type == suggestion_type)
        ]
    except AIError as exc:
        return _fail(exc)
    return _wrap("OK", {"items": records})


@router.get("/feedback/context", response_model=None)
def feedback_context(
    scope: Annotated[str, Header(alias="X-AI-Scope")],
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id")],
    suggestion_type: Annotated[str, Query(alias="type")],
    limit: Annotated[int, Query(le=50)] = 50,
    since_days: Annotated[int, Query(le=90)] = 90,
) -> dict[str, object] | JSONResponse:
    """GET /v1/ai/feedback/context — scope ai:generate，纯文本负向样例。"""
    credential = _credential(scope)
    try:
        authorize(credential, Operation.SELECT_FEEDBACK)
        examples = _box.feedback_store.context(
            tenant_id=_tenant(tenant_id),
            suggestion_type=suggestion_type,
            limit=limit,
            since=timedelta(days=since_days),
        )
    except AIError as exc:
        return _fail(exc)
    return _wrap("OK", {"negative_examples": examples})


@router.post("/triggers/run", response_model=None)
def run_trigger(
    body: TriggerRequest,
    scope: Annotated[str, Header(alias="X-AI-Scope")],
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id")],
) -> dict[str, object] | JSONResponse:
    """POST /v1/ai/triggers/run — 三触发统一入口，as_of 必填无默认值。"""
    try:
        credential = _credential(scope)
        parse_as_of(body.as_of)  # as_of 必填无默认值，缺参即 LEAK_GUARD_VIOLATION
        payload = body.model_dump(exclude={"trigger_kind", "scope", "actor"})
        return _safe(
            _box.generate,
            GenerationRequest.model_validate(payload),
            tenant_id=_tenant(tenant_id),
            credential=credential,
        )
    except AIError as exc:
        return _fail(exc)


__all__ = ["router"]
