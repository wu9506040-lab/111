"""S-PIPE-T05 / A33–A34：§8.15.3 六类污染检出（仅时间泄漏硬拦）。

权威源：8步流水线-设计.md §8.15.3 六类污染检出表、SDD规格-8步流水线.md A33/A34、
8步流水线-任务拆解.md §4 T05。

核心原则（用户硬约束）：
- 六类中**只有时间泄漏硬拦，无例外**，命中即拒绝并写淘汰审计；
- 其余五类（共同趋势 / 共同季节 / 促销冲击 / 选择偏差 / 数据质量）一律
  「限子群 + 观察态」兜底，不一刀切拒绝，避免误杀有潜力的因子；
- 污染检出只记门禁码、阈值引用与证据引用，不记业务数值，措辞用「未通过检验」。

时间泄漏复用 T01 ``check_known_at_batch`` 逐行双断言（整批拒绝、零部分结果），
不在本模块另造等价断言。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Final

from backend.app.services.pipeline.shared.errors import (
    LEAK_GUARD_VIOLATION,
    PIPE_ADMISSION_LIMITED,
    PIPE_ADMISSION_OBSERVE,
    PIPE_EVIDENCE_INSUFFICIENT,
    PIPE_GATE_NOT_PASSED,
    PIPE_NO_TIMESTAMP,
)
from backend.app.services.pipeline.shared.known_at_assert import (
    check_known_at_batch,
)
from backend.app.services.pipeline.shared.refs import deterministic_ref
from backend.app.services.pipeline.shared.state_machine import (
    ADMISSION_LIMITED,
    ADMISSION_OBSERVE,
    ADMISSION_REJECTED,
)
from backend.app.services.pipeline.robustness.robustness_service import HARD_BLOCK_CODES

POLLUTION_TIME_LEAK: Final = "时间泄漏"
POLLUTION_COMMON_TREND: Final = "共同趋势"
POLLUTION_COMMON_SEASON: Final = "共同季节"
POLLUTION_PROMO_SHOCK: Final = "促销冲击"
POLLUTION_SELECTION_BIAS: Final = "选择偏差"
POLLUTION_DATA_QUALITY: Final = "数据质量"
SIX_POLLUTIONS: Final[tuple[str, ...]] = (
    POLLUTION_TIME_LEAK,
    POLLUTION_COMMON_TREND,
    POLLUTION_COMMON_SEASON,
    POLLUTION_PROMO_SHOCK,
    POLLUTION_SELECTION_BIAS,
    POLLUTION_DATA_QUALITY,
)

RESONANCE_MAX_SHARE: Final = 0.60
DOMINANT_CONTRIBUTION_MAX: Final = 0.50
MIN_EFFECT_PP: Final = 1.0
MAX_NULL_RATE: Final = 0.20
MAX_OUTLIER_DENSITY: Final = 0.10
THRESHOLD_REF: Final = "robustness.pollution.v1"


@dataclass(frozen=True)
class PollutionRow:
    """取数前逐行双断言用的行：引用 + 可知时点 + 发生时点。"""

    ref: str
    known_at: datetime | None
    occurred_at: datetime | None


@dataclass(frozen=True)
class PollutionSpec:
    """六类污染的统一输入；只填与该类相关的字段，其余保持默认。"""

    kind: str
    tenant_id: str
    candidate_ref: str
    as_of: datetime
    origin: datetime
    rows: tuple[PollutionRow, ...] = ()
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


@dataclass(frozen=True)
class PollutionFinding:
    """污染检出结论：是否命中 / 是否硬拦 / 四态去向 / 门禁码 / 证据引用。"""

    kind: str
    detected: bool
    hard_block: bool
    admission_state: str
    reason_code: str
    detail_codes: tuple[str, ...]
    evidence_ref: str
    reason_text: str

    def as_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "detected": self.detected,
            "hard_block": self.hard_block,
            "admission_state": self.admission_state,
            "reason_code": self.reason_code,
            "detail_codes": list(self.detail_codes),
            "evidence_ref": self.evidence_ref,
            "reason_text": self.reason_text,
        }


def _evidence_ref(spec: PollutionSpec) -> str:
    return deterministic_ref(
        "evidence", spec.tenant_id, spec.candidate_ref, spec.kind, THRESHOLD_REF
    )


def _finding(
    spec: PollutionSpec,
    *,
    detected: bool,
    hard_block: bool,
    admission_state: str,
    reason_code: str,
    detail_codes: tuple[str, ...] = (),
    reason_text: str = "",
) -> PollutionFinding:
    return PollutionFinding(
        kind=spec.kind,
        detected=detected,
        hard_block=hard_block,
        admission_state=admission_state,
        reason_code=reason_code,
        detail_codes=detail_codes,
        evidence_ref=_evidence_ref(spec),
        reason_text=reason_text,
    )


def _not_detected(spec: PollutionSpec) -> PollutionFinding:
    return _finding(
        spec,
        detected=False,
        hard_block=False,
        admission_state="",
        reason_code="",
        reason_text="未检出该类污染",
    )


def _detect_time_leak(spec: PollutionSpec) -> PollutionFinding:
    """时间泄漏：复用 T01 双断言 + 封闭硬拦清单，任一命中整批拒绝。"""
    codes: list[str] = []
    result = check_known_at_batch(
        spec.rows,
        as_of=spec.as_of,
        origin=spec.origin,
        as_of_upper_bound=spec.as_of_upper_bound,
    )
    if not result.passed:
        if result.code:
            codes.append(result.code)
        codes.extend(item.reason_code for item in result.failures)
    if spec.known_at_derivable is False:
        codes.append(PIPE_NO_TIMESTAMP)
    if spec.gate_passed is False:
        codes.append(PIPE_GATE_NOT_PASSED)

    if not codes:
        return _not_detected(spec)
    hard_code = next((code for code in codes if code in HARD_BLOCK_CODES), LEAK_GUARD_VIOLATION)
    return _finding(
        spec,
        detected=True,
        hard_block=True,
        admission_state=ADMISSION_REJECTED,
        reason_code=hard_code,
        detail_codes=tuple(codes),
        reason_text="未通过检验：时间泄漏命中硬拦清单，整批拒绝、自动路径终止",
    )


def _detect_common_trend(spec: PollutionSpec) -> PollutionFinding:
    """共同趋势：去趋势后不显著 / ±2 周平移翻转 / 反向滞后同等强度 → 兜底。"""
    if not (
        (spec.detrended_ci_lower is not None and spec.detrended_ci_lower <= 0)
        or spec.shift_sign_flip
        or spec.reverse_lag_equal_strength
    ):
        return _not_detected(spec)
    limited = spec.shift_sign_flip or spec.reverse_lag_equal_strength
    return _finding(
        spec,
        detected=True,
        hard_block=False,
        admission_state=ADMISSION_LIMITED if limited else ADMISSION_OBSERVE,
        reason_code=PIPE_ADMISSION_LIMITED if limited else PIPE_ADMISSION_OBSERVE,
        detail_codes=("COMMON_TREND_SIGN_FLIP",) if limited else ("COMMON_TREND_WEAK",),
        reason_text="未通过检验：去趋势后相关不稳健，落限子群 / 观察继续看",
    )


def _detect_common_season(spec: PollutionSpec) -> PollutionFinding:
    """共同季节：去季节后 CI 下界 ≤ 0 或同期共振占比 > 60% → 兜底。"""
    resonance = spec.resonance_share is not None and spec.resonance_share > RESONANCE_MAX_SHARE
    weak = spec.deseasonal_ci_lower is not None and spec.deseasonal_ci_lower <= 0
    if not (resonance or weak):
        return _not_detected(spec)
    return _finding(
        spec,
        detected=True,
        hard_block=False,
        admission_state=ADMISSION_LIMITED if resonance else ADMISSION_OBSERVE,
        reason_code=PIPE_ADMISSION_LIMITED if resonance else PIPE_ADMISSION_OBSERVE,
        detail_codes=("SEASON_RESONANCE",) if resonance else ("SEASON_WEAK",),
        reason_text="未通过检验：去季节后证据不足，落限子群 / 观察继续看",
    )


def _detect_promo_shock(spec: PollutionSpec) -> PollutionFinding:
    """促销冲击：剔除事件窗后效应 < 1 pp 或 CI 下界 ≤ 0 → 观察态。"""
    weak_effect = (
        spec.after_event_effect_pp is not None
        and spec.after_event_effect_pp < MIN_EFFECT_PP
    )
    weak_ci = spec.after_event_ci_lower is not None and spec.after_event_ci_lower <= 0
    if not (weak_effect or weak_ci):
        return _not_detected(spec)
    return _finding(
        spec,
        detected=True,
        hard_block=False,
        admission_state=ADMISSION_OBSERVE,
        reason_code=PIPE_ADMISSION_OBSERVE,
        detail_codes=("PROMO_SHOCK_CONFOUND",),
        reason_text="未通过检验：事件窗剔除后增量不足，落观察态继续看",
    )


def _detect_selection_bias(spec: PollutionSpec) -> PollutionFinding:
    """选择偏差：单群贡献 > 50% 或 α 校正后不显著 → 限子群 / 观察，不拒绝。"""
    dominant = (
        spec.single_group_contribution is not None
        and spec.single_group_contribution > DOMINANT_CONTRIBUTION_MAX
    )
    weak_alpha = spec.alpha_corrected_significant is False
    if not (dominant or weak_alpha):
        return _not_detected(spec)
    return _finding(
        spec,
        detected=True,
        hard_block=False,
        admission_state=ADMISSION_LIMITED if dominant else ADMISSION_OBSERVE,
        reason_code=PIPE_ADMISSION_LIMITED if dominant else PIPE_ADMISSION_OBSERVE,
        detail_codes=("SINGLE_GROUP_DOMINANT",) if dominant else ("ALPHA_CORRECTED_WEAK",),
        reason_text="未通过检验：存在单群主导或多重比较校正后不显著，落限子群 / 观察",
    )


def _detect_data_quality(spec: PollutionSpec) -> PollutionFinding:
    """数据质量：探查阶段空值 / 异常密度超阈 → 观察态（清洗后重评）。

    口径卡三问与探查结果的单位冲突属门禁未过，走硬拦，不在本类判。
    """
    dirty = (spec.null_rate is not None and spec.null_rate > MAX_NULL_RATE) or (
        spec.outlier_density is not None
        and spec.outlier_density > MAX_OUTLIER_DENSITY
    )
    if not dirty:
        return _not_detected(spec)
    return _finding(
        spec,
        detected=True,
        hard_block=False,
        admission_state=ADMISSION_OBSERVE,
        reason_code=PIPE_EVIDENCE_INSUFFICIENT,
        detail_codes=("DATA_QUALITY_DIRTY",),
        reason_text="未通过检验：探查数据质量超阈，清洗后重评，落观察态",
    )


_DETECTORS = {
    POLLUTION_TIME_LEAK: _detect_time_leak,
    POLLUTION_COMMON_TREND: _detect_common_trend,
    POLLUTION_COMMON_SEASON: _detect_common_season,
    POLLUTION_PROMO_SHOCK: _detect_promo_shock,
    POLLUTION_SELECTION_BIAS: _detect_selection_bias,
    POLLUTION_DATA_QUALITY: _detect_data_quality,
}


def detect_pollution(spec: PollutionSpec) -> PollutionFinding:
    """六类污染统一入口：未知类型 fail-closed，绝不落入观察态蒙混过关。"""
    detector = _DETECTORS.get(spec.kind)
    if detector is None:
        raise ValueError(f"未知污染类型：{spec.kind!r}")
    return detector(spec)


def detect_all(specs: tuple[PollutionSpec, ...]) -> tuple[PollutionFinding, ...]:
    """批量检出：任一时间泄漏命中即整体硬拦，其余保持各自兜底处置。"""
    return tuple(detect_pollution(spec) for spec in specs)


__all__ = [
    "POLLUTION_TIME_LEAK",
    "POLLUTION_COMMON_TREND",
    "POLLUTION_COMMON_SEASON",
    "POLLUTION_PROMO_SHOCK",
    "POLLUTION_SELECTION_BIAS",
    "POLLUTION_DATA_QUALITY",
    "SIX_POLLUTIONS",
    "HARD_BLOCK_CODES",
    "THRESHOLD_REF",
    "PollutionRow",
    "PollutionSpec",
    "PollutionFinding",
    "detect_pollution",
    "detect_all",
]
