"""F-T03 需求感知修正纯算法（施工图纸-终版.md §16.2.4 / 实施方案 F-T03）。

原理（残差修正 + 指数衰减传播，不重训模型、不改写原预测）：
- 原预测在基批次 as_of 给出短期曲线 P(h)；过了几天拿到早期销售观测 A(k)，
  k 是「距预测起点第 k 周」，与 horizon h 同口径。
- 残差 r(k) = mean(A 在第 k 周) − P(k)：正表示原预测偏低，负表示偏高。
- 对任一目标期限 h，用全部已知残差的「指数衰减后求平均」修正：
      after(h) = P(h) + β · (Σ_k r(k)·α^|h−k|) / N
  N 为已知残差的周数。α∈(0,1] 让「离得越远的周，影响越小」（h 距 k 越远，
  α^|h−k| 越小）；β∈(0,1] 是对早期信号的信任系数；除以 N 防止多周信号叠加
  把远期预测推飞。两者都是固定改进参数，不从观测反推，避免新信号一次性推翻曲线。
- 只在观测确实存在时修正；无新观测返回 used_count=0，调用方据此判「证据不足」，
  不编造 after 曲线。修正后若发生符号翻转（正预测被修成非正）判 sign_flip，
  调用方据此拒绝出单值（施工图纸 §16.2.4「三口径符号翻转为证据不足」的工程落点）。

防泄漏边界：
- 只消费 knowledge_time（known_at）<= 修正时点 as_of 的观测；未来才可知的观测计数
  后丢弃，绝不进入残差。occurred_at 不在 (origin_date, as_of] 窗口内的也不进修正。
- 本模块为纯函数，无 I/O、无副作用、不触碰原预测批次。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, timezone
from statistics import fmean

DEFAULT_ALPHA = 0.5
DEFAULT_BETA = 0.8


@dataclass(frozen=True)
class DemandSignal:
    """一条早期销售观测：occurred_at 是销售发生日，known_at 是该值可知时点。"""

    occurred_at: datetime
    value: float
    known_at: datetime


@dataclass(frozen=True)
class CurvePoint:
    """原预测/修正后预测的一个期限点；point=None 原样保留，不补数。"""

    horizon: int
    point: float | None


@dataclass(frozen=True)
class Adjustment:
    """单个期限的修正前后对照。"""

    horizon: int
    before: float | None
    after: float | None
    delta: float | None


@dataclass(frozen=True)
class SensingComputation:
    """一次修正的完整轨迹，便于审计与证据链回放。"""

    adjustments: tuple[Adjustment, ...]
    used_observation_count: int
    filtered_future_count: int
    excluded_out_of_window_count: int
    adjustment_magnitude: float | None
    sign_flip: bool
    residual_by_week: tuple[tuple[int, float], ...]

    @property
    def has_new_observations(self) -> bool:
        return self.used_observation_count > 0

    def after_curve(self) -> tuple[CurvePoint, ...] | None:
        """证据不足（无观测或符号翻转）时整条曲线不出，不返回半条。"""
        if not self.has_new_observations or self.sign_flip:
            return None
        return tuple(
            CurvePoint(horizon=item.horizon, point=item.after)
            for item in self.adjustments
        )


def _naive(value: datetime) -> bool:
    return value.tzinfo is None or value.utcoffset() is None


def filter_visible_signals(
    signals: tuple[DemandSignal, ...],
    *,
    as_of: datetime,
    origin_date: date,
) -> tuple[tuple[DemandSignal, ...], int, int]:
    """按双时间断言过滤：future=未来才可知；out_of_window=不在早期销售窗口。

    known_at 必须在修正时点 as_of 之前可知；occurred_at 必须晚于预测起点日
    且不晚于 as_of 当日。naive 时间一律丢弃，绝不当作可见。
    """
    boundary = as_of.astimezone(timezone.utc)
    visible: list[DemandSignal] = []
    future_count = 0
    out_of_window_count = 0
    for signal in signals:
        if _naive(signal.known_at) or _naive(signal.occurred_at):
            out_of_window_count += 1
            continue
        known = signal.known_at.astimezone(timezone.utc)
        occurred = signal.occurred_at.astimezone(timezone.utc)
        if known > boundary:
            future_count += 1
            continue
        if occurred.date() <= origin_date or occurred.date() > boundary.date():
            out_of_window_count += 1
            continue
        if not math.isfinite(signal.value):
            out_of_window_count += 1
            continue
        visible.append(signal)
    return tuple(visible), future_count, out_of_window_count


def _week_index(occurred: date, origin_date: date) -> int:
    """销售日 → 距预测起点的周序号（第 1 周=起点后第 1–7 天）；窗口外返回 0。"""
    days = (occurred - origin_date).days
    if days < 1:
        return 0
    return (days - 1) // 7 + 1


def adjust_forecast(
    before_curve: tuple[CurvePoint, ...],
    *,
    origin_date: date,
    signals: tuple[DemandSignal, ...],
    as_of: datetime,
    alpha: float = DEFAULT_ALPHA,
    beta: float = DEFAULT_BETA,
) -> SensingComputation:
    """用可见早期销售观测修正原曲线；无有效观测或符号翻转时 after 整条不出。

    alpha/beta 只接受 (0,1]；参数非法直接拒绝，不悄悄回退成另一套数。
    """
    if not 0.0 < alpha <= 1.0 or not 0.0 < beta <= 1.0:
        raise ValueError("alpha / beta 必须落在 (0, 1]")
    if not before_curve:
        raise ValueError("before_curve 必填且非空：没有基批次曲线就无法修正")

    visible, future_count, out_of_window_count = filter_visible_signals(
        signals, as_of=as_of, origin_date=origin_date
    )
    empty = SensingComputation(
        adjustments=tuple(
            Adjustment(horizon=point.horizon, before=point.point, after=None, delta=None)
            for point in before_curve
        ),
        used_observation_count=0,
        filtered_future_count=future_count,
        excluded_out_of_window_count=out_of_window_count,
        adjustment_magnitude=None,
        sign_flip=False,
        residual_by_week=(),
    )
    if not visible:
        return empty

    horizons = sorted(point.horizon for point in before_curve)
    before_map = {point.horizon: point.point for point in before_curve}
    max_h = max(horizons)

    weekly: dict[int, list[float]] = {}
    for signal in visible:
        week = _week_index(
            signal.occurred_at.astimezone(timezone.utc).date(), origin_date
        )
        if 1 <= week <= max_h:
            weekly.setdefault(week, []).append(signal.value)

    residual_by_week: list[tuple[int, float]] = []
    for week in sorted(weekly):
        before = before_map.get(week)
        if before is None or not math.isfinite(before):
            continue  # 基批次该期限就没有数字位，不凭新观测造数
        residual = fmean(weekly[week]) - before
        if math.isfinite(residual):
            residual_by_week.append((week, residual))
    if not residual_by_week:
        return empty

    adjustments: list[Adjustment] = []
    sign_flip = False
    for horizon in horizons:
        before = before_map.get(horizon)
        if before is None or not math.isfinite(before):
            adjustments.append(
                Adjustment(horizon=horizon, before=before, after=None, delta=None)
            )
            continue
        pairs = [
            (residual, alpha ** abs(horizon - week))
            for week, residual in residual_by_week
        ]
        decayed_mean = (
            sum(residual * weight for residual, weight in pairs) / len(pairs)
        )
        after = before + beta * decayed_mean
        if (before > 0 and after <= 0) or (before < 0 and after >= 0):
            sign_flip = True
        adjustments.append(
            Adjustment(
                horizon=horizon,
                before=before,
                after=after,
                delta=after - before,
            )
        )

    if sign_flip:
        # 符号翻转 → 不给修正后单值；保留基批次数字与原因，供前端标注「证据不足」。
        adjustments = [
            Adjustment(item.horizon, item.before, None, None) for item in adjustments
        ]

    magnitudes = [abs(item.delta) for item in adjustments if item.delta is not None]
    return SensingComputation(
        adjustments=tuple(adjustments),
        used_observation_count=len(visible),
        filtered_future_count=future_count,
        excluded_out_of_window_count=out_of_window_count,
        adjustment_magnitude=fmean(magnitudes) if magnitudes else None,
        sign_flip=sign_flip,
        residual_by_week=tuple(residual_by_week),
    )


__all__ = [
    "DEFAULT_ALPHA",
    "DEFAULT_BETA",
    "Adjustment",
    "CurvePoint",
    "DemandSignal",
    "SensingComputation",
    "adjust_forecast",
    "filter_visible_signals",
]
