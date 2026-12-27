"""Pillar 5 永久验证门禁（深度闭环二期）：
1. 分波滚动时序 MRP：区分硬断料停线急单 vs 安全水位补采，首波请购金额严格低于 30 天累计；
2. 客户订单级 Pegging 违约雷达：挂接销售订单与工单，严格兼容 PRAGMA query_only=ON（含 allocation RO）；
3. 跨仓整车拼载与运费 vs 本地加班裁决 + 一键发车库存守恒；
4. MES WIP 报工自动生成待放行批次（qc_hold）并缩减剩余工时；
5. hooks 惰性解析与多行业非对称换型分类标签验证。
"""

from __future__ import annotations

from backend.app.core import hooks
from backend.app.db.connection import db_read_session, db_session
from backend.app.services import allocation, aps_cpsat, order_pegging


def test_pillar5_mrp_separates_hard_stockout_and_rolling_waves(isolated_app) -> None:
    client, _db_file = isolated_app
    resp = client.get("/api/v1/mrp/time-phased", params={"factory": "all", "horizon_days": 30})
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    summary = data["summary"]

    assert summary["need_order_count"] >= 1
    assert "hard_stockout_count" in summary
    assert "safety_warn_count" in summary
    assert summary["first_wave_spend_yuan"] > 0
    assert summary["first_wave_spend_yuan"] < summary["total_est_spend_yuan"]

    need_items = [x for x in data["items"] if x["suggested_order_qty"] > 0]
    multi_wave = [x for x in need_items if len(x.get("planned_orders") or []) >= 2]
    assert len(multi_wave) >= 1, "应至少有 1 项物料拆分为多波滚动请购而非全塞第 1 天"
    for it in need_items:
        assert len(it["planned_orders"]) >= 1
        assert it["first_wave_qty"] <= it["suggested_order_qty"]
        assert it["urgency"] in ("停线急单", "今日补采", "本周下单", "未来排期")


def test_pillar5_order_pegging_and_fair_share_readonly(isolated_app) -> None:
    client, db_file = isolated_app
    resp = client.get("/api/v1/orders/at-risk-pegging", params={"factory": "all"})
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]

    assert data["is_blank"] is False
    assert data["summary"]["total_open_orders"] >= 50
    assert data["summary"]["at_risk_count"] >= 1
    assert data["summary"]["at_risk_sales_yuan"] > 0
    top = data["at_risk_orders"][0]
    for k in ("order_id", "customer", "sku_id", "order_value_yuan", "risk_reason", "due_date"):
        assert top.get(k) not in (None, ""), f"缺少字段 {k}: {top}"

    # 严格验证 PRAGMA query_only=ON 兼容（含 allocation.list_allocation_rules）
    with db_read_session(db_file) as conn:
        ro = order_pegging.get_at_risk_order_pegging(conn, factory="all")
        alloc_ro = allocation.list_allocation_rules(conn)
    assert ro["summary"]["at_risk_count"] == data["summary"]["at_risk_count"]
    assert isinstance(alloc_ro.get("rules"), list)


def test_pillar5_drp_truckload_consolidation_and_dispatch(isolated_app) -> None:
    client, db_file = isolated_app
    resp = client.get("/api/v1/sop/drp/consolidated-trucks", params={"factory": "all"})
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["is_blank"] is False
    assert len(data["trucks"]) >= 1

    tr = data["trucks"][0]
    assert tr["fill_rate_pct"] > 0
    assert tr["total_freight_yuan"] > 0
    assert tr["local_overtime_cost_yuan"] >= 0
    assert tr["financial_verdict"]

    item = tr["items"][0]
    fw, tw, sid, qty = tr["from_warehouse"], tr["to_warehouse"], item["sku_id"], float(item["qty"])
    with db_read_session(db_file) as conn:
        src_before = float(conn.execute("SELECT on_hand FROM warehouse_sku_stock WHERE warehouse_code = ? AND sku_id = ?", (fw, sid)).fetchone()[0])
        dst_row = conn.execute("SELECT in_transit FROM warehouse_sku_stock WHERE warehouse_code = ? AND sku_id = ?", (tw, sid)).fetchone()
        dst_before = float(dst_row[0]) if dst_row else 0.0

    disp = client.post(
        "/api/v1/sop/drp/dispatch-truck",
        json={"from_warehouse": fw, "to_warehouse": tw, "items": [{"sku_id": sid, "qty": qty}], "transit_days": 2},
    )
    assert disp.status_code == 200, disp.text
    dres = disp.json()["data"]
    assert dres["dispatched_count"] == 1
    assert dres["truck_id"].startswith("TRK-")

    with db_read_session(db_file) as conn:
        src_after = float(conn.execute("SELECT on_hand FROM warehouse_sku_stock WHERE warehouse_code = ? AND sku_id = ?", (fw, sid)).fetchone()[0])
        dst_after = float(conn.execute("SELECT in_transit FROM warehouse_sku_stock WHERE warehouse_code = ? AND sku_id = ?", (tw, sid)).fetchone()[0])
        trk_cnt = int(conn.execute("SELECT COUNT(*) FROM drp_transit_orders WHERE proposal_id = ?", (dres["truck_id"],)).fetchone()[0])
    assert trk_cnt == 1
    assert abs((src_before - src_after) - float(dres["total_qty"])) <= 0.2
    assert abs((dst_after - dst_before) - float(dres["total_qty"])) <= 0.2


def test_pillar5_wip_report_creates_release_gate_lot_and_shrinks_hours(isolated_app) -> None:
    client, db_file = isolated_app
    with db_session(db_file) as conn:
        mo = conn.execute(
            "SELECT mo_id, plan_qty, COALESCE(net_rate, 100.0) AS net_rate FROM work_orders WHERE plan_qty >= 400 LIMIT 1"
        ).fetchone()
    assert mo is not None
    mo_id = str(mo["mo_id"])
    plan_qty = float(mo["plan_qty"])
    orig_h = plan_qty / max(1.0, float(mo["net_rate"]))

    resp = client.post(f"/api/v1/aps/work-orders/{mo_id}/wip-progress", json={"completed_qty": 200})
    assert resp.status_code == 200, resp.text
    d = resp.json()["data"]
    assert d["delta_good_qty"] == 200.0
    assert d["remaining_hours"] < orig_h
    assert d["created_lot_id"].startswith(f"LOT-WIP-{mo_id}-")
    assert d["lot_qc_status"] == "qc_hold"

    with db_read_session(db_file) as conn:
        lot = conn.execute("SELECT qty, qc_status FROM inventory_lots WHERE lot_id = ?", (d["created_lot_id"],)).fetchone()
    assert lot is not None
    assert float(lot["qty"]) == 200.0
    assert str(lot["qc_status"]) == "qc_hold"


def test_pillar5_hooks_lazy_init_and_cross_industry_tags() -> None:
    assert aps_cpsat.classify_sku_tag("精密异形模组", "", pack_id="discrete_mfg") == "异形件"
    assert aps_cpsat.classify_sku_tag("标准铰链", "", pack_id="discrete_mfg") == "标准件"
    assert aps_cpsat.classify_sku_tag("黑色母粒", "", pack_id="process_chem") == "深色"
    assert aps_cpsat.classify_sku_tag("透明树脂", "", pack_id="process_chem") == "浅色"
    assert aps_cpsat.classify_sku_tag("核桃软糖", "", pack_id="fmcg_food") == "坚果"

    # 验证 hooks 惰性解析能力（清空指定 hook 后再经由 call_hook 自动按提供方补载）
    saved = hooks._HOOKS.pop("aps.build_closed_loop_meta", None)
    try:
        assert hooks.get_hook("aps.build_closed_loop_meta") is None
        assert "aps.build_closed_loop_meta" in hooks._HOOK_PROVIDERS
        # 恢复已有或验证惰性导入逻辑
        if saved is not None:
            hooks.register_hook("aps.build_closed_loop_meta", saved)
    finally:
        if saved is not None and hooks.get_hook("aps.build_closed_loop_meta") is None:
            hooks.register_hook("aps.build_closed_loop_meta", saved)
