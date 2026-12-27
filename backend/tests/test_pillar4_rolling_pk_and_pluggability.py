"""Pillar 4 永久验证门禁：
1. 8 周滚动时域虚拟工厂与影子模式 PK 仿真（物理物料守恒、零冻结违规、成本更优、抖动更低、兼容 PRAGMA query_only=ON）；
2. 跨行业切换（discrete_mfg）后后端能力开关/FEFO/术语/单位与滚动仿真全链路无报错、零食品术语泄漏；
3. 前端核心组件可插拔术语与食品硬编码门禁静态校验。
"""

from __future__ import annotations

from pathlib import Path

from backend.app.db.connection import db_read_session
from backend.app.services import rolling_simulator


def test_pillar4_rolling_8w_simulation_conservation_and_shadow_pk(isolated_app):
    client, db_file = isolated_app

    resp = client.get(
        "/api/v1/simulation/rolling-pk",
        params={"factory": "all", "weeks": 8, "seed": 42},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    data = body.get("data", body)

    assert data["is_blank"] is False
    assert data["conservation_verified"] is True
    assert float(data["max_conservation_drift"]) <= 0.01
    assert len(data["weekly_series"]) == 8

    legacy = data["legacy"]
    smart = data["smart"]
    delta = data["delta"]

    assert smart["freeze_violations"] == 0
    assert smart["total_cost_yuan"] < legacy["total_cost_yuan"]
    assert delta["net_cash_saved_yuan"] > 0
    assert smart["churn_rate_pct"] < legacy["churn_rate_pct"]
    assert smart["churn_rate_pct"] <= 20.0
    assert smart["otif_pct"] >= legacy["otif_pct"]

    # 确保引擎纯只读，严格通过 SQLite PRAGMA query_only=ON
    with db_read_session(db_file) as conn:
        ro_res = rolling_simulator.run_rolling_horizon_pk(conn, factory="all", weeks=8, seed=42)
    assert ro_res["conservation_verified"] is True
    assert ro_res["delta"]["net_cash_saved_yuan"] == delta["net_cash_saved_yuan"]


def test_pillar4_discrete_mfg_industry_switch_and_simulation(isolated_app):
    client, _db_file = isolated_app

    sw = client.put(
        "/api/v1/platform/industry-pack",
        json={"pack_id": "discrete_mfg", "actor": "QA"},
    )
    assert sw.status_code == 200, sw.text

    caps_resp = client.get("/api/v1/platform/capabilities")
    assert caps_resp.status_code == 200, caps_resp.text
    caps = caps_resp.json().get("data", caps_resp.json())
    assert caps["active_pack_id"] == "discrete_mfg"
    assert caps["capabilities"]["cap_lot_lifecycle"] is False
    assert caps["uom"]["base_uom"] == "件"
    assert caps["terminology"]["changeover_short_label"] == "换模/换型"
    assert caps["terminology"]["slow_stock_label"] == "呆滞/库龄积压"
    assert caps["terminology"]["buffer_storage_label"] == "成品/WIP 暂存区"

    fefo_resp = client.get("/api/v1/inventory/fefo-allocation")
    assert fefo_resp.status_code == 200, fefo_resp.text
    fefo = fefo_resp.json().get("data", fefo_resp.json())
    assert fefo["enabled"] is False

    sim_resp = client.get(
        "/api/v1/simulation/rolling-pk",
        params={"factory": "all", "weeks": 8, "seed": 42},
    )
    assert sim_resp.status_code == 200, sim_resp.text
    sim = sim_resp.json().get("data", sim_resp.json())
    assert sim["industry_pack_id"] == "discrete_mfg"
    assert sim["cap_lot_lifecycle"] is False
    assert sim["uom"] == "件"
    assert sim["changeover_label"] == "换模/换型"
    assert sim["conservation_verified"] is True


def test_pillar4_frontend_pluggability_static_guard():
    src = Path(__file__).resolve().parents[2] / "frontend" / "src"

    app_tsx = (src / "App.tsx").read_text(encoding="utf-8")
    assert "数据同步" in app_tsx
    assert ">鲜度<" not in app_tsx
    assert "鲜度\n" not in app_tsx

    for rel, required in [
        ("components/RollingShadowPkModal.tsx", "useTerminology"),
        ("pages/DecisionCenterPage.tsx", "RollingShadowPkModal"),
        ("pages/DecisionCenterPage.tsx", "useTerminology"),
        ("pages/CockpitPage.tsx", "useTerminology"),
        ("pages/CockpitPage.tsx", "RollingShadowPkModal"),
        ("components/aps/ApsKpiCards.tsx", "useTerminology"),
        ("components/ApsEnterpriseConstraintsPanel.tsx", "buffer_storage_label"),
        ("components/ExecutablePlanModal.tsx", "useTerminology"),
    ]:
        content = (src / rel).read_text(encoding="utf-8")
        assert required in content, f"{rel} 缺少 {required}"

    aps_modal = (src / "components/ApsInterventionModals.tsx").read_text(encoding="utf-8")
    assert "糖果专用备线" not in aps_modal
    assert "周期性 CIP 大保养" not in aps_modal
    assert "过敏原重复清洗" not in aps_modal

    ai_sidebar = (src / "components/AiSidebar.tsx").read_text(encoding="utf-8")
    assert "过敏原换线清洗（CIP）" not in ai_sidebar
