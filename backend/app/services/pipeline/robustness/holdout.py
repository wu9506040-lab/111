"""S-PIPE-T05 / A19：留出集稳健性道（最后 12 周不进训练调参）。

权威源：8步流水线-设计.md §1.4、SDD规格-8步流水线.md A19、
需求评估-8步流水线-技术视角.md §2.2.1/§2.2.2/§2.2.4、
8步流水线-任务拆解.md §4 T05。

判据（复用 T04 协议冻结的物理拦截，不自行实现第二套冻结）：
- ``FrozenProtocol.assert_same`` 不一致 / 留出集参与调参 / 训练截止不是 T-12 /
  留出跨度不是 12 周 → ``不通过`` + 硬拦标志（门禁未过），生成新版本重跑后重判；
- 留出集样本 ``n < 400``（或效应量 / CI 缺失）→ ``证据不足``，不出点估计；
- WAPE 改善 ≥ 1 pp 且 CI 下界 > 0 且方向与训练段一致 → ``通过``；
- 其余（效应 < 1 pp / 方向相反 / CI 下界 ≤ 0）→ ``不通过``，非硬拦走观察。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from backend.app.core.guards.promote import EFFECT_SIZE_MIN_PP, MIN_SAMPLE_N
from backend.app.services.backtest_service import FrozenProtocol, ProtocolError
from backend.app.services.pipeline.shared.errors import (
    PIPE_EVIDENCE_INSUFFICIENT,
    PIPE_GATE_NOT_PASSED,
    PIPE_PSEUDO_CORRELATION_ELIMINATED,
)
from backend.app.services.pipeline.shared.refs import deterministic_ref
from backend.app.services.pipeline.shared.state_machine import (
    VERDICT_FAIL,
    VERDICT_INSUFFICIENT,
    VERDICT_PASS,
)

GATE_NAME: Final = "留出集"
SPLIT_RULE: Final = "最后12周不进训练调参+协议冻结核对"
THRESHOLD_REF: Final = "robustness.holdout.v1"
HOLDOUT_WEEKS: Final = 12
TRAIN_CUTOFF_WEEKS: Final = 12


@dataclass(frozen=True)
class HoldoutInput:
    """留出集道输入：冻结协议 + 重跑观测 + 留出窗口声明 + 留出集既有效应。"""

    tenant_id: str
    candidate_ref: str
    as_of: datetime
    frozen: FrozenProtocol
    protocol_observed: Mapping[str, object]
    holdout_weeks: int
    train_cutoff_weeks: int
    holdout_used_in_training: bool
    holdout_effect_pp: float | None
    holdout_ci_lower: float | None
    train_direction: int
    holdout_sample_n: int


@dataclass(frozen=True)
class HoldoutVerdict:
    """留出集道结论：三态 + 硬拦标志 + 协议引用 + 证据引用。"""

    gate_name: str
    verdict: str
    split_rule: str
    threshold_ref: str
    reason_code: str | None
    hard_block: bool
    protocol_ref: str
    evidence_ref: str

    def as_dict(self) -> dict[str, object]:
        return {
            "gate_name": self.gate_name,
            "verdict": self.verdict,
            "split_rule": self.split_rule,
            "threshold_ref": self.threshold_ref,
            "reason_code": self.reason_code,
            "hard_block": self.hard_block,
            "protocol_ref": self.protocol_ref,
            "evidence_ref": self.evidence_ref,
        }


def _evidence_ref(inp: HoldoutInput) -> str:
    return deterministic_ref("evidence", inp.tenant_id, inp.candidate_ref, GATE_NAME)


def _result(
    inp: HoldoutInput,
    *,
    verdict: str,
    reason_code: str | None,
    hard_block: bool = False,
) -> HoldoutVerdict:
    return HoldoutVerdict(
        gate_name=GATE_NAME,
        verdict=verdict,
        split_rule=SPLIT_RULE,
        threshold_ref=THRESHOLD_REF,
        reason_code=reason_code,
        hard_block=hard_block,
        protocol_ref=inp.frozen.protocol_id,
        evidence_ref=_evidence_ref(inp),
    )


def evaluate_holdout(inp: HoldoutInput) -> HoldoutVerdict:
    """留出集道判据：协议冻结破坏 / 留出集调参属硬拦，其余按三态三值判。"""
    try:
        inp.frozen.assert_same(inp.protocol_observed)
    except ProtocolError:
        return _result(inp, verdict=VERDICT_FAIL, reason_code=PIPE_GATE_NOT_PASSED, hard_block=True)

    if (
        inp.holdout_used_in_training
        or inp.holdout_weeks != HOLDOUT_WEEKS
        or inp.train_cutoff_weeks != TRAIN_CUTOFF_WEEKS
    ):
        return _result(inp, verdict=VERDICT_FAIL, reason_code=PIPE_GATE_NOT_PASSED, hard_block=True)

    if (
        inp.holdout_sample_n < MIN_SAMPLE_N
        or inp.holdout_effect_pp is None
        or inp.holdout_ci_lower is None
    ):
        return _result(
            inp, verdict=VERDICT_INSUFFICIENT, reason_code=PIPE_EVIDENCE_INSUFFICIENT
        )

    holdout_direction = 1 if inp.holdout_effect_pp > 0 else -1 if inp.holdout_effect_pp < 0 else 0
    stable = (
        abs(inp.holdout_effect_pp) >= EFFECT_SIZE_MIN_PP
        and inp.holdout_ci_lower > 0
        and holdout_direction == inp.train_direction
        and holdout_direction != 0
    )
    if not stable:
        return _result(
            inp,
            verdict=VERDICT_FAIL,
            reason_code=PIPE_PSEUDO_CORRELATION_ELIMINATED,
        )
    return _result(inp, verdict=VERDICT_PASS, reason_code=None)


__all__ = [
    "GATE_NAME",
    "SPLIT_RULE",
    "THRESHOLD_REF",
    "HOLDOUT_WEEKS",
    "TRAIN_CUTOFF_WEEKS",
    "HoldoutInput",
    "HoldoutVerdict",
    "evaluate_holdout",
]
