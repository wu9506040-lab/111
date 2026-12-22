"""V7 深度升级验收测试：数据底盘 / 共识治理 / 库存联动排产 / DRP / APS 白盒与硬约束 / 控制塔消灯回执。"""

from __future__ import annotations

import math

from backend.app.db.connection import db_session


def _hdr(client):
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "123456"})
    assert resp.status_code == 200, resp.text
    return {"X-Platform-Token": resp.json()["data"]["token"]}


def test_v7_history_seasonality_yoy_and_cockpit_accounting(isolated_app):
    client, _ = isolated_app
    hdr = _hdr(client)

    scope = client.get("/api/v1/demand/scope?horizon_weeks=8", headers=hdr).json()["data"]
    hist_weeks = {r["week_start"] for r in scope["flat_history"]}
    assert len(hist_weeks) >= 104, "历史销量必须补齐两年 104 周跨年周期"

    board = client.get("/api/v1/demand/consensus?horizon_weeks=8", headers=hdr).json()["data"]
    rec = board["reconciliation_summary"]
    # 产销缺口与表底/顶栏同一口径：实排 − 共识，且矩阵人工调整独立成行恒等闭合
    assert abs(rec["total_supply_gap"] - (rec["total_aps_scheduled_qty"] - rec["total_consensus_qty"])) <= 0.2
    for m in board["matrix"]:
        lhs = m["baseline_qty"] + m["seasonal_qty"] + m["activity_qty"] + m["manual_adj_qty"] - m["pullforward_qty"]
        assert abs(lhs - m["consensus_qty"]) <= 0.01
        # YoY 来自真实上年同周实绩（104 周历史），不得再硬乘 0.94 凑数
        assert m["yoy_qty"] is not None
        assert abs(m["yoy_qty"] - m["consensus_qty"] * 0.94) > 0.5
    # 基线必须是真季节波形（不是拉直的常数/水平线）
    bases = [b["base_qty"] for b in board["blocks"]]
    assert max(bases) - min(bases) > 800
    assert len(set(round(b["base_qty"]) for b in board["blocks"])) >= 6
    # 顶部 KPI / 矩阵 / 白盒抽屉同源：周度四舍五入合计 == 矩阵合计（逐箱 0 误差）
    week_sum = {}
    for fr in scope["flat_forecast"]:
        week_sum[fr["week_start"]] = week_sum.get(fr["week_start"], 0.0) + float(fr["current_qty"])
    assert sum(round(v) for v in week_sum.values()) == sum(m["consensus_qty"] for m in board["matrix"])
    # 异常清洗流水不得混入无变化记录（原值==实际值且非重复）
    for af in board["anomaly_filters"]:
        assert af["is_duplicate"] or abs(af["raw_qty"] - af["actual_qty"]) > 0.5
    # 模型分布无空模型名 / 停产置0 噪声
    fcfg = client.get("/api/v1/demand/forecast-config", headers=hdr).json()["data"]
    names = [m["model_name"] for m in fcfg["model_distribution"]]
    assert names and all(n.strip() and n not in ("—", "-", "停产置0") for n in names)

    ck = client.get("/api/v1/cockpit/overview?horizon_weeks=12", headers=hdr).json()["data"]
    k = ck["kpis"]
    bd = k["fill_breakdown"]
    assert sum(x["count"] for x in bd) == k["aps_total_jobs"]
    assert sum(x["qty"] for x in bd) == k["aps_fill_total_qty"]
    assert k["fill_rate_pct"] == round(k["aps_on_time_jobs"] / max(1, k["aps_total_jobs"]) * 100.0, 1)
    # 警示具备强类型跳转与结构化推演参数
    inv_alert = next(a for a in ck["alerts"] if a["id"] == "ALT-INV")
    assert inv_alert["playbook_type"] == "slow_inventory_clearance"
    assert inv_alert["target_route"] == "/sop" and "severity=expiry" in inv_alert["target_query"]
    assert inv_alert["playbook_params"]["event_type"] == "clearance"
    # 日历区间自由筛选实时重算
    clipped = client.get("/api/v1/cockpit/overview?horizon_weeks=12&start_date=2026-12-07&end_date=2027-01-04", headers=hdr).json()["data"]
    assert clipped["window_meta"]["total_weeks"] == 5
    assert clipped["range_summary"]["forecast_need_total"] > 0
    assert all("2026-12-07" <= p["week"] <= "2027-01-04" for p in clipped["balance_trend"])


def test_v7_consensus_governance_preview_save_history_revert(isolated_app):
    client, _ = isolated_app
    hdr = _hdr(client)
    board = client.get("/api/v1/demand/consensus?horizon_weeks=8", headers=hdr).json()["data"]
    wk = board["weeks"][0]
    old_q = next(m["consensus_qty"] for m in board["matrix"] if m["week_start"] == wk)
    new_q = old_q + 150

    pv = client.post("/api/v1/demand/consensus/preview", json={"version": board["version"], "week_start": wk, "consensus_qty": new_q}, headers=hdr).json()["data"]
    assert pv["dry_run"] is True and pv["frozen"] is True and pv["manual_adj_qty"] == 150.0
    assert abs(pv["auto_qty"] + pv["manual_adj_qty"] - pv["proposed_consensus_qty"]) <= 0.01
    # 试算不落库
    board_now = client.get("/api/v1/demand/consensus?horizon_weeks=8", headers=hdr).json()["data"]
    assert next(m["consensus_qty"] for m in board_now["matrix"] if m["week_start"] == wk) == old_q

    # 原因码/说明缺失必拦截
    r_bad = client.put("/api/v1/demand/consensus", json={"version": board["version"], "week_start": wk, "consensus_qty": new_q, "confirm_freeze": True}, headers=hdr)
    assert r_bad.status_code == 422
    # 冻结期未确认必拦截
    r_frozen = client.put("/api/v1/demand/consensus", json={"version": board["version"], "week_start": wk, "consensus_qty": new_q, "reason_code": "PROMO", "reason_text": "双旦加单"}, headers=hdr)
    assert r_frozen.status_code == 422 and "冻结" in r_frozen.text

    saved = client.put(
        "/api/v1/demand/consensus",
        json={"version": board["version"], "week_start": wk, "consensus_qty": new_q, "reason_code": "PROMO", "reason_text": "双旦加单", "confirm_freeze": True},
        headers=hdr,
    )
    assert saved.status_code == 200, saved.text
    row = next(m for m in saved.json()["data"]["matrix"] if m["week_start"] == wk)
    assert row["manual_adj_qty"] == 150.0 and row["consensus_qty"] == new_q
    log_id = saved.json()["data"]["last_change"]["log_id"]
    hist = client.get("/api/v1/demand/consensus/history", headers=hdr).json()["data"]
    assert any(x["log_id"] == log_id and x["after_qty"] == new_q for x in hist["items"])

    reverted = client.post("/api/v1/demand/consensus/revert", json={"log_id": log_id}, headers=hdr)
    assert reverted.status_code == 200, reverted.text
    row2 = next(m for m in reverted.json()["data"]["matrix"] if m["week_start"] == wk)
    assert row2["consensus_qty"] == old_q and row2["manual_adj_qty"] == 0
    # 重复还原拦截
    again = client.post("/api/v1/demand/consensus/revert", json={"log_id": log_id}, headers=hdr)
    assert again.status_code == 422


def test_v7_activity_crud_and_editing(isolated_app):
    client, _ = isolated_app
    hdr = _hdr(client)
    board = client.get("/api/v1/demand/consensus?horizon_weeks=8", headers=hdr).json()["data"]
    weeks = board["weeks"][:3]
    deltas = [{"week_start": w, "delta_qty": 120} for w in weeks]
    created = client.post(
        "/api/v1/demand/events",
        json={"sku_id": "SKU-1001", "event_type": "节庆备货", "reason": "春节年货节跨周备货", "weekly_deltas": deltas, "auto_adopt": True, "source": "人工建单"},
        headers=hdr,
    )
    assert created.status_code == 200, created.text
    cdata = created.json()["data"]
    assert cdata["status"] == "已采纳" and cdata["total_impact"] == 360.0
    ev_id = cdata["event_id"]

    upd = client.put(f"/api/v1/demand/events/{ev_id}", json={"event_type": "促销", "reason": "改为双周促销", "weekly_deltas": deltas[:2], "auto_adopt": True}, headers=hdr)
    assert upd.status_code == 200 and upd.json()["data"]["total_impact"] == 240.0

    bad = client.put(f"/api/v1/demand/events/{ev_id}", json={"reason": " ", "weekly_deltas": deltas[:1]}, headers=hdr)
    assert bad.status_code == 422

    canceled = client.delete(f"/api/v1/demand/events/{ev_id}", headers=hdr)
    assert canceled.status_code == 200 and canceled.json()["data"]["status"] == "已取消"
    rows = client.get("/api/v1/demand/events?side=all", headers=hdr).json()["data"]
    assert next(r for r in rows if r["event_id"] == ev_id)["status"] == "已取消"


def test_v7_safety_stock_links_aps_drp_and_workbench(isolated_app):
    client, db_file = isolated_app
    hdr = _hdr(client)

    wb = client.get("/api/v1/sop/workbench?page=1&page_size=5", headers=hdr).json()["data"]
    assert wb["pagination"]["page_size"] == 5 and len(wb["items"]) <= 5
    assert wb["macro"]["sku_count"] >= 13
    assert all("whitebox" in it and it["whitebox"].get("dos_days") for it in wb["items"])
    found = client.get("/api/v1/sop/workbench?search=1001", headers=hdr).json()["data"]
    assert [x["sku_id"] for x in found["items"]] == ["SKU-1001"]

    detail0 = client.get("/api/v1/sop/workbench/sku/SKU-1001", headers=hdr).json()["data"]
    lv0 = next(l for l in detail0["levels"] if l["warehouse_code"] == "WH-DG")
    assert sum(b["qty"] for b in lv0["batches"]) == lv0["on_hand"]
    target_qty = lv0["safety_stock"] + 500
    res = client.put(
        "/api/v1/sop/safety-stock",
        json={
            "sku_id": "SKU-1001", "warehouse_code": "WH-DG", "safety_stock_qty": target_qty,
            "effective_from": "2026-12-07", "effective_to": "2027-02-28",
            "auto_generate_wo": True, "reason": "春节旺季安全备货",
        },
        headers=hdr,
    )
    assert res.status_code == 200, res.text
    rdata = res.json()["data"]
    assert rdata["new_safety_stock"] == target_qty and rdata["schedule"]["effective_to"] == "2027-02-28"
    wo = rdata["generated_work_order"]
    assert wo and wo.get("mo_id"), "安全库存调高后必须联动生成补产工单"
    assert wo["plan_qty"] % 50 == 0, "补产工单数量须符合整托/MOQ 取整"
    aps_ov = client.get("/api/v1/aps/overview?horizon_days=14", headers=hdr).json()["data"]
    assert any(it["mo_id"] == wo["mo_id"] for it in aps_ov["active_plan"]["items"]), "新补产工单必须真实进入 APS 排程"
    detail1 = client.get("/api/v1/sop/workbench/sku/SKU-1001", headers=hdr).json()["data"]
    lv1 = next(l for l in detail1["levels"] if l["warehouse_code"] == "WH-DG")
    assert lv1["safety_stock"] == target_qty and lv1["safety_schedule"]["effective_to"] == "2027-02-28"

    # 整品类分时段安全库存调参
    bulk = client.post("/api/v1/sop/safety-stock/bulk", json={"scope_type": "category", "scope_value": "糕点", "target_days": 32, "effective_from": "2026-12-07", "effective_to": "2027-02-28", "reason": "旺季备货"}, headers=hdr)
    assert bulk.status_code == 200, bulk.text
    assert bulk.json()["data"]["changed"] > 0

    # 行内补货参数
    params = client.put("/api/v1/sop/workbench/params/SKU-1001", json={"reorder_mode": "rop_qty", "moq_qty": 200, "max_stock_days": 30, "transfer_floor_days": 12}, headers=hdr)
    assert params.status_code == 200 and params.json()["data"]["params"]["moq_qty"] == 200.0

    # DRP：整托 / MOQ / 同线拼车与批量下发
    drp = client.get("/api/v1/sop/drp/plan", headers=hdr).json()["data"]
    assert drp["transfers"], "应存在整托调拨建议"
    for t in drp["transfers"]:
        assert t["pallet_qty"] and t["qty"] % t["pallet_qty"] == 0
    for p in drp["produces"]:
        assert p["moq_qty"] and p["qty"] % p["moq_qty"] == 0
    route_ids = {t["route_id"] for t in drp["transfers"]}
    assert any(len([t for t in drp["transfers"] if t["route_id"] == rid]) >= 2 for rid in route_ids)
    target = drp["transfers"][0]
    with db_session(db_file) as conn:
        before_src = conn.execute("SELECT on_hand FROM warehouse_sku_stock WHERE sku_id=? AND warehouse_code=?", (target["sku_id"], target["from_warehouse_code"])).fetchone()["on_hand"]
        before_dst_row = conn.execute("SELECT on_hand, in_transit FROM warehouse_sku_stock WHERE sku_id=? AND warehouse_code=?", (target["sku_id"], target["to_warehouse_code"])).fetchone()
        before_dst = before_dst_row["on_hand"]
        before_dst_transit = before_dst_row["in_transit"]
    approved = client.post("/api/v1/sop/drp/approve", json={"proposal_ids": [target["proposal_id"]], "note": "单测批量下发"}, headers=hdr)
    assert approved.status_code == 200, approved.text
    approved_list = approved.json()["data"]["approved"]
    assert len(approved_list) == 1
    with db_session(db_file) as conn:
        after_src = conn.execute("SELECT on_hand FROM warehouse_sku_stock WHERE sku_id=? AND warehouse_code=?", (target["sku_id"], target["from_warehouse_code"])).fetchone()["on_hand"]
        after_dst_row = conn.execute("SELECT on_hand, in_transit FROM warehouse_sku_stock WHERE sku_id=? AND warehouse_code=?", (target["sku_id"], target["to_warehouse_code"])).fetchone()
    assert math.isclose(after_src, before_src - target["qty"], abs_tol=0.01)
    app_res = approved_list[0].get("result") or {}
    if app_res.get("mode") == "in_transit":
        assert math.isclose(after_dst_row["in_transit"], before_dst_transit + target["qty"], abs_tol=0.01)
        transit_id = app_res["transit_id"]
        rec = client.post(f"/api/v1/sop/drp/transit/{transit_id}/receive", headers=hdr)
        assert rec.status_code == 200, rec.text
        with db_session(db_file) as conn:
            final_dst = conn.execute("SELECT on_hand FROM warehouse_sku_stock WHERE sku_id=? AND warehouse_code=?", (target["sku_id"], target["to_warehouse_code"])).fetchone()["on_hand"]
        assert math.isclose(final_dst, before_dst + target["qty"], abs_tol=0.01)
    else:
        assert math.isclose(after_dst_row["on_hand"], before_dst + target["qty"], abs_tol=0.01)


def test_v7_aps_whitebox_recommendation_drag_guard_and_food_route(isolated_app):
    client, db_file = isolated_app
    hdr = _hdr(client)
    ov = client.get("/api/v1/aps/overview?horizon_days=14", headers=hdr).json()["data"]
    ap = ov["active_plan"]
    wb = ov["kpi_whitebox"]
    # 4 卡白盒与异常池计数 100% 同源
    assert wb["otd"]["total_jobs"] == ap["total_jobs"]
    assert wb["otd"]["on_time"] + wb["otd"]["late"] + wb["otd"]["overflow"] + wb["otd"]["shortage"] + wb["otd"].get("other", 0) == ap["total_jobs"]
    assert wb["risk"]["total_risk"] == sum(1 for it in ap["items"] if not (it["status"] == "已排产" and it.get("on_time")))

    # 跨页强断言：经营总览 vs APS 顶部 OTD 白盒的四类计数与明细单号 100% 一致（双向多次调用验证幂等）
    def _assert_cross_page_same_otd() -> None:
        ck = client.get("/api/v1/cockpit/overview?horizon_weeks=12", headers=hdr).json()["data"]
        ap_now = client.get("/api/v1/aps/overview?horizon_days=14", headers=hdr).json()["data"]
        ck_b = {b["key"]: b for b in ck["kpis"]["fill_breakdown"]}
        ot = ap_now["kpi_whitebox"]["otd"]
        assert ck["kpis"]["aps_total_jobs"] == ap_now["active_plan"]["total_jobs"] == ot["total_jobs"]
        assert ck["kpis"]["fill_rate_pct"] == ap_now["active_plan"]["otd_pct"]
        for key, ck_key, id_key in (
            ("on_time", "on_time", "on_time_mo_ids"),
            ("late", "late", "late_mo_ids"),
            ("overflow", "overflow", "overflow_mo_ids"),
            ("shortage", "shortage", "shortage_mo_ids"),
        ):
            assert ck_b[ck_key]["count"] == ot[key], f"{key} 计数跨页不一致：{ck_b[ck_key]} vs {ot[key]}"
            assert list(ck_b[ck_key].get("mo_ids") or []) == list(ot[id_key]), f"{key} 单号跨页不一致"
    _assert_cross_page_same_otd()
    _assert_cross_page_same_otd()
    # 真实瓶颈 = 承担风险工单数最多的产线
    risk_by_line: dict[str, int] = {}
    for it in ap["items"]:
        if not (it["status"] == "已排产" and it.get("on_time")):
            risk_by_line[it["line_code"]] = risk_by_line.get(it["line_code"], 0) + 1
    top_line = max(ap["line_summary"], key=lambda x: (risk_by_line.get(x["line_code"], 0), float(x["load_pct"])))["line_code"]
    assert ov["bottleneck_line"]["line_code"] == top_line
    rec_bn = next(r for r in ov["ai_recommendations"] if r["id"] == "REC-BOTTLENECK")
    assert rec_bn["line_code"] == top_line and rec_bn["before_after"] and rec_bn["ops"]

    # 工单详情：需求追溯 Pegging + 冷却静置/QA 放行硬等待 + 班组/模具 + BOM 损耗
    job = next(it for it in ap["items"] if it["status"] == "已排产")
    assert len(job["route_operations"]) >= 6
    assert job["cooling_hold_hours"] > 0 and job["qa_hold_hours"] > 0
    assert job["staff_count"] > 0 and job["mold_count"] > 0 and job["equipment"]
    assert job["pegging"]["demand_source"] and job["pegging"]["downstream"]
    assert all(0 < b["scrap_rate_pct"] < 20 for b in job["bom_losses"])

    # 一键应用推荐：OTD 改善并返回快照，异常计数与卡片同步
    applied = client.post("/api/v1/aps/recommendations/apply", json={"rec_id": "REC-BOTTLENECK", "horizon_days": 14}, headers=hdr)
    assert applied.status_code == 200, applied.text
    adata = applied.json()["data"]
    assert adata["snapshot_id"]
    assert adata["improvement"]["otd_after_pct"] >= adata["improvement"]["otd_before_pct"]
    assert adata["overview"]["kpi_whitebox"]["otd"]["total_jobs"] == adata["overview"]["active_plan"]["total_jobs"]

    # 物料齐套硬约束：缺料工单左移至原料 ETA 之前被硬拦截
    from backend.app.services import aps_closed_loop

    with db_session(db_file) as conn:
        wo = conn.execute(
            "SELECT mo_id, line_code, due_date, shortage_detail, material_eta_date, plan_qty FROM work_orders WHERE kitting_status = '缺料' AND COALESCE(is_frozen,0)=0 ORDER BY mo_id LIMIT 1"
        ).fetchone()
        assert wo is not None
        eta_entity = str(wo["material_eta_date"] or "")
        assert eta_entity, "缺料工单实体必须携带真实物料 ETA"
        ap_after = client.get("/api/v1/aps/overview?horizon_days=14", headers=hdr).json()["data"]
        item_match = next(it for it in ap_after["active_plan"]["items"] if it["mo_id"] == str(wo["mo_id"]))
        assert item_match["material_eta_date"] == eta_entity
        assert item_match.get("kitting_status") == "缺料" or item_match.get("status") == "缺料待排"
        blocked_msg = ""
        try:
            aps_closed_loop.drag_move_work_order(
                conn, mo_id=str(wo["mo_id"]), target_line_code=str(wo["line_code"]),
                target_start_date="2026-12-10", target_due_date=str(wo["due_date"]), factory="all", actor="tester",
            )
        except ValueError as exc:
            blocked_msg = str(exc)
        assert "物料齐套硬约束" in blocked_msg and eta_entity in blocked_msg, blocked_msg


def test_v7_clearance_playbook_and_alert_resolution(isolated_app):
    client, _ = isolated_app
    hdr = _hdr(client)
    # 滞销临期剧本：必须是促销/调拨去化 + 暂停补产，绝不误判为需求暴涨双班扩产
    started = client.post(
        "/api/v1/sandbox/event",
        json={"params": {"event_type": "clearance", "playbook_type": "slow_inventory_clearance", "alert_id": "ALT-INV", "alert_title": "滞销临期库存去化", "discount_pct": 15}, "actor": "tester"},
        headers=hdr,
    )
    assert started.status_code == 200, started.text
    sb = started.json()["data"]
    titles = [c["title"] for c in sb["candidates"]]
    assert any("促销" in t or "清仓" in t for t in titles)
    assert all("双班" not in t and "扩产" not in t for t in titles)
    sid = sb["session_id"]
    committed = client.post(f"/api/v1/sandbox/{sid}/commit", json={"actor": "tester", "note": "临期去化"}, headers=hdr)
    assert committed.status_code == 200, committed.text
    resolution = committed.json()["data"].get("alert_resolution")
    assert resolution and resolution["receipt_text"]
    ck = client.get("/api/v1/cockpit/overview", headers=hdr).json()["data"]
    assert "ALT-INV" not in [a["id"] for a in ck["alerts"]], "处置生效后对应红灯应自动熄灭"
    resolved = next(a for a in ck["resolved_alerts"] if a["id"] == "ALT-INV")
    assert resolved["resolution"]["receipt_text"]


def test_v7_negative_history_cleaned_and_traceable(isolated_app):
    _client, db_file = isolated_app
    with db_session(db_file) as conn:
        bad = conn.execute("SELECT COUNT(*) AS c FROM sales_history WHERE actual_qty < 0 OR raw_qty < 0 OR order_qty < 0").fetchone()["c"]
        assert int(bad) == 0, "历史销量底表不得残留未解释负值"
        trace = conn.execute(
            "SELECT actual_qty, quality_flag, anomaly_note FROM sales_history WHERE sku_id = 'SKU-1010' AND quality_flag LIKE '%负值%' LIMIT 1"
        ).fetchone()
        assert trace is not None, "SKU-1010 退货负值样本应保留可追溯清洗痕迹"
        assert float(trace["actual_qty"]) == 0.0
        assert "清洗" in str(trace["quality_flag"]) or "归零" in str(trace["quality_flag"])
        assert "归零" in str(trace["anomaly_note"]) and "原" in str(trace["anomaly_note"])


def test_v7_anonymous_writes_rejected_and_authenticated_trial_allowed(isolated_app):
    from fastapi.testclient import TestClient

    from backend.app.db import security
    from backend.app.main import app

    _client, _db_file = isolated_app
    anon = TestClient(app)

    # WP-01 新安全口径：未登录态下平行推演试算 / 事件剧本推演 / 自然语言推演一律 401
    assert anon.post("/api/v1/sandbox/start", json={"factory": "all"}).status_code == 401
    assert anon.post(
        "/api/v1/sandbox/event",
        json={"params": {"event_type": "clearance", "playbook_type": "slow_inventory_clearance", "alert_id": "ALT-INV", "alert_title": "滞销清仓", "discount_pct": 15}},
    ).status_code == 401
    assert anon.post("/api/v1/sim/parse-and-run", data={"text": "双12 大促 果汁软糖 500箱 12月12日交付", "factory": "all"}).status_code == 401

    # 正式落库 / 转正下发 / 全局策略 / 需求事件 / 方案发布 / 驾驶舱套用均严格 401
    assert anon.post("/api/v1/sandbox/anon-session/commit", json={"actor": "guest"}).status_code == 401
    assert anon.put("/api/v1/policies/shared", json={"updates": {"freeze_days": 5}}).status_code == 401
    assert anon.post("/api/v1/demand/events", json={"sku_id": "SKU-1001", "weekly_deltas": [{"week_start": "2026-12-07", "delta_qty": 10}], "reason": "x"}).status_code == 401
    assert anon.post("/api/v1/sim/publish", json={}).status_code == 401
    assert anon.post("/api/v1/cockpit/sandbox/apply", json={"factory": "all"}).status_code == 401

    # 认证后沙箱试算链路可正常使用（正向断言，证明鉴权不阻断合法业务）
    admin_tok = security.issue_session_token("U-ADMIN", "admin", "管理层")
    admin_hdr = {"X-Platform-Token": admin_tok}
    r_start = anon.post("/api/v1/sandbox/start", json={"factory": "all"}, headers=admin_hdr)
    assert r_start.status_code == 200, r_start.text
    sid = r_start.json()["data"]["session_id"]
    assert sid

    r_ev = anon.post(
        "/api/v1/sandbox/event",
        json={"params": {"event_type": "clearance", "playbook_type": "slow_inventory_clearance", "alert_id": "ALT-INV", "alert_title": "滞销清仓", "discount_pct": 15}},
        headers=admin_hdr,
    )
    assert r_ev.status_code == 200, r_ev.text
    ev_data = r_ev.json()["data"]
    assert ev_data["session_id"] and len(ev_data["candidates"]) >= 1

    r_sim = anon.post(
        "/api/v1/sim/parse-and-run",
        data={"text": "双12 大促 果汁软糖 500箱 12月12日交付", "factory": "all"},
        headers=admin_hdr,
    )
    assert r_sim.status_code == 200, r_sim.text
    assert r_sim.json()["data"].get("result_summary") or r_sim.json()["data"].get("summary") or r_sim.json()["data"]


def test_v7_inventory_totals_and_alternate_toggle_closed_loop(isolated_app):
    client, _ = isolated_app
    hdr = _hdr(client)
    ck = client.get("/api/v1/cockpit/overview?horizon_weeks=12", headers=hdr).json()["data"]["kpis"]
    ih = client.get("/api/v1/sop/health", headers=hdr).json()["data"]["kpis"]
    wb = client.get("/api/v1/sop/workbench?page=1&page_size=100", headers=hdr).json()["data"]
    assert ck["inventory_total_qty"] == ih["total_stock_qty"]
    assert round(wb["macro"]["on_hand_qty"] + wb["macro"]["in_transit_qty"], 0) == round(ih["total_stock_qty"], 0)
    assert round(ck["inventory_value"] / 10000.0, 1) == round(ih["total_stock_value_wan"], 1) == round(wb["macro"]["stock_value_wan"], 1)
    assert ck["inventory_slow_qty"] == ih["expiry_risk"]["near_expiry_qty"]
    assert round(ck["inventory_slow_value"], 0) == round(ih["expiry_risk"]["near_expiry_value_wan"] * 10000.0, 0)
    # 工作台必须纳入全量 SKU（含停产清库余量），避免上下两套总账打架
    dm_cnt = len(client.get("/api/v1/demand/overview", headers=hdr).json()["data"]["skus"])
    assert wb["macro"]["sku_count"] == dm_cnt and dm_cnt >= 26
    assert any(h["key"] == "discontinued" and h["count"] >= 1 for h in wb["macro"]["health"])
    assert any(it.get("is_discontinued") for it in wb["items"])

    # 替代料启用真实释放缺料工单、齐套率联动变化，并可撤销；APS 推荐只归因可释放的缺料单
    ov0 = client.get("/api/v1/aps/overview?horizon_days=14", headers=hdr).json()["data"]
    rec0 = next(r for r in ov0["ai_recommendations"] if r["id"] == "REC-ALT-MAT")
    assert rec0["target_mo_ids"] and all(mo in ("MO-2612-006", "MO-2612-003") for mo in rec0["target_mo_ids"])
    assert "MO-2612-013" not in rec0["target_mo_ids"], "无替代料的坚果礼盒不得被归因为可释放"
    base = client.get("/api/v1/sop/materials-v3", headers=hdr).json()["data"]["kpis"]
    on_resp = client.post("/api/v1/sop/alternates/M-003/toggle", json={"enabled": True, "actor": "测试"}, headers=hdr)
    assert on_resp.status_code == 200, on_resp.text
    on = on_resp.json()["data"]["kpis"]
    assert on["released_wo_count"] >= 1 and on["released_wo_count"] > base["released_wo_count"]
    assert on["blocked_wo_count"] == base["blocked_wo_count"] - on["released_wo_count"]
    assert on["kitting_rate_pct"] > base["kitting_rate_pct"]
    ov1 = client.get("/api/v1/aps/overview?horizon_days=14", headers=hdr).json()["data"]
    assert ov1["active_plan"]["shortage_jobs"] == ov0["active_plan"]["shortage_jobs"] - 1
    off = client.post("/api/v1/sop/alternates/M-003/toggle", json={"enabled": False, "actor": "测试"}, headers=hdr).json()["data"]["kpis"]
    assert off["kitting_rate_pct"] == base["kitting_rate_pct"] and off["blocked_wo_count"] == base["blocked_wo_count"]


def test_v7_governance_dates_not_after_as_of_and_work_order_eta_complete(isolated_app):
    client, db_file = isolated_app
    hdr = _hdr(client)
    gov = client.get("/api/v1/governance/center", headers=hdr).json()["data"]
    as_of = gov["as_of"]
    assert all(r["run_date"] <= as_of for r in gov["shadow"]["runs"])
    assert all(r["recon_date"] <= as_of for r in gov["reconciliation"]["history"])

    import re as _re

    def _walk_dates(obj):
        bad = []
        if isinstance(obj, dict):
            for k, v in obj.items():
                if isinstance(v, str):
                    for d in _re.findall(r"\d{4}-\d{2}-\d{2}", v):
                        if d > as_of:
                            bad.append((k, v[:80]))
                bad.extend(_walk_dates(v))
        elif isinstance(obj, list):
            for x in obj:
                bad.extend(_walk_dates(x))
        return bad
    assert _walk_dates(gov) == [], _walk_dates(gov)[:5]

    with db_session(db_file) as conn:
        rows = conn.execute("SELECT mo_id, material_eta_date, kitting_status FROM work_orders").fetchall()
        assert rows
        assert all(str(r["material_eta_date"] or "").strip() for r in rows), "全部工单实体都应补齐物料预计到货日"
        assert all(str(r["material_eta_date"])[:4].isdigit() for r in rows)
        legacy = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN ('warehouse_inventory','alternate_bom')").fetchall()]
        assert legacy == [], f"重复冗余表未清理: {legacy}"


def test_v73_polish_no_overload_box_unit_events_and_pullforward_closure(isolated_app):
    """V7.3 收尾回归：APS 无超载红格（含 L4 D6/D7）、商业活动全量「箱」单位、共识根账含促后透支严格闭合。"""
    import re

    client, _ = isolated_app
    hdr = _hdr(client)

    # 1) 全部产线日无超载红格；L4 礼盒线逐日负荷不超过 100%
    ov = client.get("/api/v1/aps/overview?horizon_days=14", headers=hdr).json()["data"]
    cal = ov["active_plan"]["daily_calendar_matrix"]
    over = [(lc, d["plan_date"], d["load_pct"]) for lc, ds in cal.items() for d in ds if d.get("is_overloaded")]
    assert over == [], f"排程不应出现超载红格: {over[:3]}"
    l4 = cal.get("L4", [])
    assert len(l4) >= 7
    assert all(float(d.get("load_pct") or 0.0) <= 100.0 for d in l4), "L4 礼盒线存在超过 100% 的异常负荷"
    assert all(not d.get("is_overloaded") for d in l4[5:7]), "L4 D6/D7 不得出现超载红格"

    # 2) 商业活动列表/原因全部统一为「箱」，不得残留「N 件」
    events = client.get("/api/v1/demand/events", headers=hdr).json()["data"]
    assert events
    for ev in events:
        for field in ("reason", "notes"):
            txt = str(ev.get(field) or "")
            assert not re.search(r"\d[\d,.]*\s*件", txt), f"{ev.get('event_id')} {field} 残留件单位: {txt}"
    e17 = next(e for e in events if e["event_id"] == "E17")
    assert "200 箱" in e17["reason"] and "件" not in e17["reason"]

    # 3) 集团共识分块账：基线 + 季节因子 + 活动 + 人工调整 − 促后透支 == 最终共识（逐箱闭合）
    board = client.get("/api/v1/demand/consensus?horizon_weeks=8", headers=hdr).json()["data"]
    blocks = board["blocks"]
    base = sum(int(b["base_qty"]) for b in blocks)
    seasonal = sum(int(b["seasonal_qty"]) for b in blocks)
    activity = sum(int(b["activity_qty"]) for b in blocks)
    manual = sum(int(b.get("manual_adj_qty") or 0) for b in blocks)
    pull = sum(int(b["pullforward_qty"]) for b in blocks)
    total = sum(int(b["consensus_qty"]) for b in blocks)
    assert pull > 0
    assert base + seasonal + activity + manual - pull == total
