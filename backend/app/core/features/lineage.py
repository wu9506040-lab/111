"""特征集血缘展开（施工图纸 §8.2.5 / §8.8 / §8.11 子闸3）。

八级血缘的"特征集版本"级以 snapshot_id 锚定预测快照；本模块把
预测点 → 特征集版本 → 因子(版本) → 认领单 → 原始批次 逐跳展开，
任一跳缺失即该点判不通过，不做"查不到就跳过"的静默降级。
"""

from __future__ import annotations

from dataclasses import dataclass

from backend.app.core.features.evidence_guard import EVIDENCE_HYPOTHESIS
from backend.app.core.features.feature_set import FeatureSetVersion


@dataclass(frozen=True)
class PredictionPointRef:
    """预测点血缘锚点：point_id + 冻结快照 snapshot_id。"""

    point_id: str
    snapshot_id: str


@dataclass(frozen=True)
class LineageNode:
    """一跳血缘节点。"""

    level: str
    ref: str
    detail: dict[str, object]

    def as_dict(self) -> dict[str, object]:
        return {"level": self.level, "ref": self.ref, "detail": dict(self.detail)}


@dataclass(frozen=True)
class PointLineage:
    """单个预测点的完整展开结果。"""

    point_id: str
    snapshot_id: str
    feature_set_id: str | None
    chain: tuple[LineageNode, ...]
    complete: bool
    missing: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "point_id": self.point_id,
            "snapshot_id": self.snapshot_id,
            "feature_set_id": self.feature_set_id,
            "chain": [node.as_dict() for node in self.chain],
            "complete": self.complete,
            "missing": list(self.missing),
        }


@dataclass(frozen=True)
class LineageExpansion:
    """批量展开报告：50 个预测点要求 expanded == total == 50。"""

    total: int
    expanded: int
    points: tuple[PointLineage, ...]

    @property
    def rate(self) -> float:
        return self.expanded / self.total if self.total else 0.0

    @property
    def is_complete(self) -> bool:
        return self.total > 0 and self.expanded == self.total

    def as_dict(self) -> dict[str, object]:
        return {
            "total": self.total,
            "expanded": self.expanded,
            "rate": self.rate,
            "is_complete": self.is_complete,
            "points": [point.as_dict() for point in self.points],
        }


def expand_lineage(
    *,
    points: tuple[PredictionPointRef, ...] | list[PredictionPointRef],
    feature_sets: tuple[FeatureSetVersion, ...] | list[FeatureSetVersion],
    claims: dict[str, dict[str, object]],
) -> LineageExpansion:
    """按 snapshot_id 把每个预测点展开到原始批次；不跳环、不静默丢弃。"""
    snapshot_index: dict[str, FeatureSetVersion] = {}
    for item in feature_sets:
        snapshot_index.setdefault(item.snapshot_id, item)

    results: list[PointLineage] = []
    for point in points:
        missing: list[str] = []
        chain: list[LineageNode] = []
        feature_set = snapshot_index.get(point.snapshot_id)
        if feature_set is None:
            missing.append("特征集版本")
            results.append(PointLineage(
                point.point_id, point.snapshot_id, None, tuple(chain), False, tuple(missing)
            ))
            continue
        chain.append(LineageNode(
            "特征集版本",
            feature_set.feature_set_id,
            {"version": feature_set.version, "snapshot_id": point.snapshot_id},
        ))
        if not feature_set.members:
            missing.append("因子")
        for member in feature_set.members:
            chain.append(LineageNode(
                "因子",
                f"{member.feature_id}@{member.feature_version}",
                {
                    "evidence_grade": member.evidence_grade,
                    "known_at_strategy": member.known_at_strategy,
                },
            ))
            if member.claim_id is None:
                missing.append("认领单")
                continue
            claim = claims.get(member.claim_id)
            if claim is None:
                missing.append("认领单")
                continue
            chain.append(LineageNode(
                "认领单",
                member.claim_id,
                {
                    "status": claim.get("status"),
                    "confirmation_ref": claim.get("confirmation_ref"),
                },
            ))
            batch_id = claim.get("ods_batch_id")
            if not batch_id:
                missing.append("原始批次")
                continue
            chain.append(LineageNode(
                "原始批次",
                str(batch_id),
                {
                    "ods_object": claim.get("ods_object"),
                    "ods_field": claim.get("ods_field"),
                },
            ))
        complete = not missing
        results.append(PointLineage(
            point_id=point.point_id,
            snapshot_id=point.snapshot_id,
            feature_set_id=feature_set.feature_set_id,
            chain=tuple(chain),
            complete=complete,
            missing=tuple(sorted(set(missing))),
        ))
    expanded = sum(1 for item in results if item.complete)
    return LineageExpansion(total=len(results), expanded=expanded, points=tuple(results))


def hypothesis_member_count(
    feature_sets: tuple[FeatureSetVersion, ...] | list[FeatureSetVersion],
) -> int:
    """预测输入中人工假设级成员条数；承重墙要求恒为 0（§8.10 #9）。"""
    return sum(
        1
        for feature_set in feature_sets
        for member in feature_set.members
        if member.evidence_grade == EVIDENCE_HYPOTHESIS
    )
