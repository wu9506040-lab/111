"""S-PIPE-T05 / A20–A21：三道串联门禁 + append-only 淘汰审计 / 降级事件。

权威源：8步流水线-设计.md §1.4/§1.5/§8.15.0、SDD规格-8步流水线.md A20/A21/A28、
8步流水线-任务拆解.md §4 T05。

串联纪律：
- 硬拦标志（泄漏 / 无时间戳 / 门禁未过）或任一不通过 → 整体 ``不通过``；
  否则任一证据不足 → 整体 ``证据不足``；全通过 → ``通过`` 进推送。
  不通过优先于证据不足，保持 fail-closed。
- **只有硬拦类**落「拒绝」并写 ``pipeline_elimination_audit``；非泄漏类
  （伪相关嫌疑 / 分群不稳 / 方向存疑）与证据不足一律落「观察 / 限子群」降级事件，
  写 ``pipeline_trace_event``，不一刀切拒绝（用户核心原则）。
- 两处 append-only：只追加、不提供 UPDATE / DELETE 路径；只记失败道名、阈值引用、
  门禁码与证据引用，不记效应量 / WAPE 等业务数值。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Final

from backend.app.services.pipeline.shared.errors import (
    LEAK_GUARD_VIOLATION,
    PIPE_ADMISSION_LIMITED,
    PIPE_ADMISSION_OBSERVE,
    PIPE_ADMISSION_REJECTED,
    PIPE_GATE_NOT_PASSED,
    PIPE_KNOWN_AT_ASSERT,
    PIPE_NO_TIMESTAMP,
)
from backend.app.services.pipeline.shared.refs import new_event_id
from backend.app.services.pipeline.shared.state_machine import (
    ADMISSION_ENABLED,
    ADMISSION_LIMITED,
    ADMISSION_OBSERVE,
    ADMISSION_REJECTED,
    VERDICT_FAIL,
    VERDICT_INSUFFICIENT,
    VERDICT_PASS,
)
from backend.app.services.pipeline.robustness.holdout import (
    HoldoutInput,
    HoldoutVerdict,
    evaluate_holdout,
)
from backend.app.services.pipeline.robustness.split_group import (
    GroupSplitInput,
    GroupSplitVerdict,
    evaluate_group_split,
)
from backend.app.services.pipeline.robustness.split_time import (
    TimeSplitInput,
    TimeSplitVerdict,
    evaluate_time_split,
)

# 硬拦封闭集合（无例外）：命中即拒绝，不进观察 / 限子群。
HARD_BLOCK_CODES: Final[frozenset[str]] = frozenset(
    {
        LEAK_GUARD_VIOLATION,
        PIPE_KNOWN_AT_ASSERT,
        PIPE_NO_TIMESTAMP,
        PIPE_GATE_NOT_PASSED,
        "GATE_FAILED:G1_LEAK",
        "GATE_FAILED:C1_PREREGISTRATION",
        "GATE_FAILED:C4_ACTUAL_BASIS",
    }
)

_ELIMINATION_AUDIT: list[dict[str, object]] = []
_TRACE_EVENTS: list[dict[str, object]] = []


@dataclass(frozen=True)
class EliminationRecord:
    """淘汰审计行：只记引用 / 门禁码 / 失败道名，不记业务数值。"""

    tenant_id: str
    candidate_ref: str
    failed_gate: str
    gate_thresholds_ref: str
    n_comparisons: int
    alpha_family: float | None
    evidence_grade: str
    executor: str
    reason_code: str
    reason_text: str
    event_ref: str
    as_of: datetime
    known_at: datetime
    occurred_at: datetime
    event_id: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "event_id": self.event_id,
            "tenant_id": self.tenant_id,
            "candidate_ref": self.candidate_ref,
            "failed_gate": self.failed_gate,
            "gate_thresholds_ref": self.gate_thresholds_ref,
            "n_comparisons": self.n_comparisons,
            "alpha_family": self.alpha_family,
            "evidence_grade": self.evidence_grade,
            "executor": self.executor,
            "reason_code": self.reason_code,
            "reason_text": self.reason_text,
            "event_ref": self.event_ref,
            "as_of": self.as_of,
            "known_at": self.known_at,
            "occurred_at": self.occurred_at,
        }


@dataclass(frozen=True)
class DegradationEvent:
    """降级事件（pipeline_trace_event 子表）：只记 from/to 态与来源标记。"""

    tenant_id: str
    candidate_ref: str
    from_admission: str
    to_admission: str
    reason_code: str
    source_label: tuple[str, ...]
    subgroup_scope: str | None
    evidence_ref: str
    as_of: datetime
    known_at: datetime
    occurred_at: datetime
    event_id: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "event_id": self.event_id,
            "tenant_id": self.tenant_id,
            "candidate_ref": self.candidate_ref,
            "from_admission": self.from_admission,
            "to_admission": self.to_admission,
            "reason_code": self.reason_code,
            "source_label": list(self.source_label),
            "subgroup_scope": self.subgroup_scope,
            "evidence_ref": self.evidence_ref,
            "as_of": self.as_of,
            "known_at": self.known_at,
            "occurred_at": self.occurred_at,
        }


@dataclass(frozen=True)
class RobustnessInput:
    """三道串联输入：三道各自结果 + 上游硬拦标志 + 审计元数据。"""

    tenant_id: str
    candidate_ref: str
    as_of: datetime
    time: TimeSplitInput
    group: GroupSplitInput
    holdout: HoldoutInput
    prior_hard_blocks: tuple[str, ...] = ()
    n_comparisons: int = 1
    alpha_family: float | None = None


@dataclass(frozen=True)
class RobustnessVerdict:
    """三道串联输出：整体三态 + 硬拦标志 + 四态去向建议 + 审计 / 事件引用。"""

    tenant_id: str
    candidate_ref: str
    time_verdict: TimeSplitVerdict
    group_verdict: GroupSplitVerdict
    holdout_verdict: HoldoutVerdict
    overall_verdict: str
    hard_block: bool
    admission_hint: str
    elimination_ref: str | None
    trace_event_ref: str | None
    evidence_ref: str

    def as_dict(self) -> dict[str, object]:
        return {
            "tenant_id": self.tenant_id,
            "candidate_ref": self.candidate_ref,
            "time": self.time_verdict.as_dict(),
            "group": self.group_verdict.as_dict(),
            "holdout": self.holdout_verdict.as_dict(),
            "overall_verdict": self.overall_verdict,
            "hard_block": self.hard_block,
            "admission_hint": self.admission_hint,
            "elimination_ref": self.elimination_ref,
            "trace_event_ref": self.trace_event_ref,
            "evidence_ref": self.evidence_ref,
        }


def append_elimination(record: EliminationRecord) -> str:
    """淘汰审计 append-only：生成事件引用后追加，已有行不可改不可删。"""
    event_id = record.event_id or new_event_id()
    row = {**record.as_dict(), "event_id": event_id}
    _ELIMINATION_AUDIT.append(row)
    return event_id


def append_trace_event(event: DegradationEvent) -> str:
    """降级事件 append-only：生成事件引用后追加，历史不删。"""
    event_id = event.event_id or new_event_id()
    row = {**event.as_dict(), "event_id": event_id}
    _TRACE_EVENTS.append(row)
    return event_id


def get_eliminations(tenant_id: str | None = None) -> tuple[dict[str, object], ...]:
    """只读淘汰清单：返回逐行副本，调用方拿到的是只读工作区快照。"""
    return tuple(
        dict(row)
        for row in _ELIMINATION_AUDIT
        if tenant_id is None or row["tenant_id"] == tenant_id
    )


def get_trace_events(tenant_id: str | None = None) -> tuple[dict[str, object], ...]:
    """只读降级事件链：返回逐行副本。"""
    return tuple(
        dict(row) for row in _TRACE_EVENTS if tenant_id is None or row["tenant_id"] == tenant_id
    )


def clear_robustness_stores() -> None:
    """仅供测试隔离；生产代码不得调用（审计与事件永久只追加）。"""
    _ELIMINATION_AUDIT.clear()
    _TRACE_EVENTS.clear()


def _failed_gates(
    time: TimeSplitVerdict, group: GroupSplitVerdict, holdout: HoldoutVerdict
) -> str:
    gates = [
        item.gate_name
        for item in (time, group, holdout)
        if item.verdict != VERDICT_PASS
    ]
    return ",".join(gates) if gates else "无"


def _thresholds_ref(
    time: TimeSplitVerdict, group: GroupSplitVerdict, holdout: HoldoutVerdict
) -> str:
    for item in (time, group, holdout):
        if item.verdict != VERDICT_PASS:
            return item.threshold_ref
    return "无"


def run_robustness(inp: RobustnessInput) -> RobustnessVerdict:
    """三道串联：硬拦/不通过→不通过；证据不足→证据不足；全通过→推送。"""
    time = evaluate_time_split(inp.time)
    group = evaluate_group_split(inp.group)
    holdout = evaluate_holdout(inp.holdout)

    hard_block = holdout.hard_block or any(
        code in HARD_BLOCK_CODES for code in inp.prior_hard_blocks
    )
    verdicts = (time.verdict, group.verdict, holdout.verdict)
    if hard_block or VERDICT_FAIL in verdicts:
        overall = VERDICT_FAIL
    elif VERDICT_INSUFFICIENT in verdicts:
        overall = VERDICT_INSUFFICIENT
    else:
        overall = VERDICT_PASS

    evidence = time.evidence_ref
    elimination_ref: str | None = None
    trace_event_ref: str | None = None

    if hard_block:
        admission_hint = ADMISSION_REJECTED
        candidates: list[str] = list(inp.prior_hard_blocks)
        if holdout.reason_code is not None:
            candidates.append(holdout.reason_code)
        reason_code = next(
            (code for code in candidates if code in HARD_BLOCK_CODES),
            PIPE_GATE_NOT_PASSED,
        )
        elimination_ref = append_elimination(
            EliminationRecord(
                tenant_id=inp.tenant_id,
                candidate_ref=inp.candidate_ref,
                failed_gate=_failed_gates(time, group, holdout),
                gate_thresholds_ref=_thresholds_ref(time, group, holdout),
                n_comparisons=inp.n_comparisons,
                alpha_family=inp.alpha_family,
                evidence_grade="品类默认",
                executor="系统",
                reason_code=reason_code,
                reason_text="未通过检验：命中硬拦清单，自动路径终止",
                event_ref=evidence,
                as_of=inp.as_of,
                known_at=inp.as_of,
                occurred_at=inp.as_of,
            )
        )
    elif overall == VERDICT_FAIL:
        admission_hint = (
            ADMISSION_LIMITED if group.subgroup_persistable else ADMISSION_OBSERVE
        )
        trace_event_ref = append_trace_event(
            DegradationEvent(
                tenant_id=inp.tenant_id,
                candidate_ref=inp.candidate_ref,
                from_admission=ADMISSION_OBSERVE,
                to_admission=admission_hint,
                reason_code=group.reason_code or time.reason_code or PIPE_GATE_NOT_PASSED,
                source_label=(),
                subgroup_scope=group.subgroup_scope,
                evidence_ref=evidence,
                as_of=inp.as_of,
                known_at=inp.as_of,
                occurred_at=inp.as_of,
            )
        )
    elif overall == VERDICT_INSUFFICIENT:
        admission_hint = ADMISSION_OBSERVE
        trace_event_ref = append_trace_event(
            DegradationEvent(
                tenant_id=inp.tenant_id,
                candidate_ref=inp.candidate_ref,
                from_admission=ADMISSION_OBSERVE,
                to_admission=ADMISSION_OBSERVE,
                reason_code=PIPE_ADMISSION_OBSERVE,
                source_label=(),
                subgroup_scope=group.subgroup_scope,
                evidence_ref=evidence,
                as_of=inp.as_of,
                known_at=inp.as_of,
                occurred_at=inp.as_of,
            )
        )
    else:
        admission_hint = ADMISSION_ENABLED

    return RobustnessVerdict(
        tenant_id=inp.tenant_id,
        candidate_ref=inp.candidate_ref,
        time_verdict=time,
        group_verdict=group,
        holdout_verdict=holdout,
        overall_verdict=overall,
        hard_block=hard_block,
        admission_hint=admission_hint,
        elimination_ref=elimination_ref,
        trace_event_ref=trace_event_ref,
        evidence_ref=evidence,
    )


__all__ = [
    "HARD_BLOCK_CODES",
    "EliminationRecord",
    "DegradationEvent",
    "RobustnessInput",
    "RobustnessVerdict",
    "append_elimination",
    "append_trace_event",
    "get_eliminations",
    "get_trace_events",
    "clear_robustness_stores",
    "run_robustness",
    "PIPE_ADMISSION_LIMITED",
    "PIPE_ADMISSION_OBSERVE",
    "PIPE_ADMISSION_REJECTED",
]
