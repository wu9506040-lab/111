"""最新预测接口验收：空态诚实 / 与 detail 同构 / 跳过未完成 / 深链不受影响。

真跑命令：python -m pytest backend/tests/acceptance/test_forecast_latest.py -v
承重墙：没跑过预测就是空态，不造假数；不改 core/、不改已有 detail 行为。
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
AS_OF = (BASE + timedelta(days=400)).isoformat()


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


def _series(count: int = 420) -> Series:
    observations = tuple(
        Observation(
            occurred_at=BASE + timedelta(days=index),
            value=float(10 + index % 7),
            known_at=BASE + timedelta(days=index + 2),
        )
        for index in range(count)
    )
    return Series(series_id="LATEST-SKU", observations=observations)


def _payload() -> dict[str, Any]:
    series = _series()
    return {
        "as_of": AS_OF,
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
    }


def test_empty_queue_returns_honest_empty_state(queue: InMemoryTaskQueue) -> None:
    """没跑过预测：200 + NO_FORECAST_RESULT + 空 data，不报错、不造假数。"""
    del queue
    response = _client().get("/v1/forecast/latest", params={"as_of": AS_OF})
    assert response.status_code == 200
    envelope = response.json()
    assert envelope["code"] == "NO_FORECAST_RESULT"
    assert envelope["data"] is None
    assert "预测" in envelope["message"]
    assert "先" in envelope["message"]


def test_latest_matches_detail_after_real_run(queue: InMemoryTaskQueue) -> None:
    """真实 POST /runs 一次后：latest 与 detail 完全同构，且带真实点值/区间。"""
    del queue
    client = _client()
    created = client.post("/v1/forecast/runs", json=_payload())
    assert created.status_code == 202
    run_id = str(created.json()["data"]["run_id"])

    latest = client.get("/v1/forecast/latest", params={"as_of": AS_OF})
    assert latest.status_code == 200
    envelope = latest.json()
    assert envelope["code"] == "OK"
    data = envelope["data"]
    for key in (
        "points",
        "intervals",
        "visible_observations",
        "references",
        "min_history_rejected",
    ):
        assert key in data
    assert data["points"] and data["intervals"]
    assert data["run_id"]

    detail = client.get(f"/v1/forecast/{run_id}/detail", params={"as_of": AS_OF})
    assert detail.status_code == 200
    assert detail.json() == envelope


def test_latest_skips_unfinished_and_picks_newest(queue: InMemoryTaskQueue) -> None:
    """多条任务：只取最新成功的 forecast.run，跳过失败/进行中/取消/回测/无结果。"""
    old, _ = queue.enqueue("forecast.run", {}, "old")
    newest, _ = queue.enqueue("forecast.run", {}, "newest")
    running, _ = queue.enqueue("forecast.run", {}, "running")
    failed, _ = queue.enqueue("forecast.run", {}, "failed")
    cancelled, _ = queue.enqueue("forecast.run", {}, "cancelled")
    backtest, _ = queue.enqueue("forecast.backtest", {}, "backtest")
    no_result, _ = queue.enqueue("forecast.run", {}, "no-result")

    base = datetime(2026, 1, 1, tzinfo=UTC)

    def _done(task: Any, tag: str, when: datetime) -> None:
        queue._tasks[task.task_id] = replace(
            task,
            status="succeeded",
            result={"code": "OK", "data": {"tag": tag}, "message": ""},
            created_at=when,
        )

    _done(old, "old", base)
    _done(newest, "newest", base + timedelta(days=2))
    _done(running, "running", base + timedelta(days=3))
    _done(failed, "failed", base + timedelta(days=4))
    _done(cancelled, "cancelled", base + timedelta(days=5))
    _done(backtest, "backtest", base + timedelta(days=6))
    queue._tasks[no_result.task_id] = replace(
        no_result, status="succeeded", result=None, created_at=base + timedelta(days=7)
    )
    # 未完成态即使带结果也不算数。
    queue._tasks[running.task_id] = replace(queue._tasks[running.task_id], status="running")
    queue._tasks[failed.task_id] = replace(queue._tasks[failed.task_id], status="failed")
    queue._tasks[cancelled.task_id] = replace(queue._tasks[cancelled.task_id], status="cancelled")

    latest = queue.latest("forecast.run")
    assert latest is not None and latest.result is not None
    assert latest.result["data"]["tag"] == "newest"


def test_latest_accepts_documented_completed_status(queue: InMemoryTaskQueue) -> None:
    """需求写作 completed；队列真实落 succeeded，两者都视为成功终态。"""
    task, _ = queue.enqueue("forecast.run", {}, "k")
    queue._tasks[task.task_id] = replace(
        task,
        status="completed",
        result={"code": "OK", "data": {"tag": "done"}, "message": ""},
    )
    latest = queue.latest("forecast.run")
    assert latest is not None and latest.result is not None
    assert latest.result["data"]["tag"] == "done"


def test_api_empty_state_when_only_failed_tasks(queue: InMemoryTaskQueue) -> None:
    """只有失败任务时接口仍返回空态，不把失败结果当预测展示。"""
    task, _ = queue.enqueue("forecast.run", {}, "k")
    queue._tasks[task.task_id] = replace(task, status="failed", error="boom", result=None)
    response = _client().get("/v1/forecast/latest", params={"as_of": AS_OF})
    assert response.status_code == 200
    assert response.json()["code"] == "NO_FORECAST_RESULT"


def test_latest_requires_as_of(queue: InMemoryTaskQueue) -> None:
    """项目约定：as_of 必填，"最新"也不开口子。"""
    del queue
    response = _client().get("/v1/forecast/latest")
    assert response.status_code == 422
