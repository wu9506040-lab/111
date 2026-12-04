"""R1-T02 验收：促销 uplift 与基线分离 + 假设标注（五条可证伪判据）。

真跑命令：python -m pytest backend/tests/acceptance/test_promo_uplift.py -v
判据对应：《促销与新品-任务拆解.md》§R1-T02 与《促销与新品-增量PRD.md》§2.5
的 #3 / #4 / #5 / #6 / #9 / #10。每条都按"构造 → 动作 → 期望 → 判不通过"留证。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.plugins.models.base import Observation, Series
from backend.app.services.business_shared.annotation import (
    FIVE_ELEMENTS,
    AnnotationError,
    PromoAssumption,
    WordingGateError,
    assert_allowed_wording,
    find_banned_wording,
    require_five_elements,
    wording_gate_rules,
)
from backend.app.services.forecast_orchestrator import ForecastRequest
from backend.app.services.scenario.whatif.api import router as whatif_router
from backend.app.services.scenario.whatif.effect import (
    PromoEffectError,
    list_promo_effects,
    record_promo_effect,
)
from backend.app.services.scenario.whatif.promo_forecast import (
    PromoForecastResult,
    build_promo_plan_at,
    forecast_with_promo,
)
from backend.app.services.scenario.whatif.promo_result import (
    build_no_promo_plan,
    build_promo_assumption,
    build_promo_compare_result,
)
from backend.app.services.scenario.whatif.service import ScenarioLedger

UTC = timezone.utc
BASE = datetime(2024, 1, 1, tzinfo=UTC)
HORIZONS = (1, 2, 4, 8)
ACTIVITY_INDEX = 3  # 第 4 个预测期（horizon=8）
ACTIVITY_HORIZON = HORIZONS[ACTIVITY_INDEX]
PLAN_08 = build_promo_plan_at(0.8, len(HORIZONS), ACTIVITY_INDEX)
PLAN_09 = build_promo_plan_at(0.9, len(HORIZONS), ACTIVITY_INDEX)
PLAN_10 = build_no_promo_plan(len(HORIZONS))


def make_series(count: int = 420, sign: int = 1) -> Series:
    """历史含 0.8/0.9/1.0 三档折扣与对应销量，关联由 sign 决定。

    系数不写死在预测层：三档训练样本让模型学到不同折扣的不同销量响应，
    sign 翻转时模型自动学到反向关联。
    """
    observations = tuple(
        Observation(
            occurred_at=BASE + timedelta(days=index),
            value=100.0
            + (index % 7) * 0.5
            + sign * (25.0 if index % 7 == 4 else (12.0 if index % 7 == 5 else 0.0))
            + index / count * 5.0,
            known_at=BASE + timedelta(days=index + 2),
            exogenous={
                "discount": 0.8 if index % 7 == 4 else (0.9 if index % 7 == 5 else 1.0),
                "is_promo": 1.0 if index % 7 in (4, 5) else 0.0,
            },
        )
        for index in range(count)
    )
    return Series(series_id="R1-T02-PROMO-SKU", observations=observations, level="base")


SERIES = make_series()
AS_OF = SERIES.observations[-1].occurred_at + timedelta(days=2)
NEG_SERIES = make_series(sign=-1)
NEG_AS_OF = NEG_SERIES.observations[-1].occurred_at + timedelta(days=2)


def _request(series: Series, as_of: datetime, plan: object) -> ForecastRequest:
    return ForecastRequest(
        as_of=as_of,
        horizons=HORIZONS,
        series=(series,),
        future_exogenous=plan,  # type: ignore[arg-type]
    )


@pytest.fixture(scope="module")
def result_08() -> PromoForecastResult:
    return forecast_with_promo(_request(SERIES, AS_OF, PLAN_08))


@pytest.fixture(scope="module")
def result_09() -> PromoForecastResult:
    return forecast_with_promo(_request(SERIES, AS_OF, PLAN_09))


@pytest.fixture(scope="module")
def result_10() -> PromoForecastResult:
    return forecast_with_promo(_request(SERIES, AS_OF, PLAN_10))


@pytest.fixture(scope="module")
def result_neg() -> PromoForecastResult:
    return forecast_with_promo(_request(NEG_SERIES, NEG_AS_OF, PLAN_08))


def _point(curve: Sequence[dict[str, object]] | None, horizon: int) -> float:
    assert curve is not None, "促销点曲线缺失"
    for row in curve:
        if row["horizon"] == horizon and isinstance(row["point"], (int, float)):
            return float(row["point"])
    raise AssertionError(f"horizon={horizon} 无有效点")


def _assumption(discount: float = 0.8) -> PromoAssumption:
    return build_promo_assumption(
        discount=discount,
        activity_weeks=(ACTIVITY_HORIZON,),
        as_of=AS_OF,
        activity_type="折扣",
        origin_type="客户录入",
        source_ref="客户促销计划表#2026W48",
    )


def test_1_three_discount_levels_pairwise_distinct(
    result_08: PromoForecastResult,
    result_09: PromoForecastResult,
    result_10: PromoForecastResult,
) -> None:
    """判据1：0.8/0.9/1.0 三档点两两不同；折扣改回 1.0 回到基线附近。"""
    points = {
        discount: _point(result.promo_curve, ACTIVITY_HORIZON)
        for discount, result in ((0.8, result_08), (0.9, result_09), (1.0, result_10))
    }
    values = list(points.values())
    assert len(set(values)) == 3, f"三档折扣点未两两不同：{points}"
    baseline = _point(result_08.baseline_curve, ACTIVITY_HORIZON)
    gap = abs(points[1.0] - baseline)
    assert gap < max(2.0, abs(baseline) * 0.05), (
        f"折扣 1.0 未回到基线附近：1.0={points[1.0]}，基线={baseline}，差={gap}"
    )


def test_2_correlation_sign_flip_flips_uplift(
    result_08: PromoForecastResult,
    result_neg: PromoForecastResult,
) -> None:
    """判据2/PRD#4：翻转训练数据促销-销量关联符号 → uplift 符号随之翻转。"""
    positive = _point(result_08.promo_curve, ACTIVITY_HORIZON) - _point(
        result_08.baseline_curve, ACTIVITY_HORIZON
    )
    negative = _point(result_neg.promo_curve, ACTIVITY_HORIZON) - _point(
        result_neg.baseline_curve, ACTIVITY_HORIZON
    )
    assert positive > 0, f"正向关联应产生正 uplift，实际 {positive}"
    assert negative < 0, f"符号翻转后 uplift 必须翻负，实际 {negative}（系数写死）"


def test_3_baseline_separated_and_invariant(
    result_08: PromoForecastResult,
    result_09: PromoForecastResult,
) -> None:
    """判据3/PRD#9：差额等于展示 uplift；基线不随促销计划变化。"""
    compared = build_promo_compare_result(result_08, (_assumption(),))
    affected = next(point for point in compared.uplift_points if point.horizon == ACTIVITY_HORIZON)
    expected = (affected.promo_point or 0.0) - (affected.baseline_point or 0.0)
    assert affected.uplift is not None
    assert affected.uplift == pytest.approx(expected)

    assert list(result_08.baseline_curve) == list(result_09.baseline_curve), (
        "基线随促销计划变化，uplift 口径不单一"
    )
    other = build_promo_compare_result(result_09, (_assumption(0.9),))
    assert [p.baseline_point for p in other.uplift_points] == [
        p.baseline_point for p in compared.uplift_points
    ]


def test_4_five_elements_and_wording_gate(result_08: PromoForecastResult) -> None:
    """判据4/PRD#5#6：五要素齐全缺一判不通过；uplift 文案无统计区间措辞。"""
    assumption = _assumption()
    require_five_elements(assumption)
    data = assumption.__dict__
    for field in FIVE_ELEMENTS:
        assert data[field] not in (None, "", ()), f"五要素缺 {field}"

    broken = replace(assumption, source_ref="")
    with pytest.raises(AnnotationError, match="source_ref"):
        require_five_elements(broken)

    compared = build_promo_compare_result(result_08, (assumption,))
    assert compared.render_mode == "ab_guidance", "客户录入即人工假设，必须 ab_guidance"
    assert compared.amount_field_count == 0
    assert find_banned_wording(compared.plain_text) == ()
    assert find_banned_wording(compared.disclaimer) == ()

    for banned in ("P10", "p50", "P90", "有 90% 把握", "置信度", "概率"):
        assert find_banned_wording(banned), f"措辞门禁漏拦：{banned}"
    with pytest.raises(WordingGateError):
        assert_allowed_wording("这次活动有 90% 把握")
    assert set(wording_gate_rules()["banned_patterns"]) == {
        "P10",
        "P50",
        "P90",
        "置信",
        "把握",
        "概率",
    }

    # 结果结构无统计分位字段、无金额字段（meta 字段 amount_field_count 除外）。
    payload = compared.as_dict()
    forbidden_keys = {"p10", "p50", "p90", "amount", "revenue", "profit", "净损益", "roi", "金额"}

    def collect_keys(node: object) -> set[str]:
        if isinstance(node, dict):
            keys: set[str] = set()
            for key, value in node.items():
                keys.add(str(key).lower())
                keys |= collect_keys(value)
            return keys
        if isinstance(node, list):
            found: set[str] = set()
            for item in node:
                found |= collect_keys(item)
            return found
        return set()

    assert not (collect_keys(payload) & forbidden_keys), "结果结构混入分位或金额字段"
    # 逐条引用可展开，且只含引用与证据标注，不复制业务数值。
    for ref in payload["references"]:
        assert set(ref) == {"ref_id", "origin_type", "evidence_grade", "note"}
    # 序列化后的展示文案不出现违禁统计措辞（wording_gate 是规则声明，不是展示文案）。
    display_payload = {key: value for key, value in payload.items() if key != "wording_gate"}
    serialized = json.dumps(display_payload, ensure_ascii=False)
    for banned in ("P10", "P50", "P90", "置信", "把握", "概率"):
        assert banned not in serialized, f"展示文案出现违禁措辞：{banned}"


def test_5_promo_effect_fact_record_fields() -> None:
    """判据5/PRD#10：scenario_run 有引用/实际/预测/差额/方向，缺字段判不通过。"""
    ledger = ScenarioLedger()
    fact = record_promo_effect(
        tenant_id="r1-t02-tenant",
        as_of=AS_OF,
        base_run_ref="base-run-1",
        plan_ref="promo-plan-v1",
        horizon=ACTIVITY_HORIZON,
        actual_sales=120.0,
        predicted_value=111.61093942334833,
        ledger=ledger,
    )
    assert fact.plan_ref == "promo-plan-v1"
    assert fact.actual_sales == pytest.approx(120.0)
    assert fact.predicted_value == pytest.approx(111.61093942334833)
    assert fact.delta == pytest.approx(8.38906057665167)
    assert fact.direction == "上升"

    rows = list_promo_effects(
        tenant_id="r1-t02-tenant", base_run_ref="base-run-1", as_of=AS_OF, ledger=ledger
    )
    assert len(rows) == 1, "事实记录未追加到 scenario_run 台账"
    record = rows[0].as_dict()
    for field in ("plan_ref", "actual_sales", "predicted_value", "delta", "direction"):
        assert field in record and record[field] not in (None, ""), f"事实记录缺 {field}"
    assert record["amount_field_count"] == 0

    # append-only：第二次追加不覆盖第一次。
    record_promo_effect(
        tenant_id="r1-t02-tenant",
        as_of=AS_OF,
        base_run_ref="base-run-1",
        plan_ref="promo-plan-v2",
        horizon=ACTIVITY_HORIZON,
        actual_sales=100.0,
        predicted_value=110.0,
        ledger=ledger,
    )
    rows = list_promo_effects(
        tenant_id="r1-t02-tenant", base_run_ref="base-run-1", as_of=AS_OF, ledger=ledger
    )
    assert len(rows) == 2 and rows[1].direction == "下降"

    with pytest.raises(PromoEffectError, match="plan_ref"):
        record_promo_effect(
            tenant_id="r1-t02-tenant",
            as_of=AS_OF,
            base_run_ref="base-run-1",
            plan_ref="",
            horizon=ACTIVITY_HORIZON,
            actual_sales=1.0,
            predicted_value=1.0,
            ledger=ledger,
        )


def _http_payload() -> dict[str, object]:
    return {
        "as_of": AS_OF.isoformat(),
        "horizons": list(HORIZONS),
        "series": [
            {
                "series_id": SERIES.series_id,
                "level": SERIES.level,
                "observations": [
                    {
                        "occurred_at": obs.occurred_at.isoformat(),
                        "value": obs.value,
                        "known_at": obs.known_at.isoformat() if obs.known_at else None,
                        "exogenous": dict(obs.exogenous),
                    }
                    for obs in SERIES.observations
                ],
            }
        ],
        "future_exogenous": [dict(item) for item in PLAN_08],
    }


def test_6_promo_uplift_endpoint_contract() -> None:
    """新增端点：HTTP 同时取回点差、五要素假设、来源引用；无分位无金额。"""
    app = FastAPI()
    app.include_router(whatif_router)
    response = TestClient(app).post(
        "/v1/whatif/promo-uplift",
        json=_http_payload(),
        headers={"X-Tenant-Id": "r1-t02-tenant"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["code"] == "OK", body
    data = body["data"]
    assert data["render_mode"] == "ab_guidance"
    assert data["amount_field_count"] == 0
    assert len(data["uplift_points"]) == len(HORIZONS)
    assert len(data["assumptions"]) == 1 and len(data["references"]) == 1
    assumption = data["assumptions"][0]
    assert set(assumption) == {
        "discount",
        "activity_weeks",
        "activity_iso_weeks",
        "activity_type",
        "evidence_grade",
        "source_ref",
    }
    assert assumption["discount"] == pytest.approx(0.8)
    assert assumption["activity_weeks"] == [ACTIVITY_HORIZON]
    assert assumption["evidence_grade"] == "人工假设"
    point = next(row for row in data["uplift_points"] if row["horizon"] == ACTIVITY_HORIZON)
    assert point["uplift"] == pytest.approx(
        point["promo_point"] - point["baseline_point"]
    )
    assert point["uplift"] > 0


def test_effect_record_rejects_naive_as_of() -> None:
    """承重墙：事实记录同样强制 as_of aware，缺即拒绝。"""
    with pytest.raises(ValueError):
        record_promo_effect(
            tenant_id="r1-t02-tenant",
            as_of=datetime(2024, 1, 1),  # naive，必拒
            base_run_ref="base-run-1",
            plan_ref="promo-plan-v1",
            horizon=ACTIVITY_HORIZON,
            actual_sales=1.0,
            predicted_value=1.0,
            ledger=ScenarioLedger(),
        )
