"""SDD-T04-VERIFY-05/06 / 契约 #13/#25：证据等级一张表三处复用 + R11 展示门禁。

权威判据：施工图纸 §6.11.1（实证无引用 / 人工假设带引用各 10 次）、
§11.8.2（任一关键参数人工假设 → ab_guidance，不渲染净损益排名）。
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from backend.app.api.v1.experiment import ScenarioEvaluateRequest, evaluate_scenario
from backend.app.core.guards.evidence import (
    EVIDENCE_CATEGORY_DEFAULT,
    EVIDENCE_HYPOTHESIS,
    EVIDENCE_REAL,
    EVIDENCE_REF_MISSING,
    HYPOTHESIS_REF_FORBIDDEN,
    ILLEGAL_GRADE_JUMP,
    EvidenceError,
    render_mode_for_params,
    validate_evidence_grade,
    validate_grade_transition,
)

AS_OF = "2026-12-01T00:00:00Z"


@pytest.mark.parametrize("index", range(10))
def test_real_grade_without_ref_ten_times(index: int) -> None:  # noqa: ARG001
    """实证无引用 10 次：100% EVIDENCE_REF_MISSING。"""
    with pytest.raises(EvidenceError) as caught:
        validate_evidence_grade(EVIDENCE_REAL, None)
    assert caught.value.code == EVIDENCE_REF_MISSING


@pytest.mark.parametrize("index", range(10))
def test_hypothesis_with_ref_ten_times(index: int) -> None:  # noqa: ARG001
    """人工假设带实证引用 10 次：100% HYPOTHESIS_REF_FORBIDDEN。"""
    with pytest.raises(EvidenceError) as caught:
        validate_evidence_grade(EVIDENCE_HYPOTHESIS, {"experiment_id": "EXP-FAKE"})
    assert caught.value.code == HYPOTHESIS_REF_FORBIDDEN


def test_valid_grades_pass() -> None:
    """正常三档不误拦。"""
    validate_evidence_grade(EVIDENCE_REAL, {"experiment_id": "EXP-001"})
    validate_evidence_grade(EVIDENCE_CATEGORY_DEFAULT, None)
    validate_evidence_grade(EVIDENCE_HYPOTHESIS, None)


def test_grade_transition_is_one_way() -> None:
    """只允许逐级升级；实证降级与跨级跳升均拒绝。"""
    validate_grade_transition(EVIDENCE_HYPOTHESIS, EVIDENCE_CATEGORY_DEFAULT)
    validate_grade_transition(EVIDENCE_CATEGORY_DEFAULT, EVIDENCE_REAL)
    with pytest.raises(EvidenceError) as caught:
        validate_grade_transition(EVIDENCE_REAL, EVIDENCE_HYPOTHESIS)
    assert caught.value.code == ILLEGAL_GRADE_JUMP
    with pytest.raises(EvidenceError):
        validate_grade_transition(EVIDENCE_HYPOTHESIS, EVIDENCE_REAL)


def test_render_mode_full_and_ab_guidance() -> None:
    """所有参数实证/品类默认 → full；任一人工假设 → ab_guidance。"""
    assert (
        render_mode_for_params(
            {"lift": EVIDENCE_REAL, "carryover": EVIDENCE_CATEGORY_DEFAULT}
        )
        == "full"
    )
    assert (
        render_mode_for_params(
            {"lift": EVIDENCE_REAL, "cannibalization": EVIDENCE_HYPOTHESIS}
        )
        == "ab_guidance"
    )


def test_r11_api_never_returns_net_profit_ranking() -> None:
    """R11：人工假设时只出 A/B 引导，不出现净损益排名任何键。"""
    request = ScenarioEvaluateRequest(
        as_of=AS_OF,
        scenario_desc="促销增量方案",
        sku_keys=["SKU-1"],
        period="2026W01",
        param_grades={"lift": EVIDENCE_HYPOTHESIS},
        param_refs={"lift": None},
    )
    response = evaluate_scenario(request)
    assert response["code"] == "OK"
    data = response["data"]
    assert data["render_mode"] == "ab_guidance"
    assert data["a_b_guide"]["min_n_per_group"] == 400
    assert data["disclaimer"] == "这是情景假设，不是预测，不是因果"
    assert "net_profit_ranking" not in data
    assert "净损益排名" not in str(data)


def test_r11_missing_critical_param_is_fail_closed() -> None:
    """关键参数缺失按人工假设处理，不能静默出 full。"""
    request = ScenarioEvaluateRequest(
        as_of=AS_OF,
        scenario_desc="参数不全方案",
        sku_keys=["SKU-1"],
        period="2026W01",
        param_grades={},
    )
    data = evaluate_scenario(request)["data"]
    assert data["render_mode"] == "ab_guidance"


def test_as_of_is_required_no_default() -> None:
    """as_of 缺失即校验拒绝（前端选择器同样无默认值）。"""
    with pytest.raises(ValidationError):
        ScenarioEvaluateRequest(
            scenario_desc="缺 as_of",
            sku_keys=["SKU-1"],
            period="2026W01",
            param_grades={},
        )
