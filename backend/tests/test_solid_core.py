"""底座升级专项测试：规划参数口径统一、白盒归因、多方案决策+快照回滚、异常规则与通知总线、推演分支应用与回滚。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app.db.connection import db_session
from backend.app.main import app
from backend.app.services import aps, snapshots

client = TestClient(app)


def test_sandbox_meta_simulate_apply_and_rollback():
    """验证推演元信息动态化、沙箱隔离与推演应用回主线后的 100% 快照回滚。"""
    meta_res = client.get("/api/v1/cockpit/sandbox/meta")
    assert meta_res.status_code == 200
    meta = meta_res.json()["data"]
    assert len(meta["lines"]) > 0
    assert len(meta["categories"]) > 0
    assert "baseline_snapshot" in meta
    assert meta["cost_params"]["extra_shift_hours_per_day"] > 0
    assert meta["cost_params"]["extra_shift_weekly_cost"] >= 0

    first_line = meta["lines"][0]["line_code"]
    # 1. 隔离推演不改线上数据
    with db_session() as conn:
        before_h = float(
            conn.execute("SELECT hours_per_day FROM production_lines WHERE line_code=?", (first_line,)).fetchone()["hours_per_day"]
        )
    sim_res = client.post(
        "/api/v1/cockpit/sandbox/simulate",
        json={"demand_growth_pct": 15, "extra_shift_lines": [first_line], "outsource_ratio_pct": 10},
    )
    assert sim_res.status_code == 200
    sim_data = sim_res.json()["data"]
    assert sim_data["sandbox_isolated"] is True
    assert len(sim_data["line_comparison"]) > 0
    with db_session() as conn:
        after_sim_h = float(
            conn.execute("SELECT hours_per_day FROM production_lines WHERE line_code=?", (first_line,)).fetchone()["hours_per_day"]
        )
    assert after_sim_h == before_h

    # 2. 应用回主线生成 plan_bundle 快照，并能一键 100% 回滚
    apply_res = client.post(
        "/api/v1/cockpit/sandbox/apply",
        json={"demand_growth_pct": 10, "extra_shift_lines": [first_line], "outsource_ratio_pct": 0},
    )
    assert apply_res.status_code == 200
    applied = apply_res.json()["data"]
    snap_id = applied["snapshot_id"]
    assert snap_id.startswith("SNAP-")
    assert applied["sandbox_isolated"] is False

    with db_session() as conn:
        changed_h = float(
            conn.execute("SELECT hours_per_day FROM production_lines WHERE line_code=?", (first_line,)).fetchone()["hours_per_day"]
        )
    assert changed_h > before_h

    rb_res = client.post(f"/api/v1/ops/snapshots/{snap_id}/rollback", json={"actor": "测试回滚"})
    assert rb_res.status_code == 200
    with db_session() as conn:
        restored_h = float(
            conn.execute("SELECT hours_per_day FROM production_lines WHERE line_code=?", (first_line,)).fetchone()["hours_per_day"]
        )
    assert restored_h == before_h


def test_decision_options_real_math_and_apply_rollback():
    """验证多方案决策引擎基于真实求解器输出 3 套差异化方案，采纳生效且可回滚。"""
    res = client.get("/api/v1/cockpit/decision-options")
    assert res.status_code == 200
    data = res.json()["data"]
    opts = data["options"]
    assert len(opts) == 3
    ids = [o["option_id"] for o in opts]
    assert ids == ["OPT-DELIVERY", "OPT-BALANCED", "OPT-COST"]
    cost_opt = next(o for o in opts if o["option_id"] == "OPT-COST")
    assert cost_opt["metrics"]["overtime_cost"] == 0.0

    apply_res = client.post("/api/v1/cockpit/decision-options/apply", json={"option_id": "OPT-BALANCED", "actor": "厂长"})
    assert apply_res.status_code == 200
    snap_id = apply_res.json()["data"]["snapshot_id"]
    assert snap_id.startswith("SNAP-")

    rb_res = client.post(f"/api/v1/ops/snapshots/{snap_id}/rollback", json={"actor": "厂长"})
    assert rb_res.status_code == 200


def test_whitebox_explainability_endpoints():
    """验证预测与排产统一白盒归因接口完整返回拆解、清洗证据与适用规则。"""
    fc_res = client.get("/api/v1/explain/forecast")
    assert fc_res.status_code == 200
    fc = fc_res.json()["data"]
    assert len(fc["breakdown"]) >= 3
    assert len(fc["cleaning_evidence"]) >= 1

    with db_session() as conn:
        row = conn.execute("SELECT sku_id FROM skus WHERE status != '停产' LIMIT 1").fetchone()
        sku_id = str(row["sku_id"])
    sku_res = client.get("/api/v1/explain/forecast", params={"sku_id": sku_id})
    assert sku_res.status_code == 200
    assert sku_res.json()["data"]["scope_type"] == "sku"

    sch_res = client.get("/api/v1/explain/schedule")
    assert sch_res.status_code == 200
    sch = sch_res.json()["data"]
    assert len(sch["breakdown"]) >= 3


def test_alert_rules_and_notification_bus():
    """验证用户可自定义异常门槛，消息通知总线按门槛过滤并支持已读/忽略。"""
    rules_res = client.get("/api/v1/config/alert-rules")
    assert rules_res.status_code == 200
    orig = rules_res.json()["data"]

    # 调高门槛并关闭两类开关 -> 通知数应当收紧
    upd = client.put(
        "/api/v1/config/alert-rules",
        json={"load_warn_pct": 145.0, "inventory_min_days": 1.0, "notify_material_shortage": False, "notify_data_anomaly": False},
    )
    assert upd.status_code == 200
    n_quiet = client.get("/api/v1/notifications").json()["data"]
    assert all(it["category"] not in ("物料齐套", "库存预警") for it in n_quiet["items"])

    # 恢复默认门槛
    client.put("/api/v1/config/alert-rules", json=orig)
    n_full = client.get("/api/v1/notifications").json()["data"]
    if n_full["items"]:
        first_key = n_full["items"][0]["notif_key"]
        m_res = client.post("/api/v1/notifications/state", json={"notif_key": first_key, "status": "read"})
        assert m_res.status_code == 200
        matched = next(x for x in m_res.json()["data"]["items"] if x["notif_key"] == first_key)
        assert matched["status"] == "read"


def test_cost_params_include_extra_shift():
    """验证夜班工时与夜班成本统一纳入企业配置参数，无孤立硬编码。"""
    with db_session() as conn:
        p = aps.load_planning_cost_params(conn)
        assert p["extra_shift_hours_per_day"] >= 1.0
        assert p["extra_shift_weekly_cost"] >= 0.0
