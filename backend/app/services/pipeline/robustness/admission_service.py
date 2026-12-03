"""S-PIPE-T05 / A33–A35：§8.15.4 四态准入流转与观察→启用升级条件。

权威源：8步流水线-设计.md §8.15.0/§8.15.4、SDD规格-8步流水线.md A33/A34/A35、
8步流水线-任务拆解.md §4 T05。

纪律：
- 三态结论 + 硬拦标志 + 分流结果 → 四态（启用/观察/限子群/拒绝）单向映射，
  四态不反写三态、不新增第五个结论词；映射经 T01 ``map_verdict_to_admission``
  与 ``ADMISSION`` 状态机校验，非法流转物理拒绝；
- 硬拦（泄漏 / 无时间戳 / 门禁未过）→ 拒绝，必写 append-only 淘汰审计；
- 非泄漏污染 / 数据少 / 方向存疑 → 观察或限子群，写降级事件，零预测影响；
- 观察→启用升级四条件（样本量 / 连续性 / 显著性 / 无硬拦）同时满足才升级，
  缺一保持观察并写 ``PIPE_ADMISSION_UPGRADE_UNMET``；升级复核检出泄漏转拒绝。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Final

from backend.app.services.pipeline.robustness.admission_pollution import (
    PollutionFinding,
)
from backend.app.services.pipeline.robustness.admission_routing import (
    TIER_L0,
    RoutingDecision,
    SourceLabel,
)
from backend.app.services.pipeline.robustness.admission_thresholds import (
    DimensionVerdict,
    all_passed,
)
from backend.app.services.pipeline.robustness.robustness_service import (
    HARD_BLOCK_CODES,
    DegradationEvent,
    EliminationRecord,
    append_elimination,
    append_trace_event,
)
from backend.app.services.pipeline.shared.errors import (
    OK,
    PIPE_ADMISSION_LIMITED,
    PIPE_ADMISSION_OBSERVE,
    PIPE_ADMISSION_REJECTED,
    PIPE_ADMISSION_UPGRADE_UNMET,
    PIPE_GATE_NOT_PASSED,
)
from backend.app.services.pipeline.shared.refs import deterministic_ref
from backend.app.services.pipeline.shared.state_machine import (
    ADMISSION,
    ADMISSION_ENABLED,
    ADMISSION_LIMITED,
    ADMISSION_OBSERVE,
    ADMISSION_REJECTED,
    StateMachineError,
    THREE_VERDICTS,
    UPGRADE_CONDITIONS,
    VERDICT_FAIL,
    VERDICT_INSUFFICIENT,
    VERDICT_PASS,
    map_verdict_to_admission,
)

THRESHOLD_REF: Final = "robustness.admission.v1"


@dataclass(frozen=True)
class UpgradeCheck:
    """观察→启用升级四条件（四项同时满足才升级，缺一保持观察）。"""

    sample_ok: bool
    continuity_ok: bool
    significance_ok: bool
    no_hard_block: bool


@dataclass(frozen=True)
class AdmissionInput:
    """准入判定输入：三态结论 + 硬拦标志 + 污染 / 分流 / 五维 + 当前四态。"""

    tenant_id: str
    candidate_ref: str
    as_of: datetime
    verdict: str
    current_state: str = ADMISSION_OBSERVE
    pollution: PollutionFinding | None = None
    shortage: RoutingDecision | None = None
    dimensions: tuple[DimensionVerdict, ...] = ()
    subgroup_persistable: bool = False
    subgroup_scope: str | None = None
    request_upgrade: bool = False
    upgrade_check: UpgradeCheck | None = None
    hard_block_codes: tuple[str, ...] = ()
    n_comparisons: int = 1
    alpha_family: float | None = None


@dataclass(frozen=True)
class AdmissionDecision:
    """四态准入输出：去向 / 原因码 / 来源标记 / 升级缺失项 / 审计与事件引用。"""

    tenant_id: str
    candidate_ref: str
    as_of: datetime
    verdict: str
    admission_state: str
    reason_code: str
    hard_block: bool
    pollution_kind: str | None
    source_label: tuple[SourceLabel, ...]
    pool_tier: str
    subgroup_scope: str | None
    evidence_ref: str
    missing_upgrade_conditions: tuple[str, ...]
    elimination_ref: str | None
    trace_event_ref: str | None
    prediction_eligible: bool

    def as_dict(self) -> dict[str, object]:
        return {
            "tenant_id": self.tenant_id,
            "candidate_ref": self.candidate_ref,
            "as_of": self.as_of,
            "verdict": self.verdict,
            "admission_state": self.admission_state,
            "reason_code": self.reason_code,
            "hard_block": self.hard_block,
            "pollution_kind": self.pollution_kind,
            "source_label": [item.as_dict() for item in self.source_label],
            "pool_tier": self.pool_tier,
            "subgroup_scope": self.subgroup_scope,
            "evidence_ref": self.evidence_ref,
            "missing_upgrade_conditions": list(self.missing_upgrade_conditions),
            "elimination_ref": self.elimination_ref,
            "trace_event_ref": self.trace_event_ref,
            "prediction_eligible": self.prediction_eligible,
        }


def _missing_upgrade(check: UpgradeCheck | None) -> tuple[str, ...]:
    met = {
        "样本量": check.sample_ok if check else False,
        "连续性": check.continuity_ok if check else False,
        "显著性": check.significance_ok if check else False,
        "无硬拦": check.no_hard_block if check else False,
    }
    return tuple(name for name in UPGRADE_CONDITIONS if not met.get(name, False))


def _human_reason(state: str, reason_code: str, missing: tuple[str, ...]) -> str:
    if state == ADMISSION_REJECTED:
        return "未通过检验：命中硬拦清单，自动路径终止，客户可补充说明后重提"
    if reason_code == PIPE_ADMISSION_UPGRADE_UNMET:
        return f"未通过检验：升级条件尚缺 {', '.join(missing)}，保持观察继续看"
    if state == ADMISSION_LIMITED:
        return "未通过检验：仅在达标子群范围继续，其他范围零预测影响"
    if state == ADMISSION_OBSERVE:
        return "未通过检验：证据尚未达标，挂观察池等达标自动重评，客户无需操作"
    return "证据充分，进入推送确认（客户第 2 次点击前零预测影响）"


def evaluate_admission(inp: AdmissionInput) -> AdmissionDecision:
    """三态 + 硬拦 → 四态；写淘汰审计或降级事件；校验非法流转。"""
    if inp.verdict not in THREE_VERDICTS:
        raise StateMachineError(
            PIPE_GATE_NOT_PASSED,
            f"非法结论词 {inp.verdict!r}：只允许 通过 / 不通过 / 证据不足",
        )
    pollution = inp.pollution
    shortage = inp.shortage
    hard_block = (pollution.hard_block if pollution is not None else False) or any(
        code in HARD_BLOCK_CODES for code in inp.hard_block_codes
    )
    triggered = shortage is not None and shortage.triggered
    source_label: tuple[SourceLabel, ...] = ()
    pool_tier = TIER_L0
    if shortage is not None and shortage.triggered:
        source_label = shortage.source_label
        pool_tier = shortage.pool_tier
    missing: tuple[str, ...] = ()

    if hard_block:
        # 硬拦封闭清单：跳过五维判定，直接拒绝（写淘汰审计）。
        target = map_verdict_to_admission(VERDICT_FAIL, hard_block=True)
        reason_code = (
            pollution.reason_code if pollution is not None and pollution.hard_block
            else PIPE_ADMISSION_REJECTED
        )
    elif inp.current_state == ADMISSION_REJECTED:
        raise StateMachineError(PIPE_GATE_NOT_PASSED, "拒绝为终态，不得再流转")
    elif inp.request_upgrade and inp.current_state in (ADMISSION_OBSERVE, ADMISSION_LIMITED):
        missing = _missing_upgrade(inp.upgrade_check)
        if missing:
            target = inp.current_state
            reason_code = PIPE_ADMISSION_UPGRADE_UNMET
        else:
            target = map_verdict_to_admission(VERDICT_PASS, hard_block=False)
            reason_code = OK
    elif inp.current_state == ADMISSION_ENABLED and inp.verdict in (
        VERDICT_FAIL,
        VERDICT_INSUFFICIENT,
    ):
        # 生效后跟踪四条件未达 → 观察（效果预警），不是拒绝。
        target = map_verdict_to_admission(
            inp.verdict,
            hard_block=False,
            shortage_kind=None,
        )
        reason_code = PIPE_ADMISSION_OBSERVE
    else:
        # 首次准入判定：分流优先于污染，污染优先于五维结论。
        if triggered and shortage is not None:
            target = shortage.admission_state
            reason_code = shortage.reason_code
        elif pollution is not None and pollution.detected:
            target = pollution.admission_state
            reason_code = pollution.reason_code
        elif inp.verdict == VERDICT_PASS and all_passed(inp.dimensions):
            target = map_verdict_to_admission(VERDICT_PASS, hard_block=False)
            reason_code = OK
        elif inp.verdict == VERDICT_FAIL:
            target = map_verdict_to_admission(
                VERDICT_FAIL,
                hard_block=False,
                subgroup_persistable=inp.subgroup_persistable,
            )
            reason_code = (
                PIPE_ADMISSION_LIMITED if target == ADMISSION_LIMITED else PIPE_ADMISSION_OBSERVE
            )
        else:
            target = map_verdict_to_admission(VERDICT_INSUFFICIENT, hard_block=False)
            reason_code = PIPE_ADMISSION_OBSERVE

    if target != inp.current_state:
        ADMISSION.assert_transition(inp.current_state, target)

    evidence = pollution.evidence_ref if pollution is not None else deterministic_ref(
        "evidence", inp.tenant_id, inp.candidate_ref, THRESHOLD_REF
    )
    human = _human_reason(target, reason_code, missing)

    elimination_ref: str | None = None
    trace_event_ref: str | None = None
    if target == ADMISSION_REJECTED:
        elimination_ref = append_elimination(
            _elimination_record(inp, reason_code, human, evidence)
        )
    trace_event_ref = append_trace_event(
        _degradation_event(inp, target, reason_code, source_label, evidence)
    )

    return AdmissionDecision(
        tenant_id=inp.tenant_id,
        candidate_ref=inp.candidate_ref,
        as_of=inp.as_of,
        verdict=inp.verdict,
        admission_state=target,
        reason_code=reason_code,
        hard_block=hard_block,
        pollution_kind=pollution.kind if pollution is not None and pollution.detected else None,
        source_label=source_label,
        pool_tier=pool_tier,
        subgroup_scope=inp.subgroup_scope,
        evidence_ref=evidence,
        missing_upgrade_conditions=missing,
        elimination_ref=elimination_ref,
        trace_event_ref=trace_event_ref,
        prediction_eligible=target == ADMISSION_ENABLED,
    )


def _elimination_record(
    inp: AdmissionInput, reason_code: str, human: str, evidence: str
) -> EliminationRecord:
    return EliminationRecord(
        tenant_id=inp.tenant_id,
        candidate_ref=inp.candidate_ref,
        failed_gate="准入判定-硬拦",
        gate_thresholds_ref=THRESHOLD_REF,
        n_comparisons=inp.n_comparisons,
        alpha_family=inp.alpha_family,
        evidence_grade="品类默认",
        executor="系统",
        reason_code=reason_code,
        reason_text=human,
        event_ref=evidence,
        as_of=inp.as_of,
        known_at=inp.as_of,
        occurred_at=inp.as_of,
    )


def _degradation_event(
    inp: AdmissionInput,
    target: str,
    reason_code: str,
    source_label: tuple[SourceLabel, ...],
    evidence: str,
) -> DegradationEvent:
    return DegradationEvent(
        tenant_id=inp.tenant_id,
        candidate_ref=inp.candidate_ref,
        from_admission=inp.current_state,
        to_admission=target,
        reason_code=reason_code,
        source_label=tuple(item.reason for item in source_label),
        subgroup_scope=inp.subgroup_scope,
        evidence_ref=evidence,
        as_of=inp.as_of,
        known_at=inp.as_of,
        occurred_at=inp.as_of,
    )


__all__ = [
    "THRESHOLD_REF",
    "UpgradeCheck",
    "AdmissionInput",
    "AdmissionDecision",
    "evaluate_admission",
]
