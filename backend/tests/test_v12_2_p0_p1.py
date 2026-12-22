"""v12.2 P0 (4 项) + P1 (5 项) 专项回归验收测试。

覆盖：
- P0-1: 沙箱单一快照数据源（sandbox_unified_kpis、全厂最高负荷 vs 瓶颈线风险负荷同口径）
- P0-2: 行业情报原文依据句（evidence_quote）+ 相似新闻 Jaccard 去重（merged_sources_count）+ 无 LLM Key 优雅降级
- P0-3: 事件篮子复合口语拆解（compound_clauses）+ needs_manual_confirm + 无 LLM Key 优雅降级
- P0-4: aps.py 模块化拆分（aps_pegging / aps_calendar）后对外导出 100% 兼容
- P1-1: 天气外生特征进入设计矩阵（18 列含 3 维天气特征）+ weather_mode="exog_in_model"
- P1-2: 历史缺货需求自动还原（_impute_stockout_series）+ 促销前吸与促后透支回落（_apply_promo_pull_and_hangover）
- P1-3: 渠道效期红线（KA商超 2/3, 电商 1/2, 批发/特通 1/3）+ /api/v1/sop/expiry-clearance 临期止损账单
- P1-4: 替代 BOM/包材切换成本测算 + 峰谷电价省电账单 + /api/v1/aps/food-economics
- P1-5: 三级沙箱方案留痕（草稿/留痕/正式发布）与双方案横向 PK 对比 API
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.app.db import security
from backend.app.db.connection import db_session, init_db
from backend.app.main import app
from backend.app.services import (
    alt_bom,
    aps,
    aps_calendar,
    aps_pegging,
    event_basket,
    forecasting,
    industry_intel,
    seasonal_calendar,
    shelf_life,
)


@pytest.fixture()
def isolated_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "v122_p0_p1.db"
    monkeypatch.setenv("SMART_MFG_DB_PATH", str(db_file))
    init_db(db_file)
    admin_token = security.issue_session_token("U-ADMIN", "admin", "管理层")
    with TestClient(app, headers={"X-Platform-Token": admin_token}) as client:
        yield client, db_file


def _hdr(client: TestClient) -> dict[str, str]:
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": "123456"})
    token = (r.json().get("data") or {}).get("token")
    assert token, f"管理员密码登录未返回 token: {r.status_code} {r.text}"
    return {"X-Platform-Token": token}


def test_p0_4_aps_modular_exports_compatible():
    """P0-4: aps_pegging 与 aps_calendar 拆分后，aps 顶层导出保持 100% 兼容。"""
    assert aps.WORK_ORDER_BUCKET_ORDER is aps_pegging.WORK_ORDER_BUCKET_ORDER
    assert aps.classify_work_order_bucket is aps_pegging.classify_work_order_bucket
    assert aps.build_work_order_breakdown is aps_pegging.build_work_order_breakdown
    assert aps._resolve_plan_week_start is aps_calendar._resolve_plan_week_start
    assert aps._build_day_labels is aps_calendar._build_day_labels
    assert aps._resolve_effective_horizon is aps_calendar._resolve_effective_horizon


def test_p0_2_industry_intel_evidence_quote_and_jaccard_dedupe():
    """P0-2: 原文依据句提取 + 相似新闻 Jaccard 去重统计 merged_sources_count。"""
    q = industry_intel._extract_evidence_quote(
        "白砂糖价格周环比上涨5%",
        "行业快讯：受主产区降雨影响，近期白砂糖现货价格周环比上涨5%，糖果与糕点生产企业原料成本承压。分析师预计下月维持高位。",
    )
    assert "白砂糖" in q and len(q) <= 130

    raw_items = [
        {
            "title": "寒潮来袭华南气温骤降饮料消费短期承压",
            "link": "https://a.example.com/1",
            "summary_raw": "受强冷空气影响，华南地区气温骤降，饮料动销短期承压。",
            "pub_date": "2026-12-18 10:00",
            "source_name": "来源A",
        },
        {
            "title": "寒潮来袭华南气温骤降饮料消费短期承压（转载）",
            "link": "https://b.example.com/2",
            "summary_raw": "转载：华南地区气温骤降，饮料动销短期承压。",
            "pub_date": "2026-12-18 10:30",
            "source_name": "来源B",
        },
        {
            "title": "新国标食品标签规范落地倒计时包材需提前换版",
            "link": "https://c.example.com/3",
            "summary_raw": "食品标签新规即将生效，各食品企业需检查礼盒与袋装包材库存。",
            "pub_date": "2026-12-18 11:00",
            "source_name": "来源C",
        },
    ]
    deduped = industry_intel._dedupe(raw_items)
    assert len(deduped) == 2
    assert deduped[0].get("merged_sources_count") == 2
    assert deduped[1].get("merged_sources_count") == 1


def test_p0_3_event_basket_compound_clauses_and_fallback(isolated_client):
    """P0-3: 复合口语子句拆解 + needs_manual_confirm + 无 LLM Key 安全降级。"""
    client, _ = isolated_client
    clauses = event_basket.split_compound_clauses("礼盒需求砍掉20%，但饮料大促加量15%")
    assert len(clauses) == 2

    res = client.post(
        "/api/v1/sandbox/basket/parse-preview",
        json={"raw_input": "礼盒需求砍掉20%，但饮料大促加量15%"},
    )
    assert res.status_code == 200
    parsed = res.json()["data"]["parsed"]
    assert "parse_mode" in parsed
    assert "needs_manual_confirm" in parsed
    assert isinstance(parsed.get("compound_clauses"), list)
    assert len(parsed["compound_clauses"]) >= 2


def test_p1_1_and_p1_2_weather_exog_stockout_imputation_and_promo_hangover():
    """P1-1 & P1-2: 设计矩阵含 3 列天气外生特征；缺货还原抬升缺货周；促销前吸与促后回落守恒。"""
    dates = [date(2026, 1, 5 + i * 7) if 5 + i * 7 <= 28 else date(2026, 7, 6) for i in range(4)]
    X_w = seasonal_calendar.build_seasonal_design_matrix(dates, harmonics=3, include_festivals=True, include_weather=True)
    X_no_w = seasonal_calendar.build_seasonal_design_matrix(dates, harmonics=3, include_festivals=True, include_weather=False)
    assert X_w.shape[1] == X_no_w.shape[1] + 3

    # 缺货还原：第 3 周缺货 4 天仅卖 120 箱，相邻正常周卖 400 箱 -> 应被自动还原抬升
    raw_pts = [
        ("2026-10-05", 400.0, 0),
        ("2026-10-12", 410.0, 0),
        ("2026-10-19", 120.0, 4),
        ("2026-10-26", 390.0, 0),
    ]
    imp, cnt = forecasting._impute_stockout_series(raw_pts)
    assert cnt == 1
    assert imp[2][1] > 200.0 and imp[2][1] <= 410.0 * 1.35

    # 促销前吸与促后透支回落
    base = np.array([500.0, 500.0, 500.0, 500.0, 500.0], dtype=float)
    lifts = [0.0, 0.0, 300.0, 0.0, 0.0]
    adj, meta = forecasting._apply_promo_pull_and_hangover(base, lifts)
    assert adj[2] == pytest.approx(800.0)
    assert adj[1] < 500.0  # 促前观望/前吸
    assert adj[3] < 500.0  # 促后透支回落
    assert meta["gross_lift_qty"] == pytest.approx(300.0)
    assert meta["net_incremental_qty"] < meta["gross_lift_qty"]


def test_p1_3_channel_shelf_life_thresholds_and_api(isolated_client):
    """P1-3: 渠道允收红线（KA 2/3, 电商 1/2, 批发 1/3）及 /api/v1/sop/expiry-clearance 接口。"""
    client, _ = isolated_client
    assert shelf_life.resolve_channel_threshold("KA商超")[0] == pytest.approx(0.67)
    assert shelf_life.resolve_channel_threshold("天猫电商")[0] == pytest.approx(0.50)
    assert shelf_life.resolve_channel_threshold("特通批发")[0] == pytest.approx(0.33)

    ev_ka = shelf_life.evaluate_channel_shelf_life(
        sku_id="SKU-1001",
        sku_name="测试礼盒",
        category="糖果",
        main_channel="KA商超",
        remaining_days=100,
        on_hand_qty=500,
        unit_price=80.0,
    )
    assert ev_ka["status"] == "临期拦截"
    assert ev_ka["at_risk_expiry_qty"] > 0
    assert ev_ka["effective_available_qty"] < 500

    r = client.get("/api/v1/sop/expiry-clearance")
    assert r.status_code == 200
    d = r.json()["data"]
    assert "items" in d
    assert len(d["items"]) >= 1


def test_p1_4_alt_bom_and_tou_energy_economics_api(isolated_client):
    """P1-4: 替代 BOM/包材切换成本测算 + 峰谷电价账单 /api/v1/aps/food-economics。"""
    client, _ = isolated_client
    r = client.get("/api/v1/aps/food-economics?factory=all")
    assert r.status_code == 200
    d = r.json()["data"]
    assert "alt_bom" in d and "tou_energy" in d
    assert "options" in d["alt_bom"] and d["alt_bom"]["unlockable_count"] >= 1
    assert d["tou_energy"]["tariff_yuan_per_kwh"]["valley"] < d["tou_energy"]["tariff_yuan_per_kwh"]["peak"]
    assert d["tou_energy"]["high_energy_total_kwh"] >= 0
    assert d["tou_energy"]["estimated_weekly_saving_yuan"] >= 0


def test_p0_1_and_p1_5_sandbox_unified_kpis_3tier_save_and_pk_compare(isolated_client):
    """P0-1 & P1-5: 沙箱同源 KPI（sandbox_unified_kpis）+ 三级方案留痕 + 双方案横向 PK 对比。"""
    client, _ = isolated_client
    hdr = _hdr(client)

    # 1. 启动沙箱并加入事件推演
    sb = client.post("/api/v1/sandbox/start", json={"factory": "all", "actor": "计划主管"}, headers=hdr).json()["data"]
    sid = sb["session_id"]

    r_add1 = client.post(
        f"/api/v1/sandbox/{sid}/basket/items",
        json={"raw_input": "糖果礼盒年货大促加量20%", "actor": "计划主管"},
        headers=hdr,
    )
    assert r_add1.status_code == 200
    r_eval1 = client.post(f"/api/v1/sandbox/{sid}/basket/evaluate", json={"actor": "计划主管"}, headers=hdr)
    assert r_eval1.status_code == 200
    ev1 = r_eval1.json()["data"]
    sim_k = ev1.get("sandbox_kpis") or (ev1.get("comparison") or {}).get("sandbox") or {}
    assert "risk_bottleneck_load_pct" in sim_k
    aps_ov = ev1.get("aps_overview") or {}
    assert aps_ov.get("sandbox_unified_kpis", {}).get("otd_pct") == sim_k["otd_pct"]

    # 2. 保存方案 A（留痕方案）
    r_save_a = client.post(
        f"/api/v1/sandbox/{sid}/scenarios",
        json={"name": "方案A-年货加量20%", "tier": "saved", "notes": "常规备货测算", "actor": "计划主管"},
        headers=hdr,
    )
    assert r_save_a.status_code == 200
    sc_a = r_save_a.json()["data"]
    assert sc_a["tier"] == "saved"

    # 3. 追加第二个事件并重算，保存方案 B
    client.post(
        f"/api/v1/sandbox/{sid}/basket/items",
        json={"raw_input": "白砂糖成本上涨12%", "actor": "计划主管"},
        headers=hdr,
    )
    client.post(f"/api/v1/sandbox/{sid}/basket/evaluate", json={"actor": "计划主管"}, headers=hdr)
    r_save_b = client.post(
        f"/api/v1/sandbox/{sid}/scenarios",
        json={"name": "方案B-加量叠加糖价涨12%", "tier": "saved", "notes": "压力测试", "actor": "计划主管"},
        headers=hdr,
    )
    assert r_save_b.status_code == 200
    sc_b = r_save_b.json()["data"]

    # 4. 列表查询 + 双方案横向 PK 对比
    r_list = client.get("/api/v1/sandbox/scenarios", headers=hdr)
    assert r_list.status_code == 200
    ids = [x["scenario_id"] for x in r_list.json()["data"]["scenarios"]]
    assert sc_a["scenario_id"] in ids and sc_b["scenario_id"] in ids

    r_pk = client.get(
        f"/api/v1/sandbox/scenarios/compare?a={sc_a['scenario_id']}&b={sc_b['scenario_id']}",
        headers=hdr,
    )
    assert r_pk.status_code == 200
    pk = r_pk.json()["data"]
    assert pk["scenario_a"]["name"] == "方案A-年货加量20%"
    assert pk["scenario_b"]["name"] == "方案B-加量叠加糖价涨12%"
    assert len(pk["metrics"]) >= 5
    assert pk["summary"]

    # 5. 删除留痕方案
    r_del = client.delete(f"/api/v1/sandbox/scenarios/{sc_b['scenario_id']}", headers=hdr)
    assert r_del.status_code == 200
    assert r_del.json()["data"]["deleted"] is True


def test_v12_3_negative_compound_clause_parsing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """验证 v12.3: 负向业务口语（跌/降）与百分比负号精准绑定，且复合句可拆解为两个方向正确的子句。"""
    db_file = tmp_path / "t_v123_neg.db"
    monkeypatch.setenv("SMART_MFG_DB", str(db_file))
    init_db()
    with db_session() as conn:
        full = "如果下周暴雨降温，饮料可能跌20%，但礼盒大促反而会涨30%"
        clauses = event_basket.split_compound_clauses(full)
        assert len(clauses) == 2, f"Expected 2 clauses, got {clauses}"

        p1 = event_basket.parse_manual_input(conn, clauses[0])
        p2 = event_basket.parse_manual_input(conn, clauses[1])
        assert p1["params"]["pct"] == -20.0, f"Expected -20.0 for clause 1, got {p1}"
        assert "饮料" in p1["params"]["categories"]
        assert p2["params"]["pct"] == 30.0, f"Expected +30.0 for clause 2, got {p2}"
        assert "礼盒" in p2["params"]["categories"]


def test_v12_3_alt_bom_unlock_persistence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """验证 v12.3: POST /api/v1/aps/alt-bom/apply 真实持久化更新 work_orders.kitting_status='齐套' 并写入审批留痕。"""
    db_file = tmp_path / "t_v123_altbom.db"
    monkeypatch.setenv("SMART_MFG_DB", str(db_file))
    init_db()
    client = TestClient(app)
    admin_hdr = {"X-Platform-Token": security.issue_session_token("U-ADMIN", "admin", "管理层")}

    r0 = client.get("/api/v1/aps/food-economics", headers=admin_hdr)
    assert r0.status_code == 200
    before = r0.json()["data"]["alt_bom"]
    assert before["unlockable_count"] >= 1
    target = before["options"][0]
    mo_id = target["mo_id"]

    r1 = client.post(
        "/api/v1/aps/alt-bom/apply",
        json={
            "mo_id": mo_id,
            "primary_material_id": target["primary_material_id"],
            "alt_material_id": target["alt_material_id"],
            "actor": "张厂长",
        },
        headers=admin_hdr,
    )
    assert r1.status_code == 200, r1.text
    d1 = r1.json()["data"]
    assert d1["unlocked"] is True
    assert d1["kitting_status"] == "齐套"

    # Re-read directly from DB to verify true persistence (no fake frontend state)
    with db_session() as conn:
        row = conn.execute("SELECT kitting_status, shortage_detail, notes FROM work_orders WHERE mo_id = ?", (mo_id,)).fetchone()
        assert row["kitting_status"] == "齐套"
        assert row["shortage_detail"] == ""
        assert "替代料解锁" in (row["notes"] or "")

    r2 = client.get("/api/v1/aps/food-economics", headers=admin_hdr)
    assert r2.status_code == 200
    after = r2.json()["data"]["alt_bom"]
    assert any(a["mo_id"] == mo_id for a in after.get("applied_approvals", []))
