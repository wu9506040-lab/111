"""SDD-T01-VERIFY-A4 / S-T01-T05：API 入口验收测试。

A4：连续 10 次健康检查三字段齐全且 code=OK；
异常处理器：缺 as_of → 422 + LEAK_GUARD_VIOLATION；额外字段 → 422 + extra_forbidden。

探针路由只在测试进程注册：T01 不写业务接口（不写 SQL / 不做业务判断 / 不直接调模型），
借它把 Pydantic 校验错误送入 main.py 的真实异常处理器完成 HTTP 层取证。
"""

from __future__ import annotations

from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from backend.app.core.contracts.requests import (
    EXTRA_FIELD_FORBIDDEN,
    LEAK_GUARD_VIOLATION,
    AsOfQueryRequest,
)
from backend.app.main import app

REQUIRED_FIELDS = {"code", "data", "message"}


@app.post("/_contract_probe", include_in_schema=False)
def _contract_probe(payload: AsOfQueryRequest) -> dict[str, Any]:
    """测试期探针：仅回显契约字段，不做任何业务判断。"""
    return {"code": "OK", "data": {"horizons": payload.horizons}, "message": ""}


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


def _assert_three_fields(body: Any) -> None:
    assert isinstance(body, dict), f"响应体非 JSON 对象: {body}"
    assert set(body) == REQUIRED_FIELDS, f"响应三字段不齐: {body}"


@pytest.mark.contract
def test_SDD_T01_VERIFY_A4_health_10x(client: TestClient) -> None:
    """A4：连续 10 次 /health，每次三字段齐全且 code=OK。"""
    for attempt in range(1, 11):
        response = client.get("/health")
        assert response.status_code == 200, f"第 {attempt} 次状态码异常: {response.status_code}"
        body = response.json()
        _assert_three_fields(body)
        assert body["code"] == "OK", f"第 {attempt} 次 code 异常: {body}"
        assert body["data"] == {"status": "ok"}, f"第 {attempt} 次 data 异常: {body}"
        assert body["message"] == "", f"第 {attempt} 次 message 异常: {body}"


@pytest.mark.contract
def test_SDD_T01_VERIFY_A4_health_ignores_body_and_tenant(client: TestClient) -> None:
    """A4 边界：/health 不读请求体、不接 tenant_id、不引鉴权。"""
    response = client.request(
        "GET",
        "/health",
        params={"tenant_id": "tenant-1"},
        json={"as_of": "1900-01-01T00:00:00Z", "unexpected": "ignored"},
    )
    assert response.status_code == 200
    assert response.json() == {"code": "OK", "data": {"status": "ok"}, "message": ""}


@pytest.mark.contract
def test_SDD_T01_VERIFY_A4_missing_as_of_422(client: TestClient) -> None:
    """缺 as_of → 422 + 权威码 LEAK_GUARD_VIOLATION（T03→T05 衔接点）。"""
    response = client.post("/_contract_probe", json={"horizons": [1]})
    assert response.status_code == 422
    body = response.json()
    _assert_three_fields(body)
    assert body["code"] == LEAK_GUARD_VIOLATION


@pytest.mark.contract
def test_SDD_T01_VERIFY_A4_extra_tenant_id_422(client: TestClient) -> None:
    """tenant_id 请求体传值 → 422 + extra_forbidden（仅允许 DI 提供）。"""
    response = client.post(
        "/_contract_probe",
        json={
            "as_of": "2026-01-01T00:00:00Z",
            "horizons": [1],
            "tenant_id": "tenant-1",
        },
    )
    assert response.status_code == 422
    body = response.json()
    _assert_three_fields(body)
    assert body["code"] == EXTRA_FIELD_FORBIDDEN


@pytest.mark.contract
def test_SDD_T01_VERIFY_A4_extra_category_field_422(client: TestClient) -> None:
    """类别字段额外传值 → 422 + extra_forbidden（优先级选取，不被 datetime_type 掩盖）。"""
    response = client.post(
        "/_contract_probe",
        json={
            "as_of": "2026-01-01T00:00:00Z",
            "horizons": [1],
            "derived_category": "promo",
        },
    )
    assert response.status_code == 422
    body = response.json()
    _assert_three_fields(body)
    assert body["code"] == EXTRA_FIELD_FORBIDDEN
