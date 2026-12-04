"""F-T04 价值看板 Before-After 纯算法（实施方案 §F-T04 / 施工图纸-终版.md §16.2.6 / §16.6）。

口径（Before/After 同批次同口径，只用 known_at <= as_of 的可见记录）：
- 库存周转天数 = 平均在手 / 日均销量。Before 取 CSV 的历史库存水位；After 取 F-T01
  备货建议算法算出的目标水位（再订货点 + 0.5×安全库存），分母两侧共用同一日均销量。
- 现货满足率 = 1 − 缺货天数 / 总天数。Before 取 CSV 的 stockout_days；After 按 F-T01
  建议新增的安全库存占再订货点比例等比缩减缺货天数，只作模拟，不冒充实测。
- 缺货率 = 缺货天数 / 总天数，与满足率同源、互补，不另造一套数。

Before/After 必须成对：缺任一侧则该指标两列同时为空、delta 为空、verdict=证据不足，
调用方据此不渲染该指标；百分比变化在 Before=0 时不可定义，也为 null。

本模块为纯函数：无 I/O、无副作用、不写库、不产生任何金额字段。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from statistics import fmean, stdev
from typing import TypeGuard

from backend.app.services.replenishment.calculator import compute_advice

UNITS_PER_BOX = 6.0
MIN_HISTORY_DAYS = 7
METRIC_TYPES = ("库存周转天数", "现货满足率", "缺货率")
UNITS: dict[str, str] = {
    "库存周转天数": "天",
    "现货满足率": "%",
    "缺货率": "%",
}


@dataclass(frozen=True)
class DailyRecord:
    """一条可见日记录：来自扩展版 CSV，字段缺失由仓储层置 None，绝不补假数。"""

    sku_id: str
    occurred_date: date
    sale_amount: float | None  # 原始单位（件），折箱时除以 UNITS_PER_BOX
    on_hand_qty: float | None  # 箱
    stockout_days: int | None
    lead_time_days: int | None
    service_level_target: float | None
    is_stockout: int
    is_promo: int
    holiday_flag: int

    @property
    def is_pure(self) -> bool:
        """严格口径：无缺货、无促销、非节假日的纯净实测日。"""
        return self.is_stockout == 0 and self.is_promo == 0 and self.holiday_flag == 0


@dataclass(frozen=True)
class MetricPair:
    """单个指标的 Before-After 对照；缺一即两列皆空。"""

    metric_type: str
    unit: str
    before_value: float | None
    after_value: float | None
    delta_value: float | None
    change_pct: float | None
    verdict: str
    reason: str


@dataclass(frozen=True)
class MetricValues:
    """一次聚合得到的三类指标数值（满足率/缺货率以百分数表示）。"""

    turnover_before: float
    turnover_after: float
    fill_before: float
    fill_after: float
    stockout_before: float
    stockout_after: float


def _finite(value: float | int | None) -> TypeGuard[float | int]:
    return value is not None and math.isfinite(float(value))


def make_pair(
    metric_type: str,
    before: float | None,
    after: float | None,
    *,
    reason: str = "",
) -> MetricPair:
    """成对落定：缺任一或非法值 → 两列皆空、delta 空、verdict=证据不足。"""
    unit = UNITS[metric_type]
    if not _finite(before) or not _finite(after):
        return MetricPair(
            metric_type=metric_type,
            unit=unit,
            before_value=None,
            after_value=None,
            delta_value=None,
            change_pct=None,
            verdict="证据不足",
            reason=reason or "Before/After 缺一：不渲染该指标，不造差值",
        )
    before_value = float(before)
    after_value = float(after)
    delta = after_value - before_value
    # Before=0 时相对变化不可定义，不给百分比（不造数）。
    change = (delta / abs(before_value) * 100.0) if before_value != 0 else None
    return MetricPair(
        metric_type=metric_type,
        unit=unit,
        before_value=before_value,
        after_value=after_value,
        delta_value=delta,
        change_pct=change,
        verdict="通过",
        reason="",
    )


@dataclass(frozen=True)
class _SkuFacts:
    sku_id: str
    days: int
    daily_demand_boxes: float
    before_on_hand: float
    after_on_hand: float | None
    before_stockout_days: int | None
    after_stockout_days: float | None


def _sku_facts(records: tuple[DailyRecord, ...]) -> _SkuFacts | None:
    """单 SKU 的事实抽取：Before 来自 CSV 水位，After 来自 F-T01 建议算法。"""
    if not records:
        return None
    latest = records[-1]
    by_day: dict[date, float] = {}
    for record in records:
        if not _finite(record.sale_amount):
            continue  # Before 销量缺失 → 该 SKU 不算入，不补零
        by_day[record.occurred_date] = by_day.get(record.occurred_date, 0.0) + float(
            record.sale_amount
        )
    days = len(by_day)
    if days < MIN_HISTORY_DAYS:
        return None
    boxes = [amount / UNITS_PER_BOX for amount in by_day.values()]
    mean_boxes = fmean(boxes)
    if mean_boxes <= 0 or not math.isfinite(mean_boxes):
        return None

    if not _finite(latest.on_hand_qty):
        return None
    before_on_hand = float(latest.on_hand_qty)
    if before_on_hand < 0:
        return None

    service = float(latest.service_level_target) if _finite(latest.service_level_target) else None
    lead = int(latest.lead_time_days) if _finite(latest.lead_time_days) else None
    before_stockout = int(latest.stockout_days) if _finite(latest.stockout_days) else None
    if before_stockout is not None and before_stockout < 0:
        return None

    after_on_hand: float | None = None
    after_stockout: float | None = None
    if service is not None and lead is not None and 0.0 < service < 1.0 and lead >= 0:
        advice = compute_advice(
            service_level_target=service,
            demand_std_daily=stdev(boxes) if len(boxes) > 1 else 0.0,
            lead_time_days=lead,
            forecast_demand_lead_window=mean_boxes * lead,
            on_hand_qty=before_on_hand,
        )
        # 建议上界即优化后的目标水位（再订货点 + 半份安全库存）。
        after_on_hand = advice.reorder_point_qty + 0.5 * advice.safety_stock_qty
        # 模拟口径：新增安全库存占再订货点的比例，等比缩减缺货天数。
        # 两个量都来自同一 SKU 的 F-T01 建议算法输出，不凭空给改善幅度。
        if (
            before_stockout is not None
            and advice.reorder_point_qty > 0
            and math.isfinite(advice.reorder_point_qty)
        ):
            safety_ratio = advice.safety_stock_qty / advice.reorder_point_qty
            after_stockout = before_stockout * (1.0 - min(max(safety_ratio, 0.0), 1.0))

    return _SkuFacts(
        sku_id=latest.sku_id,
        days=days,
        daily_demand_boxes=mean_boxes,
        before_on_hand=before_on_hand,
        after_on_hand=after_on_hand,
        before_stockout_days=before_stockout,
        after_stockout_days=after_stockout,
    )


def aggregate(records: tuple[DailyRecord, ...]) -> MetricValues | None:
    """按 SKU 聚合三类指标；任一 SKU 的 Before 或 After 缺失 → 整组不可渲染。"""
    grouped: dict[str, list[DailyRecord]] = {}
    for record in records:
        grouped.setdefault(record.sku_id, []).append(record)
    facts = [_sku_facts(tuple(group)) for group in grouped.values()]
    if not facts or any(fact is None for fact in facts):
        return None
    valid = [fact for fact in facts if fact is not None]
    # After 必须每个 SKU 都有；Before 的 stockout_days 也必须真实存在，不按 0 兜底。
    if any(
        fact.after_on_hand is None
        or fact.after_stockout_days is None
        or fact.before_stockout_days is None
        for fact in valid
    ):
        return None

    demand = sum(fact.daily_demand_boxes for fact in valid)
    if demand <= 0 or not math.isfinite(demand):
        return None
    before_on_hand = sum(fact.before_on_hand for fact in valid)
    after_on_hand = sum(fact.after_on_hand for fact in valid if fact.after_on_hand is not None)
    days = min(fact.days for fact in valid)
    before_absent = sum(
        fact.before_stockout_days for fact in valid if fact.before_stockout_days is not None
    )
    after_absent = sum(
        fact.after_stockout_days for fact in valid if fact.after_stockout_days is not None
    )
    denominator = len(valid) * days
    fill_before = (1.0 - before_absent / denominator) * 100.0
    fill_after = (1.0 - after_absent / denominator) * 100.0
    return MetricValues(
        turnover_before=before_on_hand / demand,
        turnover_after=after_on_hand / demand,
        fill_before=fill_before,
        fill_after=fill_after,
        stockout_before=100.0 - fill_before,
        stockout_after=100.0 - fill_after,
    )


def demand_boxes_by_sku(
    records: tuple[DailyRecord, ...], *, pure_only: bool = False
) -> tuple[float, int]:
    """按 SKU 日均箱数求和，返回 (合计日均箱数, 参与日数)；pure_only 只取纯净实测日。

    用于三口径标注：严格口径以纯净日销量为分母，全量口径以全部日销量为分母。
    单 SKU 无可用日则跳过，不补零、不造数。
    """
    grouped: dict[str, list[DailyRecord]] = {}
    for record in records:
        if pure_only and not record.is_pure:
            continue
        grouped.setdefault(record.sku_id, []).append(record)
    total = 0.0
    day_count = 0
    for rows in grouped.values():
        by_day: dict[date, float] = {}
        for row in rows:
            if not _finite(row.sale_amount):
                continue
            by_day[row.occurred_date] = by_day.get(row.occurred_date, 0.0) + float(row.sale_amount)
        if not by_day:
            continue
        total += sum(by_day.values()) / UNITS_PER_BOX / len(by_day)
        day_count += len(by_day)
    return total, day_count


def to_pairs(values: MetricValues) -> tuple[MetricPair, ...]:
    """把一次聚合结果落为三组 Before-After 对。"""
    return (
        make_pair("库存周转天数", values.turnover_before, values.turnover_after),
        make_pair("现货满足率", values.fill_before, values.fill_after),
        make_pair("缺货率", values.stockout_before, values.stockout_after),
    )


__all__ = [
    "MIN_HISTORY_DAYS",
    "METRIC_TYPES",
    "UNITS",
    "UNITS_PER_BOX",
    "DailyRecord",
    "MetricPair",
    "MetricValues",
    "aggregate",
    "demand_boxes_by_sku",
    "make_pair",
    "to_pairs",
]
