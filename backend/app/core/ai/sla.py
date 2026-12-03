"""SDD-M2-AI-SPEC-§10.10：审核 SLA 四档、工作小时计时、建议箱排序（纯函数）。

权威源：施工图纸 §10.10.1 优先级/SLA、§10.10.2 排序键、§10.10.3 超时提醒。
验收 #13（排序 100% 正确）与 SLA 四档在子闸3 验收。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from enum import Enum
from typing import Final

from backend.app.core.ai.four_scenarios import Scenario


class Urgency(str, Enum):
    P0 = "P0"
    P1 = "P1"
    P2 = "P2"
    P3 = "P3"


class AlertLevel(str, Enum):
    NONE = "NONE"
    YELLOW = "YELLOW"
    REMIND = "REMIND"
    OVERDUE = "OVERDUE"
    ESCALATE = "ESCALATE"


# §10.10.1 场景 → 紧急度；SLA 按工作小时计。
URGENCY_BY_SCENARIO: Final[dict[Scenario, Urgency]] = {
    Scenario.EVENT_EXTRACT: Urgency.P0,
    Scenario.DIAGNOSIS_CANDIDATE: Urgency.P1,
    Scenario.ATTRIBUTION_DRAFT: Urgency.P2,
    Scenario.FACTOR_CANDIDATE: Urgency.P3,
}

SLA_WORK_HOURS: Final[dict[Urgency, float]] = {
    Urgency.P0: 4.0,  # 4 工作小时
    Urgency.P1: 8.0,  # 8 工作小时
    Urgency.P2: 8.0,  # 1 工作日
    Urgency.P3: 16.0,  # 2 工作日
}

URGENCY_RANK: Final[dict[Urgency, int]] = {
    Urgency.P0: 0,
    Urgency.P1: 1,
    Urgency.P2: 2,
    Urgency.P3: 3,
}


@dataclass(frozen=True)
class BusinessCalendar:
    """租户配置的工作小时；非工作时间不计入 SLA（§10.10.3）。"""

    work_start: time = time(9, 0)
    work_end: time = time(18, 0)
    work_weekdays: frozenset[int] = frozenset({0, 1, 2, 3, 4})

    def _bounds(self, day: datetime) -> tuple[datetime, datetime]:
        tz = day.tzinfo
        start = datetime.combine(day.date(), self.work_start, tzinfo=tz)
        end = datetime.combine(day.date(), self.work_end, tzinfo=tz)
        return start, end

    def work_hours_between(self, start: datetime, end: datetime) -> float:
        """[start, end) 区间内的工作小时数（aware datetime）。"""
        if end <= start:
            return 0.0
        total = 0.0
        cursor = start
        while cursor < end:
            if cursor.weekday() not in self.work_weekdays:
                cursor = datetime.combine(
                    cursor.date() + timedelta(days=1), self.work_start, tzinfo=cursor.tzinfo
                )
                continue
            ws, we = self._bounds(cursor)
            if cursor < ws:
                cursor = ws
            if cursor >= we or cursor >= end:
                if cursor >= we:
                    cursor = datetime.combine(
                        cursor.date() + timedelta(days=1), self.work_start, tzinfo=cursor.tzinfo
                    )
                continue
            segment_end = min(we, end)
            total += (segment_end - cursor).total_seconds() / 3600
            cursor = segment_end
        return total

    def add_work_hours(self, start: datetime, hours: float) -> datetime:
        """从 start 起累加 hours 个工作小时，返回到期时刻。"""
        remaining = hours
        cursor = start
        while remaining > 0:
            if cursor.weekday() not in self.work_weekdays:
                cursor = datetime.combine(
                    cursor.date() + timedelta(days=1), self.work_start, tzinfo=cursor.tzinfo
                )
                continue
            ws, we = self._bounds(cursor)
            if cursor < ws:
                cursor = ws
            if cursor >= we:
                cursor = datetime.combine(
                    cursor.date() + timedelta(days=1), self.work_start, tzinfo=cursor.tzinfo
                )
                continue
            available = (we - cursor).total_seconds() / 3600
            if remaining <= available:
                return cursor + timedelta(hours=remaining)
            remaining -= available
            cursor = datetime.combine(
                cursor.date() + timedelta(days=1), self.work_start, tzinfo=cursor.tzinfo
            )
        return cursor


DEFAULT_CALENDAR: Final = BusinessCalendar()


def sla_duration(urgency: Urgency | str) -> timedelta:
    """§10.10.2 排序键中的 sla_duration(urgency)，按工作小时换算为 timedelta。"""
    return timedelta(hours=SLA_WORK_HOURS[Urgency(urgency)])


def deadline(
    created_at: datetime, urgency: Urgency | str, calendar: BusinessCalendar = DEFAULT_CALENDAR
) -> datetime:
    """建议的 SLA 到期时刻。"""
    return calendar.add_work_hours(created_at, SLA_WORK_HOURS[Urgency(urgency)])


def remaining_work_hours(
    created_at: datetime,
    urgency: Urgency | str,
    now: datetime,
    calendar: BusinessCalendar = DEFAULT_CALENDAR,
) -> float:
    """剩余工作小时；超时返回负值（界面显示“已超时”）。"""
    due = deadline(created_at, urgency, calendar)
    if now <= created_at:
        return SLA_WORK_HOURS[Urgency(urgency)]
    if now < due:
        return calendar.work_hours_between(now, due)
    return -calendar.work_hours_between(due, now)


def alert_level(remaining: float, urgency: Urgency | str) -> AlertLevel:
    """§10.10.3 提醒分档：50% 高亮 / 20% 站内 / 超时红标 / >1工作日升级。"""
    if remaining < 0:
        if -remaining > SLA_WORK_HOURS[Urgency.P2]:  # 超 1 工作日
            return AlertLevel.ESCALATE
        return AlertLevel.OVERDUE
    ratio = remaining / SLA_WORK_HOURS[Urgency(urgency)]
    if ratio <= 0.2:
        return AlertLevel.REMIND
    if ratio <= 0.5:
        return AlertLevel.YELLOW
    return AlertLevel.NONE


def sort_suggestions(
    items: Sequence[Mapping[str, object]],
    *,
    calendar: BusinessCalendar = DEFAULT_CALENDAR,
) -> list[Mapping[str, object]]:
    """§10.10.2 固定排序键：待审优先 → urgency 升序 → 最早超时 → created_at 升序。"""

    def key(item: Mapping[str, object]) -> tuple[int, int, datetime, datetime]:
        state_rank = 0 if item.get("state") == "PENDING" else 1
        urgency = Urgency(str(item.get("urgency", "P3")))
        created = item.get("created_at")
        if isinstance(created, str):
            created = datetime.fromisoformat(created.replace("Z", "+00:00"))
        if not isinstance(created, datetime):
            raise ValueError("created_at 必填且为 aware datetime")
        return (
            state_rank,
            URGENCY_RANK[urgency],
            deadline(created, urgency, calendar),
            created,
        )

    return sorted(items, key=key)


__all__ = [
    "DEFAULT_CALENDAR",
    "SLA_WORK_HOURS",
    "URGENCY_BY_SCENARIO",
    "URGENCY_RANK",
    "AlertLevel",
    "BusinessCalendar",
    "Urgency",
    "alert_level",
    "deadline",
    "remaining_work_hours",
    "sla_duration",
    "sort_suggestions",
]
