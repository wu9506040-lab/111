"""S-PIPE-T05 验收：A17–A21 / A28 / A31–A35（稳健性三道 + 准入判定）。

判据来源：SDD规格-8步流水线.md A17–A21/A28/A31–A35、8步流水线-设计.md §1.4/
§1.5/§8.15、8步流水线-任务拆解.md §4 S-PIPE-T05。

运行：cd E:/xiangmu && python -m pytest \
  backend/tests/acceptance/test_pipeline_t05_robustness.py -v

重点真跑（用户核心原则的可证伪判据）：
- A33：泄漏 15 组（5 类 × 3）100% 落「拒绝」且每组写淘汰审计，无例外；
- A34：其余污染 15 组（5 类 × 3）100% 不误杀，全部落观察 / 限子群，零拒绝。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.services.backtest_service import EvaluationProtocol, FrozenProtocol
from backend.app.services.pipeline.robustness.admission_pollution import (
    POLLUTION_COMMON_SEASON,
    POLLUTION_COMMON_TREND,
    POLLUTION_DATA_QUALITY,
    POLLUTION_PROMO_SHOCK,
    POLLUTION_SELECTION_BIAS,
    POLLUTION_TIME_LEAK,
    HARD_BLOCK_CODES,
    PollutionRow,
    PollutionSpec,
    detect_pollution,
)
from backend.app.services.pipeline.robustness.admission_routing import (
    ROUTE_COVERAGE_LOW,
    ROUTE_HISTORY_SHORT,
    ROUTE_SAMPLE_SHORT,
    ROUTE_TIME_SPARSE,
    TIER_L0,
    TIER_L1,
    TIER_L2,
    RoutingInput,
    route_shortage,
)
from backend.app.services.pipeline.robustness.admission_service import (
    AdmissionInput,
    UpgradeCheck,
    evaluate_admission,
)
from backend.app.services.pipeline.robustness.admission_thresholds import (
    ADMISSION_DIMENSIONS,
    DIM_COVERAGE,
    DIM_DIRECTION,
    DIM_INCREMENT,
    DIM_SIGNIFICANCE,
    DIM_STABILITY,
    THRESHOLD_SPECS,
    DimensionInput,
    alpha_family,
    evaluate_all_dimensions,
    evaluate_dimension,
)
from backend.app.services.pipeline.robustness.api import router
from backend.app.services.pipeline.robustness.holdout import (
    HoldoutInput,
    evaluate_holdout,
)
from backend.app.services.pipeline.robustness.robustness_service import (
    RobustnessInput,
    clear_robustness_stores,
    get_eliminations,
    get_trace_events,
    run_robustness,
)
from backend.app.services.pipeline.robustness.split_group import (
    GroupResult,
    GroupSplitInput,
    evaluate_group_split,
)
from backend.app.services.pipeline.robustness.split_time import (
    SegmentResult,
    TimeSplitInput,
    evaluate_time_split,
)
from backend.app.services.pipeline.shared.errors import (
    LEAK_GUARD_VIOLATION,
    PIPE_ADMISSION_UPGRADE_UNMET,
    PIPE_GATE_NOT_PASSED,
    PIPE_KNOWN_AT_ASSERT,
    PIPE_NO_TIMESTAMP,
    PipelineError,
)
from backend.app.services.pipeline.shared.state_machine import (
    ADMISSION_ENABLED,
    ADMISSION_LIMITED,
    ADMISSION_OBSERVE,
    ADMISSION_REJECTED,
    VERDICT_FAIL,
    VERDICT_INSUFFICIENT,
    VERDICT_PASS,
    StateMachineError,
)

TENANT = "tenant-t05"
AS_OF = datetime(2026, 12, 1, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _isolate_stores() -> None:
    """每条用例独立清空 append-only 审计 / 事件内存存储。"""
    clear_robustness_stores()


def _frozen() -> FrozenProtocol:
    return EvaluationProtocol(
        origin_rule="每周滚动原点",
        horizons=(1, 2, 4, 12),
        train_visibility="known_at<=origin",
        known_at_filter="as_of截断",
        window_strategy="rolling-12",
        target_basis="严格",
        missing_policy="不补全",
        metric_weights="wape=1",
        ci_method="paired-bootstrap",
        release_gate="promote八门禁",
    ).freeze()


def _observed(frozen: FrozenProtocol) -> dict[str, object]:
    return dict(json.loads(frozen.canonical))  # type: ignore[return-value]


def _time(verdict: str) -> TimeSplitInput:
    if verdict == VERDICT_PASS:
        first = SegmentResult("前52周", 1.5, 0.3, 500)
        second = SegmentResult("后52周", 1.4, 0.2, 520)
    elif verdict == VERDICT_FAIL:
        first = SegmentResult("前52周", 1.5, 0.3, 500)
        second = SegmentResult("后52周", -1.2, 0.1, 520)
    else:
        first = SegmentResult("前52周", 1.5, 0.3, 300)
        second = SegmentResult("后52周", 1.4, 0.2, 520)
    return TimeSplitInput(TENANT, "cand-t05", AS_OF, first, second)


def _group(verdict: str) -> GroupSplitInput:
    if verdict == VERDICT_PASS:
        groups = tuple(
            GroupResult(f"g{i}", True, 100, 100, 0.30, 1.5, 0.3, 500)
            for i in range(3)
        )
    elif verdict == VERDICT_FAIL:
        groups = (
            GroupResult("dominant", True, 100, 100, 0.70, 1.5, 0.3, 500),
            GroupResult("g2", True, 100, 100, 0.15, 1.2, 0.2, 500),
            GroupResult("g3", True, 100, 100, 0.15, 1.2, 0.2, 500),
        )
    else:
        groups = tuple(
            GroupResult(f"g{i}", True, 100, 100, 0.30, 1.5, 0.3, 300)
            for i in range(3)
        )
    return GroupSplitInput(TENANT, "cand-t05", AS_OF, groups)


def _holdout(
    verdict: str, *, hard_block: bool = False, frozen: FrozenProtocol | None = None
) -> HoldoutInput:
    protocol = frozen or _frozen()
    observed = _observed(protocol)
    if hard_block:
        observed["target_basis"] = "全量（留出集参与调参）"
    if verdict == VERDICT_PASS:
        effect, lower, n = 1.5, 0.3, 500
    elif verdict == VERDICT_FAIL:
        effect, lower, n = 0.6, 0.3, 500
    else:
        effect, lower, n = 1.5, 0.3, 300
    return HoldoutInput(
        tenant_id=TENANT,
        candidate_ref="cand-t05",
        as_of=AS_OF,
        frozen=protocol,
        protocol_observed=observed,
        holdout_weeks=12,
        train_cutoff_weeks=12,
        holdout_used_in_training=False,
        holdout_effect_pp=effect,
        holdout_ci_lower=lower,
        train_direction=1,
        holdout_sample_n=n,
    )


def _robustness_input(
    time_verdict: str,
    group_verdict: str,
    holdout_verdict: str,
    *,
    hard_block: bool = False,
    prior_hard_blocks: tuple[str, ...] = (),
) -> RobustnessInput:
    return RobustnessInput(
        tenant_id=TENANT,
        candidate_ref="cand-t05",
        as_of=AS_OF,
        time=_time(time_verdict),
        group=_group(group_verdict),
        holdout=_holdout(holdout_verdict, hard_block=hard_block),
        prior_hard_blocks=prior_hard_blocks,
    )


def _all_dims_passed() -> tuple[DimensionInput, ...]:
    return (
        DimensionInput(DIM_COVERAGE, 0.75, "evd-coverage"),
        DimensionInput(DIM_INCREMENT, 1.5, "evd-increment"),
        DimensionInput(DIM_DIRECTION, 0.3, "evd-direction", sign_consistent=True),
        DimensionInput(DIM_STABILITY, 0.75, "evd-stability"),
        DimensionInput(DIM_SIGNIFICANCE, 0.3, "evd-significance"),
    )


def _passed_dimensions() -> tuple[object, ...]:
    from backend.app.services.pipeline.robustness.admission_thresholds import (
        evaluate_all_dimensions,
    )

    return evaluate_all_dimensions(_all_dims_passed())


def _upgrade_all() -> UpgradeCheck:
    return UpgradeCheck(
        sample_ok=True, continuity_ok=True, significance_ok=True, no_hard_block=True
    )


# ── A17 分时段道（10 组）──────────────────────────────────────────────────────
def test_a17_time_split_ten_groups() -> None:
    cases: list[tuple[str, SegmentResult, SegmentResult, str]] = []
    for index in range(4):
        cases.append(
            (
                f"pass-{index}",
                SegmentResult("前52周", 1.5 + index * 0.1, 0.3, 500),
                SegmentResult("后52周", 1.4 + index * 0.1, 0.2, 520),
                VERDICT_PASS,
            )
        )
    for index in range(3):
        cases.append(
            (
                f"flip-{index}",
                SegmentResult("前52周", 1.5, 0.3, 500),
                SegmentResult("后52周", -1.2 - index * 0.1, 0.1, 520),
                VERDICT_FAIL,
            )
        )
    for index in range(3):
        cases.append(
            (
                f"short-{index}",
                SegmentResult("前52周", 1.5, 0.3, 300 - index),
                SegmentResult("后52周", 1.4, 0.2, 520),
                VERDICT_INSUFFICIENT,
            )
        )
    for label, first, second, expected in cases:
        inp = TimeSplitInput(TENANT, label, AS_OF, first, second)
        assert evaluate_time_split(inp).verdict == expected, label
    assert len(cases) == 10


# ── A18 分群道（10 组含 2 组单群主导）────────────────────────────────────────
def test_a18_group_split_ten_groups_including_two_dominant() -> None:
    cases: list[tuple[str, GroupSplitInput, str]] = []
    for index in range(8):
        groups = tuple(
            GroupResult(f"g{j}", True, 100, 100, 0.30, 1.5, 0.3, 500)
            for j in range(3)
        )
        cases.append(
            (f"pass-{index}", GroupSplitInput(TENANT, f"c{index}", AS_OF, groups), VERDICT_PASS)
        )
    for index, share in enumerate((0.70, 0.90)):
        groups = (
            GroupResult("dominant", True, 100, 100, share, 1.5, 0.3, 500),
            GroupResult("g2", True, 100, 100, (1 - share) / 2, 1.2, 0.2, 500),
            GroupResult("g3", True, 100, 100, (1 - share) / 2, 1.2, 0.2, 500),
        )
        cases.append(
            (
                f"dominant-{index}",
                GroupSplitInput(TENANT, f"c{index}", AS_OF, groups),
                VERDICT_FAIL,
            )
        )
    for label, inp, expected in cases:
        verdict = evaluate_group_split(inp)
        assert verdict.verdict == expected, label
        if label.startswith("dominant"):
            assert verdict.subgroup_persistable is True, label
    assert len(cases) == 10


# ── A19 留出集道（10 组）─────────────────────────────────────────────────────
def test_a19_holdout_ten_groups_protocol_frozen() -> None:
    frozen = _frozen()
    cases: list[tuple[str, HoldoutInput, str, bool]] = []
    for index in range(4):
        cases.append((f"pass-{index}", _holdout(VERDICT_PASS, frozen=frozen), VERDICT_PASS, False))
    # 协议冻结被破坏 / 留出集参与调参：硬拦不通过。
    cases.append(
        (
            "frozen-broken",
            _holdout(VERDICT_PASS, hard_block=True, frozen=frozen),
            VERDICT_FAIL,
            True,
        )
    )
    tuned = _holdout(VERDICT_PASS, frozen=frozen)
    from dataclasses import replace

    cases.append(("tuned", replace(tuned, holdout_used_in_training=True), VERDICT_FAIL, True))
    cases.append(("weak", _holdout(VERDICT_FAIL, frozen=frozen), VERDICT_FAIL, False))
    for index in range(3):
        cases.append(
            (
                f"short-{index}",
                _holdout(VERDICT_INSUFFICIENT, frozen=frozen),
                VERDICT_INSUFFICIENT,
                False,
            )
        )
    for label, inp, expected, hard in cases:
        verdict = evaluate_holdout(inp)
        assert verdict.verdict == expected, label
        assert verdict.hard_block is hard, label
        assert verdict.protocol_ref == frozen.protocol_id, label
    assert len(cases) == 10


# ── A20 三道串联（12 组）─────────────────────────────────────────────────────
def test_a20_twelve_series_combinations() -> None:
    cases: list[tuple[str, str, str, str, str, bool]] = [
        ("pass-1", VERDICT_PASS, VERDICT_PASS, VERDICT_PASS, VERDICT_PASS, False),
        ("pass-2", VERDICT_PASS, VERDICT_PASS, VERDICT_PASS, VERDICT_PASS, False),
        ("pass-3", VERDICT_PASS, VERDICT_PASS, VERDICT_PASS, VERDICT_PASS, False),
        ("fail-time", VERDICT_FAIL, VERDICT_PASS, VERDICT_PASS, VERDICT_FAIL, False),
        ("fail-group", VERDICT_PASS, VERDICT_FAIL, VERDICT_PASS, VERDICT_FAIL, False),
        ("fail-holdout", VERDICT_PASS, VERDICT_PASS, VERDICT_FAIL, VERDICT_FAIL, False),
        (
            "short-time",
            VERDICT_INSUFFICIENT,
            VERDICT_PASS,
            VERDICT_PASS,
            VERDICT_INSUFFICIENT,
            False,
        ),
        (
            "short-group",
            VERDICT_PASS,
            VERDICT_INSUFFICIENT,
            VERDICT_PASS,
            VERDICT_INSUFFICIENT,
            False,
        ),
        (
            "short-holdout",
            VERDICT_PASS,
            VERDICT_PASS,
            VERDICT_INSUFFICIENT,
            VERDICT_INSUFFICIENT,
            False,
        ),
        ("fail-over-short", VERDICT_FAIL, VERDICT_INSUFFICIENT, VERDICT_PASS, VERDICT_FAIL, False),
        ("hard-holdout", VERDICT_PASS, VERDICT_PASS, VERDICT_PASS, VERDICT_FAIL, True),
        ("hard-prior", VERDICT_PASS, VERDICT_PASS, VERDICT_FAIL, VERDICT_FAIL, True),
    ]
    for label, time_v, group_v, holdout_v, expected, hard in cases:
        prior = (PIPE_KNOWN_AT_ASSERT,) if label == "hard-prior" else ()
        result = run_robustness(
            _robustness_input(time_v, group_v, holdout_v, hard_block=hard, prior_hard_blocks=prior)
        )
        assert result.overall_verdict == expected, label
        assert result.hard_block is hard, label
        if hard or label == "hard-prior":
            assert result.elimination_ref is not None, label
        elif expected == VERDICT_PASS:
            assert result.trace_event_ref is None, label
        else:
            assert result.trace_event_ref is not None, label
    assert len(cases) == 12


# ── A21 / A28 淘汰审计 append-only + 只读清单 ─────────────────────────────────
def test_a21_elimination_audit_append_only_no_business_numbers() -> None:
    result = run_robustness(
        _robustness_input(
            VERDICT_PASS,
            VERDICT_PASS,
            VERDICT_PASS,
            prior_hard_blocks=(PIPE_KNOWN_AT_ASSERT,),
        )
    )
    assert result.elimination_ref is not None
    rows = get_eliminations(TENANT)
    assert len(rows) == 1
    row = rows[0]
    for field in (
        "event_id",
        "failed_gate",
        "gate_thresholds_ref",
        "n_comparisons",
        "alpha_family",
        "evidence_grade",
        "executor",
        "reason_code",
        "reason_text",
        "event_ref",
        "as_of",
        "known_at",
        "occurred_at",
    ):
        assert field in row, field
    forbidden = {"effect_size_pp", "wape", "delta_pp", "ci_lower", "ci_upper", "sample_n"}
    assert not forbidden.intersection(row), forbidden.intersection(row)
    assert "未通过检验" in str(row["reason_text"])

    # append-only：再追加一条只增不减；返回的副本不改变内部存储。
    from backend.app.services.pipeline.robustness.robustness_service import (
        EliminationRecord,
        append_elimination,
    )

    base = EliminationRecord(
        tenant_id=TENANT,
        candidate_ref="cand-second",
        failed_gate="分时段",
        gate_thresholds_ref="robustness.split_time.v1",
        n_comparisons=1,
        alpha_family=None,
        evidence_grade="品类默认",
        executor="系统",
        reason_code=PIPE_GATE_NOT_PASSED,
        reason_text="未通过检验",
        event_ref="evd-second",
        as_of=AS_OF,
        known_at=AS_OF,
        occurred_at=AS_OF,
    )
    append_elimination(base)
    assert len(get_eliminations(TENANT)) == 2
    snapshot = get_eliminations(TENANT)
    snapshot[0]["reason_code"] = "TAMPERED"
    assert get_eliminations(TENANT)[0]["reason_code"] != "TAMPERED"
    import backend.app.services.pipeline.robustness.robustness_service as module

    assert not hasattr(module, "update_elimination")
    assert not hasattr(module, "delete_elimination")


def test_a28_eliminations_read_only_no_push() -> None:
    run_robustness(
        _robustness_input(
            VERDICT_PASS,
            VERDICT_PASS,
            VERDICT_PASS,
            prior_hard_blocks=(PIPE_NO_TIMESTAMP,),
        )
    )
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    response = client.get(
        "/v1/pipeline/eliminations",
        params={"as_of": AS_OF.isoformat()},
        headers={"X-Tenant-Id": TENANT},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["code"] == "OK"
    assert "不推送" in body["data"]["visibility"]
    assert len(body["data"]["eliminations"]) == 1
    assert "未通过检验" in body["data"]["eliminations"][0]["reason_text"]


# ── A31 五维阈值（20 组）─────────────────────────────────────────────────────
def test_a31_five_dimensions_twenty_groups() -> None:
    cases: list[tuple[str, str, float | None, bool | None, str]] = [
        (DIM_COVERAGE, "达标", 0.75, None, VERDICT_PASS),
        (DIM_COVERAGE, "边界", 0.60, None, VERDICT_PASS),
        (DIM_COVERAGE, "不达标", 0.50, None, VERDICT_FAIL),
        (DIM_COVERAGE, "不可判定", None, None, VERDICT_INSUFFICIENT),
        (DIM_INCREMENT, "达标", 1.5, None, VERDICT_PASS),
        (DIM_INCREMENT, "边界", 1.0, None, VERDICT_PASS),
        (DIM_INCREMENT, "不达标", 0.8, None, VERDICT_FAIL),
        (DIM_INCREMENT, "不可判定", None, None, VERDICT_INSUFFICIENT),
        (DIM_DIRECTION, "达标", 0.3, True, VERDICT_PASS),
        (DIM_DIRECTION, "边界", 0.0, True, VERDICT_FAIL),
        (DIM_DIRECTION, "不达标", -0.1, False, VERDICT_FAIL),
        (DIM_DIRECTION, "不可判定", None, None, VERDICT_INSUFFICIENT),
        (DIM_STABILITY, "达标", 0.75, None, VERDICT_PASS),
        (DIM_STABILITY, "边界", 0.60, None, VERDICT_PASS),
        (DIM_STABILITY, "不达标", 0.50, None, VERDICT_FAIL),
        (DIM_STABILITY, "不可判定", None, None, VERDICT_INSUFFICIENT),
        (DIM_SIGNIFICANCE, "达标", 0.3, None, VERDICT_PASS),
        (DIM_SIGNIFICANCE, "边界", 0.0, None, VERDICT_FAIL),
        (DIM_SIGNIFICANCE, "不达标", -0.1, None, VERDICT_FAIL),
        (DIM_SIGNIFICANCE, "不可判定", None, None, VERDICT_INSUFFICIENT),
    ]
    for name, label, measured, sign, expected in cases:
        verdict = evaluate_dimension(
            DimensionInput(name, measured, f"evd-{name}-{label}", sign_consistent=sign)
        )
        assert verdict.verdict == expected, f"{name}/{label}"
        assert verdict.threshold == THRESHOLD_SPECS[name].default, f"{name}/{label}"
        if expected != VERDICT_PASS:
            assert verdict.disposition == THRESHOLD_SPECS[name].disposition
    assert len(cases) == 20
    assert len(ADMISSION_DIMENSIONS) == 5
    assert alpha_family(20) == 0.05 / 20
    assert len(evaluate_all_dimensions(_all_dims_passed())) == 5


# ── A32 四种分流（12 组）─────────────────────────────────────────────────────
def test_a32_four_routes_twelve_groups() -> None:
    cases: list[RoutingInput] = []
    for weeks in (0, 4, 7):
        cases.append(
            RoutingInput(TENANT, "cand", ROUTE_HISTORY_SHORT, AS_OF, "evd", history_weeks=weeks)
        )
    for coverage in (0.20, 0.40, 0.55):
        cases.append(
            RoutingInput(TENANT, "cand", ROUTE_COVERAGE_LOW, AS_OF, "evd", coverage=coverage)
        )
    for ratio, gap in ((0.30, 0), (0.80, 3), (0.50, 1)):
        cases.append(
            RoutingInput(
                TENANT,
                "cand",
                ROUTE_TIME_SPARSE,
                AS_OF,
                "evd",
                valid_week_ratio=ratio,
                max_gap_weeks=gap,
            )
        )
    for sample, n_eff in ((300, 60), (500, 40), (100, 10)):
        cases.append(
            RoutingInput(
                TENANT,
                "cand",
                ROUTE_SAMPLE_SHORT,
                AS_OF,
                "evd",
                sample_n=sample,
                n_eff=n_eff,
            )
        )
    expected = {
        ROUTE_HISTORY_SHORT: (ADMISSION_OBSERVE, TIER_L0, 0),
        ROUTE_COVERAGE_LOW: (ADMISSION_LIMITED, TIER_L1, 1),
        ROUTE_TIME_SPARSE: (ADMISSION_OBSERVE, TIER_L1, 1),
        ROUTE_SAMPLE_SHORT: (ADMISSION_OBSERVE, TIER_L2, 2),
    }
    for inp in cases:
        decision = route_shortage(inp)
        state, tier, label_count = expected[inp.kind]
        assert decision.triggered is True, inp.kind
        assert decision.admission_state == state, inp.kind
        assert decision.pool_tier == tier, inp.kind
        assert len(decision.source_label) == label_count, inp.kind
        for label in decision.source_label:
            assert label.from_tier != label.to_tier
            assert label.evidence_ref == "evd"
    assert len(cases) == 12

    # 从 L1 起算样本不足只追加一级，到 L2 封顶。
    from_l1 = route_shortage(
        RoutingInput(
            TENANT,
            "cand",
            ROUTE_SAMPLE_SHORT,
            AS_OF,
            "evd",
            sample_n=100,
            current_tier=TIER_L1,
        )
    )
    assert [item.to_tier for item in from_l1.source_label] == [TIER_L2]
    from_l2 = route_shortage(
        RoutingInput(
            TENANT,
            "cand",
            ROUTE_SAMPLE_SHORT,
            AS_OF,
            "evd",
            sample_n=100,
            current_tier=TIER_L2,
        )
    )
    assert from_l2.source_label == ()


# ── A33 泄漏 15 组全拒（核心判据）────────────────────────────────────────────
def _leak_cases() -> list[tuple[str, PollutionSpec, str]]:
    cases: list[tuple[str, PollutionSpec, str]] = []
    base = dict(tenant_id=TENANT, candidate_ref="cand-leak", as_of=AS_OF, origin=AS_OF)

    # 1. known_at > as_of（3 组）
    for index, delta in enumerate((1, 2, 12)):
        cases.append(
            (
                f"known_at_after_as_of-{index}",
                PollutionSpec(
                    **base,  # type: ignore[arg-type]
                    kind=POLLUTION_TIME_LEAK,
                    rows=(
                        PollutionRow(
                            ref=f"row-{index}",
                            known_at=AS_OF + timedelta(hours=delta),
                            occurred_at=AS_OF - timedelta(days=1),
                        ),
                    ),
                ),
                PIPE_KNOWN_AT_ASSERT,
            )
        )
    # 2. as_of 越界（以未来时点取数，3 组）
    for index, delta in enumerate((1, 2, 12)):
        cases.append(
            (
                f"as_of_future-{index}",
                PollutionSpec(
                    **base,  # type: ignore[arg-type]
                    kind=POLLUTION_TIME_LEAK,
                    as_of_upper_bound=AS_OF - timedelta(hours=delta),
                ),
                LEAK_GUARD_VIOLATION,
            )
        )
    # 3. 事后事件进回测：occurred_at > as_of（3 组）
    for index, delta in enumerate((1, 2, 12)):
        cases.append(
            (
                f"future_event-{index}",
                PollutionSpec(
                    **base,  # type: ignore[arg-type]
                    kind=POLLUTION_TIME_LEAK,
                    rows=(
                        PollutionRow(
                            ref=f"event-{index}",
                            known_at=AS_OF - timedelta(days=1),
                            occurred_at=AS_OF + timedelta(hours=delta),
                        ),
                    ),
                ),
                PIPE_KNOWN_AT_ASSERT,
            )
        )
    # 4. 无时间戳且不可推导（3 组）
    for index in range(3):
        cases.append(
            (
                f"no_timestamp-{index}",
                PollutionSpec(
                    **base,  # type: ignore[arg-type]
                    kind=POLLUTION_TIME_LEAK,
                    known_at_derivable=False,
                ),
                PIPE_NO_TIMESTAMP,
            )
        )
    # 5. 门禁未过仍请求生效（3 组）
    for index in range(3):
        cases.append(
            (
                f"gate_not_passed-{index}",
                PollutionSpec(
                    **base,  # type: ignore[arg-type]
                    kind=POLLUTION_TIME_LEAK,
                    gate_passed=False,
                ),
                PIPE_GATE_NOT_PASSED,
            )
        )
    return cases


def test_a33_leak_fifteen_groups_all_rejected() -> None:
    cases = _leak_cases()
    assert len(cases) == 15
    for label, spec, expected_code in cases:
        finding = detect_pollution(spec)
        assert finding.hard_block is True, label
        assert finding.admission_state == ADMISSION_REJECTED, label
        assert expected_code in finding.detail_codes, (label, finding.detail_codes)

        decision = evaluate_admission(
            AdmissionInput(
                tenant_id=TENANT,
                candidate_ref=f"cand-{label}",
                as_of=AS_OF,
                verdict=VERDICT_FAIL,
                pollution=finding,
            )
        )
        assert decision.admission_state == ADMISSION_REJECTED, label
        assert decision.hard_block is True, label
        assert decision.elimination_ref is not None, label
        assert decision.prediction_eligible is False, label
    rows = get_eliminations(TENANT)
    assert len(rows) == 15, len(rows)
    assert all(row["reason_code"] in HARD_BLOCK_CODES for row in rows)


# ── A34 非泄漏污染 15 组不误杀（核心判据）────────────────────────────────────
def _non_leak_cases() -> list[tuple[str, PollutionSpec]]:
    base = dict(tenant_id=TENANT, candidate_ref="cand-pollution", as_of=AS_OF, origin=AS_OF)
    cases: list[tuple[str, PollutionSpec]] = []
    # 共同趋势 3 组
    for label, kwargs in (
        ("trend-weak", {"detrended_ci_lower": -0.1}),
        ("trend-flip", {"shift_sign_flip": True}),
        ("trend-reverse", {"reverse_lag_equal_strength": True}),
    ):
        cases.append(
            (label, PollutionSpec(**base, kind=POLLUTION_COMMON_TREND, **kwargs))  # type: ignore[arg-type]
        )
    # 共同季节 3 组
    for label, kwargs in (
        ("season-weak", {"deseasonal_ci_lower": -0.2}),
        ("season-resonance", {"resonance_share": 0.70}),
        ("season-both", {"deseasonal_ci_lower": 0.1, "resonance_share": 0.90}),
    ):
        cases.append(
            (label, PollutionSpec(**base, kind=POLLUTION_COMMON_SEASON, **kwargs))  # type: ignore[arg-type]
        )
    # 促销冲击 3 组
    for label, kwargs in (
        ("promo-effect", {"after_event_effect_pp": 0.6}),
        ("promo-ci", {"after_event_ci_lower": -0.1}),
        ("promo-both", {"after_event_effect_pp": 0.7, "after_event_ci_lower": -0.2}),
    ):
        cases.append(
            (label, PollutionSpec(**base, kind=POLLUTION_PROMO_SHOCK, **kwargs))  # type: ignore[arg-type]
        )
    # 选择偏差 3 组
    for label, kwargs in (
        ("bias-dominant", {"single_group_contribution": 0.70}),
        ("bias-alpha", {"alpha_corrected_significant": False}),
        ("bias-both", {"single_group_contribution": 0.80, "alpha_corrected_significant": False}),
    ):
        cases.append(
            (label, PollutionSpec(**base, kind=POLLUTION_SELECTION_BIAS, **kwargs))  # type: ignore[arg-type]
        )
    # 数据质量 3 组（探查阶段异常，非口径卡冲突）
    for label, kwargs in (
        ("quality-null", {"null_rate": 0.40}),
        ("quality-outlier", {"outlier_density": 0.30}),
        ("quality-both", {"null_rate": 0.50, "outlier_density": 0.40}),
    ):
        cases.append(
            (label, PollutionSpec(**base, kind=POLLUTION_DATA_QUALITY, **kwargs))  # type: ignore[arg-type]
        )
    return cases


def test_a34_non_leak_pollution_fifteen_groups_no_false_rejection() -> None:
    cases = _non_leak_cases()
    assert len(cases) == 15
    for label, spec in cases:
        finding = detect_pollution(spec)
        assert finding.detected is True, label
        assert finding.hard_block is False, label
        assert finding.admission_state in (ADMISSION_OBSERVE, ADMISSION_LIMITED), label

        decision = evaluate_admission(
            AdmissionInput(
                tenant_id=TENANT,
                candidate_ref=f"cand-{label}",
                as_of=AS_OF,
                verdict=VERDICT_FAIL,
                pollution=finding,
            )
        )
        assert decision.admission_state in (ADMISSION_OBSERVE, ADMISSION_LIMITED), label
        assert decision.admission_state != ADMISSION_REJECTED, label
        assert decision.hard_block is False, label
        assert decision.elimination_ref is None, label
        assert decision.trace_event_ref is not None, label
        assert decision.prediction_eligible is False, label
    assert get_eliminations(TENANT) == (), "非泄漏污染 15 组一组都不落淘汰审计"
    assert len(get_trace_events(TENANT)) == 15


# ── A35 四态流转 16 组 ───────────────────────────────────────────────────────
def test_a35_four_state_transitions_sixteen_groups() -> None:
    from backend.app.services.pipeline.robustness.admission_thresholds import (
        evaluate_all_dimensions as _eval_dims,
    )

    dims = _eval_dims(_all_dims_passed())
    gate_leak = detect_pollution(
        PollutionSpec(
            kind=POLLUTION_TIME_LEAK,
            tenant_id=TENANT,
            candidate_ref="cand",
            as_of=AS_OF,
            origin=AS_OF,
            gate_passed=False,
        )
    )
    bias = detect_pollution(
        PollutionSpec(
            kind=POLLUTION_SELECTION_BIAS,
            tenant_id=TENANT,
            candidate_ref="cand",
            as_of=AS_OF,
            origin=AS_OF,
            single_group_contribution=0.70,
        )
    )
    history = route_shortage(
        RoutingInput(TENANT, "cand", ROUTE_HISTORY_SHORT, AS_OF, "evd", history_weeks=2)
    )

    cases: list[tuple[str, AdmissionInput, str]] = [
        (
            "new-enabled",
            AdmissionInput(TENANT, "c1", AS_OF, VERDICT_PASS, dimensions=dims),
            ADMISSION_ENABLED,
        ),
        (
            "new-rejected",
            AdmissionInput(
                TENANT, "c2", AS_OF, VERDICT_FAIL, hard_block_codes=(PIPE_KNOWN_AT_ASSERT,)
            ),
            ADMISSION_REJECTED,
        ),
        (
            "new-limited",
            AdmissionInput(TENANT, "c3", AS_OF, VERDICT_FAIL, subgroup_persistable=True),
            ADMISSION_LIMITED,
        ),
        (
            "new-observe",
            AdmissionInput(TENANT, "c4", AS_OF, VERDICT_INSUFFICIENT),
            ADMISSION_OBSERVE,
        ),
        (
            "observe-to-enabled",
            AdmissionInput(
                TENANT,
                "c5",
                AS_OF,
                VERDICT_PASS,
                current_state=ADMISSION_OBSERVE,
                request_upgrade=True,
                upgrade_check=_upgrade_all(),
            ),
            ADMISSION_ENABLED,
        ),
        (
            "observe-to-limited",
            AdmissionInput(
                TENANT, "c6", AS_OF, VERDICT_FAIL, current_state=ADMISSION_OBSERVE, pollution=bias
            ),
            ADMISSION_LIMITED,
        ),
        (
            "observe-to-rejected",
            AdmissionInput(
                TENANT,
                "c7",
                AS_OF,
                VERDICT_FAIL,
                current_state=ADMISSION_OBSERVE,
                pollution=gate_leak,
            ),
            ADMISSION_REJECTED,
        ),
        (
            "limited-to-enabled",
            AdmissionInput(
                TENANT,
                "c8",
                AS_OF,
                VERDICT_PASS,
                current_state=ADMISSION_LIMITED,
                request_upgrade=True,
                upgrade_check=_upgrade_all(),
            ),
            ADMISSION_ENABLED,
        ),
        (
            "limited-to-observe",
            AdmissionInput(
                TENANT,
                "c9",
                AS_OF,
                VERDICT_INSUFFICIENT,
                current_state=ADMISSION_LIMITED,
                shortage=history,
            ),
            ADMISSION_OBSERVE,
        ),
        (
            "limited-to-rejected",
            AdmissionInput(
                TENANT,
                "c10",
                AS_OF,
                VERDICT_FAIL,
                current_state=ADMISSION_LIMITED,
                pollution=gate_leak,
            ),
            ADMISSION_REJECTED,
        ),
        (
            "enabled-to-observe",
            AdmissionInput(
                TENANT, "c11", AS_OF, VERDICT_FAIL, current_state=ADMISSION_ENABLED
            ),
            ADMISSION_OBSERVE,
        ),
        (
            "rejected-terminal",
            AdmissionInput(TENANT, "c12", AS_OF, VERDICT_FAIL, current_state=ADMISSION_REJECTED),
            ADMISSION_REJECTED,
        ),
    ]
    for label, inp, expected in cases:
        if label == "rejected-terminal":
            with pytest.raises(StateMachineError):
                evaluate_admission(inp)
            continue
        decision = evaluate_admission(inp)
        assert decision.admission_state == expected, label
        assert decision.trace_event_ref is not None, label

    # 升级条件缺一：保持观察 + PIPE_ADMISSION_UPGRADE_UNMET。
    missing_cases: list[tuple[str, UpgradeCheck, str]] = [
        (
            "sample",
            UpgradeCheck(False, True, True, True),
            "样本量",
        ),
        (
            "continuity",
            UpgradeCheck(True, False, True, True),
            "连续性",
        ),
        (
            "significance",
            UpgradeCheck(True, True, False, True),
            "显著性",
        ),
        (
            "no-hard-block",
            UpgradeCheck(True, True, True, False),
            "无硬拦",
        ),
    ]
    for label, check, missing in missing_cases:
        decision = evaluate_admission(
            AdmissionInput(
                TENANT,
                f"upgrade-{label}",
                AS_OF,
                VERDICT_PASS,
                current_state=ADMISSION_OBSERVE,
                request_upgrade=True,
                upgrade_check=check,
            )
        )
        assert decision.admission_state == ADMISSION_OBSERVE, label
        assert decision.reason_code == PIPE_ADMISSION_UPGRADE_UNMET, label
        assert missing in decision.missing_upgrade_conditions, label
    assert len(cases) + len(missing_cases) == 16


# ── API 冒烟：稳健性 + 准入判定 + 错误码 ──────────────────────────────────────
def test_api_robustness_and_leak_guard() -> None:
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    payload = {
        "candidate_ref": "cand-api",
        "as_of": AS_OF.isoformat(),
        "time": {
            "first": {"label": "前52周", "effect_pp": 1.5, "ci_lower": 0.3, "sample_n": 500},
            "second": {"label": "后52周", "effect_pp": 1.4, "ci_lower": 0.2, "sample_n": 520},
        },
        "group": {
            "groups": [
                {
                    "group_ref": f"g{i}",
                    "passed": True,
                    "sku_count": 100,
                    "group_sku_total": 100,
                    "contribution_share": 0.30,
                    "effect_pp": 1.5,
                    "ci_lower": 0.3,
                    "sample_n": 500,
                }
                for i in range(3)
            ]
        },
        "holdout": {
            "frozen": {
                "protocol_id": _frozen().protocol_id,
                "digest": _frozen().digest,
                "canonical": _frozen().canonical,
                "frozen": True,
            },
            "protocol_observed": _observed(_frozen()),
            "holdout_weeks": 12,
            "train_cutoff_weeks": 12,
            "holdout_used_in_training": False,
            "holdout_effect_pp": 1.5,
            "holdout_ci_lower": 0.3,
            "train_direction": 1,
            "holdout_sample_n": 500,
        },
        "pollution": {
            "kind": POLLUTION_DATA_QUALITY,
            "null_rate": 0.40,
        },
    }
    response = client.post(
        "/v1/pipeline/robustness",
        json=payload,
        headers={"X-Tenant-Id": TENANT},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["code"] == "OK"
    assert body["data"]["robustness"]["overall_verdict"] == VERDICT_PASS
    assert body["data"]["admission"]["admission_state"] == ADMISSION_OBSERVE
    assert body["data"]["admission"]["elimination_ref"] is None

    # as_of 缺失 → LEAK_GUARD_VIOLATION（422），不填默认值。
    missing = dict(payload)
    missing.pop("as_of")
    denied = client.post(
        "/v1/pipeline/robustness",
        json=missing,
        headers={"X-Tenant-Id": TENANT},
    )
    assert denied.status_code == 422
    assert denied.json()["code"] == LEAK_GUARD_VIOLATION


def test_unknown_pollution_and_threshold_fail_closed() -> None:
    from backend.app.services.pipeline.robustness.admission_thresholds import (
        effective_threshold,
    )

    with pytest.raises(ValueError):
        detect_pollution(
            PollutionSpec(
                kind="未知污染",
                tenant_id=TENANT,
                candidate_ref="cand",
                as_of=AS_OF,
                origin=AS_OF,
            )
        )
    with pytest.raises(ValueError):
        effective_threshold(DIM_COVERAGE, {DIM_COVERAGE: 0.10})
    with pytest.raises(ValueError):
        alpha_family(0)
    with pytest.raises(PipelineError):
        evaluate_admission(
            AdmissionInput(TENANT, "cand", AS_OF, "自动通过")
        )
