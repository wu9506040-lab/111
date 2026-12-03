"""T02 验收测试：12 步 DAG / 缺货还原 / 促销剥离 / 双时间 / 三口径同屏 / 批次血缘。

真跑命令：python -m pytest backend/tests/acceptance/test_cleaning_12_steps.py -v
不依赖数据库：用进程内注册表承接临时输入，将来替换真实企业数据不改契约。
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI

from backend.app.api.v1 import cleaning as cleaning_api
from backend.app.api.v1 import ingest as ingest_api
from backend.app.core.contracts.requests import LEAK_GUARD_VIOLATION, ContractViolation
from backend.app.core.profiling.actual_basis import assert_triple_complete, build_triple
from backend.app.core.profiling.cleaning_dag import (
    CLEANING_STEPS,
    STEP_SEQUENCE,
    assert_step_order,
    run_cleaning_dag,
)
from backend.app.core.profiling.error_codes import (
    ACTUAL_BASIS_INCOMPLETE,
    ACTUAL_ERROR_INTERVAL_MISSING,
    ACTUAL_POLLUTION_UNLABELED,
    CONFLICT,
    FORBIDDEN,
    CleaningError,
)
from backend.app.core.profiling.models import RawRow, RuleVersions
from backend.app.core.profiling.promotion import strip_promotion
from backend.app.core.profiling.restoration import restore_stockout
from backend.app.core.profiling.semantics import confirm_mapping, suggest_mappings
from backend.app.services import cleaning_service

AS_OF = datetime(2023, 7, 1, tzinfo=timezone.utc)
PROJECT_ROOT = Path(__file__).resolve().parents[3]


def make_rows() -> list[RawRow]:
    """构造 30 天单 SKU 序列：含 2 个缺货日、2 个促销日。"""
    rows: list[RawRow] = []
    for index in range(1, 31):
        occurred = date(2023, 6, 1) + timedelta(days=index - 1)
        stockout = index in (5, 6)
        promo = index in (10, 20)
        rows.append(
            RawRow(
                row_no=index,
                product_id="222",
                occurred_at=occurred,
                known_at=occurred + timedelta(days=2),
                sale_amount=0.0 if stockout else 1.5 + (index % 5) * 0.2,
                is_stockout=int(stockout),
                stock_hour6_22_cnt=3 if stockout else 0,
                discount=0.7 if promo else 1.0,
                is_promo=int(promo),
                known_at_grade="模拟",
                price_cost_grade="模拟",
                channel_grade="模拟",
            )
        )
    return rows


def make_batch() -> tuple[str, list[RawRow]]:
    rows = make_rows()
    batch = cleaning_service.create_batch(
        rows,
        source_type="file",
        source_ref="acceptance-fixture.csv",
        expected_schema_version="34col-v1",
    )
    return batch.batch_id, rows


def test_a1_twelve_steps_fixed_order() -> None:
    assert STEP_SEQUENCE == (
        "dedup", "unit_normalize", "calendar_map", "returns_negative",
        "stockout_mark", "promo_mark", "structural_break", "outlier_detect",
        "stockout_restore", "promo_strip", "missing_fill", "tag",
    )
    assert len(CLEANING_STEPS) == 12
    assert [step.index for step in CLEANING_STEPS] == list(range(1, 13))
    assert_step_order(STEP_SEQUENCE)
    with pytest.raises(CleaningError) as exc:
        assert_step_order(tuple(reversed(STEP_SEQUENCE)))
    assert exc.value.code == CONFLICT
    # 决策 21：促销标记(6) 必须在离群检测(8)之前
    assert STEP_SEQUENCE.index("promo_mark") < STEP_SEQUENCE.index("outlier_detect")


def test_a2_stockout_zero_is_not_truth() -> None:
    result = run_cleaning_dag(make_rows(), batch_id="b1")
    stockout_rows = [record for record in result.records if record.is_stockout]
    assert len(stockout_rows) == 2
    for record in stockout_rows:
        assert record.restoration is not None
        assert record.restoration.observed_value == 0.0
        assert record.restoration.interval_low > 0
        assert record.restoration.interval_low <= record.restoration.point_estimate
        assert record.value > 0  # 观测 0 已被区间估计替换
        assert record.quality_flag == "估算"
    normal_rows = [record for record in result.records if not record.is_stockout]
    assert all(record.restoration is None for record in normal_rows)
    assert result.stockout_days == 2
    assert [log.key for log in result.step_logs] == list(STEP_SEQUENCE)


def test_a3_restore_interval_required_and_no_empirical_grade() -> None:
    with pytest.raises(CleaningError) as exc:
        restore_stockout(0.0, estimated_from_id="x", peer_values=[])
    assert exc.value.code == ACTUAL_ERROR_INTERVAL_MISSING
    result = restore_stockout(
        0.0,
        estimated_from_id="batch:row",
        peer_values=[1.5, 1.8, 2.0, 2.2, 1.9],
    )
    assert 0 < result.interval_low <= result.point_estimate <= result.interval_high
    assert result.evidence_grade in ("品类默认", "人工假设")
    assert "情景假设" in result.evidence_note
    assert "实证" not in str(result.evidence_grade)


def test_a4_promo_lift_carries_evidence_grade() -> None:
    with pytest.raises(CleaningError) as exc:
        strip_promotion(
            3.0, discount=0.7, has_control_group=True, control_group_baseline=2.0
        )
    assert exc.value.code == ACTUAL_POLLUTION_UNLABELED
    empirical = strip_promotion(
        3.0,
        discount=0.7,
        has_control_group=True,
        control_group_baseline=2.0,
        evidence_ref="CTRL-001",
    )
    assert empirical.lift_evidence_grade == "实证"
    assert empirical.evidence_ref == "CTRL-001"
    assert empirical.baseline_value == 2.0
    scenario = strip_promotion(3.0, discount=0.7, has_control_group=False)
    assert scenario.lift_evidence_grade == "品类默认"
    assert scenario.evidence_ref is None
    assert "情景假设，不可证伪" in scenario.evidence_note


def test_a5_as_of_required_and_aware() -> None:
    with pytest.raises(ContractViolation) as exc:
        cleaning_api.parse_as_of(None)
    assert exc.value.code == LEAK_GUARD_VIOLATION
    with pytest.raises(ContractViolation):
        cleaning_api.parse_as_of("2023-07-01")  # naive 拒绝
    with pytest.raises(ValueError):
        cleaning_service.assert_knowledge_boundary(make_rows(), as_of=datetime(2023, 7, 1))
    batch_id, _ = make_batch()
    response = cleaning_api.get_triples(batch_id, as_of=None)
    assert response.status_code == 422
    assert json.loads(response.body)["code"] == LEAK_GUARD_VIOLATION


def test_a6_triples_all_three_present_or_rejected() -> None:
    rules = RuleVersions(restore="1.0.0", comparability="1.0.0", cleaning="1.0.0", mapping="1.0.0")
    with pytest.raises(CleaningError) as exc:
        build_triple(
            strict_value=1.0, strict_coverage_rate=None, strict_n_points=1,
            restored_value=1.0, restored_interval=(0.9, 1.1),
            restored_rule_version="1.0.0", restored_n_points=1,
            full_value=1.0, full_pollution_rate=0.1, full_pollution_codes=["缺货"],
            full_n_points=1, rule_versions=rules,
        )
    assert exc.value.code == ACTUAL_BASIS_INCOMPLETE
    with pytest.raises(CleaningError) as exc2:
        assert_triple_complete(None)
    assert exc2.value.code == ACTUAL_BASIS_INCOMPLETE

    batch_id, _ = make_batch()
    cleaning_service.run_cleaning(batch_id, as_of=AS_OF)
    triple = cleaning_service.get_triples(batch_id, as_of=AS_OF)
    assert triple.strict.coverage_rate is not None
    assert triple.restored.error_interval is not None
    assert triple.full.pollution_rate is not None
    response = cleaning_api.get_triples(batch_id, as_of="2023-07-01T00:00:00Z")
    assert isinstance(response, dict)
    assert response["code"] == "OK"
    data = response["data"]
    assert isinstance(data, dict)
    assert set(("strict", "restored", "full")).issubset(data)


def test_a7_triples_api_rejects_incomplete_basis(monkeypatch: pytest.MonkeyPatch) -> None:
    batch_id, _ = make_batch()

    def broken(*_args: object, **_kwargs: object) -> None:
        raise CleaningError(ACTUAL_BASIS_INCOMPLETE, "构造缺栏")

    monkeypatch.setattr(cleaning_service, "get_triples", broken)
    response = cleaning_api.get_triples(batch_id, as_of="2023-07-01T00:00:00Z")
    assert response.status_code == 422
    assert json.loads(response.body)["code"] == ACTUAL_BASIS_INCOMPLETE


def test_a8_batch_fingerprint_reproducible() -> None:
    csv_path = PROJECT_ROOT / "poC数据" / "PoC演示数据-真实底座加模拟补丁.csv"
    if not csv_path.exists():
        pytest.skip("演示 CSV 不存在，跳过真实指纹校验")
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "import_demo_csv", PROJECT_ROOT / "backend" / "scripts" / "import_demo_csv.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sha256 = module.compute_sha256(csv_path)
    batch_id = module.make_batch_id(csv_path.name, sha256)
    columns, rows = module.load_rows(csv_path)
    assert len(columns) == 34
    assert len(rows) == 37471
    assert sha256 == "4eb7654d8c0591476ea921220525a9fc91e2741be62dc4d92c368ede62188f36"
    assert batch_id == "4783d7f5-d55b-507d-84cd-40a2e555f867"


def test_a9_semantic_mapping_needs_human_confirmation() -> None:
    suggestions = suggest_mappings(["product_id", "sale_amount", "unknown_field"])
    assert all(item.status == "proposed" for item in suggestions)
    assert suggestions[-1].target_entity == "待人工确认"
    with pytest.raises(CleaningError) as exc:
        confirm_mapping(suggestions[0], confirm_by="", evidence_ref="E-1")
    assert exc.value.code == FORBIDDEN
    confirmed = confirm_mapping(
        suggestions[0], confirm_by="operator-1", evidence_ref="E-1"
    )
    assert confirmed.status == "confirmed"
    assert confirmed.confirm_by == "operator-1"
    assert confirmed.diff


def test_a10_routers_exported_and_registrable() -> None:
    assert ingest_api.router is not None
    assert cleaning_api.router is not None
    app = FastAPI()
    app.include_router(ingest_api.router)
    app.include_router(cleaning_api.router)
    ingest_paths = {getattr(route, "path", "") for route in ingest_api.router.routes}
    cleaning_paths = {getattr(route, "path", "") for route in cleaning_api.router.routes}
    assert "/v1/ingest/batches" in ingest_paths
    assert "/v1/semantics/mappings" in ingest_paths
    assert "/v1/cleaning/steps" in cleaning_paths
    assert "/v1/actual-values/triples" in cleaning_paths


def test_a11_cleaning_deterministic() -> None:
    rows = make_rows()
    first = run_cleaning_dag(rows, batch_id="b1")
    second = run_cleaning_dag(rows, batch_id="b1")
    assert [record.value for record in first.records] == [
        record.value for record in second.records
    ]
    assert [log.detail for log in first.step_logs] == [
        log.detail for log in second.step_logs
    ]
