"""SDD-T01-VERIFY-A6 / SDD-T01-VERIFY-A7：Pydantic 请求契约构造测试。

Pydantic ValidationError 是 FastAPI 422 的唯一来源；T05 的异常处理器将
violation_codes() 提取的权威错误码写入统一响应体。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest
from pydantic import ValidationError

from backend.app.core.contracts.requests import (
    EXTRA_FIELD_FORBIDDEN,
    LEAK_GUARD_VIOLATION,
    AsOfQueryRequest,
    violation_codes,
)

AS_OF = datetime(2026, 1, 1, tzinfo=timezone.utc)
VALID_BODY: dict[str, Any] = {"as_of": AS_OF, "horizons": [1, 4, 12]}

# A6：10 条携带额外字段（含 tenant_id、类别字段）的请求。
_EXTRA_FIELD_BODIES: tuple[dict[str, Any], ...] = tuple(
    {**VALID_BODY, field: value}
    for field, value in (
        ("tenant_id", "tenant-1"),
        ("derived_category", "promo"),
        ("event_category", "known_plan"),
        ("ingest_at", AS_OF),
        ("known_at", AS_OF),
        ("business_known_at", AS_OF),
        ("version_seq", 2),
        ("value_type", "observed"),
        ("as_of_default", "now"),
        ("unexpected_field", "x"),
    )
)

# A7：10 条缺 as_of 的请求（其余字段均合法，确保 422 只由缺 as_of 引起）。
_MISSING_AS_OF_BODIES: tuple[dict[str, Any], ...] = tuple(
    {"horizons": [horizon]} for horizon in range(1, 11)
)


@pytest.mark.contract
@pytest.mark.parametrize("body", _EXTRA_FIELD_BODIES)
def test_SDD_T01_VERIFY_A6_extra_field_rejected(body: dict[str, Any]) -> None:
    """A6：额外字段 10/10 拒绝，零条构造出请求模型（即零条进入服务层）。"""
    with pytest.raises(ValidationError) as exc_info:
        AsOfQueryRequest.model_validate(body)
    assert EXTRA_FIELD_FORBIDDEN in violation_codes(exc_info.value)


@pytest.mark.contract
@pytest.mark.parametrize("body", _MISSING_AS_OF_BODIES)
def test_SDD_T01_VERIFY_A7_missing_as_of_rejected(body: dict[str, Any]) -> None:
    """A7：缺 as_of 10/10 拒绝，错误码固定 LEAK_GUARD_VIOLATION，无默认回填。"""
    with pytest.raises(ValidationError) as exc_info:
        AsOfQueryRequest.model_validate(body)
    assert LEAK_GUARD_VIOLATION in violation_codes(exc_info.value)
    assert "as_of" in str(exc_info.value)


@pytest.mark.contract
def test_SDD_T01_VERIFY_A7_as_of_has_no_default() -> None:
    """合法请求 through：as_of 与 horizons 均无隐式默认值。"""
    model = AsOfQueryRequest.model_validate(VALID_BODY)
    assert model.as_of == AS_OF
    assert model.horizons == [1, 4, 12]


@pytest.mark.contract
def test_SDD_T01_VERIFY_A7_naive_as_of_rejected() -> None:
    """as_of 为 naive datetime 时拒绝，错误码仍为 LEAK_GUARD_VIOLATION。"""
    with pytest.raises(ValidationError) as exc_info:
        AsOfQueryRequest.model_validate(
            {"as_of": datetime(2026, 1, 1), "horizons": [1]},
        )
    assert LEAK_GUARD_VIOLATION in violation_codes(exc_info.value)


@pytest.mark.contract
def test_SDD_T01_VERIFY_A6_empty_horizons_rejected() -> None:
    """horizons 非空：空列表拒绝。"""
    with pytest.raises(ValidationError):
        AsOfQueryRequest.model_validate({"as_of": AS_OF, "horizons": []})
