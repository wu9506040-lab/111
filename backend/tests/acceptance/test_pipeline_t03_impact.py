"""S-PIPE-T03 验收：A8–A11（四层防伪相关防线 / 伪相关注入 100% 拦截）。

判据来源：SDD规格-8步流水线.md A8–A11、8步流水线-设计.md §1.3 / §2 接口 4 /
§8.15.3、需求评估-8步流水线-技术视角.md §2.1.5。

运行：cd E:/xiangmu && python -m pytest \
  backend/tests/acceptance/test_pipeline_t03_impact.py -v

A9 三组伪相关（共同趋势 / 共同季节 / 共同促销冲击）在原始值上均高度相关，
经四层防线后必须全部不产出正向候选；真驱动四层全通过才产出「待验证」候选。
"""

from __future__ import annotations

import math
import random
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.core.features.group_template import (
    OUTLIER_THRESHOLD_DEFAULT,
    GroupProfileBaseline,
)
from backend.app.services.pipeline.impact.alpha_correction import (
    apply_alpha_correction,
    correct_alpha,
    count_comparisons,
)
from backend.app.services.pipeline.impact.api import router as impact_router
from backend.app.services.pipeline.impact.detrend import (
    SparseProfile,
    decompose_and_correlate,
    raw_correlation,
)
from backend.app.services.pipeline.impact.group_consistency import (
    cap_evidence_grade,
    check_group_consistency,
)
from backend.app.services.pipeline.impact.impact_service import (
    VERDICT_INSUFFICIENT,
    VERDICT_PENDING,
    ImpactInput,
    assert_no_causal_language,
    clear_candidates,
    evaluate_candidate,
    get_candidates,
    positive_candidates,
    scan_impact,
    store_candidates,
)
from backend.app.services.pipeline.impact.shift_check import check_shift
from backend.app.services.pipeline.shared.errors import (
    PIPE_GATE_NOT_PASSED,
    PIPE_KNOWN_AT_ASSERT,
    PipelineError,
)

N_WEEKS = 440  # 大于 MIN_UNIT_N=400，剔事件窗后仍有 422 个单元
AS_OF = datetime(2026, 12, 1, tzinfo=timezone.utc)
KNOWN_AT = AS_OF - timedelta(days=1)
OCCURRED_AT = AS_OF - timedelta(days=2)


def _true_lag_pair(seed: int = 7, strength: float = 0.75) -> tuple[list[float], list[float]]:
    """真驱动：target[t] = strength*factor[t-2] + 独立噪声，因子领先 2 周。"""
    rng = random.Random(seed)
    factor = [rng.gauss(0.0, 1.0) for _ in range(N_WEEKS)]
    target = [
        strength * factor[i - 2] + math.sqrt(1 - strength**2) * rng.gauss(0.0, 1.0)
        if i >= 2
        else rng.gauss(0.0, 1.0)
        for i in range(N_WEEKS)
    ]
    return factor, target


def _baseline() -> GroupProfileBaseline:
    keys = [f"m{i:02d}" for i in range(16)]
    return GroupProfileBaseline(
        profile_version="v1",
        means={key: 0.0 for key in keys},
        stds={key: 1.0 for key in keys},
        weights={key: 1.0 / 16 for key in keys},
    )


def _members(count: int = 5) -> dict[str, dict[str, float]]:
    keys = [f"m{i:02d}" for i in range(16)]
    return {f"s{i}": {key: 0.0 for key in keys} for i in range(count)}


def _input(
    factor: list[float],
    target: list[float],
    **overrides: object,
) -> ImpactInput:
    base: dict[str, object] = {
        "tenant_id": "tenant-t03",
        "caliber_ref": "cfm-t03",
        "group_ref": "group-t03",
        "factor_ref": "s0",
        "factor_values": factor,
        "target_ref": "target-demand",
        "target_values": target,
        "profile": SparseProfile(),
        "as_of": AS_OF,
        "known_at": KNOWN_AT,
        "occurred_at": OCCURRED_AT,
        "group_lag_by_series": {f"s{i}": 2 for i in range(5)},
        "member_profiles": _members(),
        "baseline": _baseline(),
    }
    base.update(overrides)
    return ImpactInput(**base)  # type: ignore[arg-type]


@pytest.mark.hardening
def test_a9_common_trend_pseudo_correlation_blocked() -> None:
    """共同趋势：原始 r≈1，去趋势后不显著，不产出正向候选。"""
    rng = random.Random(101)
    factor = [0.5 * i + rng.gauss(0, 0.3) for i in range(N_WEEKS)]
    target = [1.2 * i + rng.gauss(0, 0.3) for i in range(N_WEEKS)]
    raw = raw_correlation(factor, target)
    assert raw is not None and raw > 0.9, f"共同趋势原始相关应极高，实测 {raw}"

    candidate = evaluate_candidate(
        _input(
            factor,
            target,
            profile=SparseProfile(seasonality_strength=0.2, trend_strength=0.5),
        ),
        lag_k=2,
    )
    layer = candidate.detrend_trace
    print(f"[A9-共同趋势] raw={raw:.4f} residual={layer['coefficient']} "
          f"verdict={candidate.verdict}")
    assert candidate.verdict == VERDICT_INSUFFICIENT
    assert not layer["passed"]
    assert positive_candidates([candidate]) == ()


@pytest.mark.hardening
def test_a9_common_seasonality_pseudo_correlation_blocked() -> None:
    """共同季节：原始 r 高，去季节后不显著，不产出正向候选。"""
    rng = random.Random(202)
    factor = [math.sin(2 * math.pi * i / 52) + rng.gauss(0, 0.2) for i in range(N_WEEKS)]
    target = [math.sin(2 * math.pi * i / 52) + rng.gauss(0, 0.2) for i in range(N_WEEKS)]
    raw = raw_correlation(factor, target)
    assert raw is not None and raw > 0.8, f"共同季节原始相关应高，实测 {raw}"

    candidate = evaluate_candidate(
        _input(
            factor,
            target,
            profile=SparseProfile(seasonality_strength=0.6),
            seasonal_period=52,
        ),
        lag_k=2,
    )
    layer = candidate.detrend_trace
    print(f"[A9-共同季节] raw={raw:.4f} residual={layer['coefficient']} "
          f"verdict={candidate.verdict}")
    assert candidate.verdict == VERDICT_INSUFFICIENT
    assert not layer["passed"]
    assert positive_candidates([candidate]) == ()


@pytest.mark.hardening
def test_a9_common_promotion_shock_pseudo_correlation_blocked() -> None:
    """共同促销冲击：剔除事件窗后相关消失，不产出正向候选。"""
    rng = random.Random(303)
    windows = ((100, 106), (200, 206), (300, 306))
    factor = [rng.gauss(0, 0.5) for _ in range(N_WEEKS)]
    target = [rng.gauss(0, 0.5) for _ in range(N_WEEKS)]
    for start, end in windows:
        for index in range(start, end):
            factor[index] += 8.0
            target[index] += 8.0
    raw = raw_correlation(factor, target)
    assert raw is not None and raw > 0.8, f"共同促销冲击原始相关应高，实测 {raw}"

    candidate = evaluate_candidate(
        _input(factor, target, event_windows=windows), lag_k=2
    )
    layer = candidate.detrend_trace
    print(f"[A9-促销冲击] raw={raw:.4f} residual={layer['coefficient']} "
          f"verdict={candidate.verdict}")
    assert candidate.verdict == VERDICT_INSUFFICIENT
    assert "剔除事件窗" in str(layer["detrend_method"])
    assert positive_candidates([candidate]) == ()


@pytest.mark.hardening
def test_a9_all_three_injections_yield_zero_positive_candidates() -> None:
    """A9 拦截率 100%：三组伪相关扫描 k∈[-4,+4] 全部零正向候选。"""
    rng = random.Random(404)
    trend_f = [0.5 * i + rng.gauss(0, 0.3) for i in range(N_WEEKS)]
    trend_t = [1.2 * i + rng.gauss(0, 0.3) for i in range(N_WEEKS)]
    season_f = [math.sin(2 * math.pi * i / 52) + rng.gauss(0, 0.2) for i in range(N_WEEKS)]
    season_t = [math.sin(2 * math.pi * i / 52) + rng.gauss(0, 0.2) for i in range(N_WEEKS)]
    windows = ((100, 106), (200, 206), (300, 306))
    promo_f = [rng.gauss(0, 0.5) for _ in range(N_WEEKS)]
    promo_t = [rng.gauss(0, 0.5) for _ in range(N_WEEKS)]
    for start, end in windows:
        for index in range(start, end):
            promo_f[index] += 8.0
            promo_t[index] += 8.0

    cases = (
        _input(trend_f, trend_t, profile=SparseProfile(seasonality_strength=0.2)),
        _input(season_f, season_t, profile=SparseProfile(seasonality_strength=0.6)),
        _input(promo_f, promo_t, event_windows=windows),
    )
    verdicts: list[str] = []
    for inp in cases:
        candidates = scan_impact(inp)
        positives = positive_candidates(candidates)
        assert not positives, f"伪相关漏过：{positives}"
        verdicts.extend(candidate.verdict for candidate in candidates)
    assert set(verdicts) == {VERDICT_INSUFFICIENT}
    print(f"[A9] 3 组 × 9 滞后 = {len(verdicts)} 条候选，正向 0 条")


def test_true_driver_all_four_layers_pass() -> None:
    """真驱动：四层全通过才产出「待验证」候选，且无 feature_id。"""
    factor, target = _true_lag_pair()
    candidate = evaluate_candidate(_input(factor, target), lag_k=2)
    assert candidate.verdict == VERDICT_PENDING
    assert candidate.feature_ref is None
    assert candidate.evidence_grade == "品类默认"
    assert candidate.lag_k == 2
    for trace_key in ("detrend_trace", "alpha_trace", "shift_trace", "group_trace"):
        assert candidate.as_dict()[trace_key]["verdict"] == "通过"


def test_a8_candidates_are_pending_not_conclusions_and_no_causal_words() -> None:
    """A8：候选只两态、措辞无「导致 / 造成」。"""
    factor, target = _true_lag_pair()
    candidates = scan_impact(_input(factor, target))
    assert len(candidates) == 9
    for candidate in candidates:
        assert candidate.verdict in {VERDICT_PENDING, VERDICT_INSUFFICIENT}
        assert candidate.feature_ref is None
        text = str(candidate.as_dict())
        assert "导致" not in text and "造成" not in text
    assert len(positive_candidates(candidates)) >= 1


def test_a8_causal_word_regex_rejects_write() -> None:
    """因果词出现即拒绝写入，不降级为警告。"""
    with pytest.raises(PipelineError) as excinfo:
        assert_no_causal_language("该因子导致需求变化")
    assert excinfo.value.code == PIPE_GATE_NOT_PASSED
    with pytest.raises(PipelineError):
        assert_no_causal_language("共同冲击造成同步峰值")


def test_a10_six_traces_present_for_every_candidate() -> None:
    """A10：n_comparisons / α_family / ±2 周平移 / 群内一致性等六项留痕齐全。"""
    factor, target = _true_lag_pair()
    candidate = evaluate_candidate(_input(factor, target), lag_k=2)
    row = candidate.as_dict()
    required = (
        "n_comparisons",
        "alpha_family",
        "ci_lower",
        "actual_basis",
        "shift_check",
        "group_consistency",
    )
    for key in required:
        assert key in row and row[key] is not None, f"留痕缺项：{key}"
    assert candidate.n_comparisons > 0
    assert candidate.alpha_family > 0.0
    assert candidate.ci_lower is not None and candidate.ci_lower > 0.0
    for trace_key in ("detrend_trace", "alpha_trace", "shift_trace", "group_trace"):
        assert row[trace_key], f"四层留痕缺项：{trace_key}"


def test_a11_evidence_grade_capped_at_category_default() -> None:
    """A11：自动产物恒为「品类默认」；升级实证须人工确认 + 实验三要素。"""
    assert cap_evidence_grade("实证") == "品类默认"
    assert (
        cap_evidence_grade("实证", experiment_id="e1", control_sample_n=100, time_window="4w")
        == "品类默认"
    )
    assert (
        cap_evidence_grade(
            "实证",
            confirmation_ref="cfm_manual",
            experiment_id="e1",
            control_sample_n=100,
            time_window="4w",
        )
        == "实证"
    )
    factor, target = _true_lag_pair()
    candidate = evaluate_candidate(_input(factor, target), lag_k=2)
    assert candidate.evidence_grade == "品类默认"
    assert candidate.as_row()["evidence_grade"] in {"品类默认", "人工假设"}


def test_layer2_alpha_family_rejects_after_correction() -> None:
    """第二层：真实比较数登记 + α_family 校正；校正后不显著即证据不足。"""
    assert count_comparisons(1) == 36
    assert correct_alpha(36) == pytest.approx(0.05 / 36)
    weak = apply_alpha_correction(n_pairs=1, p_value=0.02)
    assert not weak.passed
    assert weak.verdict == VERDICT_INSUFFICIENT
    assert weak.n_comparisons == 36
    assert "校正后无显著证据" in weak.significance_note


def test_layer3_shift_sign_flip_blocks() -> None:
    """第三层：主相关符号与平移窗口不一致即拦截。"""
    factor, target = _true_lag_pair()
    main = decompose_and_correlate(factor, target, lag_k=2, profile=SparseProfile())
    assert main.passed
    flipped = replace(main, coefficient=-main.coefficient)
    result = check_shift(factor, target, main=flipped, profile=SparseProfile())
    assert not result.passed
    assert result.verdict == VERDICT_INSUFFICIENT
    assert "符号翻转" in result.significance_note


def test_layer4_group_consistency_below_60_percent_blocks() -> None:
    """第四层：群内一致性 < 60% 不上卷；异类 SKU 不自动继承。"""
    lag_by_series = {f"s{i}": (2 if i < 2 else None) for i in range(5)}
    weak = check_group_consistency(
        lag_by_series,
        group_ref="g",
        expected_lag_k=2,
        member_profiles=_members(),
        baseline=_baseline(),
    )
    assert not weak.passed
    assert weak.consistency_ratio == pytest.approx(0.4)
    assert weak.verdict == VERDICT_INSUFFICIENT

    outlier_profiles = _members()
    # 16 指标等权 1/16：单指标偏离 d 的 deviation_score = d/4，需 d>10 才 >2.5
    outlier_profiles["s0"]["m00"] = OUTLIER_THRESHOLD_DEFAULT * 5
    strict = check_group_consistency(
        {f"s{i}": 2 for i in range(5)},
        group_ref="g",
        expected_lag_k=2,
        member_profiles=outlier_profiles,
        baseline=_baseline(),
    )
    assert "s0" in strict.outlier_series
    assert strict.consistency_ratio == pytest.approx(0.8)


def test_reverse_lag_marked_common_drive_not_positive() -> None:
    """反向滞后 k<0 标共同驱动，不产出正向候选。"""
    factor, target = _true_lag_pair()
    candidate = evaluate_candidate(_input(factor, target), lag_k=-2)
    assert candidate.verdict == VERDICT_INSUFFICIENT
    assert candidate.stop_reason_code is not None
    assert "反向滞后" in candidate.stop_reason_code
    assert positive_candidates([candidate]) == ()


def test_known_at_assert_and_caliber_sign_flip_block() -> None:
    """时间越界整批拒绝；三口径符号翻转不给单值。"""
    factor, target = _true_lag_pair()
    bad_time = _input(factor, target, known_at=AS_OF + timedelta(days=1))
    with pytest.raises(PipelineError) as excinfo:
        evaluate_candidate(bad_time, lag_k=2)
    assert excinfo.value.code == PIPE_KNOWN_AT_ASSERT

    flipped = evaluate_candidate(
        _input(factor, target, caliber_sign_flip=True), lag_k=2
    )
    assert flipped.verdict == VERDICT_INSUFFICIENT
    assert flipped.ci_lower is None


def test_alpha_uses_real_comparison_count_not_group_count() -> None:
    """α 口径 = 0.05 / (配对数 × 滞后阶 × 期限数)，非粗略组数。"""
    result = apply_alpha_correction(
        n_pairs=5, p_value=0.001, lag_orders=9, horizons=4
    )
    assert result.n_comparisons == 180
    assert result.alpha_family == pytest.approx(0.05 / 180)


def test_api_requires_as_of_and_returns_candidate_list() -> None:
    """GET /v1/pipeline/impact/candidates：as_of 必填，候选只读。"""
    clear_candidates()
    factor, target = _true_lag_pair()
    candidate = evaluate_candidate(_input(factor, target), lag_k=2)
    store_candidates([candidate])

    app = FastAPI()
    app.include_router(impact_router)
    client = TestClient(app)
    headers = {"X-Tenant-Id": "tenant-t03"}
    params = {"caliber_ref": "cfm-t03"}

    missing = client.get("/v1/pipeline/impact/candidates", params=params, headers=headers)
    assert missing.status_code == 422

    found = client.get(
        "/v1/pipeline/impact/candidates",
        params={**params, "as_of": AS_OF.isoformat()},
        headers=headers,
    )
    assert found.status_code == 200
    body = found.json()
    assert body["code"] == "OK"
    assert body["data"]["verdict"] == "待验证"
    assert any(
        item["candidate_id"] == candidate.candidate_id
        for item in body["data"]["candidates"]
    )

    stored = get_candidates("tenant-t03", caliber_ref="cfm-t03", as_of=AS_OF)
    assert stored
    clear_candidates()
