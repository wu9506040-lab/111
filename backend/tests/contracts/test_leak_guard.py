"""T05 契约 #1：时间穿越（销量 / 因子 / 事件 / 实际值）20 条注入 100% 拦下。

权威源：技术架构方案 §11.1 #1、§11.2 W1；SDD规格-T05 A2。
与 T01/T03 已有测试的分工：已有测试覆盖「缺 as_of / naive datetime / 单条未来观测」；
本文件专补「任意历史原点重捞输入，四条路径各 5 条晚到数据，混入即不通过」的全路径。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from backend.app.core.explanation.event_attribution import build_event_cards
from backend.app.core.temporal.knowledge_time import is_knowledge_visible
from backend.app.plugins.models.base import Observation, Series, visible_observations
from backend.app.services.forecast_orchestrator import _assert_no_future_leak

UTC = timezone.utc
ORIGIN = datetime(2023, 7, 1, tzinfo=UTC)
LATE_DAYS = (1, 2, 3, 4, 5)
PATHS = ("sales", "feature", "event", "actual")


def _visible_base() -> Observation:
    """一条在原点前已可知的基准观测。"""
    return Observation(
        occurred_at=ORIGIN - timedelta(days=40),
        value=5.0,
        known_at=ORIGIN - timedelta(days=1),
        exogenous={},
    )


def _late_observation(late_days: int, path: str) -> Observation:
    """一条 knowledge_time 晚于原点的注入观测。"""
    return Observation(
        occurred_at=ORIGIN - timedelta(days=30),
        value=10.0,
        known_at=ORIGIN + timedelta(days=late_days),
        business_known_at=(
            ORIGIN + timedelta(days=late_days) if path == "actual" else None
        ),
        exogenous={"price": 9.0, "is_promo": 1.0} if path == "feature" else {},
    )


def _blocked(late_days: int, path: str) -> bool:
    """单条注入是否被四路径的可见性判定拦下。"""
    if path == "event":
        event = {
            "event_type": "促销",
            "occurred_at": (ORIGIN - timedelta(days=2)).isoformat().replace("+00:00", "Z"),
            "known_at": (ORIGIN + timedelta(days=late_days)).isoformat().replace("+00:00", "Z"),
            "narrative": "未来才获知的事件注入",
        }
        return build_event_cards((event,), ORIGIN) == ()

    late = _late_observation(late_days, path)
    series = Series(series_id=f"LATE-{path}", observations=(_visible_base(), late))
    visible = visible_observations(series, ORIGIN)
    if any(obs is late for obs in visible):
        return False
    if is_knowledge_visible(
        business_known_at=late.business_known_at,
        known_at=late.known_at,
        as_of=ORIGIN,
    ):
        return False
    try:
        _assert_no_future_leak(series, ORIGIN, (late,))
    except ValueError:
        return True
    return False


@pytest.mark.parametrize("late_days", LATE_DAYS)
def test_sales_late_known_never_enters_origin(late_days: int) -> None:
    """销量路径：晚于原点的销量行不进入可见集（5/5）。"""
    assert _blocked(late_days, "sales") is True


@pytest.mark.parametrize("late_days", LATE_DAYS)
def test_feature_late_known_never_enters_origin(late_days: int) -> None:
    """因子路径：晚于原点的外生因子行不进入可见集（5/5）。"""
    late = _late_observation(late_days, "feature")
    assert late.exogenous
    assert _blocked(late_days, "feature") is True


@pytest.mark.parametrize("late_days", LATE_DAYS)
def test_event_late_known_never_enters_origin(late_days: int) -> None:
    """事件路径：晚于原点的事件被事件卡构造丢弃（5/5）。"""
    assert _blocked(late_days, "event") is True


@pytest.mark.parametrize("late_days", LATE_DAYS)
def test_actual_late_approval_never_enters_origin(late_days: int) -> None:
    """实际值路径：晚审批的 business_known_at 覆盖早 known_at 仍不可见（5/5）。"""
    late = _late_observation(late_days, "actual")
    assert late.business_known_at is not None and late.business_known_at > ORIGIN
    assert _blocked(late_days, "actual") is True


def test_all_twenty_injections_blocked() -> None:
    """契约 #1 汇总：20 条注入 100% 拦下，混入即不通过。"""
    results = [(path, days, _blocked(days, path)) for path in PATHS for days in LATE_DAYS]
    assert len(results) == 20
    leaked = [item for item in results if item[2] is False]
    assert leaked == [], f"时间穿越泄漏：{leaked}"
