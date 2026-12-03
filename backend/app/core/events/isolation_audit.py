"""SDD-M2-SPEC-E4 / 施工图纸 §9.5.1 + §9.8 #9：事件隔离审计（append-only）。

每次排除必须留痕四要素：事件 ID / 原点 / 可知时间 / 原因码 / 请求来源。
"口头说明"不作为判定依据（决策 81）。审计对象只提供 append 与读取，
不提供修改/删除接口，物理上保持只增不删。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from backend.app.core.temporal.knowledge_time import require_aware

AUDIT_FIELDS: tuple[str, ...] = (
    "event_id",
    "origin",
    "known_time",
    "reason",
    "request_source",
)


@dataclass(frozen=True)
class IsolationAuditEntry:
    """一条隔离审计；时间为 aware datetime，原因码取 §9.3.2 唯一枚举。"""

    event_id: str
    origin: datetime
    known_time: datetime
    reason: str
    request_source: str
    tenant_id: str = ""

    def __post_init__(self) -> None:
        require_aware(self.origin, field="origin")
        require_aware(self.known_time, field="known_time")
        if not self.event_id:
            raise ValueError("隔离审计必须含事件 ID")
        if not self.reason:
            raise ValueError("隔离审计必须含原因码")
        if not self.request_source:
            raise ValueError("隔离审计必须含请求来源")

    def as_dict(self) -> dict[str, object]:
        return {
            "event_id": self.event_id,
            "origin": self.origin.isoformat(),
            "known_time": self.known_time.isoformat(),
            "reason": self.reason,
            "request_source": self.request_source,
            "tenant_id": self.tenant_id,
        }


class IsolationAuditLog:
    """append-only 台账：只暴露 append / entries，不暴露任何改写入口。"""

    def __init__(self) -> None:
        self._entries: tuple[IsolationAuditEntry, ...] = ()

    def append(self, entry: IsolationAuditEntry) -> None:
        self._entries = (*self._entries, entry)

    def entries(self) -> tuple[IsolationAuditEntry, ...]:
        return self._entries

    def as_dicts(self) -> tuple[dict[str, object], ...]:
        return tuple(entry.as_dict() for entry in self._entries)


def build_audit_entry(
    *,
    event_id: str,
    origin: datetime,
    known_time: datetime,
    reason: str,
    request_source: str,
    tenant_id: str = "",
) -> IsolationAuditEntry:
    """构造审计行；所有参数显式传入，禁止从请求体推断来源。"""
    return IsolationAuditEntry(
        event_id=event_id,
        origin=origin,
        known_time=known_time,
        reason=reason,
        request_source=request_source,
        tenant_id=tenant_id,
    )


__all__ = [
    "AUDIT_FIELDS",
    "IsolationAuditEntry",
    "IsolationAuditLog",
    "build_audit_entry",
]
