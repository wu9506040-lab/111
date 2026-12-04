"""F-T05 What-if 场景纯算法（实施方案 §F-T05 / 施工图纸-终版.md §16.2.5 / §16.4.3）。

边界：本模块只有纯函数，无 I/O、无副作用、不写库、不产生任何金额类字段。
曲线数值位一律来自外部真实算法（ForecastOrchestrator）的基线点；本模块只做
「假设如何作用在基线上」的确定性变换，且把所用规则逐字写进 note。

三条场景规则的原理：
- 促销：不在此处算 lift。把折扣与促销标记构造为 future_exogenous 计划，交给
  ForecastOrchestrator / LightGBM 真实重算；方向由两条真实曲线的总量比较得出。
- 延迟：到货延迟 N 天 → 有效满足曲线按确定性规则平移：h<=N 的期限无到货满足量，
  h>N 取基线第 h-N 期的点。有限窗口内早期 N 期无到货满足量，有效满足总量下降，
  方向按真实曲线比较得出。
- 天气：降温幅度 → 需求敏感系数 multiplier = 1 + k·ΔT（k 固定为 0.02，上限 0.5），
  逐期乘在基线上。这是确定性业务规则，不从结果反推、不冒充因果结论。

区间原理：只有调用方给出实证分布（历史 lift 比率样本）且关键参数非人工假设时，
才取分布的 P25/P75 作为相对影响区间；样本数 < 4 或分布缺失 → 「不可计算」，不造数。
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from statistics import quantiles
from typing import Literal, TypeAlias

ScenarioType: TypeAlias = Literal["促销", "延迟", "天气"]
Direction: TypeAlias = Literal["上升", "下降", "持平", "不可判定"]
RangeBasis: TypeAlias = Literal["实证分布", "不可计算"]

SCENARIO_TYPES: tuple[ScenarioType, ...] = ("促销", "延迟", "天气")
DIRECTIONS: tuple[Direction, ...] = ("上升", "下降", "持平", "不可判定")
WEATHER_SENSITIVITY = 0.02
MAX_WEATHER_MULTIPLIER = 0.5
MIN_DISTRIBUTION_SAMPLES = 4
_DIRECTION_TOLERANCE = 1e-9

# 无参数场景只能给业务语义定性方向，不给曲线数值位。
SEMANTIC_DIRECTION: dict[ScenarioType, Direction] = {
    "促销": "上升",
    "延迟": "持平",
    "天气": "不可判定",
}


@dataclass(frozen=True)
class CurvePoint:
    """一条曲线上的单点；point=None 表示该期限没有数字位，不补数。"""

    horizon: int
    point: float | None
    label: str = ""


@dataclass(frozen=True)
class ScenarioAssumption:
    """一次场景假设：params 只放数值参数，实证分布单独传入。"""

    scenario_type: ScenarioType
    params: Mapping[str, float]
    distribution: tuple[float, ...] = ()

    @property
    def has_numeric_params(self) -> bool:
        """是否存在能驱动确定性规则或外生计划的数值参数。"""
        if self.scenario_type == "促销":
            return "discount" in self.params
        if self.scenario_type == "延迟":
            return "delay_days" in self.params
        return "temp_drop_c" in self.params


@dataclass(frozen=True)
class WhatIfComputation:
    """一次场景计算的全部产物；无金额字段、无排名字段。"""

    baseline_curve: tuple[CurvePoint, ...]
    scenario_curve: tuple[CurvePoint, ...] | None
    impact_direction: Direction
    impact_range_low: float | None
    impact_range_high: float | None
    range_basis: RangeBasis
    mechanism: str
    note: str


def validate_params(scenario_type: ScenarioType, params: Mapping[str, float]) -> None:
    """数值参数非法直接拒绝，不悄悄回退成另一套假设。"""
    if scenario_type == "促销":
        discount = params.get("discount")
        if discount is not None and not 0.0 < discount < 1.0:
            raise ValueError("促销 discount 必须落在 (0,1)：折扣须低于原价")
    elif scenario_type == "延迟":
        delay = params.get("delay_days")
        if delay is not None and (delay < 1 or delay != int(delay)):
            raise ValueError("延迟 delay_days 必须是 >=1 的整数天")
    elif scenario_type == "天气":
        drop = params.get("temp_drop_c")
        if drop is not None and abs(drop) > 20.0:
            raise ValueError("天气 temp_drop_c 绝对值不得大于 20 摄氏度")


def build_promo_future_exogenous(
    discount: float, periods: int
) -> tuple[Mapping[str, float], ...]:
    """把促销折扣写成 future_exogenous 计划，首期促销、其余期恢复原价。

    字段与 ForecastRequest.future_exogenous / LightGBM 的 exo_ 特征逐字对齐，
    真实影响由模型消费该计划后产生，不在本函数里预设 lift。
    """
    if not 0.0 < discount < 1.0:
        raise ValueError("discount 必须落在 (0,1)")
    if periods < 1:
        raise ValueError("periods 必须 >= 1")
    return (
        {"discount": discount, "is_promo": 1.0},
        *(
            {"discount": 1.0, "is_promo": 0.0}
            for _ in range(periods - 1)
        ),
    )


def direction_from_curves(
    baseline: Sequence[CurvePoint], scenario: Sequence[CurvePoint]
) -> Direction:
    """按两条曲线的总量比较给定性方向；任一侧无数字位则不可判定。"""
    if not baseline or not scenario or len(baseline) != len(scenario):
        return "不可判定"
    pairs = [
        (before.point, after.point)
        for before, after in zip(baseline, scenario, strict=True)
    ]
    valid: list[tuple[float, float]] = []
    for before, after in pairs:
        if before is None or after is None or not math.isfinite(before) or not math.isfinite(after):
            return "不可判定"
        valid.append((float(before), float(after)))
    before_total = sum(before for before, _ in valid)
    after_total = sum(after for _, after in valid)
    delta = after_total - before_total
    if delta > _DIRECTION_TOLERANCE:
        return "上升"
    if delta < -_DIRECTION_TOLERANCE:
        return "下降"
    return "持平"


def apply_delay_rule(
    baseline: Sequence[CurvePoint], delay_days: int
) -> tuple[CurvePoint, ...]:
    """确定性平移：h<=N 无到货满足量；h>N 取基线 h-N 期点。"""
    if delay_days < 1:
        raise ValueError("delay_days 必须 >=1")
    base_by_h = {point.horizon: point.point for point in baseline}
    result: list[CurvePoint] = []
    for point in baseline:
        if point.horizon <= delay_days:
            result.append(CurvePoint(point.horizon, 0.0, "假设"))
        else:
            source = base_by_h.get(point.horizon - delay_days)
            result.append(CurvePoint(point.horizon, source, "假设"))
    return tuple(result)


def apply_weather_rule(
    baseline: Sequence[CurvePoint], temp_drop_c: float
) -> tuple[CurvePoint, ...]:
    """确定性需求温度规则：multiplier = 1 + 0.02·ΔT（|系数| <= 0.5）。"""
    if abs(temp_drop_c) > 20.0:
        raise ValueError("temp_drop_c 绝对值不得大于 20")
    factor = 1.0 + max(
        -MAX_WEATHER_MULTIPLIER, min(MAX_WEATHER_MULTIPLIER, WEATHER_SENSITIVITY * temp_drop_c)
    )
    return tuple(
        CurvePoint(
            point.horizon,
            None if point.point is None else point.point * factor,
            "假设",
        )
        for point in baseline
    )


def compute_impact_range(
    distribution: Sequence[float],
) -> tuple[float | None, float | None, RangeBasis, str]:
    """有实证分布才给 P25/P75 相对影响区间；样本不足或缺失一律不可计算。"""
    values = tuple(
        float(value)
        for value in distribution
        if value is not None and math.isfinite(float(value)) and float(value) > 0.0
    )
    if len(values) < MIN_DISTRIBUTION_SAMPLES:
        return (
            None,
            None,
            "不可计算",
            f"实证分布样本 n={len(values)} < {MIN_DISTRIBUTION_SAMPLES}：区间不可计算，不给数",
        )
    quartiles = quantiles(values, n=4, method="inclusive")
    low = (quartiles[0] - 1.0) * 100.0
    high = (quartiles[2] - 1.0) * 100.0
    return low, high, "实证分布", ""


def semantic_direction(scenario_type: ScenarioType, hint: str = "") -> Direction:
    """无数值参数时只给业务语义定性方向；非法 hint 一律不可判定。"""
    if hint:
        if hint in DIRECTIONS:
            return hint
        return "不可判定"
    return SEMANTIC_DIRECTION[scenario_type]


__all__ = [
    "DIRECTIONS",
    "MIN_DISTRIBUTION_SAMPLES",
    "SCENARIO_TYPES",
    "WEATHER_SENSITIVITY",
    "CurvePoint",
    "Direction",
    "RangeBasis",
    "ScenarioAssumption",
    "ScenarioType",
    "WhatIfComputation",
    "apply_delay_rule",
    "apply_weather_rule",
    "build_promo_future_exogenous",
    "compute_impact_range",
    "direction_from_curves",
    "semantic_direction",
    "validate_params",
]
