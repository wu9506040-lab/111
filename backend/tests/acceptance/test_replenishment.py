"""F-T01 验收：五字段补丁 + 备货建议算法 + migration 011（施工图纸第 16 章）。

真跑方式：
    python -m pytest backend/tests/acceptance/test_replenishment.py -v

覆盖：算法数字来自公式（非写死）、字段缺失证据不足、服务水平非法被拒、
append-only 审计、模拟水印、as_of 强校验、CSV 确定性、真库 migration 幂等与约束。
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import cast

import pytest
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.app.core.contracts.requests import LEAK_GUARD_VIOLATION, violation_codes
from backend.app.services.replenishment.api import get_repository, router
from backend.app.services.replenishment.calculator import (
    compute_advice,
    normal_quantile,
)
from backend.app.services.replenishment.service import (
    EVIDENCE_INSUFFICIENT,
    REPL_AUTO_WRITE_REJECTED,
    REPL_POLICY_MISSING,
    REPL_SERVICE_LEVEL_INVALID,
    AdviceLedger,
    ForecastWindow,
    InventorySnapshot,
    Policy,
    ReplenishmentError,
    build_advice,
    confirm_advice,
)
from conftest import close_pg_session, psql as shared_psql  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = PROJECT_ROOT / "poC数据" / "生成演示数据.py"
DATA_DIR = PROJECT_ROOT / "poC数据"
BASE_CSV = DATA_DIR / "PoC演示数据-真实底座加模拟补丁.csv"
EXT_CSV = DATA_DIR / "PoC演示数据-业务闭环扩展版.csv"
MIGRATION = PROJECT_ROOT / "backend" / "db" / "migrations" / "011_business_closure.sql"
UTC = timezone.utc
AS_OF = datetime(2025, 7, 13, tzinfo=UTC)
TENANT = "22222222-2222-2222-2222-222222222222"

NEW_FIELDS = (
    "on_hand_qty", "lead_time_days", "service_level_target", "stockout_days", "backlog_qty"
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fake_policy(**overrides: object) -> Policy:
    values: dict[str, object] = {
        "policy_id": uuid.UUID("11111111-1111-1111-1111-111111111111"),
        "sku_id": "SKU-TEST",
        "location_id": "LOC-274",
        "lead_time_days": 7,
        "service_level_target": 0.95,
        "policy_version": 1,
        "evidence_grade": "人工假设",
        "simulation_flag": True,
        "known_at": AS_OF - timedelta(days=1),
    }
    values.update(overrides)
    return Policy(**cast(dict, values))


def fake_inventory(**overrides: object) -> InventorySnapshot:
    values: dict[str, object] = {
        "sku_id": "SKU-TEST",
        "location_id": "LOC-274",
        "on_hand_qty": 4.0,
        "unit": "箱",
        "stockout_days": 5,
        "backlog_qty": 1.2,
        "evidence_grade": "人工假设",
        "simulation_flag": True,
        "known_at": AS_OF - timedelta(days=1),
    }
    values.update(overrides)
    return InventorySnapshot(**cast(dict, values))


def fake_forecast(**overrides: object) -> ForecastWindow:
    values: dict[str, object] = {
        "run_ref": uuid.UUID("44444444-4444-4444-4444-444444444444"),
        "sku_id": "SKU-TEST",
        "location_id": "LOC-274",
        "demand_lead_window": 10.0,
        "demand_std_daily": 0.5,
        "actual_basis": "严格",
        "observed_days": 28,
        "known_at": AS_OF - timedelta(days=1),
    }
    values.update(overrides)
    return ForecastWindow(**cast(dict, values))


class FakeRepository:
    """可控数据源：显式把某个字段置 None 以验证「证据不足」。"""

    def __init__(
        self,
        policy: Policy | None = None,
        inventory: InventorySnapshot | None = None,
        forecast: ForecastWindow | None = None,
    ) -> None:
        self.policy = policy or fake_policy()
        self.inventory = inventory
        self.forecast = forecast

    def get_policy(self, sku_id: str, location_id: str, as_of: datetime) -> Policy | None:
        del sku_id, location_id, as_of
        return self.policy

    def get_inventory(
        self, sku_id: str, location_id: str, as_of: datetime
    ) -> InventorySnapshot | None:
        del sku_id, location_id, as_of
        return self.inventory

    def get_forecast(
        self, sku_id: str, location_id: str, as_of: datetime, lead_time_days: int
    ) -> ForecastWindow | None:
        del sku_id, location_id, as_of, lead_time_days
        return self.forecast


# ── 1. 算法：z 值按服务水平查分位数，不写死常量 ──────────────────────────────────
def test_normal_quantile_matches_scipy() -> None:
    scipy_stats = pytest.importorskip("scipy.stats")
    for p in (0.90, 0.925, 0.95, 0.975, 0.98):
        assert normal_quantile(p) == pytest.approx(float(scipy_stats.norm.ppf(p)), abs=1e-7)


@pytest.mark.parametrize("p", [0.0, 1.0, -0.1, 1.2])
def test_normal_quantile_rejects_invalid(p: float) -> None:
    with pytest.raises(ValueError):
        normal_quantile(p)


def test_advice_interval_is_computed_not_hardcoded() -> None:
    """独立用 scipy 重算同一公式，证明建议数字来自算法。"""
    scipy_stats = pytest.importorskip("scipy.stats")
    service, std, lead, demand, on_hand = 0.95, 0.5, 7, 10.0, 4.0
    result = compute_advice(
        service_level_target=service,
        demand_std_daily=std,
        lead_time_days=lead,
        forecast_demand_lead_window=demand,
        on_hand_qty=on_hand,
    )
    z = float(scipy_stats.norm.ppf(service))
    safety_stock = z * std * lead**0.5
    reorder_point = demand + safety_stock
    assert result.z == pytest.approx(z, abs=1e-7)
    assert result.safety_stock_qty == pytest.approx(safety_stock, abs=1e-7)
    assert result.reorder_point_qty == pytest.approx(reorder_point, abs=1e-7)
    assert result.suggested_qty_low == pytest.approx(reorder_point - on_hand, abs=1e-7)
    assert result.suggested_qty_high == pytest.approx(
        reorder_point + safety_stock * 0.5, abs=1e-7
    )
    # 服务水平提高 → z 与建议上界单调上升（不是常量表）。
    higher = compute_advice(
        service_level_target=0.99,
        demand_std_daily=std,
        lead_time_days=lead,
        forecast_demand_lead_window=demand,
        on_hand_qty=on_hand,
    )
    assert higher.suggested_qty_high > result.suggested_qty_high


# ── 2. 证据不足：字段缺失不编建议 ───────────────────────────────────────────────
def test_missing_inventory_returns_insufficient_evidence() -> None:
    repo = FakeRepository(inventory=None, forecast=fake_forecast())
    result = build_advice(
        repo, tenant_id=TENANT, sku_id="SKU-TEST", as_of=AS_OF,
        ledger=AdviceLedger(),
    )
    assert result["code"] == EVIDENCE_INSUFFICIENT
    data = cast(dict[str, object], result["data"])
    assert data["verdict"] == "证据不足"
    assert data["suggested_qty_low"] is None
    assert data["suggested_qty_high"] is None
    assert "on_hand_qty" in cast(list[str], data["missing_fields"])


def test_missing_forecast_returns_insufficient_evidence() -> None:
    repo = FakeRepository(inventory=fake_inventory(), forecast=None)
    result = build_advice(
        repo, tenant_id=TENANT, sku_id="SKU-TEST", as_of=AS_OF,
        ledger=AdviceLedger(),
    )
    assert result["code"] == EVIDENCE_INSUFFICIENT
    data = cast(dict[str, object], result["data"])
    assert "demand_std_daily" in cast(list[str], data["missing_fields"])


def test_missing_policy_raises_authoritative_code() -> None:
    repo = FakeRepository()
    repo.policy = None  # type: ignore[assignment]
    with pytest.raises(ReplenishmentError) as exc:
        build_advice(repo, tenant_id=TENANT, sku_id="SKU-TEST", as_of=AS_OF)
    assert exc.value.code == REPL_POLICY_MISSING


# ── 3. 非法服务水平 / 提前期被拒 ────────────────────────────────────────────────
@pytest.mark.parametrize("bad_service", [0.0, 1.0, 1.2, -0.1])
def test_invalid_service_level_rejected(bad_service: float) -> None:
    repo = FakeRepository(policy=fake_policy(service_level_target=bad_service))
    with pytest.raises(ReplenishmentError) as exc:
        build_advice(repo, tenant_id=TENANT, sku_id="SKU-TEST", as_of=AS_OF)
    assert exc.value.code == REPL_SERVICE_LEVEL_INVALID


def test_negative_lead_time_rejected() -> None:
    repo = FakeRepository(policy=fake_policy(lead_time_days=-1))
    with pytest.raises(ReplenishmentError) as exc:
        build_advice(repo, tenant_id=TENANT, sku_id="SKU-TEST", as_of=AS_OF)
    assert exc.value.code == REPL_SERVICE_LEVEL_INVALID


# ── 4. 模拟水印 + 建议/确认 append-only ─────────────────────────────────────────
def test_simulation_watermark_and_evidence_grade() -> None:
    repo = FakeRepository(inventory=fake_inventory(), forecast=fake_forecast())
    ledger = AdviceLedger()
    result = build_advice(
        repo, tenant_id=TENANT, sku_id="SKU-TEST", as_of=AS_OF, ledger=ledger
    )
    assert result["code"] == "OK"
    data = cast(dict[str, object], result["data"])
    assert data["simulation_flag"] is True
    assert data["evidence_grade"] in {"实证", "品类默认", "人工假设"}
    assert data["unit"] == "箱"
    assert "auto_execute" not in data


def test_append_only_confirmation_audit() -> None:
    ledger = AdviceLedger()
    repo = FakeRepository(inventory=fake_inventory(), forecast=fake_forecast())
    first = cast(dict[str, object], build_advice(
        repo, tenant_id=TENANT, sku_id="SKU-TEST", as_of=AS_OF, ledger=ledger
    )["data"])
    advice_id = str(first["advice_id"])
    assert first["state"] == "待确认"

    with pytest.raises(ReplenishmentError) as missing:
        confirm_advice(
            advice_id, decision="确认", confirmation_ref=None,
            reason_code="人工确认", as_of=AS_OF, ledger=ledger,
        )
    assert missing.value.code == "CONFIRMATION_MISSING"

    confirmed = confirm_advice(
        advice_id, decision="确认", confirmation_ref="CONF-20261202-001",
        reason_code="人工确认", as_of=AS_OF + timedelta(hours=1), ledger=ledger,
    )
    data = cast(dict[str, object], confirmed["data"])
    assert data["state"] == "已确认"
    assert data["confirmation_ref"] == "CONF-20261202-001"
    assert data["supersedes"] == advice_id
    # 原行不可覆盖：台账只追加，旧行仍是待确认。
    assert len(ledger.list()) == 2
    original = ledger.get(advice_id)
    assert original is not None and original.state == "待确认"
    assert original.confirmation_ref is None


# ── 5. API：as_of 强校验 / 自动写回拒绝 / GET policy ────────────────────────────
app = FastAPI()
app.include_router(router)


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """复刻 main.py 的 422 处理器，使路由级测试与装配后行为一致。"""
    del request
    codes = violation_codes(cast(ValidationError, exc))
    code = next((item for item in codes if item in {LEAK_GUARD_VIOLATION, "extra_forbidden"}),
                codes[0] if codes else "VALIDATION_ERROR")
    return JSONResponse(status_code=422, content={"code": code, "data": None, "message": ""})


@pytest.fixture
def client() -> TestClient:
    app.dependency_overrides[get_repository] = lambda: FakeRepository(
        inventory=fake_inventory(), forecast=fake_forecast()
    )
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def test_api_missing_as_of_422(client: TestClient) -> None:
    response = client.post(
        "/v1/replenishment/advice",
        json={"sku_id": "SKU-TEST"},
        headers={"X-Tenant-Id": TENANT},
    )
    assert response.status_code == 422
    assert response.json()["code"] == LEAK_GUARD_VIOLATION


def test_api_naive_as_of_422(client: TestClient) -> None:
    response = client.post(
        "/v1/replenishment/advice",
        json={"sku_id": "SKU-TEST", "as_of": "2025-07-13T00:00:00"},
        headers={"X-Tenant-Id": TENANT},
    )
    assert response.status_code == 422
    assert response.json()["code"] == LEAK_GUARD_VIOLATION


def test_api_auto_write_rejected_409(client: TestClient) -> None:
    response = client.post(
        "/v1/replenishment/advice",
        json={"sku_id": "SKU-TEST", "as_of": "2025-07-13T00:00:00Z", "auto_execute": True},
        headers={"X-Tenant-Id": TENANT},
    )
    assert response.status_code == 409
    assert response.json()["code"] == REPL_AUTO_WRITE_REJECTED


def test_api_advice_and_policy(client: TestClient) -> None:
    response = client.post(
        "/v1/replenishment/advice",
        json={"sku_id": "SKU-TEST", "as_of": "2025-07-13T00:00:00Z"},
        headers={"X-Tenant-Id": TENANT},
    )
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"code", "data", "message"}
    assert body["code"] == "OK"
    assert body["data"]["suggested_qty_high"] > body["data"]["suggested_qty_low"]

    policy = client.get(
        "/v1/replenishment/policy",
        params={"sku_id": "SKU-TEST", "as_of": "2025-07-13T00:00:00Z"},
        headers={"X-Tenant-Id": TENANT},
    )
    assert policy.status_code == 200
    assert policy.json()["data"]["lead_time_days"] == 7


# ── 6. CSV 重生成确定性 + 原 34 列不丢 ───────────────────────────────────────────
@pytest.fixture(scope="module")
def generated_csvs(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    outputs = []
    for suffix in ("a", "b"):
        out_dir = tmp_path_factory.mktemp(f"ft01_gen_{suffix}")
        completed = subprocess.run(
            [sys.executable, str(SCRIPT), "--data-dir", str(DATA_DIR), "--out-dir", str(out_dir)],
            capture_output=True, text=True, check=False,
        )
        assert completed.returncode == 0, completed.stderr
        outputs.append(out_dir)
    return outputs[0] / EXT_CSV.name, outputs[1] / EXT_CSV.name


def test_csv_regeneration_is_deterministic(generated_csvs: tuple[Path, Path]) -> None:
    first, second = generated_csvs
    assert sha256(first) == sha256(second)
    assert sha256(BASE_CSV) == sha256(first.parent / BASE_CSV.name)


def test_csv_keeps_34_columns_and_adds_5_fields(generated_csvs: tuple[Path, Path]) -> None:
    import pandas as pd

    base = pd.read_csv(generated_csvs[0].parent / BASE_CSV.name)
    ext = pd.read_csv(generated_csvs[0])
    assert list(ext.columns)[:34] == list(base.columns)
    assert len(base.columns) == 34
    assert len(ext.columns) == 40
    for field in NEW_FIELDS:
        assert field in ext.columns
        assert ext[field].notna().all()
    assert ext["replenishment_grade"].eq("模拟").all()
    assert ext.product_id.nunique() == 101
    span = (pd.to_datetime(ext.occurred_at).max() - pd.to_datetime(ext.occurred_at).min()).days
    assert span == 769
    assert ext.lead_time_days.min() >= 0
    assert ext.service_level_target.between(0, 1, inclusive="neither").all()
    assert ext.on_hand_qty.gt(0).all()

    # 既有 34 列导入器仍按 34 列契约工作，未被新字段破坏。
    from backend.scripts.import_demo_csv import load_rows

    columns, rows = load_rows(generated_csvs[0].parent / BASE_CSV.name)
    assert len(columns) == 34
    assert len(rows) == 37471


# ── 7. 真库验 migration 011：幂等 + 字段/RLS/索引/约束/append-only ────────────────
@pytest.mark.skipif(shutil.which("docker") is None, reason="需要 Docker PG16 容器")
def test_migration_011_real_db() -> None:
    db = "sft_ft01_accept"

    def psql(sql: str, database: str = db) -> tuple[int, str]:
        return shared_psql(sql, db=database)

    close_pg_session(db)
    assert psql(f"DROP DATABASE IF EXISTS {db}", "postgres")[0] == 0
    assert psql(f"CREATE DATABASE {db}", "postgres")[0] == 0
    try:
        sql = MIGRATION.read_text(encoding="utf-8")
        for attempt in (1, 2):
            rc, out = psql(sql)
            assert rc == 0, f"第 {attempt} 次迁移失败: {out}"

        rc, out = psql(
            "SELECT count(*) FROM information_schema.columns WHERE table_schema='public' "
            "AND table_name IN ('inventory_snapshot','replenishment_policy','replenishment_advice')"
        )
        assert rc == 0 and out.strip() == "50", out  # 18 + 15 + 17
        rc, out = psql(
            "SELECT count(*) FROM pg_class WHERE relrowsecurity AND relname IN "
            "('inventory_snapshot','replenishment_policy','replenishment_advice')"
        )
        assert rc == 0 and out.strip() == "3", out
        rc, out = psql(
            "SELECT count(*) FROM pg_indexes WHERE schemaname='public' AND indexname IN "
            "('idx_inv_snapshot_tenant_sku_loc_asof','idx_repl_policy_tenant_sku_loc_version',"
            "'idx_repl_advice_tenant_run_sku_state')"
        )
        assert rc == 0 and out.strip() == "3", out
        rc, out = psql(
            "SELECT count(*) FROM information_schema.columns WHERE table_name="
            "'replenishment_advice' AND column_name='auto_execute'"
        )
        assert rc == 0 and out.strip() == "0", out

        # CHECK 约束：非法服务水平 / 负提前期 / 无引用已确认 / 第四档证据等级。
        assert psql(
            "INSERT INTO replenishment_policy VALUES "
            "('11111111-1111-1111-1111-111111111112', '" + TENANT + "', 'S2', 'LOC-274', "
            "7, 1.0000, 7, 'm', 'm', 1, '人工假设', true, now(), now(), now())"
        )[0] != 0
        assert psql(
            "INSERT INTO replenishment_policy VALUES "
            "('11111111-1111-1111-1111-111111111113', '" + TENANT + "', 'S3', 'LOC-274', "
            "-1, 0.95, 7, 'm', 'm', 1, '人工假设', true, now(), now(), now())"
        )[0] != 0
        assert psql(
            "INSERT INTO replenishment_policy VALUES "
            "('11111111-1111-1111-1111-111111111111', '" + TENANT + "', 'S1', 'LOC-274', "
            "7, 0.95, 7, 'm', 'm', 1, '人工假设', true, now(), now(), now())"
        )[0] == 0
        assert psql(
            "INSERT INTO replenishment_advice VALUES "
            "('33333333-3333-3333-3333-333333333331', '" + TENANT + "', "
            "'44444444-4444-4444-4444-444444444444', "
            "'11111111-1111-1111-1111-111111111111', 'S1', 'LOC-274', 1, 2, 0.95, "
            "'严格', '人工假设', true, '已确认', NULL, now(), now(), now())"
        )[0] != 0
        assert psql(
            "INSERT INTO replenishment_advice VALUES "
            "('33333333-3333-3333-3333-333333333332', '" + TENANT + "', "
            "'44444444-4444-4444-4444-444444444444', "
            "'11111111-1111-1111-1111-111111111111', 'S1', 'LOC-274', 1, 2, 0.95, "
            "'严格', '模拟', true, '待确认', NULL, now(), now(), now())"
        )[0] != 0
        # 先落一条合法建议行，再验 append-only 触发闸（空表 UPDATE 不触发行级触发器）。
        assert psql(
            "INSERT INTO replenishment_advice VALUES "
            "('33333333-3333-3333-3333-333333333333', '" + TENANT + "', "
            "'44444444-4444-4444-4444-444444444444', "
            "'11111111-1111-1111-1111-111111111111', 'S1', 'LOC-274', 1, 2, 0.95, "
            "'严格', '人工假设', true, '待确认', NULL, now(), now(), now())"
        )[0] == 0
        assert psql("UPDATE replenishment_advice SET state='已确认'")[0] != 0
        assert psql("DELETE FROM replenishment_advice")[0] != 0
        rc, out = psql("SELECT count(*) FROM replenishment_advice")
        assert rc == 0 and out.strip() == "1", out
    finally:
        close_pg_session(db)
        psql(f"DROP DATABASE IF EXISTS {db}", "postgres")
