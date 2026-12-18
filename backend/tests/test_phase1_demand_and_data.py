"""Phase 1 行为与数值测试：Excel 导入校验、周度口径一致、三层公式、事件门控、多模型赛马、SKU画像档案库。"""

from __future__ import annotations

import io

from backend.app.db.connection import db_session
from backend.app.services import forecasting


def test_seed_import_matches_data_dictionary_checksums(isolated_app):
    client, _ = isolated_app
    resp = client.get("/api/v1/demand/overview")
    assert resp.status_code == 200
    data = resp.json()["data"]

    monthly = {m["month"]: m["current_qty"] for m in data["monthly_summary"]}
    # V7 数据底盘升级为 104 周跨年季节历史 + 季节分解混合基线，月度合计按活跃版本严格闭合（不再写死旧 12 周样本数）
    assert set(monthly.keys()) >= {"2026-12", "2027-01", "2027-02"}
    assert all(v > 0 for v in monthly.values())
    assert abs(sum(monthly[m] for m in ("2026-12", "2027-01", "2027-02")) - data["kpis"]["forecast_12w_total"]) <= 1.0
    assert data["kpis"]["adopted_events"] >= 27
    # V3.0/V11 单一真值口径：demand/overview 仅统计需求侧待审事件，与 demand/scope 100% 一致
    scope_d = client.get("/api/v1/demand/scope").json()["data"]
    assert data["kpis"]["pending_events"] == scope_d["summary"]["pending_events"]
    assert data["kpis"]["pending_events"] >= 7
    assert data["kpis"]["pending_events_all"] >= data["kpis"]["pending_events"]
    assert data["kpis"]["intercepted_events"] == 2


def test_cockpit_history_and_forecast_share_same_weekly_scale(isolated_app):
    """防止旧项目“历史按周求和 vs 预测取单日”导致 7x-15x 断崖的致命 Bug 复发。"""
    client, _ = isolated_app
    resp = client.get("/api/v1/cockpit/overview")
    assert resp.status_code == 200
    trend = resp.json()["data"]["trend"]

    hist_vals = [x["actual"] for x in trend if x["phase"] == "history" and x["actual"] is not None]
    fc_vals = [x["forecast"] for x in trend if x["phase"] == "forecast" and x["forecast"] is not None]
    # V7：历史拉齐至完整两年 104 周（104 个历史实绩点 + 12 个预测点），且量级仍同口径
    assert len(hist_vals) == 104
    assert len(fc_vals) == 12

    hist_avg = sum(hist_vals) / len(hist_vals)
    fc_avg = sum(fc_vals) / len(fc_vals)
    ratio = fc_avg / max(hist_avg, 1.0)
    assert 0.5 <= ratio <= 2.5, f"历史周均 {hist_avg:.1f} 与预测周均 {fc_avg:.1f} 量级断崖 (ratio={ratio:.2f})"


def test_three_layer_identity_and_event_governance(isolated_app):
    client, db_file = isolated_app

    # 1) 验证三层恒等式 + 停产 SKU-1013 恒为 0
    with db_session(db_file) as conn:
        rows = forecasting.get_three_layer_weekly_rows(conn)
        for r in rows:
            if r["sku_id"] == "SKU-1013":
                assert r["current_qty"] == 0.0
            else:
                expected = max(0.0, round(r["baseline_qty"] + r["factor_qty"] + r["event_qty"], 1))
                assert abs(r["current_qty"] - expected) <= 0.1

    before_total = client.get("/api/v1/demand/overview").json()["data"]["kpis"]["forecast_12w_total"]

    # 2) 空原因事件必须被 KB-008 拦截，且不改变预测总量
    r_bad = client.post(
        "/api/v1/demand/events",
        json={
            "sku_id": "SKU-1001",
            "event_type": "促销",
            "reason": "   ",
            "weekly_deltas": [{"week_start": "2026-12-07", "delta_qty": 500}],
            "auto_adopt": True,
        },
    )
    assert r_bad.status_code == 200
    assert r_bad.json()["data"]["status"] == "已拦截"
    assert r_bad.json()["data"]["intercepted"] is True
    assert client.get("/api/v1/demand/overview").json()["data"]["kpis"]["forecast_12w_total"] == before_total

    # 3) 正常提交待审核事件不计入预测；人工采纳后立即叠加并联动 S&OP
    sop0 = client.get("/api/v1/sop/overview").json()["data"]
    sop_before = sop0["kpis"]["focus_demand"]
    focus_month = sop0["focus_month"]
    cons12 = client.get("/api/v1/demand/consensus", params={"horizon_weeks": 12}).json()["data"]
    focus_week = next((w for w in reversed(cons12["weeks"]) if w[:7] == focus_month), cons12["weeks"][-1])

    r_pend = client.post(
        "/api/v1/demand/events",
        json={
            "sku_id": "SKU-1001",
            "event_type": "促销",
            "reason": "商超年终加档测试",
            "weekly_deltas": [{"week_start": focus_week, "delta_qty": 400}],
            "auto_adopt": False,
        },
    )
    ev_id = r_pend.json()["data"]["event_id"]
    assert r_pend.json()["data"]["status"] == "待审核"
    assert client.get("/api/v1/demand/overview").json()["data"]["kpis"]["forecast_12w_total"] == before_total

    r_adopt = client.post(f"/api/v1/demand/events/{ev_id}/decision", json={"decision": "adopt", "actor": "计划主管"})
    assert r_adopt.status_code == 200
    assert r_adopt.json()["data"]["new_status"] == "已采纳"

    after_total = client.get("/api/v1/demand/overview").json()["data"]["kpis"]["forecast_12w_total"]
    sop_after = client.get("/api/v1/sop/overview").json()["data"]["kpis"]["focus_demand"]
    assert after_total == before_total + 400.0
    assert sop_after == sop_before + 400.0


def test_real_demand_pipeline_and_sku_profile_versioning(isolated_app):
    client, _ = isolated_app

    # 初始画像应为 v1 且为 unseen（带未确认提示）
    p1 = client.get("/api/v1/profiles/SKU-1002").json()["data"]
    assert p1["profile_version"] == 1
    assert p1["review_status"] == "unseen"
    assert "未人工确认" in p1["archive_notice"]

    # 人工审阅并修改画像备注 -> 追加 profile_revision
    p_upd = client.patch(
        "/api/v1/profiles/SKU-1002",
        json={"review_status": "verified", "manual_notes": "春节核心礼盒，需提前 4 周锁料", "reason": "人工核实"},
    ).json()["data"]
    assert p_upd["human_verified"] is True
    assert p_upd["archive_notice"] == ""
    assert len(p_upd["revisions"]) >= 2

    # 跑真实多模型赛马流水线 -> 发布 v1.1，自动生成全量 SKU 的 v2 画像且保留 v1 历史版本，预测曲线不全等
    sku_total = len(client.get("/api/v1/demand/overview").json()["data"]["skus"])
    run_res = client.post("/api/v1/demand/pipeline/run", json={"trigger_by": "测试重算"}).json()["data"]
    assert run_res["version"] == "v1.1"
    assert run_res["generated_profiles"] == sku_total and sku_total >= 26

    detail = client.get("/api/v1/demand/skus/SKU-1001?version=v1.1").json()["data"]
    pts = [x["baseline_qty"] for x in detail["forecast"]]
    assert len(pts) == 12
    assert len(set(pts)) > 1, "真实多模型预测不应退化为全期单一常数"

    p2 = client.get("/api/v1/profiles/SKU-1002").json()["data"]
    assert p2["profile_version"] == 2
    # V7.4 幂等画像：按 SKU 业务主键原地更新覆盖，不重复追加行
    assert len(p2["version_history"]) == 1
    assert p2["manual_notes"] == "春节核心礼盒，需提前 4 周锁料"


def test_custom_csv_upload_into_data_platform(isolated_app):
    client, _ = isolated_app
    csv_body = "SKU,周起始,周结束,原始销量,渠道\nSKU-1001,2026-12-07,2026-12-13,3200,商超\n".encode("utf-8-sig")
    resp = client.post(
        "/api/v1/ops/import/upload",
        files={"file": ("custom_sales.csv", io.BytesIO(csv_body), "text/csv")},
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["inserted_rows"] == 1
