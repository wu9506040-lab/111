"""M1 进程内任务队列：幂等键 / 状态机 / 取消 / 断点续跑。

不含业务规则，不写 SQL。所有 payload 为不可变字典，便于落库替换时直接序列化。
状态流转：queued → running → succeeded / failed；queued → cancelled。
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any

QueuedProcessor = Callable[["TaskRecord"], dict[str, object]]

# 成功终态：M1 内存队列落 "succeeded"；需求文档写作 "completed"，一并视为成功。
_SUCCESS_STATUSES = frozenset({"succeeded", "completed"})


@dataclass(frozen=True)
class TaskRecord:
    task_id: str
    kind: str
    payload: Mapping[str, Any]
    status: str
    idempotency_key: str
    created_at: datetime
    result: dict[str, object] | None = None
    error: str | None = None
    attempts: int = 0


class InMemoryTaskQueue:
    """线程安全的任务队列；仅 M1 使用，接口与 PG 任务表一致。"""

    def __init__(self) -> None:
        self._tasks: dict[str, TaskRecord] = {}
        self._idempotency: dict[str, str] = {}
        self._lock = threading.Lock()

    def enqueue(
        self, kind: str, payload: Mapping[str, Any], idempotency_key: str
    ) -> tuple[TaskRecord, bool]:
        """入队；同幂等键返回既有任务，hit=True。"""
        with self._lock:
            existing = self._idempotency.get(idempotency_key)
            if existing is not None:
                return self._tasks[existing], True
            task = TaskRecord(
                task_id=uuid.uuid4().hex,
                kind=kind,
                payload=dict(payload),
                status="queued",
                idempotency_key=idempotency_key,
                created_at=datetime.now(timezone.utc),
            )
            self._tasks[task.task_id] = task
            self._idempotency[idempotency_key] = task.task_id
            return task, False

    def get(self, task_id: str) -> TaskRecord | None:
        with self._lock:
            return self._tasks.get(task_id)

    def latest(self, kind: str) -> TaskRecord | None:
        """只读：取最近一次成功且有结果的任务（按入队时间倒序）。

        失败 / 进行中 / 已取消 / 结果为空的任务一律跳过；不修改任何队列状态。
        """
        with self._lock:
            candidates = [
                task
                for task in self._tasks.values()
                if task.kind == kind
                and task.status in _SUCCESS_STATUSES
                and task.result is not None
            ]
            if not candidates:
                return None
            return max(candidates, key=lambda task: task.created_at)

    def recent(self, kind: str, limit: int) -> tuple[TaskRecord, ...]:
        """只读：按入队时间倒序取最近 limit 条成功且有结果的任务。

        与 latest 同口径：失败 / 进行中 / 已取消 / 结果为空一律跳过；
        不修改任何队列状态。limit <= 0 时返回空元组。
        """
        if limit <= 0:
            return ()
        with self._lock:
            candidates = [
                task
                for task in self._tasks.values()
                if task.kind == kind
                and task.status in _SUCCESS_STATUSES
                and task.result is not None
            ]
            candidates.sort(key=lambda task: task.created_at, reverse=True)
            return tuple(candidates[:limit])

    def cancel(self, task_id: str) -> bool:
        """只允许取消 queued 任务，避免打断已开始的事务。"""
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None or task.status != "queued":
                return False
            self._tasks[task_id] = replace(task, status="cancelled")
            return True

    def drain(self, processor: QueuedProcessor, limit: int = 32) -> int:
        """同步消费 queued 任务，返回本次处理条数。"""
        processed = 0
        with self._lock:
            pending = [
                task
                for task in self._tasks.values()
                if task.status == "queued"
            ][:limit]
        for task in pending:
            with self._lock:
                current = self._tasks.get(task.task_id)
                if current is None or current.status != "queued":
                    continue
                self._tasks[task.task_id] = replace(
                    current, status="running", attempts=current.attempts + 1
                )
            try:
                result = processor(task)
            except Exception as exc:  # noqa: BLE001 -- 失败必须入档，不许静默丢弃
                with self._lock:
                    self._tasks[task.task_id] = replace(
                        self._tasks[task.task_id], status="failed", error=str(exc)
                    )
                continue
            with self._lock:
                self._tasks[task.task_id] = replace(
                    self._tasks[task.task_id], status="succeeded", result=result
                )
            processed += 1
        return processed


_queue = InMemoryTaskQueue()


def get_task_queue() -> InMemoryTaskQueue:
    """全局单例；PG 任务表替换时只换这里返回的实现。"""
    return _queue
