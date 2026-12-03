"""explanation bundle 注入 forecast detail 验收。

可证伪点：
- 真实 detail 携带三冻结键并注入四层解释，引擎诚实标注、无净损益排名；
- 人为删掉 model_version → 不注入 explanation（fail-closed，不硬凑参数）；
- 解释构造失败只记 degradation_events，不阻断 detail 主响应；
- 输入快照引用按内容确定性派生，同批次重跑稳定。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

from backend.app.api.v1.forecast import router
from backend.app.core.explanation.shap_contrib import (
    ENGINE_INSUFFICIENT,
    ENGINE_LGB,
    ENGINE_PROXY,
    ENGINE_SHAP,
)
from backend.app.infra.task_queue import get_task_queue
from backend.app.main import request_validation_exception_handler
from backend.app.plugins.models.base import Observation, Series
from backend.app.services.forecast_orchestrator import (
    ForecastOrchestrator,
    ForecastRequest,
)
from backend.app.workers.forecast_worker import drain_pending

UTC = timezone.utc
BASE = datetime(2024, 1, 1, tzinfo=UTC)
HONEST_ENGINES = {ENGINE_SHAP, ENGINE_LGB, ENGINE_PROXY, ENGINE_INSUFFICIENT}


def _series(count: int) -> Series:
    observations = tuple(
        Observation(
            occurred_at=BASE + timedelta(days=index),
            value=float(10 + index % 7),
            known_at=BASE + timedelta(days=index + 2),
            exogenous={"price": 1.0, "is_stockout": 0.0},
        )
        for index in range(count)
    )
    return Series(series_id="EXPL-SKU", observations=observations)


def _payload(series: Series) -> dict[str, Any]:
    return {
        "as_of": (series.observations[-1].occurred_at + timedelta(days=30)).isoformat(),
        "horizons": [1, 2, 4, 8],
        "series": [
            {
                "series_id": series.series_id,
                "level": series.level,
                "observations": [
                    {
                        "occurred_at": obs.occurred_at.isoformat(),
                        "value": obs.value,
                        "known_at": obs.known_at.isoformat() if obs.known_at else None,
                        "exogenous": dict(obs.exogenous),
                    }
                    for obs in series.observations
                ],
            }
        ],
    }


def _client() -> TestClient:
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, request_validation_exception_handler)
    app.include_router(router)
    return TestClient(app)


def _enqueue(client: TestClient, payload: dict[str, Any]) -> str:
    created = client.post("/v1/forecast/runs", json=payload)
    assert created.status_code == 202
    return str(created.json()["data"]["run_id"])


def _detail(client: TestClient, run_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    response = client.get(f"/v1/forecast/{run_id}/detail", params={"as_of": payload["as_of"]})
    assert response.status_code == 200
    return response.json()


def test_detail_injects_real_four_layer_explanation() -> None:
    """真实 POST → detail：data.explanation 存在且四层齐全、引擎诚实、无净损益。"""
    client = _client()
    payload = _payload(_series(420))
    run_id = _enqueue(client, payload)

    envelope = _detail(client, run_id, payload)
    assert envelope["code"] == "OK"
    data = envelope["data"]
    assert data["model_version"] in {"naive-v1", "statsforecast-v1", "lightgbm-v1"}
    assert data["snapshot_id"].startswith("snap-")
    assert data["frozen_at"] == payload["as_of"]

    bundle = data["explanation"]
    # 解释绑定的是同一 forecast_run（data.run_id）；API 侧 run_id 是任务 id，两者由 worker 区分。
    assert bundle["run_id"] == data["run_id"]
    assert bundle["model_version"] == data["model_version"]
    assert bundle["snapshot_id"] == data["snapshot_id"]
    assert bundle["frozen_at"] == data["frozen_at"]

    layers = bundle["explanation"]["layers"]
    assert [layer["layer"] for layer in layers] == [1, 2, 3, 4]
    assert all(layer["name"] for layer in layers)
    assert bundle["engine"] in HONEST_ENGINES
    if bundle["engine"] in {ENGINE_PROXY, ENGINE_INSUFFICIENT}:
        assert layers[1]["content"]["is_shap"] is False
    assert layers[3]["content"]["has_numeric"] is False
    assert bundle["explanation"]["causal_violations"] == 0

    serialized = json.dumps(bundle, ensure_ascii=False)
    for forbidden in ("net_profit", "净损益", "net_profit_ranking", "ROI"):
        assert forbidden not in serialized, f"解释区禁止出现 {forbidden}"


def test_detail_fail_closed_when_model_version_missing() -> None:
    """反向：人为删掉 model_version → detail 不注入（缺一即不硬凑）。"""
    client = _client()
    payload = _payload(_series(420))
    run_id = _enqueue(client, payload)

    drain_pending()
    task = get_task_queue().get(run_id)
    assert task is not None and task.result is not None
    task.result["data"].pop("model_version")

    data = _detail(client, run_id, payload)["data"]
    assert "explanation" not in data


def test_explanation_build_failure_does_not_block_detail(monkeypatch: Any) -> None:
    """解释构造抛错只记降级，detail 主响应仍为 code=OK。"""

    def _boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("解释构造故障注入")

    monkeypatch.setattr("backend.app.api.v1.forecast.ExplanationService.build", _boom)
    client = _client()
    payload = _payload(_series(420))
    run_id = _enqueue(client, payload)

    envelope = _detail(client, run_id, payload)
    assert envelope["code"] == "OK"
    data = envelope["data"]
    assert "explanation" not in data
    assert any(event.get("explanation") == "build_failed" for event in data["degradation_events"])


def test_snapshot_id_stable_across_runs_of_same_input() -> None:
    """输入快照按内容派生：同输入重跑稳定，run_id 不同（golden 指纹可复现）。"""
    series = _series(420)
    as_of = series.observations[-1].occurred_at + timedelta(days=30)
    request = ForecastRequest(as_of=as_of, horizons=(1, 2, 4, 8), series=(series,))
    first = ForecastOrchestrator().run(request)
    second = ForecastOrchestrator().run(request)
    assert first.run_id != second.run_id
    assert first.snapshot_id == second.snapshot_id
    assert first.snapshot_id.startswith("snap-")
