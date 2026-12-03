"""特征集版本组装（施工图纸 §8.2.5 / §8.4 #8 / §8.5.3 / §8.6.2）。

组装服务读成员元数据快照，过滤人工假设与非启用成员；被排除项显式返回
excluded_members[]，不允许静默丢弃（§8.4 注）。成员快照携带证据等级与
known_at_strategy，不实时 join 注册表当前值，保证历史预测可复算（决策 68）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from backend.app.core.features.evidence_guard import (
    STATUS_ENABLED,
    is_prediction_eligible,
)
from backend.app.core.features.factor_registry import (
    FEATURE_NOT_ENABLED,
    FEATURE_NOT_FOUND,
    FeatureDomainError,
    FeatureRegistry,
)

_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")


@dataclass(frozen=True)
class FeatureSetCandidate:
    """组装请求中的一个成员锚点：feature_id + version + 认领单定位。"""

    feature_id: str
    feature_version: str
    claim_id: str | None = None
    inherit_ref: str | None = None


@dataclass(frozen=True)
class FeatureSetMember:
    """feature_set_member 一行：注册时的因子版本与证据等级快照。"""

    feature_id: str
    feature_version: str
    evidence_grade: str
    known_at_strategy: str
    claim_id: str | None = None
    inherit_ref: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "feature_id": self.feature_id,
            "feature_version": self.feature_version,
            "evidence_grade": self.evidence_grade,
            "known_at_strategy": self.known_at_strategy,
            "claim_id": self.claim_id,
            "inherit_ref": self.inherit_ref,
        }


@dataclass(frozen=True)
class ExcludedMember:
    """被物理过滤的成员：原因必须是"人工假设"或"未启用"，不静默丢弃。"""

    feature_id: str
    feature_version: str
    reason: str

    def as_dict(self) -> dict[str, object]:
        return {
            "feature_id": self.feature_id,
            "feature_version": self.feature_version,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class FeatureSetVersion:
    """八级血缘的"特征集版本"级；snapshot_id 与预测快照绑定。"""

    feature_set_id: str
    tenant_id: str
    version: str
    snapshot_id: str
    members: tuple[FeatureSetMember, ...]
    excluded_members: tuple[ExcludedMember, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "feature_set_id": self.feature_set_id,
            "tenant_id": self.tenant_id,
            "version": self.version,
            "snapshot_id": self.snapshot_id,
            "members": [member.as_dict() for member in self.members],
            "excluded_members": [item.as_dict() for item in self.excluded_members],
        }


def assemble_feature_set(
    *,
    feature_set_id: str,
    tenant_id: str,
    version: str,
    snapshot_id: str,
    candidates: tuple[FeatureSetCandidate, ...] | list[FeatureSetCandidate],
    registry: FeatureRegistry,
    claim_index: dict[str, str] | None = None,
) -> FeatureSetVersion:
    """按快照组装特征集：过滤人工假设/非启用成员，空集拒绝生成。"""
    if not _VERSION_RE.fullmatch(version):
        raise FeatureDomainError("INVALID_FEATURE_SET_VERSION", f"版本号 {version!r} 非法")
    if not candidates:
        raise FeatureDomainError(FEATURE_NOT_ENABLED, "特征集成员不得为空")
    claims = claim_index or {}
    members: list[FeatureSetMember] = []
    excluded: list[ExcludedMember] = []
    for candidate in candidates:
        try:
            record = registry.get(candidate.feature_id, candidate.feature_version)
        except FeatureDomainError as exc:
            if exc.code != FEATURE_NOT_FOUND:
                raise
            raise FeatureDomainError(
                FEATURE_NOT_FOUND,
                f"因子 {candidate.feature_id}@{candidate.feature_version} 未注册",
                status=404,
            ) from exc
        if record.evidence_grade == "人工假设":
            excluded.append(ExcludedMember(
                candidate.feature_id, candidate.feature_version, "人工假设"
            ))
            continue
        if record.status != STATUS_ENABLED:
            excluded.append(ExcludedMember(
                candidate.feature_id, candidate.feature_version, "未启用"
            ))
            continue
        members.append(FeatureSetMember(
            feature_id=record.feature_id,
            feature_version=record.version,
            evidence_grade=record.evidence_grade,
            known_at_strategy=record.known_at_strategy,
            claim_id=candidate.claim_id or claims.get(record.feature_id),
            inherit_ref=candidate.inherit_ref,
        ))
    if not members:
        raise FeatureDomainError(
            FEATURE_NOT_ENABLED,
            "全部成员被门禁过滤，拒绝生成空特征集",
        )
    return FeatureSetVersion(
        feature_set_id=feature_set_id,
        tenant_id=tenant_id,
        version=version,
        snapshot_id=snapshot_id,
        members=tuple(members),
        excluded_members=tuple(excluded),
    )


def prediction_input_members(feature_set: FeatureSetVersion) -> tuple[FeatureSetMember, ...]:
    """预测输入二次确认：只返回证据等级与状态双合格的成员。"""
    return tuple(
        member for member in feature_set.members
        if is_prediction_eligible(
            evidence_grade=member.evidence_grade,
            status=STATUS_ENABLED,
        )
    )
