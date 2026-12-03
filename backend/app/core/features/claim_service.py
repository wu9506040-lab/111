"""原始区认领通道（施工图纸 §8.2.3 / §8.7 / §8.8）。

认领单是"原始区字段 → 已注册因子"的中间凭证：草稿态允许元数据不完整，
register 时强制走完整入场券校验（"允许分步填、不允许分步过闸"）。
未经人工确认的认领单不得产生 feature_id（§8.8 确认生效）。
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from backend.app.core.features.factor_registry import (
    FEATURE_NOT_FOUND,
    ILLEGAL_STATUS_TRANSITION,
    FeatureCard,
    FeatureDomainError,
    FeatureRegisterRequest,
    FeatureRecord,
    FeatureRegistry,
)

STATUS_DRAFT = "草稿"
STATUS_PENDING = "待确认"
STATUS_REGISTERED = "已注册"
STATUS_REJECTED = "已驳回"
REJECT_REASON_REQUIRED = "REJECT_REASON_REQUIRED"
CONFIRMATION_MISSING = "CONFIRMATION_MISSING"
CLAIM_NOT_FOUND = "CLAIM_NOT_FOUND"
FIELD_ALREADY_CLAIMED = "FIELD_ALREADY_CLAIMED"


@dataclass(frozen=True)
class FeatureClaim:
    """feature_claim 一行的领域表示。"""

    claim_id: str
    tenant_id: str
    ods_batch_id: str
    ods_object: str
    ods_field: str
    claimant: str
    claimed_at: str
    metadata_payload: dict[str, object]
    suggestion_state: str = "无建议"
    status: str = STATUS_DRAFT
    confirmation_ref: str | None = None
    confirmation_role: str | None = None
    reject_reason_code: str | None = None
    reject_reason_text: str | None = None
    result_feature_id: str | None = None
    audit_ref: str | None = None
    ai_suggestion: dict[str, object] | None = None
    created_at: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "claim_id": self.claim_id,
            "tenant_id": self.tenant_id,
            "ods_batch_id": self.ods_batch_id,
            "ods_object": self.ods_object,
            "ods_field": self.ods_field,
            "claimant": self.claimant,
            "claimed_at": self.claimed_at,
            "metadata_payload": dict(self.metadata_payload),
            "suggestion_state": self.suggestion_state,
            "status": self.status,
            "confirmation_ref": self.confirmation_ref,
            "confirmation_role": self.confirmation_role,
            "reject_reason_code": self.reject_reason_code,
            "reject_reason_text": self.reject_reason_text,
            "result_feature_id": self.result_feature_id,
            "audit_ref": self.audit_ref,
            "created_at": self.created_at,
        }


class ClaimStore:
    """认领单内存仓储；生产持久化由 007 的 feature_claim 表承载。"""

    def __init__(self) -> None:
        self._claims: dict[str, FeatureClaim] = {}

    def create(
        self,
        *,
        claim_id: str,
        tenant_id: str,
        ods_batch_id: str,
        ods_object: str,
        ods_field: str,
        claimant: str,
        claimed_at: str,
    ) -> FeatureClaim:
        """点【认领】生成草稿单；同字段在草稿/待确认态只允许一张。"""
        for claim in self._claims.values():
            if (claim.tenant_id == tenant_id
                    and claim.ods_batch_id == ods_batch_id
                    and claim.ods_object == ods_object
                    and claim.ods_field == ods_field
                    and claim.status in (STATUS_DRAFT, STATUS_PENDING)):
                raise FeatureDomainError(
                    FIELD_ALREADY_CLAIMED, f"{ods_object}.{ods_field} 已存在未结认领单", status=409
                )
        claim = FeatureClaim(
            claim_id=claim_id,
            tenant_id=tenant_id,
            ods_batch_id=ods_batch_id,
            ods_object=ods_object,
            ods_field=ods_field,
            claimant=claimant,
            claimed_at=claimed_at,
            metadata_payload={},
            created_at=claimed_at,
        )
        self._claims[claim_id] = claim
        return claim

    def get(self, claim_id: str) -> FeatureClaim:
        claim = self._claims.get(claim_id)
        if claim is None:
            raise FeatureDomainError(CLAIM_NOT_FOUND, f"认领单 {claim_id} 不存在", status=404)
        return claim

    def put(self, claim: FeatureClaim) -> FeatureClaim:
        self._claims[claim.claim_id] = claim
        return claim

    def all(self) -> tuple[FeatureClaim, ...]:
        return tuple(self._claims.values())

    def claim_index(self) -> dict[str, str]:
        """feature_id → claim_id，供特征集血缘展开使用。"""
        return {
            claim.result_feature_id: claim.claim_id
            for claim in self._claims.values()
            if claim.result_feature_id is not None
        }

    def reset(self) -> None:
        self._claims.clear()


def fill_metadata(claim: FeatureClaim, patch: dict[str, object]) -> FeatureClaim:
    """草稿态分批填元数据，不校验完整性（§8.7.3 接口 3）。"""
    if claim.status != STATUS_DRAFT:
        raise FeatureDomainError(
            ILLEGAL_STATUS_TRANSITION,
            f"{claim.status} 态不可修改元数据，仅草稿允许分步填写",
            status=409,
        )
    merged = dict(claim.metadata_payload)
    merged.update(patch)
    return replace(claim, metadata_payload=merged)


def reject_claim(claim: FeatureClaim, reason_code: str, reason_text: str) -> FeatureClaim:
    """驳回必须同时给理由码与理由文本，留痕 append-only（§8.8 驳回留痕）。"""
    if not reason_code or not reason_text:
        raise FeatureDomainError(REJECT_REASON_REQUIRED, "驳回必须填写理由码 + 理由文本")
    if claim.status not in (STATUS_DRAFT, STATUS_PENDING):
        raise FeatureDomainError(
            ILLEGAL_STATUS_TRANSITION,
            f"{claim.status} 态不可驳回",
            status=409,
        )
    return replace(
        claim,
        status=STATUS_REJECTED,
        reject_reason_code=reason_code,
        reject_reason_text=reason_text,
    )


def confirm_claim(
    claim: FeatureClaim, confirmation_ref: str, confirmation_role: str
) -> FeatureClaim:
    """人工确认生效：草稿 → 待确认；无确认引用不得进入注册闸。"""
    if not confirmation_ref:
        raise FeatureDomainError(CONFIRMATION_MISSING, "认领提交必须携带人工确认引用")
    if claim.status != STATUS_DRAFT:
        raise FeatureDomainError(
            ILLEGAL_STATUS_TRANSITION, f"{claim.status} → {STATUS_PENDING} 非法", status=409
        )
    return replace(
        claim,
        status=STATUS_PENDING,
        confirmation_ref=confirmation_ref,
        confirmation_role=confirmation_role,
    )


def register_claim(
    claim: FeatureClaim,
    *,
    registry: FeatureRegistry,
    feature_id: str,
    created_at: str,
    plugin_card: FeatureCard | None = None,
) -> tuple[FeatureClaim, FeatureRecord]:
    """走完整入场券校验并注册；成功后回填 result_feature_id，认领单归档只读。"""
    if claim.status != STATUS_PENDING:
        raise FeatureDomainError(
            ILLEGAL_STATUS_TRANSITION,
            f"仅 {STATUS_PENDING} 态可注册，当前 {claim.status}",
            status=409,
        )
    request = FeatureRegisterRequest.model_validate(claim.metadata_payload)
    record = registry.register(
        request,
        tenant_id=claim.tenant_id,
        feature_id=feature_id,
        created_at=created_at,
        plugin_card=plugin_card,
    )
    updated = replace(claim, status=STATUS_REGISTERED, result_feature_id=record.feature_id)
    return updated, record


def claim_lineage_ref(claim: FeatureClaim) -> dict[str, object]:
    """血缘展开用的原始批次定位三元组。"""
    if claim.result_feature_id is None:
        raise FeatureDomainError(FEATURE_NOT_FOUND, "未注册的认领单无可展开的因子")
    return {
        "claim_id": claim.claim_id,
        "ods_batch_id": claim.ods_batch_id,
        "ods_object": claim.ods_object,
        "ods_field": claim.ods_field,
        "confirmation_ref": claim.confirmation_ref,
    }
