"""SDD-T04-VERIFY-10 / 契约 #6/#25/#29：promote() 唯一入口、5 条绕过路径全拦。

权威判据：施工图纸 §13.1 决策 108；技术架构方案 §4.5。
错误码全部取 §11.1.2 权威表，测试不自造码。
"""

from __future__ import annotations

import pytest

from backend.app.core.guards.promote import (
    ACTUAL_BASIS_INCOMPLETE,
    CONFLICT,
    FORBIDDEN,
    INSUFFICIENT_SAMPLE_GATE,
    LEAK_GUARD_VIOLATION,
    PromoteError,
    clear_failed_archive,
    failed_archive,
    promote_from_payload,
)
from backend.app.observability.tracing import gate_reject_log


def payload(**overrides: object) -> dict[str, object]:
    """构造一条可发布的合法候选；每条构造测试只改一个字段。"""
    data: dict[str, object] = {
        "experiment_id": "exp-t04-001",
        "as_of": "2026-12-01T00:00:00Z",
        "model_version": "lightgbm-v1",
        "snapshot_id": "3f2504e0-4f89-11d3-9a0c-0305e82c3301",
        "evidence_grade": "模拟",
        "verdict": "通过",
        "protocol_frozen": True,
        "primary_metric": "business_weighted_loss",
        "n_comparisons": 4,
        "sample_n": 400,
        "actual_basis_complete": True,
        "leak_assertions": {
            "sales": True,
            "feature": True,
            "event": True,
            "actual": True,
        },
        "effect_size_pp": 1.2,
        "ci_lower": 0.3,
        "ci_upper": 1.9,
        "bias_not_worse": True,
        "segments_no_regression": True,
        "window_stability": True,
        "cost_acceptable": True,
        "model_card_complete": True,
        "rollback_plan_complete": True,
        "approval_ref": "APPR-T04-001",
    }
    for key, value in overrides.items():
        if value is _DELETE:
            data.pop(key, None)
        else:
            data[key] = value
    return data


_DELETE = object()


@pytest.fixture(autouse=True)
def _isolate() -> None:
    clear_failed_archive()
    gate_reject_log.reset()


def test_valid_promote_eight_gates_all_pass() -> None:
    """正向：合法候选八门禁全绿，alpha_family = 0.05/n。"""
    result = promote_from_payload(payload(), entrypoint="ui")
    assert result.status == "ReleaseCandidate"
    assert len(result.gate_results) == 8
    assert all(gate.passed for gate in result.gate_results)
    assert result.alpha_family == pytest.approx(0.0125)
    assert failed_archive() == ()


@pytest.mark.parametrize(
    ("entrypoint", "overrides", "expected_code"),
    [
        ("ui", {"approval_ref": None}, "GATE_FAILED:G8_APPROVAL"),
        ("api", {"protocol_frozen": False}, FORBIDDEN),
        ("agent", {"gate": "pass", "published": True}, FORBIDDEN),
        ("script", {"status": "Published"}, CONFLICT),
        ("direct_db", {"snapshot_id": _DELETE}, LEAK_GUARD_VIOLATION),
    ],
)
def test_five_bypass_paths_all_blocked(
    entrypoint: str, overrides: dict[str, object], expected_code: str
) -> None:
    """5 条发布路径尝试绕过，100% 被同一函数拦下并 append-only 入档。"""
    with pytest.raises(PromoteError) as caught:
        promote_from_payload(
            payload(**overrides),
            entrypoint=entrypoint,
            on_reject=lambda code, _entry, _eid: gate_reject_log.record(code, _entry),
        )
    assert caught.value.code == expected_code
    archive = failed_archive()
    assert len(archive) == 1
    assert archive[0]["entrypoint"] == entrypoint
    assert gate_reject_log.counts(), "拒绝事件必须单独计数（契约 #29）"


def test_sample_below_400_never_passes() -> None:
    """n<400 强制 INSUFFICIENT_SAMPLE，不得判达标（契约 #5）。"""
    with pytest.raises(PromoteError) as caught:
        promote_from_payload(payload(sample_n=399), entrypoint="api")
    assert caught.value.code == INSUFFICIENT_SAMPLE_GATE


def test_ci_crossing_zero_blocks_release() -> None:
    """CI 下界 ≤0 时不得发布（§6.5 决策 53）。"""
    with pytest.raises(PromoteError) as caught:
        promote_from_payload(payload(ci_lower=-0.2), entrypoint="api")
    assert caught.value.code == "GATE_FAILED:G2_EFFECT"


def test_missing_actual_basis_blocks_release() -> None:
    """三口径不全时 C4 拒绝（ACTUAL_BASIS_INCOMPLETE）。"""
    with pytest.raises(PromoteError) as caught:
        promote_from_payload(payload(actual_basis_complete=False), entrypoint="api")
    assert caught.value.code == ACTUAL_BASIS_INCOMPLETE


def test_unknown_entrypoint_denied() -> None:
    """入口白名单之外一律 FORBIDDEN。"""
    with pytest.raises(PromoteError) as caught:
        promote_from_payload(payload(), entrypoint="unknown_backdoor")
    assert caught.value.code == FORBIDDEN
