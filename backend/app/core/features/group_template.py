"""群模板：按群确认一次因子清单、异类 SKU 识别、版本化（施工图纸 §8.14）。

2 万 SKU / 200 群：确认对象是群模板而非 SKU（决策 116）。确认复用 §10.4.4
ConfirmRequest 与审核服务单一事务，三凭据由网关注入与审核服务生成，不接受
请求体传入（决策 88/119）。模板变更版本化，不回写历史 feature_set_id（决策 117）。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.app.core.contracts.requests import ContractViolation
from backend.app.core.features.evidence_guard import minimum_grade

CONFIRM_CONTRACT_INCOMPLETE = "CONFIRM_CONTRACT_INCOMPLETE"
GROUP_TEMPLATE_STATE_CONFLICT = "GROUP_TEMPLATE_STATE_CONFLICT"
GROUP_TEMPLATE_NOT_FOUND = "GROUP_TEMPLATE_NOT_FOUND"
OUTLIER_CONFIRM_REQUIRED = "OUTLIER_CONFIRM_REQUIRED"
REJECT_REASON_REQUIRED = "REJECT_REASON_REQUIRED"
ILLEGAL_GRADE_JUMP = "ILLEGAL_GRADE_JUMP"
OUTLIER_THRESHOLD_DEFAULT = 2.5

STATUS_DRAFT = "草稿"
STATUS_PENDING = "待审"
STATUS_EFFECTIVE = "生效"
STATUS_OBSOLETE = "失效"
REVIEW_INHERITED = "继承"
REVIEW_OUTLIER = "标红待单独确认"
REVIEW_CONFIRMED = "已单独确认"

INSUFFICIENT_EVIDENCE = "证据不足"


@dataclass(frozen=True)
class GroupTemplateConfig:
    """异类阈值可配置；变更须按 §12.5 留审计（决策 118）。"""

    outlier_deviation_threshold: float = OUTLIER_THRESHOLD_DEFAULT


@dataclass(frozen=True)
class GroupProfileBaseline:
    """画像版本对应的 16 指标 μ / σ / 权重；随 profile_version 同冻。"""

    profile_version: str
    means: dict[str, float] = field(default_factory=dict)
    stds: dict[str, float] = field(default_factory=dict)
    weights: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class DemandGroup:
    """meta.demand_group 一行；cluster_center 存 16 指标中心向量与标准差。"""

    group_id: str
    tenant_id: str
    category_key: str
    profile_version: str
    cluster_center: dict[str, object]
    member_count: int
    created_at: str = ""


@dataclass(frozen=True)
class TemplateFactorMember:
    """群模板因子成员快照；不另立因子定义（§8.14.2）。"""

    feature_id: str
    feature_version: str
    evidence_grade: str
    known_at_strategy: str

    def as_dict(self) -> dict[str, object]:
        return {
            "feature_id": self.feature_id,
            "feature_version": self.feature_version,
            "evidence_grade": self.evidence_grade,
            "known_at_strategy": self.known_at_strategy,
        }


@dataclass(frozen=True)
class GroupFactorTemplate:
    """meta.group_factor_template 一行一版；历史版本不删。"""

    template_id: str
    tenant_id: str
    group_id: str
    category_key: str
    version: str
    factor_members: tuple[TemplateFactorMember, ...]
    status: str
    evidence_grade: str
    created_at: str
    feature_set_id: str | None = None
    reviewer: str | None = None
    reviewed_at: str | None = None
    audit_ref: str | None = None
    supersedes_id: str | None = None
    updated_at: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "template_id": self.template_id,
            "tenant_id": self.tenant_id,
            "group_id": self.group_id,
            "category_key": self.category_key,
            "version": self.version,
            "feature_set_id": self.feature_set_id,
            "factor_members": [member.as_dict() for member in self.factor_members],
            "status": self.status,
            "evidence_grade": self.evidence_grade,
            "reviewer": self.reviewer,
            "reviewed_at": self.reviewed_at,
            "audit_ref": self.audit_ref,
            "supersedes_id": self.supersedes_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class GroupSkuBinding:
    """meta.group_sku_binding 一行：SKU → 群模板引用 + 异类判定。"""

    tenant_id: str
    sku_key: str
    group_id: str
    template_id: str
    profile_version: str
    deviation_score: float | None = None
    outlier_flag: bool = False
    outlier_reason: str | None = None
    detected_at: str | None = None
    review_state: str = REVIEW_INHERITED
    inherited_at: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "tenant_id": self.tenant_id,
            "sku_key": self.sku_key,
            "group_id": self.group_id,
            "template_id": self.template_id,
            "profile_version": self.profile_version,
            "deviation_score": self.deviation_score,
            "outlier_flag": self.outlier_flag,
            "outlier_reason": self.outlier_reason,
            "detected_at": self.detected_at,
            "review_state": self.review_state,
            "inherited_at": self.inherited_at,
        }


class ConfirmRequest(BaseModel):
    """§10.4.4 确认契约：三凭据不进请求体，缺理由/依据/业务引用即拒。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    reason: str = Field(..., min_length=8)
    evidence_ref: str = Field(..., min_length=1)
    expected_state: Literal["PENDING"] = "PENDING"
    amendments: tuple[dict[str, object], ...] = Field(default_factory=tuple)

    @model_validator(mode="before")
    @classmethod
    def _require_contract(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        missing = [
            name for name in ("reason", "evidence_ref", "expected_state")
            if name not in data
        ]
        if missing:
            raise ContractViolation(
                CONFIRM_CONTRACT_INCOMPLETE,
                f"确认契约缺项：{', '.join(missing)}（§10.4.4）",
            )
        return data


def baseline_from_group(group: DemandGroup) -> GroupProfileBaseline | None:
    """从 cluster_center JSONB 还原 16 指标基准；结构不全返回 None（证据不足）。"""
    center = group.cluster_center
    means = center.get("means")
    stds = center.get("stds")
    weights = center.get("weights")
    if not (
        isinstance(means, dict) and isinstance(stds, dict) and isinstance(weights, dict)
    ):
        return None
    return GroupProfileBaseline(
        profile_version=str(center.get("profile_version", group.profile_version)),
        means={str(key): float(value) for key, value in means.items()},
        stds={str(key): float(value) for key, value in stds.items()},
        weights={str(key): float(value) for key, value in weights.items()},
    )


def deviation_score(
    metrics: dict[str, float], baseline: GroupProfileBaseline
) -> float | None:
    """加权标准化距离；16 指标有缺失或 σ≤0 或权重和≠1 → 证据不足，不判异类。"""
    keys = set(baseline.means) | set(baseline.stds) | set(baseline.weights)
    if len(keys) != 16 or not keys <= set(metrics):
        return None
    weight_sum = sum(baseline.weights.values())
    if not math.isclose(weight_sum, 1.0, rel_tol=1e-6, abs_tol=1e-6):
        return None
    total = 0.0
    for key in sorted(keys):
        sigma = baseline.stds[key]
        if sigma <= 0:
            return None
        z = (metrics[key] - baseline.means[key]) / sigma
        total += baseline.weights[key] * z * z
    return math.sqrt(total)


def detect_outliers(
    *,
    bindings: tuple[GroupSkuBinding, ...] | list[GroupSkuBinding],
    groups: dict[str, DemandGroup],
    sku_metrics: dict[str, dict[str, float]],
    config: GroupTemplateConfig | None = None,
    detected_at: str = "",
) -> tuple[GroupSkuBinding, ...]:
    """按画像版本基准逐 SKU 判定；异常与证据不足都不自动继承。"""
    threshold = (config or GroupTemplateConfig()).outlier_deviation_threshold
    updated: list[GroupSkuBinding] = []
    for binding in bindings:
        group = groups.get(binding.group_id)
        baseline = baseline_from_group(group) if group is not None else None
        score = None
        reason: str | None = None
        if baseline is None or baseline.profile_version != binding.profile_version:
            reason = f"{INSUFFICIENT_EVIDENCE}：群画像基准缺失或版本不符"
        else:
            score = deviation_score(sku_metrics.get(binding.sku_key, {}), baseline)
            if score is None:
                reason = f"{INSUFFICIENT_EVIDENCE}：16 指标缺失或标准差为 0"
            elif score > threshold:
                reason = f"deviation_score={score:.4f} > threshold={threshold}"
        if reason is None:
            updated.append(replace(
                binding,
                deviation_score=score,
                outlier_flag=False,
                outlier_reason=None,
                detected_at=detected_at,
                review_state=REVIEW_INHERITED,
            ))
        elif reason.startswith(INSUFFICIENT_EVIDENCE):
            updated.append(replace(
                binding,
                deviation_score=None,
                outlier_flag=False,
                outlier_reason=reason,
                detected_at=detected_at,
                review_state=REVIEW_OUTLIER,
            ))
        else:
            updated.append(replace(
                binding,
                deviation_score=score,
                outlier_flag=True,
                outlier_reason=reason,
                detected_at=detected_at,
                review_state=REVIEW_OUTLIER,
            ))
    return tuple(updated)


def make_template(
    *,
    template_id: str,
    tenant_id: str,
    group: DemandGroup,
    version: str,
    members: tuple[TemplateFactorMember, ...] | list[TemplateFactorMember],
    created_at: str,
    feature_set_id: str | None = None,
) -> GroupFactorTemplate:
    """建草稿模板；证据等级取成员最低档，继承不升档（决策 75）。"""
    if not members:
        raise ContractViolation("EMPTY_FACTOR_MEMBERS", "群模板因子成员不得为空")
    grades = tuple(member.evidence_grade for member in members)
    return GroupFactorTemplate(
        template_id=template_id,
        tenant_id=tenant_id,
        group_id=group.group_id,
        category_key=group.category_key,
        version=version,
        factor_members=tuple(members),
        status=STATUS_DRAFT,
        evidence_grade=minimum_grade(grades),
        feature_set_id=feature_set_id,
        created_at=created_at,
        updated_at=created_at,
    )


@dataclass(frozen=True)
class ConfirmResult:
    """单一事务的产物：模板生效 + 批量绑定 + 旧版失效，三者一起提交。"""

    template: GroupFactorTemplate
    bindings: tuple[GroupSkuBinding, ...]
    superseded: GroupFactorTemplate | None
    affected_sku_count: int
    outlier_sku_count: int
    event_id: str

    def as_dict(self) -> dict[str, object]:
        return {
            "template": self.template.as_dict(),
            "affected_sku_count": self.affected_sku_count,
            "outlier_sku_count": self.outlier_sku_count,
            "superseded_template_id": (
                self.superseded.template_id if self.superseded else None
            ),
            "event_id": self.event_id,
        }


def _apply_amendments(
    members: tuple[TemplateFactorMember, ...], amendments: tuple[dict[str, object], ...]
) -> tuple[TemplateFactorMember, ...]:
    """修改确认：按 feature_id 替换成员；证据等级只降不升。"""
    result = list(members)
    for amendment in amendments:
        target = str(amendment.get("feature_id", ""))
        grade = str(amendment.get("evidence_grade", ""))
        index = next(
            (i for i, member in enumerate(result) if member.feature_id == target), None
        )
        if index is None:
            raise ContractViolation(CONFIRM_CONTRACT_INCOMPLETE, f"修改项 {target} 不在成员清单")
        old = result[index]
        # 继承不升档、实证不可逆降级（§8.14.7 #7 / §6.11）：修改确认不得改证据等级。
        if grade != old.evidence_grade:
            raise ContractViolation(
                ILLEGAL_GRADE_JUMP,
                f"群模板继承证据等级不得变更：{old.evidence_grade} → {grade}",
            )
        result[index] = TemplateFactorMember(
            feature_id=old.feature_id,
            feature_version=str(amendment.get("feature_version", old.feature_version)),
            evidence_grade=grade,
            known_at_strategy=str(amendment.get("known_at_strategy", old.known_at_strategy)),
        )
    return tuple(result)


def confirm_group_template(
    *,
    template: GroupFactorTemplate,
    request: ConfirmRequest,
    reviewer: str,
    audit_ref: str,
    reviewed_at: str,
    event_id: str,
    bindings: tuple[GroupSkuBinding, ...] | list[GroupSkuBinding],
    superseded: GroupFactorTemplate | None = None,
) -> ConfirmResult:
    """按群一次性确认：模板生效、旧版失效、非异类绑定批量换版（§8.14.5 接口 2）。"""
    if not reviewer or not audit_ref or not reviewed_at:
        raise ContractViolation(
            CONFIRM_CONTRACT_INCOMPLETE,
            "审核人 / 审计引用 / 审核时间由网关注入，缺一不得生效",
        )
    if template.status != STATUS_PENDING:
        raise ContractViolation(
            GROUP_TEMPLATE_STATE_CONFLICT,
            f"模板状态 {template.status}，期望 {STATUS_PENDING}",
        )
    members = _apply_amendments(template.factor_members, request.amendments)
    new_grade = minimum_grade(tuple(member.evidence_grade for member in members))
    effective = replace(
        template,
        factor_members=members,
        evidence_grade=new_grade,
        status=STATUS_EFFECTIVE,
        reviewer=reviewer,
        audit_ref=audit_ref,
        reviewed_at=reviewed_at,
        supersedes_id=superseded.template_id if superseded else None,
        updated_at=reviewed_at,
    )
    updated_bindings: list[GroupSkuBinding] = []
    affected = 0
    outliers = 0
    for binding in bindings:
        if binding.group_id != template.group_id:
            updated_bindings.append(binding)
            continue
        if binding.outlier_flag or binding.review_state != REVIEW_INHERITED:
            outliers += 1
            updated_bindings.append(binding)
            continue
        affected += 1
        updated_bindings.append(replace(
            binding, template_id=template.template_id, inherited_at=reviewed_at
        ))
    obsolete = replace(superseded, status=STATUS_OBSOLETE, updated_at=reviewed_at) \
        if superseded else None
    return ConfirmResult(
        template=effective,
        bindings=tuple(updated_bindings),
        superseded=obsolete,
        affected_sku_count=affected,
        outlier_sku_count=outliers,
        event_id=event_id,
    )


def confirm_outlier_sku(
    *,
    binding: GroupSkuBinding,
    request: ConfirmRequest,
    factor_members: tuple[TemplateFactorMember, ...] | list[TemplateFactorMember],
    reviewer: str,
    audit_ref: str,
    reviewed_at: str,
) -> tuple[GroupSkuBinding, tuple[TemplateFactorMember, ...]]:
    """异类 SKU 单独确认：不继承群模板，结果只作用于该 SKU。"""
    if not binding.outlier_flag and binding.review_state != REVIEW_OUTLIER:
        raise ContractViolation(
            OUTLIER_CONFIRM_REQUIRED, "该 SKU 未被标红，无需单独确认"
        )
    if not reviewer or not audit_ref or not request.evidence_ref or not factor_members:
        raise ContractViolation(
            OUTLIER_CONFIRM_REQUIRED, "异类确认需审核人、审计引用与因子清单"
        )
    return replace(
        binding,
        review_state=REVIEW_CONFIRMED,
        detected_at=reviewed_at,
    ), tuple(factor_members)


def history_feature_set_id(template: GroupFactorTemplate) -> str | None:
    """历史回测取当时冻结的 feature_set_id；模板变更不回写旧快照。"""
    return template.feature_set_id
