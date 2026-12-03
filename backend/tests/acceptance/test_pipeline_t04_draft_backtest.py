"""S-PIPE-T04 验收：A12–A16（建因子草稿 + 单因子 12 原点回测）。

判据来源：SDD规格-8步流水线.md A12–A16、8步流水线-设计.md §2 接口 5/6、
施工图纸-终版.md §8.3 / §8.5 / §6.1 / §6.2 / §15。

运行：cd E:/xiangmu && python -m pytest \
  backend/tests/acceptance/test_pipeline_t04_draft_backtest.py -v

纪律取证：入场券 12 项由 ``factor_registry`` 原样复用；草稿零 feature_id / 零预测影响；
非标准表转人工且不阻塞标准表；12 原点真跑记 WAPE；CI 跨 0 写「无显著证据」；
无历史挂观察不即时回测；known_at 双断言 + as_of 截断无未来泄漏。
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.core.features.factor_registry import (
    ADMISSION_FIELDS,
    FEATURE_PLUGIN_MISMATCH,
    FeatureDomainError,
)
from backend.app.core.guards.promote import INSUFFICIENT_SAMPLE_GATE
from backend.app.services.backtest_service import (
    DEFAULT_ORIGIN_COUNT,
    EvaluationProtocol,
)
from backend.app.services.pipeline.backtest.api import router as backtest_router
from backend.app.services.pipeline.backtest.backtest_orchestrator import (
    CAUSAL_BOUNDARY,
    EVIDENCE_GRADE,
    HISTORY_MIN_WEEKS,
    STATUS_BACKTESTED,
    STATUS_INSUFFICIENT,
    STATUS_OBSERVE,
    BacktestInput,
    OriginRow,
    clear_backtests,
    get_backtests,
    run_backtest,
    store_backtests,
)
from backend.app.services.pipeline.draft.api import router as draft_router
from backend.app.services.pipeline.draft.draft_service import (
    DRAFT_STATUS,
    DRAFT_VERSION,
    KNOWN_OPERATORS,
    RECIPES,
    DraftInput,
    FactorDraft,
    ManualRouting,
    clear_drafts,
    generate_draft,
    generate_drafts,
    get_drafts,
    store_drafts,
)
from backend.app.services.pipeline.shared.errors import (
    PIPE_HISTORY_INSUFFICIENT,
    PIPE_KNOWN_AT_ASSERT,
    PIPE_MANUAL_MODELING_REQUIRED,
    PipelineError,
)
from backend.app.services.pipeline.shared.state_machine import (
    LIFE_UNREGISTERED,
    can_enter_prediction,
)

TENANT = "tenant-t04"
AS_OF = datetime(2026, 12, 1, tzinfo=timezone.utc)
KNOWN_AT = AS_OF - timedelta(days=1)
OCCURRED_AT = AS_OF - timedelta(days=2)
RECIPE = "long.sum_by_dim"


def _draft_input(index: int = 0, **overrides: object) -> DraftInput:
    base: dict[str, object] = {
        "tenant_id": TENANT,
        "candidate_ref": f"cand-{index:02d}",
        "confirmation_ref": f"cfm-{index:02d}",
        "recipe_ref": RECIPE,
        "source_system": "erp",
        "source_ref": f"batch-{index:02d}/order/qty",
        "as_of": AS_OF,
        "known_at": KNOWN_AT,
        "occurred_at": OCCURRED_AT,
        "coverage": 0.85,
        "coverage_sample_n": 120,
        "known_at_strategy": "first_ingest",
        "table_shape": "long",
        "dimensions": ("sku",),
        "date_column": "week_start",
        "value_column": "order_qty",
        "plugin_ref": f"features.{RECIPE}",
    }
    base.update(overrides)
    return DraftInput(**base)  # type: ignore[arg-type]


def _protocol() -> EvaluationProtocol:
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
    )


def _rows(
    *,
    effect_pp: float = 1.5,
    sample_n: int = 500,
    count: int = DEFAULT_ORIGIN_COUNT,
    known_at_after_origin: bool = False,
) -> tuple[OriginRow, ...]:
    rows: list[OriginRow] = []
    for i in range(count):
        origin = AS_OF - timedelta(weeks=count - i)
        # 滚动原点下，每个原点只能取到该时点之前可知的数据（as_of 截断语义）。
        known_at = origin - timedelta(days=1)
        if known_at_after_origin and i == 0:
            known_at = origin + timedelta(hours=1)
        rows.append(
            OriginRow(
                ref=f"origin-{i:02d}",
                origin=origin,
                known_at=known_at,
                occurred_at=OCCURRED_AT,
                baseline_wape=0.20,
                factor_wape=0.20 - effect_pp / 100.0,
                sample_n=sample_n,
            )
        )
    return tuple(rows)


def _backtest_input(**overrides: object) -> BacktestInput:
    effect_pp = float(overrides.pop("effect_pp", 1.5))  # type: ignore[arg-type]
    base: dict[str, object] = {
        "tenant_id": TENANT,
        "draft_ref": "draft-t04",
        "candidate_ref": "cand-t04",
        "as_of": AS_OF,
        "protocol": _protocol(),
        "history_weeks": 52,
        "rows": _rows(effect_pp=effect_pp),
        "n_comparisons": 36,
        "coverage": 0.85,
    }
    base.update(overrides)
    return BacktestInput(**base)  # type: ignore[arg-type]


def _draft_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "candidate_ref": "cand-api",
        "confirmation_ref": "cfm-api",
        "recipe_ref": RECIPE,
        "source_system": "erp",
        "source_ref": "batch-api/order/qty",
        "as_of": AS_OF.isoformat(),
        "known_at": KNOWN_AT.isoformat(),
        "occurred_at": OCCURRED_AT.isoformat(),
        "coverage": 0.8,
        "coverage_sample_n": 100,
        "known_at_strategy": "first_ingest",
        "table_shape": "long",
        "dimensions": ["sku"],
        "date_column": "week_start",
        "value_column": "order_qty",
        "plugin_card": {"plugin_ref": f"features.{RECIPE}"},
    }
    payload.update(overrides)
    return payload


def _protocol_payload() -> dict[str, object]:
    return {
        "origin_rule": "每周滚动原点",
        "horizons": [1, 2, 4, 12],
        "train_visibility": "known_at<=origin",
        "known_at_filter": "as_of截断",
        "window_strategy": "rolling-12",
        "target_basis": "严格",
        "missing_policy": "不补全",
        "metric_weights": "wape=1",
        "ci_method": "paired-bootstrap",
        "release_gate": "promote八门禁",
    }


# ── A12：标准长表入场券草稿 ──────────────────────────────────────────────────────
def test_a12_twenty_standard_long_tables_get_full_ticket_drafts() -> None:
    """20 张标准长表逐张 12 项齐全、停草稿态、零 feature_id。"""
    clear_drafts()
    drafts: list[FactorDraft] = []
    for index in range(20):
        result = generate_draft(_draft_input(index))
        assert isinstance(result, FactorDraft)
        row = result.as_dict()
        for field in ADMISSION_FIELDS:
            assert field in row, f"第 {index} 张草稿缺入场券字段 {field}"
            optional = {"evidence_ref", "business_known_approval_ref"}
            assert row[field] is not None or field in optional
        assert row["status"] == DRAFT_STATUS
        assert row["lifecycle_state"] == LIFE_UNREGISTERED
        assert row["feature_id"] is None
        assert row["version"] == DRAFT_VERSION
        assert row["evidence_grade"] == EVIDENCE_GRADE
        assert row["prediction_eligible"] is False
        assert not can_enter_prediction(LIFE_UNREGISTERED)
        assert set(result.operators) <= KNOWN_OPERATORS  # 只组合既有算子
        drafts.append(result)
    store_drafts(drafts)
    assert len(get_drafts(TENANT)) == 20
    assert len(get_drafts(TENANT, candidate_ref="cand-00")) == 1
    clear_drafts()
    print("[A12] 20/20 张标准长表生成 12 项草稿，feature_id 全空、预测影响为零")


def test_a12_draft_row_never_registers_or_enables() -> None:
    """草稿落生命周期行也不带 feature_id / promote_ref，不进预测视图。"""
    draft = generate_draft(_draft_input())
    assert isinstance(draft, FactorDraft)
    row = draft.as_row()
    assert row["feature_id"] is None
    assert row["promote_ref"] is None
    assert row["state"] == LIFE_UNREGISTERED
    assert row["confirmation_ref"]
    with pytest.raises(PipelineError) as excinfo:
        # 确认前引用进预测输入必须被既有状态机拒绝（不修改状态机，仅调用）
        from backend.app.services.pipeline.shared.state_machine import assert_before_confirm

        assert_before_confirm(draft.lifecycle_state)
    assert excinfo.value.code == "PIPE_REFERENCE_BEFORE_CONFIRM"


# ── A13：describe() 一致性 ───────────────────────────────────────────────────────
@pytest.mark.hardening
def test_a13_ten_mismatched_describe_all_report_422_with_diff_fields() -> None:
    """10 条不一致配方 100% 报 FEATURE_PLUGIN_MISMATCH 并列差异字段。"""
    mismatch_fields = (
        ("plugin_semantic_name", "other_name"),
        ("plugin_grain", "仓"),
        ("plugin_unit", "元"),
        ("plugin_known_at_strategy", "event_time"),
        ("plugin_ref", "features.other_v1"),
    )
    for index in range(10):
        field_name, value = mismatch_fields[index % len(mismatch_fields)]
        with pytest.raises(FeatureDomainError) as excinfo:
            generate_draft(_draft_input(index, **{field_name: value}))
        assert excinfo.value.code == FEATURE_PLUGIN_MISMATCH
        assert excinfo.value.status == 422
        assert field_name.replace("plugin_", "") in excinfo.value.message
    print("[A13] 10/10 条不一致配方返回 422 并列出差异字段")


# ── A14：非标准形态转人工，不阻塞标准表 ──────────────────────────────────────────
@pytest.mark.hardening
def test_a14_mixed_batch_manual_routes_do_not_block_standard_tables() -> None:
    """混投 5 张非标准 + 5 张标准：标准全进草稿，非标准全转人工轨道。"""
    mixed: list[DraftInput] = []
    for index in range(5):
        mixed.append(
            _draft_input(
                index,
                candidate_ref=f"manual-{index}",
                table_shape="wide",
                dimensions=(),
            )
        )
    for index in range(5, 10):
        mixed.append(_draft_input(index, candidate_ref=f"standard-{index}"))
    assert "recipe.not_exist" not in RECIPES  # 封闭配方表，不自动生成新配方
    mixed.append(
        _draft_input(10, candidate_ref="unknown-recipe", recipe_ref="recipe.not_exist")
    )

    result = generate_drafts(mixed)
    assert len(result.drafts) == 5
    assert len(result.manual_routings) == 6
    assert not result.rejections
    for manual in result.manual_routings:
        assert isinstance(manual, ManualRouting)
        assert manual.stop_reason_code == PIPE_MANUAL_MODELING_REQUIRED
        assert manual.verdict == "已终止"
        assert manual.next_action == "补充说明后重提"
    assert {item.candidate_ref for item in result.drafts} == {
        f"standard-{index}" for index in range(5, 10)
    }
    print("[A14] 5 张非标准 + 1 条无配方全部转人工，5 张标准表继续流水线")


# ── A15：12 原点回测 + WAPE 变化 ────────────────────────────────────────────────
def test_a15_ten_factors_run_all_twelve_origins_with_wape_records() -> None:
    """10 个候选因子各跑满 12 原点，逐原点记 WAPE 与改善百分点。"""
    clear_backtests()
    records = []
    for index in range(10):
        record = run_backtest(
            _backtest_input(
                candidate_ref=f"cand-{index}", draft_ref=f"draft-{index:02d}"
            )
        )
        assert record.status == STATUS_BACKTESTED
        assert record.origin_count == DEFAULT_ORIGIN_COUNT
        assert len(record.origins) == DEFAULT_ORIGIN_COUNT
        assert record.eligible_for_next_gate
        for origin in record.origins:
            assert origin.used_rows >= 1
            assert origin.delta_pp > 0
            assert origin.baseline_wape > origin.factor_wape
        records.append(record)
    store_backtests(records)
    assert len(get_backtests(TENANT)) == 10
    assert len(get_backtests(TENANT, draft_ref="draft-00")) == 1
    clear_backtests()
    print("[A15] 10 因子 × 12 原点 = 120 条 WAPE 记录，全样本通过才进下一道")


def test_a15_only_full_sample_valid_enters_next_gate() -> None:
    """全样本「不通过」不进入稳健性；「通过」才进入 T05。"""
    weak = run_backtest(_backtest_input(effect_pp=0.2))
    assert weak.status == STATUS_BACKTESTED
    assert weak.verdict == "不通过"
    assert weak.eligible_for_next_gate is False

    strong = run_backtest(_backtest_input(effect_pp=1.5))
    assert strong.verdict == "通过"
    assert strong.eligible_for_next_gate is True


# ── A16：因果边界 + CI 跨 0 ─────────────────────────────────────────────────────
@pytest.mark.hardening
def test_a16_ten_cross_zero_ci_write_no_significant_evidence() -> None:
    """10 条跨 0 CI 全部写「无显著证据」，不出改善结论。"""
    for index in range(10):
        record = run_backtest(
            _backtest_input(candidate_ref=f"cross-{index}", ci=(-0.5, 2.0))
        )
        assert record.verdict == "证据不足"
        assert "无显著证据" in record.significance_note
        assert record.causal_boundary == CAUSAL_BOUNDARY
        assert record.evidence_grade == "品类默认"
        assert record.eligible_for_next_gate is False
        text = str(record.as_dict())
        assert "导致" not in text and "造成" not in text
    print("[A16] 10/10 条跨 0 CI 写「无显著证据」，因果词零命中")


def test_a16_alpha_family_recorded_from_real_comparison_count() -> None:
    """α_family = 0.05 / n_comparisons，由既有引擎计算并随回测记录留痕。"""
    record = run_backtest(_backtest_input(n_comparisons=36))
    assert record.alpha_family == pytest.approx(0.05 / 36)
    assert record.n_comparisons == 36


# ── 无历史挂观察 + 样本门槛 ──────────────────────────────────────────────────────
def test_no_history_goes_to_observation_pool_without_immediate_backtest() -> None:
    """历史不足 8 周 / 无数据 → 挂观察，攒够 8–12 周再评，不即时回测。"""
    for history_weeks, rows in ((0, ()), (HISTORY_MIN_WEEKS - 1, _rows())):
        record = run_backtest(_backtest_input(history_weeks=history_weeks, rows=rows))
        assert record.status == STATUS_OBSERVE
        assert record.stop_reason_code == PIPE_HISTORY_INSUFFICIENT
        assert record.verdict == "证据不足"
        assert record.effect_size_pp is None
        assert record.ci is None
        assert record.origin_count == len(rows)
        assert record.eligible_for_next_gate is False
        assert f"{HISTORY_MIN_WEEKS}" in record.next_action


def test_sample_below_400_yields_no_point_estimate() -> None:
    """样本 < 400 → 证据不足，WAPE 点估计置空。"""
    record = run_backtest(_backtest_input(rows=_rows(sample_n=399)))
    assert record.status == STATUS_INSUFFICIENT
    assert record.stop_reason_code == INSUFFICIENT_SAMPLE_GATE
    assert record.effect_size_pp is None
    assert record.eligible_for_next_gate is False


# ── 双断言 + as_of 截断 ──────────────────────────────────────────────────────────
@pytest.mark.hardening
def test_known_at_assert_and_as_of_truncation_block_future_leakage() -> None:
    """未来 known_at / 未来原点 / 事后事件整批拒绝；晚于原点的数据被截断不入回测。"""
    bad_known = _rows()
    bad_known = (
        *bad_known[:1],
        replace(bad_known[0], known_at=AS_OF + timedelta(hours=1)),
        *bad_known[2:],
    )
    with pytest.raises(PipelineError) as excinfo:
        run_backtest(_backtest_input(rows=bad_known))
    assert excinfo.value.code == PIPE_KNOWN_AT_ASSERT

    with pytest.raises(PipelineError):
        run_backtest(
            _backtest_input(
                rows=(
                    *_rows()[:1],
                    replace(_rows()[0], origin=AS_OF + timedelta(days=1)),
                    *_rows()[2:],
                )
            )
        )

    bad_event = _rows()
    bad_event = (
        *bad_event[:1],
        replace(bad_event[0], occurred_at=AS_OF + timedelta(hours=1)),
        *bad_event[2:],
    )
    with pytest.raises(PipelineError):
        run_backtest(_backtest_input(rows=bad_event))

    # known_at 晚于原点但仍在 as_of 内 → as_of 截断后该原点无可知数据，不出点估计。
    truncated = run_backtest(_backtest_input(rows=_rows(known_at_after_origin=True)))
    assert truncated.status == STATUS_INSUFFICIENT
    assert truncated.effect_size_pp is None
    assert truncated.eligible_for_next_gate is False


# ── API 层 ──────────────────────────────────────────────────────────────────────
def test_api_draft_and_backtest_endpoints() -> None:
    """POST /v1/pipeline/draft /backtest：错误码权威、as_of 必填、草稿零生效。"""
    app = FastAPI()
    app.include_router(draft_router)
    app.include_router(backtest_router)
    client = TestClient(app)
    headers = {"X-Tenant-Id": TENANT}

    created = client.post("/v1/pipeline/draft", json=_draft_payload(), headers=headers)
    assert created.status_code == 200
    body = created.json()
    assert body["code"] == "OK"
    assert body["data"]["status"] == DRAFT_STATUS
    assert body["data"]["feature_id"] is None

    mismatched = client.post(
        "/v1/pipeline/draft",
        json=_draft_payload(plugin_card={"plugin_ref": "features.other", "semantic_name": "wrong"}),
        headers=headers,
    )
    assert mismatched.status_code == 422
    assert mismatched.json()["code"] == FEATURE_PLUGIN_MISMATCH

    no_as_of = client.post(
        "/v1/pipeline/draft",
        json=_draft_payload(as_of=None),
        headers=headers,
    )
    assert no_as_of.status_code == 422

    backtest_payload = {
        "draft_ref": "draft-api",
        "candidate_ref": "cand-api",
        "as_of": AS_OF.isoformat(),
        "n_comparisons": 36,
        "history_weeks": 52,
        "protocol": _protocol_payload(),
        "rows": [
            {
                "ref": f"origin-{i:02d}",
                "origin": (AS_OF - timedelta(weeks=DEFAULT_ORIGIN_COUNT - i)).isoformat(),
                "known_at": (
                    AS_OF - timedelta(weeks=DEFAULT_ORIGIN_COUNT - i, days=1)
                ).isoformat(),
                "occurred_at": OCCURRED_AT.isoformat(),
                "baseline_wape": 0.2,
                "factor_wape": 0.185,
                "sample_n": 500,
            }
            for i in range(DEFAULT_ORIGIN_COUNT)
        ],
    }
    result = client.post("/v1/pipeline/backtest", json=backtest_payload, headers=headers)
    assert result.status_code == 200
    assert result.json()["data"]["origin_count"] == DEFAULT_ORIGIN_COUNT
    assert result.json()["data"]["causal_boundary"] == CAUSAL_BOUNDARY

    missing_as_of = client.post(
        "/v1/pipeline/backtest",
        json={**backtest_payload, "as_of": None},
        headers=headers,
    )
    assert missing_as_of.status_code == 422
    clear_drafts()
    clear_backtests()
