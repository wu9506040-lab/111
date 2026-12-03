"""SDD-T04-VERIFY-01/02/03/04 / 契约 #7/#11：四层解释、诚实引擎、因果边界、五类误差。

权威判据：施工图纸 §6.6（四层 / 决策 54/55/56）、§6.9（误差诊断七要素）、
技术架构方案 §4.6（W5）；反事实无识别条件禁止数字位。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from backend.app.core.explanation.causal_language import (
    assert_no_causal_language,
    find_causal_phrases,
)
from backend.app.core.explanation.counterfactual import build_counterfactual
from backend.app.core.explanation.error_diagnosis import (
    ERROR_CATEGORIES,
    REQUIRED_ELEMENTS,
    diagnose_errors,
)
from backend.app.core.explanation.event_attribution import build_event_cards
from backend.app.core.explanation.four_layers import build_four_layers
from backend.app.core.explanation.shap_contrib import (
    ENGINE_INSUFFICIENT,
    ENGINE_LGB,
    ENGINE_PROXY,
    ENGINE_SHAP,
    feature_contributions,
)
from backend.app.core.explanation.causal_language import CausalLanguageError
from backend.app.services.explanation_service import ExplanationService

AS_OF = datetime(2026, 12, 1, tzinfo=timezone.utc)


def test_layer1_identity_error_is_zero() -> None:
    """第 1 层硬恒等式：残差反解后 identity_error 恒为 0。"""
    bundle = build_four_layers(
        run_id="run-1",
        as_of=AS_OF,
        model_version="lightgbm-v1",
        snapshot_id="snap-1",
        point=10.0,
        components={"baseline": 8.0, "trend": 1.0, "seasonality": 0.5, "event_lift": 0.5},
        feature_names=["lag1", "lag7"],
        matrix=((1.0, 2.0), (2.0, 3.0), (3.0, 4.0)),
        events=(),
        counterfactual=build_counterfactual("若不断货"),
        frozen_at="2026-12-01T00:00:00Z",
    )
    assert len(bundle.layers) == 4
    first = bundle.layers[0].content
    assert first["residual"] == pytest.approx(0.0)
    assert first["identity_error"] == pytest.approx(0.0)
    assert bundle.layers[0].evidence_level == "恒等式"


def test_layer1_insufficient_has_no_numbers() -> None:
    """预测证据不足时第 1 层不硬填数字。"""
    bundle = build_four_layers(
        run_id="run-2",
        as_of=AS_OF,
        model_version="lightgbm-v1",
        snapshot_id="snap-1",
        point=None,
        components={},
        feature_names=(),
        matrix=(),
        events=(),
        counterfactual=build_counterfactual("若不断货"),
        frozen_at="2026-12-01T00:00:00Z",
    )
    assert bundle.layers[0].content["identity_error"] is None
    assert bundle.layers[0].evidence_level == "证据不足"
    assert bundle.evidence_level == "证据不足"


def test_engine_label_is_honest_without_shap() -> None:
    """未装 shap / 无 booster 时 engine 只能是等价实现，不能冒充 TreeSHAP。"""
    result = feature_contributions(
        ["lag1", "lag7", "exo_promo"],
        ((1.0, 2.0, 0.0), (2.0, 1.0, 1.0), (3.0, 3.0, 0.0)),
    )
    assert result.engine in {ENGINE_LGB, ENGINE_PROXY, ENGINE_SHAP, ENGINE_INSUFFICIENT}
    if result.engine != ENGINE_SHAP:
        assert result.is_shap is False
        assert "非 TreeSHAP" in result.note
    assert result.engine != ENGINE_INSUFFICIENT
    total = sum(item.value for item in result.contributions)
    assert total == pytest.approx(1.0)


def test_empty_matrix_returns_insufficient() -> None:
    """空矩阵不出贡献数字。"""
    assert feature_contributions([], []).engine == ENGINE_INSUFFICIENT


def test_counterfactual_without_identification_never_returns_number() -> None:
    """第 4 层无识别条件：区间丢弃、has_numeric=False（决策 55）。"""
    cf = build_counterfactual(
        "如果没断货本来会是多少", identified=False, interval=(10.0, 20.0)
    )
    assert cf.interval is None
    assert cf.has_numeric is False
    assert "证据不足" in cf.answer
    assert "interval" not in str(cf.as_dict()["interval"]) or cf.as_dict()["interval"] is None


def test_counterfactual_with_identification_returns_interval_only() -> None:
    """有识别条件时只给情景区间，不是点估计。"""
    cf = build_counterfactual(
        "有对照组的多棚情景", identified=True, interval=(8.0, 12.0)
    )
    assert cf.has_numeric is True
    assert cf.interval == (8.0, 12.0)
    assert "不是点估计" in cf.answer


def test_causal_language_detection_zero_false_negative() -> None:
    """诱导性因果句 100% 检出；免责声明不误伤。"""
    assert find_causal_phrases("促销导致销量上涨")
    assert find_causal_phrases("由于缺货因此低估")
    with pytest.raises(CausalLanguageError):
        assert_no_causal_language(["活动造成需求上升"])
    assert_no_causal_language(["模型归因，非因果", "观察性（非实验）"])


def test_event_cards_four_types_and_observational() -> None:
    """促销/节假日/活动/缺货四类事件；全部标观察性、携带可知时间。"""
    events = [
        {
            "event_type": name,
            "occurred_at": (AS_OF - timedelta(days=2)).isoformat().replace("+00:00", "Z"),
            "known_at": (AS_OF - timedelta(days=1)).isoformat().replace("+00:00", "Z"),
            "narrative": f"{name}与销量共变",
        }
        for name in ("促销", "节假日", "活动", "缺货")
    ]
    cards = build_event_cards(events, AS_OF)
    assert len(cards) == 4
    for card in cards:
        assert "观察性（非实验）" in card.disclaimer
        assert "非因果" in card.disclaimer
        assert len(card.known_times) == 1

    future = [
        {
            "event_type": "促销",
            "occurred_at": (AS_OF - timedelta(days=1)).isoformat().replace("+00:00", "Z"),
            "known_at": (AS_OF + timedelta(days=1)).isoformat().replace("+00:00", "Z"),
            "narrative": "未来才获知的事件",
        }
    ]
    assert build_event_cards(future, AS_OF) == ()


def test_error_diagnosis_five_categories_seven_elements() -> None:
    """五类误差 + 七要素；样本不足 5 类全部证据不足。"""
    signals = {
        "缺货率": 0.5,
        "特征缺失率": 0.1,
        "残差自相关": 0.4,
        "审批延迟": 2.0,
        "变点分析": 1.0,
    }
    diagnoses = diagnose_errors(signals, sample_n=500)
    assert {item.category for item in diagnoses} == set(ERROR_CATEGORIES)
    for item in diagnoses:
        payload = item.as_dict()
        assert all(name in payload for name in REQUIRED_ELEMENTS)
        assert "反证" in payload
    insufficient = diagnose_errors(signals, sample_n=100)
    assert len(insufficient) == 5
    assert all(item.is_insufficient for item in insufficient)


def test_explanation_service_aggregates_same_run() -> None:
    """服务层聚合：解释绑同一 run / model_version / snapshot_id，persist 可控。"""
    persisted: list[dict[str, object]] = []
    service = ExplanationService(persist=lambda data: persisted.append(data))
    forecast = {
        "run_id": "run-3",
        "as_of": "2026-12-01T00:00:00Z",
        "points": [{"horizon": 1, "point": 12.0}],
        "shap_inputs": [
            {
                "feature_names": ["lag1", "lag7"],
                "matrix": ((1.0, 2.0), (2.0, 3.0)),
            }
        ],
    }
    bundle = service.build(
        forecast,
        model_version="lightgbm-v1",
        snapshot_id="snap-3",
        frozen_at="2026-12-01T00:30:00Z",
    )
    data = bundle.as_dict()
    assert len(data["explanation"]["layers"]) == 4
    assert data["snapshot_id"] == "snap-3"
    assert data["frozen_at"] == "2026-12-01T00:30:00Z"
    service.build_and_persist(bundle)
    assert persisted and persisted[0]["run_id"] == "run-3"


def test_explanation_service_requires_run_and_snapshot() -> None:
    """缺 run_id / snapshot_id 拒绝，禁止冻结到未运行模型。"""
    service = ExplanationService()
    with pytest.raises(ValueError):
        service.build(
            {"as_of": "2026-12-01T00:00:00Z"},
            model_version="lightgbm-v1",
            snapshot_id="snap-4",
            frozen_at="2026-12-01T00:00:00Z",
        )
