"""V7 深度升级验收测试：数据底盘 / 共识治理 / 库存联动排产 / DRP / APS 白盒与硬约束 / 控制塔消灯回执。"""

from __future__ import annotations

import math

from backend.app.db.connection import db_session


def _hdr(client):
    admin = client.post("/api/v1/auth/switch", json={"username": "admin"}).json()["data"]
    return {"X-Platform-Token": admin["token"]}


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
        before_dst = conn.execute("SELECT on_hand FROM warehouse_sku_stock WHERE sku_id=? AND warehouse_code=?", (target["sku_id"], target["to_warehouse_code"])).fetchone()["on_hand"]
    approved = client.post("/api/v1/sop/drp/approve", json={"proposal_ids": [target["proposal_id"]], "note": "单测批量下发"}, headers=hdr)
    assert approved.status_code == 200, approved.text
    assert len(approved.json()["data"]["approved"]) == 1
    with db_session(db_file) as conn:
        after_src = conn.execute("SELECT on_hand FROM warehouse_sku_stock WHERE sku_id=? AND warehouse_code=?", (target["sku_id"], target["from_warehouse_code"])).fetchone()["on_hand"]
        after_dst = conn.execute("SELECT on_hand FROM warehouse_sku_stock WHERE sku_id=? AND warehouse_code=?", (target["sku_id"], target["to_warehouse_code"])).fetchone()["on_hand"]
    assert math.isclose(after_src, before_src - target["qty"], abs_tol=0.01)
    assert math.isclose(after_dst, before_dst + target["qty"], abs_tol=0.01)


def test_v7_aps_whitebox_recommendation_drag_guard_and_food_route(isolated_app):
    client, db_file = isolated_app
    hdr = _hdr(client)
    ov = client.get("/api/v1/aps/overview?horizon_days=14", headers=hdr).json()["data"]
    ap = ov["active_plan"]
    wb = ov["kpi_whitebox"]
    # 4 卡白盒与异常池计数 100% 同源
    assert wb["otd"]["total_jobs"] == ap["total_jobs"]
    assert wb["otd"]["on_time"] + wb["otd"]["late"] + wb["otd"]["overflow"] + wb["otd"]["shortage"] == ap["total_jobs"]
    assert wb["risk"]["total_risk"] == sum(1 for it in ap["items"] if not (it["status"] == "已排产" and it.get("on_time")))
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
            "SELECT mo_id, line_code, due_date, shortage_detail FROM work_orders WHERE kitting_status = '缺料' AND COALESCE(is_frozen,0)=0 ORDER BY mo_id LIMIT 1"
        ).fetchone()
        assert wo is not None
        blocked_msg = ""
        try:
            aps_closed_loop.drag_move_work_order(
                conn, mo_id=str(wo["mo_id"]), target_line_code=str(wo["line_code"]),
                target_start_date="2026-12-10", target_due_date=str(wo["due_date"]), factory="all", actor="tester",
            )
        except ValueError as exc:
            blocked_msg = str(exc)
        assert "物料齐套硬约束" in blocked_msg, blocked_msg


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
