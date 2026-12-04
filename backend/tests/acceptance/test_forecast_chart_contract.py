"""预测图 T1 后端契约验收：同批可见观测 / 三档分流 / 五分位点 / 参考值。

真跑命令：python -m pytest backend/tests/acceptance/test_forecast_chart_contract.py -v
依据：预测图-产品交互方案.md §2、预测图-组件技术方案.md §2/§4。
承重墙：n<400 fail-closed；人工假设不进数值结论；不泄漏未来；core/ 零改动。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import cast

import numpy as np
import pytest

from backend.app.plugins.models.base import (
    EVIDENCE_HYPOTHESIS,
    MIN_EVIDENCE_SAMPLES,
    Observation,
    PredictionFrame,
    ScoredPoint,
    Series,
    visible_observations,
)
from backend.app.plugins.models.naive_plugin import NaivePlugin
from backend.app.services.forecast_orchestrator import (
    MIN_HISTORY_WEEKS,
    REFERENCE_UPGRADE_CONDITION,
    TIER_FORMAL,
    TIER_REFERENCE,
    TIER_REJECTED,
    _BACKTEST_POINT_CACHE,
    _calibration_origins,
    _history_tier,
    ForecastOrchestrator,
    ForecastRequest,
)

UTC = timezone.utc
BASE = datetime(2023, 1, 1, tzinfo=UTC)
HORIZONS = (1, 2, 4, 8)
QUANTILE_KEYS = ("p10", "p25", "p45", "p50", "p55", "p75", "p90")


@pytest.fixture(autouse=True)
def _clear_prediction_cache() -> None:
    _BACKTEST_POINT_CACHE.clear()


def _periodic_series(
    count: int, *, step_days: int = 1, series_id: str = "SKU-1", amplitude: float = 1000.0
) -> Series:
    """周周期日序列：相邻日差分 ±amplitude，但季节朴素预测精确。"""
    observations = tuple(
        Observation(
            occurred_at=BASE + timedelta(days=index * step_days),
            value=amplitude if index % 7 == 0 else 0.0,
            known_at=BASE + timedelta(days=index * step_days),
        )
        for index in range(count)
    )
    return Series(series_id=series_id, observations=observations)


def _as_of(series: Series) -> datetime:
    known = series.observations[-1].known_at
    assert known is not None
    return known + timedelta(days=5)


def _result(series: Series):  # type: ignore[no-untyped-def]
    orchestrator = ForecastOrchestrator(plugins={"naive": NaivePlugin()})
    return orchestrator.run(
        ForecastRequest(as_of=_as_of(series), horizons=HORIZONS, series=(series,))
    ).as_dict()


class _FixedPlugin(NaivePlugin):
    """真实插件输出固定点值与包络；用于证明 reference_* 来自模型而非合成。"""

    def predict(self, artifact_ref, predict_spec):  # type: ignore[no-untyped-def]
        return PredictionFrame(
            plugin_name="naive",
            model_version=artifact_ref.model_version,
            series_id=predict_spec.origin.isoformat(),
            points=tuple(
                ScoredPoint(horizon=h, point=123.5, p10=100.0, p50=123.5, p90=180.0)
                for h in predict_spec.horizons
            ),
        )


class _JitterPlugin(NaivePlugin):
    """按原点注入有界抖动，让回测残差分位点互不相等（验证同源口径）。"""

    def predict(self, artifact_ref, predict_spec):  # type: ignore[no-untyped-def]
        frame = super().predict(artifact_ref, predict_spec)
        # 连续相位保证残差分位数互不相等；只依赖原点，不读未来。
        phase = predict_spec.origin.toordinal() * 0.37 % 1.0 - 0.5
        return PredictionFrame(
            plugin_name="naive",
            model_version=frame.model_version,
            series_id=frame.series_id,
            points=tuple(
                ScoredPoint(
                    horizon=p.horizon,
                    point=None if p.point is None else p.point + phase * p.horizon,
                )
                for p in frame.points
            ),
            engine=frame.engine,
        )


def test_history_tier_boundaries_are_single_source() -> None:
    """三档边界只在后端实现一份：3/4/51/52 周与 n=400。"""
    assert _history_tier(MIN_HISTORY_WEEKS - 1, 1000, True) == TIER_REJECTED
    assert _history_tier(MIN_HISTORY_WEEKS, 0, False) == TIER_REFERENCE
    assert _history_tier(51, 1000, True) == TIER_REFERENCE
    assert _history_tier(52, MIN_EVIDENCE_SAMPLES - 1, True) == TIER_REFERENCE
    assert _history_tier(52, MIN_EVIDENCE_SAMPLES, True) == TIER_FORMAL
    assert _history_tier(52, MIN_EVIDENCE_SAMPLES, False) == TIER_REFERENCE


def test_tier_a_has_five_quantiles_observations_and_no_references() -> None:
    """A 档：五分位点齐全、可见观测落行、references 空、无拒绝标记。"""
    series = _periodic_series(900)
    data = _result(series)
    assert data["min_history_rejected"] is False
    assert data["reject_reason"] == ""
    assert data["references"] == []
    assert len(data["visible_observations"]) == 900
    for row in data["visible_observations"]:
        assert isinstance(row, dict)
        assert row["series_id"] == series.series_id
        assert row["occurred_at"] and row["value"] is not None
        assert row["known_at"] is not None
    for point, interval in zip(data["points"], data["intervals"], strict=True):
        assert interval["verdict"] == "通过"
        assert cast(int, interval["sample_size"]) >= MIN_EVIDENCE_SAMPLES
        for key in QUANTILE_KEYS:
            assert isinstance(point[key], (int, float))
            assert point[key] == interval[key]
        assert point["p10"] <= point["p25"] <= point["p45"] <= point["p50"]
        assert point["p50"] <= point["p55"] <= point["p75"] <= point["p90"]


def test_tier_b_small_sample_uses_reference_value() -> None:
    """B 档（n<400）：真实 point + 人工假设标 + 人话原因 + 升级条件；统计区间仍 fail-closed。"""
    series = _periodic_series(400)
    data = _result(series)
    assert data["min_history_rejected"] is False
    assert data["reject_reason"] == ""
    sample_size = data["intervals"][0]["sample_size"]
    assert isinstance(sample_size, int) and sample_size < MIN_EVIDENCE_SAMPLES
    for point, interval in zip(data["points"], data["intervals"], strict=True):
        # 四要素：① point 真实非 null；② 人工假设标；③ 真实值人话原因；④ 升级条件。
        assert point["point"] is not None
        assert point["evidence_grade"] == EVIDENCE_HYPOTHESIS
        assert "58 周" in point["reason"] and "52 周" in point["reason"]
        assert f"n={sample_size}" in point["reason"] and "400" in point["reason"]
        assert "不作承诺" in point["reason"]
        assert point["upgrade_condition"] == REFERENCE_UPGRADE_CONDITION
        assert "52 周" in point["upgrade_condition"] and "400 样本" in point["upgrade_condition"]
        # 统计区间承重墙不破：coverage / 分位数继续 fail-closed。
        assert interval["coverage"] is None
        assert interval["verdict"] == "证据不足"
        for key in QUANTILE_KEYS:
            assert point[key] is None
            assert interval[key] is None
    references = data["references"]
    assert references
    for ref in references:
        assert ref["series_id"] == series.series_id
        assert ref["horizon"] in HORIZONS
        assert ref["reference_point"] is not None
        assert ref["reference_range"] is not None
        assert ref["evidence_grade"] == EVIDENCE_HYPOTHESIS
        assert "58 周" in ref["reason"] and "52 周" in ref["reason"]
        assert "n=391" in ref["reason"] and "400" in ref["reason"]
        assert "不作承诺" in ref["reason"]
    # 参考点不是另造的数：与插件实际输出一致，且与数值结论隔离。
    fixed_data = ForecastOrchestrator(plugins={"naive": _FixedPlugin()}).run(
        ForecastRequest(as_of=_as_of(series), horizons=HORIZONS, series=(series,))
    ).as_dict()
    for ref in fixed_data["references"]:
        assert ref["reference_point"] == 123.5
        assert ref["reference_range"] == [100.0, 180.0]
    # 真实模型输出同样原样透出到 points[].point，不是编排器另造的数。
    for point in fixed_data["points"]:
        assert point["point"] == 123.5
        assert point["evidence_grade"] == EVIDENCE_HYPOTHESIS


def test_tier_b_short_history_reports_actual_weeks() -> None:
    """B 档（历史 17 周 < 52）：point 有真实值 + 人工假设标 + 真实周数原因 + 升级条件。"""
    series = _periodic_series(17, step_days=7)
    data = _result(series)
    assert data["min_history_rejected"] is False
    assert data["reject_reason"] == ""
    assert data["references"]
    assert len(data["visible_observations"]) == 17
    for ref in data["references"]:
        assert "历史仅 17 周" in ref["reason"]
        assert "52 周" in ref["reason"] and "400" in ref["reason"]
    sample_size = data["intervals"][0]["sample_size"]
    for point in data["points"]:
        # 四要素：① point 真实非 null；② 人工假设标；③ 真实值人话原因；④ 升级条件。
        assert point["point"] is not None
        assert point["evidence_grade"] == EVIDENCE_HYPOTHESIS
        assert "历史仅 17 周" in point["reason"]
        assert "52 周" in point["reason"] and "400" in point["reason"]
        assert f"n={sample_size}" in point["reason"]
        assert point["upgrade_condition"] == REFERENCE_UPGRADE_CONDITION
        assert "52 周" in point["upgrade_condition"] and "400 样本" in point["upgrade_condition"]


def test_tier_c_rejects_below_one_month_without_reference() -> None:
    """C 档（历史 3 周）：min_history_rejected=true、原因明确、无图无参考值。"""
    series = _periodic_series(3, step_days=7)
    data = _result(series)
    assert data["min_history_rejected"] is True
    assert "3 周" in data["reject_reason"]
    assert "不足 1 个月最低门槛" in data["reject_reason"]
    assert "请补充历史数据后重试" in data["reject_reason"]
    assert data["references"] == []
    assert all(point["point"] is None for point in data["points"])
    assert len(data["visible_observations"]) == 3


def test_visible_observations_exclude_future_and_honor_business_known_at() -> None:
    """防泄漏：known_at 晚于 as_of 的极端值不可见；business_known_at 优先。"""
    series = _periodic_series(900)
    future_day = BASE + timedelta(days=400)
    leaked = Observation(
        occurred_at=future_day,
        value=1e9,
        known_at=_as_of(series) + timedelta(days=365),
    )
    early_business = Observation(
        occurred_at=BASE + timedelta(days=401),
        value=42.0,
        known_at=_as_of(series) + timedelta(days=365),
        business_known_at=BASE + timedelta(days=402),
    )
    mixed = Series(
        series_id=series.series_id,
        observations=(*series.observations, leaked, early_business),
    )
    as_of = _as_of(series)
    data = ForecastOrchestrator(plugins={"naive": NaivePlugin()}).run(
        ForecastRequest(as_of=as_of, horizons=HORIZONS, series=(mixed,))
    ).as_dict()
    rows = data["visible_observations"]
    assert len(rows) == 901  # 极端值被挡；business_known_at 可见行进入同批
    assert all(row["value"] != 1e9 for row in rows)
    assert all(row["occurred_at"] <= as_of.isoformat() for row in rows)
    business_rows = [row for row in rows if row["value"] == 42.0]
    assert len(business_rows) == 1
    assert business_rows[0]["occurred_at"] == early_business.occurred_at.isoformat()
    assert business_rows[0]["business_known_at"] == early_business.business_known_at.isoformat()
    assert rows == sorted(rows, key=lambda row: str(row["occurred_at"]))


def test_extra_quantiles_share_backtest_residual_quantile_basis() -> None:
    """五分位点与 P10/P90 同源：均取同批回测残差的 np.quantile。"""
    series = _periodic_series(900)
    orchestrator = ForecastOrchestrator(plugins={"naive": _JitterPlugin()})
    as_of = _as_of(series)
    data = orchestrator.run(
        ForecastRequest(as_of=as_of, horizons=HORIZONS, series=(series,))
    ).as_dict()
    visible = visible_observations(series, as_of)
    origins = _calibration_origins(series, as_of, HORIZONS)
    errors_by_h = orchestrator._collect_backtest_errors_by_h(
        series, visible, origins, HORIZONS, ("naive",), {"naive": 1.0}
    )
    for point in data["points"]:
        horizon = cast(int, point["horizon"])
        residuals = np.asarray(errors_by_h[horizon], dtype=float)
        assert residuals.size >= MIN_EVIDENCE_SAMPLES
        center = cast(float, point["point"])
        expected = {
            "p10": 0.10,
            "p25": 0.25,
            "p45": 0.45,
            "p50": None,
            "p55": 0.55,
            "p75": 0.75,
            "p90": 0.90,
        }
        assert center == point["p50"]
        for key, level in expected.items():
            if level is None:
                continue
            assert point[key] == pytest.approx(center + float(np.quantile(residuals, level)))
        assert point["p10"] < point["p25"] < point["p45"] < center
        assert center < point["p55"] < point["p75"] < point["p90"]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
