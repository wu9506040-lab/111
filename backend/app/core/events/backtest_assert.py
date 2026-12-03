"""SDD-M2-SPEC-E5 / 施工图纸 §9.5：回测每原点事件可知性断言 + 审计闭环。

- 第二道防线：取数只走 v_event_asof(origin) 保证 known_time <= origin；
  断言用于捕捉绕过表函数的取数路径（决策 81：唯一判定依据是时间断言）。
- 任一原点失败：回测中止，写隔离审计，错误码 LEAK_GUARD_VIOLATION，
  promote() 不可达（§9.5.1 / §9.6.4 的 EVENT_ISOLATION_AUDIT_FAILED）。
- 断言与审计均为纯计算/进程内台账；不写 SQL、不算 ROI、不出净损益排名。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from backend.app.core.contracts.requests import LEAK_GUARD_VIOLATION
from backend.app.core.events.event_asof import parse_event_time
from backend.app.core.events.event_categories import (
    event_known_time,
    exclusion_reason,
)
from backend.app.core.events.isolation_audit import (
    IsolationAuditEntry,
    IsolationAuditLog,
)
from backend.app.core.temporal.knowledge_time import require_aware

EXPECTED_ORIGIN_COUNT = 12
EVENT_ISOLATION_AUDIT_FAILED = "EVENT_ISOLATION_AUDIT_FAILED"


@dataclass(frozen=True)
class AssertionFailure:
    """一条穿越证据：事件 ID + 原点 + 可知时间 + 原因码 + 请求来源。"""

    event_id: str
    origin: datetime
    known_time: datetime
    reason: str
    request_source: str

    def as_dict(self) -> dict[str, object]:
        return {
            "event_id": self.event_id,
            "origin": self.origin.isoformat(),
            "known_time": self.known_time.isoformat(),
            "reason": self.reason,
            "request_source": self.request_source,
        }


@dataclass(frozen=True)
class AssertionResult:
    """单个原点的断言结果；failures 非空即失败。"""

    origin: datetime
    tenant_id: str
    candidate_count: int
    failures: tuple[AssertionFailure, ...]

    @property
    def passed(self) -> bool:
        return not self.failures

    def as_dict(self) -> dict[str, object]:
        return {
            "origin": self.origin.isoformat(),
            "tenant_id": self.tenant_id,
            "candidate_count": self.candidate_count,
            "passed": self.passed,
            "failures": [item.as_dict() for item in self.failures],
        }


class EventIsolationError(ValueError):
    """回测断言失败：携带 LEAK_GUARD_VIOLATION 与全部失败明细。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        failures: tuple[AssertionFailure, ...] = (),
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.failures = failures


def assert_event_known_time(
    *,
    origin: datetime,
    candidates: Sequence[Mapping[str, object]],
    tenant_id: str = "",
    request_source: str = "backtest",
) -> AssertionResult:
    """单原点断言：candidate_event_ids 中任一 known_time > origin 即失败。"""
    require_aware(origin, field="origin")
    failures: list[AssertionFailure] = []
    for candidate in candidates:
        known_at = parse_event_time(candidate.get("known_at"), field="known_at")
        if known_at is None:
            raise EventIsolationError(
                LEAK_GUARD_VIOLATION,
                "事件缺 known_at：EVENT_TIME_INCOMPLETE，断言无法执行",
            )
        business_known_at = parse_event_time(
            candidate.get("business_known_at"), field="business_known_at"
        )
        boundary = event_known_time(known_at, business_known_at)
        if boundary is not None and boundary > origin:
            reason = exclusion_reason(known_at, business_known_at, origin)
            failures.append(
                AssertionFailure(
                    event_id=str(candidate.get("event_id", "")),
                    origin=origin,
                    known_time=boundary,
                    reason=reason or "EVENT_KNOWN_AFTER_ORIGIN",
                    request_source=request_source,
                )
            )
    return AssertionResult(
        origin=origin,
        tenant_id=tenant_id,
        candidate_count=len(candidates),
        failures=tuple(failures),
    )


def write_isolation_audit(
    result: AssertionResult,
    audit_log: IsolationAuditLog,
) -> None:
    """把失败明细逐条写入 append-only 审计；通过时零写入。"""
    for failure in result.failures:
        audit_log.append(
            IsolationAuditEntry(
                event_id=failure.event_id,
                origin=failure.origin,
                known_time=failure.known_time,
                reason=failure.reason,
                request_source=failure.request_source,
                tenant_id=result.tenant_id,
            )
        )


def assert_all_origins(
    *,
    origins: Sequence[datetime],
    candidates: Sequence[Mapping[str, object]],
    audit_log: IsolationAuditLog,
    tenant_id: str = "",
    request_source: str = "backtest",
    fail_fast: bool = True,
) -> tuple[AssertionResult, ...]:
    """遍历全部原点断言；失败先写审计再中止，审计完整后才抛异常。

    fail_fast=False 供审计取证场景使用：仍写全审计并返回结果，不抛异常。
    """
    results = tuple(
        assert_event_known_time(
            origin=origin,
            candidates=candidates,
            tenant_id=tenant_id,
            request_source=request_source,
        )
        for origin in origins
    )
    failed = tuple(result for result in results if not result.passed)
    for result in failed:
        write_isolation_audit(result, audit_log)
    if failed and fail_fast:
        all_failures = tuple(item for result in failed for item in result.failures)
        raise EventIsolationError(
            LEAK_GUARD_VIOLATION,
            f"{len(failed)}/{len(results)} 个原点事件可知性断言失败；审计已写入 "
            f"{len(all_failures)} 条，回测中止",
            failures=all_failures,
        )
    return results


__all__ = [
    "EXPECTED_ORIGIN_COUNT",
    "EVENT_ISOLATION_AUDIT_FAILED",
    "AssertionFailure",
    "AssertionResult",
    "EventIsolationError",
    "assert_all_origins",
    "assert_event_known_time",
    "write_isolation_audit",
]
