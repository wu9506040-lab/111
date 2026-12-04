"""T05 端到端验收：真实 CSV 切片跑通「清洗 → 预测 → 解释」三块链路。

权威源：技术架构方案 §11.3 M1 退出标准、§12.3；SDD规格-T05 A3/A4/A5/A6。
可证伪点：
- 缺货还原只输出区间与估算标，不出精确真值；
- n<400 时预测强制「证据不足」，coverage / 分位数全 None；
- 解释绑定同一 forecast_run 且绝不出现净损益排名；
- detail 三冻结键齐全时注入同批次四层解释；缺任一保持原样，前端诚实占位层是正确 fail-closed。
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from backend.app.api.v1.forecast import _inject_explanation
from backend.app.core.explanation.shap_contrib import (
    ENGINE_INSUFFICIENT,
    ENGINE_LGB,
    ENGINE_PROXY,
    ENGINE_SHAP,
)
from backend.app.core.profiling.models import RawRow
from backend.app.core.profiling.cleaning_dag import run_cleaning_dag
from backend.app.plugins.models.base import EVIDENCE_HYPOTHESIS, Observation, Series
from backend.app.services.explanation_service import ExplanationService
from backend.app.services.forecast_orchestrator import (
    REFERENCE_UPGRADE_CONDITION,
    ForecastOrchestrator,
    ForecastRequest,
)
from backend.scripts.import_demo_csv import load_rows

UTC = timezone.utc
PROJECT_ROOT = Path(__file__).resolve().parents[3]
CSV = PROJECT_ROOT / "poC数据" / "PoC演示数据-真实底座加模拟补丁.csv"
FROZEN_AT = "2026-12-02T00:00:00Z"


def _as_utc(day: Any) -> datetime:
    return datetime.combine(day, datetime.min.time(), tzinfo=UTC)


@pytest.fixture(scope="module")
def sku_rows() -> list[RawRow]:
    """真实 CSV 中行数最多的 SKU，按时间排序——数据可替换，切片方式固定。"""
    if not CSV.exists():
        pytest.skip("演示 CSV 不存在，跳过真实数据端到端验收")
    _, rows = load_rows(CSV)
    counts: Counter[str] = Counter(row.product_id for row in rows)
    sku = min(counts.items(), key=lambda item: (-item[1], item[0]))[0]
    return sorted(
        (row for row in rows if row.product_id == sku),
        key=lambda row: (row.occurred_at, row.row_no),
    )


@pytest.fixture(scope="module")
def cleaned_records(sku_rows: list[RawRow]) -> list[Any]:
    """12 步 DAG 清洗后的标准事实行。"""
    return list(run_cleaning_dag(sku_rows, batch_id="e2e-m1-clean").records)


@pytest.fixture(scope="module")
def insufficient_detail(cleaned_records: list[Any]) -> dict[str, object]:
    """取连续 350 天清洗后观测（<52 周且 <400 样本），跑一次预测 detail。"""
    records = cleaned_records[:350]
    observations = tuple(
        Observation(
            occurred_at=_as_utc(record.occurred_at),
            value=float(record.value),
            known_at=_as_utc(record.known_at),
            business_known_at=(
                _as_utc(record.business_known_at)
                if record.business_known_at is not None
                else None
            ),
            exogenous={
                "price": 1.0,
                "is_promo": float(record.is_promo),
                "is_stockout": float(record.is_stockout),
            },
        )
        for record in records
    )
    as_of = max(obs.known_at for obs in observations) + timedelta(days=30)
    series = Series(series_id="E2E-SKU", observations=observations)
    result = ForecastOrchestrator().run(
        ForecastRequest(as_of=as_of, horizons=(1, 2, 4, 8), series=(series,))
    )
    return result.as_dict()


def test_e2e_cleaning_restockout_interval_not_exact(sku_rows: list[RawRow]) -> None:
    """A3：真实缺货日还原为区间 + 估算标，原始 0 不当真值。"""
    indices = [index for index, row in enumerate(sku_rows) if row.is_stockout]
    if not indices:
        pytest.skip("该 SKU 无缺货日，无法复核还原区间")
    anchor = indices[0]
    window = sku_rows[max(0, anchor - 10) : anchor + 11]
    run = run_cleaning_dag(window, batch_id="e2e-m1-stockout")
    stockout_records = [record for record in run.records if record.is_stockout]
    assert stockout_records, "缺货日未被识别"
    for record in stockout_records:
        restoration = record.restoration
        assert restoration is not None
        # 真实 CSV 的 is_stockout 行未必把 sale_amount 记成 0；
        # 可证伪点是「还原后只给区间 + 估算标」，不是强求观测值为 0。
        assert restoration.interval_low > 0
        assert restoration.interval_low <= restoration.point_estimate <= restoration.interval_high
        assert restoration.evidence_grade in {"品类默认", "人工假设"}
        assert "情景假设" in restoration.evidence_note
        assert record.quality_flag == "估算"
        assert record.value > 0


def test_e2e_prediction_n_below_400_uses_reference_value(
    insufficient_detail: dict[str, object],
) -> None:
    """A4：n<400 统计区间 fail-closed，但 B 档给真实参考值 + 人工假设标 + 人话原因 + 升级条件。"""
    assert insufficient_detail["verdict"] == "证据不足"
    assert insufficient_detail["evidence_grade"] == "模拟"  # 数据真实性维度，保留不动
    points = insufficient_detail["points"]
    intervals = insufficient_detail["intervals"]
    assert isinstance(points, list) and points
    assert isinstance(intervals, list) and intervals
    sample_size = intervals[0]["sample_size"]
    for point in points:
        assert isinstance(point, dict)
        # 四要素：① point 真实非 null；② 人工假设标；③ 真实值人话原因；④ 升级条件。
        assert point["point"] is not None
        assert point["evidence_grade"] == EVIDENCE_HYPOTHESIS
        assert "周" in point["reason"] and "52 周" in point["reason"]
        assert f"n={sample_size}" in point["reason"] and "400" in point["reason"]
        assert "不作承诺" in point["reason"]
        assert point["upgrade_condition"] == REFERENCE_UPGRADE_CONDITION
        assert "52 周" in point["upgrade_condition"] and "400 样本" in point["upgrade_condition"]
    for interval in intervals:
        assert isinstance(interval, dict)
        assert interval["verdict"] == "证据不足"
        assert interval["coverage"] is None
        assert interval["p10"] is None
        assert interval["p50"] is None
        assert interval["p90"] is None


def test_e2e_forecast_detail_has_explanation_frozen_keys(
    insufficient_detail: dict[str, object],
) -> None:
    """A6：产物携带三冻结键 → detail 用同批次真实参数注入四层解释，不硬凑。"""
    for key in ("model_version", "snapshot_id", "frozen_at"):
        assert insufficient_detail.get(key), f"T03 产物应携带真实 {key}"
    assert insufficient_detail["model_version"] in {"naive-v1", "statsforecast-v1", "lightgbm-v1"}
    assert str(insufficient_detail["snapshot_id"]).startswith("snap-")
    assert insufficient_detail["frozen_at"] == insufficient_detail["as_of"]

    envelope: dict[str, object] = {
        "code": "OK",
        "data": dict(insufficient_detail),
        "message": "",
    }
    _inject_explanation(envelope)
    data = envelope["data"]
    assert isinstance(data, dict)
    bundle = data["explanation"]
    assert isinstance(bundle, dict)
    assert bundle["run_id"] == insufficient_detail["run_id"]
    for key in ("model_version", "snapshot_id", "frozen_at"):
        assert bundle[key] == insufficient_detail[key]
    layers = bundle["explanation"]["layers"]
    assert [layer["layer"] for layer in layers] == [1, 2, 3, 4]
    assert bundle["engine"] in {ENGINE_SHAP, ENGINE_LGB, ENGINE_PROXY, ENGINE_INSUFFICIENT}
    assert layers[3]["content"]["has_numeric"] is False
    serialized = json.dumps(bundle, ensure_ascii=False)
    for forbidden in ("net_profit", "净损益", "net_profit_ranking", "ROI"):
        assert forbidden not in serialized, f"解释区禁止出现 {forbidden}"


def test_e2e_explanation_binds_same_run_and_has_no_net_profit(
    insufficient_detail: dict[str, object],
) -> None:
    """A5：解释绑同一 forecast_run，四层齐全，无净损益排名。

    注：冻结参数由调用方事务时钟显式提供，仅用于验证服务契约；
    不代表 T03 forecast detail 已携带这些键（见上一条测试）。
    """
    service = ExplanationService()
    bundle = service.build(
        insufficient_detail,
        model_version="lightgbm-v1",
        snapshot_id="snap-e2e-m1",
        frozen_at=FROZEN_AT,
    )
    data = bundle.as_dict()
    assert data["run_id"] == insufficient_detail["run_id"]
    assert data["snapshot_id"] == "snap-e2e-m1"
    assert data["frozen_at"] == FROZEN_AT
    explanation = data["explanation"]
    assert isinstance(explanation, dict)
    assert len(explanation["layers"]) == 4
    layer4 = explanation["layers"][3]
    assert layer4["content"]["has_numeric"] is False
    serialized = json.dumps(data, ensure_ascii=False)
    for forbidden in ("net_profit", "净损益", "net_profit_ranking", "ROI"):
        assert forbidden not in serialized, f"解释区禁止出现 {forbidden}"
