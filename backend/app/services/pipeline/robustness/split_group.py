"""S-PIPE-T05 / A18：分群稳健性道（≥60% 群 + 覆盖 SKU ≥60% + 去主导群重算）。

权威源：8步流水线-设计.md §1.4、SDD规格-8步流水线.md A18、
需求评估-8步流水线-技术视角.md §2.2.1（leave-one-group-out 防线）、
8步流水线-任务拆解.md §4 T05。

判据（只读消费逐群既有结果，不重算效应量点估计）：
- 多数群有效样本 ``n < 400`` → ``证据不足``；
- 单一群贡献 > 50% → ``不通过``，并按 leave-one-group-out 判断能否剥离主导群：
  剩余群加权效应仍 ≥ 1 pp 且下界 > 0 → 可剥离（限子群），否则观察；
- 通过群占比 ≥ 60% 且覆盖 SKU ≥ 60% 且去最大群后仍 ≥ 1 pp 且下界 > 0 → ``通过``；
- 通过群占比 < 60% 但存在稳定子群 → ``不通过`` + 可剥离（限子群）；无任何稳定子群 → 观察。

本道不自行硬拦；单群主导属非泄漏污染，按降级兜底，不一刀切拒绝。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Final

from backend.app.core.guards.promote import EFFECT_SIZE_MIN_PP, MIN_SAMPLE_N
from backend.app.services.pipeline.shared.errors import (
    PIPE_EVIDENCE_INSUFFICIENT,
    PIPE_PSEUDO_CORRELATION_ELIMINATED,
)
from backend.app.services.pipeline.shared.refs import deterministic_ref
from backend.app.services.pipeline.shared.state_machine import (
    VERDICT_FAIL,
    VERDICT_INSUFFICIENT,
    VERDICT_PASS,
)

GATE_NAME: Final = "分群"
SPLIT_RULE: Final = "按demand_group逐群回测+leave-one-group-out"
THRESHOLD_REF: Final = "robustness.split_group.v1"
MIN_PASS_GROUP_RATIO: Final = 0.60
MIN_SKU_COVERAGE: Final = 0.60
DOMINANT_SHARE: Final = 0.50


@dataclass(frozen=True)
class GroupResult:
    """单群既有结果：通过态 / SKU 覆盖 / 贡献占比 / 效应与下界 / 样本量。"""

    group_ref: str
    passed: bool
    sku_count: int
    group_sku_total: int
    contribution_share: float
    effect_pp: float | None
    ci_lower: float | None
    sample_n: int


@dataclass(frozen=True)
class GroupSplitInput:
    tenant_id: str
    candidate_ref: str
    as_of: datetime
    groups: tuple[GroupResult, ...]


@dataclass(frozen=True)
class GroupSplitVerdict:
    """分群道结论：三态 + 是否可剥离主导群 + 稳定子群范围 + 证据引用。"""

    gate_name: str
    verdict: str
    split_rule: str
    threshold_ref: str
    reason_code: str | None
    subgroup_persistable: bool
    subgroup_scope: str | None
    evidence_ref: str

    def as_dict(self) -> dict[str, object]:
        return {
            "gate_name": self.gate_name,
            "verdict": self.verdict,
            "split_rule": self.split_rule,
            "threshold_ref": self.threshold_ref,
            "reason_code": self.reason_code,
            "subgroup_persistable": self.subgroup_persistable,
            "subgroup_scope": self.subgroup_scope,
            "evidence_ref": self.evidence_ref,
        }


def _evidence_ref(inp: GroupSplitInput) -> str:
    return deterministic_ref("evidence", inp.tenant_id, inp.candidate_ref, GATE_NAME)


def _recompute_excluding(
    groups: tuple[GroupResult, ...], excluded: GroupResult
) -> tuple[float, float]:
    """去某群后用其余群贡献占比加权重算效应；下界取下界最小值（保守）。"""
    remaining = tuple(group for group in groups if group.group_ref != excluded.group_ref)
    usable: list[tuple[float, float, float]] = []
    for group in remaining:
        if group.effect_pp is None or group.contribution_share <= 0:
            continue
        usable.append(
            (group.effect_pp, group.contribution_share, group.ci_lower or 0.0)
        )
    if not usable:
        return (0.0, 0.0)
    weight_sum = sum(weight for _, weight, _ in usable)
    effect = sum(value * weight for value, weight, _ in usable) / weight_sum
    lower = min(lower for _, _, lower in usable)
    return (float(effect), float(lower))


def _stable_subgroups(groups: tuple[GroupResult, ...]) -> tuple[str, ...]:
    """稳定子群：样本达标、通过、CI 下界 > 0 且效应达到最小增量。"""
    return tuple(
        group.group_ref
        for group in groups
        if group.sample_n >= MIN_SAMPLE_N
        and group.passed
        and group.ci_lower is not None
        and group.ci_lower > 0
        and group.effect_pp is not None
        and abs(group.effect_pp) >= EFFECT_SIZE_MIN_PP
    )


def evaluate_group_split(inp: GroupSplitInput) -> GroupSplitVerdict:
    """分群道判据：证据不足优先，单群主导判不通过，稳定子群可剥离时限子群。"""
    groups = inp.groups
    evidence = _evidence_ref(inp)
    if not groups:
        return GroupSplitVerdict(
            gate_name=GATE_NAME,
            verdict=VERDICT_INSUFFICIENT,
            split_rule=SPLIT_RULE,
            threshold_ref=THRESHOLD_REF,
            reason_code=PIPE_EVIDENCE_INSUFFICIENT,
            subgroup_persistable=False,
            subgroup_scope=None,
            evidence_ref=evidence,
        )

    small_count = sum(1 for group in groups if group.sample_n < MIN_SAMPLE_N)
    if small_count > len(groups) / 2:
        return GroupSplitVerdict(
            gate_name=GATE_NAME,
            verdict=VERDICT_INSUFFICIENT,
            split_rule=SPLIT_RULE,
            threshold_ref=THRESHOLD_REF,
            reason_code=PIPE_EVIDENCE_INSUFFICIENT,
            subgroup_persistable=False,
            subgroup_scope=None,
            evidence_ref=evidence,
        )

    dominant = max(groups, key=lambda group: group.contribution_share)
    stable = _stable_subgroups(groups)
    scope = ",".join(stable) if stable else None

    if dominant.contribution_share > DOMINANT_SHARE:
        remaining_effect, remaining_lower = _recompute_excluding(groups, dominant)
        persistable = (
            remaining_effect >= EFFECT_SIZE_MIN_PP and remaining_lower > 0
        )
        return GroupSplitVerdict(
            gate_name=GATE_NAME,
            verdict=VERDICT_FAIL,
            split_rule=SPLIT_RULE,
            threshold_ref=THRESHOLD_REF,
            reason_code=PIPE_PSEUDO_CORRELATION_ELIMINATED,
            subgroup_persistable=persistable,
            subgroup_scope=scope,
            evidence_ref=evidence,
        )

    passed_groups = tuple(group for group in groups if group.passed)
    pass_ratio = len(passed_groups) / len(groups)
    sku_total = sum(group.group_sku_total for group in groups)
    covered_sku = sum(group.sku_count for group in passed_groups)
    coverage = covered_sku / sku_total if sku_total > 0 else 0.0
    loo_effect, loo_lower = _recompute_excluding(groups, dominant)

    if (
        pass_ratio >= MIN_PASS_GROUP_RATIO
        and coverage >= MIN_SKU_COVERAGE
        and loo_effect >= EFFECT_SIZE_MIN_PP
        and loo_lower > 0
    ):
        return GroupSplitVerdict(
            gate_name=GATE_NAME,
            verdict=VERDICT_PASS,
            split_rule=SPLIT_RULE,
            threshold_ref=THRESHOLD_REF,
            reason_code=None,
            subgroup_persistable=False,
            subgroup_scope=None,
            evidence_ref=evidence,
        )

    return GroupSplitVerdict(
        gate_name=GATE_NAME,
        verdict=VERDICT_FAIL,
        split_rule=SPLIT_RULE,
        threshold_ref=THRESHOLD_REF,
        reason_code=PIPE_PSEUDO_CORRELATION_ELIMINATED,
        subgroup_persistable=bool(stable),
        subgroup_scope=scope,
        evidence_ref=evidence,
    )


__all__ = [
    "GATE_NAME",
    "SPLIT_RULE",
    "THRESHOLD_REF",
    "MIN_PASS_GROUP_RATIO",
    "MIN_SKU_COVERAGE",
    "DOMINANT_SHARE",
    "GroupResult",
    "GroupSplitInput",
    "GroupSplitVerdict",
    "evaluate_group_split",
]
