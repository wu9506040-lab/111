"""S-PIPE-T08 / A36：状态卡当前态 + append-only 跃迁事件链。

权威源：8步流水线-设计.md §1.9（pipeline_trace_card / pipeline_trace_event 字段与约束）、
§2 接口 14/15、§3.3 五种去向、§8 一问一答六条、§8.1 两类通知边界；
8步流水线-任务拆解.md §4 T08；SDD规格-8步流水线.md A36。

纪律：
- 每张接入的表从接入起建卡，``source_ref`` 锚定；主表保持一行当前态，
  每次跃迁只追加事件子表，历史不删、不覆盖；
- 五种去向全建卡，配 §8 人话模板；措辞经 T03 因果词与 T07 追责词双重拦截；
- 状态卡只被动可查：本模块不存在 push / notify / alert 出口（降级主动通知属 T07
  的 pipeline_demotion_alert，两类通知边界见 §8.1）；
- 取数前逐行 ``known_at <= as_of`` 断言，失败整批拒绝，不写部分结果。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from types import MappingProxyType
from typing import Final

from backend.app.services.pipeline.impact.impact_service import assert_no_causal_language
from backend.app.services.pipeline.monitor.alert import assert_no_blame_wording
from backend.app.services.pipeline.robustness.admission_routing import SourceLabel
from backend.app.services.pipeline.shared.errors import (
    PIPE_CALIBER_PENDING,
    PIPE_DEMOTE_CONDITIONS_UNMET,
    PIPE_EVIDENCE_INSUFFICIENT,
    PIPE_GATE_NOT_PASSED,
    PIPE_HISTORY_INSUFFICIENT,
    PIPE_KNOWN_AT_ASSERT,
    PIPE_MANUAL_MODELING_REQUIRED,
    PIPE_NO_TIMESTAMP,
    PIPE_TRACE_NOT_FOUND,
    PipelineError,
)
from backend.app.services.pipeline.shared.refs import new_event_id
from backend.app.services.pipeline.shared.state_machine import (
    ADMISSION,
    ADMISSION_OBSERVE,
    ADMISSION_REJECTED,
    FOUR_ADMISSIONS,
    PIPELINE_EXECUTION,
    STAGE_ACCESS,
    STAGE_BACKTEST,
    STAGE_CALIBER,
    STAGE_DRAFT,
    STAGE_IMPACT,
    STAGE_MONITOR,
    STAGE_TERMINATED,
    THREE_VERDICTS,
    UPGRADE_CONDITIONS,
    VERDICT_FAIL,
    VERDICT_INSUFFICIENT,
)

# ── 枚举与可见性 ────────────────────────────────────────────────────────────────
FLOW_LABELS: Final[frozenset[str]] = frozenset({"待客户确认", "挂观察", "已终止"})
VALID_TRACE_VERDICTS: Final[frozenset[str]] = THREE_VERDICTS | FLOW_LABELS
VALID_NEXT_ACTIONS: Final[frozenset[str]] = frozenset(
    {"补时间戳", "确认口径", "补历史攒够 8-12 周", "补充说明后重提", "无需操作"}
)
# §8.1：状态卡为被动可查；降级告警才主动推送（T07），两类不混。
DELIVERY_MODE: Final = "被动可查"
PUSH_POLICY: Final = "系统不推送、不弹窗、不占客户决策位"

# ── §8 六条一问一答人话模板（逐字转录，措辞对事不对人）──────────────────────────
_ANSWER_NO_TIMESTAMP: Final = (
    "这张表在接入环节停下了：数据里没有可识别的业务时间戳，系统无法判断每个值在业务上何时可知，"
    "为避免回测用到未来信息，没有继续建模。补上时间戳列后重新接入即可。"
)
_ANSWER_CALIBER_PENDING: Final = (
    "这张表已备好口径卡，等您做第一次确认（数量 / 金额、门店 / 经销商、实测 / 估算与知识边界），"
    "确认后系统会接着往下走。"
)
_ANSWER_MANUAL_MODELING: Final = (
    "这张表的形态不在标准长表范围内，系统现有配方匹配不上，已转人工建模轨道并附原因码。"
    "补充说明表结构后可以重新提交。"
)
_ANSWER_EVIDENCE_INSUFFICIENT: Final = (
    "系统在检验里没找到足够证据支持这个方向（四层防线或三道稳健性中有一层证据不足），"
    "因此没有产出因子结论。补充业务说明后可以重新提交。"
)
_ANSWER_HISTORY_INSUFFICIENT: Final = (
    "这张表在当前时点可用的历史不足 8–12 周，样本量达不到回测门槛，已进池挂观察。"
    "等攒够周数系统会自动重评，当前无需操作。"
)
_ANSWER_DEMOTION: Final = (
    "该因子在生效后 8 周跟踪里，WAPE 未持续改善，系统按既定门槛做了降级并主动通知过。"
    "这是系统的自我纠偏，与当初的启用决策无关。"
)


@dataclass(frozen=True)
class DestinationTemplate:
    """一种去向的状态卡落卡模板（§3.3 / §8）。"""

    reason_code: str
    stage: str
    verdict: str
    admission_state: str
    next_action: str
    answer: str


# 五种去向（§3.3）：拒绝接入 / 待客户确认 / 需人工建模 / 证据不足 / 挂观察。
FIVE_DESTINATIONS: Final[tuple[DestinationTemplate, ...]] = (
    DestinationTemplate(
        PIPE_NO_TIMESTAMP, STAGE_ACCESS, "已终止", ADMISSION_REJECTED, "补时间戳",
        _ANSWER_NO_TIMESTAMP,
    ),
    DestinationTemplate(
        PIPE_CALIBER_PENDING, STAGE_CALIBER, "待客户确认", ADMISSION_OBSERVE, "确认口径",
        _ANSWER_CALIBER_PENDING,
    ),
    DestinationTemplate(
        PIPE_MANUAL_MODELING_REQUIRED, STAGE_DRAFT, "已终止", ADMISSION_REJECTED,
        "补充说明后重提", _ANSWER_MANUAL_MODELING,
    ),
    DestinationTemplate(
        PIPE_EVIDENCE_INSUFFICIENT, STAGE_IMPACT, "证据不足", ADMISSION_OBSERVE,
        "补充说明后重提", _ANSWER_EVIDENCE_INSUFFICIENT,
    ),
    DestinationTemplate(
        PIPE_HISTORY_INSUFFICIENT, STAGE_BACKTEST, "挂观察", ADMISSION_OBSERVE,
        "补历史攒够 8-12 周", _ANSWER_HISTORY_INSUFFICIENT,
    ),
)

# 第六条话术：降级去向（§8 末行）。不是五种去向之一，属监控阶段回溯。
DEMOTION_TEMPLATE: Final = DestinationTemplate(
    PIPE_DEMOTE_CONDITIONS_UNMET, STAGE_MONITOR, VERDICT_FAIL, ADMISSION_OBSERVE,
    "无需操作", _ANSWER_DEMOTION,
)

_TEMPLATES: Final[Mapping[str, DestinationTemplate]] = MappingProxyType(
    {item.reason_code: item for item in (*FIVE_DESTINATIONS, DEMOTION_TEMPLATE)}
)


@dataclass(frozen=True)
class QAScript:
    """一条客户问 / 系统答话术（§8 六条，供抽查与前端呈现）。"""

    question: str
    stage: str
    verdict: str
    reason_code: str
    next_action: str
    answer: str

    def as_dict(self) -> dict[str, object]:
        return {
            "question": self.question,
            "stage": self.stage,
            "verdict": self.verdict,
            "reason_code": self.reason_code,
            "next_action": self.next_action,
            "answer": self.answer,
        }


QA_SCRIPTS: Final[tuple[QAScript, ...]] = (
    QAScript("我加的这张表怎么没看到因子？", STAGE_ACCESS, "已终止", PIPE_NO_TIMESTAMP,
             "补时间戳", _ANSWER_NO_TIMESTAMP),
    QAScript("口径卡我还没点，因子呢？", STAGE_CALIBER, "待客户确认", PIPE_CALIBER_PENDING,
             "确认口径", _ANSWER_CALIBER_PENDING),
    QAScript("这张表为什么转人工了？", STAGE_DRAFT, "已终止", PIPE_MANUAL_MODELING_REQUIRED,
             "补充说明后重提", _ANSWER_MANUAL_MODELING),
    QAScript("这个因子为什么没进池？", STAGE_IMPACT, "证据不足", PIPE_EVIDENCE_INSUFFICIENT,
             "补充说明后重提", _ANSWER_EVIDENCE_INSUFFICIENT),
    QAScript("历史太短，为什么还不生效？", STAGE_BACKTEST, "挂观察", PIPE_HISTORY_INSUFFICIENT,
             "补历史攒够 8-12 周", _ANSWER_HISTORY_INSUFFICIENT),
    QAScript("我确认过的因子，后来怎么没了？", STAGE_MONITOR, VERDICT_FAIL,
             PIPE_DEMOTE_CONDITIONS_UNMET, "无需操作", _ANSWER_DEMOTION),
)


def _default_upgrade_conditions() -> dict[str, bool]:
    return {name: False for name in UPGRADE_CONDITIONS}


@dataclass(frozen=True)
class TraceCard:
    """一张接入表的流水线状态卡当前态（主表一行，随跃迁更新当前值）。"""

    tenant_id: str
    source_ref: str
    as_of: datetime
    known_at: datetime
    occurred_at: datetime
    stage: str = STAGE_ACCESS
    verdict: str = VERDICT_INSUFFICIENT
    admission_state: str = ADMISSION_OBSERVE
    source_label: tuple[SourceLabel, ...] = ()
    subgroup_scope: str | None = None
    stop_reason_code: str | None = None
    stop_reason_human: str | None = None
    next_action: str | None = "无需操作"
    evidence_ref: str | None = None
    probe_report_ref: str | None = None
    upgrade_conditions: Mapping[str, bool] = field(default_factory=_default_upgrade_conditions)
    business_known_at: datetime | None = None
    business_known_approval_ref: str | None = None

    def as_dict(self) -> dict[str, object]:
        """字段顺序与 010_pipeline_tables.sql 的 pipeline_trace_card 对齐，另附问答派生字段。"""
        missing = [
            name for name in UPGRADE_CONDITIONS if not self.upgrade_conditions.get(name, False)
        ]
        return {
            "tenant_id": self.tenant_id,
            "source_ref": self.source_ref,
            "probe_report_ref": self.probe_report_ref,
            "stage": self.stage,
            "verdict": self.verdict,
            "admission_state": self.admission_state,
            "source_label": [item.as_dict() for item in self.source_label],
            "subgroup_scope": self.subgroup_scope,
            "stop_reason_code": self.stop_reason_code,
            "stop_reason_human": self.stop_reason_human,
            "next_action": self.next_action,
            "evidence_ref": self.evidence_ref,
            "as_of": self.as_of.isoformat(),
            "known_at": self.known_at.isoformat(),
            "business_known_at": (
                self.business_known_at.isoformat() if self.business_known_at else None
            ),
            "business_known_approval_ref": self.business_known_approval_ref,
            "occurred_at": self.occurred_at.isoformat(),
            "upgrade_conditions": dict(self.upgrade_conditions),
            "missing_upgrade_conditions": missing,
            "answer": self.stop_reason_human or "",
            "delivery_mode": DELIVERY_MODE,
        }


@dataclass(frozen=True)
class TraceEvent:
    """pipeline_trace_event 一行：只记 from/to、原因码与引用，历史 append-only。"""

    tenant_id: str
    source_ref: str
    to_stage: str
    to_verdict: str
    as_of: datetime
    known_at: datetime
    occurred_at: datetime
    event_id: str = ""
    from_stage: str | None = None
    from_verdict: str | None = None
    from_admission_state: str | None = None
    to_admission_state: str = ADMISSION_OBSERVE
    stop_reason_code: str | None = None
    event_ref: str = ""
    source_label: tuple[SourceLabel, ...] = ()
    subgroup_scope: str | None = None
    evidence_ref: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "event_id": self.event_id,
            "tenant_id": self.tenant_id,
            "source_ref": self.source_ref,
            "from_stage": self.from_stage,
            "to_stage": self.to_stage,
            "from_verdict": self.from_verdict,
            "to_verdict": self.to_verdict,
            "from_admission_state": self.from_admission_state,
            "to_admission_state": self.to_admission_state,
            "stop_reason_code": self.stop_reason_code,
            "event_ref": self.event_ref,
            "source_label": [item.as_dict() for item in self.source_label],
            "subgroup_scope": self.subgroup_scope,
            "evidence_ref": self.evidence_ref,
            "as_of": self.as_of.isoformat(),
            "known_at": self.known_at.isoformat(),
            "occurred_at": self.occurred_at.isoformat(),
        }


_CARDS: dict[tuple[str, str], TraceCard] = {}
_EVENTS: dict[tuple[str, str], tuple[TraceEvent, ...]] = {}


def _require_aware(value: datetime | None, field_name: str) -> datetime:
    if value is None:
        raise PipelineError(PIPE_GATE_NOT_PASSED, f"{field_name} 必填，无默认值")
    if value.tzinfo is None or value.utcoffset() is None:
        raise PipelineError(PIPE_GATE_NOT_PASSED, f"{field_name} 必须为 aware datetime")
    return value


def _check_time_window(*, as_of: datetime, known_at: datetime, occurred_at: datetime) -> None:
    known = _require_aware(known_at, "known_at")
    occurred = _require_aware(occurred_at, "occurred_at")
    checked = _require_aware(as_of, "as_of")
    if known > checked or occurred > checked:
        raise PipelineError(
            PIPE_KNOWN_AT_ASSERT,
            "known_at / occurred_at 越过 as_of，整批拒绝，不写部分结果",
        )


def _assert_business_known(
    *, business_known_at: datetime | None, business_known_approval_ref: str | None,
    known_at: datetime,
) -> None:
    if business_known_at is None:
        return
    if not (business_known_approval_ref and business_known_approval_ref.strip()):
        raise PipelineError(PIPE_GATE_NOT_PASSED, "business_known_at 非空必须携带审批引用")
    if business_known_at > known_at:
        raise PipelineError(PIPE_GATE_NOT_PASSED, "business_known_at 不得晚于 known_at")


def _validate_fields(
    *,
    tenant_id: str,
    source_ref: str,
    stage: str,
    verdict: str,
    admission_state: str,
    next_action: str | None,
    stop_reason_human: str | None,
) -> None:
    if not tenant_id.strip() or not source_ref.strip():
        raise PipelineError(
            PIPE_GATE_NOT_PASSED, "tenant_id / source_ref 必填，状态卡以 source_ref 锚定"
        )
    if stage not in PIPELINE_EXECUTION.states:
        raise PipelineError(PIPE_GATE_NOT_PASSED, f"stage 非法：{stage!r}")
    if verdict not in VALID_TRACE_VERDICTS:
        raise PipelineError(PIPE_GATE_NOT_PASSED, f"verdict 非法（不新增结论词）：{verdict!r}")
    if admission_state not in FOUR_ADMISSIONS:
        raise PipelineError(PIPE_GATE_NOT_PASSED, f"admission_state 非法：{admission_state!r}")
    if next_action is not None and next_action not in VALID_NEXT_ACTIONS:
        raise PipelineError(PIPE_GATE_NOT_PASSED, f"next_action 非法：{next_action!r}")
    # 因果词 + 追责词双重拦截：对事不对人，不把相关性表述为因果。
    assert_no_causal_language(stop_reason_human)
    assert_no_blame_wording(stop_reason_human)


def append_event(event: TraceEvent) -> TraceEvent:
    """append-only 落事件：同 event_id 重复追加物理拒绝，历史不可改不可删。"""
    key = (event.tenant_id, event.source_ref)
    existing = _EVENTS.get(key, ())
    if any(row.event_id == event.event_id for row in existing):
        raise PipelineError(PIPE_GATE_NOT_PASSED, "同一跃迁事件已存在，事件子表只追加不更新")
    sealed = event if event.event_id else TraceEvent(**{
        **event.__dict__,
        "event_id": new_event_id(),
        "event_ref": event.event_ref or new_event_id(),
    })
    _EVENTS[key] = existing + (sealed,)
    return sealed


def get_events(tenant_id: str, source_ref: str) -> tuple[TraceEvent, ...]:
    """只读事件链快照；不修改任何历史行。"""
    return _EVENTS.get((tenant_id, source_ref), ())


def get_card(tenant_id: str, source_ref: str) -> TraceCard | None:
    """按租户 + source_ref 取当前态；查无返回 None，由 API 映射 PIPE_TRACE_NOT_FOUND。"""
    return _CARDS.get((tenant_id, source_ref))


def open_trace_card(
    *,
    tenant_id: str,
    source_ref: str,
    as_of: datetime,
    known_at: datetime,
    occurred_at: datetime,
    probe_report_ref: str | None = None,
    stage: str = STAGE_ACCESS,
    verdict: str = VERDICT_INSUFFICIENT,
    admission_state: str = ADMISSION_OBSERVE,
    source_label: tuple[SourceLabel, ...] = (),
    subgroup_scope: str | None = None,
    stop_reason_code: str | None = None,
    stop_reason_human: str | None = None,
    next_action: str | None = "无需操作",
    evidence_ref: str | None = None,
    upgrade_conditions: Mapping[str, bool] | None = None,
    business_known_at: datetime | None = None,
    business_known_approval_ref: str | None = None,
) -> TraceCard:
    """接入即建卡：每张表一行当前态，并写一条 from_stage=NULL 的初始事件。

    重复接入同一 (tenant_id, source_ref) 幂等返回既有卡，不另建行、不另写事件。
    """
    existing = get_card(tenant_id, source_ref)
    if existing is not None:
        return existing
    checked = _require_aware(as_of, "as_of")
    _check_time_window(as_of=checked, known_at=known_at, occurred_at=occurred_at)
    _assert_business_known(
        business_known_at=business_known_at,
        business_known_approval_ref=business_known_approval_ref,
        known_at=known_at,
    )
    _validate_fields(
        tenant_id=tenant_id, source_ref=source_ref, stage=stage, verdict=verdict,
        admission_state=admission_state, next_action=next_action,
        stop_reason_human=stop_reason_human,
    )
    card = TraceCard(
        tenant_id=tenant_id,
        source_ref=source_ref,
        as_of=checked,
        known_at=known_at,
        occurred_at=occurred_at,
        stage=stage,
        verdict=verdict,
        admission_state=admission_state,
        source_label=tuple(source_label),
        subgroup_scope=subgroup_scope,
        stop_reason_code=stop_reason_code,
        stop_reason_human=stop_reason_human,
        next_action=next_action,
        evidence_ref=evidence_ref,
        probe_report_ref=probe_report_ref,
        upgrade_conditions=(
            dict(upgrade_conditions) if upgrade_conditions is not None
            else _default_upgrade_conditions()
        ),
        business_known_at=business_known_at,
        business_known_approval_ref=business_known_approval_ref,
    )
    _CARDS[(tenant_id, source_ref)] = card
    append_event(TraceEvent(
        tenant_id=tenant_id,
        source_ref=source_ref,
        from_stage=None,
        to_stage=stage,
        from_verdict=None,
        to_verdict=verdict,
        from_admission_state=None,
        to_admission_state=admission_state,
        stop_reason_code=stop_reason_code,
        source_label=tuple(source_label),
        subgroup_scope=subgroup_scope,
        evidence_ref=evidence_ref,
        as_of=checked,
        known_at=known_at,
        occurred_at=occurred_at,
    ))
    return card


def _require_card(tenant_id: str, source_ref: str) -> TraceCard:
    card = get_card(tenant_id, source_ref)
    if card is None:
        raise PipelineError(PIPE_TRACE_NOT_FOUND, f"按 source_ref 查无状态卡：{source_ref}")
    return card


def transition_card(
    *,
    tenant_id: str,
    source_ref: str,
    to_stage: str,
    to_verdict: str,
    as_of: datetime,
    known_at: datetime,
    occurred_at: datetime,
    to_admission_state: str = ADMISSION_OBSERVE,
    stop_reason_code: str | None = None,
    stop_reason_human: str | None = None,
    next_action: str | None = "无需操作",
    source_label: tuple[SourceLabel, ...] = (),
    subgroup_scope: str | None = None,
    evidence_ref: str | None = None,
    probe_report_ref: str | None = None,
    upgrade_conditions: Mapping[str, bool] | None = None,
) -> TraceCard:
    """一次状态跃迁：校验执行态与四态准入态，更新当前态并追加一条事件。

    历史只追加：事件子表保留 from/to 全量快照；主表当前态更新不删除历史。
    """
    card = _require_card(tenant_id, source_ref)
    _validate_fields(
        tenant_id=tenant_id, source_ref=source_ref, stage=to_stage, verdict=to_verdict,
        admission_state=to_admission_state, next_action=next_action,
        stop_reason_human=stop_reason_human,
    )
    PIPELINE_EXECUTION.assert_transition(card.stage, to_stage)
    if to_admission_state != card.admission_state:
        ADMISSION.assert_transition(card.admission_state, to_admission_state)
    _check_time_window(as_of=as_of, known_at=known_at, occurred_at=occurred_at)
    updated = TraceCard(
        tenant_id=card.tenant_id,
        source_ref=card.source_ref,
        as_of=_require_aware(as_of, "as_of"),
        known_at=known_at,
        occurred_at=occurred_at,
        stage=to_stage,
        verdict=to_verdict,
        admission_state=to_admission_state,
        source_label=tuple(source_label),
        subgroup_scope=subgroup_scope,
        stop_reason_code=stop_reason_code,
        stop_reason_human=stop_reason_human,
        next_action=next_action,
        evidence_ref=evidence_ref,
        probe_report_ref=probe_report_ref or card.probe_report_ref,
        upgrade_conditions=(
            dict(upgrade_conditions) if upgrade_conditions is not None
            else card.upgrade_conditions
        ),
        business_known_at=card.business_known_at,
        business_known_approval_ref=card.business_known_approval_ref,
    )
    _CARDS[(tenant_id, source_ref)] = updated
    append_event(TraceEvent(
        tenant_id=tenant_id,
        source_ref=source_ref,
        from_stage=card.stage,
        to_stage=to_stage,
        from_verdict=card.verdict,
        to_verdict=to_verdict,
        from_admission_state=card.admission_state,
        to_admission_state=to_admission_state,
        stop_reason_code=stop_reason_code,
        source_label=tuple(source_label),
        subgroup_scope=subgroup_scope,
        evidence_ref=evidence_ref,
        as_of=updated.as_of,
        known_at=known_at,
        occurred_at=occurred_at,
    ))
    return updated


def _assert_exit_transition(from_stage: str, to_stage: str) -> None:
    """去向落卡允许在途阶段直接终止 / 同阶段改判；其余跃迁仍走 T01 执行态状态机。

     trace 是各步模块的落卡记录层，不是第二道门禁；五种去向的出口由 §3.3 定义。
    """
    if from_stage == to_stage or to_stage == STAGE_TERMINATED:
        return
    PIPELINE_EXECUTION.assert_transition(from_stage, to_stage)


def record_destination(
    *,
    tenant_id: str,
    source_ref: str,
    reason_code: str,
    as_of: datetime,
    known_at: datetime | None = None,
    occurred_at: datetime | None = None,
    probe_report_ref: str | None = None,
    source_label: tuple[SourceLabel, ...] = (),
    subgroup_scope: str | None = None,
    evidence_ref: str | None = None,
    upgrade_conditions: Mapping[str, bool] | None = None,
) -> TraceCard:
    """落一种去向：无卡则按模板建卡，有卡则按模板改当前态并追加跃迁事件。"""
    template = _TEMPLATES.get(reason_code)
    if template is None:
        raise PipelineError(PIPE_GATE_NOT_PASSED, f"未知去向原因码：{reason_code!r}")
    at = _require_aware(as_of, "as_of")
    known = known_at or at
    occurred = occurred_at or at
    card = get_card(tenant_id, source_ref)
    if card is None:
        return open_trace_card(
            tenant_id=tenant_id,
            source_ref=source_ref,
            as_of=at,
            known_at=known,
            occurred_at=occurred,
            probe_report_ref=probe_report_ref,
            stage=template.stage,
            verdict=template.verdict,
            admission_state=template.admission_state,
            source_label=source_label,
            subgroup_scope=subgroup_scope,
            stop_reason_code=reason_code,
            stop_reason_human=template.answer,
            next_action=template.next_action,
            evidence_ref=evidence_ref,
            upgrade_conditions=upgrade_conditions,
        )
    _assert_exit_transition(card.stage, template.stage)
    if template.admission_state != card.admission_state:
        ADMISSION.assert_transition(card.admission_state, template.admission_state)
    _check_time_window(as_of=at, known_at=known, occurred_at=occurred)
    updated = TraceCard(
        tenant_id=card.tenant_id,
        source_ref=card.source_ref,
        as_of=at,
        known_at=known,
        occurred_at=occurred,
        stage=template.stage,
        verdict=template.verdict,
        admission_state=template.admission_state,
        source_label=tuple(source_label),
        subgroup_scope=subgroup_scope,
        stop_reason_code=reason_code,
        stop_reason_human=template.answer,
        next_action=template.next_action,
        evidence_ref=evidence_ref,
        probe_report_ref=probe_report_ref or card.probe_report_ref,
        upgrade_conditions=(
            dict(upgrade_conditions) if upgrade_conditions is not None
            else card.upgrade_conditions
        ),
        business_known_at=card.business_known_at,
        business_known_approval_ref=card.business_known_approval_ref,
    )
    _CARDS[(tenant_id, source_ref)] = updated
    append_event(TraceEvent(
        tenant_id=tenant_id,
        source_ref=source_ref,
        from_stage=card.stage,
        to_stage=template.stage,
        from_verdict=card.verdict,
        to_verdict=template.verdict,
        from_admission_state=card.admission_state,
        to_admission_state=template.admission_state,
        stop_reason_code=reason_code,
        source_label=tuple(source_label),
        subgroup_scope=subgroup_scope,
        evidence_ref=evidence_ref,
        as_of=at,
        known_at=known,
        occurred_at=occurred,
    ))
    return updated


def render_answer(card: TraceCard) -> str:
    """客户问「为什么没加」：从状态卡读停在哪 / 为什么 / 还差什么 / 下一步。

    只从当前态字段生成，不引入新结论、不替客户决定、不主动展示。
    """
    if card.stop_reason_human:
        return card.stop_reason_human
    template = _TEMPLATES.get(card.stop_reason_code or "")
    return template.answer if template is not None else ""


def list_cards(
    tenant_id: str,
    *,
    as_of: datetime | None = None,
    stage: str | None = None,
    verdict: str | None = None,
    stop_reason_code: str | None = None,
) -> tuple[TraceCard, ...]:
    """租户清单 + 五去向筛选；逐行 known_at 断言，失败整批拒绝。"""
    checked = _require_aware(as_of, "as_of")
    for card in _CARDS.values():
        if card.tenant_id != tenant_id:
            continue
        if card.known_at > checked or card.occurred_at > checked:
            raise PipelineError(
                PIPE_KNOWN_AT_ASSERT,
                "known_at / occurred_at 越过 as_of，整批拒绝，不返回部分清单",
            )
    if stage is not None and stage not in PIPELINE_EXECUTION.states:
        raise PipelineError(PIPE_GATE_NOT_PASSED, f"stage 筛选值非法：{stage!r}")
    if verdict is not None and verdict not in VALID_TRACE_VERDICTS:
        raise PipelineError(
            PIPE_GATE_NOT_PASSED, f"verdict 筛选值非法（不新增结论词）：{verdict!r}"
        )
    if stop_reason_code is not None and stop_reason_code not in _TEMPLATES:
        raise PipelineError(
            PIPE_GATE_NOT_PASSED, f"stop_reason_code 筛选值非法：{stop_reason_code!r}"
        )
    rows = [
        card for card in _CARDS.values()
        if card.tenant_id == tenant_id
        and (stage is None or card.stage == stage)
        and (verdict is None or card.verdict == verdict)
        and (stop_reason_code is None or card.stop_reason_code == stop_reason_code)
    ]
    return tuple(sorted(rows, key=lambda row: (row.as_of, row.source_ref)))


def clear_trace_store() -> None:
    """仅供测试隔离；生产代码不得调用（状态卡历史只追加）。"""
    _CARDS.clear()
    _EVENTS.clear()


__all__ = [
    "DELIVERY_MODE",
    "PUSH_POLICY",
    "FIVE_DESTINATIONS",
    "DEMOTION_TEMPLATE",
    "QA_SCRIPTS",
    "QAScript",
    "DestinationTemplate",
    "TraceCard",
    "TraceEvent",
    "VALID_NEXT_ACTIONS",
    "VALID_TRACE_VERDICTS",
    "append_event",
    "get_events",
    "get_card",
    "open_trace_card",
    "transition_card",
    "record_destination",
    "render_answer",
    "list_cards",
    "clear_trace_store",
]
