"""F-T01 备货建议纯算法（施工图纸-终版.md §16.6 / 实施方案 F-T01）。

公式（目标态，逐字实现）：
- 安全库存 = z(service_level_target) × σ(需求) × √lead_time_days
- 再订货点 = 预测需求(lead_time 窗口) + 安全库存
- 建议备货区间 = [再订货点 − 在手, 再订货点 + 安全库存 × 0.5]

z 值由标准正态分位数按服务水平实时求得（Acklam 有理逼近 + Halley 精修，
精度约 1e-9），不按服务水平写死常量。本模块为纯函数，无 I/O、无副作用。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

# Acklam 标准正态分位数逼近系数（含尾部两段与中心段）。
_A_COEFFS = (
    -39.6968302866538, 220.946098424521, -275.928510446969,
    138.357751867269, -30.6647980661472, 2.50662827745924,
)
_B_COEFFS = (
    -54.4760987982241, 161.585836858041, -155.698979859887,
    66.8013118877197, -13.2806815528857,
)
_C_COEFFS = (
    -0.00778489400243029, -0.322396458041136, -2.40075827716184,
    -2.54973253934373, 4.37466414146497, 2.93816398269878,
)
_D_COEFFS = (0.007784695709041462, 0.32246712907004, 2.445134137143, 3.75440866190742)
_P_LOW = 0.02425
_SQRT_2PI = math.sqrt(2.0 * math.pi)


@dataclass(frozen=True)
class AdviceComputation:
    """一次备货建议的完整计算轨迹，便于审计与证据链回放。"""

    z: float
    safety_stock_qty: float
    reorder_point_qty: float
    suggested_qty_low: float
    suggested_qty_high: float


def normal_quantile(p: float) -> float:
    """标准正态分位数 Φ⁻¹(p)；p 必须严格落在 (0, 1)。"""
    if not math.isfinite(p) or not 0.0 < p < 1.0:
        raise ValueError("服务水平必须严格落在 (0, 1)")

    if p < _P_LOW:
        q = math.sqrt(-2.0 * math.log(p))
        x = (
            (((((_C_COEFFS[0] * q + _C_COEFFS[1]) * q + _C_COEFFS[2]) * q + _C_COEFFS[3])
               * q + _C_COEFFS[4]) * q + _C_COEFFS[5])
            / (
                (((_D_COEFFS[0] * q + _D_COEFFS[1]) * q + _D_COEFFS[2]) * q + _D_COEFFS[3])
                * q + 1.0
            )
        )
    elif p <= 1.0 - _P_LOW:
        q = p - 0.5
        r = q * q
        numerator = (
            (((((_A_COEFFS[0] * r + _A_COEFFS[1]) * r + _A_COEFFS[2]) * r + _A_COEFFS[3])
               * r + _A_COEFFS[4]) * r + _A_COEFFS[5]) * q
        )
        denominator = (
            ((((_B_COEFFS[0] * r + _B_COEFFS[1]) * r + _B_COEFFS[2]) * r + _B_COEFFS[3])
               * r + _B_COEFFS[4]) * r + 1.0
        )
        x = numerator / denominator
    else:
        q = math.sqrt(-2.0 * math.log(1.0 - p))
        x = -(
            (((((_C_COEFFS[0] * q + _C_COEFFS[1]) * q + _C_COEFFS[2]) * q + _C_COEFFS[3])
               * q + _C_COEFFS[4]) * q + _C_COEFFS[5])
            / (
                (((_D_COEFFS[0] * q + _D_COEFFS[1]) * q + _D_COEFFS[2]) * q + _D_COEFFS[3])
                * q + 1.0
            )
        )

    # Halley 精修：e = Φ(x) − p，进一步把逼近误差压到浮点精度附近。
    error = 0.5 * math.erfc(-x / math.sqrt(2.0)) - p
    step = error * _SQRT_2PI * math.exp(x * x / 2.0)
    return x - step / (1.0 + x * step / 2.0)


def compute_safety_stock(
    service_level_target: float,
    demand_std_daily: float,
    lead_time_days: int,
) -> float:
    """安全库存 = z × σ(日需求) × √提前期。"""
    if demand_std_daily < 0.0 or not math.isfinite(demand_std_daily):
        raise ValueError("需求标准差必须为非负有限数")
    if lead_time_days < 0:
        raise ValueError("提前期不得为负")
    return normal_quantile(service_level_target) * demand_std_daily * math.sqrt(lead_time_days)


def compute_reorder_point(forecast_demand_lead_window: float, safety_stock_qty: float) -> float:
    """再订货点 = 提前期窗口内预测需求 + 安全库存。"""
    if forecast_demand_lead_window < 0.0 or not math.isfinite(forecast_demand_lead_window):
        raise ValueError("提前期窗口预测需求必须为非负有限数")
    return forecast_demand_lead_window + safety_stock_qty


def compute_advice_interval(
    reorder_point_qty: float,
    on_hand_qty: float,
    safety_stock_qty: float,
) -> tuple[float, float]:
    """建议区间 = [再订货点 − 在手, 再订货点 + 安全库存×0.5]。

    下界为负表示当前库存已覆盖再订货点（无需补货），按公式原样返回，不擅自钳零。
    """
    if on_hand_qty < 0.0 or not math.isfinite(on_hand_qty):
        raise ValueError("在手库存必须为非负有限数")
    low = reorder_point_qty - on_hand_qty
    high = reorder_point_qty + safety_stock_qty * 0.5
    return low, high


def compute_advice(
    *,
    service_level_target: float,
    demand_std_daily: float,
    lead_time_days: int,
    forecast_demand_lead_window: float,
    on_hand_qty: float,
) -> AdviceComputation:
    """编排四步计算，返回建议区间与完整中间量（全部由算法产生）。"""
    z = normal_quantile(service_level_target)
    safety_stock = compute_safety_stock(service_level_target, demand_std_daily, lead_time_days)
    reorder_point = compute_reorder_point(forecast_demand_lead_window, safety_stock)
    low, high = compute_advice_interval(reorder_point, on_hand_qty, safety_stock)
    return AdviceComputation(
        z=z,
        safety_stock_qty=safety_stock,
        reorder_point_qty=reorder_point,
        suggested_qty_low=low,
        suggested_qty_high=high,
    )
