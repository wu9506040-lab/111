"""S-PIPE-T08 验收：A36（状态卡 / append-only 事件链 / 系统不推送）+ 五去向 + §8 六条话术。

判据来源：8步流水线-任务拆解.md §4 T08、8步流水线-设计.md §1.9/§2 接口14-15/
§3.3/§8/§8.1、SDD规格-8步流水线.md A36。

运行：cd E:/xiangmu && python -m pytest \
  backend/tests/acceptance/test_pipeline_t08_trace.py -v

所有输出均为真跑结果：五去向建卡、20 张卡字段逐张核对、六条话术逐条合规。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.services.pipeline.impact.impact_service import assert_no_causal_language
from backend.app.services.pipeline.monitor.alert import assert_no_blame_wording
from backend.app.services.pipeline.shared.errors import (
    PIPE_CALIBER_PENDING,
    PIPE_EVIDENCE_INSUFFICIENT,
    PIPE_GATE_NOT_PASSED,
    PIPE_KNOWN_AT_ASSERT,
    PIPE_NO_TIMESTAMP,
    PIPE_TRACE_NOT_FOUND,
    PipelineError,
)
from backend.app.services.pipeline.shared.state_machine import (
    ADMISSION_ENABLED,
    ADMISSION_REJECTED,
    STAGE_ACCESS,
    STAGE_CALIBER,
    STAGE_IMPACT,
    STAGE_PROBE,
    StateMachineError,
)
from backend.app.services.pipeline.trace import trace_service
from backend.app.services.pipeline.trace.api import router
from backend.app.services.pipeline.trace.trace_service import (
    DEMOTION_TEMPLATE,
    DELIVERY_MODE,
    FIVE_DESTINATIONS,
    QA_SCRIPTS,
    TraceEvent,
    append_event,
    clear_trace_store,
    get_card,
    get_events,
    list_cards,
    open_trace_card,
    record_destination,
    render_answer,
    transition_card,
)

TENANT = "tenant-t08"
AS_OF = datetime(2026, 12, 1, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _isolate_stores() -> None:
    clear_trace_store()


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def _headers(tenant: str = TENANT) -> dict[str, str]:
    return {"X-Tenant-Id": tenant}


def _open(source_ref: str, *, as_of: datetime = AS_OF):
    return open_trace_card(
        tenant_id=TENANT, source_ref=source_ref, as_of=as_of,
        known_at=as_of, occurred_at=as_of, probe_report_ref=f"prb-{source_ref}",
    )


REQUIRED_FIELDS = (
    "tenant_id", "source_ref", "probe_report_ref", "stage", "verdict", "admission_state",
    "source_label", "subgroup_scope", "stop_reason_code", "stop_reason_human", "next_action",
    "evidence_ref", "as_of", "known_at", "business_known_at", "business_known_approval_ref",
    "occurred_at", "upgrade_conditions", "missing_upgrade_conditions", "answer", "delivery_mode",
)


# ── A36：20 张卡逐张核对四态字段 / 来源标记 / 升级条件 / 事件链 ─────────────────

def test_a36_field_completeness_20_cards() -> None:
    for index in range(20):
        _open(f"src-t08-{index:02d}")

    rows = list_cards(TENANT, as_of=AS_OF)
    assert len(rows) == 20
    for row in rows:
        data = row.as_dict()
        assert all(key in data for key in REQUIRED_FIELDS)
        assert data["stage"] in (
            "接入", "探查", "口径确认", "影响面", "建因子", "回测", "稳健性",
            "推送", "生效", "监控", "终止",
        )
        assert data["admission_state"] in ("启用", "观察", "限子群", "拒绝")
        assert data["verdict"] in ("通过", "不通过", "证据不足", "待客户确认", "挂观察", "已终止")
        assert isinstance(data["source_label"], list)
        assert set(data["upgrade_conditions"]) == {"样本量", "连续性", "显著性", "无硬拦"}
        assert data["next_action"] in (
            "补时间戳", "确认口径", "补历史攒够 8-12 周", "补充说明后重提", "无需操作"
        )
        assert data["delivery_mode"] == "被动可查"
        assert len(get_events(TENANT, str(data["source_ref"]))) == 1

    print("\n=== A36 20 张状态卡字段齐全率实际输出 ===")
    print(f"建卡数              = {len(rows)}")
    complete = sum(all(k in r.as_dict() for k in REQUIRED_FIELDS) for r in rows)
    print(f"字段齐全率          = {complete}/20")
    print(f"每条事件链长度      = {len(get_events(TENANT, rows[0].source_ref))}")
    print(f"四态取值集合        = {sorted({r.admission_state for r in rows})}")
    print("==========================================\n")


# ── 五去向全建卡、客户主动查得 ─────────────────────────────────────────────────

def test_five_destinations_all_cards_queryable_via_api() -> None:
    client = _client()
    assert len(FIVE_DESTINATIONS) == 5
    table: list[str] = []
    for template in FIVE_DESTINATIONS:
        source = f"dest-{template.reason_code}"
        card = record_destination(
            tenant_id=TENANT, source_ref=source, reason_code=template.reason_code, as_of=AS_OF,
            evidence_ref=f"evd-{template.reason_code}",
        )
        assert card.stage == template.stage
        assert card.verdict == template.verdict
        assert card.admission_state == template.admission_state
        assert card.next_action == template.next_action
        assert card.stop_reason_human == template.answer

        response = client.get(
            f"/v1/pipeline/trace/{source}", headers=_headers(),
            params={"as_of": AS_OF.isoformat()},
        )
        assert response.status_code == 200  # 查到去向 ≠ 动作被拒（业务终态码）
        body = response.json()
        assert body["code"] == "OK"
        data = body["data"]
        assert data["stop_reason_code"] == template.reason_code
        assert data["stop_reason_human"] == template.answer
        assert data["next_action"] == template.next_action
        assert data["answer"] == template.answer
        assert len(data["events"]) == 1
        assert data["delivery_mode"] == "被动可查"
        table.append(
            f"{template.reason_code:36s} | stage={template.stage:5s} | "
            f"verdict={template.verdict:5s} | admission={template.admission_state:3s} | "
            f"next={template.next_action}"
        )

    print("\n=== 五去向建卡实际输出（客户主动查 GET /v1/pipeline/trace/{source_ref}）===")
    for line in table:
        print(line)
    print("==========================================================================\n")


# ── append-only 事件链：历史不删、不改 ─────────────────────────────────────────

def test_append_only_event_chain_and_illegal_transition() -> None:
    card = _open("src-chain")
    assert card.stage == STAGE_ACCESS

    transition_card(
        tenant_id=TENANT, source_ref="src-chain", to_stage=STAGE_PROBE,
        to_verdict="证据不足", as_of=AS_OF, known_at=AS_OF, occurred_at=AS_OF,
    )
    transition_card(
        tenant_id=TENANT, source_ref="src-chain", to_stage=STAGE_CALIBER,
        to_verdict="待客户确认", stop_reason_code=PIPE_CALIBER_PENDING,
        stop_reason_human="这张表已备好口径卡，等您做第一次确认。", next_action="确认口径",
        as_of=AS_OF, known_at=AS_OF, occurred_at=AS_OF,
    )
    history = [event.as_dict() for event in get_events(TENANT, "src-chain")]
    assert len(history) == 3
    assert history[0]["from_stage"] is None and history[0]["to_stage"] == STAGE_ACCESS

    record_destination(
        tenant_id=TENANT, source_ref="src-chain", reason_code=PIPE_EVIDENCE_INSUFFICIENT,
        as_of=AS_OF + timedelta(days=1), evidence_ref="evd-chain",
    )
    after = [event.as_dict() for event in get_events(TENANT, "src-chain")]
    assert len(after) == 4
    assert after[:3] == history  # 历史只追加，既有事件未被覆盖
    assert after[-1]["from_stage"] == STAGE_CALIBER
    assert after[-1]["to_stage"] == STAGE_IMPACT

    # 重复追加同一事件物理拒绝
    with pytest.raises(PipelineError) as exc:
        append_event(TraceEvent(
            tenant_id=TENANT, source_ref="src-chain", to_stage=STAGE_PROBE,
            to_verdict="证据不足", as_of=AS_OF, known_at=AS_OF, occurred_at=AS_OF,
            event_id=after[0]["event_id"],
        ))
    assert exc.value.code == PIPE_GATE_NOT_PASSED

    # 执行态非法跃迁（口径确认 → 生效）物理拒绝
    with pytest.raises(StateMachineError):
        transition_card(
            tenant_id=TENANT, source_ref="src-chain", to_stage="生效",
            to_verdict="通过", as_of=AS_OF, known_at=AS_OF, occurred_at=AS_OF,
        )

    # 四态拒绝为终态，不得再流转到启用
    rejected = open_trace_card(
        tenant_id=TENANT, source_ref="src-rejected", as_of=AS_OF,
        known_at=AS_OF, occurred_at=AS_OF, admission_state=ADMISSION_REJECTED,
    )
    assert rejected.admission_state == ADMISSION_REJECTED
    with pytest.raises(StateMachineError):
        transition_card(
            tenant_id=TENANT, source_ref="src-rejected", to_stage=STAGE_PROBE,
            to_verdict="证据不足", to_admission_state=ADMISSION_ENABLED,
            as_of=AS_OF, known_at=AS_OF, occurred_at=AS_OF,
        )

    print("\n=== append-only 事件链实际输出 ===")
    print(f"事件数              = {len(after)}")
    print(f"from/to 链           = "
          f"{[(e['from_stage'], e['to_stage']) for e in after]}")
    print(f"历史前3条未变        = {after[:3] == history}")
    print("================================\n")


def test_open_trace_card_idempotent() -> None:
    first = _open("src-idempotent")
    second = _open("src-idempotent")
    assert first == second
    assert len(get_events(TENANT, "src-idempotent")) == 1


# ── §8 六条一问一答：措辞合规、字段一致 ────────────────────────────────────────

def test_qa_scripts_six_compliant() -> None:
    assert len(QA_SCRIPTS) == 6
    templates = {item.reason_code: item for item in (*FIVE_DESTINATIONS, DEMOTION_TEMPLATE)}
    blame_words = ("导致", "造成", "同意错了", "你当初", "客户责任", "责任在客户")
    rows: list[str] = []
    for script in QA_SCRIPTS:
        assert script.reason_code in templates
        template = templates[script.reason_code]
        assert script.answer == template.answer
        assert script.stage == template.stage
        assert script.verdict == template.verdict
        assert script.next_action == template.next_action
        assert_no_causal_language(script.answer)
        assert_no_blame_wording(script.answer)
        for word in blame_words:
            assert word not in script.answer
        card = record_destination(
            tenant_id=TENANT, source_ref=f"qa-{script.reason_code}",
            reason_code=script.reason_code, as_of=AS_OF,
        )
        assert render_answer(card) == script.answer
        rows.append(f"Q: {script.question}\nA: {script.answer}")

    print("\n=== §8 一问一答 6 条话术抽查实际输出 ===")
    for index, row in enumerate(rows, start=1):
        print(f"[{index}] {row}")
    print("============================================\n")


# ── 接口 15：租户清单 + 五去向筛选；404 / 强制 as_of / 租户隔离 ────────────────

def test_api_list_filters_not_found_and_tenant_isolation() -> None:
    client = _client()
    for template in FIVE_DESTINATIONS:
        record_destination(
            tenant_id=TENANT, source_ref=f"list-{template.reason_code}",
            reason_code=template.reason_code, as_of=AS_OF,
        )

    all_rows = client.get(
        "/v1/pipeline/trace", headers=_headers(), params={"as_of": AS_OF.isoformat()}
    )
    assert all_rows.status_code == 200
    assert len(all_rows.json()["data"]["cards"]) == 5

    filtered = client.get(
        "/v1/pipeline/trace", headers=_headers(),
        params={"as_of": AS_OF.isoformat(), "stop_reason_code": PIPE_NO_TIMESTAMP},
    )
    assert [c["stop_reason_code"] for c in filtered.json()["data"]["cards"]] == [PIPE_NO_TIMESTAMP]

    by_verdict = client.get(
        "/v1/pipeline/trace", headers=_headers(),
        params={"as_of": AS_OF.isoformat(), "verdict": "挂观察"},
    )
    assert [c["verdict"] for c in by_verdict.json()["data"]["cards"]] == ["挂观察"]

    by_stage = client.get(
        "/v1/pipeline/trace", headers=_headers(),
        params={"as_of": AS_OF.isoformat(), "stage": STAGE_CALIBER},
    )
    assert [c["stage"] for c in by_stage.json()["data"]["cards"]] == [STAGE_CALIBER]

    other_tenant = client.get(
        "/v1/pipeline/trace", headers=_headers("tenant-other"),
        params={"as_of": AS_OF.isoformat()},
    )
    assert other_tenant.json()["data"]["cards"] == []

    missing = client.get("/v1/pipeline/trace/none", headers=_headers(),
                         params={"as_of": AS_OF.isoformat()})
    assert missing.status_code == 404
    assert missing.json()["code"] == PIPE_TRACE_NOT_FOUND

    no_as_of = client.get("/v1/pipeline/trace", headers=_headers())
    assert no_as_of.status_code == 422
    assert no_as_of.json()["code"] == PIPE_KNOWN_AT_ASSERT

    bad_filter = client.get(
        "/v1/pipeline/trace", headers=_headers(),
        params={"as_of": AS_OF.isoformat(), "verdict": "自动通过"},
    )
    assert bad_filter.status_code == 409  # PIPE_GATE_NOT_PASSED 权威映射为 409
    assert bad_filter.json()["code"] == PIPE_GATE_NOT_PASSED


# ── known_at 断言 / 三时间字段 fail-closed ────────────────────────────────────

def test_known_at_assert_and_time_fields_fail_closed() -> None:
    with pytest.raises(PipelineError) as exc:
        open_trace_card(
            tenant_id=TENANT, source_ref="src-future", as_of=AS_OF,
            known_at=AS_OF + timedelta(days=1), occurred_at=AS_OF,
        )
    assert exc.value.code == PIPE_KNOWN_AT_ASSERT
    assert get_card(TENANT, "src-future") is None

    with pytest.raises(PipelineError):
        open_trace_card(
            tenant_id=TENANT, source_ref="src-future2", as_of=AS_OF,
            known_at=AS_OF, occurred_at=AS_OF + timedelta(days=1),
        )

    with pytest.raises(PipelineError) as biz:
        open_trace_card(
            tenant_id=TENANT, source_ref="src-biz", as_of=AS_OF,
            known_at=AS_OF, occurred_at=AS_OF,
            business_known_at=AS_OF - timedelta(days=1), business_known_approval_ref=None,
        )
    assert biz.value.code == PIPE_GATE_NOT_PASSED

    card = _open("src-read-assert")
    client = _client()
    early = client.get(
        f"/v1/pipeline/trace/{card.source_ref}", headers=_headers(),
        params={"as_of": (AS_OF - timedelta(days=1)).isoformat()},
    )
    assert early.status_code == 422
    assert early.json()["code"] == PIPE_KNOWN_AT_ASSERT

    early_list = client.get(
        "/v1/pipeline/trace", headers=_headers(),
        params={"as_of": (AS_OF - timedelta(days=1)).isoformat()},
    )
    assert early_list.status_code == 422
    assert early_list.json()["code"] == PIPE_KNOWN_AT_ASSERT


# ── 系统不推送：只读被动可查，无 push / notify 出口 ────────────────────────────

def test_no_active_push_of_trace_card() -> None:
    assert DELIVERY_MODE == "被动可查"
    push_like = [
        name for name in vars(trace_service)
        if any(word in name.lower() for word in ("push", "notify", "alert"))
        and callable(vars(trace_service)[name])
    ]
    assert push_like == []

    methods = {method for route in router.routes for method in getattr(route, "methods", set())}
    assert methods == {"GET"}  # 状态卡只有主动查询入口

    card = _open("src-no-push")
    data = card.as_dict()
    assert "notified" not in data and "notice_ref" not in data
    assert data["delivery_mode"] == "被动可查"

    response = _client().get(
        f"/v1/pipeline/trace/{card.source_ref}", headers=_headers(),
        params={"as_of": AS_OF.isoformat()},
    )
    assert "系统不推送状态卡" in response.json()["message"]
