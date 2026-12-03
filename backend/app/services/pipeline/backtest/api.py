"""S-PIPE-T04 单因子回测 API：``POST /v1/pipeline/backtest``。

只导出 ``router``，不注册 main.py。``tenant_id`` 由网关注入，``as_of`` 必填无默认；
协议 10 项由请求体提供并由 ``EvaluationProtocol.freeze`` 创建即冻结，原点数固定 12
不接受请求体自报。响应统一 ``{code, data, message}``，错误码只取权威表。
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from backend.app.core.contracts.requests import LEAK_GUARD_VIOLATION
from backend.app.core.guards.promote import PromoteError
from backend.app.core.temporal.knowledge_time import require_aware
from backend.app.services.backtest_service import EvaluationProtocol, ProtocolError
from backend.app.services.pipeline.backtest.backtest_orchestrator import (
    BacktestInput,
    OriginRow,
    run_backtest,
)
from backend.app.services.pipeline.shared.errors import PipelineError
from backend.app.services.pipeline.shared.known_at_assert import KnownAtAssertionError
from backend.app.services.pipeline.shared.response import error_response, ok

router = APIRouter(prefix="/v1/pipeline", tags=["pipeline-backtest"])


class ProtocolRequest(BaseModel):
    """评估协议 10 项；原点数由引擎固定 12，不进入请求体。"""

    model_config = ConfigDict(extra="forbid")

    origin_rule: str = Field(..., min_length=1)
    horizons: list[int] = Field(..., min_length=1)
    train_visibility: str = Field(..., min_length=1)
    known_at_filter: str = Field(..., min_length=1)
    window_strategy: str = Field(..., min_length=1)
    target_basis: str = Field(..., min_length=1)
    missing_policy: str = Field(..., min_length=1)
    metric_weights: str = Field(..., min_length=1)
    ci_method: str = Field(..., min_length=1)
    release_gate: str = Field(..., min_length=1)


class OriginRowRequest(BaseModel):
    """单原点观测行；三时间字段必填，拒绝 naive 与未来注入。"""

    model_config = ConfigDict(extra="forbid")

    ref: str = Field(..., min_length=1)
    origin: datetime
    known_at: datetime
    occurred_at: datetime
    baseline_wape: float = Field(..., ge=0.0)
    factor_wape: float = Field(..., ge=0.0)
    sample_n: int = Field(..., ge=0)


class BacktestCreateRequest(BaseModel):
    """12 原点回测请求体；``tenant_id`` 只在 header。"""

    model_config = ConfigDict(extra="forbid")

    draft_ref: str = Field(..., min_length=1)
    candidate_ref: str = Field(..., min_length=1)
    as_of: datetime | None = None
    n_comparisons: int = Field(..., gt=0)
    history_weeks: int = Field(..., ge=0)
    protocol: ProtocolRequest
    rows: list[OriginRowRequest] = Field(default_factory=list)
    coverage: float | None = None
    ci: tuple[float, float] | None = None
    actual_basis: str = "严格"


@router.post("/backtest", response_model=None)
def create_backtest(
    payload: BacktestCreateRequest,
    tenant_id: str = Header(..., alias="X-Tenant-Id", min_length=1),
) -> dict[str, object] | JSONResponse:
    """12 原点回测：未来注入整批拒绝；无历史进池挂观察；只记证据不下结论。"""
    if payload.as_of is None:
        return error_response(LEAK_GUARD_VIOLATION, "as_of 必填，无默认值")
    try:
        require_aware(payload.as_of, field="as_of")
    except ValueError:
        return error_response(LEAK_GUARD_VIOLATION, "as_of 必须为 aware datetime")

    protocol = EvaluationProtocol(
        origin_rule=payload.protocol.origin_rule,
        horizons=tuple(payload.protocol.horizons),
        train_visibility=payload.protocol.train_visibility,
        known_at_filter=payload.protocol.known_at_filter,
        window_strategy=payload.protocol.window_strategy,
        target_basis=payload.protocol.target_basis,
        missing_policy=payload.protocol.missing_policy,
        metric_weights=payload.protocol.metric_weights,
        ci_method=payload.protocol.ci_method,
        release_gate=payload.protocol.release_gate,
    )
    inp = BacktestInput(
        tenant_id=tenant_id,
        draft_ref=payload.draft_ref,
        candidate_ref=payload.candidate_ref,
        as_of=payload.as_of,
        protocol=protocol,
        history_weeks=payload.history_weeks,
        rows=tuple(
            OriginRow(
                ref=item.ref,
                origin=item.origin,
                known_at=item.known_at,
                occurred_at=item.occurred_at,
                baseline_wape=item.baseline_wape,
                factor_wape=item.factor_wape,
                sample_n=item.sample_n,
            )
            for item in payload.rows
        ),
        n_comparisons=payload.n_comparisons,
        coverage=payload.coverage,
        ci=payload.ci,
        actual_basis=payload.actual_basis,
    )
    try:
        record = run_backtest(inp)
    except (
        PipelineError,
        KnownAtAssertionError,
        ProtocolError,
        PromoteError,
    ) as exc:
        return error_response(str(getattr(exc, "code", "VALIDATION_ERROR")), str(exc))
    return ok(record.as_dict(), "回测结论：观察性（非实验），证据等级品类默认")


__all__ = ["router", "BacktestCreateRequest", "ProtocolRequest", "OriginRowRequest"]
