"""M2 因子体系 API：注册表 / 认领 / 特征集 / 血缘 / 群模板。

权威源：施工图纸 §8.4 / §8.7.3 / §8.14.5；架构与编码约定 §3.3（{code,data,message}）。
本文件只导出 `router`，不注册到 main.py——路由装配由主理人统一完成。
错误码逐字复用核心域常量；缺 as_of 由本层抛 LEAK_GUARD_VIOLATION，
与 007 的 RLS 策略双层强制（决策 69）。
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from backend.app.core.contracts.requests import (
    LEAK_GUARD_VIOLATION,
    ContractViolation,
)
from backend.app.core.features.claim_service import (
    ClaimStore,
    confirm_claim,
    fill_metadata,
    reject_claim,
    register_claim,
)
from backend.app.core.features.factor_registry import (
    FeatureDomainError,
    FeatureRegisterRequest,
    FeatureRegistry,
)
from backend.app.core.features.feature_set import (
    FeatureSetCandidate,
    FeatureSetVersion,
    assemble_feature_set,
    prediction_input_members,
)
from backend.app.core.features.group_template import (
    ConfirmRequest,
    DemandGroup,
    GroupFactorTemplate,
    GroupSkuBinding,
    GroupTemplateConfig,
    TemplateFactorMember,
    confirm_group_template,
    confirm_outlier_sku,
    detect_outliers,
    make_template,
)
from backend.app.core.features.lineage import (
    PredictionPointRef,
    expand_lineage,
    hypothesis_member_count,
)

router = APIRouter()
TENANT_ID = "11111111-1111-1111-1111-111111111111"


@dataclass
class FeatureState:
    """领域内存态；生产持久化见 007 migration，仓储注入点在此集中。"""

    registry: FeatureRegistry = field(default_factory=FeatureRegistry)
    claims: ClaimStore = field(default_factory=ClaimStore)
    feature_sets: dict[str, FeatureSetVersion] = field(default_factory=dict)
    templates: dict[str, GroupFactorTemplate] = field(default_factory=dict)
    sku_bindings: dict[str, GroupSkuBinding] = field(default_factory=dict)
    groups: dict[str, DemandGroup] = field(default_factory=dict)
    templates_config: GroupTemplateConfig = field(default_factory=GroupTemplateConfig)

    def reset(self) -> None:
        self.registry.reset()
        self.claims.reset()
        self.feature_sets.clear()
        self.templates.clear()
        self.sku_bindings.clear()
        self.groups.clear()
        self.templates_config = GroupTemplateConfig()


_STATE = FeatureState()


def get_state() -> FeatureState:
    """测试与装配方可重置的单一状态入口。"""
    return _STATE


def wrap_response(code: str, data: object, message: str) -> dict[str, object]:
    return {"code": code, "data": data, "message": message}


def fail(exc: ContractViolation | FeatureDomainError) -> JSONResponse:
    """权威错误码 → 统一响应体，不自造同义码。"""
    return JSONResponse(
        status_code=getattr(exc, "status", 422),
        content=wrap_response(exc.code, None, exc.message),
    )


def parse_as_of(value: str | None) -> datetime:
    """as_of 必填无默认；缺失/naive/非法格式一律 LEAK_GUARD_VIOLATION。"""
    if not value:
        raise ContractViolation(
            LEAK_GUARD_VIOLATION,
            "as_of 必填无默认值：缺失视为防泄漏违规（施工图纸 §3.2.2）",
        )
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ContractViolation(LEAK_GUARD_VIOLATION, "as_of 必须是 ISO 8601 UTC 时间") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ContractViolation(LEAK_GUARD_VIOLATION, "as_of 必须是 aware datetime，禁止 naive")
    return parsed


class EnableRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    version: str
    confirmation_ref: str = Field(..., min_length=1)
    actor_role: str = Field(..., min_length=1)


class DisableRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    version: str
    reason: str = Field(..., min_length=1)
    actor_role: str = Field(..., min_length=1)


class EvidenceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    version: str
    new_grade: Literal["实证", "品类默认", "人工假设"]
    evidence_ref: str | None = None
    experiment_id: str | None = None


class FeatureSetCreateRequest(BaseModel):
    # 成员为领域 dataclass，需允许 dict → dataclass 的 Pydantic 还原。
    model_config = ConfigDict(extra="forbid")

    feature_set_id: str
    snapshot_id: str
    version: str = Field(..., pattern=r"^\d+\.\d+\.\d+$")
    members: list[FeatureSetCandidate]


class ClaimCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    claim_id: str
    ods_batch_id: str
    ods_object: str
    ods_field: str
    claimant: str
    claimed_at: str


class ClaimConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    confirmation_ref: str = Field(..., min_length=1)
    confirmation_role: str = Field(..., min_length=1)


class ClaimRejectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    reject_reason_code: str = Field(..., min_length=1)
    reject_reason_text: str = Field(..., min_length=1)


class ClaimRegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    feature_id: str
    created_at: str


class LineageExpandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    points: list[PredictionPointRef]


class DetectOutliersRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    sku_metrics: dict[str, dict[str, float]]


class TemplateCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template_id: str
    group_id: str
    version: str = Field(..., pattern=r"^\d+\.\d+\.\d+$")
    members: list[TemplateFactorMember]
    feature_set_id: str | None = None
    created_at: str


# ---------- 因子注册表（§8.4 #1–#7） ----------


@router.post("/v1/features/registry", response_model=None)
def register_feature(request: FeatureRegisterRequest) -> dict[str, object] | JSONResponse:
    try:
        record = get_state().registry.register(
            request,
            tenant_id=TENANT_ID,
            feature_id=request.semantic_name,
            created_at=request.confirmation_ref,
        )
    except FeatureDomainError as exc:
        return fail(exc)
    return wrap_response("OK", record.as_dict(), "")


@router.get("/v1/features/registry", response_model=None)
def list_features(
    semantic_name: str | None = None,
    status: str | None = None,
    evidence_grade: str | None = None,
    version: str | None = None,
) -> dict[str, object]:
    records = tuple(get_state().registry.all())
    filtered = [
        rec.as_dict() for rec in records
        if (semantic_name is None or rec.semantic_name == semantic_name)
        and (status is None or rec.status == status)
        and (evidence_grade is None or rec.evidence_grade == evidence_grade)
        and (version is None or rec.version == version)
    ]
    return wrap_response("OK", filtered, "")


@router.get("/v1/features/registry/{feature_id}", response_model=None)
def get_feature(feature_id: str, version: str | None = None) -> dict[str, object] | JSONResponse:
    try:
        return wrap_response("OK", get_state().registry.get(feature_id, version).as_dict(), "")
    except FeatureDomainError as exc:
        return fail(exc)


@router.post("/v1/features/registry/{feature_id}/enable", response_model=None)
def enable_feature(feature_id: str, request: EnableRequest) -> dict[str, object] | JSONResponse:
    try:
        record = get_state().registry.enable(
            feature_id, request.version, request.confirmation_ref, request.actor_role
        )
    except FeatureDomainError as exc:
        return fail(exc)
    return wrap_response("OK", record.as_dict(), "")


@router.post("/v1/features/registry/{feature_id}/disable", response_model=None)
def disable_feature(feature_id: str, request: DisableRequest) -> dict[str, object] | JSONResponse:
    try:
        record = get_state().registry.disable(
            feature_id, request.version, request.reason, request.actor_role
        )
    except FeatureDomainError as exc:
        return fail(exc)
    return wrap_response("OK", record.as_dict(), "")


@router.post("/v1/features/registry/{feature_id}/evidence", response_model=None)
def upgrade_evidence(feature_id: str, request: EvidenceRequest) -> dict[str, object] | JSONResponse:
    try:
        record = get_state().registry.upgrade_evidence(
            feature_id, request.version, request.new_grade, request.evidence_ref
        )
    except FeatureDomainError as exc:
        return fail(exc)
    except ContractViolation as exc:
        return fail(exc)
    return wrap_response("OK", record.as_dict(), "")


@router.get("/v1/features/registry/{feature_id}/versions", response_model=None)
def list_versions(feature_id: str) -> dict[str, object] | JSONResponse:
    return wrap_response(
        "OK", [rec.as_dict() for rec in get_state().registry.versions(feature_id)], ""
    )


# ---------- 认领通道（§8.7.3） ----------


@router.post("/v1/claims", response_model=None)
def create_claim(request: ClaimCreateRequest) -> dict[str, object] | JSONResponse:
    try:
        claim = get_state().claims.create(
            claim_id=request.claim_id,
            tenant_id=TENANT_ID,
            ods_batch_id=request.ods_batch_id,
            ods_object=request.ods_object,
            ods_field=request.ods_field,
            claimant=request.claimant,
            claimed_at=request.claimed_at,
        )
    except FeatureDomainError as exc:
        return fail(exc)
    return wrap_response("OK", claim.as_dict(), "")


@router.put("/v1/claims/{claim_id}/metadata", response_model=None)
def put_claim_metadata(claim_id: str, patch: dict[str, object]) -> dict[str, object] | JSONResponse:
    try:
        claim = fill_metadata(get_state().claims.get(claim_id), patch)
        get_state().claims.put(claim)
    except FeatureDomainError as exc:
        return fail(exc)
    return wrap_response("OK", claim.as_dict(), "")


@router.post("/v1/claims/{claim_id}/confirm", response_model=None)
def confirm_claim_api(
    claim_id: str, request: ClaimConfirmRequest
) -> dict[str, object] | JSONResponse:
    try:
        claim = confirm_claim(
            get_state().claims.get(claim_id), request.confirmation_ref, request.confirmation_role
        )
        get_state().claims.put(claim)
    except FeatureDomainError as exc:
        return fail(exc)
    return wrap_response("OK", claim.as_dict(), "")


@router.post("/v1/claims/{claim_id}/register", response_model=None)
def register_claim_api(
    claim_id: str, request: ClaimRegisterRequest
) -> dict[str, object] | JSONResponse:
    try:
        claim, record = register_claim(
            get_state().claims.get(claim_id),
            registry=get_state().registry,
            feature_id=request.feature_id,
            created_at=request.created_at,
        )
        get_state().claims.put(claim)
    except FeatureDomainError as exc:
        return fail(exc)
    except ContractViolation as exc:
        return fail(exc)
    return wrap_response("OK", {"claim": claim.as_dict(), "feature": record.as_dict()}, "")


@router.get("/v1/claims/{claim_id}", response_model=None)
def get_claim(claim_id: str) -> dict[str, object] | JSONResponse:
    try:
        return wrap_response("OK", get_state().claims.get(claim_id).as_dict(), "")
    except FeatureDomainError as exc:
        return fail(exc)


@router.post("/v1/claims/{claim_id}/reject", response_model=None)
def reject_claim_api(
    claim_id: str, request: ClaimRejectRequest
) -> dict[str, object] | JSONResponse:
    try:
        claim = reject_claim(
            get_state().claims.get(claim_id),
            request.reject_reason_code,
            request.reject_reason_text,
        )
        get_state().claims.put(claim)
    except FeatureDomainError as exc:
        return fail(exc)
    return wrap_response("OK", claim.as_dict(), "")


# ---------- 特征集 / 取值 / 血缘（§8.4 #8–#10） ----------


@router.post("/v1/features/featuresets", response_model=None)
def create_feature_set(request: FeatureSetCreateRequest) -> dict[str, object] | JSONResponse:
    state = get_state()
    try:
        feature_set = assemble_feature_set(
            feature_set_id=request.feature_set_id,
            tenant_id=TENANT_ID,
            version=request.version,
            snapshot_id=request.snapshot_id,
            candidates=tuple(request.members),
            registry=state.registry,
            claim_index=state.claims.claim_index(),
        )
    except FeatureDomainError as exc:
        return fail(exc)
    state.feature_sets[feature_set.feature_set_id] = feature_set
    data = feature_set.as_dict()
    data["hypothesis_prediction_member_count"] = hypothesis_member_count((feature_set,))
    return wrap_response("OK", data, "")


@router.get("/v1/features/featuresets/{feature_set_id}", response_model=None)
def get_feature_set(feature_set_id: str) -> dict[str, object] | JSONResponse:
    feature_set = get_state().feature_sets.get(feature_set_id)
    if feature_set is None:
        return fail(FeatureDomainError("FEATURE_SET_NOT_FOUND", "特征集不存在", status=404))
    return wrap_response("OK", feature_set.as_dict(), "")


@router.get("/v1/features/values", response_model=None)
def get_feature_values(
    as_of: str | None = Query(None),
    feature_set_id: str | None = Query(None),
) -> dict[str, object] | JSONResponse:
    """as_of 必填无默认；缺参即 LEAK_GUARD_VIOLATION，与 RLS 双层守门。"""
    try:
        boundary = parse_as_of(as_of)
        if not feature_set_id:
            raise ContractViolation("FEATURE_SET_NOT_FOUND", "feature_set_id 必填")
    except ContractViolation as exc:
        return fail(exc)
    feature_set = get_state().feature_sets.get(feature_set_id)
    if feature_set is None:
        return fail(FeatureDomainError("FEATURE_SET_NOT_FOUND", "特征集不存在", status=404))
    return wrap_response("OK", {
        "as_of": boundary.isoformat(),
        "feature_set_id": feature_set_id,
        "source": "v_feature_asof(p_as_of, p_feature_set_id)",
        "eligible_feature_ids": [
            member.feature_id for member in prediction_input_members(feature_set)
        ],
        "excluded_members": [item.as_dict() for item in feature_set.excluded_members],
        "materialized_store": "feature_value(DWD) / 007 RLS",
    }, "")


@router.post("/v1/features/lineage/expand", response_model=None)
def expand_lineage_api(request: LineageExpandRequest) -> dict[str, object]:
    state = get_state()
    expansion = expand_lineage(
        points=tuple(request.points),
        feature_sets=tuple(state.feature_sets.values()),
        claims={
            claim.claim_id: claim.as_dict() for claim in state.claims.all()
        },
    )
    return wrap_response("OK", expansion.as_dict(), "")


# ---------- 群模板（§8.14.5） ----------


@router.post("/v1/group-templates", response_model=None)
def create_group_template(request: TemplateCreateRequest) -> dict[str, object] | JSONResponse:
    state = get_state()
    group = state.groups.get(request.group_id)
    if group is None:
        return fail(FeatureDomainError("GROUP_NOT_FOUND", "需求分群不存在", status=404))
    try:
        template = make_template(
            template_id=request.template_id,
            tenant_id=TENANT_ID,
            group=group,
            version=request.version,
            members=tuple(request.members),
            created_at=request.created_at,
            feature_set_id=request.feature_set_id,
        )
    except ContractViolation as exc:
        return fail(exc)
    state.templates[template.template_id] = template
    return wrap_response("OK", template.as_dict(), "")


@router.get("/v1/group-templates/candidates", response_model=None)
def list_group_template_candidates(
    group_id: str | None = None,
    status: str | None = None,
) -> dict[str, object]:
    candidates = [
        template.as_dict() for template in get_state().templates.values()
        if (group_id is None or template.group_id == group_id)
        and (status is None or template.status == status)
    ]
    return wrap_response("OK", candidates, "")


@router.post("/v1/group-templates/{template_id}/confirm", response_model=None)
def confirm_group_template_api(
    template_id: str,
    request: ConfirmRequest,
    reviewer: str = Query(...),
    audit_ref: str = Query(...),
    reviewed_at: str = Query(...),
) -> dict[str, object] | JSONResponse:
    """一次确认覆盖群内全部非异类 SKU；三凭据由网关注入，不进请求体。"""
    state = get_state()
    template = state.templates.get(template_id)
    if template is None:
        return fail(FeatureDomainError("GROUP_TEMPLATE_NOT_FOUND", "群模板不存在", status=404))
    superseded = next(
        (
            item for item in state.templates.values()
            if item.tenant_id == template.tenant_id
            and item.group_id == template.group_id
            and item.status == "生效"
            and item.template_id != template_id
        ),
        None,
    )
    try:
        result = confirm_group_template(
            template=template,
            request=request,
            reviewer=reviewer,
            audit_ref=audit_ref,
            reviewed_at=reviewed_at,
            event_id=f"EVT-{template_id}",
            bindings=tuple(state.sku_bindings.values()),
            superseded=superseded,
        )
    except ContractViolation as exc:
        return fail(exc)
    state.templates[template_id] = result.template
    if result.superseded is not None:
        state.templates[result.superseded.template_id] = result.superseded
    for binding in result.bindings:
        state.sku_bindings[binding.sku_key] = binding
    return wrap_response("OK", result.as_dict(), "")


@router.post("/v1/group-templates/{template_id}/reject", response_model=None)
def reject_group_template_api(
    template_id: str,
    suggestion_id: str = Query(...),
    reject_reason_code: str = Query(...),
    reject_reason_text: str = Query(...),
) -> dict[str, object] | JSONResponse:
    state = get_state()
    template = state.templates.get(template_id)
    if template is None:
        return fail(FeatureDomainError("GROUP_TEMPLATE_NOT_FOUND", "群模板不存在", status=404))
    if not suggestion_id or not reject_reason_code or not reject_reason_text:
        return fail(ContractViolation("REJECT_REASON_REQUIRED", "驳回需建议ID + 理由码 + 文本"))
    rejected = replace(template, status="草稿", audit_ref=suggestion_id)
    state.templates[template_id] = rejected
    return wrap_response("OK", rejected.as_dict(), "")


@router.get("/v1/group-templates/{template_id}/outliers", response_model=None)
def get_outliers(
    template_id: str,
    threshold: float | None = None,
) -> dict[str, object] | JSONResponse:
    state = get_state()
    template = state.templates.get(template_id)
    if template is None:
        return fail(FeatureDomainError("GROUP_TEMPLATE_NOT_FOUND", "群模板不存在", status=404))
    default_limit = state.templates_config.outlier_deviation_threshold
    limit = threshold if threshold is not None else default_limit
    outliers = [
        binding.as_dict() for binding in state.sku_bindings.values()
        if binding.group_id == template.group_id
        and (
            binding.outlier_flag
            or (binding.deviation_score is not None and binding.deviation_score > limit)
        )
    ]
    return wrap_response("OK", outliers, "")


@router.post("/v1/group-skus/{sku_key}/outlier-confirm", response_model=None)
def confirm_outlier_api(
    sku_key: str,
    request: ConfirmRequest,
    reviewer: str = Query(...),
    audit_ref: str = Query(...),
    reviewed_at: str = Query(...),
) -> dict[str, object] | JSONResponse:
    state = get_state()
    binding = state.sku_bindings.get(sku_key)
    if binding is None:
        return fail(FeatureDomainError("GROUP_SKU_NOT_FOUND", "SKU 绑定不存在", status=404))
    template = state.templates.get(binding.template_id)
    members = tuple(template.factor_members) if template else ()
    try:
        updated, members = confirm_outlier_sku(
            binding=binding,
            request=request,
            factor_members=members,
            reviewer=reviewer,
            audit_ref=audit_ref,
            reviewed_at=reviewed_at,
        )
    except ContractViolation as exc:
        return fail(exc)
    state.sku_bindings[sku_key] = updated
    return wrap_response("OK", {
        "binding": updated.as_dict(),
        "factor_members": [member.as_dict() for member in members],
    }, "")


@router.post("/v1/group-templates/detect-outliers", response_model=None)
def detect_outliers_api(
    request: DetectOutliersRequest,
    group_id: str = Query(...),
    detected_at: str = Query(...),
) -> dict[str, object] | JSONResponse:
    """按画像基准重算群内异类；16 指标不足输出"证据不足"，不自动继承。"""
    state = get_state()
    group = state.groups.get(group_id)
    if group is None:
        return fail(FeatureDomainError("GROUP_NOT_FOUND", "需求分群不存在", status=404))
    updated = detect_outliers(
        bindings=tuple(
            binding for binding in state.sku_bindings.values()
            if binding.group_id == group_id
        ),
        groups=state.groups,
        sku_metrics=request.sku_metrics,
        config=state.templates_config,
        detected_at=detected_at,
    )
    for binding in updated:
        state.sku_bindings[binding.sku_key] = binding
    return wrap_response("OK", [binding.as_dict() for binding in updated], "")
