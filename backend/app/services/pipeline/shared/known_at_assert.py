"""S-PIPE-T01 / A33：取数前逐行双断言地基（整批拒绝，零部分结果）。

权威源：施工图纸 §15.2.0 断言纪律、§15.6.0 硬拦清单、§15.6.5 A33；
8步流水线-设计.md §0.1；SDD规格-8步流水线.md A33。

判定口径（纯函数，无 IO、无状态、无副作用）：
- 每一行同时满足 ``known_at <= as_of`` 与 ``known_at <= origin``；
- ``occurred_at > as_of`` 的事后事件同样整批拒绝（硬拦清单第 3 条）；
- 任一行失败 → 整批拒绝：不逐行跳过、不写部分结果、不返回子集；
- 边界（as_of / origin）缺失、naive、越未来上界 → 拒绝（LEAK_GUARD_VIOLATION），
  同样零部分结果。

失败明细只记行号、引用串与原因码，不记 known_at/as_of 等业务数值（§15.2.0）。
本模块供 T02–T08 所有取数调用复用，调用方不得自行实现等价断言。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from backend.app.core.contracts.requests import LEAK_GUARD_VIOLATION
from backend.app.core.temporal.knowledge_time import require_aware
from backend.app.services.pipeline.shared.errors import (
    PIPE_KNOWN_AT_ASSERT,
    http_status_for,
)

# 行级双断言失败原因码（只标原因，不记业务数值）。
KNOWN_AT_MISSING = "KNOWN_AT_MISSING"
KNOWN_AT_AFTER_AS_OF = "KNOWN_AT_AFTER_AS_OF"
KNOWN_AT_AFTER_ORIGIN = "KNOWN_AT_AFTER_ORIGIN"
OCCURRED_AFTER_AS_OF = "OCCURRED_AFTER_AS_OF"
KNOWN_AT_INVALID = "KNOWN_AT_INVALID"
# 边界 / 注入类失败原因码（硬拦清单第 2 条）。
AS_OF_MISSING = "AS_OF_MISSING"
AS_OF_NAIVE = "AS_OF_NAIVE"
AS_OF_FUTURE = "AS_OF_FUTURE"
ORIGIN_MISSING = "ORIGIN_MISSING"
ORIGIN_NAIVE = "ORIGIN_NAIVE"
UPPER_BOUND_NAIVE = "UPPER_BOUND_NAIVE"


@dataclass(frozen=True)
class KnownAtFailure:
    """一条整批拒绝原因：行号 / 引用串 / 原因码，无业务数值。"""

    row_index: int
    ref: str
    reason_code: str

    def as_dict(self) -> dict[str, object]:
        return {
            "row_index": self.row_index,
            "ref": self.ref,
            "reason_code": self.reason_code,
        }


@dataclass(frozen=True)
class BatchAssertionResult:
    """整批断言结果。

    ``accepted_row_count`` 只有两种取值：通过时等于 ``row_count``，失败时为 0；
    任何情况下都不产生「部分行通过」的中间态。
    """

    row_count: int
    failures: tuple[KnownAtFailure, ...]
    code: str | None = None

    @property
    def passed(self) -> bool:
        return not self.failures

    @property
    def accepted_row_count(self) -> int:
        return self.row_count if self.passed else 0

    def as_dict(self) -> dict[str, object]:
        return {
            "row_count": self.row_count,
            "accepted_row_count": self.accepted_row_count,
            "passed": self.passed,
            "code": self.code,
            "failures": [item.as_dict() for item in self.failures],
        }


class KnownAtAssertionError(ValueError):
    """双断言失败：携带权威码，批内零结果可用。

    ``code`` 为 ``PIPE_KNOWN_AT_ASSERT``（行级断言）或
    ``LEAK_GUARD_VIOLATION``（边界 / 注入违规），两者均不可人工绕过。
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        failures: tuple[KnownAtFailure, ...] = (),
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.failures = failures
        self.http_status = http_status_for(code)


def _read_field(row: object, name: str) -> object:
    """兼容 dict / Mapping 与带同名属性的数据对象。"""
    if isinstance(row, Mapping):
        return row.get(name)
    return getattr(row, name, None)


def _parse_time(value: object, *, field: str) -> tuple[datetime | None, str | None]:
    """解析时间字段；返回 (时间, 原因码)。异常不抛出，转换为原因码。"""
    if value is None:
        return None, None
    if isinstance(value, datetime):
        try:
            require_aware(value, field=field)
        except ValueError:
            return None, KNOWN_AT_INVALID
        return value, None
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None, KNOWN_AT_INVALID
        try:
            require_aware(parsed, field=field)
        except ValueError:
            return None, KNOWN_AT_INVALID
        return parsed, None
    return None, KNOWN_AT_INVALID


def check_known_at_batch(
    rows: Sequence[object],
    *,
    as_of: datetime | None,
    origin: datetime | None,
    as_of_upper_bound: datetime | None = None,
) -> BatchAssertionResult:
    """纯检查：逐行执行双断言，返回整批结果，永不抛异常、永不返回行子集。

    ``as_of_upper_bound`` 由调用方注入权威「当前时点」，用于拦截「以未来时点取数」；
    不传时不做 wall-clock 判断，保持函数纯净。
    """
    row_count = len(rows)

    def reject(reason: str) -> BatchAssertionResult:
        return BatchAssertionResult(
            row_count=row_count,
            failures=(KnownAtFailure(row_index=-1, ref="", reason_code=reason),),
            code=LEAK_GUARD_VIOLATION,
        )

    if as_of is None:
        return reject(AS_OF_MISSING)
    if origin is None:
        return reject(ORIGIN_MISSING)
    try:
        require_aware(as_of, field="as_of")
        require_aware(origin, field="origin")
    except ValueError:
        return reject(AS_OF_NAIVE)
    if as_of_upper_bound is not None:
        try:
            require_aware(as_of_upper_bound, field="as_of_upper_bound")
        except ValueError:
            return reject(UPPER_BOUND_NAIVE)
        if as_of > as_of_upper_bound:
            return reject(AS_OF_FUTURE)

    failures: list[KnownAtFailure] = []
    for index, row in enumerate(rows):
        ref = str(_read_field(row, "ref") or "")
        known_at, reason = _parse_time(_read_field(row, "known_at"), field="known_at")
        if reason is not None:
            failures.append(KnownAtFailure(index, ref, reason))
            continue
        if known_at is None:
            failures.append(KnownAtFailure(index, ref, KNOWN_AT_MISSING))
            continue
        if known_at > as_of:
            failures.append(KnownAtFailure(index, ref, KNOWN_AT_AFTER_AS_OF))
        if known_at > origin:
            failures.append(KnownAtFailure(index, ref, KNOWN_AT_AFTER_ORIGIN))
        occurred_at, occurred_reason = _parse_time(
            _read_field(row, "occurred_at"), field="occurred_at"
        )
        if occurred_reason is not None:
            failures.append(KnownAtFailure(index, ref, occurred_reason))
        elif occurred_at is not None and occurred_at > as_of:
            failures.append(KnownAtFailure(index, ref, OCCURRED_AFTER_AS_OF))

    if failures:
        return BatchAssertionResult(
            row_count=row_count,
            failures=tuple(failures),
            code=PIPE_KNOWN_AT_ASSERT,
        )
    return BatchAssertionResult(row_count=row_count, failures=(), code=None)


def assert_known_at_batch(
    rows: Sequence[object],
    *,
    as_of: datetime | None,
    origin: datetime | None,
    as_of_upper_bound: datetime | None = None,
) -> tuple[object, ...]:
    """取数前守卫：全部通过才原样返回整批行；失败即抛异常，零行可用。

    调用方必须先调用本函数再使用数据；不得以任何形式只取通过的行继续计算。
    """
    result = check_known_at_batch(
        rows,
        as_of=as_of,
        origin=origin,
        as_of_upper_bound=as_of_upper_bound,
    )
    if not result.passed:
        raise KnownAtAssertionError(
            result.code or PIPE_KNOWN_AT_ASSERT,
            f"取数前双断言失败：整批 {result.row_count} 行拒绝，"
            f"可用 {result.accepted_row_count} 行，原因 "
            f"{[item.reason_code for item in result.failures]}",
            failures=result.failures,
        )
    return tuple(rows)


__all__ = [
    "KNOWN_AT_MISSING",
    "KNOWN_AT_AFTER_AS_OF",
    "KNOWN_AT_AFTER_ORIGIN",
    "OCCURRED_AFTER_AS_OF",
    "KNOWN_AT_INVALID",
    "AS_OF_MISSING",
    "AS_OF_NAIVE",
    "AS_OF_FUTURE",
    "ORIGIN_MISSING",
    "ORIGIN_NAIVE",
    "UPPER_BOUND_NAIVE",
    "KnownAtFailure",
    "BatchAssertionResult",
    "KnownAtAssertionError",
    "check_known_at_batch",
    "assert_known_at_batch",
]
