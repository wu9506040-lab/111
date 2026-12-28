"""受控 AI Agent 对话、流式输出与运行记录路由。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from backend.app.agent import ledger, orchestrator
from backend.app.api.auth_guard import (
    ROLE_ALL_OPERATORS,
    require_roles,
)
from backend.app.api.deps import ok
from backend.app.db.connection import db_session

router = APIRouter()

class AgentChatReq(BaseModel):
    question: str = Field(..., min_length=1, max_length=1000)
    context: dict[str, Any] = Field(default_factory=dict)
    history: list[dict[str, str]] = Field(default_factory=list, max_length=12)


@router.post("/agent/chat")
def agent_chat(
    body: AgentChatReq,
    user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> dict[str, Any]:
    # 强制使用签名 Token 解析出的真实角色覆写前端 context，杜绝角色伪造绕过 Harness 工具隔离
    safe_ctx = dict(body.context or {})
    safe_ctx["role"] = str(user.get("role") or "管理层")
    safe_ctx["username"] = str(user.get("username") or "admin")
    if "route" not in safe_ctx and safe_ctx.get("page"):
        safe_ctx["route"] = safe_ctx["page"]
    with db_session() as conn:
        return ok(orchestrator.ask_agent(conn, question=body.question, context=safe_ctx, history=body.history))


@router.post("/agent/chat/stream")
def agent_chat_stream(
    body: AgentChatReq,
    user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> StreamingResponse:
    """SSE 流式 AI 助手对话接口：实时返回中文业务查数进度、逐段文本与最终结构化溯源卡片。"""
    safe_ctx = dict(body.context or {})
    safe_ctx["role"] = str(user.get("role") or "管理层")
    safe_ctx["username"] = str(user.get("username") or "admin")
    if "route" not in safe_ctx and safe_ctx.get("page"):
        safe_ctx["route"] = safe_ctx["page"]
    gen = orchestrator.stream_agent_chat(
        question=body.question,
        context=safe_ctx,
        history=body.history,
    )
    return StreamingResponse(
        gen,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/agent/runs")
def agent_runs(limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
    with db_session() as conn:
        return ok(ledger.list_recent_runs(conn, limit=limit))
