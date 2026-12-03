"""S-PIPE-T06 验收：A22–A25 + A30（推送确认与生效编排）。

判据来源：SDD规格-8步流水线.md A22/A23/A24/A25/A30、8步流水线-设计.md §2 接口
10/11、§3.1、需求评估-8步流水线-产品视角.md §1.2/§4.2、8步流水线-任务拆解.md
§4 S-PIPE-T06。

运行：cd E:/xiangmu && python -m pytest \
  backend/tests/acceptance/test_pipeline_t06_push_confirm.py -v

重点真跑（用户硬约束）：
- A25：构造绕过 promote() 的入口（直写状态 / 伪造凭证 / 未签发 promote_ref /
  门禁未过 / 注入服务端字段）必须全部被拒，零第二条生效路径；
- A22：20 条抽样话术四要素齐全且无因果词；
- A23/A24：默认暂不启用、无批量同意、业务语义提问与留痕；
- A30：三项前置验证齐全才允许同意，界面边界明示。
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.core.guards.evidence import EvidenceError
from backend.app.core.guards.promote import (
    PromoteError,
    clear_failed_archive,
    promote_from_payload,
)
from backend.app.services.pipeline.push.api import ConfirmRequest, router
from backend.app.services.pipeline.push.confirm_service import (
    BATCH_FIELDS,
    DECISION_AGREE,
    DECISION_HOLD,
    DEFAULT_DECISION,
    Prerequisites,
    assert_no_batch_field,
    clear_confirmations,
    default_decision,
    get_last_confirmation,
    record_confirmation,
)
from backend.app.services.pipeline.push.promote_bridge import (
    PromoteProof,
    bridge_promote,
    clear_issued_refs,
    commit_effective_state,
)
from backend.app.services.pipeline.push.push_card import (
    BUSINESS_SEMANTIC_QUESTION,
    RESPONSIBILITY_BOUNDARY,
    PushCard,
    PushCardInput,
    RobustnessSummary,
    assert_no_causal_language,
    build_push_card,
    clear_push_cards,
    get_push_cards,
    register_push_card,
)
from backend.app.services.pipeline.shared.errors import (
    PIPE_GATE_NOT_PASSED,
    PipelineError,
)
from backend.app.services.pipeline.shared.state_machine import (
    ADMISSION_ENABLED,
    ADMISSION_LIMITED,
    ADMISSION_OBSERVE,
    ADMISSION_REJECTED,
    LIFE_AGREED,
    LIFE_PENDING,
    LIFE_PUBLISHED,
    assert_before_confirm,
    can_enter_prediction,
)

TENANT = "tenant-t06"
AS_OF = datetime(2026, 12, 1, tzinfo=timezone.utc)
FRONTEND = Path("E:/xiangmu/frontend/src")


@pytest.fixture(autouse=True)
def _isolate_stores() -> None:
    """每条用例独立清空推送区 / 确认留痕 / 签发引用 / 失败入档。"""
    clear_push_cards()
    clear_confirmations()
    clear_issued_refs()
    clear_failed_archive()


def _prerequisites(**overrides: bool) -> Prerequisites:
    values = {
        "admission_ticket_12": True,
        "backtest_12_origins": True,
        "robustness_three_gates": True,
    }
    values.update(overrides)
    return Prerequisites(**values)


def _input(index: int = 0, **overrides: object) -> PushCardInput:
    values: dict[str, object] = {
        "tenant_id": TENANT,
        "feature_id": f"feat-t06-{index}",
        "version": "1.0.0",
        "factor_name": f"促销前置周弹性{index}",
        "group_name": f"华东休闲食品群{index}",
        "as_of": AS_OF,
        "known_at": AS_OF,
        "occurred_at": AS_OF,
        "wape_improvement_pct": 2.3,
        "evidence_grade": "品类默认",
        "robustness": RobustnessSummary("通过", "通过", "通过"),
        "admission_state": ADMISSION_ENABLED,
        "evidence_ref": None,
        "simulated": False,
        "lifecycle_state": LIFE_PENDING,
        "prerequisites": _prerequisites(),
    }
    values.update(overrides)
    return PushCardInput(**values)  # type: ignore[arg-type]


def _card(index: int = 0, **overrides: object) -> PushCard:
    return build_push_card(_input(index, **overrides))


def _confirm(
    card: PushCard,
    decision: str = DECISION_AGREE,
    *,
    semantic_ref: str = "biz_sem_001",
    reason: str = "DEMAND_DRIVEN",
) -> object:
    return record_confirmation(
        card,
        decision=decision,
        business_semantic_ref=semantic_ref,
        reason_code=reason,
        as_of=AS_OF,
        prerequisites=card.prerequisites,
    )


def _promote_payload(index: int = 0, **overrides: object) -> dict[str, object]:
    values: dict[str, object] = {
        "experiment_id": f"exp-t06-{index}",
        "model_version": "v1.0.0",
        "snapshot_id": "snap-t06",
        "as_of": AS_OF.isoformat(),
        "evidence_grade": "品类默认",
        "protocol_frozen": True,
        "primary_metric": "WAPE",
        "n_comparisons": 12,
        "sample_n": 800,
        "verdict": "通过",
        "actual_basis_complete": True,
        "leak_assertions": {"sales": True, "feature": True, "event": True, "actual": True},
        "effect_size_pp": 2.3,
        "ci_lower": 0.4,
        "ci_upper": 3.1,
        "bias_not_worse": True,
        "segments_no_regression": True,
        "window_stability": True,
        "cost_acceptable": True,
        "model_card_complete": True,
        "rollback_plan_complete": True,
        "approval_ref": "approval-t06",
    }
    values.update(overrides)
    return values


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def _headers() -> dict[str, str]:
    return {"X-Tenant-Id": TENANT}


# ── A22 证据化措辞（20 条抽样 + 因果词物理拦截 + 推送区准入）───────────────────

def test_a22_wording_four_elements_20_samples() -> None:
    for index in range(20):
        card = _card(index)
        text = card.narrative
        assert "系统认为" in text
        assert "-2.3%（样本外·WAPE）" in text
        assert "证据等级 品类默认" in text
        assert "三道稳健性检验：分时段通过 / 分群通过 / 留出集通过" in text
        assert BUSINESS_SEMANTIC_QUESTION in text
        assert "导致" not in text and "造成" not in text
        assert_no_causal_language(text)
        assert card.as_dict()["wape_disclaimer"].startswith("其中 -X.X% 为样本外 WAPE 改善")


def test_a22_causal_language_physically_rejected() -> None:
    for field in ("factor_name", "group_name"):
        with pytest.raises(PipelineError) as exc:
            _card(0, **{field: "该因子导致销量上升"})
        assert exc.value.code == PIPE_GATE_NOT_PASSED


def test_a22_only_enabled_admission_enters_push_area() -> None:
    for state in (ADMISSION_OBSERVE, ADMISSION_LIMITED, ADMISSION_REJECTED):
        with pytest.raises(PipelineError) as exc:
            _card(0, admission_state=state)
        assert exc.value.code == PIPE_GATE_NOT_PASSED
    assert get_push_cards(TENANT) == ()


def test_a22_evidence_grade_and_disclaimer() -> None:
    card = _card(0, evidence_grade="实证", evidence_ref="evd_t06")
    assert "证据等级 实证" in card.narrative
    with pytest.raises(EvidenceError):
        _card(1, evidence_grade="实证", evidence_ref=None)  # 实证必带引用
    simulated = _card(2, simulated=True)
    assert simulated.recommended is False
    assert simulated.can_directly_agree is False
    assert "不建议启用" in simulated.narrative


# ── A23 默认审慎 + 无批量同意 ───────────────────────────────────────────────────

def test_a23_default_hold_and_no_batch_field() -> None:
    assert default_decision() == DECISION_HOLD == DEFAULT_DECISION
    assert ConfirmRequest.model_fields["decision"].default == DECISION_HOLD
    for field in sorted(BATCH_FIELDS):
        with pytest.raises(PipelineError) as exc:
            assert_no_batch_field({field: True})
        assert exc.value.code == PIPE_GATE_NOT_PASSED
    # API 层 extra=forbid 拒绝批量入参
    response = _client().post(
        "/v1/pipeline/push/confirm",
        headers=_headers(),
        json={
            "feature_id": "feat-t06-0",
            "version": "1.0.0",
            "business_semantic_ref": "biz",
            "reason_code": "HOLD",
            "as_of": AS_OF.isoformat(),
            "all_agree": True,
        },
    )
    assert response.status_code == 422


def test_a23_frontend_no_bulk_control_and_no_default_as_of() -> None:
    card_src = (FRONTEND / "components/pipeline/PushConfirmCard.tsx").read_text(encoding="utf-8")
    api_src = (FRONTEND / "api/pipelinePush.ts").read_text(encoding="utf-8")
    for text in (card_src, api_src):
        assert "全部同意" not in text
        assert "批量同意" not in text
    assert "暂不启用（默认）" in card_src
    assert "请选择（无默认值）" in card_src
    assert "DEFAULT_DECISION" in api_src


def test_a23_simulated_cannot_directly_agree() -> None:
    card = _card(0, simulated=True)
    with pytest.raises(PipelineError) as exc:
        _confirm(card, DECISION_AGREE)
    assert exc.value.code == PIPE_GATE_NOT_PASSED
    held = _confirm(card, DECISION_HOLD, reason="SIMULATED_NOT_RECOMMENDED")
    assert held.decision == DECISION_HOLD  # type: ignore[union-attr]


# ── A24 业务语义提问与留痕 ──────────────────────────────────────────────────────

def test_a24_business_semantic_and_trace_20_samples() -> None:
    for index in range(20):
        card = _card(index)
        assert card.business_semantic_question == BUSINESS_SEMANTIC_QUESTION
        assert "真实需求驱动" in card.business_semantic_question
        assert "人为压货/一次性活动" in card.business_semantic_question
        for decision, reason in (
            (DECISION_AGREE, "DEMAND_DRIVEN"),
            (DECISION_HOLD, "CHANNEL_STUFFING"),
        ):
            record = _confirm(card, decision, semantic_ref=f"biz_{index}", reason=reason)
            assert record.confirmation_ref.startswith("cfm_")  # type: ignore[union-attr]
            assert record.business_semantic_ref == f"biz_{index}"  # type: ignore[union-attr]
            assert record.reason_code == reason  # type: ignore[union-attr]
            assert record.business_semantic_question == BUSINESS_SEMANTIC_QUESTION  # type: ignore[union-attr]
            assert record.prediction_eligible is False  # type: ignore[union-attr]
        assert get_last_confirmation(TENANT, card.feature_id, card.version) is not None


def test_a24_missing_semantic_or_reason_rejected() -> None:
    for kwargs in ({"semantic_ref": "  "}, {"reason": "  "}):
        with pytest.raises(PipelineError) as exc:
            _confirm(_card(0), **kwargs)
        assert exc.value.code == PIPE_GATE_NOT_PASSED


def test_a24_before_confirm_zero_prediction_impact() -> None:
    assert can_enter_prediction(LIFE_PENDING) is False
    assert can_enter_prediction(LIFE_AGREED) is False
    with pytest.raises(PipelineError):
        assert_before_confirm(LIFE_PENDING)
    card = _card(0)
    with pytest.raises(PipelineError) as exc:
        bridge_promote(
            _promote_payload(0),
            tenant_id=TENANT,
            feature_id=card.feature_id,
            version=card.version,
        )
    assert exc.value.code == PIPE_GATE_NOT_PASSED


# ── A25 唯一 promote() 入口与跟踪起点绑定 ───────────────────────────────────────

def test_a25_ten_factors_only_through_promote() -> None:
    for index in range(10):
        card = _card(index)
        register_push_card(card)
        _confirm(card, DECISION_AGREE)
        state = bridge_promote(
            _promote_payload(index),
            tenant_id=TENANT,
            feature_id=card.feature_id,
            version=card.version,
        )
        assert state.state == LIFE_PUBLISHED == "已发布"
        assert state.promote_ref.startswith("pmt_") and state.promote_ref.strip()
        assert state.experiment_id == f"exp-t06-{index}"
        assert state.status == "ReleaseCandidate"
        assert len(state.gate_results) == 8
        assert all(gate.passed for gate in state.gate_results)
        assert state.tracking_start_ref == state.promote_ref
        assert state.effective_from == "下个预测周期"
        assert state.prediction_change_traceable is True
        assert state.confirmation_ref.startswith("cfm_")


def test_a25_bypass_promote_attempts_physically_rejected() -> None:
    # 1) 直写状态字典
    with pytest.raises(PipelineError) as exc:
        commit_effective_state({"state": "已发布", "promote_ref": "pmt_fake"})  # type: ignore[arg-type]
    assert exc.value.code == PIPE_GATE_NOT_PASSED
    # 2) 真实卡片 + 同意 + 一次真实 promote 结果，但伪造未签发 promote_ref
    card = _card(0)
    _confirm(card, DECISION_AGREE)
    real = promote_from_payload(_promote_payload(0), entrypoint="api")
    forged_unsealed = PromoteProof(
        experiment_id=real.experiment_id,
        promote_ref="pmt_not_issued",
        promote_result=real,
        from_state=LIFE_AGREED,
        feature_id=card.feature_id,
        version=card.version,
        confirmation_ref="cfm_fake",
    )
    with pytest.raises(PipelineError) as exc:
        commit_effective_state(forged_unsealed)
    assert exc.value.code == PIPE_GATE_NOT_PASSED
    forged_sealed = PromoteProof(
        experiment_id=real.experiment_id,
        promote_ref="pmt_not_issued",
        promote_result=real,
        from_state=LIFE_AGREED,
        feature_id=card.feature_id,
        version=card.version,
        confirmation_ref="cfm_fake",
        _bridge_sealed=True,
    )
    with pytest.raises(PipelineError) as exc:
        commit_effective_state(forged_sealed)
    assert exc.value.code == PIPE_GATE_NOT_PASSED
    # 3) 绕过受限入口
    with pytest.raises(PipelineError):
        bridge_promote(
            _promote_payload(0),
            tenant_id=TENANT,
            feature_id=card.feature_id,
            version=card.version,
            entrypoint="direct_db",
        )
    # 4) 确认前不可生效
    other = _card(1)
    with pytest.raises(PipelineError):
        bridge_promote(
            _promote_payload(1),
            tenant_id=TENANT,
            feature_id=other.feature_id,
            version=other.version,
        )


def test_a25_gate_failure_blocks_effective() -> None:
    card = _card(0)
    _confirm(card, DECISION_AGREE)
    with pytest.raises(PromoteError) as exc:
        bridge_promote(
            _promote_payload(0, bias_not_worse=False),
            tenant_id=TENANT,
            feature_id=card.feature_id,
            version=card.version,
        )
    assert exc.value.code.startswith("GATE_FAILED:")
    assert "G3_BIAS" in exc.value.failed_gates


def test_a25_injection_and_wrong_entrypoint_rejected_by_promote() -> None:
    for payload in (
        {**_promote_payload(0), "published": True},
        {**_promote_payload(0), "gates": ["all_passed"]},
    ):
        with pytest.raises(PromoteError) as exc:
            promote_from_payload(payload, entrypoint="api")
        assert exc.value.code == "FORBIDDEN"
    # 自报状态不是 Evaluated，promote() 状态机物理拒绝（CONFLICT）。
    with pytest.raises(PromoteError) as exc:
        promote_from_payload({**_promote_payload(0), "status": "已发布"}, entrypoint="api")
    assert exc.value.code == "CONFLICT"
    with pytest.raises(PromoteError):
        promote_from_payload(_promote_payload(0), entrypoint="unknown_entry")
    # bridge 层再挡一层：注入 promote_ref / status 不允许，引用只由服务端签发。
    card = _card(0)
    _confirm(card, DECISION_AGREE)
    for injected_field in ("status", "promote_ref", "published"):
        with pytest.raises(PipelineError) as exc:
            bridge_promote(
                {**_promote_payload(0), injected_field: "已发布"},
                tenant_id=TENANT,
                feature_id=card.feature_id,
                version=card.version,
            )
        assert exc.value.code == PIPE_GATE_NOT_PASSED


def test_a25_api_end_to_end_and_promote_injection() -> None:
    client = _client()
    card = _card(0)
    register_push_card(card)
    confirm_body = {
        "business_semantic_ref": "biz_api",
        "reason_code": "DEMAND_DRIVEN",
        "as_of": AS_OF.isoformat(),
    }
    confirm = client.post(
        "/v1/pipeline/push/confirm",
        headers=_headers(),
        json={
            **confirm_body,
            "feature_id": card.feature_id,
            "version": card.version,
            "decision": DECISION_AGREE,
        },
    )
    assert confirm.status_code == 200
    assert confirm.json()["code"] == "OK"
    assert confirm.json()["data"]["confirmation_ref"].startswith("cfm_")

    promote_body = {
        **_promote_payload(0),
        "feature_id": card.feature_id,
        "version": card.version,
    }
    promoted = client.post("/v1/pipeline/promote", headers=_headers(), json=promote_body)
    assert promoted.status_code == 200
    assert promoted.json()["code"] == "OK"
    assert promoted.json()["data"]["state"] == "已发布"
    assert promoted.json()["data"]["promote_ref"].startswith("pmt_")

    injected = client.post(
        "/v1/pipeline/promote",
        headers=_headers(),
        json={**promote_body, "published": True},
    )
    assert injected.status_code == 422

    without_confirm = client.post(
        "/v1/pipeline/promote",
        headers=_headers(),
        json={
            **promote_body,
            "feature_id": "feat-no-confirm",
            "experiment_id": "exp-no-confirm",
        },
    )
    assert without_confirm.json()["code"] == PIPE_GATE_NOT_PASSED


def test_a25_api_confirm_defaults_to_hold() -> None:
    card = _card(0)
    register_push_card(card)
    response = _client().post(
        "/v1/pipeline/push/confirm",
        headers=_headers(),
        json={
            "feature_id": card.feature_id,
            "version": card.version,
            "business_semantic_ref": "biz_hold",
            "reason_code": "CHANNEL_STUFFING",
            "as_of": AS_OF.isoformat(),
        },
    )
    assert response.status_code == 200
    assert response.json()["data"]["decision"] == DECISION_HOLD
    assert response.json()["data"]["state"] == LIFE_PENDING


# ── A30 三项前置验证与责任边界明示 ─────────────────────────────────────────────

def test_a30_prerequisites_and_boundary() -> None:
    card = _card(0, prerequisites=_prerequisites(backtest_12_origins=False))
    with pytest.raises(PipelineError) as exc:
        _confirm(card, DECISION_AGREE)
    assert exc.value.code == PIPE_GATE_NOT_PASSED
    held = _confirm(card, DECISION_HOLD, reason="EVIDENCE_PENDING")
    assert held.state == LIFE_PENDING  # type: ignore[union-attr]

    ready = _card(1)
    assert ready.prerequisites.all_met() is True
    assert ready.responsibility_boundary == RESPONSIBILITY_BOUNDARY
    assert "不为统计正确性背书" in ready.responsibility_boundary
    agreed = _confirm(ready, DECISION_AGREE)
    assert agreed.state == LIFE_AGREED  # type: ignore[union-attr]
    assert agreed.responsibility_boundary == RESPONSIBILITY_BOUNDARY  # type: ignore[union-attr]
    assert agreed.prerequisites.all_met() is True  # type: ignore[union-attr]

    card_src = (FRONTEND / "components/pipeline/PushConfirmCard.tsx").read_text(encoding="utf-8")
    assert "不为统计正确性背书" in card_src
    assert "样本外 WAPE 改善" in card_src


def test_a30_client_cannot_self_report_prerequisites() -> None:
    card = _card(0)
    register_push_card(card)
    response = _client().post(
        "/v1/pipeline/push/confirm",
        headers=_headers(),
        json={
            "feature_id": card.feature_id,
            "version": card.version,
            "business_semantic_ref": "biz",
            "reason_code": "DEMAND_DRIVEN",
            "as_of": AS_OF.isoformat(),
            "prerequisites": {
                "admission_ticket_12": True,
                "backtest_12_origins": True,
                "robustness_three_gates": True,
            },
        },
    )
    assert response.status_code == 422
