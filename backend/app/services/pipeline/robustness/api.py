"""S-PIPE-T05 API：``POST /v1/pipeline/robustness`` 与 ``GET /v1/pipeline/eliminations``。

只导出 ``router``，不注册 main.py（由主理人统一装配）。``tenant_id`` 由网关注入，
``as_of`` 必填无默认且必须 aware；响应统一 ``{code, data, message}``，错误码只取权威表。
淘汰清单为只读工作区：返回审计快照，不弹窗、不推送、不占客户决策位。
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Header, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from backend.app.core.contracts.requests import LEAK_GUARD_VIOLATION
from backend.app.core.temporal.knowledge_time import require_aware
from backend.app.services.backtest_service import FrozenProtocol, ProtocolError
from backend.app.services.pipeline.robustness.admission_pollution import (
    PollutionFinding,
    PollutionRow,
    PollutionSpec,
    detect_pollution,
)
from backend.app.services.pipeline.robustness.admission_routing import (
    RoutingInput,
    route_shortage,
)
from backend.app.services.pipeline.robustness.admission_service import (
    AdmissionInput,
    UpgradeCheck,
    evaluate_admission,
)
from backend.app.services.pipeline.robustness.admission_thresholds import (
    DimensionInput,
    DimensionVerdict,
    evaluate_dimension,
)
from backend.app.services.pipeline.robustness.holdout import HoldoutInput
from backend.app.services.pipeline.robustness.robustness_service import (
    RobustnessInput,
    get_eliminations,
    run_robustness,
)
from backend.app.services.pipeline.robustness.split_group import (
    GroupResult,
    GroupSplitInput,
)
from backend.app.services.pipeline.robustness.split_time import (
    SegmentResult,
    TimeSplitInput,
)
from backend.app.services.pipeline.shared.errors import PIPE_EVIDENCE_INSUFFICIENT
from backend.app.services.pipeline.shared.response import error_response, ok

router = APIRouter(prefix="/v1/pipeline", tags=["pipeline-robustness"])


class SegmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = Field(..., min_length=1)
    effect_pp: float | None = None
    ci_lower: float | None = None
    sample_n: int = Field(default=0, ge=0)


class TimeSplitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    first: SegmentRequest
    second: SegmentRequest


class GroupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    group_ref: str = Field(..., min_length=1)
    passed: bool
    sku_count: int = Field(default=0, ge=0)
    group_sku_total: int = Field(default=0, ge=0)
    contribution_share: float = Field(default=0.0, ge=0.0, le=1.0)
    effect_pp: float | None = None
    ci_lower: float | None = None
    sample_n: int = Field(default=0, ge=0)


class GroupSplitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    groups: list[GroupRequest] = Field(default_factory=list)


class FrozenProtocolRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    protocol_id: str = Field(..., min_length=1)
    digest: str = Field(..., min_length=1)
    canonical: str = Field(..., min_length=1)
    frozen: bool = True


class HoldoutRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    frozen: FrozenProtocolRequest
    protocol_observed: dict[str, Any] = Field(default_factory=dict)
    holdout_weeks: int = 12
    train_cutoff_weeks: int = 12
    holdout_used_in_training: bool = False
    holdout_effect_pp: float | None = None
    holdout_ci_lower: float | None = None
    train_direction: int = 1
    holdout_sample_n: int = Field(default=0, ge=0)


class PollutionRowRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ref: str = Field(..., min_length=1)
    known_at: datetime | None = None
    occurred_at: datetime | None = None


class PollutionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str = Field(..., min_length=1)
    rows: list[PollutionRowRequest] = Field(default_factory=list)
    known_at_derivable: bool | None = None
    gate_passed: bool | None = None
    as_of_upper_bound: datetime | None = None
    detrended_ci_lower: float | None = None
    shift_sign_flip: bool = False
    reverse_lag_equal_strength: bool = False
    deseasonal_ci_lower: float | None = None
    resonance_share: float | None = None
    after_event_effect_pp: float | None = None
    after_event_ci_lower: float | None = None
    single_group_contribution: float | None = None
    alpha_corrected_significant: bool | None = None
    null_rate: float | None = None
    outlier_density: float | None = None


class ShortageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str = Field(..., min_length=1)
    history_weeks: int = 0
    coverage: float | None = None
    valid_week_ratio: float | None = None
    max_gap_weeks: int = 0
    sample_n: int = Field(default=0, ge=0)
    n_eff: int = Field(default=0, ge=0)
    current_tier: str = "L0"


class DimensionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(..., min_length=1)
    measured: float | None = None
    evidence_ref: str = ""
    sign_consistent: bool | None = None


class UpgradeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_upgrade: bool = False
    sample_ok: bool = False
    continuity_ok: bool = False
    significance_ok: bool = False
    no_hard_block: bool = False


class RobustnessRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    candidate_ref: str = Field(..., min_length=1)
    as_of: datetime | None = None
    time: TimeSplitRequest
    group: GroupSplitRequest
    holdout: HoldoutRequest
    pollution: PollutionRequest | None = None
    shortage: ShortageRequest | None = None
    dimensions: list[DimensionRequest] = Field(default_factory=list)
    upgrade: UpgradeRequest = Field(default_factory=UpgradeRequest)
    subgroup_persistable: bool = False
    subgroup_scope: str | None = None
    n_comparisons: int = Field(default=1, gt=0)


def _aware_as_of(value: datetime | None) -> datetime | JSONResponse:
    if value is None:
        return error_response(LEAK_GUARD_VIOLATION, "as_of 必填，无默认值")
    try:
        return require_aware(value, field="as_of")
    except ValueError:
        return error_response(LEAK_GUARD_VIOLATION, "as_of 必须为 aware datetime")


@router.post("/robustness", response_model=None)
def create_robustness(
    payload: RobustnessRequest,
    tenant_id: str = Header(..., alias="X-Tenant-Id", min_length=1),
) -> dict[str, object] | JSONResponse:
    """三道串联 + §8.15 准入判定：硬拦落拒绝审计，非泄漏落降级事件。"""
    checked = _aware_as_of(payload.as_of)
    if isinstance(checked, JSONResponse):
        return checked
    as_of = checked

    time_input = TimeSplitInput(
        tenant_id=tenant_id,
        candidate_ref=payload.candidate_ref,
        as_of=as_of,
        first=SegmentResult(
            label=payload.time.first.label,
            effect_pp=payload.time.first.effect_pp,
            ci_lower=payload.time.first.ci_lower,
            sample_n=payload.time.first.sample_n,
        ),
        second=SegmentResult(
            label=payload.time.second.label,
            effect_pp=payload.time.second.effect_pp,
            ci_lower=payload.time.second.ci_lower,
            sample_n=payload.time.second.sample_n,
        ),
    )
    group_input = GroupSplitInput(
        tenant_id=tenant_id,
        candidate_ref=payload.candidate_ref,
        as_of=as_of,
        groups=tuple(
            GroupResult(
                group_ref=item.group_ref,
                passed=item.passed,
                sku_count=item.sku_count,
                group_sku_total=item.group_sku_total,
                contribution_share=item.contribution_share,
                effect_pp=item.effect_pp,
                ci_lower=item.ci_lower,
                sample_n=item.sample_n,
            )
            for item in payload.group.groups
        ),
    )
    holdout = payload.holdout
    frozen = FrozenProtocol(
        protocol_id=holdout.frozen.protocol_id,
        digest=holdout.frozen.digest,
        canonical=holdout.frozen.canonical,
        frozen=holdout.frozen.frozen,
    )
    holdout_input = HoldoutInput(
        tenant_id=tenant_id,
        candidate_ref=payload.candidate_ref,
        as_of=as_of,
        frozen=frozen,
        protocol_observed=holdout.protocol_observed,
        holdout_weeks=holdout.holdout_weeks,
        train_cutoff_weeks=holdout.train_cutoff_weeks,
        holdout_used_in_training=holdout.holdout_used_in_training,
        holdout_effect_pp=holdout.holdout_effect_pp,
        holdout_ci_lower=holdout.holdout_ci_lower,
        train_direction=holdout.train_direction,
        holdout_sample_n=holdout.holdout_sample_n,
    )

    pollution: PollutionFinding | None = None
    if payload.pollution is not None:
        pollution_item = payload.pollution
        try:
            pollution = detect_pollution(
                PollutionSpec(
                    kind=pollution_item.kind,
                    tenant_id=tenant_id,
                    candidate_ref=payload.candidate_ref,
                    as_of=as_of,
                    origin=as_of,
                    rows=tuple(
                        PollutionRow(
                            ref=row.ref,
                            known_at=row.known_at,
                            occurred_at=row.occurred_at,
                        )
                        for row in pollution_item.rows
                    ),
                    known_at_derivable=pollution_item.known_at_derivable,
                    gate_passed=pollution_item.gate_passed,
                    as_of_upper_bound=pollution_item.as_of_upper_bound,
                    detrended_ci_lower=pollution_item.detrended_ci_lower,
                    shift_sign_flip=pollution_item.shift_sign_flip,
                    reverse_lag_equal_strength=pollution_item.reverse_lag_equal_strength,
                    deseasonal_ci_lower=pollution_item.deseasonal_ci_lower,
                    resonance_share=pollution_item.resonance_share,
                    after_event_effect_pp=pollution_item.after_event_effect_pp,
                    after_event_ci_lower=pollution_item.after_event_ci_lower,
                    single_group_contribution=pollution_item.single_group_contribution,
                    alpha_corrected_significant=pollution_item.alpha_corrected_significant,
                    null_rate=pollution_item.null_rate,
                    outlier_density=pollution_item.outlier_density,
                )
            )
        except ValueError as exc:
            return error_response(PIPE_EVIDENCE_INSUFFICIENT, str(exc))

    shortage = None
    if payload.shortage is not None:
        shortage_item = payload.shortage
        try:
            shortage = route_shortage(
                RoutingInput(
                    tenant_id=tenant_id,
                    candidate_ref=payload.candidate_ref,
                    kind=shortage_item.kind,
                    as_of=as_of,
                    evidence_ref=pollution.evidence_ref if pollution else "",
                    history_weeks=shortage_item.history_weeks,
                    coverage=shortage_item.coverage,
                    valid_week_ratio=shortage_item.valid_week_ratio,
                    max_gap_weeks=shortage_item.max_gap_weeks,
                    sample_n=shortage_item.sample_n,
                    n_eff=shortage_item.n_eff,
                    current_tier=shortage_item.current_tier,
                )
            )
        except ValueError as exc:
            return error_response(PIPE_EVIDENCE_INSUFFICIENT, str(exc))

    dimensions: tuple[DimensionVerdict, ...] = tuple(
        evaluate_dimension(
            DimensionInput(
                name=item.name,
                measured=item.measured,
                evidence_ref=item.evidence_ref,
                sign_consistent=item.sign_consistent,
            )
        )
        for item in payload.dimensions
    )

    try:
        robustness = run_robustness(
            RobustnessInput(
                tenant_id=tenant_id,
                candidate_ref=payload.candidate_ref,
                as_of=as_of,
                time=time_input,
                group=group_input,
                holdout=holdout_input,
                n_comparisons=payload.n_comparisons,
            )
        )
        admission = evaluate_admission(
            AdmissionInput(
                tenant_id=tenant_id,
                candidate_ref=payload.candidate_ref,
                as_of=as_of,
                verdict=robustness.overall_verdict,
                pollution=pollution,
                shortage=shortage,
                dimensions=dimensions,
                subgroup_persistable=payload.subgroup_persistable
                or robustness.group_verdict.subgroup_persistable,
                subgroup_scope=payload.subgroup_scope or robustness.group_verdict.subgroup_scope,
                request_upgrade=payload.upgrade.request_upgrade,
                upgrade_check=UpgradeCheck(
                    sample_ok=payload.upgrade.sample_ok,
                    continuity_ok=payload.upgrade.continuity_ok,
                    significance_ok=payload.upgrade.significance_ok,
                    no_hard_block=payload.upgrade.no_hard_block,
                ),
                n_comparisons=payload.n_comparisons,
            )
        )
    except (ProtocolError, ValueError) as exc:
        return error_response(PIPE_EVIDENCE_INSUFFICIENT, str(exc))

    return ok(
        {
            "robustness": robustness.as_dict(),
            "admission": admission.as_dict(),
        },
        "稳健性三道 + 准入判定完成：结论为观察性证据，证据等级品类默认",
    )


@router.get("/eliminations", response_model=None)
def list_eliminations(
    tenant_id: str = Header(..., alias="X-Tenant-Id", min_length=1),
    as_of: Annotated[datetime | None, Query()] = None,
) -> dict[str, object] | JSONResponse:
    """淘汰清单只读工作区：客户查状态卡可见，系统不推送、不弹窗。"""
    checked = _aware_as_of(as_of)
    if isinstance(checked, JSONResponse):
        return checked
    return ok(
        {
            "visibility": "只读工作区（不推送、不弹窗）",
            "as_of": checked.isoformat(),
            "eliminations": [row for row in get_eliminations(tenant_id) if row.get("event_id")],
        },
        "淘汰清单：仅硬拦类落此表，非泄漏污染落观察 / 限子群降级事件",
    )


__all__ = ["router", "RobustnessRequest", "PollutionRequest", "HoldoutRequest"]
