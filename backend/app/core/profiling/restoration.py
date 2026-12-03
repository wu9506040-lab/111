"""F03 缺货需求还原：观测 0 → 敏感性区间（施工图纸 §3.3 第 9 步 / 决策 23）。

真实缺货日的真值天然观测不到，没有 ground truth 就没有误差可言：
本模块只输出 `[interval_low, interval_high]` 敏感性区间与证据等级，
`point_estimate` 仅供内部聚合，前端不渲染、报告不提供"误差 X%"查询。
"""

from __future__ import annotations

from statistics import median

from backend.app.core.profiling.error_codes import (
    ACTUAL_ERROR_INTERVAL_MISSING,
    CleaningError,
)
from backend.app.core.profiling.models import RestoreGrade, RestorationResult

RESTORE_RULE_VERSION = "1.0.0"
# ±15% 为施工图纸 §7.4.3 要求的还原误差标注量级
SENSITIVITY = 0.15
# n < 400 按架构与编码约定 §3.4 降为"人工假设"，不给实证级结论
MIN_SAMPLE_FOR_CATEGORY_DEFAULT = 400


def _median_absolute_deviation(values: list[float], center: float) -> float:
    """MAD 稳健离散度；空序列返回 0。"""
    if not values:
        return 0.0
    return median([abs(value - center) for value in values])


def restore_stockout(
    observed_value: float,
    *,
    estimated_from_id: str,
    peer_values: list[float],
    rule_version: str = RESTORE_RULE_VERSION,
    sensitivity: float = SENSITIVITY,
) -> RestorationResult:
    """由同群组无缺货污染日销售分布，估计缺货日"本该卖多少"的区间。

    Args:
        observed_value: 缺货日观测值（通常为 0，不当作真实需求）。
        estimated_from_id: 被还原的观测行引用，还原层必带。
        peer_values: 同群组、非缺货日的销售序列（真值代理）。
        rule_version: 还原规则版本，冻结后不可改。
        sensitivity: 敏感性系数，默认 ±15%。

    Raises:
        CleaningError: 同群组样本为空或区间非法时拒绝，绝不返回无区间的单点值。
    """
    if not peer_values:
        raise CleaningError(
            ACTUAL_ERROR_INTERVAL_MISSING,
            "缺货还原缺同群组无污染对照序列，拒绝输出无区间的单点值",
        )
    if not 0.0 < sensitivity < 1.0:
        raise CleaningError(
            ACTUAL_ERROR_INTERVAL_MISSING,
            "还原敏感性系数必须在 (0, 1) 内，参数须显式落库不接受隐式默认值",
        )

    center = median(peer_values)
    if center <= 0:
        raise CleaningError(
            ACTUAL_ERROR_INTERVAL_MISSING,
            "同群组对照序列中位数 <= 0，无法构造正的需求区间",
        )
    mad = _median_absolute_deviation(peer_values, center)
    # 用 MAD 做稳健展宽，避免低波动组间区间塌缩为伪精确值
    half_width = max(center * sensitivity, mad * 1.5)
    interval_low = max(center - half_width, center * (1.0 - sensitivity) * 0.5)
    interval_high = center + half_width

    evidence_grade: RestoreGrade = (
        "品类默认" if len(peer_values) >= MIN_SAMPLE_FOR_CATEGORY_DEFAULT else "人工假设"
    )
    note = (
        f"敏感性区间（±{sensitivity:.0%}）：情景假设、不可证伪；"
        "真实缺货日真值天然观测不到，不报单点误差"
    )
    return RestorationResult(
        observed_value=observed_value,
        interval_low=round(interval_low, 6),
        interval_high=round(interval_high, 6),
        point_estimate=round(center, 6),
        rule_version=rule_version,
        evidence_grade=evidence_grade,
        evidence_note=note,
        estimated_from_id=estimated_from_id,
        is_scenario=True,
        sample_size=len(peer_values),
    )
