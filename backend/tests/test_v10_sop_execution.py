"""V10 Track A 验收测试：库存健康 /sop + 车间执行 /execution P0/P1 修复与任意时间区间。"""

from __future__ import annotations

from backend.app.db.connection import db_session
from backend.app.services import core_loop, sop


def _hdr(client):
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "123456"})
    token = (resp.json().get("data") or {}).get("token")
    assert token, f"管理员密码登录未返回 token: {resp.status_code} {resp.text}"
    return {"X-Platform-Token": token}


def test_e01_full_reported_wo_stays_until_received_and_factory_filter(isolated_app):
    """E-01 (P0): 100% 满额报工后工单仍留在完工入库队列直到全部入库，且支持 factory 过滤。"""
    client, db_file = isolated_app
    hdr = _hdr(client)

    with db_session(db_file) as conn:
        dash0 = core_loop.get_execution_dashboard(conn)
        assert dash0["work_orders"], "应存在可执行工单"
        # 选择一个还有未报工余量的工单
        target = next(
            w for w in dash0["work_orders"]
            if float(w["plan_qty"]) > float(w["completed_qty"])
        )
        mo_id = target["mo_id"]
        remain_report = float(target["plan_qty"]) - float(target["completed_qty"])

        # 100% 满额报工
        core_loop.report_work_order(
            conn,
            mo_id=mo_id,
            good_qty=remain_report,
            scrap_qty=0.0,
            actual_hours=4.0,
            operator="测试班长",
        )
        # 报工后工单仍在队列中且 pending_receipt > 0
        dash1 = core_loop.get_execution_dashboard(conn)
        wo1 = next((w for w in dash1["work_orders"] if w["mo_id"] == mo_id), None)
        assert wo1 is not None, "100% 满额报工后工单不应从执行队列消失"
        assert float(wo1["completed_qty"]) >= float(wo1["plan_qty"])
        assert float(wo1["completed_qty"]) > float(wo1["received_qty"])

        # 全部完工入库后，received_qty == completed_qty
        remain_rcpt = float(wo1["completed_qty"]) - float(wo1["received_qty"])
        core_loop.receipt_finished_goods(
            conn,
            mo_id=mo_id,
            qty=remain_rcpt,
            warehouse_code="WH-DG",
            operator="测试仓管",
        )
        wo_db = conn.execute(
            "SELECT completed_qty, received_qty, plan_qty FROM work_orders WHERE mo_id = ?",
            (mo_id,),
        ).fetchone()
        assert abs(float(wo_db["completed_qty"]) - float(wo_db["received_qty"])) < 1e-6

        # factory 过滤验证（查询不存在的工厂返回空列表，查询全部返回全量）
        dash_none = core_loop.get_execution_dashboard(conn, factory="NON_EXISTENT_FACTORY")
        assert dash_none["work_orders"] == []

    # API 层也验证正常返回 warehouses
    r = client.get("/api/v1/execution/dashboard", headers=hdr)
    assert r.status_code == 200
    assert len(r.json()["data"]["warehouses"]) >= 1


def test_e02_reject_pending_and_frozen_batch_deducts_stock(isolated_app):
    """E-02 (P0): 待检/已冻结批次拒收时正确冲减 warehouse_sku_stock.on_hand，且不重复扣减。"""
    _, db_file = isolated_app

    with db_session(db_file) as conn:
        dash = core_loop.get_execution_dashboard(conn)
        wo = dash["work_orders"][0]
        mo_id = wo["mo_id"]
        sku_id = wo["sku_id"]
        wh = "WH-DG"

        def _wh_on_hand() -> float:
            row = conn.execute(
                "SELECT on_hand FROM warehouse_sku_stock WHERE warehouse_code = ? AND sku_id = ?",
                (wh, sku_id),
            ).fetchone()
            return float(row["on_hand"]) if row else 0.0

        core_loop.report_work_order(
            conn, mo_id=mo_id, good_qty=100.0, scrap_qty=0.0, actual_hours=2.0, operator="班长A"
        )
        before_oh = _wh_on_hand()
        # 1) 入库一个待检批次 -> on_hand 增加 50
        rcpt1 = core_loop.receipt_finished_goods(
            conn, mo_id=mo_id, qty=50.0, warehouse_code=wh, auto_release=False, operator="仓管A"
        )
        batch1 = rcpt1["batch_no"]
        assert abs(_wh_on_hand() - (before_oh + 50.0)) < 1e-6

        # 拒收待检批次 -> on_hand 冲减回 before_oh
        core_loop.release_finished_batch(conn, batch_no=batch1, decision="reject", actor="质检A")
        st1 = conn.execute("SELECT status FROM finished_goods_batches WHERE batch_no = ?", (batch1,)).fetchone()["status"]
        assert st1 == "已拒收"
        assert abs(_wh_on_hand() - before_oh) < 1e-6

        # 2) 入库第二个批次 -> 先冻结（不扣库存），再拒收 -> 正确冲减 30
        rcpt2 = core_loop.receipt_finished_goods(
            conn, mo_id=mo_id, qty=30.0, warehouse_code=wh, auto_release=False, operator="仓管A"
        )
        batch2 = rcpt2["batch_no"]
        assert abs(_wh_on_hand() - (before_oh + 30.0)) < 1e-6

        core_loop.release_finished_batch(conn, batch_no=batch2, decision="freeze", actor="质检A")
        st2_frz = conn.execute("SELECT status FROM finished_goods_batches WHERE batch_no = ?", (batch2,)).fetchone()["status"]
        assert st2_frz == "已冻结"
        assert abs(_wh_on_hand() - (before_oh + 30.0)) < 1e-6

        core_loop.release_finished_batch(conn, batch_no=batch2, decision="reject", actor="质检A")
        st2_rej = conn.execute("SELECT status FROM finished_goods_batches WHERE batch_no = ?", (batch2,)).fetchone()["status"]
        assert st2_rej == "已拒收"
        assert abs(_wh_on_hand() - before_oh) < 1e-6


def test_e03_initial_batches_unlock_and_multi_unit_shipment(isolated_app):
    """E-03 (P0): 自动初始化已放行批次解除死锁 + 多单位换算（瓶/袋 -> 箱）准确扣减批次库存。"""
    _, db_file = isolated_app

    with db_session(db_file) as conn:
        # 初始数据库 finished_goods_batches 为空，调用 dashboard 应自动初始化已放行批次
        cnt_before = int(conn.execute("SELECT COUNT(*) AS c FROM finished_goods_batches").fetchone()["c"])
        assert cnt_before == 0

        dash = core_loop.get_execution_dashboard(conn)
        assert len(dash["batches"]) > 0, "应自动按现货初始化已放行成品批次"
        assert all(b["status"] == "已放行" for b in dash["batches"])

        # 找到一笔非“箱”单位的订单（例如 瓶 或 袋）
        sub_unit_so = next(
            (s for s in dash["sales_orders"] if s["unit"] in ("瓶", "袋") and float(s["qty"]) > float(s["shipped_qty"])),
            None,
        )
        assert sub_unit_so is not None, "测试数据应包含 瓶/袋 单位销售订单"
        assert sub_unit_so["base_unit"] == "箱"
        assert float(sub_unit_so["conversion_factor"]) < 1.0
        assert sub_unit_so["conversion_hint"], "应返回真实多单位换算提示"

        sku_id = sub_unit_so["sku_id"]
        order_id = sub_unit_so["order_id"]
        # 查该 SKU 放行批次总量（箱）
        before_batch_total = float(
            conn.execute(
                "SELECT COALESCE(SUM(remaining_qty), 0) AS q FROM finished_goods_batches WHERE sku_id = ? AND status = '已放行'",
                (sku_id,),
            ).fetchone()["q"]
        )

        # 出货 240 瓶/袋（若 carton_qty=24 则等价于 10 箱）
        ship_order_qty = 240.0
        res = core_loop.ship_sales_order(
            conn,
            order_id=order_id,
            qty=ship_order_qty,
            actor="发货员测试",
            refresh_forecast=False,
        )
        expected_cases = round(ship_order_qty * float(sub_unit_so["conversion_factor"]), 4)
        assert abs(float(res["qty"]) - expected_cases) < 1e-2, "扣减箱数应按换算率折算，而非直接当箱扣"
        assert abs(float(res["order_qty_shipped"]) - ship_order_qty) < 1e-3

        after_batch_total = float(
            conn.execute(
                "SELECT COALESCE(SUM(remaining_qty), 0) AS q FROM finished_goods_batches WHERE sku_id = ? AND status = '已放行'",
                (sku_id,),
            ).fetchone()["q"]
        )
        assert abs((before_batch_total - after_batch_total) - expected_cases) < 1e-2


def test_s01_sku_detail_uses_real_batches_no_fake_b1_b2(isolated_app):
    """S-01 (P0): SKU 详情抽屉查询真实 finished_goods_batches，不再编造 B1/B2 假批次。"""
    _, db_file = isolated_app

    with db_session(db_file) as conn:
        # 触发一次带待检批次的入库，验证抽屉能显示真实待检批次
        dash = core_loop.get_execution_dashboard(conn)
        wo = dash["work_orders"][0]
        sku_id = wo["sku_id"]
        core_loop.report_work_order(
            conn, mo_id=wo["mo_id"], good_qty=50.0, scrap_qty=0.0, actual_hours=1.5, operator="班长"
        )
        rcpt = core_loop.receipt_finished_goods(
            conn, mo_id=wo["mo_id"], qty=40.0, warehouse_code="WH-DG", auto_release=False, operator="仓管"
        )
        real_batch_no = rcpt["batch_no"]

        detail = sop.get_sku_workbench_detail(conn, sku_id)
        all_batches = [b for lv in detail["levels"] for b in lv["batches"]]
        assert all_batches, "应返回真实批次列表"
        for b in all_batches:
            assert not str(b["batch_id"]).endswith("-B1"), f"不应出现编造的 B1 假批次: {b}"
            assert not str(b["batch_id"]).endswith("-B2"), f"不应出现编造的 B2 假批次: {b}"
            assert b.get("is_real_batch") is True
            assert b.get("expiry_date")

        matched = [b for b in all_batches if b["batch_no"] == real_batch_no]
        assert len(matched) == 1
        assert matched[0]["status"] == "待检"
        assert abs(float(matched[0]["qty"]) - 40.0) < 1e-6


def test_s02_workbench_dos_arithmetic_closure_and_safety_schedule(isolated_app):
    """S-02 (P0): 台账主 DOS 100% 算术闭合且保留 min_wh_dos，旺季分时段安全库存同步生效。"""
    _, db_file = isolated_app

    with db_session(db_file) as conn:
        # 设置一条当日生效的旺季分时段安全库存
        sop.update_warehouse_safety_stock(
            conn,
            sku_id="SKU-1001",
            warehouse_code="WH-DG",
            safety_stock_qty=3600.0,
            effective_from="2026-12-01",
            effective_to="2027-02-28",
            reason="春节旺季测试",
            actor="计划员",
        )

        wb = sop.get_inventory_workbench(conn, page=1, page_size=50)
        assert wb["items"]
        for it in wb["items"]:
            avg_wk = float(it["avg_wk_demand"])
            if avg_wk > 0:
                expected_dos = round(float(it["on_hand"]) / (avg_wk / 7.0), 1)
                assert abs(float(it["dos_days"]) - expected_dos) <= 0.15, (
                    f"{it['sku_id']} DOS 未算术闭合: got {it['dos_days']}, expected {expected_dos}"
                )
            assert "min_wh_dos" in it

        # 验证旺季分时段安全库存在 /sop/workbench 与 /sop/health 中一致生效
        sku1001_wb = next(x for x in wb["items"] if x["sku_id"] == "SKU-1001")
        health = sop.get_inventory_health_v3(conn)
        sku1001_h = next(x for x in health["products"] if x["sku_id"] == "SKU-1001")
        assert abs(float(sku1001_wb["safety_stock"]) - float(sku1001_h["safety_stock"])) <= 1.0


def test_s03_material_override_recalc_params_and_no_contradictory_copy(isolated_app):
    """S-03 (P1): 催料/放宽安全垫真重算并刷新工单齐套；MOQ/调拨保底真读参；消除 SKU-1004 矛盾文案。"""
    _, db_file = isolated_app

    with db_session(db_file) as conn:
        # 1) 物控放宽安全垫 + 催料改 ETA -> 缺口归零并同步更新工单 kitting_status
        mats0 = sop.get_materials_v3(conn)
        m004_before = next(m for m in mats0["materials"] if m["material_id"] == "M-004")
        assert float(m004_before["effective_gap"]) > 0

        res = sop.override_material_safety_or_eta(
            conn,
            material_id="M-004",
            relax_safety_pct=20.0,
            new_eta_date="2026-12-10",
            reason="供应商提前发货测试",
            actor="物控专员",
        )
        m004_after = next(m for m in res["materials"]["materials"] if m["material_id"] == "M-004")
        assert float(m004_after["effective_gap"]) == 0.0
        assert m004_after["status"] in ("齐套充足", "低于安全库存", "物控已处置")

        wo_row = conn.execute(
            "SELECT kitting_status FROM work_orders WHERE mo_id = 'MO-2612-003'"
        ).fetchone()
        assert wo_row and wo_row["kitting_status"] == "齐套"

        # 2) sku_inventory_params.moq_qty 和 transfer_floor_days 生效于 get_inventory_health_v3
        sop.update_sku_inventory_params(
            conn,
            sku_id="SKU-1004",
            reorder_mode="min_max",
            moq_qty=450,
            max_stock_days=35,
            transfer_floor_days=19,
            actor="测试",
        )
        health = sop.get_inventory_health_v3(conn)
        alert_1004 = next((a for a in health["alerts"] if a["sku_id"] == "SKU-1004"), None)
        if alert_1004 is not None:
            assert int(alert_1004["pallet_moq"]["moq_qty"]) == 450
            assert int(alert_1004["transfer_plan"]["transfer_floor_days"]) == 19

        # 3) 全面检查不存在“预计 XX 天内断货（N 周内不穿线）”矛盾文案
        for a in health["alerts"]:
            title = str(a.get("title") or "")
            assert not ("天内断货" in title and "不穿线" in title), f"发现矛盾文案: {a['sku_id']} -> {title}"
            if a.get("days_to_out") is None:
                assert "天内断货" not in title


def test_sop_health_arbitrary_date_range(isolated_app):
    """库存健康真·任意时间区间：支持 2/4/8/12 周及自定义起止日期动态推演。"""
    _, db_file = isolated_app

    with db_session(db_file) as conn:
        h2 = sop.get_inventory_health_v3(conn, horizon_weeks=2)
        assert h2["date_range"]["horizon_weeks"] == 2
        if h2["alerts"]:
            assert len(h2["alerts"][0]["projection_8w"]) == 2

        h12 = sop.get_inventory_health_v3(conn, horizon_weeks=12)
        assert h12["date_range"]["horizon_weeks"] == 12
        if h12["alerts"]:
            assert len(h12["alerts"][0]["projection_8w"]) == 12

        # 自定义 5 周区间 (2026-12-14 ~ 2027-01-17 = 35 天 -> 5 周)
        h_custom = sop.get_inventory_health_v3(
            conn,
            start_date="2026-12-14",
            end_date="2027-01-17",
        )
        assert h_custom["date_range"]["start_date"] == "2026-12-14"
        assert h_custom["date_range"]["end_date"] == "2027-01-17"
        assert h_custom["date_range"]["horizon_weeks"] == 5
        if h_custom["alerts"]:
            proj = h_custom["alerts"][0]["projection_8w"]
            assert len(proj) == 5
            assert proj[0]["week_start"] == "2026-12-14"
