"""T03 预测 worker：消费任务队列 → 编排器 → 结果落任务表（M1 内存实现）。

插件崩溃由编排器降级到 Naive 并记录 degradation_events（决策 43）；
worker 只负责调度、状态流转与失败入档，不做业务判断、不写 SQL。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from backend.app.infra.task_queue import TaskRecord, get_task_queue
from backend.app.plugins.models.base import Observation, Series
from backend.app.services.forecast_orchestrator import (
    ForecastOrchestrator,
    ForecastRequest,
)


def _to_request(payload: dict[str, Any]) -> ForecastRequest:
    """把队列 payload 还原为编排器输入；as_of 仍为 aware datetime。"""
    raw_as_of = payload["as_of"]
    if not isinstance(raw_as_of, datetime):
        raise TypeError("as_of 必须是 aware datetime")
    series: list[Series] = []
    for raw_series in payload["series"]:
        observations = tuple(
            Observation(
                occurred_at=item["occurred_at"],
                value=float(item["value"]),
                known_at=item.get("known_at"),
                business_known_at=item.get("business_known_at"),
                exogenous=dict(item.get("exogenous", {})),
            )
            for item in raw_series["observations"]
        )
        series.append(
            Series(
                series_id=str(raw_series["series_id"]),
                observations=observations,
                group_id=str(raw_series.get("group_id", "")),
                level=str(raw_series.get("level", "base")),
            )
        )
    return ForecastRequest(
        as_of=raw_as_of,
        horizons=tuple(int(h) for h in payload["horizons"]),
        series=tuple(series),
        tenant_id=str(payload.get("tenant_id", "")),
    )


def process_task(record: TaskRecord) -> dict[str, object]:
    """单个任务处理入口；结果写回队列状态由 drain 负责。"""
    orchestrator = ForecastOrchestrator()
    request = _to_request(dict(record.payload))
    if record.kind == "forecast.run":
        forecast_result = orchestrator.run(request)
        return {"code": "OK", "data": forecast_result.as_dict(), "message": ""}
    if record.kind == "forecast.backtest":
        backtest_result = orchestrator.run_backtest(request)
        return {"code": "OK", "data": backtest_result, "message": ""}
    raise ValueError(f"未知任务类型：{record.kind}")


def drain_pending(limit: int = 32) -> int:
    """消费待处理任务；由 API 的 detail 端点或独立进程调用。"""
    return get_task_queue().drain(process_task, limit=limit)
