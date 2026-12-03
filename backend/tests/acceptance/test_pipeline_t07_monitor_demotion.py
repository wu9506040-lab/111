"""S-PIPE-T07 验收：A25/A26/A27/A29（8 周跟踪与降级）+ 用户验收标准 5。

判据来源：8步流水线-任务拆解.md §4 T07、8步流水线-设计.md §1.7/§1.8/§3.1、
SDD规格-8步流水线.md A25-A27/A29、需求评估-8步流水线-技术视角.md §2.3、
需求评估-8步流水线-产品视角.md §1.3/§3 风险 3/§4.2。

运行：cd E:/xiangmu && python -m pytest \
  backend/tests/acceptance/test_pipeline_t07_monitor_demotion.py -v

第一判据（用户验收标准 5）真跑：构造 WAPE 变差场景 → 8 周后自动降级 + 产生告警，
不声称、不省略；输出可直接从 flagship 用例的 stdout 取证。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.services.pipeline.monitor.alert import (
    ALERT_DEMOTION_NOTICE,
    ALERT_EFFECT_WARNING,
    CAUSE_EXTERNAL_CHANGE,
    CAUSE_FACTOR_FAILURE,
    append_alert,
    assert_no_blame_wording,
    classify_cause,
    clear_alerts,
    create_demotion_notice,
    create_week4_warning,
    get_alerts,
    get_resubmissions,
    record_resubmission,
)
from backend.app.services.pipeline.monitor.api import router
from backend.app.services.pipeline.monitor.demotion import (
    DemotionEvidence,
    DemotionProof,
    assess_windows,
    build_windows,
    clear_demotions,
    demote_factor,
    disable,
    evaluate_four_conditions,
    monitor_8_weeks,
)
from backend.app.services.pipeline.monitor.tracking import (
    MIN_TRACKING_POINTS,
    TrackingWeekInput,
    clear_tracking,
    get_monitor_state,
    get_weeks,
    record_week,
    rolling_delta_pp,
    start_tracking,
    start_tracking_from_effective,
)
from backend.app.services.pipeline.push.confirm_service import (
    DECISION_AGREE,
    Prerequisites,
    clear_confirmations,
    record_confirmation,
)
from backend.app.services.pipeline.push.promote_bridge import (
    EffectiveState,
    bridge_promote,
    clear_issued_refs,
)
from backend.app.services.pipeline.push.push_card import (
    RobustnessSummary,
    PushCardInput,
    build_push_card,
    clear_push_cards,
    register_push_card,
)
from backend.app.services.pipeline.shared.errors import (
    PIPE_DEMOTE_CONDITIONS_UNMET,
    PIPE_KNOWN_AT_ASSERT,
    PipelineError,
)
from backend.app.services.pipeline.shared.state_machine import (
    ADMISSION_ENABLED,
    LIFE_ALERT,
    LIFE_DEMOTED,
    LIFE_PENDING,
    LIFE_PUBLISHED,
    LIFE_TRACKING,
    StateMachineError,
    FACTOR_LIFECYCLE,
    can_enter_prediction,
)

TENANT = "tenant-t07"
AS_OF = datetime(2026, 12, 1, tzinfo=timezone.utc)
BASELINE_WAPE = 0.10
WORSENING_WAPES = (0.112, 0.115, 0.118, 0.120, 0.123, 0.126, 0.130, 0.134)


@pytest.fixture(autouse=True)
def _isolate_stores() -> None:
    clear_tracking()
    clear_alerts()
    clear_demotions()
    clear_push_cards()
    clear_confirmations()
    clear_issued_refs()


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def _headers() -> dict[str, str]:
    return {"X-Tenant-Id": TENANT}


def _promote_payload(index: int) -> dict[str, object]:
    return {
        "experiment_id": f"exp-t07-{index}",
        "model_version": "v1.0.0",
        "snapshot_id": "snap-t07",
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
        "approval_ref": "approval-t07",
    }


def _effective_state(index: int) -> EffectiveState:
    """真跑 T06 的 promote() 八门禁，拿到真实生效凭证（A25 前置）。"""
    feature_id = f"feat-t07-{index}"
    card = build_push_card(
        PushCardInput(
            tenant_id=TENANT,
            feature_id=feature_id,
            version="1.0.0",
            factor_name="促销前置周弹性",
            group_name="华东休闲食品群",
            as_of=AS_OF,
            known_at=AS_OF,
            occurred_at=AS_OF,
            wape_improvement_pct=2.3,
            evidence_grade="品类默认",
            robustness=RobustnessSummary("通过", "通过", "通过"),
            admission_state=ADMISSION_ENABLED,
            evidence_ref=None,
            simulated=False,
            lifecycle_state=LIFE_PENDING,
            prerequisites=Prerequisites(True, True, True),
        )
    )
    register_push_card(card)
    record_confirmation(
        card,
        decision=DECISION_AGREE,
        business_semantic_ref="biz_t07",
        reason_code="DEMAND_DRIVEN",
        as_of=AS_OF,
        prerequisites=card.prerequisites,
    )
    return bridge_promote(
        _promote_payload(index),
        tenant_id=TENANT,
        feature_id=feature_id,
        version="1.0.0",
    )


def _context(index: int = 0, *, from_effective: bool = False):
    if from_effective:
        state = _effective_state(index)
        return start_tracking_from_effective(
            state,
            tenant_id=TENANT,
            feature_id=f"feat-t07-{index}",
            version="1.0.0",
            baseline_wape=BASELINE_WAPE,
        )
    return start_tracking(
        tenant_id=TENANT,
        feature_id=f"feat-t07-{index}",
        version="1.0.0",
        promote_ref=f"pmt_t07_{index}",
        baseline_wape=BASELINE_WAPE,
        tracking_start_as_of=AS_OF,
    )


def _week(
    index: int,
    wape: float | None,
    *,
    ci_lower: float | None = 0.35,
    n_points: int = 800,
    basis: str = "严格",
    sign_flip: bool = False,
    known_at: datetime | None = None,
    as_of: datetime | None = None,
    origin: datetime | None = None,
) -> TrackingWeekInput:
    at = as_of or AS_OF + timedelta(weeks=index - 1)
    return TrackingWeekInput(
        week_index=index,
        wape=wape,
        ci_lower=ci_lower,
        n_points=n_points,
        actual_basis=basis,
        sample_ref=f"smp-t07-{index}",
        as_of=at,
        known_at=known_at or at,
        occurred_at=at - timedelta(days=1),
        caliber_sign_flip=sign_flip,
        origin=origin,
    )


def _worsening_inputs() -> tuple[TrackingWeekInput, ...]:
    return tuple(
        _week(index, wape)
        for index, wape in enumerate(WORSENING_WAPES, start=1)
    )


def _run_demotion(index: int = 0):
    context = _context(index)
    return context, monitor_8_weeks(
        context,
        _worsening_inputs(),
        reason="连续2窗WAPE显著回升，四条件同时成立",
        audit_ref="audit-t07-001",
    )


# ── 用户验收标准 5：第一判据，真跑 WAPE 变差 → 8 周自动降级 + 告警 ──────────────

def test_acceptance_5_wape_worsening_auto_demote_and_alert() -> None:
    context = _context(0, from_effective=True)
    outcome = monitor_8_weeks(
        context,
        _worsening_inputs(),
        reason="连续2窗WAPE显著回升，四条件同时成立",
        audit_ref="audit-t07-001",
    )

    assert context.promote_ref.startswith("pmt_")
    assert outcome.demoted is True
    assert outcome.state == LIFE_DEMOTED == "降级"
    assert outcome.demoted_state is not None
    assert outcome.demoted_state.can_enter_prediction is False
    assert outcome.demoted_state.repromote_requires_eight_gates is True
    assert all(outcome.assessment.conditions.as_dict().values())
    assert outcome.assessment.qualifying_windows >= 2

    types = [alert.alert_type for alert in outcome.alerts]
    assert ALERT_EFFECT_WARNING in types and ALERT_DEMOTION_NOTICE in types
    warning = next(a for a in outcome.alerts if a.alert_type == ALERT_EFFECT_WARNING)
    notice = next(a for a in outcome.alerts if a.alert_type == ALERT_DEMOTION_NOTICE)
    assert warning.week_index == 4 and notice.week_index == 8
    assert notice.notice_ref and notice.notified is True
    assert notice.cause_class in (CAUSE_FACTOR_FAILURE, CAUSE_EXTERNAL_CHANGE)

    # API 取证：两个 GET 端点返回真实跟踪与告警
    status = _client().get(
        "/v1/pipeline/tracking/status",
        headers=_headers(),
        params={
            "feature_id": context.feature_id,
            "version": context.version,
            "as_of": AS_OF.isoformat(),
        },
    )
    assert status.status_code == 200
    assert status.json()["code"] == "OK"
    assert status.json()["data"]["state"] == "降级"
    assert status.json()["data"]["week_index"] == 8
    alerts = _client().get(
        "/v1/pipeline/alerts/demotion",
        headers=_headers(),
        params={"as_of": AS_OF.isoformat()},
    )
    assert alerts.status_code == 200
    assert {row["alert_type"] for row in alerts.json()["data"]["alerts"]} >= {
        ALERT_EFFECT_WARNING,
        ALERT_DEMOTION_NOTICE,
    }

    print("\n=== 用户验收标准 5 实际输出 ===")
    print(f"promote_ref           = {context.promote_ref}")
    print(f"baseline_wape         = {BASELINE_WAPE}")
    print(f"WAPE(W1..W8)          = {list(WORSENING_WAPES)}")
    deltas = [round((w - BASELINE_WAPE) * 100, 1) for w in WORSENING_WAPES]
    print(f"delta_pp(W1..W8)      = {deltas}")
    print(f"conditions_met        = {outcome.assessment.conditions.as_dict()}")
    print(f"qualifying_windows    = {outcome.assessment.qualifying_windows}")
    print(f"final_state           = {outcome.state}")
    print(f"week4 warning         = {warning.as_dict()['narrative']}")
    print(f"week8 notice_ref      = {notice.notice_ref}")
    print("week8 cause_class     = " + notice.cause_class)
    print(f"alerts(total)         = {len(outcome.alerts)}")
    print("api tracking.state    = " + status.json()["data"]["state"])
    print("==============================\n")


# ── A25 跟踪起点绑定 promote_ref ────────────────────────────────────────────────

def test_a25_tracking_start_binds_promote_ref() -> None:
    context = _context(1, from_effective=True)
    assert context.promote_ref.startswith("pmt_")
    assert context.state == LIFE_TRACKING
    assert get_monitor_state(TENANT, context.feature_id, context.version) == LIFE_TRACKING

    # 伪造生效态：无 promote_ref / tracking_start_ref 不一致 → 物理拒绝
    for forged in (
        {"state": LIFE_PUBLISHED, "promote_ref": "", "tracking_start_ref": ""},
        {"state": LIFE_PUBLISHED, "promote_ref": "pmt_x", "tracking_start_ref": "pmt_y"},
        {"state": LIFE_PENDING, "promote_ref": "pmt_x", "tracking_start_ref": "pmt_x"},
    ):
        with pytest.raises(PipelineError) as exc:
            start_tracking_from_effective(
                type("Fake", (), forged)(),
                tenant_id=TENANT,
                feature_id="feat-fake",
                version="1.0.0",
                baseline_wape=BASELINE_WAPE,
            )
        assert exc.value.code == "PIPE_GATE_NOT_PASSED"


def test_a25_known_at_double_assert_rejects_batch() -> None:
    context = _context(2)
    bad = _week(1, 0.11, known_at=AS_OF + timedelta(days=1))
    with pytest.raises(PipelineError) as exc:
        record_week(context, bad)
    assert exc.value.code == PIPE_KNOWN_AT_ASSERT
    assert get_weeks(TENANT, context.feature_id, context.version) == ()


# ── A26 四条件缺一不降级 + 第 4 周预警 ──────────────────────────────────────────

def test_a26_four_conditions_missing_one_never_demotes() -> None:
    scenarios = (
        ("delta_pp_at_least_1pp", DemotionEvidence(0.5, 0.4, 2, 800)),
        ("ci_lower_positive", DemotionEvidence(1.5, 0.0, 2, 800)),
        ("two_consecutive_windows", DemotionEvidence(1.5, 0.4, 1, 800)),
        ("n_at_least_400", DemotionEvidence(1.5, 0.4, 2, 399)),
    )
    for index, (missing, evidence) in enumerate(scenarios, start=10):
        conditions = evaluate_four_conditions(evidence)
        assert conditions.missing == (missing,)
        assert conditions.all_met is False
        context = _context(index)
        with pytest.raises(PipelineError) as exc:
            demote_factor(
                tenant_id=TENANT,
                feature_id=context.feature_id,
                version=context.version,
                promote_ref=context.promote_ref,
                from_state=LIFE_TRACKING,
                conditions=conditions,
                reason="构造缺一场景",
                audit_ref=f"audit-{index}",
                as_of=AS_OF,
            )
        assert exc.value.code == PIPE_DEMOTE_CONDITIONS_UNMET
        assert get_monitor_state(TENANT, context.feature_id, context.version) == LIFE_TRACKING
    assert evaluate_four_conditions(DemotionEvidence(1.5, 0.4, 2, 800)).all_met is True


def test_a26_week4_warning_only_no_demotion() -> None:
    context = _context(3)
    outcome = monitor_8_weeks(
        context,
        _worsening_inputs()[:4],
        reason="第4周仅预警",
        audit_ref="audit-t07-004",
    )
    assert outcome.demoted is False
    assert outcome.state == LIFE_ALERT
    assert [a.alert_type for a in outcome.alerts] == [ALERT_EFFECT_WARNING]
    assert outcome.alerts[0].week_index == 4
    assert rolling_delta_pp(get_weeks(TENANT, context.feature_id, context.version)) >= 1.0
    with pytest.raises(PipelineError) as exc:
        create_week4_warning(
            tenant_id=TENANT,
            feature_id=context.feature_id,
            version=context.version,
            promote_ref=context.promote_ref,
            rolling_delta_pp=0.4,
            ci_lower=0.35,
            n_points=800,
            conditions_met={},
            as_of=AS_OF,
            known_at=AS_OF,
            occurred_at=AS_OF,
        )
    assert exc.value.code == PIPE_DEMOTE_CONDITIONS_UNMET


def test_a26_single_window_and_ci_cross_zero_only_alert() -> None:
    # 单窗显著变差：只告警不降级
    context = _context(4)
    record_week(context, _week(1, 0.115))
    record_week(context, _week(2, 0.118))
    single = assess_windows(build_windows(get_weeks(TENANT, context.feature_id, context.version)))
    assert single.should_demote is False
    assert "单窗" in single.significance_note
    assert single.conditions.two_consecutive_windows is False

    # CI 下界 ≤ 0：写「无显著证据」，不降级
    context2 = _context(5)
    outcome = monitor_8_weeks(
        context2,
        tuple(_week(i, w, ci_lower=-0.2) for i, w in enumerate(WORSENING_WAPES, start=1)),
        reason="CI跨0",
        audit_ref="audit-t07-005",
    )
    assert outcome.demoted is False
    assert "无显著证据" in outcome.assessment.significance_note
    assert outcome.assessment.conditions.ci_lower_positive is False


def test_a26_insufficient_sample_and_caliber_flip_no_point_estimate() -> None:
    context = _context(6)
    small = record_week(context, _week(1, 0.5, n_points=MIN_TRACKING_POINTS - 1))
    assert small.verdict == "证据不足"
    assert small.wape is None and small.delta_pp is None
    assert small.evaluable is False

    flipped = record_week(context, _week(2, 0.5, sign_flip=True))
    assert flipped.verdict == "证据不足"
    assert flipped.caliber_change_point is True
    assert flipped.delta_pp is None

    windows = build_windows(get_weeks(TENANT, context.feature_id, context.version))
    assert windows == ()


# ── A27/A29 降级透明：append-only + 主动通知 + 原因分类 + 对事不对人 ─────────────

def test_a29_append_only_notice_cause_and_wording() -> None:
    _, outcome = _run_demotion(7)
    notice = next(a for a in outcome.alerts if a.alert_type == ALERT_DEMOTION_NOTICE)

    with pytest.raises(PipelineError) as exc:
        append_alert(notice)
    assert exc.value.code == "PIPE_GATE_NOT_PASSED"  # 同事件重复追加被拒

    assert classify_cause() == CAUSE_FACTOR_FAILURE
    assert classify_cause(external_event_ref="evt_ext") == CAUSE_EXTERNAL_CHANGE
    assert classify_cause(caliber_change_point=True) == CAUSE_EXTERNAL_CHANGE

    bad_conditions = dict(notice.conditions_met)
    bad_conditions["n_at_least_400"] = False
    with pytest.raises(PipelineError) as exc:
        create_demotion_notice(
            tenant_id=TENANT,
            feature_id=notice.feature_id,
            version=notice.version,
            promote_ref=notice.promote_ref,
            week_index=8,
            delta_pp=1.5,
            ci_lower=0.4,
            n_points=800,
            conditions_met=bad_conditions,
            cause_class=CAUSE_FACTOR_FAILURE,
            as_of=AS_OF,
            known_at=AS_OF,
            occurred_at=AS_OF,
        )
    assert exc.value.code == PIPE_DEMOTE_CONDITIONS_UNMET

    for blame in ("这是你当初同意导致的", "客户同意有误", "责任在客户"):
        with pytest.raises(PipelineError):
            assert_no_blame_wording(blame)

    assert "与当初的启用判断无关" in notice.narrative
    assert "重新提交" in notice.narrative
    assert "导致" not in notice.narrative and "造成" not in notice.narrative
    original_narrative = notice.narrative

    resubmission = record_resubmission(
        notice.alert_id,
        tenant_id=TENANT,
        feature_id=notice.feature_id,
        business_explanation_ref="biz_explanation_t07",
        as_of=AS_OF,
    )
    assert resubmission.original_alert_id == notice.alert_id
    assert get_resubmissions(notice.alert_id) == (resubmission,)
    assert notice.narrative == original_narrative  # 原告警未被覆盖
    assert get_alerts(TENANT, feature_id=notice.feature_id) != ()


def test_a29_demotion_state_machine_reverse_only() -> None:
    with pytest.raises(StateMachineError):
        FACTOR_LIFECYCLE.assert_transition(LIFE_PUBLISHED, LIFE_DEMOTED)
    assert can_enter_prediction(LIFE_DEMOTED) is False
    assert FACTOR_LIFECYCLE.can_transition(LIFE_TRACKING, LIFE_DEMOTED) is True
    assert FACTOR_LIFECYCLE.can_transition(LIFE_ALERT, LIFE_DEMOTED) is True

    conditions = evaluate_four_conditions(DemotionEvidence(1.5, 0.4, 2, 800))
    forged = DemotionProof(
        tenant_id=TENANT,
        feature_id="feat-fake",
        version="1.0.0",
        promote_ref="pmt_fake",
        from_state=LIFE_TRACKING,
        conditions=conditions,
        reason="伪造",
        audit_ref="audit_fake",
        event_ref="evt_fake",
        demotion_ref="lcy_fake",
        as_of=AS_OF.isoformat(),
    )
    with pytest.raises(PipelineError) as exc:
        disable(forged)
    assert exc.value.code == "PIPE_GATE_NOT_PASSED"
    forged_sealed = DemotionProof(**{**forged.__dict__, "_bridge_sealed": True})
    with pytest.raises(PipelineError) as exc:
        disable(forged_sealed)
    assert exc.value.code == "PIPE_GATE_NOT_PASSED"


def test_a27_api_alert_filters_and_as_of_required() -> None:
    _run_demotion(8)
    client = _client()
    response = client.get(
        "/v1/pipeline/alerts/demotion",
        headers=_headers(),
        params={"alert_type": ALERT_DEMOTION_NOTICE, "as_of": AS_OF.isoformat()},
    )
    assert response.json()["code"] == "OK"
    assert all(
        row["alert_type"] == ALERT_DEMOTION_NOTICE
        for row in response.json()["data"]["alerts"]
    )
    missing_as_of = client.get("/v1/pipeline/alerts/demotion", headers=_headers())
    assert missing_as_of.status_code == 422
    assert missing_as_of.json()["code"] == PIPE_KNOWN_AT_ASSERT
