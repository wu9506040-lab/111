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


def test_v13_5_peak_stress_toggle_and_lossless_restore():
    client = _client()

    # Ensure clean normal baseline first
    client.post("/api/v1/aps/load-profile/toggle", json={"enable": False, "actor": "pytest"})
    base_ov = client.get("/api/v1/aps/overview?horizon_days=14").json()["data"]
    base_ap = base_ov["active_plan"]
    base_load = float(base_ap["load_pct"])
    base_jobs = int(base_ap["total_jobs"])
    assert base_ap["enterprise_constraints"]["load_profile"]["mode"] == "normal"

    # 1. Enable peak stress mode (85%-95% target stress zone)
    r_on = client.post("/api/v1/aps/load-profile/toggle", json={"enable": True, "actor": "pytest"})
    assert r_on.status_code == 200
    d_on = r_on.json()["data"]
    assert d_on["mode"] == "peak_stress"
    assert d_on["inserted_mo_count"] >= 10
    assert d_on["inserted_downtime_count"] == 1

    peak_ov = client.get("/api/v1/aps/overview?horizon_days=14").json()["data"]
    peak_ap = peak_ov["active_plan"]
    peak_load = float(peak_ap["load_pct"])
    assert peak_load >= 80.0 and peak_load > base_load + 15.0, f"Peak load did not surge enough: base={base_load}%, peak={peak_load}%"
    assert peak_ap["enterprise_constraints"]["load_profile"]["mode"] == "peak_stress"

    # Verify injected L4 BD block has confirm_stage == 'T0_REPORTED'
    bd_blocks = [b for b in peak_ap["downtime_blocks"] if b.get("line_code") == "L4" and b.get("event_category") == "BD"]
    assert len(bd_blocks) >= 1, "Expected injected L4 BD block in peak_stress mode"
    bd_id = int(bd_blocks[0]["id"])
    assert bd_blocks[0].get("confirm_stage") == "T0_REPORTED"

    # 2. Advance BD block directly via T0 -> T1 -> T3
    r_t1 = client.post(
        f"/api/v1/aps/downtimes/{bd_id}/stage",
        json={"stage": "T1_TRIAGED", "confirmed_hours": 5.5, "note": "现场初诊伺服驱动板过热", "actor": "张厂长"},
    )
    assert r_t1.status_code == 200
    ov_t1 = client.get("/api/v1/aps/overview?horizon_days=14").json()["data"]
    bd_after = [b for b in ov_t1["active_plan"]["downtime_blocks"] if int(b.get("id") or -1) == bd_id][0]
    assert bd_after.get("confirm_stage") == "T1_TRIAGED"

    # 3. Direct WIP progress update reflects on Gantt items
    peak_mo = "MO-PEAK-L4-01"
    r_wip = client.post(
        f"/api/v1/aps/work-orders/{peak_mo}/wip-progress",
        json={"completed_qty": 450, "wip_status": "生产中", "actor": "班长A"},
    )
    assert r_wip.status_code == 200
    ov_wip = client.get("/api/v1/aps/overview?horizon_days=14").json()["data"]
    hit = [x for x in ov_wip["active_plan"]["items"] if x.get("mo_id") == peak_mo]
    assert len(hit) == 1
    assert float(hit[0]["completed_qty"]) == 450.0
    assert float(hit[0]["wip_pct"]) > 0.0

    # 4. Lossless restore to normal mode
    r_off = client.post("/api/v1/aps/load-profile/toggle", json={"enable": False, "actor": "pytest"})
    assert r_off.status_code == 200
    assert r_off.json()["data"]["mode"] == "normal"

    restored_ov = client.get("/api/v1/aps/overview?horizon_days=14").json()["data"]
    restored_ap = restored_ov["active_plan"]
    assert int(restored_ap["total_jobs"]) == base_jobs
    assert abs(float(restored_ap["load_pct"]) - base_load) < 0.2
    assert not any(x.get("mo_id", "").startswith("MO-PEAK-") for x in restored_ap["items"])
