"""第四层防线：群内一致性 ≥60% + 证据封顶「品类默认」+ 异类识别。

权威源：需求评估-8步流水线-技术视角.md §2.1.3 / §2.1.4、
8步流水线-设计.md §1.3 / §8.14 / §8.15.3、SDD规格-8步流水线.md A11。

复用既有能力：
- ``core/features/group_template.py`` 的 ``deviation_score`` 与阈值 2.5
  （``OUTLIER_THRESHOLD_DEFAULT``）；画像不足时 ``deviation_score`` 返回 None，
  与群模板一致——既不继承群级相关，也不判异类，走异类单独确认。
- ``core/guards/evidence.py`` 的三档证据与 ``validate_evidence_grade``：
  自动产物恒为「品类默认」，升级「实证」须人工确认引用 + 实验 ID + 对照样本量 + 时间窗。

口径：群内 ≥60% 序列重复出现同一滞后结构才上卷为群级候选；异类与画像不足的
序列不自动继承（计入分母但不计匹配），保持 fail-closed。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from backend.app.core.features.group_template import (
    OUTLIER_THRESHOLD_DEFAULT,
    GroupProfileBaseline,
    deviation_score,
)
from backend.app.core.guards.evidence import (
    EVIDENCE_CATEGORY_DEFAULT,
    EVIDENCE_REAL,
    validate_evidence_grade,
)
from backend.app.services.pipeline.shared.state_machine import (
    VERDICT_INSUFFICIENT,
    VERDICT_PASS,
)

MIN_CONSISTENCY_RATIO = 0.60


@dataclass(frozen=True)
class GroupConsistencyResult:
    """第四层留痕：一致性比例 / 异类与证据不足清单 / 封顶等级 / 三态。"""

    group_ref: str
    expected_lag_k: int
    group_size: int
    matching_count: int
    consistency_ratio: float
    outlier_series: tuple[str, ...]
    insufficient_series: tuple[str, ...]
    evidence_grade: str
    verdict: str
    significance_note: str

    @property
    def passed(self) -> bool:
        return self.verdict == VERDICT_PASS

    def as_dict(self) -> dict[str, object]:
        return {
            "group_ref": self.group_ref,
            "expected_lag_k": self.expected_lag_k,
            "group_size": self.group_size,
            "matching_count": self.matching_count,
            "consistency_ratio": self.consistency_ratio,
            "outlier_series": list(self.outlier_series),
            "insufficient_series": list(self.insufficient_series),
            "evidence_grade": self.evidence_grade,
            "verdict": self.verdict,
            "passed": self.passed,
            "significance_note": self.significance_note,
        }


def cap_evidence_grade(
    requested: str = EVIDENCE_CATEGORY_DEFAULT,
    *,
    confirmation_ref: str | None = None,
    experiment_id: str | None = None,
    control_sample_n: int | None = None,
    time_window: str | None = None,
) -> str:
    """自动产物恒为「品类默认」；升级实证须人工确认引用 + 实验三要素。"""
    auto_grade = EVIDENCE_CATEGORY_DEFAULT
    if not confirmation_ref or requested != EVIDENCE_REAL:
        return auto_grade
    if not (experiment_id and control_sample_n and time_window):
        return auto_grade
    experiment_ref = {
        "experiment_id": experiment_id,
        "control_sample_n": control_sample_n,
        "time_window": time_window,
    }
    validate_evidence_grade(requested, experiment_ref)
    return requested


def check_group_consistency(
    lag_by_series: Mapping[str, int | None],
    *,
    group_ref: str,
    expected_lag_k: int,
    member_profiles: Mapping[str, Mapping[str, float]] | None = None,
    baseline: GroupProfileBaseline | None = None,
    threshold: float = OUTLIER_THRESHOLD_DEFAULT,
    confirmation_ref: str | None = None,
    experiment_id: str | None = None,
    control_sample_n: int | None = None,
    time_window: str | None = None,
) -> GroupConsistencyResult:
    """按群判定一致性，异类 / 画像不足按群模板口径不自动继承。"""
    profiles = member_profiles or {}
    matching = 0
    outliers: list[str] = []
    insufficient: list[str] = []

    for series_id, detected_lag in lag_by_series.items():
        profile = profiles.get(series_id)
        score: float | None = None
        if baseline is None or profile is None:
            insufficient.append(series_id)
            continue
        score = deviation_score(dict(profile), baseline)
        if score is None:
            insufficient.append(series_id)
            continue
        if score > threshold:
            outliers.append(series_id)
            continue
        if detected_lag == expected_lag_k:
            matching += 1

    group_size = len(lag_by_series)
    ratio = matching / group_size if group_size else 0.0
    grade = cap_evidence_grade(
        EVIDENCE_CATEGORY_DEFAULT,
        confirmation_ref=confirmation_ref,
        experiment_id=experiment_id,
        control_sample_n=control_sample_n,
        time_window=time_window,
    )
    passed = ratio >= MIN_CONSISTENCY_RATIO
    return GroupConsistencyResult(
        group_ref=group_ref,
        expected_lag_k=expected_lag_k,
        group_size=group_size,
        matching_count=matching,
        consistency_ratio=ratio,
        outlier_series=tuple(outliers),
        insufficient_series=tuple(insufficient),
        evidence_grade=grade,
        verdict=VERDICT_PASS if passed else VERDICT_INSUFFICIENT,
        significance_note=(
            f"群内一致性 {ratio:.0%} ≥ {MIN_CONSISTENCY_RATIO:.0%}，证据封顶「品类默认」"
            if passed
            else f"群内一致性 {ratio:.0%} < {MIN_CONSISTENCY_RATIO:.0%}，不上卷为群级候选"
        ),
    )


__all__ = [
    "MIN_CONSISTENCY_RATIO",
    "GroupConsistencyResult",
    "cap_evidence_grade",
    "check_group_consistency",
]
