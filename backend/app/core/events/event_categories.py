"""SDD-M2-SPEC-E1 / 施工图纸 §9.3.2：事件判定三函数（IMMUTABLE 纯函数口径）。

与 008_event_governance.sql 中三个 SQL IMMUTABLE 函数逐字同口径：

    event_known_time(e) = COALESCE(e.business_known_at, e.known_at)
    event_available_at(e, origin) = 可用 / 排除（boundary <= origin）
    exclusion_reason(e, origin) = NULL / EVENT_BIZ_KNOWN_AFTER_ORIGIN / EVENT_KNOWN_AFTER_ORIGIN

- 事件类别只由 business_known_at 是否非空（即是否经审批）判定，与 event_type、录入人、
  业务口头标注无关（决策 76 / 验收 §9.8 #6）。
- COALESCE 口径直接复用 T01 knowledge_time()，不复制、不改源文件。
- 所有时间参数必须 aware datetime；naive 一律拒绝（架构与编码约定 §3.2）。
"""

from __future__ import annotations

from datetime import datetime

from backend.app.core.temporal.knowledge_time import knowledge_time, require_aware

CATEGORY_PLANNED = "已知计划事件"
CATEGORY_POST_HOC = "事后确认事件"
AVAILABLE = "可用"
EXCLUDED = "排除"
EXCLUSION_BIZ_KNOWN_AFTER_ORIGIN = "EVENT_BIZ_KNOWN_AFTER_ORIGIN"
EXCLUSION_KNOWN_AFTER_ORIGIN = "EVENT_KNOWN_AFTER_ORIGIN"


def event_known_time(
    known_at: datetime,
    business_known_at: datetime | None = None,
) -> datetime | None:
    """COALESCE(business_known_at, known_at)；复用 T01 纯函数，返回原对象不转换时区。"""
    return knowledge_time(business_known_at, known_at)


def derived_category(business_known_at: datetime | None) -> str:
    """生成列 derived_category 的 Python 同口径；只认审批后的 business_known_at。"""
    if business_known_at is not None:
        require_aware(business_known_at, field="business_known_at")
    return CATEGORY_PLANNED if business_known_at is not None else CATEGORY_POST_HOC


def event_available_at(
    known_at: datetime,
    business_known_at: datetime | None,
    origin: datetime,
) -> str:
    """fn_event_available_at：可知时间 <= origin 为"可用"，否则"排除"。"""
    require_aware(origin, field="origin")
    boundary = event_known_time(known_at, business_known_at)
    if boundary is None:
        return EXCLUDED
    return AVAILABLE if boundary <= origin else EXCLUDED


def exclusion_reason(
    known_at: datetime,
    business_known_at: datetime | None,
    origin: datetime,
) -> str | None:
    """fn_event_exclusion_reason：可用时 NULL，排除时返回唯一原因码。"""
    require_aware(origin, field="origin")
    boundary = event_known_time(known_at, business_known_at)
    if boundary is not None and boundary <= origin:
        return None
    if business_known_at is not None:
        return EXCLUSION_BIZ_KNOWN_AFTER_ORIGIN
    return EXCLUSION_KNOWN_AFTER_ORIGIN


__all__ = [
    "AVAILABLE",
    "CATEGORY_PLANNED",
    "CATEGORY_POST_HOC",
    "EXCLUDED",
    "EXCLUSION_BIZ_KNOWN_AFTER_ORIGIN",
    "EXCLUSION_KNOWN_AFTER_ORIGIN",
    "derived_category",
    "event_available_at",
    "event_known_time",
    "exclusion_reason",
]
