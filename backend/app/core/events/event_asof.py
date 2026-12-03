"""SDD-M2-SPEC-E2 / 施工图纸 §9.3.3–§9.3.4：强制 as_of 取数与展示投影。

- 可见性逐字复用 T01 is_knowledge_visible()：knowledge_time(row) <= as_of；
  as_of 缺失 / naive 一律拒绝（LEAK_GUARD_VIOLATION，由调用层包装）。
- known_time_source 只有两个权威值：business_declared / first_ingest。
- 未知类别不接受客户端覆盖：投影中的 derived_category 永远由系统重算。
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime

from backend.app.core.events.event_categories import (
    derived_category,
    event_available_at,
    event_known_time,
    exclusion_reason,
)
from backend.app.core.temporal.knowledge_time import (
    is_knowledge_visible,
    require_aware,
)

SOURCE_BUSINESS_DECLARED = "business_declared"
SOURCE_FIRST_INGEST = "first_ingest"
REASON_APPROVED = "审批放宽"
REASON_FIRST_INGEST = "保守首获知"


def parse_event_time(value: object, *, field: str) -> datetime | None:
    """ISO 8601 字符串 / datetime → aware datetime；None 原样返回；非法输入拒绝。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"{field} 不是合法 ISO 8601 时间") from exc
    else:
        raise ValueError(f"{field} 必须是 ISO 8601 字符串或 datetime")
    return require_aware(parsed, field=field)


def known_time_source(business_known_at: datetime | None) -> str:
    """可知时间来源：经审批声明优先，否则保守首获知。"""
    if business_known_at is not None:
        require_aware(business_known_at, field="business_known_at")
    return SOURCE_BUSINESS_DECLARED if business_known_at is not None else SOURCE_FIRST_INGEST


def category_reason(business_known_at: datetime | None) -> str:
    """类别判定依据，供事件卡悬浮展示，不接受客户端覆盖。"""
    return REASON_APPROVED if business_known_at is not None else REASON_FIRST_INGEST


def is_event_visible(
    *,
    known_at: datetime,
    business_known_at: datetime | None,
    as_of: datetime,
) -> bool:
    """v_event_asof 行级判定：复用 T01 口径，不另立等价实现。"""
    return is_knowledge_visible(
        business_known_at=business_known_at,
        known_at=known_at,
        as_of=as_of,
    )


def project_event(
    event: Mapping[str, object],
    *,
    known_at: datetime,
    business_known_at: datetime | None,
    origin: datetime | None = None,
) -> dict[str, object]:
    """构造事件查询/日历展示行：类别与可知时间由系统重算，透传事件字段。

    调用方必须先用 is_event_visible() 按 as_of 过滤本行；本函数不做过滤，避免
    把查询闸和展示投影混成一份口径。
    """
    projected: dict[str, object] = dict(event)
    boundary = event_known_time(known_at, business_known_at)
    projected["known_time"] = boundary.isoformat() if boundary is not None else None
    projected["known_time_source"] = known_time_source(business_known_at)
    projected["derived_category"] = derived_category(business_known_at)
    projected["category_reason"] = category_reason(business_known_at)
    if origin is not None:
        projected["availability"] = event_available_at(known_at, business_known_at, origin)
        projected["exclusion_reason"] = exclusion_reason(known_at, business_known_at, origin)
    return projected


__all__ = [
    "REASON_APPROVED",
    "REASON_FIRST_INGEST",
    "SOURCE_BUSINESS_DECLARED",
    "SOURCE_FIRST_INGEST",
    "category_reason",
    "is_event_visible",
    "known_time_source",
    "parse_event_time",
    "project_event",
]
