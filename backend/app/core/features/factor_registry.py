"""因子注册表与入场券（施工图纸 §8.2.1 / §8.3 / §8.4 / §8.5）。

注册表管"是什么、能不能用、凭什么信"，不执行计算；插件只声明 describe()，
二者通过 plugin_ref 与 FeatureCard 逐字段一致性校验绑定（决策 70）。
入场券校验同时落在 API 层（本文件 Pydantic + before/after validator）与 DB 层
（007 migration 的 CHECK），缺字段即拒、不产生任何行（决策 69）。
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.app.core.contracts.requests import ContractViolation
from backend.app.core.features.evidence_guard import (
    STATUS_DISABLED,
    STATUS_ENABLED,
    STATUS_PENDING,
    enforce_evidence,
    enforce_grade_transition,
)

# §8.3.4 / §11.1.2 权威错误码（逐字引用，不自造）
FEATURE_ADMISSION_INCOMPLETE = "FEATURE_ADMISSION_INCOMPLETE"
KNOWN_AT_STRATEGY_INVALID = "KNOWN_AT_STRATEGY_INVALID"
KNOWN_AT_APPROVAL_MISSING = "KNOWN_AT_APPROVAL_MISSING"
FEATURE_PLUGIN_MISMATCH = "FEATURE_PLUGIN_MISMATCH"
FEATURE_VERSION_CONFLICT = "FEATURE_VERSION_CONFLICT"
FEATURE_NOT_ENABLED = "FEATURE_NOT_ENABLED"
ILLEGAL_STATUS_TRANSITION = "ILLEGAL_STATUS_TRANSITION"
CONFIRMATION_MISSING = "CONFIRMATION_MISSING"
FEATURE_NOT_FOUND = "FEATURE_NOT_FOUND"

# §8.3.1 的 12 项入场券字段全集
ADMISSION_FIELDS: tuple[str, ...] = (
    "semantic_name",
    "definition",
    "source_system",
    "source_ref",
    "grain",
    "unit",
    "known_at_strategy",
    "coverage",
    "coverage_sample_n",
    "evidence_grade",
    "version",
    "plugin_ref",
)
# 请求模型另外要求展示名、归属角色与人工确认引用；缺一同样 fail-closed。
REQUIRED_FIELDS: tuple[str, ...] = ADMISSION_FIELDS + (
    "display_name",
    "owner_role",
    "confirmation_ref",
)
FORBIDDEN_STRATEGY = "ingest_at"


class FeatureDomainError(ValueError):
    """服务层拒绝：带权威错误码与 HTTP 状态，由 API 层映射响应。"""

    def __init__(self, code: str, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class FeatureRegisterRequest(BaseModel):
    """POST /v1/features/registry 入场券：extra=forbid，字段级 fail-closed。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    semantic_name: str = Field(..., pattern=r"^[a-z][a-z0-9_]{2,63}$")
    display_name: str = Field(..., min_length=1)
    definition: str = Field(..., min_length=10)
    source_system: str = Field(..., min_length=1)
    source_ref: str = Field(..., min_length=1)
    grain: Literal["SKU", "SKU×仓", "品类", "仓", "日", "周", "SKU×周", "仓×周"]
    unit: str = Field(..., min_length=1)
    known_at_strategy: Literal["event_time", "first_ingest", "business_declared"]
    coverage: float = Field(..., ge=0.0, le=1.0)
    coverage_sample_n: int = Field(..., ge=30)
    evidence_grade: Literal["实证", "品类默认", "人工假设"]
    evidence_ref: str | None = None
    version: str = Field(..., pattern=r"^\d+\.\d+\.\d+$")
    plugin_ref: str = Field(..., min_length=1)
    owner_role: str = Field(..., min_length=1)
    business_known_approval_ref: str | None = None
    confirmation_ref: str = Field(..., min_length=1)

    @model_validator(mode="before")
    @classmethod
    def _fail_closed(cls, data: object) -> object:
        """字段缺失与 ingest_at 在字段校验前拦截，保证结构化错误码。"""
        if not isinstance(data, dict):
            return data
        missing = [name for name in REQUIRED_FIELDS if name not in data]
        if missing:
            raise ContractViolation(
                FEATURE_ADMISSION_INCOMPLETE,
                f"入场券缺字段：{', '.join(missing)}；缺一不许注册（§8.3.1）",
            )
        if data.get("known_at_strategy") == FORBIDDEN_STRATEGY:
            raise ContractViolation(
                KNOWN_AT_STRATEGY_INVALID,
                "ingest_at 不得充当知识边界，API 与 DB 双层拒绝（§8.6.1）",
            )
        return data

    @model_validator(mode="after")
    def admission_rules(self) -> FeatureRegisterRequest:
        """实证引用、人工假设禁引用、business_declared 审批引用三道闸。"""
        enforce_evidence(self.evidence_grade, self.evidence_ref)
        if self.known_at_strategy == "business_declared" \
                and not self.business_known_approval_ref:
            raise ContractViolation(
                KNOWN_AT_APPROVAL_MISSING,
                "business_declared 必须携带 business_known_approval_ref（§3.2.3）",
            )
        return self


@dataclass(frozen=True)
class FeatureCard:
    """FeaturePlugin.describe() 的返回卡片；字段是入场券的子集（§8.5.1）。"""

    plugin_ref: str
    semantic_name: str
    grain: str
    unit: str
    known_at_strategy: str
    value_domain: dict[str, object] = field(default_factory=dict)


def check_plugin_card(request: FeatureRegisterRequest, card: FeatureCard) -> None:
    """逐字段比对 describe() 与入场券；不一致列出差异字段并拒绝。"""
    expected = {
        "plugin_ref": request.plugin_ref,
        "semantic_name": request.semantic_name,
        "grain": request.grain,
        "unit": request.unit,
        "known_at_strategy": request.known_at_strategy,
    }
    actual = {
        "plugin_ref": card.plugin_ref,
        "semantic_name": card.semantic_name,
        "grain": card.grain,
        "unit": card.unit,
        "known_at_strategy": card.known_at_strategy,
    }
    diffs = sorted(name for name in expected if expected[name] != actual[name])
    if diffs:
        raise FeatureDomainError(
            FEATURE_PLUGIN_MISMATCH,
            f"describe() 与入场券不一致：{', '.join(diffs)}",
        )


@dataclass(frozen=True)
class FeatureRecord:
    """feature_registry 一行的领域表示；历史版本不可删，append-only。"""

    feature_id: str
    tenant_id: str
    semantic_name: str
    display_name: str
    definition: str
    source_system: str
    source_ref: str
    grain: str
    unit: str
    known_at_strategy: str
    coverage: float
    coverage_sample_n: int
    evidence_grade: str
    version: str
    status: str
    plugin_ref: str
    owner_role: str
    confirmation_ref: str
    created_by: str
    created_at: str
    updated_at: str
    evidence_ref: str | None = None
    business_known_approval_ref: str | None = None
    value_domain: dict[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        """API 出参：12 项元数据 + 当前状态 + 证据等级 + 版本。"""
        return {
            "feature_id": self.feature_id,
            "tenant_id": self.tenant_id,
            "semantic_name": self.semantic_name,
            "display_name": self.display_name,
            "definition": self.definition,
            "source_system": self.source_system,
            "source_ref": self.source_ref,
            "grain": self.grain,
            "unit": self.unit,
            "known_at_strategy": self.known_at_strategy,
            "coverage": self.coverage,
            "coverage_sample_n": self.coverage_sample_n,
            "evidence_grade": self.evidence_grade,
            "evidence_ref": self.evidence_ref,
            "version": self.version,
            "status": self.status,
            "plugin_ref": self.plugin_ref,
            "owner_role": self.owner_role,
            "business_known_approval_ref": self.business_known_approval_ref,
            "confirmation_ref": self.confirmation_ref,
            "created_by": self.created_by,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "value_domain": dict(self.value_domain),
        }


class FeatureRegistry:
    """注册表内存仓储：生产持久化由 007 migration 承载，本类只守领域规则。"""

    def __init__(self) -> None:
        self._records: dict[tuple[str, str], FeatureRecord] = {}

    def register(
        self,
        request: FeatureRegisterRequest,
        *,
        tenant_id: str,
        feature_id: str,
        created_at: str,
        plugin_card: FeatureCard | None = None,
    ) -> FeatureRecord:
        """入场券校验通过后写 status=待确认；同租户同语义名同版本重复即 409。"""
        if plugin_card is not None:
            check_plugin_card(request, plugin_card)
        if any(
            rec.tenant_id == tenant_id
            and rec.semantic_name == request.semantic_name
            and rec.version == request.version
            for rec in self._records.values()
        ):
            raise FeatureDomainError(
                FEATURE_VERSION_CONFLICT,
                f"{request.semantic_name}@{request.version} 已存在，历史版本不可覆盖",
                status=409,
            )
        record = FeatureRecord(
            feature_id=feature_id,
            tenant_id=tenant_id,
            semantic_name=request.semantic_name,
            display_name=request.display_name,
            definition=request.definition,
            source_system=request.source_system,
            source_ref=request.source_ref,
            grain=request.grain,
            unit=request.unit,
            known_at_strategy=request.known_at_strategy,
            coverage=request.coverage,
            coverage_sample_n=request.coverage_sample_n,
            evidence_grade=request.evidence_grade,
            version=request.version,
            status=STATUS_PENDING,
            plugin_ref=request.plugin_ref,
            owner_role=request.owner_role,
            confirmation_ref=request.confirmation_ref,
            created_by=request.owner_role,
            created_at=created_at,
            updated_at=created_at,
            evidence_ref=request.evidence_ref,
            business_known_approval_ref=request.business_known_approval_ref,
        )
        self._records[(feature_id, request.version)] = record
        return record

    def get(self, feature_id: str, version: str | None = None) -> FeatureRecord:
        """不传 version 取最新启用版；找不到 404。"""
        candidates = [
            rec for rec in self._records.values()
            if rec.feature_id == feature_id and (version is None or rec.version == version)
        ]
        if not candidates:
            raise FeatureDomainError(
                FEATURE_NOT_FOUND, f"因子 {feature_id}@{version or 'latest'} 不存在", status=404
            )
        if version is None:
            enabled = [rec for rec in candidates if rec.status == STATUS_ENABLED]
            candidates = enabled or candidates
        return max(candidates, key=lambda rec: rec.version)

    def enable(
        self,
        feature_id: str,
        version: str,
        confirmation_ref: str,
        actor_role: str,  # noqa: ARG002 -- 审核人角色随事件落库，本域不改状态判定
    ) -> FeatureRecord:
        """待确认/停用 → 启用；确认引用缺失或非法跃迁一律拒绝。"""
        record = self.get(feature_id, version)
        if not confirmation_ref:
            raise FeatureDomainError(CONFIRMATION_MISSING, "启用必须携带人工确认引用")
        if record.status not in (STATUS_PENDING, STATUS_DISABLED):
            raise FeatureDomainError(
                ILLEGAL_STATUS_TRANSITION,
                f"{record.status} → {STATUS_ENABLED} 非法",
                status=409,
            )
        updated = replace(record, status=STATUS_ENABLED, confirmation_ref=confirmation_ref)
        self._records[(feature_id, version)] = updated
        return updated

    def disable(
        self, feature_id: str, version: str, reason: str, actor_role: str  # noqa: ARG002
    ) -> FeatureRecord:
        """启用 → 停用；理由写入事件，本域只改状态。"""
        record = self.get(feature_id, version)
        if record.status != STATUS_ENABLED:
            raise FeatureDomainError(
                ILLEGAL_STATUS_TRANSITION,
                f"{record.status} → {STATUS_DISABLED} 非法；理由={reason}",
                status=409,
            )
        self._records[(feature_id, version)] = replace(record, status=STATUS_DISABLED)
        return self._records[(feature_id, version)]

    def upgrade_evidence(
        self, feature_id: str, version: str, new_grade: str, evidence_ref: str | None
    ) -> FeatureRecord:
        """逐级单向升级；实证必须带真实实验引用，人工假设禁止带引用。"""
        record = self.get(feature_id, version)
        enforce_grade_transition(record.evidence_grade, new_grade)
        enforce_evidence(new_grade, evidence_ref)
        updated = replace(record, evidence_grade=new_grade, evidence_ref=evidence_ref)
        self._records[(feature_id, version)] = updated
        return updated

    def versions(self, feature_id: str) -> tuple[FeatureRecord, ...]:
        """全部历史版本（含证据等级与状态），按版本号排序。"""
        return tuple(sorted(
            (rec for rec in self._records.values() if rec.feature_id == feature_id),
            key=lambda rec: rec.version,
        ))

    def all(self) -> tuple[FeatureRecord, ...]:
        """注册表快照，供列表接口使用。"""
        return tuple(self._records.values())

    def reset(self) -> None:
        """仅测试期重置内存态，不影响生产仓储。"""
        self._records.clear()
