"""第三层防线：±2 周窗口平移检验（稳定性闸门）。

权威源：需求评估-8步流水线-技术视角.md §2.1.3「±2 周窗口平移重算，符号一致且
下界仍 > 0」、8步流水线-设计.md §1.3 四层防线留痕、§8.15.3 共同趋势兜底。

口径：保持 ``lag_k`` 不变，把观测窗口整体前移 / 后移 2 周各重算一次残差相关；
真驱动的滞后结构在两个平移窗口里符号一致且 CI 下界仍 > 0，伪相关（由局部窗口
共振或个别事件驱动）平移后符号翻转或 CI 跨 0。事件窗下标随平移同步调整。

样本门槛：``n_eff >= 52`` 且单元 ``n >= 400`` 才出点估计；缺任一 → 证据不足。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from backend.app.services.pipeline.impact.detrend import (
    MIN_EFFECTIVE_N,
    MIN_UNIT_N,
    DetrendResult,
    SparseProfile,
    decompose_and_correlate,
)
from backend.app.services.pipeline.shared.state_machine import (
    VERDICT_INSUFFICIENT,
    VERDICT_PASS,
)

SHIFT_WEEKS = 2


@dataclass(frozen=True)
class ShiftCheckResult:
    """第三层留痕：主窗口 + 两个平移窗口的系数 / CI / 三态。"""

    lag_k: int
    shift_weeks: int
    main_coefficient: float | None
    minus_shift: DetrendResult
    plus_shift: DetrendResult
    n_eff: int
    n: int
    verdict: str
    significance_note: str

    @property
    def passed(self) -> bool:
        return self.verdict == VERDICT_PASS

    def as_dict(self) -> dict[str, object]:
        return {
            "lag_k": self.lag_k,
            "shift_weeks": self.shift_weeks,
            "main_coefficient": self.main_coefficient,
            "minus_shift": self.minus_shift.as_dict(),
            "plus_shift": self.plus_shift.as_dict(),
            "n_eff": self.n_eff,
            "n": self.n,
            "verdict": self.verdict,
            "passed": self.passed,
            "significance_note": self.significance_note,
        }


def _shift_event_windows(
    event_windows: Sequence[tuple[int, int]], *, offset: int, size: int
) -> tuple[tuple[int, int], ...]:
    """窗口平移后同步调整事件窗下标，越界的区间裁剪掉。"""
    shifted: list[tuple[int, int]] = []
    for start, end in event_windows:
        new_start = max(0, start - offset)
        new_end = min(size, end - offset)
        if new_end > new_start:
            shifted.append((new_start, new_end))
    return tuple(shifted)


def check_shift(
    factor: Sequence[float],
    target: Sequence[float],
    *,
    main: DetrendResult,
    profile: SparseProfile,
    event_windows: Sequence[tuple[int, int]] = (),
    seasonal_period: int = 52,
    alpha: float = 0.05,
) -> ShiftCheckResult:
    """对主窗口做 ±2 周平移重算，判符号一致性与 CI 下界。"""
    size = len(factor)
    minus_windows = _shift_event_windows(
        event_windows, offset=SHIFT_WEEKS, size=size
    )
    minus = decompose_and_correlate(
        factor[SHIFT_WEEKS:],
        target[SHIFT_WEEKS:],
        lag_k=main.lag_k,
        profile=profile,
        event_windows=minus_windows,
        seasonal_period=seasonal_period,
        alpha=alpha,
    )
    plus = decompose_and_correlate(
        factor[:-SHIFT_WEEKS],
        target[:-SHIFT_WEEKS],
        lag_k=main.lag_k,
        profile=profile,
        event_windows=event_windows,
        seasonal_period=seasonal_period,
        alpha=alpha,
    )
    n_eff = min(main.n_eff, minus.n_eff, plus.n_eff)
    n = min(main.n, minus.n, plus.n)
    main_coefficient = main.coefficient

    if (
        n < MIN_UNIT_N
        or n_eff < MIN_EFFECTIVE_N
        or main_coefficient is None
        or minus.coefficient is None
        or plus.coefficient is None
    ):
        return ShiftCheckResult(
            lag_k=main.lag_k,
            shift_weeks=SHIFT_WEEKS,
            main_coefficient=main_coefficient,
            minus_shift=minus,
            plus_shift=plus,
            n_eff=n_eff,
            n=n,
            verdict=VERDICT_INSUFFICIENT,
            significance_note=(
                f"样本不足：n={n}（需≥{MIN_UNIT_N}）或 "
                f"n_eff={n_eff}（需≥{MIN_EFFECTIVE_N}），不出点估计"
            ),
        )

    sign = 1.0 if main_coefficient > 0 else -1.0
    same_sign = (
        minus.coefficient * sign > 0.0
        and plus.coefficient * sign > 0.0
    )
    ci_positive = (minus.ci_lower or 0.0) > 0.0 and (plus.ci_lower or 0.0) > 0.0
    passed = same_sign and ci_positive and main.passed
    return ShiftCheckResult(
        lag_k=main.lag_k,
        shift_weeks=SHIFT_WEEKS,
        main_coefficient=main_coefficient,
        minus_shift=minus,
        plus_shift=plus,
        n_eff=n_eff,
        n=n,
        verdict=VERDICT_PASS if passed else VERDICT_INSUFFICIENT,
        significance_note=(
            "±2 周平移符号一致且各 CI 下界 > 0，滞后结构稳定"
            if passed
            else "±2 周平移符号翻转或 CI 跨 0，滞后结构不稳定"
        ),
    )


__all__ = ["SHIFT_WEEKS", "ShiftCheckResult", "check_shift"]
