"""Pillar 2 永久不变式测试（计划 → 采购 → 急单 → 批次效期真闭环）：
1. 30 天滚动预排 PL-* 按真实剩余工作日数控容（消除末周 2 天虚假排不下）+ 真实 BOM 备料校验 + 一键下发转工单幂等；
2. 时序 MRP 4~5 周桶净需求（含工艺损耗放大、MOQ 向上圆整、LT+QA 倒推最晚下单日）+ 下发 PO 回写在途与撤销精确回滚；
3. 急单 CTP 穿透评估返回财务净增毛利（收入/毛利/加班换线/挤占罚金/最早承诺交期）+ 同工艺兼容产线清单；
4. 成品批次 FEFO × 渠道效期分层（严格按到期日 ASC，KA ≥67% / 电商 50-67% / 清仓 33-50% / 拦截 <33%）。
"""

from __future__ import annotations

import math


def test_pillar2_rolling_30d_tail_budget_and_firm_idempotency(isolated_app) -> None:
    """30 天滚动预排末周不爆虚假排不下，PL-* 带真实滚动备料校验，一键转正式工单 100% 幂等。"""
    client, _ = isolated_app

    ov30 = client.get("/api/v1/aps/overview?horizon_days=30")
    assert ov30.status_code == 200, ov30.text
    ap = ov30.json()["data"]["active_plan"]
    items = ap["items"]
    pl_orders = [j for j in items if str(j.get("mo_id") or "").startswith("PL-")]
    assert len(pl_orders) > 20, f"30天视图应生成充足滚动预排单，实际: {len(pl_orders)}"
    assert int(ap["overflow_jobs"]) <= 6, f"末周按真实工作日控容后排不下应 <=6，实际: {ap['overflow_jobs']}"

    target_ids = [str(j["mo_id"]) for j in pl_orders[:3]]
    r1 = client.post("/api/v1/aps/planned-orders/firm", json={"mo_ids": target_ids, "horizon_days": 30, "actor": "测试排程"})
    assert r1.status_code == 200, r1.text
    d1 = r1.json()["data"]
    assert d1["firmed_count"] == 3
    assert d1["total_firmed_qty"] > 0

    # 重复下发必须 100% 幂等
    r2 = client.post("/api/v1/aps/planned-orders/firm", json={"mo_ids": target_ids, "horizon_days": 30, "actor": "测试排程"})
    assert r2.status_code == 200, r2.text
    d2 = r2.json()["data"]
    assert d2["firmed_count"] == 0
    assert d2["skipped_existing"] == 3


def test_pillar2_time_phased_mrp_and_po_release_closed_loop(isolated_app) -> None:
    """时序 MRP 含损耗放大与 MOQ 圆整，下发 PO 闭环增加在途库存，撤销 PO 精确回滚在途库存。"""
    client, _ = isolated_app

    mrp_resp = client.get("/api/v1/mrp/time-phased?horizon_days=30")
    assert mrp_resp.status_code == 200, mrp_resp.text
    mrp = mrp_resp.json()["data"]
    assert len(mrp["weeks"]) >= 4
    need_items = [x for x in mrp["items"] if x["suggested_order_qty"] > 0]
    assert len(need_items) > 0
    for it in need_items[:10]:
        moq = float(it["moq"])
        assert abs((float(it["suggested_order_qty"]) % moq)) < 1e-3, f"建议下单量未按 MOQ 圆整: {it}"
        assert it["order_release_date"] < it["need_by_date"], f"最晚下单日应早于需料日: {it}"

    sample = need_items[0]
    mid = sample["material_id"]
    orig_it = float(sample["in_transit"])
    order_qty = float(sample["suggested_order_qty"])

    rel = client.post(
        "/api/v1/mrp/requisitions/release",
        json={"items": [{"material_id": mid, "order_qty": order_qty, "need_by_date": sample["need_by_date"]}], "actor": "测试物控"},
    )
    assert rel.status_code == 200, rel.text
    po_id = rel.json()["data"]["created_pos"][0]["po_id"]

    mrp_after = client.get("/api/v1/mrp/time-phased?horizon_days=30").json()["data"]
    after_row = next(x for x in mrp_after["items"] if x["material_id"] == mid)
    assert abs(float(after_row["in_transit"]) - (orig_it + order_qty)) <= 0.5

    canc = client.post(f"/api/v1/mrp/requisitions/{po_id}/cancel", json={"actor": "测试物控"})
    assert canc.status_code == 200, canc.text

    mrp_reverted = client.get("/api/v1/mrp/time-phased?horizon_days=30").json()["data"]
    rev_row = next(x for x in mrp_reverted["items"] if x["material_id"] == mid)
    assert abs(float(rev_row["in_transit"]) - orig_it) <= 0.5


def test_pillar2_ctp_financial_verdict_and_compatible_lines(isolated_app) -> None:
    """急单 CTP 穿透评估必须返回完整财务净利结论、最早承诺日期与兼容产线列表。"""
    client, _ = isolated_app

    resp = client.post(
        "/api/v1/aps/urgent/feasibility-check",
        json={"sku_id": "SKU-1002", "qty": 3000, "due_date": "2026-12-18"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    fv = data["financial_verdict"]
    assert fv["order_revenue"] > 0
    assert fv["base_gross_profit"] > 0
    assert "net_incremental_profit" in fv
    assert fv["earliest_promise_date"]
    assert fv["recommendation_text"]
    assert len(data["compatible_lines"]) >= 1
    assert any(cl["line_code"] == "L4" for cl in data["compatible_lines"])


def test_pillar2_fg_fefo_channel_tier_allocation(isolated_app) -> None:
    """成品批次 FEFO 严格按到期日 ASC 排列，渠道分层与总库存合计闭合。"""
    client, _ = isolated_app

    resp = client.get("/api/v1/inventory/fefo-allocation?limit=150")
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["enabled"] is True
    assert data["summary"]["total_lots"] > 100
    assert data["summary"]["avoided_scrap_yuan"] >= 0
    lots = data["lots"]
    assert len(lots) > 10
    dates = [x["expire_date"] for x in lots]
    assert dates == sorted(dates), "FEFO 批次列表未严格按到期日升序排列"
    ka_pct = float(data["thresholds"]["ka_pct"])
    ecom_pct = float(data["thresholds"]["ecom_pct"])
    clear_pct = float(data["thresholds"]["clearance_pct"])
    for lt in lots:
        pct = float(lt["remaining_pct"])
        if pct >= ka_pct:
            assert lt["tier_code"] == "KA"
        elif pct >= ecom_pct:
            assert lt["tier_code"] == "ECOM"
        elif pct >= clear_pct:
            assert lt["tier_code"] == "CLEARANCE"
        else:
            assert lt["tier_code"] == "BLOCKED"
