"""F-T03 验收：滚动需求感知（施工图纸-终版.md §16.2.4 / 实施方案 F-T03）。

真跑方式：
    python -m pytest backend/tests/acceptance/test_demand_sensing.py -v -s

覆盖：有观测时曲线确实变化（打印真实数字）、无观测证据不足、未来 known_at 不进修正、
窗口外观测不进修正、符号翻转不出单值、同批次冻结、幂等、CSV 真读、API 强校验与状态口。
"""

from __future__ import annotations

import uuid
from collections.abc import Generator
from datetime import date, datetime, timezone
from typing import cast

import pytest
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.app.core.contracts.requests import LEAK_GUARD_VIOLATION, violation_codes
from backend.app.services.demand_sensing.api import get_repository, router
from backend.app.services.demand_sensing.calculator import (
    CurvePoint,
    DemandSignal,
    adjust_forecast,
)
from backend.app.services.demand_sensing.service import (
    EVIDENCE_INSUFFICIENT,
    CsvDemoRepository,
    DemandSignalRepository,
    SenseLedger,
    run_sensing,
)

UTC = timezone.utc
ORIGIN = date(2025, 7, 13)
AS_OF = datetime(2025, 7, 16, tzinfo=UTC)
TENANT = "22222222-2222-2222-2222-222222222222"
BEFORE: tuple[CurvePoint, ...] = (
    CurvePoint(horizon=1, point=12.0),
    CurvePoint(horizon=2, point=14.0),
    CurvePoint(horizon=4, point=18.0),
    CurvePoint(horizon=8, point=22.0),
)


def signal(day: int, value: float, known_day: int) -> DemandSignal:
    return DemandSignal(
        occurred_at=datetime(2025, 7, day, tzinfo=UTC),
        value=value,
        known_at=datetime(2025, 7, known_day, tzinfo=UTC),
    )


class FakeRepository:
    def __init__(self, signals: tuple[DemandSignal, ...] = ()) -> None:
        self._signals = signals

    def get_early_signals(
        self,
        sku_id: str,
        *,
        location_id: str,
        origin_date: date,
        as_of: datetime,
    ) -> tuple[DemandSignal, ...]:
        del sku_id, location_id, origin_date, as_of
        return self._signals


def call_sensing(
    signals: tuple[DemandSignal, ...] = (),
    *,
    before: tuple[CurvePoint, ...] = BEFORE,
    ledger: SenseLedger | None = None,
    repo: DemandSignalRepository | None = None,
    run_ref: str = "run-baseline-001",
) -> dict[str, object]:
    return run_sensing(
        repo or FakeRepository(signals),
        tenant_id=TENANT,
        forecast_run_ref=run_ref,
        origin_date=ORIGIN,
        as_of=AS_OF,
        sku_id="222",
        signal_source="早期销售",
        before_curve=before,
        ledger=ledger or SenseLedger(),
    )


# ── 算法层 ─────────────────────────────────────────────────────────────────


def test_adjust_changes_curve_with_real_numbers() -> None:
    """真跑：构造两条早期销售观测，修正前后必须是两个不同的真实数字。"""
    signals = (signal(14, 15.0, 16), signal(15, 16.0, 16))  # 同属第 1 周，均值 15.5
    computation = adjust_forecast(BEFORE, origin_date=ORIGIN, signals=signals, as_of=AS_OF)
    after = computation.after_curve()
    assert after is not None
    assert computation.used_observation_count == 2
    assert computation.adjustment_magnitude is not None

    before_map = {point.horizon: point.point for point in BEFORE}
    after_map = {point.horizon: point.point for point in after}
    assert after_map != before_map
    assert after_map[1] == pytest.approx(12.0 + 0.8 * 3.5)  # 14.8
    assert after_map[2] == pytest.approx(14.0 + 0.8 * 3.5 * 0.5)  # 15.4
    assert after_map[4] == pytest.approx(18.0 + 0.8 * 3.5 * 0.125)  # 18.35
    assert before_map[8] is not None and after_map[8] is not None
    assert after_map[8] > before_map[8]  # 远端影响衰减但不为零
    print("\n[F-T03 真实数字] 修正前:", before_map)
    print("[F-T03 真实数字] 修正后:", after_map)
    print("[F-T03 真实数字] 平均修正幅度:", computation.adjustment_magnitude)


def test_no_new_observation_is_insufficient() -> None:
    """无新观测：verdict=证据不足、after_curve=null、明说今日无新观测。"""
    envelope = call_sensing(())
    assert envelope["code"] == EVIDENCE_INSUFFICIENT
    data = cast(dict[str, object], envelope["data"])
    assert data["verdict"] == "证据不足"
    assert data["state"] == "证据不足"
    assert data["after_curve"] is None
    assert data["used_observation_count"] == 0
    assert "今日无新观测" in str(data["reason"])
    assert "今日无新观测" in str(envelope["message"])


def test_future_known_at_never_enters_adjustment() -> None:
    """防泄漏：known_at > as_of 的观测被丢弃，且不改变修正结果。"""
    future = signal(14, 999.0, 17)  # 7/17 才可知，7/16 不得使用
    visible = signal(15, 16.0, 16)
    leaky = adjust_forecast(BEFORE, origin_date=ORIGIN, signals=(future, visible), as_of=AS_OF)
    clean = adjust_forecast(BEFORE, origin_date=ORIGIN, signals=(visible,), as_of=AS_OF)
    assert leaky.filtered_future_count == 1
    assert leaky.used_observation_count == 1
    assert leaky.after_curve() == clean.after_curve()
    assert all(item.before is not None for item in leaky.adjustments)


def test_out_of_window_and_naive_signals_excluded() -> None:
    """窗口外（含起点当天）与 naive 时间的观测都不进修正。"""
    old = signal(13, 999.0, 16)  # 预测起点当天不算新销售
    naive = DemandSignal(
        occurred_at=datetime(2025, 7, 15), value=999.0, known_at=datetime(2025, 7, 16)
    )
    computation = adjust_forecast(
        BEFORE, origin_date=ORIGIN, signals=(old, naive), as_of=AS_OF
    )
    assert computation.used_observation_count == 0
    assert computation.after_curve() is None


def test_sign_flip_returns_insufficient_without_single_value() -> None:
    """符号翻转（脏数据把正预测修成非正）→ 证据不足，不给修正后单值。"""
    before = (CurvePoint(horizon=1, point=2.0),)
    bad = signal(14, -1.0, 16)
    computation = adjust_forecast(before, origin_date=ORIGIN, signals=(bad,), as_of=AS_OF)
    assert computation.sign_flip is True
    assert computation.after_curve() is None
    envelope = call_sensing((bad,), before=before)
    assert cast(dict[str, object], envelope["data"])["after_curve"] is None


def test_alpha_beta_bounds_rejected() -> None:
    with pytest.raises(ValueError):
        adjust_forecast(
            BEFORE,
            origin_date=ORIGIN,
            signals=(signal(14, 15.0, 16),),
            as_of=AS_OF,
            beta=1.2,
        )


# ── 编排层 ─────────────────────────────────────────────────────────────────


def test_run_sensing_idempotent_and_frozen_baseline() -> None:
    """同批次同日幂等；修正只追加新 run，原 before 曲线与协议引用逐字保留。"""
    ledger = SenseLedger()
    signals = (signal(14, 15.0, 16), signal(15, 16.0, 16))
    first = cast(
        dict[str, object],
        call_sensing(signals, ledger=ledger, run_ref="run-frozen-001")["data"],
    )
    second = cast(
        dict[str, object],
        call_sensing(signals, ledger=ledger, run_ref="run-frozen-001")["data"],
    )
    assert first["sense_run_id"] == second["sense_run_id"]
    assert first["before_curve"] == [
        {"horizon": point.horizon, "point": point.point} for point in BEFORE
    ]
    assert first["protocol_ref"] == "frozen:run-frozen-001:2025-07-13"
    assert first["state"] == "已发布"
    assert first["impact_direction"] == "不可判定"  # 无实证分布，不给方向结论
    assert first["distribution_ref"] is None
    assert first["after_curve"] is not None
    assert len(ledger._records) == 1


def test_csv_repository_reads_real_early_signals() -> None:
    """真 CSV：从扩展版演示数据读早期销售，不做假数。"""
    repo = CsvDemoRepository()
    signals = repo.get_early_signals(
        "222",
        location_id="LOC-274",
        origin_date=date(2023, 6, 5),
        as_of=datetime(2023, 7, 10, tzinfo=UTC),
    )
    assert signals
    assert all(item.occurred_at.date() > date(2023, 6, 5) for item in signals)
    assert all(item.occurred_at.date() <= date(2023, 7, 10) for item in signals)
    assert all(item.known_at.date() <= date(2023, 7, 10) for item in signals)


# ── API 层（独立 app，不改 main.py） ────────────────────────────────────────

app = FastAPI()
app.include_router(router)


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """复刻 main.py 的 422 处理器，使路由级测试与装配后行为一致。"""
    del request
    codes = violation_codes(cast(ValidationError, exc))
    code = next(
        (item for item in codes if item in {LEAK_GUARD_VIOLATION, "extra_forbidden"}),
        codes[0] if codes else "VALIDATION_ERROR",
    )
    return JSONResponse(
        status_code=422, content={"code": code, "data": None, "message": ""}
    )


@pytest.fixture
def client() -> Generator[TestClient, None, None]:
    app.dependency_overrides[get_repository] = lambda: FakeRepository(
        (signal(14, 15.0, 16), signal(15, 16.0, 16))
    )
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def payload(run_ref: str) -> dict[str, object]:
    return {
        "forecast_run_ref": run_ref,
        "origin_date": ORIGIN.isoformat(),
        "as_of": AS_OF.isoformat(),
        "sku_id": "222",
        "signal_source": "早期销售",
        "before_curve": [{"horizon": p.horizon, "point": p.point} for p in BEFORE],
        "signals": [
            {"occurred_at": datetime(2025, 7, day, tzinfo=UTC).isoformat(),
             "value": value, "known_at": datetime(2025, 7, 16, tzinfo=UTC).isoformat()}
            for day, value in ((14, 15.0), (15, 16.0))
        ],
    }


def test_api_adjust_status_comparison(client: TestClient) -> None:
    run_ref = f"run-api-{uuid.uuid4().hex[:8]}"
    response = client.post(
        "/v1/demand-sensing/adjust",
        json=payload(run_ref),
        headers={"X-Tenant-Id": TENANT},
    )
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"code", "data", "message"}
    assert body["code"] == "OK"
    data = body["data"]
    assert data["verdict"] == "通过"
    assert data["after_curve"] is not None
    assert data["used_observation_count"] == 2
    sense_run_id = data["sense_run_id"]

    status = client.get(
        "/v1/demand-sensing/status",
        params={"as_of": AS_OF.isoformat(), "forecast_run_ref": run_ref},
        headers={"X-Tenant-Id": TENANT},
    )
    assert status.status_code == 200
    assert status.json()["data"]["has_run"] is True
    assert status.json()["data"]["last_updated_at"]

    comparison = client.get(
        "/v1/demand-sensing/comparison",
        params={"sense_run_id": sense_run_id, "as_of": AS_OF.isoformat()},
        headers={"X-Tenant-Id": TENANT},
    )
    assert comparison.status_code == 200
    assert comparison.json()["data"]["after_curve"] is not None


def test_api_missing_as_of_422(client: TestClient) -> None:
    body = payload("run-missing-asof")
    body.pop("as_of")
    response = client.post(
        "/v1/demand-sensing/adjust", json=body, headers={"X-Tenant-Id": TENANT}
    )
    assert response.status_code == 422
    assert response.json()["code"] == LEAK_GUARD_VIOLATION


def test_api_naive_as_of_422(client: TestClient) -> None:
    body = payload("run-naive-asof")
    body["as_of"] = "2025-07-16T00:00:00"  # naive，禁止
    response = client.post(
        "/v1/demand-sensing/adjust", json=body, headers={"X-Tenant-Id": TENANT}
    )
    assert response.status_code == 422
    assert response.json()["code"] == LEAK_GUARD_VIOLATION


def test_api_tenant_id_forbidden(client: TestClient) -> None:
    body = payload("run-tenant-forbidden")
    body["tenant_id"] = TENANT
    response = client.post(
        "/v1/demand-sensing/adjust", json=body, headers={"X-Tenant-Id": TENANT}
    )
    assert response.status_code == 422
    assert response.json()["code"] == "extra_forbidden"
