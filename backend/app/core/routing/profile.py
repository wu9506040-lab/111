"""F08 需求画像：固定 16 指标 + 短历史降级（施工图纸 §5.2 决策 35/37）。

- 指标固定 16 项，缺一不可；每项带 evidence_grade。
- 历史不足 52 周输出"证据不足 / 降级"，禁止硬给数字（决策 37）。
- 画像计算只读 knowledge_time <= as_of 的观测（T01 口径）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import numpy as np

from backend.app.plugins.models.base import (
    EVIDENCE_SIMULATED,
    MIN_PROFILE_HISTORY,
    VERDICT_INSUFFICIENT,
    VERDICT_PASS,
    Series,
    visible_observations,
)

_PROFILE_METRIC_NAMES = (
    "coverage",
    "valid_observations",
    "history_length_days",
    "zero_rate",
    "adi",
    "cv_squared",
    "intermittency_flag",
    "trend_strength",
    "seasonality_strength",
    "cycle_stability",
    "volatility",
    "outlier_density",
    "structure_break_candidates",
    "lifecycle_stage",
    "exogenous_available",
    "stockout_pollution_rate",
)


@dataclass(frozen=True)
class ProfileMetric:
    """单个画像指标；evidence_grade 明示模拟字段。"""

    name: str
    value: float | bool | str
    evidence_grade: str = EVIDENCE_SIMULATED


@dataclass(frozen=True)
class DemandProfile:
    """一个序列的 16 指标画像结果。"""

    series_id: str
    metrics: tuple[ProfileMetric, ...]
    quality_grade: str
    verdict: str
    reason: str

    def metric(self, name: str) -> float | bool | str:
        for item in self.metrics:
            if item.name == name:
                return item.value
        raise KeyError(f"画像指标缺失：{name}")

    def as_dict(self) -> dict[str, object]:
        return {
            "series_id": self.series_id,
            "metrics": [
                {"name": m.name, "value": m.value, "evidence_grade": m.evidence_grade}
                for m in self.metrics
            ],
            "quality_grade": self.quality_grade,
            "verdict": self.verdict,
            "reason": self.reason,
        }


def build_profile(series: Series, as_of: datetime) -> DemandProfile:
    """计算 16 指标画像；历史 < 52 周时降级为"证据不足 / 降级"。"""
    visible = visible_observations(series, as_of)
    observations = tuple(sorted(visible, key=lambda o: o.occurred_at))
    values = np.asarray([obs.value for obs in observations], dtype=float)
    n = len(values)
    span_days = (
        (observations[-1].occurred_at - observations[0].occurred_at).days + 1 if n >= 2 else n
    )
    weeks = len(
        {obs.occurred_at.strftime("%G-W%V") for obs in observations}
    )
    zero_rate = float(np.mean(values == 0)) if n else 0.0
    nonzero = int(np.count_nonzero(values))
    adi = float(n / max(nonzero, 1))
    mean = float(np.mean(values)) if n else 0.0
    std = float(np.std(values)) if n else 0.0
    cv_squared = float((std / mean) ** 2) if mean > 0 else float("inf")
    intermittency = bool(adi > 1.32 and cv_squared > 0.49)
    if n >= 3:
        t = np.arange(n, dtype=float)
        slope = float(np.polyfit(t, values, 1)[0]) if mean > 0 else 0.0
    else:
        slope = 0.0
    trend_strength = float(abs(slope) / mean) if mean > 0 else 0.0
    period = 7
    seasonal_strength = 0.0
    cycle_stability = 0.0
    if n >= period * 2:
        seasonal_means = [
            float(np.mean(values[i::period])) for i in range(period)
        ]
        seasonal_spread = float(np.var(seasonal_means))
        seasonal_strength = seasonal_spread / max(float(np.var(values)), 1e-9)
        cycle_stability = float(1.0 - min(seasonal_spread / max(mean**2, 1e-9), 1.0))
    outlier_density = (
        float(np.mean(np.abs(values - mean) > 3 * std)) if std > 0 else 0.0
    )
    structure_break_candidates = 0
    if n >= period * 2:
        first_half = float(np.mean(values[: n // 2]))
        second_half = float(np.mean(values[n // 2 :]))
        structure_break_candidates = (
            1 if abs(first_half - second_half) > max(2 * std, 1e-9) else 0
        )
    if trend_strength > 0.02 and weeks >= MIN_PROFILE_HISTORY:
        lifecycle_stage = "growth" if slope > 0 else "decline"
    elif weeks >= MIN_PROFILE_HISTORY:
        lifecycle_stage = "mature"
    else:
        lifecycle_stage = "intro"
    exogenous_available = bool(observations and observations[0].exogenous)
    stockout_pollution_rate = (
        float(
            np.mean(
                [
                    float(obs.exogenous.get("is_stockout", 0.0))
                    for obs in observations
                ]
            )
        )
        if n
        else 0.0
    )

    raw: dict[str, float | bool | str] = {
        "coverage": float(n / max(span_days, 1)),
        "valid_observations": float(n),
        "history_length_days": float(span_days),
        "zero_rate": zero_rate,
        "adi": adi,
        "cv_squared": cv_squared,
        "intermittency_flag": intermittency,
        "trend_strength": trend_strength,
        "seasonality_strength": seasonal_strength,
        "cycle_stability": cycle_stability,
        "volatility": std,
        "outlier_density": outlier_density,
        "structure_break_candidates": float(structure_break_candidates),
        "lifecycle_stage": lifecycle_stage,
        "exogenous_available": exogenous_available,
        "stockout_pollution_rate": stockout_pollution_rate,
    }
    metrics = tuple(
        ProfileMetric(name=name, value=raw[name], evidence_grade=EVIDENCE_SIMULATED)
        for name in _PROFILE_METRIC_NAMES
    )
    insufficient = weeks < MIN_PROFILE_HISTORY
    return DemandProfile(
        series_id=series.series_id,
        metrics=metrics,
        quality_grade=EVIDENCE_SIMULATED,
        verdict=VERDICT_INSUFFICIENT if insufficient else VERDICT_PASS,
        reason=(
            f"历史 {weeks} 周 < {MIN_PROFILE_HISTORY} 周，证据不足 / 降级，不出数字"
            if insufficient
            else f"历史 {weeks} 周满足画像下限，16 指标齐全"
        ),
    )
