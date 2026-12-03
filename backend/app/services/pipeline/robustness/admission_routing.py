"""S-PIPE-T05 / A32：§8.15.2 数据少的四种分流与来源标记链。

权威源：8步流水线-设计.md §8.15.2 四种分流规则表、SDD规格-8步流水线.md A32、
8步流水线-任务拆解.md §4 T05。

纪律：
- 历史短 → 观察（L0 不池化，攒 8–12 周）；覆盖低 → 限子群（L1）；
  时间稀疏 → 观察（L1）；样本不足 → 观察（L2，逐级标两级）；
- ``pool_tier`` 上限 L2，不向 L3 / L4 降级；每降一级 ``source_label`` 追加一条
  ``{from_tier, to_tier, reason, as_of, evidence_ref}``，层级不变则不追加；
- 数据少不是拒绝理由，是降级理由；分流处置与来源标记同步写状态卡与事件子表。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Final

from backend.app.services.pipeline.shared.errors import (
    PIPE_ADMISSION_LIMITED,
    PIPE_ADMISSION_OBSERVE,
    PIPE_HISTORY_INSUFFICIENT,
)
from backend.app.services.pipeline.shared.state_machine import (
    ADMISSION_LIMITED,
    ADMISSION_OBSERVE,
    SHORTAGE_COVERAGE_LOW,
    SHORTAGE_DATA_SHORT,
)

ROUTE_HISTORY_SHORT: Final = "history_short"
ROUTE_COVERAGE_LOW: Final = "coverage_low"
ROUTE_TIME_SPARSE: Final = "time_sparse"
ROUTE_SAMPLE_SHORT: Final = "sample_short"
FOUR_ROUTES: Final[tuple[str, ...]] = (
    ROUTE_HISTORY_SHORT,
    ROUTE_COVERAGE_LOW,
    ROUTE_TIME_SPARSE,
    ROUTE_SAMPLE_SHORT,
)

TIER_L0: Final = "L0"
TIER_L1: Final = "L1"
TIER_L2: Final = "L2"
TIER_ORDER: Final[tuple[str, ...]] = (TIER_L0, TIER_L1, TIER_L2)

HISTORY_MIN_WEEKS: Final = 8
MIN_COVERAGE: Final = 0.60
MIN_VALID_WEEK_RATIO: Final = 0.60
MAX_VALID_GAP_WEEKS: Final = 2
MIN_SAMPLE_N: Final = 400
MIN_N_EFF: Final = 52


@dataclass(frozen=True)
class SourceLabel:
    """一次池化降级的来源标记（append-only 链中的一条）。"""

    from_tier: str
    to_tier: str
    reason: str
    as_of: datetime
    evidence_ref: str

    def as_dict(self) -> dict[str, object]:
        return {
            "from_tier": self.from_tier,
            "to_tier": self.to_tier,
            "reason": self.reason,
            "as_of": self.as_of,
            "evidence_ref": self.evidence_ref,
        }


@dataclass(frozen=True)
class RoutingInput:
    """分流输入：tenant/candidate 锚点 + 该分流类型的量化条件 + 当前池化层级。"""

    tenant_id: str
    candidate_ref: str
    kind: str
    as_of: datetime
    evidence_ref: str
    history_weeks: int = 0
    coverage: float | None = None
    valid_week_ratio: float | None = None
    max_gap_weeks: int = 0
    sample_n: int = 0
    n_eff: int = 0
    current_tier: str = TIER_L0
    current_labels: tuple[SourceLabel, ...] = ()


@dataclass(frozen=True)
class RoutingDecision:
    """分流处置：是否命中、四态去向、池化层级、完整来源标记链与升级提示。"""

    triggered: bool
    kind: str
    admission_state: str
    pool_tier: str
    source_label: tuple[SourceLabel, ...]
    reason_code: str
    shortage_kind: str
    upgrade_hint: str

    def as_dict(self) -> dict[str, object]:
        return {
            "triggered": self.triggered,
            "kind": self.kind,
            "admission_state": self.admission_state,
            "pool_tier": self.pool_tier,
            "source_label": [item.as_dict() for item in self.source_label],
            "reason_code": self.reason_code,
            "shortage_kind": self.shortage_kind,
            "upgrade_hint": self.upgrade_hint,
        }


def _descend(
    inp: RoutingInput, target_tier: str, reason: str
) -> tuple[str, tuple[SourceLabel, ...]]:
    """逐级下探到 target_tier（上限 L2），每级追加一条来源标记。"""
    current_index = TIER_ORDER.index(inp.current_tier)
    target_index = min(TIER_ORDER.index(target_tier), TIER_ORDER.index(TIER_L2))
    labels = list(inp.current_labels)
    tier = inp.current_tier
    for index in range(current_index + 1, target_index + 1):
        next_tier = TIER_ORDER[index]
        labels.append(
            SourceLabel(
                from_tier=tier,
                to_tier=next_tier,
                reason=reason,
                as_of=inp.as_of,
                evidence_ref=inp.evidence_ref,
            )
        )
        tier = next_tier
    return tier, tuple(labels)


def _not_triggered(inp: RoutingInput) -> RoutingDecision:
    return RoutingDecision(
        triggered=False,
        kind=inp.kind,
        admission_state="",
        pool_tier=inp.current_tier,
        source_label=inp.current_labels,
        reason_code="",
        shortage_kind="",
        upgrade_hint="",
    )


def route_shortage(inp: RoutingInput) -> RoutingDecision:
    """四种分流判据：条件命中才降级；每降一级追加一条来源标记，L2 封顶。"""
    if inp.kind == ROUTE_HISTORY_SHORT:
        if inp.history_weeks >= HISTORY_MIN_WEEKS:
            return _not_triggered(inp)
        return RoutingDecision(
            triggered=True,
            kind=inp.kind,
            admission_state=ADMISSION_OBSERVE,
            pool_tier=inp.current_tier,
            source_label=inp.current_labels,
            reason_code=PIPE_HISTORY_INSUFFICIENT,
            shortage_kind=SHORTAGE_DATA_SHORT,
            upgrade_hint="攒够 8–12 周且 n_eff ≥ 52、单元 n ≥ 400 自动重评",
        )

    if inp.kind == ROUTE_COVERAGE_LOW:
        if inp.coverage is None or inp.coverage >= MIN_COVERAGE:
            return _not_triggered(inp)
        tier, labels = _descend(inp, TIER_L1, f"from:{inp.current_tier}→L1,reason:coverage_low")
        return RoutingDecision(
            triggered=True,
            kind=inp.kind,
            admission_state=ADMISSION_LIMITED,
            pool_tier=tier,
            source_label=labels,
            reason_code=PIPE_ADMISSION_LIMITED,
            shortage_kind=SHORTAGE_COVERAGE_LOW,
            upgrade_hint="覆盖达标子群五维全达标 → 升级启用",
        )

    if inp.kind == ROUTE_TIME_SPARSE:
        sparse = (
            inp.valid_week_ratio is not None and inp.valid_week_ratio < MIN_VALID_WEEK_RATIO
        ) or inp.max_gap_weeks > MAX_VALID_GAP_WEEKS
        if not sparse:
            return _not_triggered(inp)
        tier, labels = _descend(inp, TIER_L1, f"from:{inp.current_tier}→L1,reason:time_sparse")
        return RoutingDecision(
            triggered=True,
            kind=inp.kind,
            admission_state=ADMISSION_OBSERVE,
            pool_tier=tier,
            source_label=labels,
            reason_code=PIPE_ADMISSION_OBSERVE,
            shortage_kind=SHORTAGE_DATA_SHORT,
            upgrade_hint="连续 ≥ 8 周有效观测且覆盖达标 → 重评",
        )

    if inp.kind == ROUTE_SAMPLE_SHORT:
        if inp.sample_n >= MIN_SAMPLE_N and inp.n_eff >= MIN_N_EFF:
            return _not_triggered(inp)
        tier, labels = _descend(inp, TIER_L2, f"from:{inp.current_tier}→L2,reason:sample_short")
        return RoutingDecision(
            triggered=True,
            kind=inp.kind,
            admission_state=ADMISSION_OBSERVE,
            pool_tier=tier,
            source_label=labels,
            reason_code=PIPE_ADMISSION_OBSERVE,
            shortage_kind=SHORTAGE_DATA_SHORT,
            upgrade_hint="n ≥ 400 且 n_eff ≥ 52 → 自动重评",
        )

    raise ValueError(f"未知分流类型：{inp.kind!r}")


def route_all(inputs: tuple[RoutingInput, ...]) -> tuple[RoutingDecision, ...]:
    """多路分流串联：按输入顺序逐条判，命中才进入来源标记链。"""
    return tuple(route_shortage(inp) for inp in inputs)


__all__ = [
    "ROUTE_HISTORY_SHORT",
    "ROUTE_COVERAGE_LOW",
    "ROUTE_TIME_SPARSE",
    "ROUTE_SAMPLE_SHORT",
    "FOUR_ROUTES",
    "TIER_L0",
    "TIER_L1",
    "TIER_L2",
    "TIER_ORDER",
    "SourceLabel",
    "RoutingInput",
    "RoutingDecision",
    "route_shortage",
    "route_all",
]
