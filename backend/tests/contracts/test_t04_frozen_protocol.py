"""SDD-T04-VERIFY-07/08/09 / 契约 #9：评估协议冻结、采样门槛、显著性与指标五要素。

权威判据：施工图纸 §6.1 决策 48（协议冻结不可改）、§6.2（12 原点）、
§6.5（CI 下界 > 0）、§6.7.2（n<400 强制证据不足）、§6.3（指标五要素）。
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from backend.app.core.guards.promote import INSUFFICIENT_SAMPLE_GATE, PromoteError
from backend.app.services.backtest_service import (
    METRIC_ELEMENTS,
    BacktestService,
    EvaluationProtocol,
    ProtocolError,
)

AS_OF = datetime(2026, 12, 1, tzinfo=timezone.utc)


def protocol(**overrides: object) -> EvaluationProtocol:
    """一条齐全的 10 项协议；默认 12 滚动原点。"""
    data: dict[str, object] = {
        "origin_rule": "rolling-origin每周一步",
        "horizons": (1, 2, 4, 8),
        "train_visibility": "min_train=52周+embargo1",
        "known_at_filter": "knowledge_time <= origin",
        "window_strategy": "扩展窗口",
        "target_basis": "严格口径",
        "missing_policy": "填补并标注",
        "metric_weights": "缺货/积压加权",
        "ci_method": "配对bootstrap 95%",
        "release_gate": "效应量≥1pp且CI下界>0",
    }
    data.update(overrides)
    return EvaluationProtocol(**data)  # type: ignore[arg-type]


def test_protocol_freeze_is_deterministic() -> None:
    """同输入同哈希；创建即冻结。"""
    first = protocol().freeze()
    second = protocol().freeze()
    assert first.frozen is True
    assert first.digest == second.digest
    assert first.protocol_id == second.protocol_id


def test_incomplete_protocol_cannot_freeze() -> None:
    """10 项缺一或原点数不是 12 → FORBIDDEN。"""
    with pytest.raises(ProtocolError) as caught:
        protocol(release_gate="").freeze()
    assert caught.value.code == "FORBIDDEN"
    with pytest.raises(ProtocolError):
        protocol(origin_count=11).freeze()


def test_frozen_protocol_cannot_be_changed() -> None:
    """协议修改（含原点数）必须新版本并重跑。"""
    frozen = protocol().freeze()
    with pytest.raises(ProtocolError) as caught:
        frozen.assert_same({**protocol().as_dict(), "origin_count": 11})
    assert caught.value.code == "FORBIDDEN"


def test_sample_below_400_is_insufficient() -> None:
    """n<400 强制证据不足，coverage 不报点估计。"""
    frozen = protocol().freeze()
    with pytest.raises(PromoteError) as caught:
        BacktestService().evaluate(
            frozen,
            {"origin_count": 12},
            as_of=AS_OF,
            sample_n=399,
            n_comparisons=4,
            coverage=None,
            effect_size_pp=2.0,
            ci=(0.5, 1.0),
        )
    assert caught.value.code == INSUFFICIENT_SAMPLE_GATE


def test_significant_result_and_alpha_family() -> None:
    """效应量 ≥1pp 且 CI 下界 >0 → 通过；α_family = 0.05/n。"""
    frozen = protocol().freeze()
    result = BacktestService().evaluate(
        frozen,
        {"origin_count": 12},
        as_of=AS_OF,
        sample_n=400,
        n_comparisons=4,
        coverage=0.9,
        effect_size_pp=1.2,
        ci=(0.3, 1.5),
        metrics=[
            {
                "name": "WAPE",
                "sample_size": 400,
                "zero_rate": 0.1,
                "time_window": "104周",
                "aggregation": "日",
                "algorithm_version": "lightgbm-v1",
            }
        ],
    )
    data = result.as_dict()
    assert data["verdict"] == "通过"
    assert data["coverage"] == 0.9
    assert data["alpha_family"] == pytest.approx(0.0125)
    assert "diagnoses" in data
    assert "net_profit" not in str(data)


def test_ci_crossing_zero_is_no_evidence() -> None:
    """CI 跨 0 写'无显著证据'，不报下降了多少。"""
    result = BacktestService().evaluate(
        protocol().freeze(),
        {"origin_count": 12},
        as_of=AS_OF,
        sample_n=400,
        n_comparisons=3,
        coverage=0.9,
        effect_size_pp=1.5,
        ci=(-0.2, 0.8),
    )
    assert result.verdict == "证据不足"
    assert "无显著证据" in result.significance_note
    assert result.alpha_family == pytest.approx(0.05 / 3)


def test_metric_without_five_elements_is_rejected() -> None:
    """指标五要素缺一不显示（§6.3）。"""
    with pytest.raises(ProtocolError) as caught:
        BacktestService().evaluate(
            protocol().freeze(),
            {"origin_count": 12},
            as_of=AS_OF,
            sample_n=400,
            n_comparisons=1,
            coverage=0.9,
            effect_size_pp=1.2,
            ci=(0.2, 1.0),
            metrics=[{"name": "WAPE", "sample_size": 400}],
        )
    assert caught.value.code == "FORBIDDEN"
    assert len(METRIC_ELEMENTS) == 5
