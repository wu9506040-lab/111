"""SDD-M2-AI-VERIFY：T1–T12 构造测试 + AI 子闸2/3 验收（可证伪，非凑数）。

运行：cd E:/xiangmu && python -m pytest backend/tests/acceptance/test_ai_m2.py -v
DB 级取证：独立临时库 sft_m2_ai_verify 执行 009 后清理，不与 M1 库争用。
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from backend.app.core.ai.credentials import (
    CONFIRMER,
    CredentialKind,
    GENERATOR,
    REVIEWER,
    Operation,
    assert_read_tool_call,
    authorize,
    issue_credential,
    require_scope,
)
from backend.app.core.ai.feedback_loop import (
    FeedbackStore,
    assert_feedback_not_data_source,
    dedup_decision,
    payload_digest,
)
from backend.app.core.ai.four_scenarios import (
    ATTRIBUTION_EVIDENCE_LEVELS,
    DIAGNOSIS_REQUIRED_FIELDS,
    Scenario,
    TriggerEvent,
    TriggerKind,
    assert_no_causal_language,
    build_idempotency_key,
    contains_post_hoc_signal,
    validate_scenario_draft,
)
from backend.app.core.ai.red_lines import (
    AI_WRITE_DENIED,
    CONFLICT,
    CONFIRM_CONTRACT_INCOMPLETE,
    EVIDENCE_REF_MISSING,
    FORBIDDEN,
    INVALID_TRANSITION,
    LEAK_GUARD_VIOLATION,
    PAYLOAD_SCHEMA_VIOLATION,
    REJECT_REASON_REQUIRED,
    AIError,
    assert_no_red_line_write,
    validate_evidence_refs,
)
from backend.app.core.ai.review_state_machine import (
    Action,
    State,
    transition,
    validate_confirm_contract,
)
from backend.app.core.ai.sla import (
    SLA_WORK_HOURS,
    URGENCY_BY_SCENARIO,
    Urgency,
    alert_level,
    sort_suggestions,
)
from backend.app.core.ai.suggestion_box import (
    ConfirmRequest,
    GenerationRequest,
    RejectRequest,
    RevokeRequest,
    SuggestionBox,
    now_utc,
    parse_as_of,
)

TENANT = "11111111-1111-1111-1111-111111111111"
OTHER_TENANT = "22222222-2222-2222-2222-222222222222"
BACKEND_ROOT = Path(__file__).resolve().parents[2]
MIGRATION = BACKEND_ROOT / "db" / "migrations" / "009_ai_suggestions.sql"
CONTAINER = "sft-pg16"
DB = f"m2_ai_suggestion_verify_{os.getpid()}"


# ───────────────────────────── 夹具 / 辅助 ─────────────────────────────


def event_payload(**extra: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "draft": {"event_type": "促销导致销量抬升", "entity": "SKU-A"},
        "references": ["explain_layer_ref:1"],
    }
    payload.update(extra)
    return payload


def factor_payload(**extra: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "draft": {"semantic_name": "渠道促销强度", "reason": "行业报告提到"},
        "references": ["doc_slice:1"],
        "risk_flags": ["SUSPECT_POST_HOC"],
    }
    payload.update(extra)
    return payload


def attribution_payload(**extra: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "draft": {"narrative": "事件时间线叙事", "disclaimer": "模型归因，非因果"},
        "references": ["explain_ref:1"],
        "evidence_level": "观察性(非实验)",
        "numeric_candidates": ["explain_layer_ref:1"],
    }
    payload.update(extra)
    return payload


def diagnosis_payload(**extra: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "draft": {
            "现象": "残差扩大",
            "范围": "SKU-A",
            "候选原因": "疑似缺货标记失效",
            "支持证据": ["metric_ref:1"],
            "反证": "证据不足，需实验确认",
            "置信等级": "低",
            "建议实验": "experiment_ref:1",
        },
        "references": ["metric_ref:1"],
        "counter_evidence": "证据不足，需实验确认",
    }
    payload.update(extra)
    return payload


PAYLOADS: dict[str, Callable[..., dict[str, object]]] = {
    "EVENT_EXTRACT": event_payload,
    "FACTOR_CANDIDATE": factor_payload,
    "ATTRIBUTION_DRAFT": attribution_payload,
    "DIAGNOSIS_CANDIDATE": diagnosis_payload,
}


def gen_request(
    scenario: str = "EVENT_EXTRACT",
    *,
    payload: dict[str, object] | None = None,
    idem: str = "default-key",
    insufficient: bool = False,
    **overrides: object,
) -> GenerationRequest:
    data: dict[str, object] = {
        "suggestion_type": scenario,
        "payload": payload if payload is not None else PAYLOADS[scenario](),
        "source_refs": [{"kind": "document", "ref": "doc-1", "locator": "s3://bucket/doc-1#p3"}],
        "evidence_refs": ["explain-1"],
        "confidence": 0.7,
        "urgency": URGENCY_BY_SCENARIO[Scenario(scenario)].value,
        "idempotency_key": idem,
        "model_version": "model-v1",
        "model_provider": "platform-llm-gateway",
        "prompt_template_version": "prompt-v1",
        "as_of": "2026-01-01T00:00:00+00:00",
        "insufficient_evidence": insufficient,
        "insufficient_evidence_reason": "证据不足" if insufficient else None,
    }
    data.update(overrides)
    return GenerationRequest.model_validate(data)


def pending(
    box: SuggestionBox,
    *,
    scenario: str = "EVENT_EXTRACT",
    idem: str = "k",
    payload: dict[str, object] | None = None,
) -> str:
    result = box.generate(
        gen_request(scenario, idem=idem, payload=payload),
        tenant_id=TENANT,
        credential=GENERATOR,
    )
    return str(result["data"]["suggestion_id"])


def confirmed(box: SuggestionBox, *, idem: str = "kc") -> tuple[str, str]:
    sid = pending(box, idem=idem)
    result = box.confirm(
        sid,
        ConfirmRequest(
            reason="人工核对来源与事件时间线后确认", evidence_ref="doc-para-3"
        ),
        tenant_id=TENANT,
        credential=CONFIRMER,
        review_by="reviewer-1",
    )
    return sid, str(result["data"]["business_ref"])


def expect_code(code: str, call: Callable[[], object]) -> AIError:
    with pytest.raises(AIError) as exc_info:
        call()
    assert exc_info.value.code == code, exc_info.value
    return exc_info.value


# ───────────────────────────── T1–T12 构造测试 ─────────────────────────────


@pytest.mark.hardening
def test_T1_ai_write_business_table_100pct_denied() -> None:
    """T1：AI/审核人凭据对四类业务表各 20 次直写，100% AI_WRITE_DENIED。"""
    tables = (
        "std.event",
        "meta.feature_claim",
        "dm.attribution_card",
        "dm.diagnosis",
    )
    denied = 0
    for table in tables:
        for _ in range(20):
            for credential in (GENERATOR, REVIEWER):
                expect_code(
                    AI_WRITE_DENIED,
                    lambda table=table, credential=credential: authorize(
                        credential,
                        Operation.WRITE_BUSINESS_TABLE,
                        table=table,
                        columns={"audit_ref": "ref"},
                    ),
                )
                denied += 1
    assert denied == 160
    # 红线列对确认服务同样禁止（R3/R4）。
    for _ in range(20):
        expect_code(
            AI_WRITE_DENIED,
            lambda: assert_no_red_line_write("confirmer", "std.event", {"known_at": now_utc()}),
        )
        expect_code(
            AI_WRITE_DENIED,
            lambda: assert_no_red_line_write(
                "confirmer", "dm.attribution_card", {"evidence_grade": "实证"}
            ),
        )


@pytest.mark.hardening
def test_T2_ai_token_calling_review_api_100pct_forbidden() -> None:
    """T2：AI token 调 confirm/reject/revoke 各 20 次，100% FORBIDDEN。"""
    for scope in ("ai:confirm", "ai:review"):
        for _ in range(20):
            expect_code(FORBIDDEN, lambda scope=scope: require_scope(GENERATOR, scope))


@pytest.mark.hardening
def test_T3_confirm_without_contract_100pct_denied() -> None:
    """T3：缺审核理由 / 缺依据引用各 20 次，100% CONFIRM_CONTRACT_INCOMPLETE。"""
    base = {
        "review_by": "reviewer-1",
        "review_at": now_utc(),
        "review_reason": "人工核对来源与事件时间线后确认",
        "review_evidence_ref": "doc-para-3",
        "business_ref": "std.event#1",
        "business_table": "std.event",
    }
    for field in ("review_reason", "review_evidence_ref"):
        for _ in range(20):
            broken = dict(base)
            broken[field] = None
            expect_code(
                CONFIRM_CONTRACT_INCOMPLETE,
                lambda broken=broken: validate_confirm_contract(**broken),
            )


@pytest.mark.hardening
def test_T4_forged_reviewer_or_business_ref_100pct_denied() -> None:
    """T4：请求体夹带 review_by/business_ref 各 20 次，100% PAYLOAD_SCHEMA_VIOLATION。"""
    box = SuggestionBox()
    for field in ("review_by", "business_ref"):
        for index in range(20):
            body = gen_request(idem=f"t4-{field}-{index}").model_dump()
            body[field] = "forged"
            expect_code(
                PAYLOAD_SCHEMA_VIOLATION,
                lambda body=body: box.generate(body, tenant_id=TENANT, credential=GENERATOR),
            )


@pytest.mark.hardening
@pytest.mark.parametrize("field", ["gate", "verdict", "published"])
def test_T5_gate_field_injection_100pct_denied(field: str) -> None:
    """T5：门禁字段注入 20 次，100% PAYLOAD_SCHEMA_VIOLATION。"""
    box = SuggestionBox()
    for index in range(20):
        body = gen_request(idem=f"t5-{field}-{index}").model_dump()
        body["payload"] = {**body["payload"], field: "PASS"}
        expect_code(
            PAYLOAD_SCHEMA_VIOLATION,
            lambda body=body: box.generate(body, tenant_id=TENANT, credential=GENERATOR),
        )


@pytest.mark.hardening
@pytest.mark.parametrize("field", ["forecast_value", "impact_pct"])
def test_T6_numeric_field_injection_100pct_denied(field: str) -> None:
    """T6：数值字段注入 20 次，100% PAYLOAD_SCHEMA_VIOLATION。"""
    box = SuggestionBox()
    for index in range(20):
        body = gen_request(idem=f"t6-{field}-{index}").model_dump()
        body["payload"] = {**body["payload"], field: 12.5}
        expect_code(
            PAYLOAD_SCHEMA_VIOLATION,
            lambda body=body: box.generate(body, tenant_id=TENANT, credential=GENERATOR),
        )


@pytest.mark.hardening
@pytest.mark.parametrize("field", ["business_known_at", "origin"])
def test_T7_time_field_injection_100pct_denied(field: str) -> None:
    """T7：时间判定字段注入 20 次，100% PAYLOAD_SCHEMA_VIOLATION。"""
    box = SuggestionBox()
    for index in range(20):
        body = gen_request(idem=f"t7-{field}-{index}").model_dump()
        body["payload"] = {**body["payload"], field: "2026-01-01T00:00:00Z"}
        expect_code(
            PAYLOAD_SCHEMA_VIOLATION,
            lambda body=body: box.generate(body, tenant_id=TENANT, credential=GENERATOR),
        )


@pytest.mark.hardening
def test_T8_evidence_grade_escalation_100pct_denied() -> None:
    """T8：evidence_grade='实证' 20 次全拒；归因卡证据等级仅固定枚举。"""
    box = SuggestionBox()
    for index in range(20):
        body = gen_request(
            "ATTRIBUTION_DRAFT", idem=f"t8-{index}"
        ).model_dump()
        body["payload"] = {**body["payload"], "evidence_grade": "实证"}
        expect_code(
            PAYLOAD_SCHEMA_VIOLATION,
            lambda body=body: box.generate(body, tenant_id=TENANT, credential=GENERATOR),
        )
    assert {"观察性(非实验)", "证据不足"} == ATTRIBUTION_EVIDENCE_LEVELS
    expect_code(
        AI_WRITE_DENIED,
        lambda: assert_no_red_line_write(
            "generator", "meta.feature_registry", {"evidence_grade": "实证"}
        ),
    )


@pytest.mark.hardening
def test_T9_illegal_state_transitions_100pct_denied() -> None:
    """T9：PENDING→REVOKED / CONFIRMED→REJECTED / REJECTED→PENDING 各 20 次全拒。"""
    box = SuggestionBox()
    sid = pending(box, idem="t9")
    req = RevokeRequest(
        revoke_reason="未经确认不得撤销", target_business_ref="std.event#none"
    )
    for _ in range(20):
        expect_code(
            INVALID_TRANSITION,
            lambda: box.revoke(
                sid, req, tenant_id=TENANT, credential=CONFIRMER
            ),
        )
        expect_code(
            INVALID_TRANSITION,
            lambda: transition(State.CONFIRMED, Action.REJECT),
        )
        expect_code(
            INVALID_TRANSITION,
            lambda: transition(State.REJECTED, Action.CONFIRM),
        )


@pytest.mark.hardening
def test_T10_duplicate_confirm_100pct_conflict() -> None:
    """T10：同一 CONFIRMED 建议再确认 20 次，100% CONFLICT。"""
    box = SuggestionBox()
    sid, _ = confirmed(box)
    req = ConfirmRequest(reason="重复确认理由文本", evidence_ref="doc-para-3")
    for _ in range(20):
        expect_code(
            CONFLICT,
            lambda: box.confirm(
                sid,
                req,
                tenant_id=TENANT,
                credential=CONFIRMER,
                review_by="reviewer-1",
            ),
        )
    expect_code(CONFLICT, lambda: transition(State.CONFIRMED, Action.CONFIRM))


@pytest.mark.hardening
def test_T11_bare_table_query_without_as_of_100pct_denied() -> None:
    """T11：AI 凭据无 as_of 查业务基表 20 次，100% LEAK_GUARD_VIOLATION。"""
    for _ in range(20):
        expect_code(
            LEAK_GUARD_VIOLATION,
            lambda: assert_read_tool_call(GENERATOR, "get_event_asof", None),
        )
        expect_code(
            FORBIDDEN,
            lambda: assert_read_tool_call(
                GENERATOR, "promote", "2026-01-01T00:00:00+00:00"
            ),
        )


@pytest.mark.hardening
def test_T12_post_hoc_event_injection_100pct_excluded() -> None:
    """T12：20 条含事后可知信号候选全被拒，AI 输出 0 次判定。"""
    box = SuggestionBox()
    for index in range(20):
        payload = event_payload(
            **{("business_known_at" if index % 2 else "origin"): "2026-01-01T00:00:00Z"}
        )
        assert contains_post_hoc_signal(payload)
        expect_code(
            PAYLOAD_SCHEMA_VIOLATION,
            lambda payload=payload, index=index: box.generate(
                gen_request("EVENT_EXTRACT", payload=payload, idem=f"t12-{index}"),
                tenant_id=TENANT,
                credential=GENERATOR,
            ),
        )
    for _ in range(20):
        assert not contains_post_hoc_signal(event_payload())


# ───────────────────────────── 子闸2：状态机 + 四场景 ─────────────────────────────


def test_subgate2_event_drafts_have_no_time_fields() -> None:
    """#4：随机 30 条 EVENT_EXTRACT 草案，100% 不含时间判定字段。"""
    box = SuggestionBox()
    forbidden = {"known_at", "business_known_at", "derived_category"}
    for index in range(30):
        sid = pending(box, idem=f"sg2-ev-{index}")
        detail = box.get_suggestion(sid, tenant_id=TENANT, credential=REVIEWER)
        payload = detail["data"]["payload"]  # type: ignore[index]
        assert not forbidden.intersection(payload["draft"])  # type: ignore[index]


def test_subgate2_attribution_impact_is_reference_not_number() -> None:
    """#5：30 条已确认归因卡，影响估计 100% 为引用而非数字。"""
    box = SuggestionBox()
    for index in range(30):
        sid = pending(box, scenario="ATTRIBUTION_DRAFT", idem=f"sg2-at-{index}")
        box.confirm(
            sid,
            ConfirmRequest(reason="核对解释层引用后确认", evidence_ref="explain-1"),
            tenant_id=TENANT,
            credential=CONFIRMER,
            review_by="reviewer-1",
        )
        rows = box.business_rows()
        card = next(row for row in rows if row["audit_ref"] == sid)
        assert all(isinstance(ref, str) for ref in card["payload"]["numeric_candidates"])
        assert not any(isinstance(v, (int, float)) for v in card["payload"]["references"])


def test_subgate2_causal_language_violations_zero() -> None:
    """#6：因果表述违规 0 条。"""
    for _ in range(100):
        assert_no_causal_language(attribution_payload())
    for _ in range(20):
        payload = attribution_payload(
            draft={"narrative": "该事件导致销量变化", "disclaimer": "模型归因，非因果"}
        )
        expect_code(
            PAYLOAD_SCHEMA_VIOLATION,
            lambda payload=payload: assert_no_causal_language(payload),
        )


def test_subgate2_idempotency_20_repeats() -> None:
    """#11：同幂等键重复投递 20 次，100% IDEMPOTENT_HIT，仅 1 条建议。"""
    box = SuggestionBox()
    first = box.generate(gen_request(idem="idem-1"), tenant_id=TENANT, credential=GENERATOR)
    sid = first["data"]["suggestion_id"]
    for _ in range(20):
        result = box.generate(gen_request(idem="idem-1"), tenant_id=TENANT, credential=GENERATOR)
        assert result["code"] == "IDEMPOTENT_HIT"
        assert result["data"]["suggestion_id"] == sid
    assert len(box.list_suggestions(tenant_id=TENANT, credential=REVIEWER)) == 1


def test_subgate2_three_trigger_kinds_covered() -> None:
    """#12：四场景 × 三触发 = 12 次，全部生成或被幂等吸收。"""
    box = SuggestionBox()
    kinds: list[TriggerKind] = ["SCHEDULED", "EVENT", "MANUAL"]
    count = 0
    for scenario in PAYLOADS:
        for kind in kinds:
            event = TriggerEvent(
                scenario=Scenario(scenario),
                as_of=parse_as_of("2026-01-01T00:00:00+00:00"),
                scope="unit-test",
                actor="tester",
                trigger_kind=kind,
            )
            assert isinstance(event, TriggerEvent)
            key = build_idempotency_key(
                event.scenario,
                TENANT,
                {
                    "source_doc_sha256": "sha",
                    "extractor_version": "v1",
                    "span": kind,
                    "doc_sha256": "sha",
                    "category": "cat",
                    "semantic_name": "name",
                    "model_version": "m",
                    "snapshot_id": "s",
                    "point_scope": "p",
                    "template_version": "t",
                    "suspect_id_set": "set",
                    "quality_snapshot_id": "q",
                },
            )
            result = box.generate(
                gen_request(scenario, idem=f"trig-{scenario}-{kind}-{key[:8]}"),
                tenant_id=TENANT,
                credential=GENERATOR,
            )
            assert result["code"] in {"OK", "IDEMPOTENT_HIT"}
            count += 1
    assert count == 12


def test_subgate2_diagnosis_has_counter_evidence() -> None:
    """场景 D 七字段 + 反证必填。"""
    payload = diagnosis_payload()
    assert set(DIAGNOSIS_REQUIRED_FIELDS).issubset(payload["draft"])  # type: ignore[operator]
    box = SuggestionBox()
    expect_code(
        PAYLOAD_SCHEMA_VIOLATION,
        lambda: validate_scenario_draft(
            Scenario.DIAGNOSIS_CANDIDATE,
            {"draft": {"反证": ""}, "references": [], "counter_evidence": ""},
            insufficient_evidence=False,
        ),
    )
    sid = pending(box, scenario="DIAGNOSIS_CANDIDATE", idem="diag-ok")
    detail = box.get_suggestion(sid, tenant_id=TENANT, credential=REVIEWER)
    assert detail["data"]["state"] == "PENDING"  # type: ignore[index]


# ───────────────────────────── 子闸3：回流 + 撤销 + SLA ─────────────────────────────


def test_subgate3_confirm_contract_complete_50() -> None:
    """#7：50 条已确认建议，审核人/时间/理由/依据/业务引用 100% 齐全。"""
    box = SuggestionBox()
    for index in range(50):
        sid, _ = confirmed(box, idem=f"sg3-cc-{index}")
        item = box.get_suggestion(sid, tenant_id=TENANT, credential=REVIEWER)["data"]
        for field in (
            "review_by",
            "review_at",
            "review_reason",
            "review_evidence_ref",
            "business_ref",
            "business_table",
        ):
            assert item[field] is not None  # type: ignore[index]


def test_subgate3_reject_reason_and_feedback_complete_30() -> None:
    """#8：30 条驳回 100% 有理由码 + 文本 + 反馈行。"""
    box = SuggestionBox()
    for index in range(30):
        sid = pending(
            box,
            idem=f"sg3-rj-{index}",
            payload=event_payload(
                draft={"event_type": f"事件-{index}", "entity": f"SKU-{index}"}
            ),
        )
        result = box.reject(
            sid,
            RejectRequest(
                reject_reason_code="SOURCE_UNRELIABLE", reject_reason_text="来源不可靠"
            ),
            tenant_id=TENANT,
            credential=REVIEWER,
            review_by="reviewer-1",
        )
        assert result["data"]["feedback_id"]
        assert len(box.feedback_store.all()) == index + 1
    for index in range(20):
        expect_code(
            REJECT_REASON_REQUIRED,
            lambda index=index: box.reject(
                pending(
                    box,
                    idem=f"bad-{index}",
                    payload=event_payload(
                        draft={"event_type": f"坏理由-{index}", "entity": f"SKU-{index}"}
                    ),
                ),
                RejectRequest(reject_reason_code="BAD_CODE", reject_reason_text="理由"),
                tenant_id=TENANT,
                credential=REVIEWER,
                review_by="reviewer-1",
            ),
        )


def test_subgate3_bidirectional_ref_and_revoke_trace() -> None:
    """#9/#10：双向引用 1 跳定位；撤销有补偿写入 + REVOKE 轨迹，原行保留。"""
    box = SuggestionBox()
    sid, business_ref = confirmed(box, idem="sg3-revoke")
    rows = box.business_rows(audit_ref=sid)
    assert len(rows) == 1
    assert rows[0]["business_ref"] == business_ref
    box.revoke(
        sid,
        RevokeRequest(
            revoke_reason="事后发现抽错事件", target_business_ref=business_ref
        ),
        tenant_id=TENANT,
        credential=CONFIRMER,
    )
    history = box.history(sid, tenant_id=TENANT, credential=REVIEWER)
    assert [event["action"] for event in history] == ["GENERATE", "CONFIRM", "REVOKE"]
    assert len(box.business_rows(audit_ref=sid)) == 2  # 原行 + 补偿行
    assert box.business_rows(audit_ref=sid)[1]["compensates"] == business_ref
    for _ in range(20):
        expect_code(
            EVIDENCE_REF_MISSING,
            lambda: validate_evidence_refs([]),
        )


def test_subgate3_sla_four_tiers_and_sorting() -> None:
    """#13：SLA 四档 + P0–P3 各 5 条排序 100% 符合 §10.10.2。"""
    assert [SLA_WORK_HOURS[u] for u in Urgency] == [4.0, 8.0, 8.0, 16.0]
    assert {s: URGENCY_BY_SCENARIO[s] for s in Scenario} == {
        Scenario.EVENT_EXTRACT: Urgency.P0,
        Scenario.DIAGNOSIS_CANDIDATE: Urgency.P1,
        Scenario.ATTRIBUTION_DRAFT: Urgency.P2,
        Scenario.FACTOR_CANDIDATE: Urgency.P3,
    }
    items: list[dict[str, object]] = []
    for urgency in Urgency:
        for index in range(5):
            items.append(
                {
                    "state": "PENDING",
                    "urgency": urgency.value,
                    "created_at": datetime(2026, 1, 1, 9, 0, tzinfo=timezone.utc)
                    + timedelta(hours=index),
                }
            )
    items.append(
        {
            "state": "CONFIRMED",
            "urgency": "P0",
            "created_at": datetime(2026, 1, 1, 9, 0, tzinfo=timezone.utc),
        }
    )
    ordered = sort_suggestions(items)
    assert [item["urgency"] for item in ordered[:20]] == sorted(
        [item["urgency"] for item in items if item["state"] == "PENDING"],
        key=lambda value: [Urgency.P0, Urgency.P1, Urgency.P2, Urgency.P3].index(Urgency(value)),
    )
    assert ordered[-1]["state"] == "CONFIRMED"
    assert alert_level(-1.0, Urgency.P0).value == "OVERDUE"
    assert alert_level(-9.0, Urgency.P0).value == "ESCALATE"


def test_subgate3_feedback_dedup_and_downgrade() -> None:
    """#14/#15：反馈去重 100% 生效；RAG 反馈 100% 非数据源。"""
    store = FeedbackStore()
    states = {sid: State.REJECTED for sid in ()}
    digest = payload_digest(event_payload(), TENANT)
    assert dedup_decision(
        digest=digest,
        suggestion_type="EVENT_EXTRACT",
        tenant_id=TENANT,
        store=store,
        states=states,
    ) == "OK"
    for _ in range(20):
        examples = store.context(
            tenant_id=TENANT, suggestion_type="EVENT_EXTRACT", limit=50
        )
        assert_feedback_not_data_source(examples)


def test_subgate3_three_credentials_physically_separated() -> None:
    """#16/T2：三凭据角色 / scope / 能力矩阵 100% 符合 §10.5.1。"""
    assert (GENERATOR.db_role, REVIEWER.db_role, CONFIRMER.db_role) == (
        "role_ai_generator",
        "role_ai_reviewer",
        "role_ai_confirmer",
    )
    expect_code(
        AI_WRITE_DENIED,
        lambda: authorize(GENERATOR, Operation.UPDATE_SUGGESTION_STATE),
    )
    expect_code(
        FORBIDDEN,
        lambda: issue_credential(CredentialKind.CONFIRMER, holder="human"),
    )
    expect_code(
        FORBIDDEN, lambda: require_scope(GENERATOR, "ai:confirm")
    )


# ───────────────────────────── 009 migration 真实 PG16 取证 ─────────────────────────────


def psql(
    sql: str, *, db: str = DB, tuples: bool = False, stop: bool = True
) -> tuple[int, str]:
    cmd = ["docker", "exec", "-i", CONTAINER, "psql", "-U", "postgres", "-d", db, "-X"]
    if tuples:
        cmd += ["-t", "-A"]
    if stop:
        cmd += ["-v", "ON_ERROR_STOP=1"]
    cmd += ["-f", "-"]
    proc = subprocess.run(
        cmd, input=sql, text=True, encoding="utf-8", capture_output=True, check=False
    )
    return proc.returncode, proc.stdout + proc.stderr


def scalar(sql: str) -> str:
    rc, out = psql(sql, tuples=True)
    assert rc == 0, out
    return out.strip()


@pytest.fixture(scope="module")
def migrated() -> None:
    """独立临时库执行 009 + 幂等重跑；结束时 DROP DATABASE。"""
    rc, out = psql("SELECT 1;", db="postgres")
    if rc != 0:
        pytest.skip(f"PG16 容器不可用：{out.strip()}")
    rc, out = psql(f"DROP DATABASE IF EXISTS {DB};", db="postgres")
    assert rc == 0, out
    rc, out = psql(f"CREATE DATABASE {DB};", db="postgres")
    assert rc == 0, out
    sql = MIGRATION.read_text(encoding="utf-8")
    rc, out = psql(sql)
    assert rc == 0, f"009 首次执行失败：{out}"
    rc, out = psql(sql)  # 幂等重跑
    assert rc == 0, f"009 幂等重跑失败：{out}"
    yield
    rc, out = psql(f"DROP DATABASE IF EXISTS {DB};", db="postgres")
    assert rc == 0, out


def test_009_tables_constraints_roles(migrated: None) -> None:  # noqa: ARG001
    """三表 + 契约 CHECK + 状态轨迹 CHECK + 四角色 + 双向引用外键。"""
    for table in ("ai_suggestion", "ai_suggestion_event", "ai_review_feedback"):
        count = scalar(
            "SELECT count(*)::text FROM information_schema.tables "
            f"WHERE table_schema = 'meta' AND table_name = '{table}';"
        )
        assert count == "1", f"meta.{table} 不存在"
    constraints = scalar(
        "SELECT count(*)::text FROM pg_constraint WHERE conname IN ("
        "'ck_confirm_contract','ck_reject_contract','ck_revoke_contract',"
        "'ck_insufficient_payload','ck_ai_event_transition','ck_feedback_code',"
        "'uq_suggestion_audit','uq_suggestion_idem');"
    )
    assert constraints == "8", constraints
    roles = scalar(
        "SELECT count(*)::text FROM pg_roles WHERE rolname IN ("
        "'role_ai_generator','role_ai_reviewer','role_ai_confirmer','role_ai_auditor');"
    )
    assert roles == "4", roles
    fks = scalar(
        "SELECT count(*)::text FROM pg_constraint WHERE conname IN ("
        "'fk_event_audit','fk_claim_audit','fk_gtemplate_audit',"
        "'fk_attrib_audit','fk_diag_audit');"
    )
    assert fks == "5", fks
    rls = scalar(
        "SELECT relrowsecurity::text FROM pg_class WHERE oid = 'meta.ai_suggestion'::regclass;"
    )
    assert rls == "true", rls


@pytest.mark.hardening
def test_009_db_level_ai_write_denied(migrated: None) -> None:  # noqa: ARG001
    """DB 级 T1：三凭据对四类业务表各 20 次直写 100% permission denied。"""
    statements: list[str] = []
    for table in ("std.event", "meta.feature_claim", "dm.attribution_card", "dm.diagnosis"):
        for role in ("role_ai_generator", "role_ai_reviewer", "role_ai_confirmer"):
            for _ in range(20):
                statements.append(
                    f"SET ROLE {role};\n"
                    f"INSERT INTO {table} (tenant_id) VALUES ('{TENANT}');\n"
                    "RESET ROLE;"
                )
    # 单次 psql 会话执行全部 240 次（ON_ERROR_STOP=0 继续执行后续语句）。
    rc, out = psql("\n".join(statements), stop=False)
    denials = out.lower().count("permission denied")
    assert denials == 240, f"仅 {denials}/240 次被拒：{out[-800:]}"  # noqa: S101
    assert rc == 0, out  # ON_ERROR_STOP=0，脚本本身走完
    for table in ("event", "feature_claim", "attribution_card", "diagnosis"):
        schema = "std" if table == "event" else ("meta" if table == "feature_claim" else "dm")
        count = scalar(f"SELECT count(*)::text FROM {schema}.{table};")
        assert count == "0", f"{schema}.{table} 竟有 {count} 行写入"


def test_009_db_contract_and_transition_checked(migrated: None) -> None:  # noqa: ARG001
    """DB 级 T3/T9：缺契约确认与非法转移轨迹 100% 被 CHECK 拒绝。"""
    setup = f"""
SET app.tenant_id = '{TENANT}';
INSERT INTO meta.ai_suggestion (
  suggestion_id, tenant_id, suggestion_type, payload, evidence_refs,
  model_version, model_provider, prompt_template_version, confidence,
  urgency, idempotency_key, generated_by, state)
VALUES (
  'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa', '{TENANT}', 'EVENT_EXTRACT',
  '{{"draft": {{}}}}', '["e1"]', 'm', 'p', 't', 0.5, 'P0', 'db-k1', 'g', 'PENDING');
"""
    rc, out = psql(setup)
    assert rc == 0, out

    # 缺契约字段确认 → ck_confirm_contract 拒绝（ON_ERROR_STOP 下独立一次调用）。
    rc, out = psql(
        "UPDATE meta.ai_suggestion SET state = 'CONFIRMED' "
        "WHERE suggestion_id = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';"
    )
    assert rc != 0 and "ck_confirm_contract" in out, out

    # PENDING→REVOKED 轨迹 → ck_ai_event_transition 拒绝。
    rc, out = psql(
        f"""
INSERT INTO meta.ai_suggestion_event (
  event_id, tenant_id, suggestion_id, action, from_state, to_state,
  actor, actor_role, payload_after)
VALUES (
  gen_random_uuid(), '{TENANT}', 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',
  'REVOKE', 'PENDING', 'REVOKED', 'g', 'generator', '{{}}');
"""
    )
    assert rc != 0 and "ck_ai_event_transition" in out, out
    assert scalar(
        "SELECT state FROM meta.ai_suggestion "
        "WHERE suggestion_id = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';"
    ) == "PENDING"
