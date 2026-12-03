"""S-PIPE-T05 / A17：分时段稳健性道（104 周切前 52 / 后 52 各重跑）。

权威源：8步流水线-设计.md §1.4、SDD规格-8步流水线.md A17、
需求评估-8步流水线-技术视角.md §2.2.1、8步流水线-任务拆解.md §4 T05。

判据（纯函数，只读消费既有回测结果，不重算效应量点估计）：
- 任一段有效样本 ``n < 400``（或效应量 / CI 缺失）→ ``证据不足``，不出点估计；
- 两段效应量同号、且各段 CI 下界 > 0 → ``通过``；
- 任一段符号翻转 / CI 下界 ≤ 0 / 效应量为 0 → ``不通过``（方向存疑，非硬拦）。

不通过为方向存疑，走观察态兜底；只有复核检出泄漏才转拒绝，本道不自行硬拦。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Final

from backend.app.core.guards.promote import MIN_SAMPLE_N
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

GATE_NAME: Final = "分时段"
FIRST_SEGMENT_WEEKS: Final = 52
SECOND_SEGMENT_WEEKS: Final = 52
TOTAL_WEEKS: Final = FIRST_SEGMENT_WEEKS + SECOND_SEGMENT_WEEKS
SPLIT_RULE: Final = "104周切前52/后52各重跑"
THRESHOLD_REF: Final = "robustness.split_time.v1"


@dataclass(frozen=True)
class SegmentResult:
    """单段复算结果：效应符号 / CI 下界 / 有效样本，不携带业务数值到审计。"""

    label: str
    effect_pp: float | None
    ci_lower: float | None
    sample_n: int


@dataclass(frozen=True)
class TimeSplitInput:
    """分时段道输入：tenant/candidate 锚点 + 两段既有结果。"""

    tenant_id: str
    candidate_ref: str
    as_of: datetime
    first: SegmentResult
    second: SegmentResult


@dataclass(frozen=True)
class TimeSplitVerdict:
    """分时段道结论：三态 + 失败道名 + 阈值引用 + 证据引用。"""

    gate_name: str
    verdict: str
    split_rule: str
    threshold_ref: str
    reason_code: str | None
    evidence_ref: str

    def as_dict(self) -> dict[str, object]:
        return {
            "gate_name": self.gate_name,
            "verdict": self.verdict,
            "split_rule": self.split_rule,
            "threshold_ref": self.threshold_ref,
            "reason_code": self.reason_code,
            "evidence_ref": self.evidence_ref,
        }


def _evidence_ref(inp: TimeSplitInput) -> str:
    return deterministic_ref("evidence", inp.tenant_id, inp.candidate_ref, GATE_NAME)


def _insufficient(inp: TimeSplitInput) -> TimeSplitVerdict:
    return TimeSplitVerdict(
        gate_name=GATE_NAME,
        verdict=VERDICT_INSUFFICIENT,
        split_rule=SPLIT_RULE,
        threshold_ref=THRESHOLD_REF,
        reason_code=PIPE_EVIDENCE_INSUFFICIENT,
        evidence_ref=_evidence_ref(inp),
    )


def _sign(value: float) -> int:
    if value > 0:
        return 1
    if value < 0:
        return -1
    return 0


def evaluate_time_split(inp: TimeSplitInput) -> TimeSplitVerdict:
    """分时段道判据：证据不足优先于不通过，同号且 CI 下界全正才通过。"""
    segments = (inp.first, inp.second)
    if any(
        segment.sample_n < MIN_SAMPLE_N
        or segment.effect_pp is None
        or segment.ci_lower is None
        for segment in segments
    ):
        return _insufficient(inp)

    effects = tuple(segment.effect_pp for segment in segments)
    lower_bounds = tuple(segment.ci_lower for segment in segments)
    signs = tuple(_sign(effect) for effect in effects if effect is not None)
    stable = (
        len(signs) == 2
        and signs[0] != 0
        and signs[0] == signs[1]
        and all(bound is not None and bound > 0 for bound in lower_bounds)
    )
    if not stable:
        return TimeSplitVerdict(
            gate_name=GATE_NAME,
            verdict=VERDICT_FAIL,
            split_rule=SPLIT_RULE,
            threshold_ref=THRESHOLD_REF,
            reason_code=PIPE_PSEUDO_CORRELATION_ELIMINATED,
            evidence_ref=_evidence_ref(inp),
        )
    return TimeSplitVerdict(
        gate_name=GATE_NAME,
        verdict=VERDICT_PASS,
        split_rule=SPLIT_RULE,
        threshold_ref=THRESHOLD_REF,
        reason_code=None,
        evidence_ref=_evidence_ref(inp),
    )


__all__ = [
    "GATE_NAME",
    "FIRST_SEGMENT_WEEKS",
    "SECOND_SEGMENT_WEEKS",
    "TOTAL_WEEKS",
    "SPLIT_RULE",
    "THRESHOLD_REF",
    "SegmentResult",
    "TimeSplitInput",
    "TimeSplitVerdict",
    "evaluate_time_split",
]
