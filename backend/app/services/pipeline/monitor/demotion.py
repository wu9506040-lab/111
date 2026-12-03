"""S-PIPE-T07 / A26+A27：降级四条件 + ``disable()`` 反向状态机 + 8 周编排。

权威源：8步流水线-设计.md §1.8 / §3.1 / §8.15；SDD规格-8步流水线.md A26/A27；
需求评估-8步流水线-技术视角.md §2.3.1/§2.3.3/§2.3.6（四条件同时成立防误降级、
状态机与 promote() 对称）；8步流水线-任务拆解.md §4 T07。

硬约束：
- ``delta_pp ≥ 1pp`` + 配对 bootstrap ``ci_lower > 0`` + 连续 2 个评估窗（每窗 2 周）
  + ``n ≥ 400`` 四者**同时**成立才降级；缺任一写 ``PIPE_DEMOTE_CONDITIONS_UNMET``
  业务终态码，只告警不降级（ci_lower ≤ 0 写「无显著证据」）；
- 降级走 ``FACTOR_LIFECYCLE`` 反向状态机（与 T06 promote 同一状态机），
  ``已跟踪 / 预警 → 降级`` 合法，其它来源状态物理拒绝；理由与审计引用必填；
- 与 ``promote_bridge.commit_effective_state`` 对称：只有本模块签发的
  ``DemotionProof`` 可产出 ``DemotedState``，不开第二条降级捷径；
- 降级后必须新版本重走 ``promote()`` 八门禁才能再发布。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from backend.app.services.pipeline.monitor.alert import (
    DemotionAlert,
    append_alert,
    classify_cause,
    create_demotion_notice,
    create_effect_warning,
    create_week4_warning,
)
from backend.app.services.pipeline.monitor.tracking import (
    TrackingContext,
    TrackingWeek,
    TrackingWeekInput,
    get_monitor_state,
    get_weeks,
    record_week,
    rolling_delta_pp,
    set_monitor_state,
)
from backend.app.services.pipeline.shared.errors import (
    PIPE_DEMOTE_CONDITIONS_UNMET,
    PIPE_EVIDENCE_INSUFFICIENT,
    PIPE_GATE_NOT_PASSED,
    PipelineError,
)
from backend.app.services.pipeline.shared.refs import new_event_id, new_lifecycle_ref
from backend.app.services.pipeline.shared.state_machine import (
    FACTOR_LIFECYCLE,
    LIFE_ALERT,
    LIFE_DEMOTED,
    LIFE_TRACKING,
    VERDICT_PASS,
)

WINDOW_SIZE_WEEKS: Final = 2
REQUIRED_CONSECUTIVE_WINDOWS: Final = 2
DELTA_PP_THRESHOLD: Final = 1.0
MIN_N_POINTS: Final = 400
WEEK4_INDEX: Final = 4
FINAL_WEEK_INDEX: Final = 8

_CONDITION_NAMES: Final[tuple[str, ...]] = (
    "delta_pp_at_least_1pp",
    "ci_lower_positive",
    "two_consecutive_windows",
    "n_at_least_400",
)

# 与 promote_bridge 的 _ISSUED_REF_S 对称：只有 demote_factor 能签发降级凭证。
_ISSUED_DEMOTION_REF_S: set[str] = set()


def _required_float(value: float | None, field: str) -> float:
    """证据不足周不出点估计：缺值即拒绝参与四条件判定。"""
    if value is None:
        raise PipelineError(PIPE_EVIDENCE_INSUFFICIENT, f"{field} 缺失，不参与降级判定")
    return value


@dataclass(frozen=True)
class EvaluationWindow:
    """一个评估窗（2 周）：保守取窗内最小 delta_pp / ci_lower / n_points。"""

    window_index: int
    weeks: tuple[TrackingWeek, ...]
    delta_pp: float | None
    ci_lower: float | None
    n_points: int

    @property
    def complete(self) -> bool:
        return len(self.weeks) == WINDOW_SIZE_WEEKS and all(
            row.verdict == VERDICT_PASS for row in self.weeks
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "window_index": self.window_index,
            "week_indices": [row.week_index for row in self.weeks],
            "delta_pp": self.delta_pp,
            "ci_lower": self.ci_lower,
            "n_points": self.n_points,
            "complete": self.complete,
        }


def build_windows(weeks: Sequence[TrackingWeek]) -> tuple[EvaluationWindow, ...]:
    """按 (week_index-1)//2 + 1 切评估窗，只收齐 2 周的窗。"""
    grouped: dict[int, list[TrackingWeek]] = {}
    for row in weeks:
        grouped.setdefault((row.week_index - 1) // WINDOW_SIZE_WEEKS + 1, []).append(row)
    windows: list[EvaluationWindow] = []
    for index in sorted(grouped):
        items = tuple(sorted(grouped[index], key=lambda row: row.week_index))
        if len(items) != WINDOW_SIZE_WEEKS or not all(row.evaluable for row in items):
            continue
        windows.append(
            EvaluationWindow(
                window_index=index,
                weeks=items,
                delta_pp=min(_required_float(row.delta_pp, "delta_pp") for row in items),
                ci_lower=(
                    min(_required_float(row.ci_lower, "ci_lower") for row in items)
                    if all(row.ci_lower is not None for row in items)
                    else None
                ),
                n_points=min(row.n_points for row in items),
            )
        )
    return tuple(windows)


@dataclass(frozen=True)
class DemotionEvidence:
    """四条件判定的输入证据（只含可证伪指标，不含业务数值文本）。"""

    delta_pp: float
    ci_lower: float
    consecutive_windows: int
    n_points: int


@dataclass(frozen=True)
class DemotionConditions:
    """降级四条件布尔组：缺任一即不降级。"""

    delta_pp_at_least_1pp: bool
    ci_lower_positive: bool
    two_consecutive_windows: bool
    n_at_least_400: bool

    @property
    def all_met(self) -> bool:
        return (
            self.delta_pp_at_least_1pp
            and self.ci_lower_positive
            and self.two_consecutive_windows
            and self.n_at_least_400
        )

    @property
    def missing(self) -> tuple[str, ...]:
        return tuple(
            name
            for name in _CONDITION_NAMES
            if not bool(getattr(self, name))
        )

    def as_dict(self) -> dict[str, bool]:
        return {name: bool(getattr(self, name)) for name in _CONDITION_NAMES}


def evaluate_four_conditions(evidence: DemotionEvidence) -> DemotionConditions:
    """四条件独立判定；这是唯一判定入口，缺一即 false。"""
    return DemotionConditions(
        delta_pp_at_least_1pp=evidence.delta_pp >= DELTA_PP_THRESHOLD,
        ci_lower_positive=evidence.ci_lower > 0,
        two_consecutive_windows=evidence.consecutive_windows >= REQUIRED_CONSECUTIVE_WINDOWS,
        n_at_least_400=evidence.n_points >= MIN_N_POINTS,
    )


@dataclass(frozen=True)
class DemotionAssessment:
    """8 周窗口评估结果：是否降级 + 显著性说明。"""

    conditions: DemotionConditions
    evidence: DemotionEvidence
    should_demote: bool
    significance_note: str
    qualifying_windows: int

    def as_dict(self) -> dict[str, object]:
        return {
            "conditions_met": self.conditions.as_dict(),
            "evidence": {
                "delta_pp": self.evidence.delta_pp,
                "ci_lower": self.evidence.ci_lower,
                "consecutive_windows": self.evidence.consecutive_windows,
                "n_points": self.evidence.n_points,
            },
            "should_demote": self.should_demote,
            "significance_note": self.significance_note,
            "qualifying_windows": self.qualifying_windows,
        }


def assess_windows(windows: Sequence[EvaluationWindow]) -> DemotionAssessment:
    """找最长连续达标窗；只有 ≥2 窗同时达标才具备降级条件。"""
    best_streak: list[EvaluationWindow] = []
    current: list[EvaluationWindow] = []
    for window in windows:
        qualifies = (
            window.complete
            and window.delta_pp is not None
            and window.delta_pp >= DELTA_PP_THRESHOLD
            and window.ci_lower is not None
            and window.ci_lower > 0
            and window.n_points >= MIN_N_POINTS
        )
        if qualifies:
            current.append(window)
            if len(current) > len(best_streak):
                best_streak = list(current)
        else:
            current = []

    if best_streak:
        evidence = DemotionEvidence(
            delta_pp=min(_required_float(window.delta_pp, "delta_pp") for window in best_streak),
            ci_lower=min(_required_float(window.ci_lower, "ci_lower") for window in best_streak),
            consecutive_windows=len(best_streak),
            n_points=min(window.n_points for window in best_streak),
        )
    else:
        # 无达标窗时仍给出可判定证据，保证四条件逐项可见、不静默。
        evidence = DemotionEvidence(
            delta_pp=(
                min(
                    _required_float(window.delta_pp, "delta_pp")
                    for window in windows
                    if window.delta_pp is not None
                )
                if any(window.delta_pp is not None for window in windows)
                else 0.0
            ),
            ci_lower=(
                min(
                    _required_float(window.ci_lower, "ci_lower")
                    for window in windows
                    if window.ci_lower is not None
                )
                if any(window.ci_lower is not None for window in windows)
                else 0.0
            ),
            consecutive_windows=0,
            n_points=(
                min(window.n_points for window in windows) if windows else 0
            ),
        )
    conditions = evaluate_four_conditions(evidence)
    if conditions.all_met:
        note = "连续2个评估窗显著变差且样本达标，四条件同时成立，按既定门槛降级"
    elif evidence.ci_lower <= 0:
        note = "无显著证据：配对 bootstrap CI 下界 ≤ 0，只告警不降级"
    elif evidence.n_points < MIN_N_POINTS:
        note = "证据不足：n < 400，不出点估计、不降级"
    elif evidence.consecutive_windows < REQUIRED_CONSECUTIVE_WINDOWS:
        note = "单窗显著变差：只告警，继续观察下一评估窗"
    else:
        note = f"降级四条件未同时成立：{', '.join(conditions.missing)}，只告警不降级"
    return DemotionAssessment(
        conditions=conditions,
        evidence=evidence,
        should_demote=conditions.all_met,
        significance_note=note,
        qualifying_windows=len(best_streak),
    )


@dataclass(frozen=True)
class DemotionProof:
    """四条件全绿凭证：只能由 ``demote_factor`` 签发（对称 PromoteProof）。"""

    tenant_id: str
    feature_id: str
    version: str
    promote_ref: str
    from_state: str
    conditions: DemotionConditions
    reason: str
    audit_ref: str
    event_ref: str
    demotion_ref: str
    as_of: str
    _bridge_sealed: bool = False


@dataclass(frozen=True)
class DemotedState:
    """``disable()`` 反向状态机产物：降级态零预测影响。"""

    state: Literal["降级"]
    tenant_id: str
    feature_id: str
    version: str
    promote_ref: str
    from_state: str
    reason: str
    audit_ref: str
    event_ref: str
    conditions_met: Mapping[str, bool]
    as_of: str
    can_enter_prediction: bool = False
    repromote_requires_eight_gates: bool = True

    def as_dict(self) -> dict[str, object]:
        return {
            "state": self.state,
            "tenant_id": self.tenant_id,
            "feature_id": self.feature_id,
            "version": self.version,
            "promote_ref": self.promote_ref,
            "from_state": self.from_state,
            "reason": self.reason,
            "audit_ref": self.audit_ref,
            "event_ref": self.event_ref,
            "conditions_met": dict(self.conditions_met),
            "as_of": self.as_of,
            "can_enter_prediction": self.can_enter_prediction,
            "repromote_requires_eight_gates": self.repromote_requires_eight_gates,
        }


def disable(proof: DemotionProof) -> DemotedState:
    """``disable()`` 反向状态机唯一入口：非本模块签发凭证 / 条件未齐一律拒绝。"""
    if not isinstance(proof, DemotionProof) or not proof._bridge_sealed:
        raise PipelineError(
            PIPE_GATE_NOT_PASSED, "降级只能经四条件判定 + disable() 反向状态机"
        )
    if proof.demotion_ref not in _ISSUED_DEMOTION_REF_S:
        raise PipelineError(PIPE_GATE_NOT_PASSED, "降级凭证未经 demote_factor 签发登记")
    if not proof.conditions.all_met:
        raise PipelineError(
            PIPE_DEMOTE_CONDITIONS_UNMET,
            f"降级四条件未同时成立：{', '.join(proof.conditions.missing)}，只告警不降级",
        )
    if not proof.reason.strip() or not proof.audit_ref.strip():
        raise PipelineError(PIPE_GATE_NOT_PASSED, "降级理由与审计引用必填，不可为空")
    FACTOR_LIFECYCLE.assert_transition(proof.from_state, LIFE_DEMOTED)
    return DemotedState(
        state=LIFE_DEMOTED,
        tenant_id=proof.tenant_id,
        feature_id=proof.feature_id,
        version=proof.version,
        promote_ref=proof.promote_ref,
        from_state=proof.from_state,
        reason=proof.reason,
        audit_ref=proof.audit_ref,
        event_ref=proof.event_ref,
        conditions_met=proof.conditions.as_dict(),
        as_of=proof.as_of,
    )


def demote_factor(
    *,
    tenant_id: str,
    feature_id: str,
    version: str,
    promote_ref: str,
    from_state: str,
    conditions: DemotionConditions,
    reason: str,
    audit_ref: str,
    as_of: datetime,
) -> DemotedState:
    """申请降级：四条件缺一直接拒绝（业务终态码，只告警不降级）。"""
    if not conditions.all_met:
        raise PipelineError(
            PIPE_DEMOTE_CONDITIONS_UNMET,
            f"降级四条件未同时成立：{', '.join(conditions.missing)}，只告警不降级",
        )
    if from_state not in (LIFE_TRACKING, LIFE_ALERT):
        raise PipelineError(
            PIPE_GATE_NOT_PASSED,
            f"只有「跟踪中 / 预警」可走 disable() 降级，来源 {from_state!r} 非法",
        )
    if not reason.strip() or not audit_ref.strip():
        raise PipelineError(PIPE_GATE_NOT_PASSED, "降级理由与审计引用必填")
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise PipelineError(PIPE_GATE_NOT_PASSED, "as_of 必须为 aware datetime")

    demotion_ref = new_lifecycle_ref()
    proof = DemotionProof(
        tenant_id=tenant_id,
        feature_id=feature_id,
        version=version,
        promote_ref=promote_ref,
        from_state=from_state,
        conditions=conditions,
        reason=reason,
        audit_ref=audit_ref,
        event_ref=new_event_id(),
        demotion_ref=demotion_ref,
        as_of=as_of.isoformat(),
        _bridge_sealed=True,
    )
    _ISSUED_DEMOTION_REF_S.add(demotion_ref)
    state = disable(proof)
    set_monitor_state(tenant_id, feature_id, version, LIFE_DEMOTED)
    return state


@dataclass(frozen=True)
class MonitoringOutcome:
    """8 周编排结果：周记录 + 告警 + 是否降级。"""

    state: str
    weeks: tuple[TrackingWeek, ...]
    assessment: DemotionAssessment
    demoted: bool
    demoted_state: DemotedState | None
    alerts: tuple[DemotionAlert, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "state": self.state,
            "weeks": [row.as_dict() for row in self.weeks],
            "assessment": self.assessment.as_dict(),
            "demoted": self.demoted,
            "demoted_state": (
                self.demoted_state.as_dict() if self.demoted_state is not None else None
            ),
            "alerts": [row.as_dict() for row in self.alerts],
        }


def monitor_8_weeks(
    context: TrackingContext,
    weekly_inputs: Sequence[TrackingWeekInput],
    *,
    reason: str,
    audit_ref: str,
    external_event_ref: str | None = None,
    caliber_change_point: bool = False,
    group_inconsistent: bool = False,
) -> MonitoringOutcome:
    """真跑 8 周：逐周落跟踪 → 第4周预警 → 第8周四条件判定 → 自动降级 + 通知。"""
    if not weekly_inputs:
        raise PipelineError(PIPE_EVIDENCE_INSUFFICIENT, "8 周跟踪至少需一条周记录")
    for inp in weekly_inputs:
        record_week(context, inp)

    tenant, feat, ver = context.tenant_id, context.feature_id, context.version
    weeks = get_weeks(tenant, feat, ver)
    cause_class = classify_cause(
        external_event_ref=external_event_ref,
        caliber_change_point=caliber_change_point,
        group_inconsistent=group_inconsistent,
    )
    alerts: list[DemotionAlert] = []

    warning_weeks = [row for row in weeks if row.week_index == WEEK4_INDEX]
    if warning_weeks:
        rolling = rolling_delta_pp(weeks[:WEEK4_INDEX], window=WEEK4_INDEX)
        if rolling is not None and rolling >= 1.0:
            week4 = warning_weeks[0]
            alerts.append(
                append_alert(
                    create_week4_warning(
                        tenant_id=context.tenant_id,
                        feature_id=context.feature_id,
                        version=context.version,
                        promote_ref=context.promote_ref,
                        rolling_delta_pp=rolling,
                        ci_lower=week4.ci_lower,
                        n_points=week4.n_points,
                        conditions_met=evaluate_four_conditions(
                            DemotionEvidence(0.0, 0.0, 0, 0)
                        ).as_dict(),
                        cause_class=cause_class,
                        as_of=week4.as_of,
                        known_at=week4.known_at,
                        occurred_at=week4.occurred_at,
                    )
                )
            )
            if get_monitor_state(tenant, feat, ver) != LIFE_ALERT:
                set_monitor_state(tenant, feat, ver, LIFE_ALERT)

    windows = build_windows(weeks)
    assessment = assess_windows(windows)
    demoted_state: DemotedState | None = None
    final_week = weeks[-1]

    # 第4周先预警，第8周才决定降级；提前达标不缩短观察期。
    if assessment.should_demote and final_week.week_index >= FINAL_WEEK_INDEX:
        demoted_state = demote_factor(
            tenant_id=context.tenant_id,
            feature_id=context.feature_id,
            version=context.version,
            promote_ref=context.promote_ref,
            from_state=get_monitor_state(context.tenant_id, context.feature_id, context.version),
            conditions=assessment.conditions,
            reason=reason,
            audit_ref=audit_ref,
            as_of=final_week.as_of,
        )
        alerts.append(
            append_alert(
                create_demotion_notice(
                    tenant_id=context.tenant_id,
                    feature_id=context.feature_id,
                    version=context.version,
                    promote_ref=context.promote_ref,
                    week_index=final_week.week_index,
                    delta_pp=assessment.evidence.delta_pp,
                    ci_lower=assessment.evidence.ci_lower,
                    n_points=assessment.evidence.n_points,
                    conditions_met=assessment.conditions.as_dict(),
                    cause_class=cause_class,
                    as_of=final_week.as_of,
                    known_at=final_week.known_at,
                    occurred_at=final_week.occurred_at,
                )
            )
        )
    elif (
        assessment.evidence.delta_pp >= DELTA_PP_THRESHOLD
        and final_week.week_index >= FINAL_WEEK_INDEX
    ):
        # 单窗 / CI 跨 0 / n<400：只告警不降级（非静默）。
        alerts.append(
            append_alert(
                create_effect_warning(
                    tenant_id=context.tenant_id,
                    feature_id=context.feature_id,
                    version=context.version,
                    promote_ref=context.promote_ref,
                    week_index=final_week.week_index,
                    delta_pp=assessment.evidence.delta_pp,
                    ci_lower=assessment.evidence.ci_lower,
                    n_points=assessment.evidence.n_points,
                    conditions_met=assessment.conditions.as_dict(),
                    cause_class=cause_class,
                    as_of=final_week.as_of,
                    known_at=final_week.known_at,
                    occurred_at=final_week.occurred_at,
                )
            )
        )

    return MonitoringOutcome(
        state=get_monitor_state(context.tenant_id, context.feature_id, context.version),
        weeks=weeks,
        assessment=assessment,
        demoted=demoted_state is not None,
        demoted_state=demoted_state,
        alerts=tuple(alerts),
    )


def clear_demotions() -> None:
    """仅供测试隔离；生产代码不得调用（签发凭证只追加）。"""
    _ISSUED_DEMOTION_REF_S.clear()


__all__ = [
    "WINDOW_SIZE_WEEKS",
    "REQUIRED_CONSECUTIVE_WINDOWS",
    "DELTA_PP_THRESHOLD",
    "MIN_N_POINTS",
    "EvaluationWindow",
    "DemotionEvidence",
    "DemotionConditions",
    "DemotionAssessment",
    "DemotionProof",
    "DemotedState",
    "MonitoringOutcome",
    "build_windows",
    "evaluate_four_conditions",
    "assess_windows",
    "disable",
    "demote_factor",
    "monitor_8_weeks",
    "clear_demotions",
]
