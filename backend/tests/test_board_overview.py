"""老板总览 T1 验收（增量方案 §五 T1 五条验收点 / §六判据 1、3、6）。

真跑命令：python -m pytest backend/tests/test_board_overview.py -v
测试用可控的编排器替身固定点、区间与档位标记；真实链路的取证由起服务调接口完成。
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

from backend.app.api.v1.board import get_service, router
from backend.app.core.contracts.requests import LEAK_GUARD_VIOLATION
from backend.app.core.routing.combination import ReconciliationReport
from backend.app.main import request_validation_exception_handler
from backend.app.plugins.models.base import EVIDENCE_HYPOTHESIS, Observation, Series
from backend.app.services.board.overview_service import (
    BAND_NOTE,
    BoardOverviewService,
    OverviewCache,
)
from backend.app.services.forecast_orchestrator import ForecastRequest, ForecastResult

UTC = timezone.utc
AS_OF = datetime(2025, 8, 1, tzinfo=UTC)
HORIZONS = (1, 2, 4, 8)
TENANT = "tenant-board-test"
SKUS = ("A1", "A2", "B1", "C1", "MISSING")
FORBIDDEN_AMOUNT_KEYS = {
    "amount", "sale_amount", "revenue", "profit", "net_profit", "roi", "cost",
    "unit_cost", "gross_margin", "price", "list_price", "actual_price", "money",
    "金额", "净损益", "净利润", "收益", "省钱", "毛利",
}


def series(sku: str) -> Series:
    return Series(
        series_id=sku,
        observations=(
            Observation(
                occurred_at=datetime(2025, 7, 20, tzinfo=UTC),
                value=1.0,
                known_at=datetime(2025, 7, 21, tzinfo=UTC),
            ),
        ),
        level="base",
    )


class StubCatalog:
    def __init__(self, skus: tuple[str, ...] = SKUS) -> None:
        self._skus = skus

    def sku_ids(self, as_of: datetime) -> tuple[str, ...]:
        del as_of
        return self._skus

    def get_series(self, sku_id: str, as_of: datetime) -> Series | None:
        del as_of
        return None if sku_id == "MISSING" else series(sku_id)


class StubRunner:
    """按 (series_id, horizon) 返回固定点；记录调用次数以验证缓存命中。"""

    def __init__(self) -> None:
        self.calls = 0
        self.requests: list[ForecastRequest] = []

    def run(self, request: ForecastRequest) -> ForecastResult:
        self.calls += 1
        self.requests.append(request)
        points: list[dict[str, object]] = []
        intervals: list[dict[str, object]] = []
        references: list[dict[str, object]] = []
        specs: dict[str, tuple[float | None, float | None, float | None, bool]] = {
            # sku: (point, low, high, 是否 B 档参考值)
            "A1": (10.0, 8.0, 12.0, False),
            "A2": (20.0, 16.0, 24.0, False),
            "B1": (5.0, 4.0, 6.0, True),
            "C1": (None, None, None, False),
        }
        batch_skus = tuple(item.series_id for item in request.series)
        for sku in batch_skus:
            point, low, high, reference = specs[sku]
            for horizon in request.horizons:
                row: dict[str, object] = {
                    "series_id": sku,
                    "horizon": horizon,
                    "point": point,
                    "p50": point if not reference else None,
                    "p10": low if not reference else None,
                    "p90": high if not reference else None,
                }
                if reference:
                    row["evidence_grade"] = EVIDENCE_HYPOTHESIS
                points.append(row)
                intervals.append(
                    {
                        "series_id": sku,
                        "horizon": horizon,
                        "p10": low,
                        "p90": high,
                    }
                )
                if reference:
                    references.append(
                        {
                            "series_id": sku,
                            "horizon": horizon,
                            "reference_range": [low, high],
                        }
                    )
        return ForecastResult(
            run_id="stub-run",
            as_of=request.as_of,
            horizons=request.horizons,
            profiles=(),
            clusters=(),
            routes=(),
            points=tuple(points),
            intervals=tuple(intervals),
            reconciliation=ReconciliationReport(0.0, 0.0, 0.0, 0.0, "none", "通过"),
            backtests={},
            shap_inputs=(),
            degradation_events=(),
            verdict="通过",
            model_version="stub-v1",
            snapshot_id="stub-snap",
            frozen_at=request.as_of.isoformat(),
            references=tuple(references),
            visible_observations=tuple(
                {"series_id": sku, "occurred_at": "2025-07-20T00:00:00+00:00", "value": value}
                for sku, value in (("A1", 3.0), ("A2", 7.0))
                if sku in batch_skus
            ),
        )


class StubInventory:
    def __init__(self) -> None:
        self._levels = {"A1": 2.0, "A2": 100.0, "B1": 5.0, "C1": 1.0}

    def on_hand(self, sku_id: str, as_of: datetime) -> float | None:
        del as_of
        return self._levels.get(sku_id)


def make_service() -> tuple[BoardOverviewService, StubRunner]:
    runner = StubRunner()
    service = BoardOverviewService(
        catalog=StubCatalog(),
        runner=runner,
        inventory=StubInventory(),
        cache=OverviewCache(),
        horizons=HORIZONS,
    )
    return service, runner


def build(service: BoardOverviewService) -> dict[str, object]:
    data = service.build_overview(tenant_id=TENANT, as_of=AS_OF)
    assert data is not None
    return data


def sku_value(data: dict[str, object], sku: str, horizon: int = 1) -> float | None:
    details = data["sku_details"]
    assert isinstance(details, list)
    for row in details:
        assert isinstance(row, dict)
        if row["sku_id"] == sku:
            horizons = row["horizons"]
            assert isinstance(horizons, list)
            for item in horizons:
                assert isinstance(item, dict)
                if item["horizon"] == horizon:
                    value = item["value"]
                    return None if value is None else float(value)  # type: ignore[arg-type]
    raise AssertionError(f"找不到 SKU {sku}")


def test_total_equals_sum_of_sku_p50() -> None:
    """验收点 1：总量=ΣA档p50+B档参考值；C档不贡献数字。"""
    service, _ = make_service()
    data = build(service)
    total = data["total"]
    assert isinstance(total, dict)
    assert total["value"] == pytest.approx(35.0)  # A1 10 + A2 20 + B1 5
    assert total["value"] == pytest.approx(
        sum(
            value
            for value in (
                sku_value(data, "A1"),
                sku_value(data, "A2"),
                sku_value(data, "B1"),
                sku_value(data, "C1"),
            )
            if value is not None
        )
    )
    assert sku_value(data, "C1") is None
    meta = data["meta"]
    assert isinstance(meta, dict)
    assert meta["reference_count"] == 1


def test_meta_matches_sku_details() -> None:
    """验收点 2：meta 的四项统计与 sku_details 逐条一致。"""
    service, _ = make_service()
    data = build(service)
    meta = data["meta"]
    assert isinstance(meta, dict)
    details = data["sku_details"]
    assert isinstance(details, list)
    grades = [row["grade"] for row in details if isinstance(row, dict)]
    assert meta["sku_count"] == len(details) == 5
    assert meta["grade_counts"] == {"A": 2, "B": 1, "C": 2}
    covered = sum(1 for row in details if isinstance(row, dict) and row["grade"] != "C")
    assert meta["coverage"] == pytest.approx(covered / len(details))
    assert meta["reference_count"] == grades.count("B")


def test_risks_cover_three_types() -> None:
    """验收点 3：断货 / 积压 / 证据不足三类齐全，每条含 sku_id 与原因。"""
    service, _ = make_service()
    data = build(service)
    risks = data["risks"]
    assert isinstance(risks, list)
    reasons = {str(row["reason"]) for row in risks if isinstance(row, dict)}
    assert any("断货" in reason for reason in reasons)
    assert any("积压" in reason for reason in reasons)
    assert any("证据不足" in reason for reason in reasons)
    assert any(
        row["sku_id"] == "C1" and "证据不足" in str(row["reason"])
        for row in risks
        if isinstance(row, dict)
    )
    for row in risks:
        assert isinstance(row, dict)
        assert set(("sku_id", "reason", "severity", "link")) <= set(row)
        assert str(row["sku_id"])
        assert str(row["reason"])
        assert str(row["link"]).startswith("/forecast?sku=")


def test_band_is_synthesized_not_summed() -> None:
    """验收点 4：区间由回测波动方和根合成，明确标注非各商品区间直接相加。"""
    service, _ = make_service()
    data = build(service)
    total = data["total"]
    assert isinstance(total, dict)
    assert BAND_NOTE in str(total["band_note"])
    band = total["band"]
    assert isinstance(band, list) and len(band) == 2
    # A1 半宽 2、A2 半宽 4、B1 半宽 1；方和根 = sqrt(21) ≈ 4.5826。
    half = math.sqrt(2.0**2 + 4.0**2 + 1.0**2)
    assert (total["value"] - band[0]) == pytest.approx(half)
    assert (band[1] - total["value"]) == pytest.approx(half)
    # ΣP10 / ΣP90 直接相加会得到 [28, 42]，与本区间不同。
    assert band != [28.0, 42.0]
    trend = data["trend"]
    assert isinstance(trend, dict)
    forecast = trend["forecast"]
    assert isinstance(forecast, list)
    assert all(row["low"] <= row["mid"] <= row["high"] for row in forecast if isinstance(row, dict))


def test_no_amount_cache_hit_and_partial_evidence() -> None:
    """验收点 5：无金额字段；缓存命中不重复计算；单 SKU 缺证据不中断整批。"""
    service, runner = make_service()
    data = build(service)
    calls_after_first = runner.calls
    assert calls_after_first > 0
    assert build(service) is data  # 同键命中返回同一结果
    assert runner.calls == calls_after_first  # 命中后不重复编排
    # 缺 series 的 MISSING 与无点的 C1 均未中断整批，总量仍出数。
    assert data["total"]["value"] == pytest.approx(35.0)  # type: ignore[index]

    def scan(value: Any) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                assert str(key).lower() not in FORBIDDEN_AMOUNT_KEYS
                scan(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                scan(item)

    scan(data)


def make_client(service: BoardOverviewService) -> TestClient:
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, request_validation_exception_handler)
    app.include_router(router)
    app.dependency_overrides[get_service] = lambda: service
    return TestClient(app)


def test_api_envelope_and_empty_state() -> None:
    """接口：统一信封、as_of 强校验、缺证据空态。"""
    service, _ = make_service()
    client = make_client(service)
    response = client.get(
        "/v1/board/overview",
        params={"as_of": "2025-08-01T00:00:00+00:00"},
        headers={"X-Tenant-Id": TENANT},
    )
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"code", "data", "message"}
    assert body["code"] == "OK"
    assert body["data"]["total"]["value"] == pytest.approx(35.0)

    naive = client.get(
        "/v1/board/overview",
        params={"as_of": "2025-08-01T00:00:00"},
        headers={"X-Tenant-Id": TENANT},
    )
    assert naive.status_code == 422
    assert naive.json()["code"] == LEAK_GUARD_VIOLATION

    empty_client = make_client(
        BoardOverviewService(
            catalog=StubCatalog(()),
            runner=StubRunner(),
            inventory=StubInventory(),
            horizons=HORIZONS,
        )
    )
    empty = empty_client.get(
        "/v1/board/overview",
        params={"as_of": "2025-08-01T00:00:00+00:00"},
        headers={"X-Tenant-Id": TENANT},
    )
    assert empty.status_code == 200
    assert empty.json()["code"] == "NO_FORECAST_RESULT"
