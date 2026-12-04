"""F-T04 验收：价值看板 Before-After（实施方案 §F-T04 / 施工图纸-终版.md §16.2.6 / §16.5）。

真跑：
    python -m pytest backend/tests/acceptance/test_value_proof.py -v -s

覆盖：真实计算数字、成对缺一不渲染不造差值、三口径缺栏不渲染、F24 金额门禁、
演示水印、as_of 强校验、幂等、API 真响应。
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timezone
from typing import cast

import pytest
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.app.core.contracts.requests import LEAK_GUARD_VIOLATION, violation_codes
from backend.app.services.value_proof.api import router
from backend.app.services.value_proof.calculator import make_pair
from backend.app.services.value_proof.service import (
    VALUE_PAIR_INCOMPLETE,
    CsvDemoRepository,
    VisibleData,
    get_value_metrics,
)

UTC = timezone.utc
AS_OF = datetime(2025, 7, 13, tzinfo=UTC)
TENANT = "tenant-e2e-demo"
SCOPE = "LOC-274"
BANNED_TOKENS = ("净损益", "ROI", "净利", "利润", "金额", "资金", "省钱", "¥")


class SnapshotRepository:
    """固定快照仓库：用于构造缺字段 / 缺口径的负向构造。"""

    def __init__(self, snapshot: VisibleData) -> None:
        self._snapshot = snapshot

    def get_visible_data(self, *, scope: str, as_of: datetime) -> VisibleData:
        del scope, as_of
        return self._snapshot


def demo_snapshot() -> VisibleData:
    return CsvDemoRepository().get_visible_data(scope=SCOPE, as_of=AS_OF)


def client() -> TestClient:
    app = FastAPI()

    @app.exception_handler(RequestValidationError)
    async def handler(request: Request, exc: RequestValidationError) -> JSONResponse:  # noqa: ARG001
        codes = violation_codes(cast(ValidationError, exc))
        return JSONResponse(
            status_code=422,
            content={
                "code": codes[0] if codes else "VALIDATION_ERROR",
                "data": None,
                "message": "校验失败",
            },
        )

    app.include_router(router)
    return TestClient(app)


# ── 算法层：成对缺一不渲染 ────────────────────────────────────────────────


def test_pair_incomplete_never_invents_delta() -> None:
    """Before/After 缺一：两列皆空、delta 空、verdict=证据不足。"""
    for before, after in ((None, 12.0), (16.0, None), (None, None)):
        pair = make_pair("库存周转天数", before, after)
        assert pair.before_value is None
        assert pair.after_value is None
        assert pair.delta_value is None
        assert pair.change_pct is None
        assert pair.verdict == "证据不足"
    complete = make_pair("现货满足率", 80.0, 85.0)
    assert complete.before_value == 80.0
    assert complete.after_value == 85.0
    assert complete.delta_value == pytest.approx(5.0)
    assert complete.change_pct == pytest.approx(6.25)
    assert complete.verdict == "通过"


def test_zero_before_has_no_fabricated_percentage() -> None:
    """Before=0 时相对变化不可定义，不给百分比，也不造数。"""
    pair = make_pair("缺货率", 0.0, 0.0)
    assert pair.verdict == "通过"
    assert pair.delta_value == 0.0
    assert pair.change_pct is None


# ── 服务层：真数字 / 缺字段 / 缺口径 ──────────────────────────────────────


def test_real_numbers_come_from_calculation() -> None:
    """真跑：从 40 列扩展版 CSV 取数，三组指标都是真实计算且 Before != After。"""
    result = get_value_metrics(CsvDemoRepository(), tenant_id=TENANT, as_of=AS_OF, scope=SCOPE)
    assert result["code"] == "OK"
    data = cast(dict[str, object], result["data"])
    assert data["simulation_flag"] is True
    assert data["evidence_grade"] == "人工假设"
    metrics = cast(list[dict[str, object]], data["metrics"])
    assert len(metrics) == 3
    rendered = {m["metric_type"]: m for m in metrics}
    assert set(rendered) == {"库存周转天数", "现货满足率", "缺货率"}
    turnover = rendered["库存周转天数"]
    fill = rendered["现货满足率"]
    stockout = rendered["缺货率"]
    for metric in rendered.values():
        assert metric["verdict"] == "通过"
        assert metric["before_value"] is not None
        assert metric["after_value"] is not None
        assert metric["delta_value"] is not None
        assert metric["actual_basis"] is not None
    print(
        "\n[F-T04 真实数字] 周转天数 Before/After:",
        turnover["before_value"], turnover["after_value"],
    )
    print("[F-T04 真实数字] 满足率 Before/After:", fill["before_value"], fill["after_value"])
    print(
        "[F-T04 真实数字] 缺货率 Before/After:",
        stockout["before_value"], stockout["after_value"],
    )
    # 满足率与缺货率必须同源互补（不造两套差值）。
    assert cast(float, fill["delta_value"]) == pytest.approx(-cast(float, stockout["delta_value"]))
    # 周转天数来自真实库存水位：约 1.76 箱 / 日均销量，而非写死的常量。
    assert 5.0 < cast(float, turnover["before_value"]) < 60.0


def test_missing_after_field_renders_nothing() -> None:
    """After 所需字段缺失（service_level_target）：三组指标全部不渲染、不造差值。"""
    snapshot = demo_snapshot()
    broken = replace(snapshot, records=tuple(
        replace(record, service_level_target=None) for record in snapshot.records
    ))
    result = get_value_metrics(SnapshotRepository(broken), tenant_id=TENANT, as_of=AS_OF)
    assert result["code"] == VALUE_PAIR_INCOMPLETE
    data = cast(dict[str, object], result["data"])
    assert data["verdict"] == "证据不足"
    for metric in cast(list[dict[str, object]], data["metrics"]):
        assert metric["verdict"] == "证据不足"
        assert metric["before_value"] is None
        assert metric["after_value"] is None
        assert metric["delta_value"] is None
        assert metric["change_pct"] is None
        assert metric["actual_basis"] is None


def test_missing_before_field_renders_nothing() -> None:
    """Before 字段缺失（stockout_days）：不得按 0 兜底，也不得只渲染周转天数。"""
    snapshot = demo_snapshot()
    broken = replace(snapshot, records=tuple(
        replace(record, stockout_days=None) for record in snapshot.records
    ))
    result = get_value_metrics(SnapshotRepository(broken), tenant_id=TENANT, as_of=AS_OF)
    assert result["code"] == VALUE_PAIR_INCOMPLETE
    for metric in cast(list[dict[str, object]], cast(dict[str, object], result["data"])["metrics"]):
        assert metric["before_value"] is None and metric["after_value"] is None


def test_missing_third_caliber_renders_nothing() -> None:
    """三口径缺一栏（无纯净日）：整指标不渲染，不单报全量口径。"""
    snapshot = demo_snapshot()
    no_strict = replace(snapshot, records=tuple(
        replace(record, is_stockout=1) for record in snapshot.records
    ))
    result = get_value_metrics(SnapshotRepository(no_strict), tenant_id=TENANT, as_of=AS_OF)
    assert result["code"] == VALUE_PAIR_INCOMPLETE
    for metric in cast(list[dict[str, object]], cast(dict[str, object], result["data"])["metrics"]):
        assert metric["verdict"] == "证据不足" and metric["actual_basis"] is None


def test_same_as_of_is_deterministic() -> None:
    """同 as_of 两次计算得到同一组数字（无随机、无隐藏状态）。"""
    repo = CsvDemoRepository()
    first = get_value_metrics(repo, tenant_id=TENANT, as_of=AS_OF)
    second = get_value_metrics(repo, tenant_id=TENANT, as_of=AS_OF)
    assert first == second


# ── F24 门禁 / 水印 ───────────────────────────────────────────────────────


def test_f24_gate_no_money_in_response() -> None:
    """门禁：响应体不出现净损益类字样与金额字段，只给指标百分比变化。"""
    result = get_value_metrics(CsvDemoRepository(), tenant_id=TENANT, as_of=AS_OF)
    payload = json.dumps(result, ensure_ascii=False)
    for token in BANNED_TOKENS:
        assert token not in payload, f"响应体出现门禁禁用字样：{token}"
    for key in ("money", "amount", "profit", "roi", "net_profit", "ranking"):
        assert key not in payload.lower()
    data = cast(dict[str, object], result["data"])
    assert "演示数据" in cast(str, data["disclaimer"])


# ── API 层 ────────────────────────────────────────────────────────────────


def test_api_returns_real_metrics_and_watermark() -> None:
    """真起 TestClient 调 /v1/value/metrics，拿到的就是服务层算出的数字。"""
    response = client().get(
        "/v1/value/metrics",
        params={"as_of": AS_OF.isoformat()},
        headers={"X-Tenant-Id": TENANT},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["code"] == "OK"
    data = body["data"]
    assert data["simulation_flag"] is True
    assert data["evidence_grade"] == "人工假设"
    assert len(data["metrics"]) == 3
    assert all(metric["verdict"] == "通过" for metric in data["metrics"])
    print("\n[F-T04 API 真数字]", json.dumps({
        metric["metric_type"]: [metric["before_value"], metric["after_value"]]
        for metric in data["metrics"]
    }, ensure_ascii=False))


def test_api_requires_aware_as_of_and_tenant_header() -> None:
    """as_of 缺失 / naive 一律 422 + 权威码；tenant_id 只从 Header 注入。"""
    test_client = client()
    missing = test_client.get("/v1/value/metrics", headers={"X-Tenant-Id": TENANT})
    assert missing.status_code == 422
    assert missing.json()["code"] == LEAK_GUARD_VIOLATION
    naive = test_client.get(
        "/v1/value/metrics",
        params={"as_of": "2025-07-13T00:00:00"},
        headers={"X-Tenant-Id": TENANT},
    )
    assert naive.status_code == 422
    no_header = test_client.get("/v1/value/metrics", params={"as_of": AS_OF.isoformat()})
    assert no_header.status_code == 422


def test_api_gate_and_watermark_in_real_response() -> None:
    """真实 HTTP 响应同样过门禁：无金额字样、带演示水印。"""
    body = client().get(
        "/v1/value/metrics",
        params={"as_of": AS_OF.isoformat()},
        headers={"X-Tenant-Id": TENANT},
    ).json()
    payload = json.dumps(body, ensure_ascii=False)
    for token in BANNED_TOKENS:
        assert token not in payload
    assert "演示数据" in body["data"]["disclaimer"]
