"""S-PIPE-T03 编排：四层防线串联 + 候选落 ``pipeline_impact_candidate`` 表对象。

权威源：8步流水线-设计.md §1.3 / §2 接口 4、SDD规格-8步流水线.md A8–A11、
需求评估-8步流水线-技术视角.md §2.1.5。

纪律：
- 四层全通过且 ``lag_k > 0`` → ``verdict=待验证``（候选清单，非结论、不做因果判断）；
  缺任一层 / 反向滞后 / 样本不足 / 三口径符号翻转 → ``verdict=证据不足``，不产出正向候选。
- 因果词正则拦截「导致 / 造成」，命中即拒绝写入；证据等级封顶「品类默认」。
- ``feature_ref`` 恒为空：本步只出候选，不产生 ``feature_id``（属 T04）。
- 每条候选带四层防线留痕、``lag_k``、``n_comparisons``、``alpha_family``、CI、
  ``actual_basis``；引用只存 ID 与门禁码，不存业务数值。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime

from backend.app.core.features.group_template import GroupProfileBaseline
from backend.app.core.temporal.knowledge_time import require_aware
from backend.app.services.pipeline.impact.alpha_correction import (
    DEFAULT_HORIZONS,
    DEFAULT_LAG_ORDERS,
    apply_alpha_correction,
)
from backend.app.services.pipeline.impact.detrend import (
    SparseProfile,
    decompose_and_correlate,
    p_value_for,
)
from backend.app.services.pipeline.impact.group_consistency import (
    check_group_consistency,
)
from backend.app.services.pipeline.impact.shift_check import (
    check_shift,
)
from backend.app.services.pipeline.shared.errors import (
    PIPE_GATE_NOT_PASSED,
    PIPE_KNOWN_AT_ASSERT,
    PipelineError,
)
from backend.app.services.pipeline.shared.refs import deterministic_ref

VERDICT_PENDING = "待验证"
VERDICT_INSUFFICIENT = "证据不足"
CAUSAL_PATTERN = re.compile(r"导致|造成")
SCAN_LAGS: tuple[int, ...] = tuple(range(-4, 5))
VALID_ACTUAL_BASES: frozenset[str] = frozenset({"严格", "还原", "全量"})

# 与 010_pipeline_tables.sql 的 pipeline_impact_candidate 列顺序一致。
CANDIDATE_TABLE_COLUMNS: tuple[str, ...] = (
    "candidate_id",
    "tenant_id",
    "caliber_ref",
    "group_ref",
    "feature_ref",
    "coefficient_type",
    "detrend_method",
    "lag_k",
    "n_comparisons",
    "alpha_family",
    "ci_lower",
    "actual_basis",
    "evidence_grade",
    "verdict",
    "shift_check",
    "group_consistency",
    "as_of",
    "known_at",
    "occurred_at",
    "business_known_at",
    "business_known_approval_ref",
)


@dataclass(frozen=True)
class ImpactCandidate:
    """影响面候选表对象；``feature_ref`` 恒空，``verdict`` 仅两态。"""

    candidate_id: str
    tenant_id: str
    caliber_ref: str
    group_ref: str
    feature_ref: str | None
    coefficient_type: str
    detrend_method: str
    lag_k: int
    n_comparisons: int
    alpha_family: float
    ci_lower: float | None
    actual_basis: str
    evidence_grade: str
    verdict: str
    shift_check: dict[str, object] | None
    group_consistency: float | None
    as_of: datetime
    known_at: datetime
    occurred_at: datetime
    business_known_at: datetime | None = None
    business_known_approval_ref: str | None = None
    factor_ref: str = ""
    target_ref: str = ""
    detrend_trace: dict[str, object] = field(default_factory=dict)
    alpha_trace: dict[str, object] = field(default_factory=dict)
    shift_trace: dict[str, object] = field(default_factory=dict)
    group_trace: dict[str, object] = field(default_factory=dict)
    stop_reason_code: str | None = None

    def as_row(self) -> dict[str, object]:
        """逐列映射到 ``pipeline_impact_candidate``（无 feature_id）。"""
        return {
            "candidate_id": self.candidate_id,
            "tenant_id": self.tenant_id,
            "caliber_ref": self.caliber_ref,
            "group_ref": self.group_ref,
            "feature_ref": self.feature_ref,
            "coefficient_type": self.coefficient_type,
            "detrend_method": self.detrend_method,
            "lag_k": self.lag_k,
            "n_comparisons": self.n_comparisons,
            "alpha_family": self.alpha_family,
            "ci_lower": self.ci_lower,
            "actual_basis": self.actual_basis,
            "evidence_grade": self.evidence_grade,
            "verdict": self.verdict,
            "shift_check": self.shift_check,
            "group_consistency": self.group_consistency,
            "as_of": self.as_of,
            "known_at": self.known_at,
            "occurred_at": self.occurred_at,
            "business_known_at": self.business_known_at,
            "business_known_approval_ref": self.business_known_approval_ref,
        }

    def as_dict(self) -> dict[str, object]:
        """候选全文：表字段 + 四层防线留痕 + 引用，供 API 与验收取证。"""
        return {
            **self.as_row(),
            "factor_ref": self.factor_ref,
            "target_ref": self.target_ref,
            "detrend_trace": self.detrend_trace,
            "alpha_trace": self.alpha_trace,
            "shift_trace": self.shift_trace,
            "group_trace": self.group_trace,
            "stop_reason_code": self.stop_reason_code,
        }


@dataclass(frozen=True)
class ImpactInput:
    """一对候选（因子序列 / 目标序列）的四层分析输入。"""

    tenant_id: str
    caliber_ref: str
    group_ref: str
    factor_ref: str
    factor_values: Sequence[float]
    target_ref: str
    target_values: Sequence[float]
    profile: SparseProfile
    as_of: datetime
    known_at: datetime
    occurred_at: datetime
    event_windows: Sequence[tuple[int, int]] = ()
    seasonal_period: int = 52
    n_pairs: int = 1
    lag_orders: int = DEFAULT_LAG_ORDERS
    horizons: int = len(DEFAULT_HORIZONS)
    group_lag_by_series: Mapping[str, int | None] = field(default_factory=dict)
    member_profiles: Mapping[str, Mapping[str, float]] | None = None
    baseline: GroupProfileBaseline | None = None
    actual_basis: str = "严格"
    caliber_sign_flip: bool = False
    confirmation_ref: str | None = None
    experiment_id: str | None = None
    control_sample_n: int | None = None
    time_window: str | None = None


def assert_no_causal_language(*texts: str | None) -> None:
    """因果词正则拦截：出现「导致 / 造成」即拒绝写入。"""
    for text in texts:
        if text is not None and CAUSAL_PATTERN.search(text):
            raise PipelineError(
                PIPE_GATE_NOT_PASSED,
                "候选文本含因果词，拒绝写入：相关性措辞禁「导致 / 造成」",
            )


def _assert_time_window(inp: ImpactInput) -> None:
    """三时间字段守卫：aware + known_at/occurred_at 不得晚于 as_of。"""
    require_aware(inp.as_of, field="as_of")
    require_aware(inp.known_at, field="known_at")
    require_aware(inp.occurred_at, field="occurred_at")
    if inp.known_at > inp.as_of or inp.occurred_at > inp.as_of:
        raise PipelineError(
            PIPE_KNOWN_AT_ASSERT,
            "known_at / occurred_at 越过 as_of，整批拒绝，不写部分结果",
        )


def evaluate_candidate(inp: ImpactInput, *, lag_k: int) -> ImpactCandidate:
    """对单 (因子, 目标, lag_k) 跑四层串联，产出一条候选（正向或证据不足）。"""
    assert_no_causal_language(
        inp.factor_ref, inp.target_ref, inp.group_ref, inp.caliber_ref, inp.actual_basis
    )
    _assert_time_window(inp)
    if inp.actual_basis not in VALID_ACTUAL_BASES:
        raise PipelineError(PIPE_GATE_NOT_PASSED, f"actual_basis 非法：{inp.actual_basis!r}")

    detrend = decompose_and_correlate(
        inp.factor_values,
        inp.target_values,
        lag_k=lag_k,
        profile=inp.profile,
        event_windows=inp.event_windows,
        seasonal_period=inp.seasonal_period,
        caliber_sign_flip=inp.caliber_sign_flip,
    )
    p_value = (
        p_value_for(detrend.coefficient, detrend.n_eff)
        if detrend.coefficient is not None
        else None
    )
    alpha = apply_alpha_correction(
        n_pairs=inp.n_pairs,
        p_value=p_value,
        lag_orders=inp.lag_orders,
        horizons=inp.horizons,
        sample_n=detrend.n,
    )
    shift = check_shift(
        inp.factor_values,
        inp.target_values,
        main=detrend,
        profile=inp.profile,
        event_windows=inp.event_windows,
        seasonal_period=inp.seasonal_period,
    )

    detected_lags: Mapping[str, int | None] = inp.group_lag_by_series or {
        inp.factor_ref: lag_k if detrend.passed else None
    }
    consistency = check_group_consistency(
        detected_lags,
        group_ref=inp.group_ref,
        expected_lag_k=lag_k,
        member_profiles=inp.member_profiles,
        baseline=inp.baseline,
        confirmation_ref=inp.confirmation_ref,
        experiment_id=inp.experiment_id,
        control_sample_n=inp.control_sample_n,
        time_window=inp.time_window,
    )

    layer_results: tuple[tuple[str, bool], ...] = (
        ("分解去趋势", detrend.passed),
        ("α_family校正", alpha.passed),
        ("±2周平移", shift.passed),
        ("群内一致性", consistency.passed),
    )
    all_passed = all(passed for _name, passed in layer_results)
    reverse_lag = lag_k < 0
    verdict = (
        VERDICT_PENDING if all_passed and not reverse_lag else VERDICT_INSUFFICIENT
    )
    if reverse_lag:
        stop_reason = "反向滞后标共同驱动，不产出因子"
    elif not all_passed:
        failed = [name for name, passed in layer_results if not passed]
        stop_reason = "、".join(failed) + "未通过，判证据不足"
    else:
        stop_reason = None

    candidate_id = deterministic_ref(
        "evidence",
        inp.tenant_id,
        inp.caliber_ref,
        inp.group_ref,
        inp.factor_ref,
        inp.target_ref,
        str(lag_k),
    )
    return ImpactCandidate(
        candidate_id=candidate_id,
        tenant_id=inp.tenant_id,
        caliber_ref=inp.caliber_ref,
        group_ref=inp.group_ref,
        feature_ref=None,
        coefficient_type=detrend.coefficient_type,
        detrend_method=detrend.detrend_method,
        lag_k=lag_k,
        n_comparisons=alpha.n_comparisons,
        alpha_family=alpha.alpha_family,
        ci_lower=detrend.ci_lower,
        actual_basis=inp.actual_basis,
        evidence_grade=consistency.evidence_grade,
        verdict=verdict,
        shift_check=shift.as_dict(),
        group_consistency=consistency.consistency_ratio,
        as_of=inp.as_of,
        known_at=inp.known_at,
        occurred_at=inp.occurred_at,
        factor_ref=inp.factor_ref,
        target_ref=inp.target_ref,
        detrend_trace=detrend.as_dict(),
        alpha_trace=alpha.as_dict(),
        shift_trace=shift.as_dict(),
        group_trace=consistency.as_dict(),
        stop_reason_code=stop_reason,
    )


def scan_impact(
    inp: ImpactInput, *, scan_lags: Sequence[int] = SCAN_LAGS
) -> tuple[ImpactCandidate, ...]:
    """扫描窗 ``k ∈ [-4,+4]``：只采信正向领先，反向滞后同等强度标共同驱动。"""
    return tuple(evaluate_candidate(inp, lag_k=lag_k) for lag_k in scan_lags)


def positive_candidates(
    candidates: Sequence[ImpactCandidate],
) -> tuple[ImpactCandidate, ...]:
    """正向候选 = ``verdict=待验证``；其余一律不进下游。"""
    return tuple(item for item in candidates if item.verdict == VERDICT_PENDING)


# 候选只读查询内存索引（与 T02 probe_service 的 store 风格一致；真库落行由主理人收口）。
_CANDIDATE_STORE: dict[tuple[str, str, str], tuple[ImpactCandidate, ...]] = {}


def store_candidates(candidates: Sequence[ImpactCandidate]) -> None:
    """按 (tenant, caliber, group) 幂等登记候选；同一 candidate_id 不重复追加。"""
    for candidate in candidates:
        key = (candidate.tenant_id, candidate.caliber_ref, candidate.group_ref)
        existing = _CANDIDATE_STORE.get(key, ())
        if any(item.candidate_id == candidate.candidate_id for item in existing):
            continue
        _CANDIDATE_STORE[key] = (*existing, candidate)


def get_candidates(
    tenant_id: str,
    *,
    caliber_ref: str,
    group_ref: str | None = None,
    as_of: datetime | None = None,
) -> tuple[ImpactCandidate, ...]:
    """候选查询：``as_of`` 必填由 API 层守卫；本函数只按 as_of 过滤，不造结论。"""
    found: list[ImpactCandidate] = []
    for (tenant, caliber, group), candidates in _CANDIDATE_STORE.items():
        if tenant != tenant_id or caliber != caliber_ref:
            continue
        if group_ref is not None and group != group_ref:
            continue
        for candidate in candidates:
            if as_of is not None and candidate.as_of > as_of:
                continue
            found.append(candidate)
    return tuple(found)


def clear_candidates() -> None:
    """测试隔离用：清空候选索引；生产代码不调用。"""
    _CANDIDATE_STORE.clear()


__all__ = [
    "VERDICT_PENDING",
    "VERDICT_INSUFFICIENT",
    "SCAN_LAGS",
    "CANDIDATE_TABLE_COLUMNS",
    "ImpactCandidate",
    "ImpactInput",
    "assert_no_causal_language",
    "evaluate_candidate",
    "scan_impact",
    "positive_candidates",
    "store_candidates",
    "get_candidates",
    "clear_candidates",
]
