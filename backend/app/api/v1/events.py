"""M2 事件时间治理 API 路由（施工图纸 §9.6）：只解析校验、调内核、包 {code,data,message}。

严格边界：不写 SQL、不改 main.py（router 由总控统一注册）、不改 T01–T05 源文件。
- `extra=forbid` + 前置校验：类别字段入参即 EVENT_CATEGORY_READONLY（决策 82 双层第一层）。
- 查询 as_of 必填无默认：缺失 / naive 一律 LEAK_GUARD_VIOLATION。
- known_at / ingest_at 服务端注入；tenant_id 只由网关注入，请求体不接受。
- 当前数据为临时输入：进程内事件版本台账与审批台账；未来替换为 PG v_event_asof
  取数与正式审批服务时，本路由的请求/响应契约不变。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.app.core.contracts.requests import (
    EXTRA_FIELD_FORBIDDEN,
    LEAK_GUARD_VIOLATION,
    ContractViolation,
)
from backend.app.core.events.approval import (
    APPROVED,
    ApprovalRegistry,
    EventApprovalError,
    validate_declaration,
    validate_order,
    validate_trio,
)
from backend.app.core.events.event_asof import (
    is_event_visible,
    parse_event_time,
    project_event,
)
from backend.app.core.events.event_categories import derived_category

EVENT_CATEGORY_READONLY = "EVENT_CATEGORY_READONLY"
EVENT_TIME_INCOMPLETE = "EVENT_TIME_INCOMPLETE"
EVENT_WINDOW_INVALID = "EVENT_WINDOW_INVALID"
NOT_FOUND = "NOT_FOUND"
_CATEGORY_FIELDS = frozenset({"derived_category", "category", "category_display"})
_SERVER_FIELDS = frozenset({"known_at", "ingest_at", "tenant_id"})

router = APIRouter()
_approvals = ApprovalRegistry()
_event_versions: dict[str, list[dict[str, object]]] = {}


def wrap(code: str, data: object, message: str) -> dict[str, object]:
    """统一响应三字段（架构与编码约定 §3.3）。"""
    return {"code": code, "data": data, "message": message}


def _latest(event_id: str) -> dict[str, object] | None:
    versions = _event_versions.get(event_id)
    return versions[-1] if versions else None


class EventCreateRequest(BaseModel):
    """POST /v1/events 请求体；类别 / known_at / ingest_at / tenant_id 一律不接受。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    event_type: Literal["促销", "检修", "竞品", "天气", "政策", "其他"]
    entity_keys: dict[str, object] = Field(..., min_length=1)
    event_start_at: str
    event_end_at: str | None = None
    impact_strength: float = Field(..., ge=0.0, le=1.0)
    source_system: str = Field(..., min_length=1)
    business_known_at: str | None = None
    business_known_source: str | None = None
    business_known_approval_ref: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _guard(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        if _CATEGORY_FIELDS.intersection(data):
            raise ContractViolation(
                EVENT_CATEGORY_READONLY,
                "事件类别由数据库生成列判定，不接受人工指定（决策 77 / 82）",
            )
        server_fields = _SERVER_FIELDS.intersection(data)
        if server_fields:
            raise ContractViolation(
                EXTRA_FIELD_FORBIDDEN,
                f"字段 {sorted(server_fields)} 由服务端/网关注入，不接受请求体传值",
            )
        return data

    @model_validator(mode="after")
    def _trio_and_window(self) -> EventCreateRequest:
        business_known_at = parse_event_time(
            self.business_known_at, field="business_known_at"
        )
        try:
            validate_trio(
                business_known_at,
                self.business_known_source,
                self.business_known_approval_ref,
            )
        except EventApprovalError as exc:
            # Pydantic 只识别 ContractViolation 里的权威错误码；裸 ValueError 会退化为 value_error。
            raise ContractViolation(exc.code, exc.message) from exc
        start = parse_event_time(self.event_start_at, field="event_start_at")
        end = parse_event_time(self.event_end_at, field="event_end_at")
        if start is None:
            raise ContractViolation(EVENT_TIME_INCOMPLETE, "event_start_at 必填且须 aware")
        if end is not None and start > end:
            raise ContractViolation(EVENT_WINDOW_INVALID, "事件结束时间不得早于生效时间")
        return self


class EventsQuery(BaseModel):
    """GET 查询参数模型；as_of 必填无默认值。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    as_of: str
    event_type: str | None = None
    origin: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _require_as_of(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        if not data.get("as_of"):
            raise ContractViolation(
                LEAK_GUARD_VIOLATION,
                "as_of 必填无默认值：缺失视为防泄漏违规（决策 18）",
            )
        return data

    @field_validator("as_of")
    @classmethod
    def _as_of_aware(cls, value: str) -> str:
        parse_event_time(value, field="as_of")
        return value

    @field_validator("origin")
    @classmethod
    def _origin_aware(cls, value: str | None) -> str | None:
        if value is not None:
            parse_event_time(value, field="origin")
        return value


class DeclarationRequest(BaseModel):
    """声明业务更早已知：只发起审批，不直接放宽边界。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    business_known_at: str
    business_known_source: str = Field(..., min_length=1)


class DecisionRequest(BaseModel):
    """审批决定：批准才可绑定三字段；驳回理由必填。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    decision: Literal["APPROVED", "REJECTED"]
    reason: str | None = None


@router.post("/v1/events", status_code=201, response_model=None)
def create_event(
    request: EventCreateRequest,
) -> dict[str, object] | JSONResponse:
    """录入事件：known_at = ingest_at = 服务端时间；类别由系统重算。"""
    occurred_at = parse_event_time(request.event_start_at, field="event_start_at")
    event_end_at = parse_event_time(request.event_end_at, field="event_end_at")
    business_known_at = parse_event_time(
        request.business_known_at, field="business_known_at"
    )
    if occurred_at is None:
        return JSONResponse(
            status_code=422,
            content=wrap(EVENT_TIME_INCOMPLETE, None, "event_start_at 必填且须 aware"),
        )
    now = datetime.now(timezone.utc)
    try:
        validate_declaration(
            known_at=now,
            business_known_at=business_known_at,
            business_known_source=request.business_known_source,
            business_known_approval_ref=request.business_known_approval_ref,
            approval_status=_approvals.status(request.business_known_approval_ref or ""),
        )
    except EventApprovalError as exc:
        return JSONResponse(status_code=422, content=wrap(exc.code, None, exc.message))

    event_id = str(uuid.uuid4())
    row: dict[str, object] = {
        "event_id": event_id,
        "event_type": request.event_type,
        "entity_keys": request.entity_keys,
        "occurred_at": occurred_at.isoformat(),
        "event_end_at": event_end_at.isoformat() if event_end_at else None,
        "impact_strength": request.impact_strength,
        "source_system": request.source_system,
        "created_by": "role_event_writer",
        "known_at": now.isoformat(),
        "business_known_at": (
            business_known_at.isoformat() if business_known_at is not None else None
        ),
        "business_known_source": request.business_known_source,
        "business_known_approval_ref": request.business_known_approval_ref,
        "derived_category": derived_category(business_known_at),
        "ingest_at": now.isoformat(),
        "version_seq": 1,
        "source_ref": f"stub://event/{event_id}",
        "audit_ref": None,
    }
    _event_versions[event_id] = [row]
    return wrap("OK", project_event(row, known_at=now, business_known_at=business_known_at), "")


@router.get("/v1/events", response_model=None)
def list_events(query: Annotated[EventsQuery, Query()]) -> dict[str, object]:
    """事件列表：只投影 as_of 可见行；origin 存在时追加可用性与原因码。"""
    as_of = parse_event_time(query.as_of, field="as_of")
    if as_of is None:
        raise ContractViolation(LEAK_GUARD_VIOLATION, "as_of 必须为 aware datetime")
    origin = parse_event_time(query.origin, field="origin")
    rows: list[dict[str, object]] = []
    for versions in _event_versions.values():
        row = versions[-1]
        if query.event_type is not None and row.get("event_type") != query.event_type:
            continue
        known_at = parse_event_time(row.get("known_at"), field="known_at")
        business_known_at = parse_event_time(
            row.get("business_known_at"), field="business_known_at"
        )
        if known_at is None or not is_event_visible(
            known_at=known_at,
            business_known_at=business_known_at,
            as_of=as_of,
        ):
            continue
        rows.append(
            project_event(
                row,
                known_at=known_at,
                business_known_at=business_known_at,
                origin=origin,
            )
        )
    return wrap("OK", rows, "")


@router.post("/v1/events/approvals/{approval_ref}/decide", response_model=None)
def decide_approval(
    approval_ref: str,
    request: DecisionRequest,
) -> dict[str, object] | JSONResponse:
    """批准动作是唯一可绑定 business_known_at 三字段的入口（新版本行）。"""
    try:
        _approvals.decide(approval_ref, request.decision, reason=request.reason)
    except EventApprovalError as exc:
        return JSONResponse(status_code=422, content=wrap(exc.code, None, exc.message))
    if request.decision == APPROVED:
        declaration = _approvals.declaration(approval_ref)
        if declaration is not None and declaration.event_id in _event_versions:
            previous = _latest(declaration.event_id)
            if previous is None:
                return JSONResponse(
                    status_code=404, content=wrap(NOT_FOUND, None, "事件不存在")
                )
            business_known_at = parse_event_time(
                declaration.business_known_at, field="business_known_at"
            )
            bound = dict(previous)
            bound["business_known_at"] = declaration.business_known_at
            bound["business_known_source"] = declaration.business_known_source
            bound["business_known_approval_ref"] = approval_ref
            bound["derived_category"] = derived_category(business_known_at)
            raw_version = previous.get("version_seq")
            version = (
                raw_version
                if isinstance(raw_version, int) and not isinstance(raw_version, bool)
                else 0
            )
            bound["version_seq"] = version + 1
            _event_versions[declaration.event_id].append(bound)
    return wrap(
        "OK",
        {"approval_ref": approval_ref, "status": request.decision},
        "",
    )


@router.get("/v1/events/approvals/{approval_ref}/audit", response_model=None)
def approval_audit(approval_ref: str) -> dict[str, object]:
    """append-only 审批审计，引用可点开且与绑定载荷一致。"""
    return wrap("OK", [dict(item) for item in _approvals.audit(approval_ref)], "")


@router.post("/v1/events/{event_id}/declare-business-known", response_model=None)
def declare_business_known(
    event_id: str,
    request: DeclarationRequest,
) -> dict[str, object] | JSONResponse:
    """仅发起审批：返回 PENDING 引用，不直接放宽知识边界。"""
    row = _latest(event_id)
    if row is None:
        return JSONResponse(status_code=404, content=wrap(NOT_FOUND, None, "事件不存在"))
    business_known_at = parse_event_time(
        request.business_known_at, field="business_known_at"
    )
    known_at = parse_event_time(row.get("known_at"), field="known_at")
    if business_known_at is None or known_at is None:
        return JSONResponse(
            status_code=422,
            content=wrap(EVENT_TIME_INCOMPLETE, None, "时间字段缺失或不是 aware datetime"),
        )
    try:
        validate_order(business_known_at, known_at)
    except EventApprovalError as exc:
        return JSONResponse(status_code=422, content=wrap(exc.code, None, exc.message))
    declaration = _approvals.declare(
        event_id=event_id,
        business_known_at=business_known_at,
        business_known_source=request.business_known_source,
    )
    return wrap("OK", declaration.as_dict(), "")


@router.get("/v1/events/{event_id}", response_model=None)
def get_event(
    event_id: str,
    query: Annotated[EventsQuery, Query()],
) -> dict[str, object] | JSONResponse:
    """单事件：同样强制 as_of，缺参 / naive 一律 LEAK_GUARD_VIOLATION。"""
    as_of = parse_event_time(query.as_of, field="as_of")
    if as_of is None:
        raise ContractViolation(LEAK_GUARD_VIOLATION, "as_of 必须为 aware datetime")
    row = _latest(event_id)
    if row is None:
        return JSONResponse(status_code=404, content=wrap(NOT_FOUND, None, "事件不存在"))
    known_at = parse_event_time(row.get("known_at"), field="known_at")
    business_known_at = parse_event_time(
        row.get("business_known_at"), field="business_known_at"
    )
    if known_at is None or not is_event_visible(
        known_at=known_at,
        business_known_at=business_known_at,
        as_of=as_of,
    ):
        return JSONResponse(
            status_code=422,
            content=wrap(LEAK_GUARD_VIOLATION, None, "事件可知时间晚于 as_of 或不存在"),
        )
    origin = parse_event_time(query.origin, field="origin")
    return wrap(
        "OK",
        project_event(
            row,
            known_at=known_at,
            business_known_at=business_known_at,
            origin=origin,
        ),
        "",
    )


__all__ = ["router"]
