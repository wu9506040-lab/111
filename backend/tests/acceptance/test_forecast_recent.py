"""最近预测列表接口验收：空态空数组 / 两次真实预测按时间倒序 / 跳过失败任务。

真跑命令：python -m pytest backend/tests/acceptance/test_forecast_recent.py -v
承重墙：只读列表，不改队列状态、不改 detail / latest 行为、不编造 SKU 与结论。
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

from backend.app.api.v1.forecast import router
from backend.app.infra.task_queue import InMemoryTaskQueue
from backend.app.main import request_validation_exception_handler
from backend.app.plugins.models.base import Observation, Series
from backend.app.services.forecast_orchestrator import _BACKTEST_POINT_CACHE

UTC = timezone.utc
BASE = datetime(2024, 1, 1, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _clear_cache() -> None:
    _BACKTEST_POINT_CACHE.clear()


@pytest.fixture
def queue(monkeypatch: pytest.MonkeyPatch) -> InMemoryTaskQueue:
    """每个用例一套干净队列，避免全局单例在用例间互相污染。"""
    fresh = InMemoryTaskQueue()
    monkeypatch.setattr("backend.app.api.v1.forecast.get_task_queue", lambda: fresh)
    monkeypatch.setattr("backend.app.workers.forecast_worker.get_task_queue", lambda: fresh)
    return fresh


def _client() -> TestClient:
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, request_validation_exception_handler)
    app.include_router(router)
    return TestClient(app)


def _payload(
    series_id: str, as_of: str, idempotency_key: str, count: int = 420
) -> dict[str, Any]:
    observations = tuple(
        Observation(
            occurred_at=BASE + timedelta(days=index),
            value=float(10 + index % 7),
            known_at=BASE + timedelta(days=index + 2),
        )
        for index in range(count)
    )
    series = Series(series_id=series_id, observations=observations)
    return {
        "as_of": as_of,
        "horizons": [1, 2, 4, 8],
        "series": [
            {
                "series_id": series.series_id,
                "observations": [
                    {
                        "occurred_at": obs.occurred_at.isoformat(),
                        "value": obs.value,
                        "known_at": obs.known_at.isoformat() if obs.known_at else None,
                    }
                    for obs in series.observations
                ],
            }
        ],
        "idempotency_key": idempotency_key,
    }


def test_empty_queue_returns_ok_with_empty_runs(queue: InMemoryTaskQueue) -> None:
    """没跑过预测：200 + OK + runs=[]，不报错、不造假记录。"""
    del queue
    as_of = (BASE + timedelta(days=400)).isoformat()
    response = _client().get("/v1/forecast/recent", params={"as_of": as_of})
    assert response.status_code == 200
    envelope = response.json()
    assert envelope["code"] == "OK"
    assert envelope["data"]["runs"] == []
    assert envelope["data"]["total"] == 0


def test_two_real_runs_are_listed_newest_first(queue: InMemoryTaskQueue) -> None:
    """真实 POST 两次预测：recent 返回 2 条，按 created_at 倒序，字段来自真实结果。"""
    del queue
    client = _client()
    as_of_1 = (BASE + timedelta(days=400)).isoformat()
    as_of_2 = (BASE + timedelta(days=401)).isoformat()
    first = client.post("/v1/forecast/runs", json=_payload("RECENT-SKU-A", as_of_1, "recent-1"))
    second = client.post("/v1/forecast/runs", json=_payload("RECENT-SKU-B", as_of_2, "recent-2"))
    assert first.status_code == 202 and second.status_code == 202
    run_1 = str(first.json()["data"]["run_id"])
    run_2 = str(second.json()["data"]["run_id"])

    response = client.get("/v1/forecast/recent", params={"as_of": as_of_2, "limit": 10})
    assert response.status_code == 200
    body = response.json()
    assert body["code"] == "OK"
    runs = body["data"]["runs"]
    assert body["data"]["total"] == len(runs) == 2
    assert [row["run_id"] for row in runs] == [run_2, run_1]
    assert runs[0]["series_id"] == "RECENT-SKU-B"
    assert runs[1]["series_id"] == "RECENT-SKU-A"
    assert runs[0]["as_of"] == as_of_2
    assert runs[0]["verdict"] in ("通过", "不通过", "证据不足")
    assert runs[0]["created_at"] >= runs[1]["created_at"]


def test_recent_skips_failed_in_progress_and_other_kinds(queue: InMemoryTaskQueue) -> None:
    """失败 / 进行中 / 无结果 / 回测任务一律不进列表；只读不改状态。"""
    client = _client()
    as_of = (BASE + timedelta(days=400)).isoformat()
    first = client.post("/v1/forecast/runs", json=_payload("RECENT-OK", as_of, "recent-ok"))
    assert first.status_code == 202
    good_id = str(first.json()["data"]["run_id"])

    failed, _ = queue.enqueue("forecast.run", {}, "failed")
    running, _ = queue.enqueue("forecast.run", {}, "running")
    empty, _ = queue.enqueue("forecast.run", {}, "empty")
    backtest, _ = queue.enqueue("forecast.backtest", {}, "backtest")
    queue._tasks[failed.task_id] = replace(
        queue._tasks[failed.task_id], status="failed", error="boom", result=None
    )
    queue._tasks[running.task_id] = replace(queue._tasks[running.task_id], status="running")
    queue._tasks[empty.task_id] = replace(
        queue._tasks[empty.task_id], status="succeeded", result=None
    )
    queue._tasks[backtest.task_id] = replace(
        queue._tasks[backtest.task_id],
        status="succeeded",
        result={"code": "OK", "data": {"as_of": as_of}, "message": ""},
    )

    response = client.get("/v1/forecast/recent", params={"as_of": as_of, "limit": 10})
    assert response.status_code == 200
    runs = response.json()["data"]["runs"]
    assert [row["run_id"] for row in runs] == [good_id]
    assert queue.get(failed.task_id) is not None and queue.get(failed.task_id).status == "failed"  # type: ignore[union-attr]
    assert queue.get(running.task_id) is not None and queue.get(running.task_id).status == "running"  # type: ignore[union-attr]


def test_recent_marks_unknown_range_without_fabricating_sku(queue: InMemoryTaskQueue) -> None:
    """结果里没有 series_id 也不猜：标「未知范围」，仍带真实 as_of 与 verdict。"""
    as_of = (BASE + timedelta(days=400)).isoformat()
    task, _ = queue.enqueue("forecast.run", {}, "no-series")
    queue._tasks[task.task_id] = replace(
        task,
        status="succeeded",
        result={"code": "OK", "data": {"as_of": as_of, "verdict": "通过"}, "message": ""},
    )
    response = _client().get("/v1/forecast/recent", params={"as_of": as_of})
    assert response.status_code == 200
    row = response.json()["data"]["runs"][0]
    assert row["series_id"] == "未知范围"
    assert row["as_of"] == as_of
    assert row["verdict"] == "通过"


def test_recent_requires_as_of_and_valid_limit(queue: InMemoryTaskQueue) -> None:
    """项目约定：as_of 必填；limit 也走强校验，缺 / 越界一律 422。"""
    del queue
    client = _client()
    assert client.get("/v1/forecast/recent").status_code == 422
    assert client.get("/v1/forecast/recent", params={"as_of": "2026-01-01"}).status_code == 422
    assert client.get(
        "/v1/forecast/recent",
        params={"as_of": (BASE + timedelta(days=400)).isoformat(), "limit": 0},
    ).status_code == 422
