"""R2 接缝验收：detail/latest 的 references[] 带真实来源字段，前端契约与后端 as_dict 逐键对齐。

真跑命令：python -m pytest backend/tests/acceptance/test_r2_seam.py -v
权威依据：《T99全局验收报告》§4.3 / 《促销与新品-技术方案》§2.2。
可证伪判据：
- B 档 detail / latest 的 references[] 含 source_mark / source_note / convergence / source_grade；
- 来源四项、收敛、自身可信度取自真实服务输出，不是界面 mock；
- 前端 ConvergenceState 与后端 as_dict() 逐键一致（扁平 step，无 steps[] / 顶层 own_credibility）；
- A / C 档行为不变：没有 references，不注入任何来源字段。
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

from backend.app.api.v1.forecast import router
from backend.app.infra.task_queue import InMemoryTaskQueue
from backend.app.main import request_validation_exception_handler
from backend.app.services.demand_sensing.borrow_history import (
    EnrichedReference,
    SourceNote,
)
from backend.app.services.demand_sensing.convergence import ConvergenceState
from backend.app.services.forecast_orchestrator import _BACKTEST_POINT_CACHE

UTC = timezone.utc
BASE = datetime(2023, 1, 2, tzinfo=UTC)
HORIZONS = [1, 2, 4, 8]
AS_OF_B = (BASE + timedelta(days=124)).isoformat()
AS_OF_C = (BASE + timedelta(days=26)).isoformat()
SEAM_KEYS = ("source_mark", "source_note", "convergence", "source_grade")
REPO_ROOT = Path(__file__).resolve().parents[3]
FRONTEND_TYPES = REPO_ROOT / "frontend" / "src" / "components" / "forecast" / "referenceTypes.ts"


@pytest.fixture(autouse=True)
def _clear_cache() -> None:
    _BACKTEST_POINT_CACHE.clear()


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    fresh = InMemoryTaskQueue()
    monkeypatch.setattr("backend.app.api.v1.forecast.get_task_queue", lambda: fresh)
    monkeypatch.setattr("backend.app.workers.forecast_worker.get_task_queue", lambda: fresh)
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, request_validation_exception_handler)
    app.include_router(router)
    return TestClient(app)


def _observation(day: int, value: float, *, with_price: bool = True) -> dict[str, Any]:
    moment = BASE + timedelta(days=day)
    row: dict[str, Any] = {
        "occurred_at": moment.isoformat(),
        "value": value,
        "known_at": moment.isoformat(),
    }
    if with_price:
        row["exogenous"] = {"price": 18.4}
    return row


def _payload(days: int, as_of: str, *, step_days: int = 1) -> dict[str, Any]:
    observations = [
        _observation(day * step_days, 1000.0 if day % 7 == 0 else 0.0)
        for day in range(days)
    ]
    return {
        "as_of": as_of,
        "horizons": HORIZONS,
        "series": [
            {
                "series_id": "R2-SEAM-SKU",
                "group_id": "G1",
                "level": "base",
                "observations": observations,
            }
        ],
    }


def _post_run(client: TestClient, payload: dict[str, Any]) -> str:
    created = client.post("/v1/forecast/runs", json=payload)
    assert created.status_code == 202, created.text
    return str(created.json()["data"]["run_id"])


def test_detail_b_references_carry_real_source_fields(client: TestClient) -> None:
    """B 档 detail：每条 references[] 都带四项接缝字段，且来自真实服务而非 mock。"""
    run_id = _post_run(client, _payload(119, AS_OF_B))
    response = client.get(f"/v1/forecast/{run_id}/detail", params={"as_of": AS_OF_B})
    assert response.status_code == 200, response.text
    envelope = response.json()
    assert envelope["code"] == "OK"
    data = envelope["data"]
    refs = data["references"]
    assert refs
    for ref in refs:
        for key in SEAM_KEYS:
            assert key in ref, f"缺接缝字段：{key}"
        assert ref["source_mark"] in ("借历史", "仅自身")
        assert ref["convergence"]["step"] == 0  # 本次无相似品候选，诚实退回仅自身档
        assert ref["convergence"]["source_mark"] == ref["source_mark"]
        assert "own_credibility" in ref["source_note"]["similarity_basis"]
        assert ref["source_grade"] == ref["source_note"]["source_grade"]
        assert ref["watermark"] == "参考值"
        # 真实模型点未被接缝改写，仍是 B 档参考值。
        assert ref["reference_point"] is not None
        assert ref["evidence_grade"] == "人工假设"


def test_latest_b_references_match_detail_and_carry_source_fields(client: TestClient) -> None:
    """latest 与 detail 同构，且 references[] 同样带真实来源字段。"""
    task_id = _post_run(client, _payload(119, AS_OF_B))
    latest = client.get("/v1/forecast/latest", params={"as_of": AS_OF_B})
    assert latest.status_code == 200, latest.text
    envelope = latest.json()
    assert envelope["code"] == "OK"
    for ref in envelope["data"]["references"]:
        for key in SEAM_KEYS:
            assert key in ref
    # 重复读取幂等：detail 不重复注入、也不改变任何字段。
    detail = client.get(f"/v1/forecast/{task_id}/detail", params={"as_of": AS_OF_B})
    assert detail.status_code == 200
    assert detail.json() == envelope


def test_c_tier_has_no_reference_and_no_source_fields(client: TestClient) -> None:
    """C 档行为不变：references 为空，没有任何来源字段或数字位。"""
    run_id = _post_run(client, _payload(3, AS_OF_C, step_days=7))
    response = client.get(f"/v1/forecast/{run_id}/detail", params={"as_of": AS_OF_C})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["min_history_rejected"] is True
    assert data["references"] == []
    assert all(point["point"] is None for point in data["points"])


def _ts_interface_fields(source: str, name: str) -> set[str]:
    """解析 TypeScript interface 的字段名；注释 / 空行不计入。"""
    match = re.search(rf"export interface {name} \{{(.*?)\n\}}", source, re.S)
    assert match is not None, f"前端未定义 interface {name}"
    fields: set[str] = set()
    for line in match.group(1).splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(("//", "/*", "*")):
            continue
        field = re.match(r"([A-Za-z_][A-Za-z0-9_]*)\??:", stripped)
        if field:
            fields.add(field.group(1))
    return fields


def test_frontend_convergence_type_matches_backend_flat_contract() -> None:
    """前端 ConvergenceState 与后端 as_dict() 逐键一致：扁平 step，无 steps[]。"""
    source = FRONTEND_TYPES.read_text(encoding="utf-8")
    frontend = _ts_interface_fields(source, "ConvergenceState")
    backend = set(
        ConvergenceState(
            source_mark="仅自身",
            borrow_weight=0.0,
            own_weight=1.0,
            step=0,
            own_sample_size=120,
        ).as_dict()
    )
    assert frontend == backend, f"前端={sorted(frontend)} 后端={sorted(backend)}"
    assert "steps" not in frontend
    assert "own_credibility" not in frontend


def test_frontend_source_types_are_backend_subsets() -> None:
    """前端 SourceNote / EnrichedReference 字段都能在后端 as_dict() 找到对应。"""
    source = FRONTEND_TYPES.read_text(encoding="utf-8")
    note = SourceNote(
        similar_items=(),
        similarity_basis={},
        borrowed_interval=(),
        synthesis_method="",
        source_grade="",
    )
    convergence = ConvergenceState(
        source_mark="仅自身",
        borrow_weight=0.0,
        own_weight=1.0,
        step=0,
        own_sample_size=0,
    )
    enriched = EnrichedReference(
        series_id="x",
        tier="B",
        source_mark="仅自身",
        reference_point=None,
        reason="",
        upgrade_condition="",
        evidence_grade="",
        source_note=note,
        convergence=convergence,
    )
    assert _ts_interface_fields(source, "SourceNote") <= set(note.as_dict())
    # source_grade / horizon 是 detail 层为前端补的便捷字段，其余必须与后端同键。
    assert _ts_interface_fields(source, "EnrichedReference") <= set(enriched.as_dict()) | {
        "source_grade",
        "horizon",
    }
    assert "own_credibility" not in _ts_interface_fields(source, "EnrichedReference")


def test_similarity_basis_uses_recursive_serializer() -> None:
    """P2：嵌套相似度依据走递归序列化，禁止 [object Object] 直接拼接。"""
    source = FRONTEND_TYPES.read_text(encoding="utf-8")
    assert "export function formatBasisValue" in source
    assert "formatBasisValue(value)" in source
    assert "`${name}：${value}`" not in source
