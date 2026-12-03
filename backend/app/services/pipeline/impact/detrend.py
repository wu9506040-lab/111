"""第一层防线：分解去趋势 / 稀疏选系数（伪相关的第一道闸门）。

权威源：需求评估-8步流水线-技术视角.md §2.1.2–§2.1.3、8步流水线-设计.md §8.15.3
（共同趋势 / 共同季节性 / 促销冲击三类伪相关）。

纯函数，无 IO、无状态。四层防线层的第一层回答：
「去掉共同趋势、共同季节与共同冲击事件窗之后，残差之间是否仍显著相关？」

判定口径：
- 稀疏四项（零值率 / ADI / CV² / 间歇性标记）任一命中 → Spearman，否则 Pearson；
- 先剔事件窗，再线性去趋势，季节性强度命中再按周期去季节；
- 只对残差按滞后 ``lag_k`` 配对算系数；``lag_k > 0`` 表示因子领先目标；
- Fisher z 变换给 95% CI（``alpha`` 可注入校正前口径）；CI 下界 > 0 才 ``通过``；
- ``n_eff = n - |lag_k| >= 52`` 且单元 ``n >= 400`` 才出点估计，否则 ``证据不足``。

三口径（严格 / 还原 / 全量）符号翻转由 ``caliber_sign_flip`` 注入，命中即证据不足，
不给单值；本层不产生任何因果措辞。
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from statistics import NormalDist

from backend.app.services.pipeline.shared.state_machine import (
    VERDICT_INSUFFICIENT,
    VERDICT_PASS,
)

SPEARMAN = "spearman"
PEARSON = "pearson"

# 稀疏判定阈值：ADI≥1.32 取间歇需求常用界；CV²≥0.5、零值率≥0.3 为高稀疏界。
ZERO_RATE_THRESHOLD = 0.30
ADI_THRESHOLD = 1.32
CV2_THRESHOLD = 0.50
SEASONAL_STRENGTH_THRESHOLD = 0.10
MIN_EFFECTIVE_N = 52
MIN_UNIT_N = 400
DEFAULT_SEASONAL_PERIOD = 52

_NORMAL = NormalDist()


@dataclass(frozen=True)
class SparseProfile:
    """稀疏性与规律性画像：四项稀疏 + 两项分解决策。"""

    zero_rate: float = 0.0
    adi: float = 0.0
    cv2: float = 0.0
    intermittency_flag: bool = False
    seasonality_strength: float = 0.0
    trend_strength: float = 0.0

    def as_dict(self) -> dict[str, object]:
        return {
            "zero_rate": self.zero_rate,
            "adi": self.adi,
            "cv2": self.cv2,
            "intermittency_flag": self.intermittency_flag,
            "seasonality_strength": self.seasonality_strength,
            "trend_strength": self.trend_strength,
        }


@dataclass(frozen=True)
class DetrendResult:
    """第一层留痕：系数类型 / 分解方式 / 理由 / 残差相关 / CI / 三态。"""

    coefficient_type: str
    detrend_method: str
    method_reason: str
    lag_k: int
    n: int
    n_eff: int
    coefficient: float | None
    ci: tuple[float, float] | None
    verdict: str
    significance_note: str
    resonance_ratio: float

    @property
    def passed(self) -> bool:
        return self.verdict == VERDICT_PASS

    @property
    def ci_lower(self) -> float | None:
        return self.ci[0] if self.ci is not None else None

    def as_dict(self) -> dict[str, object]:
        return {
            "coefficient_type": self.coefficient_type,
            "detrend_method": self.detrend_method,
            "method_reason": self.method_reason,
            "lag_k": self.lag_k,
            "n": self.n,
            "n_eff": self.n_eff,
            "coefficient": self.coefficient,
            "ci": list(self.ci) if self.ci is not None else None,
            "verdict": self.verdict,
            "passed": self.passed,
            "significance_note": self.significance_note,
            "resonance_ratio": self.resonance_ratio,
        }


def select_coefficient(profile: SparseProfile) -> tuple[str, str]:
    """按稀疏四项选系数，返回 ``(系数类型, 方法选择理由)``。"""
    hits: list[str] = []
    if profile.intermittency_flag:
        hits.append("间歇性标记")
    if profile.zero_rate >= ZERO_RATE_THRESHOLD:
        hits.append(f"零值率≥{ZERO_RATE_THRESHOLD}")
    if profile.adi >= ADI_THRESHOLD:
        hits.append(f"ADI≥{ADI_THRESHOLD}")
    if profile.cv2 >= CV2_THRESHOLD:
        hits.append(f"CV²≥{CV2_THRESHOLD}")
    if hits:
        return SPEARMAN, "命中稀疏四项（" + "、".join(hits) + "）→ 用 Spearman 秩相关"
    return PEARSON, "稀疏四项均未命中 → 用 Pearson 积差相关"


def _ranks(values: Sequence[float]) -> tuple[float, ...]:
    """平均秩：并列值取秩均值，Spearman 在大量零值上不失真。"""
    order = sorted(range(len(values)), key=lambda i: values[i])
    result = [0.0] * len(values)
    start = 0
    while start < len(order):
        end = start + 1
        while end < len(order) and values[order[end]] == values[order[start]]:
            end += 1
        average_rank = (start + end - 1) / 2 + 1
        for position in range(start, end):
            result[order[position]] = average_rank
        start = end
    return tuple(result)


def _pearson(x: Sequence[float], y: Sequence[float]) -> float | None:
    """Pearson 积差相关；任一方方差为 0 返回 None（不出点估计）。"""
    n = len(x)
    if n < 2 or n != len(y):
        return None
    mean_x = sum(x) / n
    mean_y = sum(y) / n
    dx = [value - mean_x for value in x]
    dy = [value - mean_y for value in y]
    numerator = sum(a * b for a, b in zip(dx, dy, strict=True))
    den_x = math.sqrt(sum(value * value for value in dx))
    den_y = math.sqrt(sum(value * value for value in dy))
    if den_x == 0.0 or den_y == 0.0:
        return None
    return max(-1.0, min(1.0, numerator / (den_x * den_y)))


def _correlation(x: Sequence[float], y: Sequence[float], method: str) -> float | None:
    if method == SPEARMAN:
        return _pearson(_ranks(x), _ranks(y))
    return _pearson(x, y)


def _fisher_ci(
    coefficient: float, n_eff: int, alpha: float
) -> tuple[tuple[float, float], float]:
    """Fisher z 变换的 ``(1-alpha)`` CI 与双尾 p 值；n_eff≤3 不出点估计。"""
    if n_eff <= 3:
        raise ValueError("n_eff 过小，Fisher z 不可计算")
    bounded = max(-0.999999, min(0.999999, coefficient))
    z = math.atanh(bounded)
    standard_error = 1.0 / math.sqrt(n_eff - 3)
    critical = _NORMAL.inv_cdf(1.0 - alpha / 2.0)
    ci = (
        math.tanh(z - critical * standard_error),
        math.tanh(z + critical * standard_error),
    )
    p_value = 2.0 * (1.0 - _NORMAL.cdf(abs(z) * math.sqrt(n_eff - 3)))
    return ci, p_value


def _filter_events(
    series: Sequence[float], event_windows: Sequence[tuple[int, int]]
) -> tuple[tuple[float, ...], tuple[int, ...]]:
    """剔除共同冲击事件窗（半开区间 [start, end)），保留原始下标供季节相位对齐。"""
    excluded: set[int] = set()
    for start, end in event_windows:
        excluded.update(range(start, end))
    values = tuple(value for i, value in enumerate(series) if i not in excluded)
    indices = tuple(i for i in range(len(series)) if i not in excluded)
    return values, indices


def _linear_detrend(series: Sequence[float]) -> tuple[float, ...]:
    """最小二乘线性趋势剔除：残差不再含单调共同趋势。"""
    n = len(series)
    if n < 2:
        return tuple(series)
    mean_t = (n - 1) / 2.0
    mean_y = sum(series) / n
    denominator = sum((t - mean_t) ** 2 for t in range(n))
    if denominator == 0.0:
        return tuple(series)
    slope = sum(
        (t - mean_t) * (value - mean_y) for t, value in enumerate(series)
    ) / denominator
    return tuple(
        value - (mean_y + slope * (t - mean_t)) for t, value in enumerate(series)
    )


def _seasonal_detrend(
    series: Sequence[float], indices: Sequence[int], period: int
) -> tuple[float, ...]:
    """按日历相位去季节：同一周相位的均值从各自序列中减去。"""
    buckets: dict[int, list[float]] = defaultdict(list)
    for index, value in zip(indices, series, strict=True):
        buckets[index % period].append(value)
    means = {phase: sum(values) / len(values) for phase, values in buckets.items()}
    return tuple(
        value - means[index % period]
        for index, value in zip(indices, series, strict=True)
    )


def _pair_by_lag(
    factor: Sequence[float],
    factor_indices: Sequence[int],
    target: Sequence[float],
    target_indices: Sequence[int],
    lag_k: int,
) -> tuple[tuple[float, ...], tuple[float, ...], int]:
    """按滞后配对：lag_k>0 取 factor[t] 与 target[t+lag_k]；n_eff 为配对数。"""
    target_by_index = dict(zip(target_indices, target, strict=True))
    x_values: list[float] = []
    y_values: list[float] = []
    for index, value in zip(factor_indices, factor, strict=True):
        partner = target_by_index.get(index + lag_k)
        if partner is not None:
            x_values.append(value)
            y_values.append(partner)
    return tuple(x_values), tuple(y_values), len(x_values)


def decompose_and_correlate(
    factor: Sequence[float],
    target: Sequence[float],
    *,
    lag_k: int,
    profile: SparseProfile,
    event_windows: Sequence[tuple[int, int]] = (),
    seasonal_period: int = DEFAULT_SEASONAL_PERIOD,
    alpha: float = 0.05,
    caliber_sign_flip: bool = False,
) -> DetrendResult:
    """分解去趋势后按 ``lag_k`` 算残差相关，输出第一层三态与完整留痕。

    ``caliber_sign_flip`` 为三口径符号翻转标志；命中时即便相关显著也判证据不足，
    不给单值。``event_windows`` 用于剔除共同促销 / 缺货 / 换包装等冲击窗口。
    """
    if seasonal_period <= 0:
        raise ValueError("seasonal_period 必须为正整数")
    coefficient_type, method_reason = select_coefficient(profile)
    factor_values, factor_indices = _filter_events(factor, event_windows)
    target_values, target_indices = _filter_events(target, event_windows)
    factor_residual = _linear_detrend(factor_values)
    target_residual = _linear_detrend(target_values)

    steps = ["线性去趋势"]
    if (
        profile.seasonality_strength >= SEASONAL_STRENGTH_THRESHOLD
        or profile.trend_strength >= SEASONAL_STRENGTH_THRESHOLD
    ):
        factor_residual = _seasonal_detrend(
            factor_residual, factor_indices, seasonal_period
        )
        target_residual = _seasonal_detrend(
            target_residual, target_indices, seasonal_period
        )
        steps.append("按周期去季节")
    detrend_method = "+".join(steps)
    if event_windows:
        detrend_method = f"剔除事件窗({len(event_windows)})+" + detrend_method

    n = len(factor_values)
    x_values, y_values, n_eff = _pair_by_lag(
        factor_residual, factor_indices, target_residual, target_indices, lag_k
    )
    resonance_ratio = (
        sum(1 for start, end in event_windows if end > start) / len(event_windows)
        if event_windows
        else 0.0
    )

    insufficient = (
        n < MIN_UNIT_N
        or n_eff < MIN_EFFECTIVE_N
        or caliber_sign_flip
    )
    if insufficient:
        reason = (
            "三口径符号翻转，不给单值"
            if caliber_sign_flip
            else f"样本不足：n={n}（需≥{MIN_UNIT_N}）或 n_eff={n_eff}（需≥{MIN_EFFECTIVE_N}）"
        )
        return DetrendResult(
            coefficient_type=coefficient_type,
            detrend_method=detrend_method,
            method_reason=method_reason,
            lag_k=lag_k,
            n=n,
            n_eff=n_eff,
            coefficient=None,
            ci=None,
            verdict=VERDICT_INSUFFICIENT,
            significance_note=reason,
            resonance_ratio=resonance_ratio,
        )

    coefficient = _correlation(x_values, y_values, coefficient_type)
    if coefficient is None:
        return DetrendResult(
            coefficient_type=coefficient_type,
            detrend_method=detrend_method,
            method_reason=method_reason,
            lag_k=lag_k,
            n=n,
            n_eff=n_eff,
            coefficient=None,
            ci=None,
            verdict=VERDICT_INSUFFICIENT,
            significance_note="残差方差为 0，不出点估计",
            resonance_ratio=resonance_ratio,
        )

    ci, _p_value = _fisher_ci(coefficient, n_eff, alpha)
    passed = ci[0] > 0.0
    return DetrendResult(
        coefficient_type=coefficient_type,
        detrend_method=detrend_method,
        method_reason=method_reason,
        lag_k=lag_k,
        n=n,
        n_eff=n_eff,
        coefficient=coefficient,
        ci=ci,
        verdict=VERDICT_PASS if passed else VERDICT_INSUFFICIENT,
        significance_note=(
            "去趋势后残差 95% CI 下界 > 0，相关仍显著"
            if passed
            else "去趋势后 CI 下界 ≤ 0：无显著证据，伪相关嫌疑"
        ),
        resonance_ratio=resonance_ratio,
    )


def p_value_for(coefficient: float, n_eff: int) -> float:
    """双尾 p 值，供第二层 α_family 校正复用同一 Fisher z 口径。"""
    if n_eff <= 3:
        return 1.0
    return _fisher_ci(coefficient, n_eff, 0.05)[1]


def raw_correlation(
    factor: Sequence[float], target: Sequence[float], *, method: str = PEARSON
) -> float | None:
    """原始值相关（未经去趋势）：仅用于测试对照与伪相关注入取证，不进候选。"""
    return _correlation(factor, target, method)


__all__ = [
    "SPEARMAN",
    "PEARSON",
    "MIN_EFFECTIVE_N",
    "MIN_UNIT_N",
    "SparseProfile",
    "DetrendResult",
    "select_coefficient",
    "decompose_and_correlate",
    "p_value_for",
    "raw_correlation",
]
