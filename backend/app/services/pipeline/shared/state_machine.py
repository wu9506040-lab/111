"""S-PIPE-T01：三条状态机地基（执行态 / 生命周期态 / 四态准入）。

权威源：施工图纸 §15.4.1–§15.4.4（两张状态机 + 四态流转）、§15.6.0（三态→四态
单向映射、硬拦封闭清单）、§15.6.4（升级四条件）；8步流水线-设计.md §3。

纪律：
- 三态结论只用 ``通过 / 不通过 / 证据不足``；四态 ``启用 / 观察 / 限子群 / 拒绝``
  是准入处置层，单向消费三态 + 硬拦标志，不反写三态、不新增第五个结论词。
- 非法状态转移物理拒绝（StateMachineError，PIPE_GATE_NOT_PASSED / 409）。
- ``state=已发布`` 必须携带非空 ``promote_ref``；确认前状态不得进入预测输入。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final

from backend.app.services.pipeline.shared.errors import (
    PIPE_ADMISSION_UPGRADE_UNMET,
    PIPE_GATE_NOT_PASSED,
    PIPE_REFERENCE_BEFORE_CONFIRM,
    PipelineError,
)

# ── 三态结论（统计结论层，唯一枚举）─────────────────────────────────────────────
VERDICT_PASS: Final = "通过"
VERDICT_FAIL: Final = "不通过"
VERDICT_INSUFFICIENT: Final = "证据不足"
THREE_VERDICTS: Final[frozenset[str]] = frozenset(
    {VERDICT_PASS, VERDICT_FAIL, VERDICT_INSUFFICIENT}
)

# ── 流水线执行态（§15.4.2）──────────────────────────────────────────────────────
STAGE_ACCESS: Final = "接入"
STAGE_PROBE: Final = "探查"
STAGE_CALIBER: Final = "口径确认"
STAGE_IMPACT: Final = "影响面"
STAGE_DRAFT: Final = "建因子"
STAGE_BACKTEST: Final = "回测"
STAGE_ROBUSTNESS: Final = "稳健性"
STAGE_PUSH: Final = "推送"
STAGE_EFFECTIVE: Final = "生效"
STAGE_MONITOR: Final = "监控"
STAGE_TERMINATED: Final = "终止"

# ── 因子生命周期态（§15.4.1）────────────────────────────────────────────────────
LIFE_UNREGISTERED: Final = "已注册未启用"
LIFE_PENDING: Final = "待确认"
LIFE_AGREED: Final = "已同意"
LIFE_PUBLISHED: Final = "已发布"
LIFE_TRACKING: Final = "跟踪中"
LIFE_STABLE: Final = "稳定"
LIFE_ALERT: Final = "预警"
LIFE_DEMOTED: Final = "降级"

# ── 四态准入处置态（§15.6.0 / §15.6.4）─────────────────────────────────────────
ADMISSION_ENABLED: Final = "启用"
ADMISSION_OBSERVE: Final = "观察"
ADMISSION_LIMITED: Final = "限子群"
ADMISSION_REJECTED: Final = "拒绝"
FOUR_ADMISSIONS: Final[frozenset[str]] = frozenset(
    {ADMISSION_ENABLED, ADMISSION_OBSERVE, ADMISSION_LIMITED, ADMISSION_REJECTED}
)

# 证据不足的四种分流原因（不是结论词，只表达去向）。
SHORTAGE_DATA_SHORT: Final = "DATA_SHORT"
SHORTAGE_COVERAGE_LOW: Final = "COVERAGE_LOW"
SHORTAGE_SINGLE_GROUP: Final = "SINGLE_GROUP_DOMINANT"
SHORTAGE_UNRESOLVABLE: Final = "UNRESOLVABLE"

# 观察到启用的升级四条件（§15.6.4，四项同时满足）。
UPGRADE_CONDITIONS: Final[tuple[str, ...]] = ("样本量", "连续性", "显著性", "无硬拦")


class StateMachineError(PipelineError):
    """非法状态转移 / 缺契约引用 / 升级条件未满足：物理拒绝。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(code, message)


@dataclass(frozen=True)
class StateMachine:
    """不可变状态机：状态集合 + 白名单转移表 + 初态。"""

    name: str
    states: frozenset[str]
    transitions: Mapping[str, frozenset[str]]
    initial: str

    def assert_transition(self, from_state: str, to_state: str) -> str:
        """非法转移物理拒绝；合法时原样返回 ``to_state``。"""
        if from_state not in self.states:
            raise StateMachineError(
                PIPE_GATE_NOT_PASSED,
                f"{self.name} 拒绝：未知来源状态 {from_state!r}",
            )
        if to_state not in self.states:
            raise StateMachineError(
                PIPE_GATE_NOT_PASSED,
                f"{self.name} 拒绝：未知目标状态 {to_state!r}",
            )
        allowed = self.transitions.get(from_state, frozenset())
        if to_state not in allowed:
            raise StateMachineError(
                PIPE_GATE_NOT_PASSED,
                f"{self.name} 拒绝非法转移 {from_state} → {to_state}",
            )
        return to_state

    def can_transition(self, from_state: str, to_state: str) -> bool:
        try:
            self.assert_transition(from_state, to_state)
        except StateMachineError:
            return False
        return True

    def is_terminal(self, state: str) -> bool:
        return not self.transitions.get(state)


PIPELINE_EXECUTION = StateMachine(
    name="流水线执行态",
    states=frozenset(
        {
            STAGE_ACCESS,
            STAGE_PROBE,
            STAGE_CALIBER,
            STAGE_IMPACT,
            STAGE_DRAFT,
            STAGE_BACKTEST,
            STAGE_ROBUSTNESS,
            STAGE_PUSH,
            STAGE_EFFECTIVE,
            STAGE_MONITOR,
            STAGE_TERMINATED,
        }
    ),
    transitions=MappingProxyType(
        {
            STAGE_ACCESS: frozenset({STAGE_PROBE}),
            STAGE_PROBE: frozenset({STAGE_CALIBER, STAGE_TERMINATED}),
            STAGE_CALIBER: frozenset({STAGE_IMPACT}),
            STAGE_IMPACT: frozenset({STAGE_DRAFT, STAGE_TERMINATED}),
            STAGE_DRAFT: frozenset({STAGE_BACKTEST, STAGE_TERMINATED}),
            STAGE_BACKTEST: frozenset({STAGE_ROBUSTNESS, STAGE_TERMINATED}),
            STAGE_ROBUSTNESS: frozenset({STAGE_PUSH, STAGE_TERMINATED}),
            STAGE_PUSH: frozenset({STAGE_EFFECTIVE, STAGE_TERMINATED}),
            STAGE_EFFECTIVE: frozenset({STAGE_MONITOR}),
            STAGE_MONITOR: frozenset({STAGE_MONITOR, STAGE_EFFECTIVE, STAGE_TERMINATED}),
            STAGE_TERMINATED: frozenset(),
        }
    ),
    initial=STAGE_ACCESS,
)

FACTOR_LIFECYCLE = StateMachine(
    name="因子生命周期态",
    states=frozenset(
        {
            LIFE_UNREGISTERED,
            LIFE_PENDING,
            LIFE_AGREED,
            LIFE_PUBLISHED,
            LIFE_TRACKING,
            LIFE_STABLE,
            LIFE_ALERT,
            LIFE_DEMOTED,
        }
    ),
    transitions=MappingProxyType(
        {
            LIFE_UNREGISTERED: frozenset({LIFE_PENDING}),
            LIFE_PENDING: frozenset({LIFE_AGREED, LIFE_UNREGISTERED}),
            LIFE_AGREED: frozenset({LIFE_PUBLISHED, LIFE_UNREGISTERED}),
            LIFE_PUBLISHED: frozenset({LIFE_TRACKING}),
            LIFE_TRACKING: frozenset({LIFE_STABLE, LIFE_ALERT, LIFE_DEMOTED}),
            LIFE_STABLE: frozenset(),
            LIFE_ALERT: frozenset({LIFE_DEMOTED, LIFE_STABLE}),
            LIFE_DEMOTED: frozenset({LIFE_UNREGISTERED}),
        }
    ),
    initial=LIFE_UNREGISTERED,
)

ADMISSION = StateMachine(
    name="四态准入态",
    states=FOUR_ADMISSIONS,
    transitions=MappingProxyType(
        {
            ADMISSION_ENABLED: frozenset({ADMISSION_OBSERVE}),
            ADMISSION_OBSERVE: frozenset(
                {ADMISSION_ENABLED, ADMISSION_LIMITED, ADMISSION_REJECTED, ADMISSION_OBSERVE}
            ),
            ADMISSION_LIMITED: frozenset(
                {ADMISSION_ENABLED, ADMISSION_OBSERVE, ADMISSION_REJECTED, ADMISSION_LIMITED}
            ),
            ADMISSION_REJECTED: frozenset(),
        }
    ),
    initial=ADMISSION_OBSERVE,
)

# 确认前 / 降级后不得进入任何预测输入（§15.2.6 与 v_prediction_feature 对齐）。
PREDICTION_ELIGIBLE_STATES: Final[frozenset[str]] = frozenset(
    {LIFE_PUBLISHED, LIFE_TRACKING, LIFE_STABLE, LIFE_ALERT}
)


def can_enter_prediction(state: str) -> bool:
    """确认前状态与降级态零预测影响。"""
    return state in PREDICTION_ELIGIBLE_STATES


def assert_promote_ref(state: str, promote_ref: str | None) -> str:
    """``state=已发布`` 必须携带非空 ``promote_ref``，否则物理拒绝。"""
    if state == LIFE_PUBLISHED and not (promote_ref and promote_ref.strip()):
        raise StateMachineError(
            PIPE_GATE_NOT_PASSED,
            "state=已发布 必须携带非空 promote_ref（promote() 八门禁唯一入口）",
        )
    return promote_ref or ""


def map_verdict_to_admission(
    verdict: str,
    *,
    hard_block: bool,
    shortage_kind: str | None = None,
    subgroup_persistable: bool = False,
) -> str:
    """三态结论 + 硬拦标志 + 分流结果 → 四态准入（单向，不反写三态）。

    输入 ``verdict`` 不属于三态枚举即物理拒绝，杜绝第五个结论词。
    硬拦清单封闭：命中即拒绝，不进观察 / 限子群。
    """
    if verdict not in THREE_VERDICTS:
        raise StateMachineError(
            PIPE_GATE_NOT_PASSED,
            f"非法结论词 {verdict!r}：只允许 通过 / 不通过 / 证据不足",
        )
    if hard_block:
        return ADMISSION_REJECTED
    if verdict == VERDICT_PASS:
        return ADMISSION_ENABLED
    if verdict == VERDICT_FAIL:
        return ADMISSION_LIMITED if subgroup_persistable else ADMISSION_OBSERVE
    if shortage_kind in (SHORTAGE_COVERAGE_LOW, SHORTAGE_SINGLE_GROUP):
        return ADMISSION_LIMITED
    if shortage_kind == SHORTAGE_UNRESOLVABLE:
        return ADMISSION_REJECTED
    return ADMISSION_OBSERVE


def assert_upgrade_conditions(met: Mapping[str, bool]) -> None:
    """观察到启用四条件必须同时满足，缺一写 ``PIPE_ADMISSION_UPGRADE_UNMET``。"""
    missing = [name for name in UPGRADE_CONDITIONS if not met.get(name, False)]
    if missing:
        raise StateMachineError(
            PIPE_ADMISSION_UPGRADE_UNMET,
            f"观察→启用升级条件未满足：{', '.join(missing)}",
        )


def assert_before_confirm(state: str) -> None:
    """客户确认前因子被引用进特征集 / 预测输入 → 409 物理拒绝。"""
    if state in (LIFE_UNREGISTERED, LIFE_PENDING, LIFE_AGREED):
        raise StateMachineError(
            PIPE_REFERENCE_BEFORE_CONFIRM,
            f"state={state} 因子尚未发布，不得进入预测输入",
        )


__all__ = [
    "VERDICT_PASS",
    "VERDICT_FAIL",
    "VERDICT_INSUFFICIENT",
    "THREE_VERDICTS",
    "STAGE_ACCESS",
    "STAGE_PROBE",
    "STAGE_CALIBER",
    "STAGE_IMPACT",
    "STAGE_DRAFT",
    "STAGE_BACKTEST",
    "STAGE_ROBUSTNESS",
    "STAGE_PUSH",
    "STAGE_EFFECTIVE",
    "STAGE_MONITOR",
    "STAGE_TERMINATED",
    "LIFE_UNREGISTERED",
    "LIFE_PENDING",
    "LIFE_AGREED",
    "LIFE_PUBLISHED",
    "LIFE_TRACKING",
    "LIFE_STABLE",
    "LIFE_ALERT",
    "LIFE_DEMOTED",
    "ADMISSION_ENABLED",
    "ADMISSION_OBSERVE",
    "ADMISSION_LIMITED",
    "ADMISSION_REJECTED",
    "FOUR_ADMISSIONS",
    "SHORTAGE_DATA_SHORT",
    "SHORTAGE_COVERAGE_LOW",
    "SHORTAGE_SINGLE_GROUP",
    "SHORTAGE_UNRESOLVABLE",
    "UPGRADE_CONDITIONS",
    "StateMachineError",
    "StateMachine",
    "PIPELINE_EXECUTION",
    "FACTOR_LIFECYCLE",
    "ADMISSION",
    "PREDICTION_ELIGIBLE_STATES",
    "can_enter_prediction",
    "assert_promote_ref",
    "map_verdict_to_admission",
    "assert_upgrade_conditions",
    "assert_before_confirm",
]
