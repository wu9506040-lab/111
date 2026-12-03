"""T03 任务队列：幂等键 / 状态 / 取消 / 断点续跑接口。

M1 用进程内实现；达到技术架构方案 §5.3 #3 判据时替换为 PG 任务表，
队列接口不变，编排器与 worker 不改。
"""

from backend.app.infra.task_queue.memory_queue import (
    InMemoryTaskQueue,
    TaskRecord,
    get_task_queue,
)

__all__ = ["InMemoryTaskQueue", "TaskRecord", "get_task_queue"]
