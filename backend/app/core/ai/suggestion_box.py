"""SDD-M2-AI-SPEC-§10.3/§10.4/§10.9：AI 建议箱与审核服务（唯一业务表写入入口）。

权威源：施工图纸 §10.1（建议箱唯一入口）、§10.4.4 确认契约、§10.4.5 统一事务、
§10.4.6 撤销补偿、§10.6.2 驳回即回流、§10.9 API 契约。
本模块用内存镜像模拟三表与事务语义；真实持久化由 009 migration 落地。
AI 生成凭据只有 INSERT 权；只有 role_ai_confirmer 能写业务表（T1）。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import Any, Literal, TypeVar, cast
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from backend.app.core.ai.credentials import (
    Credential,
    CredentialKind,
    Operation,
    assert_read_tool_call,
    authorize,
    require_scope,
)
from backend.app.core.ai.feedback_loop import (
    FeedbackStore,
    dedup_decision,
    make_feedback_record,
    payload_digest,
)
from backend.app.core.ai.four_scenarios import Scenario, validate_scenario_draft
from backend.app.core.ai.red_lines import (
    IDEMPOTENT_HIT,
    INSUFFICIENT_EVIDENCE,
    INVALID_TRANSITION,
    LEAK_GUARD_VIOLATION,
    NOT_FOUND,
    OK,
    PAYLOAD_SCHEMA_VIOLATION,
    AIError,
    reject_injected_fields,
    validate_evidence_refs,
    validate_payload_schema,
    validate_source_refs,
)
from backend.app.core.ai.review_state_machine import (
    Action,
    State,
    action_for_confirm,
    assert_expected_state,
    build_state_event,
    transition,
    validate_confirm_contract,
    validate_reject_contract,
    validate_revoke_contract,
)
from backend.app.core.ai.sla import (
    URGENCY_BY_SCENARIO,
    Urgency,
    alert_level,
    remaining_work_hours,
    sort_suggestions,
)


def now_utc() -> datetime:
    """服务端注入的 aware UTC 时间；不接受请求体自填（决策 88）。"""
    return datetime.now(timezone.utc)


_ModelT = TypeVar("_ModelT", bound=BaseModel)


def _as_model(model: type[_ModelT], data: Mapping[str, object]) -> _ModelT:
    """Pydantic extra=forbid 的 ValidationError → 权威码 PAYLOAD_SCHEMA_VIOLATION。"""
    try:
        return model.model_validate(dict(data))
    except ValidationError as exc:
        raise AIError(
            PAYLOAD_SCHEMA_VIOLATION, f"请求模型校验失败（extra=forbid）：{exc.errors()}"
        ) from exc


def parse_as_of(value: object, field: str = "as_of") -> datetime:
    """ISO 8601 → aware datetime；缺失 / naive 一律 LEAK_GUARD_VIOLATION。"""
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise AIError(LEAK_GUARD_VIOLATION, f"{field} 非法时间格式") from exc
    else:
        raise AIError(LEAK_GUARD_VIOLATION, f"{field} 必填且为 aware datetime")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise AIError(LEAK_GUARD_VIOLATION, f"{field} 禁止 naive datetime")
    return parsed


class SourceRef(BaseModel):
    """§10.8.2 来源定位：kind/ref/locator 齐全，可点开。"""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["mail", "ticket", "document", "metric", "explain"]
    ref: str = Field(min_length=1)
    locator: str = Field(min_length=1)


class GenerationRequest(BaseModel):
    """§10.8.2 结构化输出协议；extra=forbid 拒绝 tenant_id/审核字段注入。"""

    model_config = ConfigDict(extra="forbid")
    suggestion_type: Literal[
        "EVENT_EXTRACT", "FACTOR_CANDIDATE", "ATTRIBUTION_DRAFT", "DIAGNOSIS_CANDIDATE"
    ]
    payload: dict[str, Any]
    source_refs: list[SourceRef]
    evidence_refs: list[str] = Field(min_length=1)
    confidence: float = Field(ge=0.0, le=1.0)
    urgency: Urgency
    idempotency_key: str = Field(min_length=1)
    model_version: str = Field(min_length=1)
    model_provider: str = Field(min_length=1)
    prompt_template_version: str = Field(min_length=1)
    insufficient_evidence: bool = False
    insufficient_evidence_reason: str | None = None
    risk_flags: list[str] = Field(default_factory=list)
    as_of: str = Field(min_length=1)  # 必填无默认值

    @field_validator("evidence_refs")
    @classmethod
    def refs_not_blank(cls, values: list[str]) -> list[str]:
        if any(not value.strip() for value in values):
            raise ValueError("evidence_refs 不得为空字符串")
        return values


class ConfirmRequest(BaseModel):
    """§10.4.4 五必带中仅 reason/evidence_ref 由请求体传入，其余服务端生成。"""

    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=8)
    evidence_ref: str = Field(min_length=1)
    expected_state: Literal["PENDING"] = "PENDING"
    amendments: dict[str, Any] | None = None

    @field_validator("reason", "evidence_ref")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("字段不得为空白")
        return value


class RejectRequest(BaseModel):
    """§10.9.4 驳回：理由码 + 理由文本必填。"""

    model_config = ConfigDict(extra="forbid")
    reject_reason_code: str
    reject_reason_text: str = Field(min_length=1)

    @field_validator("reject_reason_text")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("驳回理由不得为空白")
        return value


class RevokeRequest(BaseModel):
    """§10.9.4 撤销：理由 + 目标业务引用必填。"""

    model_config = ConfigDict(extra="forbid")
    revoke_reason: str = Field(min_length=1)
    target_business_ref: str = Field(min_length=1)

    @field_validator("revoke_reason", "target_business_ref")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("字段不得为空白")
        return value


class SuggestionBox:
    """建议箱 + 审核服务：唯一的 AI→业务表入口，三凭据能力在此收口。"""

    def __init__(self) -> None:
        self._suggestions: dict[str, dict[str, Any]] = {}
        self._events: list[dict[str, object]] = []
        self._business_rows: list[dict[str, Any]] = []
        self._feedback = FeedbackStore()
        self._idem_index: dict[tuple[str, str], str] = {}

    # ---- 生成（role_ai_generator / ai:generate）----
    def generate(
        self,
        request: GenerationRequest | Mapping[str, object],
        *,
        tenant_id: str,
        credential: Credential,
    ) -> dict[str, object]:
        body = (
            request
            if isinstance(request, GenerationRequest)
            else _as_model(GenerationRequest, request)
        )
        authorize(credential, Operation.INSERT_SUGGESTION)
        assert_read_tool_call(credential, "get_event_asof", body.as_of)  # as_of 缺参即拒

        scenario = Scenario(body.suggestion_type)
        if body.urgency is not URGENCY_BY_SCENARIO[scenario]:
            raise AIError(
                PAYLOAD_SCHEMA_VIOLATION, "urgency 与场景 SLA 档位不一致（§10.10.1）"
            )
        validate_source_refs([ref.model_dump() for ref in body.source_refs])
        validate_evidence_refs(body.evidence_refs)
        validate_payload_schema(body.payload, insufficient_evidence=body.insufficient_evidence)
        validate_scenario_draft(
            scenario, body.payload, insufficient_evidence=body.insufficient_evidence
        )
        if body.insufficient_evidence and not body.insufficient_evidence_reason:
            raise AIError(INSUFFICIENT_EVIDENCE, "证据不足须给出 insufficient_evidence_reason")

        digest = payload_digest(body.payload, tenant_id)
        states = {
            sid: item["state"] for sid, item in self._suggestions.items()
        }
        if dedup_decision(
            digest=digest,
            suggestion_type=body.suggestion_type,
            tenant_id=tenant_id,
            store=self._feedback,
            states=states,
        ) == IDEMPOTENT_HIT:
            existing = next(
                (
                    item
                    for item in self._suggestions.values()
                    if item["tenant_id"] == tenant_id
                    and item["suggestion_type"] == body.suggestion_type
                    and payload_digest(item["payload"], tenant_id) == digest
                ),
                None,
            )
            return {
                "code": IDEMPOTENT_HIT,
                "data": {"suggestion_id": existing["suggestion_id"] if existing else None},
            }

        key = (tenant_id, body.idempotency_key)
        if key in self._idem_index:
            return {
                "code": IDEMPOTENT_HIT,
                "data": {"suggestion_id": self._idem_index[key]},
            }

        suggestion_id = str(uuid4())
        created = now_utc()
        record: dict[str, Any] = {
            "suggestion_id": suggestion_id,
            "tenant_id": tenant_id,
            "suggestion_type": body.suggestion_type,
            "payload": body.payload,
            "source_refs": [ref.model_dump() for ref in body.source_refs],
            "evidence_refs": body.evidence_refs,
            "model_version": body.model_version,
            "model_provider": body.model_provider,
            "prompt_template_version": body.prompt_template_version,
            "confidence": body.confidence,
            "urgency": body.urgency.value,
            "idempotency_key": body.idempotency_key,
            "generated_by": credential.db_role,
            "state": State.PENDING.value,
            "review_by": None,
            "review_at": None,
            "review_reason": None,
            "review_evidence_ref": None,
            "reject_reason_code": None,
            "reject_reason_text": None,
            "revoke_reason": None,
            "business_ref": None,
            "business_table": None,
            "audit_ref": suggestion_id,  # 生成列：等于 suggestion_id
            "insufficient_evidence": body.insufficient_evidence,
            "insufficient_evidence_reason": body.insufficient_evidence_reason,
            "risk_flags": body.risk_flags,
            "created_at": created,
            "updated_at": created,
        }
        self._suggestions[suggestion_id] = record
        self._idem_index[key] = suggestion_id
        self._events.append(
            build_state_event(
                suggestion_id=suggestion_id,
                action=Action.GENERATE,
                from_state=None,  # ∅→PENDING（§10.3.3 ck_ai_event_transition）
                actor=credential.db_role,
                actor_role="generator",
                reason=body.insufficient_evidence_reason,
                payload_after=body.payload,
            )
        )
        return {
            "code": INSUFFICIENT_EVIDENCE if body.insufficient_evidence else OK,
            "data": {
                "suggestion_id": suggestion_id,
                "state": State.PENDING.value,
                "sla_remaining": remaining_work_hours(created, body.urgency, now_utc()),
            },
        }

    # ---- 查询（role_ai_reviewer / ai:review）----
    def list_suggestions(
        self,
        *,
        tenant_id: str,
        credential: Credential,
        state: str | None = None,
        suggestion_type: str | None = None,
    ) -> list[dict[str, object]]:
        authorize(credential, Operation.SELECT_SUGGESTION)
        rows = [
            dict(item)
            for item in self._suggestions.values()
            if item["tenant_id"] == tenant_id
            and (state is None or item["state"] == state)
            and (suggestion_type is None or item["suggestion_type"] == suggestion_type)
            and (
                credential.kind is not CredentialKind.GENERATOR
                or item["generated_by"] == credential.db_role
            )
        ]
        result: list[dict[str, object]] = []
        for row in sort_suggestions(rows):
            created = cast(datetime, row["created_at"])
            urgency = Urgency(str(row["urgency"]))
            remaining = remaining_work_hours(created, urgency, now_utc())
            result.append(
                {
                    **row,
                    "sla_remaining": remaining,
                    "sla_alert": alert_level(remaining, urgency).value,
                }
            )
        return result

    def get_suggestion(
        self, suggestion_id: str, *, tenant_id: str, credential: Credential
    ) -> dict[str, object]:
        authorize(credential, Operation.SELECT_SUGGESTION)
        item = self._suggestions.get(suggestion_id)
        if item is None or item["tenant_id"] != tenant_id:
            raise AIError(NOT_FOUND, f"建议 {suggestion_id} 不存在")
        return {
            "data": dict(item),
            "history": self.history(
                suggestion_id, tenant_id=tenant_id, credential=credential
            ),
        }

    def history(
        self, suggestion_id: str, *, tenant_id: str, credential: Credential
    ) -> list[dict[str, object]]:
        authorize(credential, Operation.SELECT_SUGGESTION)
        self._require(suggestion_id, tenant_id)  # 越租户不可读轨迹
        return [
            dict(event)
            for event in self._events
            if event["suggestion_id"] == suggestion_id
        ]

    # ---- 确认（role_ai_confirmer / ai:confirm）----
    def confirm(
        self,
        suggestion_id: str,
        request: ConfirmRequest | Mapping[str, object],
        *,
        tenant_id: str,
        credential: Credential,
        review_by: str,
        review_at: datetime | None = None,
    ) -> dict[str, object]:
        require_scope(credential, "ai:confirm")
        authorize(credential, Operation.UPDATE_SUGGESTION_STATE)
        body = (
            request
            if isinstance(request, ConfirmRequest)
            else _as_model(ConfirmRequest, request)
        )
        item = self._require(suggestion_id, tenant_id)
        assert_expected_state(item["state"], body.expected_state)

        if body.amendments:
            reject_injected_fields(body.amendments, context="amendments")
        table = self._business_table(item["suggestion_type"])
        business_ref = f"{table}#{uuid4()}"
        contract = validate_confirm_contract(
            review_by=review_by,
            review_at=review_at or now_utc(),  # 服务端注入
            review_reason=body.reason,
            review_evidence_ref=body.evidence_ref,
            business_ref=business_ref,  # 审核服务同事务生成，不接受请求体传入
            business_table=table,
        )
        action = action_for_confirm(body.amendments)
        target = transition(item["state"], action)

        # 同一事务：业务表 INSERT（带 audit_ref）+ 状态回写 + 轨迹追加。
        authorize(
            credential,
            Operation.WRITE_BUSINESS_TABLE,
            table=table,
            columns={"audit_ref": item["audit_ref"]},
        )
        self._business_rows.append(
            {
                "business_ref": business_ref,
                "business_table": table,
                "audit_ref": item["audit_ref"],
                "suggestion_id": suggestion_id,
                "payload": dict(body.amendments or item["payload"]),
                "compensates": None,
                "created_at": now_utc(),
            }
        )
        before = dict(item["payload"])
        item.update(
            {
                "state": target.value,
                "review_by": contract.review_by,
                "review_at": contract.review_at,
                "review_reason": contract.review_reason,
                "review_evidence_ref": contract.review_evidence_ref,
                "business_ref": contract.business_ref,
                "business_table": contract.business_table,
                "updated_at": now_utc(),
            }
        )
        self._events.append(
            build_state_event(
                suggestion_id=suggestion_id,
                action=action,
                from_state=State.PENDING,
                actor=contract.review_by,
                actor_role="confirmer",
                reason=contract.review_reason,
                evidence_ref=contract.review_evidence_ref,
                business_ref=contract.business_ref,
                payload_before=before,
                payload_after=dict(item["payload"]),
            )
        )
        return {
            "code": OK,
            "data": {
                "state": target.value,
                "business_ref": contract.business_ref,
                "business_table": contract.business_table,
            },
        }

    # ---- 驳回（role_ai_reviewer / ai:review）----
    def reject(
        self,
        suggestion_id: str,
        request: RejectRequest | Mapping[str, object],
        *,
        tenant_id: str,
        credential: Credential,
        review_by: str,
    ) -> dict[str, object]:
        require_scope(credential, "ai:review")
        authorize(credential, Operation.INSERT_FEEDBACK)
        body = (
            request
            if isinstance(request, RejectRequest)
            else _as_model(RejectRequest, request)
        )
        item = self._require(suggestion_id, tenant_id)
        assert_expected_state(item["state"], State.PENDING)
        validate_reject_contract(body.reject_reason_code, body.reject_reason_text)
        target = transition(item["state"], Action.REJECT)
        feedback = make_feedback_record(
            tenant_id=tenant_id,
            suggestion_id=suggestion_id,
            suggestion_type=item["suggestion_type"],
            reject_reason_code=body.reject_reason_code,
            reject_reason_text=body.reject_reason_text,
            payload=item["payload"],
            source_refs=item["source_refs"],
            review_by=review_by,
            feedback_id=str(uuid4()),
            created_at=now_utc(),
        )
        self._feedback.append(feedback)
        item.update(
            {
                "state": target.value,
                "review_by": review_by,
                "review_at": now_utc(),
                "reject_reason_code": body.reject_reason_code,
                "reject_reason_text": body.reject_reason_text,
                "updated_at": now_utc(),
            }
        )
        self._events.append(
            build_state_event(
                suggestion_id=suggestion_id,
                action=Action.REJECT,
                from_state=State.PENDING,
                actor=review_by,
                actor_role="reviewer",
                reason=body.reject_reason_text,
                payload_after=dict(item["payload"]),
            )
        )
        return {
            "code": OK,
            "data": {"state": target.value, "feedback_id": feedback.feedback_id},
        }

    # ---- 撤销（role_ai_confirmer / ai:confirm）----
    def revoke(
        self,
        suggestion_id: str,
        request: RevokeRequest | Mapping[str, object],
        *,
        tenant_id: str,
        credential: Credential,
    ) -> dict[str, object]:
        require_scope(credential, "ai:confirm")
        authorize(credential, Operation.UPDATE_SUGGESTION_STATE)
        body = (
            request
            if isinstance(request, RevokeRequest)
            else _as_model(RevokeRequest, request)
        )
        item = self._require(suggestion_id, tenant_id)
        old_state = State(item["state"])
        if old_state not in {State.CONFIRMED, State.MODIFIED_CONFIRMED}:
            raise AIError(
                INVALID_TRANSITION, "只有已确认建议可撤销（§10.4.3 / T9）"
            )
        validate_revoke_contract(body.revoke_reason)
        affected = [
            row for row in self._business_rows if row["audit_ref"] == item["audit_ref"]
        ]
        compensation_refs: list[str] = []
        for row in affected:  # 补偿写入：追加标记行，不物理删除
            ref = f"compensation#{uuid4()}"
            self._business_rows.append(
                {
                    "business_ref": ref,
                    "business_table": row["business_table"],
                    "audit_ref": item["audit_ref"],
                    "suggestion_id": suggestion_id,
                    "payload": dict(row["payload"]),
                    "compensates": row["business_ref"],
                    "created_at": now_utc(),
                }
            )
            compensation_refs.append(ref)
        target = transition(item["state"], Action.REVOKE)
        item.update(
            {"state": target.value, "revoke_reason": body.revoke_reason, "updated_at": now_utc()}
        )
        self._events.append(
            build_state_event(
                suggestion_id=suggestion_id,
                action=Action.REVOKE,
                from_state=old_state,
                actor=credential.db_role,
                actor_role="confirmer",
                reason=body.revoke_reason,
                business_ref=body.target_business_ref,
                payload_before=dict(item["payload"]),
                payload_after=dict(item["payload"]),
            )
        )
        return {
            "code": OK,
            "data": {
                "state": target.value,
                "compensation_ref": compensation_refs[0] if compensation_refs else None,
                "affected_rows": len(affected),
            },
        }

    # ---- 内部工具 ----
    def _require(self, suggestion_id: str, tenant_id: str) -> dict[str, Any]:
        item = self._suggestions.get(suggestion_id)
        if item is None or item["tenant_id"] != tenant_id:
            raise AIError(NOT_FOUND, f"建议 {suggestion_id} 不存在")
        return item

    @staticmethod
    def _business_table(suggestion_type: str) -> str:
        return {
            "EVENT_EXTRACT": "std.event",
            "FACTOR_CANDIDATE": "meta.feature_claim",
            "ATTRIBUTION_DRAFT": "dm.attribution_card",
            "DIAGNOSIS_CANDIDATE": "dm.diagnosis",
        }[suggestion_type]

    @property
    def feedback_store(self) -> FeedbackStore:
        """只读反馈仓句柄：供 GET /feedback 与生成上下文拉取（append-only 无写接口）。"""
        return self._feedback

    def business_rows(self, *, audit_ref: str | None = None) -> Sequence[dict[str, Any]]:
        """只读快照：供双向引用 / 撤销反查验证（1 跳内定位）。"""
        return tuple(
            dict(row)
            for row in self._business_rows
            if audit_ref is None or row["audit_ref"] == audit_ref
        )


__all__ = [
    "ConfirmRequest",
    "GenerationRequest",
    "RejectRequest",
    "RevokeRequest",
    "SourceRef",
    "SuggestionBox",
    "now_utc",
    "parse_as_of",
]
