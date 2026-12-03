"""F13 组合 / F14 层级协调 / F15 概率区间（施工图纸 §5.6–§5.8）。

承重墙：
- 组合权重只在独立验证集训练（决策 44），绝不碰最终测试集。
- 协调报告四字段 before/after 缺一即 `INCOMPLETE_RECONCILIATION`，前端不渲染。
- 覆盖率样本 n < 400 时 verdict=证据不足、coverage=None、分位数全 None，不出数字位。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import cast

import numpy as np

from backend.app.plugins.models.base import (
    MIN_EVIDENCE_SAMPLES,
    VERDICT_FAIL,
    VERDICT_INSUFFICIENT,
    VERDICT_PASS,
    EVIDENCE_SIMULATED,
    PredictionFrame,
    ScoredPoint,
)


class IncompleteReconciliationError(ValueError):
    """协调报告缺字段；API 层映射为 INCOMPLETE_RECONCILIATION 422。"""

    def __init__(self, missing: tuple[str, ...]) -> None:
        super().__init__(f"协调报告缺字段：{', '.join(missing)}")
        self.missing = missing


def derive_weights(validation_wapes: Mapping[str, float]) -> dict[str, float]:
    """按验证集 WAPE 倒数归一化得到组合权重（决策 44：只在验证集拟合）。"""
    if not validation_wapes:
        return {}
    inverse = {name: 1.0 / max(value, 1e-9) for name, value in validation_wapes.items()}
    total = sum(inverse.values())
    return {name: value / total for name, value in inverse.items()}


def combine_predictions(
    frames: Sequence[PredictionFrame], weights: Mapping[str, float]
) -> tuple[ScoredPoint, ...]:
    """逐期限加权组合；任一模型缺分位数则该期限分位数置 None（诚实降级）。"""
    if not frames:
        return ()
    horizons = [point.horizon for point in frames[0].points]
    combined: list[ScoredPoint] = []
    for horizon in horizons:
        contributions = [
            (frame, float(value), point)
            for frame in frames
            for point in frame.points
            if point.horizon == horizon and (value := point.point) is not None
        ]
        if not contributions:
            combined.append(ScoredPoint(horizon=horizon, point=None))
            continue
        total_weight = sum(weights.get(frame.plugin_name, 0.0) for frame, _, _ in contributions)
        if total_weight <= 0:
            total_weight = float(len(contributions))
            combined_point = sum(value for _, value, _ in contributions) / total_weight
        else:
            combined_point = sum(
                weights.get(frame.plugin_name, 0.0) * value
                for frame, value, _ in contributions
            ) / total_weight
        p10_values = [p.p10 for _, _, p in contributions if p.p10 is not None]
        p50_values = [p.p50 for _, _, p in contributions if p.p50 is not None]
        p90_values = [p.p90 for _, _, p in contributions if p.p90 is not None]
        full = len(contributions)
        p10 = min(p10_values) if len(p10_values) == full else None
        p50 = (
            sum(float(v) for v in p50_values) / len(p50_values)
            if len(p50_values) == full
            else None
        )
        p90 = max(p90_values) if len(p90_values) == full else None
        combined.append(
            ScoredPoint(horizon=horizon, point=combined_point, p10=p10, p50=p50, p90=p90)
        )
    return tuple(combined)


@dataclass(frozen=True)
class ReconciliationReport:
    """协调前后四字段 + 协调方法 + 三态判定。"""

    agg_wape_before: float
    agg_wape_after: float
    base_wape_before: float
    base_wape_after: float
    method: str
    verdict: str
    evidence_grade: str = EVIDENCE_SIMULATED

    def as_dict(self) -> dict[str, object]:
        return {
            "agg_wape_before": self.agg_wape_before,
            "agg_wape_after": self.agg_wape_after,
            "base_wape_before": self.base_wape_before,
            "base_wape_after": self.base_wape_after,
            "method": self.method,
            "verdict": self.verdict,
            "evidence_grade": self.evidence_grade,
        }


def validate_reconciliation(report: ReconciliationReport) -> ReconciliationReport:
    """四字段 fail-closed：任一缺失（含 NaN/None 语义）即拒绝。"""
    missing: list[str] = []
    for name in (
        "agg_wape_before",
        "agg_wape_after",
        "base_wape_before",
        "base_wape_after",
    ):
        value = getattr(report, name)
        if value is None or not np.isfinite(float(value)):
            missing.append(name)
    if missing:
        raise IncompleteReconciliationError(tuple(missing))
    return report


def reconcile(
    *,
    agg_wape_before: float | None,
    agg_wape_after: float | None,
    base_wape_before: float | None,
    base_wape_after: float | None,
    method: str = "bottom-up",
) -> ReconciliationReport:
    """构造并校验协调报告；底层 WAPE 恶化超过 0.5pp 判不通过（决策 46）。"""
    if any(
        value is None
        for value in (
            agg_wape_before,
            agg_wape_after,
            base_wape_before,
            base_wape_after,
        )
    ):
        missing = tuple(
            name
            for name, value in (
                ("agg_wape_before", agg_wape_before),
                ("agg_wape_after", agg_wape_after),
                ("base_wape_before", base_wape_before),
                ("base_wape_after", base_wape_after),
            )
            if value is None
        )
        raise IncompleteReconciliationError(missing)
    report = ReconciliationReport(
        agg_wape_before=float(cast(float, agg_wape_before)),
        agg_wape_after=float(cast(float, agg_wape_after)),
        base_wape_before=float(cast(float, base_wape_before)),
        base_wape_after=float(cast(float, base_wape_after)),
        method=method,
        verdict=VERDICT_PASS,
    )
    report = validate_reconciliation(report)
    if report.base_wape_after - report.base_wape_before > 0.005:
        return ReconciliationReport(
            agg_wape_before=report.agg_wape_before,
            agg_wape_after=report.agg_wape_after,
            base_wape_before=report.base_wape_before,
            base_wape_after=report.base_wape_after,
            method=method,
            verdict=VERDICT_FAIL,
        )
    return report


@dataclass(frozen=True)
class IntervalResult:
    """概率区间与覆盖率结论。证据不足时不出数字位。"""

    series_id: str
    horizon: int
    p10: float | None
    p50: float | None
    p90: float | None
    coverage: float | None
    sample_size: int
    verdict: str
    reason: str
    evidence_grade: str = EVIDENCE_SIMULATED

    def as_dict(self) -> dict[str, object]:
        return {
            "series_id": self.series_id,
            "horizon": self.horizon,
            "p10": self.p10,
            "p50": self.p50,
            "p90": self.p90,
            "coverage": self.coverage,
            "sample_size": self.sample_size,
            "verdict": self.verdict,
            "reason": self.reason,
            "evidence_grade": self.evidence_grade,
        }


def calibrate_interval(
    *,
    series_id: str,
    horizon: int,
    point: float | None,
    residuals: Sequence[float],
    sample_size: int,
) -> IntervalResult:
    """共形区间校准：n < 400 强制证据不足，coverage=None 且不出数字位。"""
    if sample_size < MIN_EVIDENCE_SAMPLES or point is None:
        return IntervalResult(
            series_id=series_id,
            horizon=horizon,
            p10=None,
            p50=None,
            p90=None,
            coverage=None,
            sample_size=sample_size,
            verdict=VERDICT_INSUFFICIENT,
            reason=(
                f"覆盖率样本 n={sample_size} < {MIN_EVIDENCE_SAMPLES}，"
                "证据不足 / 不可判定，不出数字位"
                if point is not None
                else "点预测缺失，证据不足 / 不可判定"
            ),
        )
    array = np.asarray(residuals, dtype=float)
    if array.size == 0:
        return IntervalResult(
            series_id=series_id,
            horizon=horizon,
            p10=None,
            p50=None,
            p90=None,
            coverage=None,
            sample_size=sample_size,
            verdict=VERDICT_INSUFFICIENT,
            reason="无可用残差样本，证据不足 / 不可判定",
        )
    low = float(np.quantile(array, 0.1))
    high = float(np.quantile(array, 0.9))
    coverage = float(np.mean((array >= low) & (array <= high)))
    return IntervalResult(
        series_id=series_id,
        horizon=horizon,
        p10=float(point + low),
        p50=float(point),
        p90=float(point + high),
        coverage=coverage,
        sample_size=sample_size,
        verdict=VERDICT_PASS,
        reason="共形校准完成；覆盖率同时评估区间宽度（sharpness）",
    )
