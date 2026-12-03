"""S-PIPE-T06 API：``POST /v1/pipeline/push/confirm`` 与 ``POST /v1/pipeline/promote``。

只导出 ``router``，不注册 main.py（由主理人统一装配）。``tenant_id`` 由网关注入，
``as_of`` 必填无默认且必须 aware；响应统一 ``{code, data, message}``。

- push/confirm：默认「暂不启用」、逐条确认、``extra=forbid`` 拒绝批量字段；
  四态结论与三项前置验证只取服务端推送卡，客户不能自带结论背书。
- promote：只做参数编排与转发，八门禁判定全部由既有 ``promote()`` 完成；
  不存在第二条生效路径。
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from backend.app.core.guards.promote import PromoteError
from backend.app.services.pipeline.push.confirm_service import (
    DECISION_HOLD,
    Prerequisites,
    assert_no_batch_field,
    record_confirmation,
)
from backend.app.services.pipeline.push.promote_bridge import bridge_promote
from backend.app.services.pipeline.push.push_card import get_push_card
from backend.app.services.pipeline.shared.errors import (
    PIPE_GATE_NOT_PASSED,
    PIPE_KNOWN_AT_ASSERT,
    PipelineError,
    http_status_for,
)
from backend.app.services.pipeline.shared.response import (
    error_response,
    exception_response,
    ok,
    wrap_response,
)

router = APIRouter(prefix="/v1/pipeline", tags=["pipeline-push"])


class ConfirmRequest(BaseModel):
    """客户第 2 次点击入参：默认暂不启用，无批量同意入参。"""

    model_config = ConfigDict(extra="forbid")
    feature_id: str = Field(..., min_length=1)
    version: str = Field(..., min_length=1)
    decision: Literal["同意", "暂不启用"] = DECISION_HOLD
    business_semantic_ref: str = Field(..., min_length=1)
    reason_code: str = Field(..., min_length=1)
    as_of: datetime | None = None
    confirmation_ref: str | None = None


class LeakAssertionsRequest(BaseModel):
    """四道防泄漏闸断言，全部必填，不带默认值。"""

    model_config = ConfigDict(extra="forbid")
    sales: bool
    feature: bool
    event: bool
    actual: bool


class PromoteRequest(BaseModel):
    """生效入参：参数编排后原样转发 promote()，不自造通过状态。"""

    model_config = ConfigDict(extra="forbid")
    feature_id: str = Field(..., min_length=1)
    version: str = Field(..., min_length=1)
    experiment_id: str = Field(..., min_length=1)
    model_version: str = Field(..., min_length=1)
    snapshot_id: str = Field(..., min_length=1)
    as_of: str = Field(..., min_length=1)
    evidence_grade: str = Field(..., min_length=1)
    protocol_frozen: bool
    primary_metric: str = Field(..., min_length=1)
    n_comparisons: int = Field(..., gt=0)
    sample_n: int = Field(..., ge=0)
    verdict: str = Field(..., min_length=1)
    actual_basis_complete: bool
    leak_assertions: LeakAssertionsRequest
    effect_size_pp: float | None = None
    ci_lower: float | None = None
    ci_upper: float | None = None
    bias_not_worse: bool
    segments_no_regression: bool
    window_stability: bool
    cost_acceptable: bool
    model_card_complete: bool
    rollback_plan_complete: bool
    approval_ref: str | None = None


def _aware_as_of(value: datetime | None) -> datetime | JSONResponse:
    if value is None:
        return error_response(PIPE_KNOWN_AT_ASSERT, "as_of 必填，无默认值")
    if value.tzinfo is None or value.utcoffset() is None:
        return error_response(PIPE_KNOWN_AT_ASSERT, "as_of 必须为 aware datetime")
    return value


@router.post("/push/confirm", response_model=None)
def confirm_push(
    payload: ConfirmRequest,
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id", min_length=1)],
) -> dict[str, object] | JSONResponse:
    """逐条确认：四态结论来自服务端推送卡，客户只补业务语义与理由码。"""
    raw = payload.model_dump(exclude_none=True)
    try:
        assert_no_batch_field(raw)
    except PipelineError as exc:
        return error_response(exc.code, exc.message)

    card = get_push_card(tenant_id, payload.feature_id, payload.version)
    if card is None:
        return error_response(
            PIPE_GATE_NOT_PASSED,
            "因子不在推送区：仅 T05 四态准入「启用」的因子可逐条确认",
        )
    checked = _aware_as_of(payload.as_of)
    if isinstance(checked, JSONResponse):
        return checked

    # Prerequisites 只取服务端推送卡，不接受客户端自报（A30）。
    prerequisites: Prerequisites = card.prerequisites
    try:
        record = record_confirmation(
            card,
            decision=payload.decision,
            business_semantic_ref=payload.business_semantic_ref,
            reason_code=payload.reason_code,
            as_of=checked,
            prerequisites=prerequisites,
            confirmation_ref=payload.confirmation_ref,
        )
    except PipelineError as exc:
        return JSONResponse(
            status_code=http_status_for(exc.code),
            content=wrap_response(exc.code, None, exc.message),
        )
    return ok(
        {
            **record.as_dict(),
            "narrative": card.narrative,
            "evidence_grade": card.evidence_grade,
            "evidence_ref": card.evidence_ref,
            "responsibility_boundary": record.responsibility_boundary,
        },
        "逐条确认已留痕：同意仅作启用决策，不为统计正确性背书",
    )


@router.post("/promote", response_model=None)
def promote_factor(
    payload: PromoteRequest,
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id", min_length=1)],
) -> dict[str, object] | JSONResponse:
    """唯一生效入口：只做参数编排与转发，门禁判定交给 promote()。"""
    forward = {
        "experiment_id": payload.experiment_id,
        "model_version": payload.model_version,
        "snapshot_id": payload.snapshot_id,
        "as_of": payload.as_of,
        "evidence_grade": payload.evidence_grade,
        "protocol_frozen": payload.protocol_frozen,
        "primary_metric": payload.primary_metric,
        "n_comparisons": payload.n_comparisons,
        "sample_n": payload.sample_n,
        "verdict": payload.verdict,
        "actual_basis_complete": payload.actual_basis_complete,
        "leak_assertions": {
            "sales": payload.leak_assertions.sales,
            "feature": payload.leak_assertions.feature,
            "event": payload.leak_assertions.event,
            "actual": payload.leak_assertions.actual,
        },
        "effect_size_pp": payload.effect_size_pp,
        "ci_lower": payload.ci_lower,
        "ci_upper": payload.ci_upper,
        "bias_not_worse": payload.bias_not_worse,
        "segments_no_regression": payload.segments_no_regression,
        "window_stability": payload.window_stability,
        "cost_acceptable": payload.cost_acceptable,
        "model_card_complete": payload.model_card_complete,
        "rollback_plan_complete": payload.rollback_plan_complete,
        "approval_ref": payload.approval_ref,
    }
    try:
        state = bridge_promote(
            forward,
            tenant_id=tenant_id,
            feature_id=payload.feature_id,
            version=payload.version,
        )
    except PromoteError as exc:
        return exception_response(exc)
    except PipelineError as exc:
        return error_response(exc.code, exc.message)
    return ok(state.as_dict(), "promote() 八门禁全绿，已生效，下个预测周期体现")


__all__ = ["router", "ConfirmRequest", "PromoteRequest"]
