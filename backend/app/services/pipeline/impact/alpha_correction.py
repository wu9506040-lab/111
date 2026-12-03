"""第二层防线：α_family 多重比较校正（复用既有口径，不自造）。

权威源：需求评估-8步流水线-技术视角.md §2.1.3 / §2.2.2、
8步流水线-设计.md §1.3 / §1.4、SDD规格-8步流水线.md A10。

复用口径：``backend/app/services/backtest_service.py:200`` 已实现
``alpha_family = 0.05 / n_comparisons``，且 ``n_comparisons <= 0`` 时以
``ProtocolError("FORBIDDEN", ...)`` 拒绝；样本门槛复用
``backend/app/core/guards/promote.py`` 的 ``MIN_SAMPLE_N = 400``。
本模块只做「真实比较数」的登记与调用既有公式，不新造校正公式。

``n_comparisons = 真实配对数 × 滞后阶数 × 期限数``（不是粗略的群数）：
群内 K=G(G−1)/2 对，每对扫描 k∈[−4,+4] 共 9 阶，每阶覆盖 h∈{1,2,4,8} 周四个期限。
"""

from __future__ import annotations

from dataclasses import dataclass

from backend.app.core.guards.promote import MIN_SAMPLE_N
from backend.app.services.backtest_service import ProtocolError
from backend.app.services.pipeline.shared.state_machine import (
    VERDICT_INSUFFICIENT,
    VERDICT_PASS,
)

FAMILY_ALPHA = 0.05
DEFAULT_LAG_ORDERS = 9  # k ∈ [-4, +4]
DEFAULT_HORIZONS = (1, 2, 4, 8)


@dataclass(frozen=True)
class AlphaCorrection:
    """第二层留痕：比较数分解、α_family、校正后 p 值与三态。"""

    n_pairs: int
    lag_orders: int
    horizons: int
    n_comparisons: int
    alpha_family: float
    p_value: float | None
    verdict: str
    significance_note: str

    @property
    def passed(self) -> bool:
        return self.verdict == VERDICT_PASS

    def as_dict(self) -> dict[str, object]:
        return {
            "n_pairs": self.n_pairs,
            "lag_orders": self.lag_orders,
            "horizons": self.horizons,
            "n_comparisons": self.n_comparisons,
            "alpha_family": self.alpha_family,
            "p_value": self.p_value,
            "verdict": self.verdict,
            "passed": self.passed,
            "significance_note": self.significance_note,
        }


def count_comparisons(
    n_pairs: int,
    *,
    lag_orders: int = DEFAULT_LAG_ORDERS,
    horizons: int = len(DEFAULT_HORIZONS),
) -> int:
    """真实比较数 = 配对数 × 滞后阶 × 期限数；任一项非正即拒绝。"""
    if n_pairs <= 0 or lag_orders <= 0 or horizons <= 0:
        raise ProtocolError(
            "FORBIDDEN",
            "n_comparisons 必须记录真实配对×滞后阶×期限数，不得为零或负数",
        )
    return n_pairs * lag_orders * horizons


def correct_alpha(n_comparisons: int) -> float:
    """复用 ``backtest_service.py:200`` 的既有公式与 fail-closed 边界。"""
    if n_comparisons <= 0:
        raise ProtocolError(
            "FORBIDDEN", "n_comparisons 必须记录，α_family = 0.05/n"
        )
    return FAMILY_ALPHA / n_comparisons


def apply_alpha_correction(
    *,
    n_pairs: int,
    p_value: float | None,
    lag_orders: int = DEFAULT_LAG_ORDERS,
    horizons: int = len(DEFAULT_HORIZONS),
    sample_n: int = MIN_SAMPLE_N,
) -> AlphaCorrection:
    """登记真实比较数并判校正后是否仍显著；缺 p 值或样本不足 → 证据不足。"""
    n_comparisons = count_comparisons(
        n_pairs, lag_orders=lag_orders, horizons=horizons
    )
    alpha_family = correct_alpha(n_comparisons)
    if sample_n < MIN_SAMPLE_N or p_value is None:
        return AlphaCorrection(
            n_pairs=n_pairs,
            lag_orders=lag_orders,
            horizons=horizons,
            n_comparisons=n_comparisons,
            alpha_family=alpha_family,
            p_value=p_value,
            verdict=VERDICT_INSUFFICIENT,
            significance_note=(
                f"样本 {sample_n} < {MIN_SAMPLE_N}：不出点估计"
                if p_value is not None
                else "p 值缺失：不出点估计"
            ),
        )
    passed = p_value < alpha_family
    return AlphaCorrection(
        n_pairs=n_pairs,
        lag_orders=lag_orders,
        horizons=horizons,
        n_comparisons=n_comparisons,
        alpha_family=alpha_family,
        p_value=p_value,
        verdict=VERDICT_PASS if passed else VERDICT_INSUFFICIENT,
        significance_note=(
            f"p={p_value:.6g} < α_family={alpha_family:.6g}：校正后仍显著"
            if passed
            else f"p={p_value:.6g} ≥ α_family={alpha_family:.6g}：校正后无显著证据"
        ),
    )


__all__ = [
    "FAMILY_ALPHA",
    "DEFAULT_LAG_ORDERS",
    "DEFAULT_HORIZONS",
    "AlphaCorrection",
    "count_comparisons",
    "correct_alpha",
    "apply_alpha_correction",
]
