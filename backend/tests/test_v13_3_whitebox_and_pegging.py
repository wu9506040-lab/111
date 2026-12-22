from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(ROOT / "backend"))

from fastapi.testclient import TestClient
from app.db import security
from app.main import app


def _client() -> TestClient:
    return TestClient(app, headers={"X-Platform-Token": security.issue_session_token("U-ADMIN", "admin", "管理层")})


def test_v13_3_financial_whitebox_exact_reconciliation():
    client = _client()
    s = client.post("/api/v1/sandbox/start", json={"factory": "", "owner": "cfo"}).json()["data"]
    sid = s["session_id"]
    client.post(f"/api/v1/sandbox/{sid}/basket/items", json={"raw_input": "现在礼盒线故障了，不知道要修多久"})
    ev = client.post(f"/api/v1/sandbox/{sid}/basket/evaluate", json={}).json()["data"]

    for side in ("formal", "sandbox"):
        kpi = ev["comparison"][side]
        wb = kpi["financial_whitebox"]
        assert wb["horizon_label"] == "14 天排程净利"
        assert len(wb["order_breakdown"]) > 0
        recomputed = round(
            wb["revenue_yuan"]
            - wb["variable_cost_yuan"]
            - wb["setup_cip_loss_yuan"]
            - wb["overtime_cost_yuan"]
            - wb["downtime_loss_yuan"]
            - wb["late_penalty_yuan"],
            1,
        )
        assert abs(recomputed - wb["net_profit_yuan"]) <= 1.0
        assert round(wb["net_profit_yuan"] / 10000.0, 2) == kpi["net_profit_wan"]

    assert ev["comparison"]["sandbox"]["financial_whitebox"]["downtime_loss_yuan"] == 7200.0
    expected_delta = round(ev["comparison"]["sandbox"]["net_profit_wan"] - ev["comparison"]["formal"]["net_profit_wan"], 2)
    assert abs(ev["comparison"]["delta"]["net_profit_delta_wan"] - expected_delta) <= 0.01


def test_v13_3_work_order_pegging_trace_and_rescue_options():
    client = _client()
    r = client.get("/api/v1/aps/work-orders/MO-2612-012/pegging-trace?horizon_days=14")
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["found"] is True
    dp = data["demand_pegging"]
    assert dp["mo_id"] == "MO-2612-012"
    assert dp["sku_id"] == "SKU-1002"
    assert dp["plan_qty"] > 0

    causes = data["constraint_causes"]
    assert len(causes) >= 2
    assert any("QMS" in c["category"] or "M-021" in c["title"] for c in causes)

    options = data["rescue_options"]
    assert len(options) == 3
    opt_ids = {o["option_id"] for o in options}
    assert opt_ids == {"double_shift", "alt_line", "subcontract"}
    assert all(isinstance(o["extra_cost_yuan"], (int, float)) for o in options)
