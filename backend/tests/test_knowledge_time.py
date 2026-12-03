"""SDD-T01-VERIFY-A8 / SDD-T01-VERIFY-A9：双时间纯函数构造测试。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from backend.app.core.temporal.knowledge_time import (
    is_knowledge_visible,
    knowledge_time,
    require_aware,
)

UTC = timezone.utc
BASE = datetime(2026, 1, 1, tzinfo=UTC)


def _dt(days: int) -> datetime:
    return BASE + timedelta(days=days)


# A8：20 组输入，business_known_at 空 / 非空各 10 组；known_at 有值 / 空均覆盖。
_CASES: tuple[tuple[datetime | None, datetime | None, datetime | None], ...] = (
    # business_known_at 有值（10 组）
    (_dt(1), _dt(5), _dt(1)),
    (_dt(2), _dt(5), _dt(2)),
    (_dt(3), _dt(5), _dt(3)),
    (_dt(4), _dt(5), _dt(4)),
    (_dt(5), _dt(5), _dt(5)),
    (_dt(1), None, _dt(1)),
    (_dt(2), None, _dt(2)),
    (_dt(3), None, _dt(3)),
    (_dt(4), None, _dt(4)),
    (_dt(5), _dt(1), _dt(5)),
    # business_known_at 为空（10 组）
    (None, _dt(6), _dt(6)),
    (None, _dt(7), _dt(7)),
    (None, _dt(8), _dt(8)),
    (None, _dt(9), _dt(9)),
    (None, _dt(10), _dt(10)),
    (None, _dt(11), _dt(11)),
    (None, _dt(12), _dt(12)),
    (None, _dt(13), _dt(13)),
    (None, _dt(14), _dt(14)),
    (None, None, None),
)


@pytest.mark.hardening
@pytest.mark.parametrize(("business_known_at", "known_at", "expected"), _CASES)
def test_SDD_T01_VERIFY_A8_coalesce_correct_and_idempotent(
    business_known_at: datetime | None,
    known_at: datetime | None,
    expected: datetime | None,
) -> None:
    """A8：每组调用两次，输出 = COALESCE，且两次结果一致（幂等）。"""
    first = knowledge_time(business_known_at, known_at)
    second = knowledge_time(business_known_at, known_at)
    assert first == expected
    assert first == second


@pytest.mark.hardening
def test_SDD_T01_VERIFY_A8_pure_idempotent_20_calls() -> None:
    """契约测试 #8：同一组输入重复调用 20 次，结果完全一致。"""
    results = [knowledge_time(_dt(1), _dt(5)) for _ in range(20)]
    assert len(set(results)) == 1
    assert results[0] == _dt(1)


@pytest.mark.hardening
def test_SDD_T01_VERIFY_A8_timezone_aware_equality() -> None:
    """不同时区的 aware datetime 按 UTC 绝对时刻比较，与 timestamptz 一致。"""
    plus_eight = timezone(timedelta(hours=8))
    local = datetime(2026, 1, 2, 0, 0, tzinfo=plus_eight)
    utc = datetime(2026, 1, 1, 16, 0, tzinfo=UTC)
    assert local == utc
    assert knowledge_time(None, local) == utc
    assert not is_knowledge_visible(
        business_known_at=None,
        known_at=local,
        as_of=datetime(2026, 1, 1, 15, 59, tzinfo=UTC),
    )
    assert is_knowledge_visible(
        business_known_at=None,
        known_at=local,
        as_of=datetime(2026, 1, 1, 16, 0, tzinfo=UTC),
    )


@pytest.mark.hardening
@pytest.mark.parametrize("days", range(1, 21))
def test_SDD_T01_VERIFY_A9_asof_cutoff(days: int) -> None:
    """A9：20 条“发生早、入库晚”行，as_of < known_at 不可见，>= 可见。"""
    known_at = _dt(days)
    assert not is_knowledge_visible(
        business_known_at=None,
        known_at=known_at,
        as_of=BASE,
    )
    assert is_knowledge_visible(
        business_known_at=None,
        known_at=known_at,
        as_of=known_at,
    )
    assert is_knowledge_visible(
        business_known_at=None,
        known_at=known_at,
        as_of=known_at + timedelta(seconds=1),
    )


@pytest.mark.hardening
def test_SDD_T01_VERIFY_A9_approved_business_known_visible() -> None:
    """经审批的 business_known_at 提前生效，未到 known_at 也可见。"""
    assert is_knowledge_visible(
        business_known_at=_dt(1),
        known_at=_dt(10),
        as_of=_dt(2),
    )
    assert not is_knowledge_visible(
        business_known_at=_dt(1),
        known_at=_dt(10),
        as_of=BASE,
    )


@pytest.mark.hardening
@pytest.mark.parametrize("field", ["business_known_at", "known_at", "as_of"])
def test_SDD_T01_VERIFY_A9_naive_rejected(field: str) -> None:
    """naive datetime 输入一律拒绝（含 as_of 与两个知识时间字段）。"""
    naive = datetime(2026, 1, 1)
    with pytest.raises(ValueError, match="aware datetime"):
        if field == "as_of":
            is_knowledge_visible(business_known_at=None, known_at=_dt(1), as_of=naive)
        elif field == "known_at":
            knowledge_time(None, naive)
        else:
            knowledge_time(naive, _dt(1))


@pytest.mark.hardening
def test_SDD_T01_VERIFY_A9_require_aware_returns_same_object() -> None:
    """require_aware 对 aware 输入原样返回（纯函数、无副作用）。"""
    value = _dt(1)
    assert require_aware(value) is value
