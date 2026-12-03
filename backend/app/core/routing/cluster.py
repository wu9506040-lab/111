"""F09 需求分群与池化（施工图纸 §5.2 / 项目总览 G20 群模板）。

同群共用因子清单，避免逐 SKU 确认；证据不足的短历史序列单独入群并保留降级标记。
本模块只输出分组依据，不做模型选择（模型选择属 F11）。
"""

from __future__ import annotations

from dataclasses import dataclass

from backend.app.core.routing.profile import DemandProfile
from backend.app.plugins.models.base import VERDICT_INSUFFICIENT, EVIDENCE_SIMULATED


@dataclass(frozen=True)
class ClusterAssignment:
    """一条序列的分群结论。"""

    series_id: str
    cluster_id: str
    reason: str
    shared_factor_set: str
    evidence_grade: str = EVIDENCE_SIMULATED

    def as_dict(self) -> dict[str, object]:
        return {
            "series_id": self.series_id,
            "cluster_id": self.cluster_id,
            "reason": self.reason,
            "shared_factor_set": self.shared_factor_set,
            "evidence_grade": self.evidence_grade,
        }


def assign_clusters(profiles: tuple[DemandProfile, ...]) -> tuple[ClusterAssignment, ...]:
    """按画像把序列分入 4 类群 + 1 个证据不足群。"""
    assignments: list[ClusterAssignment] = []
    for profile in profiles:
        if profile.verdict == VERDICT_INSUFFICIENT:
            assignments.append(
                ClusterAssignment(
                    series_id=profile.series_id,
                    cluster_id="insufficient",
                    reason=profile.reason,
                    shared_factor_set="factor_set_insufficient",
                )
            )
            continue
        if bool(profile.metric("intermittency_flag")):
            assignments.append(
                ClusterAssignment(
                    series_id=profile.series_id,
                    cluster_id="intermittent",
                    reason="零值率高且 CV² 大，属间歇需求，进 Croston / Naive 候选池",
                    shared_factor_set="factor_set_intermittent",
                )
            )
            continue
        seasonality = float(profile.metric("seasonality_strength"))
        trend = float(profile.metric("trend_strength"))
        if seasonality >= 0.1 or trend >= 0.01:
            assignments.append(
                ClusterAssignment(
                    series_id=profile.series_id,
                    cluster_id="trending",
                    reason="趋势 / 季节强度显著，进 ETS / Theta 候选池",
                    shared_factor_set="factor_set_trending",
                )
            )
            continue
        if bool(profile.metric("exogenous_available")):
            assignments.append(
                ClusterAssignment(
                    series_id=profile.series_id,
                    cluster_id="exogenous_rich",
                    reason="有价格 / 促销 / 天气外生变量，进 LightGBM 多序列候选池",
                    shared_factor_set="factor_set_exogenous",
                )
            )
            continue
        assignments.append(
            ClusterAssignment(
                series_id=profile.series_id,
                cluster_id="stable",
                reason="无明显趋势 / 季节 / 外生，平稳序列进统计模型候选池",
                shared_factor_set="factor_set_stable",
            )
        )
    return tuple(assignments)
