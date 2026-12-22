"""V8 核心主闭环验收：全要素配置 / 标准工时产能闭合 / 效期质检与多级BOM / 可执行计划表 / 车间执行全链路回流。"""

from __future__ import annotations

import io
import json

from backend.app.db.connection import db_session


def _hdr(client):
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "123456"})
    token = (resp.json().get("data") or {}).get("token")
    assert token, f"管理员密码登录未返回 token: {resp.status_code} {resp.text}"
    return {"X-Platform-Token": token}


def _db_count(db_file, table: str) -> int:
    with db_session(db_file) as conn:
        return int(conn.execute(f"SELECT COUNT(*) AS c FROM {table}").fetchone()["c"])


def test_v8_capacity_hours_closure_multistage_and_mix_sensitivity(isolated_app):
    client, db_file = isolated_app
    hdr = _hdr(client)

    ck = client.get("/api/v1/cockpit/overview?horizon_weeks=12", headers=hdr).json()["data"]
    cap = ck["capacity_standard_hours"]
    assert cap["model"] == "standard_hours" and len(cap["weeks"]) > 0
    fc_rows = [r for r in ck["balance_trend"] if r["phase"] == "forecast"]
    assert fc_rows
    for r in fc_rows:
        assert r["demand_hours"] is not None and r["demand_hours"] >= 0
        assert r["available_hours"] is not None and r["available_hours"] >= 0
        if r["available_hours"] > 0:
            assert r["bottleneck_load_pct"] is not None
        # 物理闭合：计划产出 + 瓶颈结构性缺口 = 预测需求；设计产能 ≥ 有效产能 ≥ 计划产出
        assert abs((float(r["planned_output"] or 0) + float(r["bottleneck_gap"] or 0)) - float(r["forecast_need"] or 0)) <= 0.15
        if r["forecast_need"] and float(r["forecast_need"]) > 0:
            assert float(r["effective_capacity"] or 0) >= float(r["planned_output"] or 0) - 0.15
        assert float(r["design_capacity"] or 0) + 0.15 >= float(r["effective_capacity"] or 0)

    # 多工序跨线：SKU-1002 路线同时占用 L2（前道）与 L4（后道），产线负荷明细两线均出现
    cfg = client.get("/api/v1/core/config", headers=hdr).json()["data"]
    r1002 = next(x for x in cfg["routes"] if x["sku_id"] == "SKU-1002")
    lines_1002 = {op["line_code"] for op in r1002["operations"]}
    assert {"L2", "L4"}.issubset(lines_1002)
    first_cap_week = cap["weeks"][0]
    line_codes = {x["line_code"] for x in first_cap_week["lines"]}
    assert "L2" in line_codes and "L4" in line_codes

    # 同箱数产品结构替换（简单→复杂礼盒）：需求工时上升、等效产能箱数下降、负荷率上升
    base_peak = float(ck["kpis"]["forecast_load_peak_pct"])
    base_demand_hours = sum(float(w["demand_hours"]) for w in cap["weeks"])
    # 调慢 SKU-1002 礼盒线节拍（模拟产品结构更复杂、单箱耗时更长）
    slow_ops = []
    for op in r1002["operations"]:
        slow_ops.append(
            {
                "op_seq": op["op_seq"], "op_name": op["op_name"], "line_code": op["line_code"],
                "std_rate": max(5.0, float(op["std_rate"]) * 0.55), "wait_after_hours": op["wait_after_hours"],
                "max_wait_hours": op.get("max_wait_hours", 0), "station_count": op.get("station_count", 1),
                "crew_count": op.get("crew_count", 0), "mold_count": op.get("mold_count", 0), "aux_resource": op.get("aux_resource", ""),
            }
        )
    up = client.put("/api/v1/core/config/routing/SKU-1002", json={"operations": slow_ops, "actor": "工艺工程师"}, headers=hdr)
    assert up.status_code == 200, up.text
    ck2 = client.get("/api/v1/cockpit/overview?horizon_weeks=12", headers=hdr).json()["data"]
    def _max_line_load(ck_data, lc):
        return max(
            (float(ln["load_pct"]) for wk in ck_data["capacity_standard_hours"]["weeks"] for ln in wk.get("lines", []) if ln.get("line_code") == lc),
            default=0.0,
        )
    assert float(ck2["kpis"]["forecast_load_peak_pct"]) >= base_peak
    assert _max_line_load(ck2, "L4") > _max_line_load(ck, "L4") + 5.0
    assert _max_line_load(ck2, "L2") > _max_line_load(ck, "L2") + 5.0
    assert sum(float(w["demand_hours"]) for w in ck2["capacity_standard_hours"]["weeks"]) > base_demand_hours + 1.0
    for r in [x for x in ck2["balance_trend"] if x["phase"] == "forecast"]:
        assert abs((float(r["planned_output"] or 0) + float(r["bottleneck_gap"] or 0)) - float(r["forecast_need"] or 0)) <= 0.15

    # 品类产能缺口加总 == 全公司 KPI（跨页同源）
    total_gap = float(ck2["kpis"]["capacity_gap_units"])
    cat_sum = 0.0
    for c in ck2["filter_meta"]["categories"]:
        cc = client.get(f"/api/v1/cockpit/overview?horizon_weeks=12&category={c}", headers=hdr).json()["data"]
        cat_sum += float(cc["kpis"]["capacity_gap_units"])
    assert abs(cat_sum - total_gap) <= 0.5


def test_v8_config_drives_forecast_net_requirements_bom_and_plan(isolated_app):
    client, db_file = isolated_app
    hdr = _hdr(client)

    # 1) 动态安全库存 + 服务水平可配置即时生效
    base_nr = client.get("/api/v1/demand/net-requirements", headers=hdr).json()["data"]
    base_ss = sum(float(x["safety_stock_qty"]) for x in base_nr["items"])
    r_pol = client.put(
        "/api/v1/core/config/policy",
        json={"patch": {"dynamic_safety_stock_enabled": True, "safety_stock_service_level_pct": 99.5, "peak_prebuild_weeks": 0}, "actor": "计划经理"},
        headers=hdr,
    )
    assert r_pol.status_code == 200, r_pol.text
    nr_hi = client.get("/api/v1/demand/net-requirements", headers=hdr).json()["data"]
    assert nr_hi["dynamic_safety_stock_enabled"] is True
    assert any((x.get("safety_stock_detail") or {}).get("mode") == "dynamic" for x in nr_hi["items"])
    hi_ss = sum(float(x["safety_stock_qty"]) for x in nr_hi["items"])
    assert hi_ss != base_ss
    client.put(
        "/api/v1/core/config/policy",
        json={"patch": {"safety_stock_service_level_pct": 60.0}, "actor": "计划经理"},
        headers=hdr,
    )
    nr_lo = client.get("/api/v1/demand/net-requirements", headers=hdr).json()["data"]
    lo_ss = sum(float(x["safety_stock_qty"]) for x in nr_lo["items"])
    assert lo_ss < hi_ss
    client.put(
        "/api/v1/core/config/policy",
        json={"patch": {"dynamic_safety_stock_enabled": False, "peak_prebuild_weeks": 12, "peak_prebuild_uplift_pct": 25.0}, "actor": "计划经理"},
        headers=hdr,
    )
    nr_peak = client.get("/api/v1/demand/net-requirements", headers=hdr).json()["data"]
    assert any(float(x.get("prebuild_uplift_qty") or 0.0) > 0 for x in nr_peak["items"]), "旺季提前备货窗口内应出现备货水位抬升"
    client.put(
        "/api/v1/core/config/policy",
        json={"patch": {"peak_prebuild_weeks": 0, "peak_prebuild_uplift_pct": 15.0}, "actor": "计划经理"},
        headers=hdr,
    )

    # 2) 促销跨品蚕食：配置比例后同品类兄弟 SKU 被虹吸，主被促 SKU 活动仍计入，公式闭合
    sc0 = client.get("/api/v1/demand/scope?horizon_weeks=8", headers=hdr).json()["data"]
    sib0 = next((r for r in sc0["flat_forecast"] if r["sku_id"] in ("SKU-1009", "SKU-1002")), None)
    assert sib0 is not None
    client.put("/api/v1/core/config/policy", json={"patch": {"promo_cannibalization_pct": 40.0}, "actor": "计划经理"}, headers=hdr)
    sc1 = client.get("/api/v1/demand/scope?horizon_weeks=8", headers=hdr).json()["data"]
    has_cann = any(abs(float(r.get("cannibal_qty") or 0.0)) > 0.5 for r in sc1["flat_forecast"])
    assert has_cann, "配置促销蚕食比例后同品类兄弟 SKU 必须出现负向蚕食影响"
    board1 = client.get("/api/v1/demand/consensus?horizon_weeks=8", headers=hdr).json()["data"]
    assert board1["formula_closed"] is True
    for m in board1["matrix"]:
        lhs = m["baseline_qty"] + m["seasonal_qty"] + m["activity_qty"] + m["manual_adj_qty"] - m["pullforward_qty"]
        assert abs(lhs - m["consensus_qty"]) <= 0.05
    client.put("/api/v1/core/config/policy", json={"patch": {"promo_cannibalization_pct": 0.0}, "actor": "计划经理"}, headers=hdr)

    # 3) 新品冷启动类比映射：新增 SKU 无历史，跑预测流水线生成类比品基线，修改类比品/缩放系数改变结果
    csv_sku = "sku_id,sku_name,category,main_line,factory_code,main_channel,unit,status\nSKU-NEW-88,测试新品曲奇 180g,糕点,L2,DG,商超,箱,在售(新品)\n".encode("utf-8")
    pv = client.post("/api/v1/ingestion/preview", files={"file": ("new_sku.csv", io.BytesIO(csv_sku), "text/csv")}, headers=hdr).json()["data"]
    cm = client.post("/api/v1/ingestion/commit", json={"job_id": pv["job_id"], "save_recipe": True}, headers=hdr).json()["data"]
    assert cm["inserted_rows"] + cm["updated_rows"] == 1
    an = client.put("/api/v1/core/config/analog/SKU-NEW-88", json={"analog_sku_id": "SKU-1002", "scale_factor": 1.0, "actor": "计划经理"}, headers=hdr)
    assert an.status_code == 200, an.text
    v1 = client.post("/api/v1/demand/pipeline/run", json={"trigger_by": "新品冷启动测试"}, headers=hdr).json()["data"]["version"]
    sc_a = client.get(f"/api/v1/demand/scope?horizon_weeks=8&version={v1}", headers=hdr).json()["data"]
    new_rows = [r for r in sc_a["flat_forecast"] if r["sku_id"] == "SKU-NEW-88"]
    assert new_rows and sum(float(r["current_qty"]) for r in new_rows) > 0, "无历史新品必须通过类比品冷启动生成正预测"
    avg_a = sum(float(r["current_qty"]) for r in new_rows)
    client.put("/api/v1/core/config/analog/SKU-NEW-88", json={"analog_sku_id": "SKU-1002", "scale_factor": 2.0, "actor": "计划经理"}, headers=hdr)
    v2 = client.post("/api/v1/demand/pipeline/run", json={"trigger_by": "类比系数放大测试"}, headers=hdr).json()["data"]["version"]
    sc_b = client.get(f"/api/v1/demand/scope?horizon_weeks=8&version={v2}", headers=hdr).json()["data"]
    avg_b = sum(float(r["current_qty"]) for r in sc_b["flat_forecast"] if r["sku_id"] == "SKU-NEW-88")
    assert avg_b > avg_a * 1.3, f"类比缩放系数应改变新品冷启动预测：{avg_a} -> {avg_b}"

    # 4) 工艺路线/副资源/等待时限在线配置：净需求半成品衔接工单与可执行计划表同步生效
    rr = client.put(
        "/api/v1/core/config/routing/SKU-1002",
        json={
            "operations": [
                {"op_seq": 1, "op_name": "前道坚果焙烤配料", "line_code": "L2", "std_rate": 120.0, "wait_after_hours": 1.5, "max_wait_hours": 4.0, "station_count": 1, "crew_count": 6, "mold_count": 2, "aux_resource": "烤炉"},
                {"op_seq": 2, "op_name": "后道礼盒装盒封箱", "line_code": "L4", "std_rate": 95.0, "wait_after_hours": 0.0, "max_wait_hours": 0.0, "station_count": 2, "crew_count": 8, "mold_count": 1, "aux_resource": "装盒机"},
            ],
            "actor": "工艺工程师",
        },
        headers=hdr,
    )
    assert rr.status_code == 200, rr.text
    cfg = client.get("/api/v1/core/config", headers=hdr).json()["data"]
    ops1002 = next(x["operations"] for x in cfg["routes"] if x["sku_id"] == "SKU-1002")
    assert ops1002[0]["max_wait_hours"] == 4.0 and ops1002[0]["crew_count"] == 6 and ops1002[1]["station_count"] == 2
    # 换线/CIP 非对称矩阵在线修改
    co = client.put("/api/v1/core/config/changeover", json={"line_code": "ALL", "from_tag": "常规", "to_tag": "坚果", "duration_min": 35.0, "needs_cip": True, "actor": "工艺工程师"}, headers=hdr)
    assert co.status_code == 200 and co.json()["data"]["duration_min"] == 35.0
    cfg2 = client.get("/api/v1/core/config", headers=hdr).json()["data"]
    assert any(x["from_tag"] == "常规" and x["to_tag"] == "坚果" and x["duration_min"] == 35.0 for x in cfg2["asymmetric_changeover"])

    # 5) 多级 BOM 显式半成品：净需求展开 + 生成前道半成品工单并挂接成品工单
    nr0 = client.get("/api/v1/demand/net-requirements", headers=hdr).json()["data"]
    target = next((it for it in nr0["items"] if float(it.get("planned_order_qty") or 0) > 0), None)
    if target is None:
        client.post("/api/v1/demand/generate-work-orders", json={"factory": "all"}, headers=hdr)
        nr0 = client.get("/api/v1/demand/net-requirements", headers=hdr).json()["data"]
        target = next((it for it in nr0["items"] if float(it.get("planned_order_qty") or 0) > 0), None)
    assert target is not None
    tsku = str(target["sku_id"])
    semi_id = f"SFG-{tsku.replace('SKU-', '')}-BASE"
    b1 = client.put(
        f"/api/v1/core/config/bom/{tsku}",
        json={"items": [{"material_id": semi_id, "material_name": "前道半成品基料", "unit": "kg", "usage_per_unit": 0.5, "child_type": "半成品", "stage_name": "前道加工"}]},
        headers=hdr,
    )
    assert b1.status_code == 200, b1.text
    b2 = client.put(
        f"/api/v1/core/config/bom/{semi_id}",
        json={"sku_name": "前道半成品基料", "items": [{"material_id": "M-001", "material_name": "面粉", "unit": "kg", "usage_per_unit": 0.25, "child_type": "原料", "stage_name": "配料"}]},
        headers=hdr,
    )
    assert b2.status_code == 200, b2.text
    nr1 = client.get("/api/v1/demand/net-requirements", headers=hdr).json()["data"]
    tit = next(it for it in nr1["items"] if it["sku_id"] == tsku)
    assert tit["multi_level_bom"] is True
    assert any(s.get("explicit_semi_bom") and s["sfg_code"] == semi_id for s in nr1["semi_finished_orders"])
    assert any(x["material_id"] == semi_id for x in tit["bom_tree"])
    gen = client.post("/api/v1/demand/generate-work-orders", json={"factory": "all"}, headers=hdr)
    assert gen.status_code == 200, gen.text
    with db_session(db_file) as conn:
        semi_wos = conn.execute("SELECT mo_id, parent_mo_id, stage_label, line_code, plan_qty FROM work_orders WHERE mo_id LIKE 'MO-SF-%'").fetchall()
        assert semi_wos, "多级 BOM 必须生成前道半成品衔接工单"
        assert all(str(x["parent_mo_id"] or "").startswith("MO-") for x in semi_wos)

    # 4b) 可执行生产计划表：按 产线×日期×班次 展示开机起止时刻/工序/换线CIP/领料清单，并可导出 Excel
    plan = client.get("/api/v1/aps/executable-plan?factory=all&horizon_days=14", headers=hdr).json()["data"]
    assert plan["rows"] and plan["summary"]
    r0 = plan["rows"][0]
    for k in ("line_code", "plan_date", "shift", "start_clock", "end_clock", "mo_id", "sku_id", "op_name", "std_rate", "plan_qty", "picking_list"):
        assert k in r0
    assert ":" in r0["start_clock"] and ":" in r0["end_clock"]
    assert any(r["op_name"] and r["std_rate"] > 0 for r in plan["rows"])
    exp = client.get("/api/v1/aps/executable-plan/export?factory=all&horizon_days=14", headers=hdr)
    assert exp.status_code == 200 and exp.content[:2] == b"PK"

    # 6) 物料提前异常动态追溯：原料 → 受影响工单 → 客户订单
    trace = client.get("/api/v1/core/trace/material/M-001", headers=hdr).json()["data"]
    assert trace["affected_work_orders"] and trace["affected_orders"]
    assert trace["downstream"]["affected_skus"]


def test_v8_execution_full_closed_loop_and_shelf_life_fefo(isolated_app):
    client, db_file = isolated_app
    hdr = _hdr(client)
    anchor = "2026-12-07"

    # 选用 SKU-1002（订单 SO-2612-001 800 箱）的已排产工单 MO-2612-012，执行 部分报工 → 续排 → 完工 → 入库 → 放行 → 出货
    with db_session(db_file) as conn:
        wo = conn.execute("SELECT * FROM work_orders WHERE mo_id='MO-2612-012'").fetchone()
        assert wo is not None
        plan_qty = float(wo["plan_qty"])
        assert plan_qty >= 800
        mat_before = {
            str(r["material_id"]): float(r["on_hand"] or 0.0)
            for r in conn.execute("SELECT material_id, on_hand FROM material_inventory WHERE material_id IN ('M-002','M-021')").fetchall()
        }
        wh_before = float(conn.execute("SELECT on_hand FROM warehouse_sku_stock WHERE sku_id='SKU-1002' AND warehouse_code='WH-DG'").fetchone()["on_hand"])
        hist_before = conn.execute("SELECT COUNT(*) AS c FROM sales_history WHERE sku_id='SKU-1002'").fetchone()["c"]

    # 1) 部分报工（60%）：剩余自动滚入次日 D+1 在制续排
    part = round(plan_qty * 0.6, 0)
    rpt1 = client.post("/api/v1/execution/mes-reports", json={"mo_id": "MO-2612-012", "good_qty": part, "scrap_qty": 0, "actual_hours": 12.0, "report_date": anchor, "operator": "班长张"}, headers=hdr)
    assert rpt1.status_code == 200, rpt1.text
    d1 = rpt1.json()["data"]
    assert d1["remaining_qty"] == round(plan_qty - part, 2)
    assert d1["exec_status"] == "在制续排"
    assert d1["next_day_continuation_date"] == "2026-12-08"
    aps_after = client.get("/api/v1/aps/overview?horizon_days=14", headers=hdr).json()["data"]
    cont = next((it for it in aps_after["active_plan"]["items"] if it["mo_id"] == "MO-2612-012"), None)
    assert cont is not None and abs(float(cont["plan_qty"]) - d1["remaining_qty"]) <= 1.0
    assert str(cont.get("start_date") or "") >= "2026-12-08", "剩余在制量必须自动续排到次日"

    # 2) 二次报工完成剩余 → 已完工可入库
    rpt2 = client.post("/api/v1/execution/mes-reports", json={"mo_id": "MO-2612-012", "good_qty": d1["remaining_qty"], "scrap_qty": 0, "actual_hours": 8.0, "report_date": "2026-12-08", "operator": "班长张"}, headers=hdr)
    assert rpt2.status_code == 200, rpt2.text
    assert rpt2.json()["data"]["exec_status"] == "已完工"
    assert rpt2.json()["data"]["remaining_qty"] == 0

    # 3) 完工入库：生成待检批次（带生产日期/效期），按多级 BOM 实际消耗扣减原料库存
    rcp = client.post("/api/v1/execution/receipts", json={"mo_id": "MO-2612-012", "qty": plan_qty, "warehouse_code": "WH-DG", "production_date": anchor, "operator": "仓管李"}, headers=hdr)
    assert rcp.status_code == 200, rcp.text
    rc = rcp.json()["data"]
    batch_no = rc["batch_no"]
    assert rc["status"] == "待检"
    from datetime import date, timedelta

    with db_session(db_file) as conn:
        _shelf = int(conn.execute("SELECT shelf_life_days FROM skus WHERE sku_id='SKU-1002'").fetchone()["shelf_life_days"] or 180)
    assert rc["expiry_date"] == (date.fromisoformat(anchor) + timedelta(days=_shelf)).isoformat()
    assert len(rc["materials_consumed"]) >= 1
    with db_session(db_file) as conn:
        mat_after = {
            str(r["material_id"]): float(r["on_hand"] or 0.0)
            for r in conn.execute("SELECT material_id, on_hand FROM material_inventory WHERE material_id IN ('M-002','M-021')").fetchall()
        }
        # M-002 单耗 0.5kg/箱、M-021 礼盒内托 1 套/箱
        assert abs((mat_before["M-021"] - mat_after["M-021"]) - plan_qty) <= 0.5
        assert abs((mat_before["M-002"] - mat_after["M-002"]) - plan_qty * 0.5) <= 0.5
        wh_after_receipt = float(conn.execute("SELECT on_hand FROM warehouse_sku_stock WHERE sku_id='SKU-1002' AND warehouse_code='WH-DG'").fetchone()["on_hand"])
        assert abs((wh_after_receipt - wh_before) - plan_qty) <= 0.5

    # 4) 待检批次不可出货：未放行时销售出货必须被拦截
    ship_block = client.post("/api/v1/execution/shipments", json={"order_id": "SO-2612-001", "ship_date": "2026-12-09", "actor": "发货员", "refresh_forecast": False}, headers=hdr)
    assert ship_block.status_code == 422, ship_block.text
    assert "可用合格批次不足" in ship_block.text or "待检" in ship_block.text or "允收" in ship_block.text

    # 5) 质检放行 → 允许 FEFO 出货
    rel = client.post("/api/v1/execution/qa-release", json={"batch_no": batch_no, "decision": "release", "actor": "质检员"}, headers=hdr)
    assert rel.status_code == 200, rel.text
    assert rel.json()["data"]["batches"][0]["new_status"] == "已放行"

    # 6) 销售出货（FEFO + 客户效期红线校验 + 订单核销 + 实绩回写 + 预测刷新）
    shp = client.post("/api/v1/execution/shipments", json={"order_id": "SO-2612-001", "ship_date": "2026-12-09", "actor": "发货员", "refresh_forecast": True}, headers=hdr)
    assert shp.status_code == 200, shp.text
    sd = shp.json()["data"]
    assert abs(float(sd["qty"]) - 800.0) <= 0.1
    assert sd["shipments"] and sd["shipments"][0]["batch_no"] == batch_no
    assert sd["order"]["status"] == "已发货" and abs(float(sd["order"]["shipped_qty"]) - 800.0) <= 0.1
    assert sd["actual_writeback"]["week_start"] == "2026-12-07" and abs(float(sd["actual_writeback"]["added_qty"]) - 800.0) <= 0.1
    assert sd["forecast_refresh"]["refreshed"] is True and sd["forecast_refresh"].get("version")
    with db_session(db_file) as conn:
        wh_after_ship = float(conn.execute("SELECT on_hand FROM warehouse_sku_stock WHERE sku_id='SKU-1002' AND warehouse_code='WH-DG'").fetchone()["on_hand"])
        assert abs((wh_after_receipt - wh_after_ship) - 800.0) <= 0.5
        batch_row = conn.execute("SELECT remaining_qty, status FROM finished_goods_batches WHERE batch_no=?", (batch_no,)).fetchone()
        assert abs(float(batch_row["remaining_qty"]) - (plan_qty - 800.0)) <= 0.5
        order_row = conn.execute("SELECT status, shipped_qty FROM sales_orders WHERE order_id='SO-2612-001'").fetchone()
        assert str(order_row["status"]) == "已发货"
        sh_row = conn.execute("SELECT * FROM sales_history WHERE sku_id='SKU-1002' AND week_start='2026-12-07' AND channel='电商' AND is_duplicate='否'").fetchone()
        assert sh_row is not None and float(sh_row["actual_qty"]) >= 800.0
        ledger_cnt = conn.execute("SELECT COUNT(*) AS c FROM stock_ledger WHERE batch_no=? AND move_type='销售出货'", (batch_no,)).fetchone()["c"]
        assert ledger_cnt >= 1

    # 7) 客户效期红线 + FEFO：临期批次（剩余效期 < 33.33%）被拦截，两个合格批次按更早到期先出
    # 选 SKU-1004 的工单；先做 2 张批次，其中 1 张临期、2 张不同效期
    with db_session(db_file) as conn:
        wo2 = conn.execute("SELECT * FROM work_orders WHERE line_code='L1' AND plan_qty > 0 ORDER BY due_date, mo_id LIMIT 1").fetchone()
        assert wo2 is not None
        mo2 = str(wo2["mo_id"])
        q2 = float(wo2["plan_qty"])
        sku2 = str(wo2["sku_id"])
    r = client.post("/api/v1/execution/mes-reports", json={"mo_id": mo2, "good_qty": q2, "scrap_qty": 0, "actual_hours": 4.0, "report_date": anchor, "operator": "班长"}, headers=hdr)
    assert r.status_code == 200, r.text
    # 两个合格批次：先入库生产日期较早的 2026-12-05（更早到期），再入库 2026-12-07
    q_a = round(q2 * 0.4)
    q_b = round(q2 - q_a)
    ra = client.post("/api/v1/execution/receipts", json={"mo_id": mo2, "qty": q_a, "warehouse_code": "WH-DG", "production_date": "2026-12-05"}, headers=hdr)
    rb = client.post("/api/v1/execution/receipts", json={"mo_id": mo2, "qty": q_b, "warehouse_code": "WH-DG", "production_date": "2026-12-07"}, headers=hdr)
    assert ra.status_code == 200 and rb.status_code == 200, ra.text + rb.text
    ba, bb = ra.json()["data"]["batch_no"], rb.json()["data"]["batch_no"]
    for bn in (ba, bb):
        assert client.post("/api/v1/execution/qa-release", json={"batch_no": bn, "decision": "release"}, headers=hdr).status_code == 200
    # 临期批次：2026-06-20 生产 + 180 天 = 2026-12-17 到期，12-09 出货仅剩 8/180=4.4% < 33.33% 红线
    rn = client.post("/api/v1/execution/receipts", json={"mo_id": mo2, "qty": 0, "warehouse_code": "WH-DG", "production_date": "2026-06-20"}, headers=hdr)
    # 上面 qty=0 应被拒绝；改装为新增一小批：先报工一个微小量后入库不可行，直接用小批量工单；使用另一张工单/调整：此处直接跳过已完工工单限制，改用收货校验测试
    assert rn.status_code == 422
    # 用新建工单 MO-V8-NEAR：小批完工后按临期日期入库（先报工 50 箱），验证临期红线拦截与 FEFO 顺序
    with db_session(db_file) as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO work_orders
            (mo_id, sku_id, sku_name, line_code, line_name, factory_code, plan_qty, plan_hours, setup_hours, net_rate,
             due_date, priority, is_frozen, kitting_status, shortage_detail, mat_demand_total, mat_gap_total, max_gap_ratio,
             freeze_note, notes, pinned_start_date)
            VALUES ('MO-V8-NEAR','SKU-1004','果汁软糖 200g','L1','L1 糖果线','DG',120,1.2,0.0,100,'2026-12-10','中',0,'齐套','',0,0,0,'','V8 效期测试', '')
            """
        )
    nr = client.post("/api/v1/execution/mes-reports", json={"mo_id": "MO-V8-NEAR", "good_qty": 120, "scrap_qty": 0, "actual_hours": 1.2, "report_date": anchor, "operator": "班长"}, headers=hdr)
    assert nr.status_code == 200, nr.text
    near_rc = client.post("/api/v1/execution/receipts", json={"mo_id": "MO-V8-NEAR", "qty": 60, "warehouse_code": "WH-DG", "production_date": "2026-06-20"}, headers=hdr)
    near_bn = near_rc.json()["data"]["batch_no"]
    assert client.post("/api/v1/execution/qa-release", json={"batch_no": near_bn, "decision": "release"}, headers=hdr).status_code == 200
    # 从 SKU-1004 出货 10 箱：应跳过临期批次（剩 8 天=4.4%），命中更早到期的合格批次 ba（FEFO）
    ship2 = client.post("/api/v1/execution/shipments", json={"sku_id": "SKU-1004", "qty": 10, "channel": "商超", "ship_date": "2026-12-09", "refresh_forecast": False}, headers=hdr)
    assert ship2.status_code == 200, ship2.text
    sd2 = ship2.json()["data"]
    assert sd2["shipments"][0]["batch_no"] == ba, f"FEFO 应先扣最早到期合格批次 {ba}，实际 {sd2['shipments'][0]['batch_no']}"
    assert any(x["batch_no"] == near_bn and "允收红线" in x["reason"] for x in sd2["blocked_batches"])
    # 出货 60 箱时应仅用 ba/bb（合计 q_a+q_b），绝不使用临期 near_bn
    need_more = max(0.0, 60.0)
    if need_more > 1:
        ship3 = client.post("/api/v1/execution/shipments", json={"sku_id": "SKU-1004", "qty": need_more, "channel": "商超", "ship_date": "2026-12-09", "refresh_forecast": False}, headers=hdr)
        assert ship3.status_code == 200, ship3.text
        used = [s["batch_no"] for s in ship3.json()["data"]["shipments"]]
        assert near_bn not in used and all(b in (ba, bb) for b in used)

    # 8) 报工模板批量导入（CSV）与草稿查询
    with db_session(db_file) as conn:
        wo3 = conn.execute("SELECT mo_id, plan_qty FROM work_orders WHERE mo_id NOT IN ('MO-2612-012','MO-V8-NEAR') AND plan_qty > 0 ORDER BY mo_id LIMIT 1").fetchone()
    assert wo3 is not None
    imp_csv = f"mo_id,good_qty,scrap_qty,actual_hours,report_date\n{wo3['mo_id']},10,0,0.5,2026-12-07\n".encode("utf-8")
    imp = client.post("/api/v1/execution/mes-reports/import", files={"file": ("reports.csv", io.BytesIO(imp_csv), "text/csv")}, headers=hdr)
    assert imp.status_code == 200, imp.text
    assert imp.json()["data"]["processed"] == 1 and imp.json()["data"]["failed"] == 0
    dash = client.get("/api/v1/execution/dashboard", headers=hdr).json()["data"]
    assert dash["reports"] and dash["batches"] and dash["work_orders"]
