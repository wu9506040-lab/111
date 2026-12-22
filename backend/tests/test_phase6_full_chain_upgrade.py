"""Phase 6 行为测试：阶段 1（高精度预测与预测编排层）、阶段 2（APS 局部寻优/跨线分流/ATP 动态到料解锁/MES 节拍校准）、阶段 3（主动决策包/ROI 复盘/全链路经验路由）。"""

from __future__ import annotations

import sqlite3


def test_stage1_demand_orchestration_quantiles_and_review_flywheel(isolated_app):
    client, _ = isolated_app

    # 1. 预测编排层默认 8 算子 + 3 剧本，硬护栏 dop_cleaning_guard 不可关闭
    st = client.get("/api/v1/demand/orchestration/studio").json()["data"]
    assert len(st["operators"]) == 8
    assert len(st["playbooks"]) == 3
    assert "fva_attribution" in st

    lock_res = client.put(
        "/api/v1/demand/orchestration/operators/dop_cleaning_guard",
        json={"is_enabled": False},
    )
    assert lock_res.status_code == 422

    # 2. 运行旺季大促高精度编排（断货还原 + 外生因子入模 + Global/Top2 集成 + P10/P50/P90 + 层级调和）
    r1 = client.post(
        "/api/v1/demand/orchestration/run",
        json={
            "playbook_id": "DPB-PEAK-PROMO",
            "user_intent": "开启断货还原2倍上限，启用全局模型3折集成，拉宽P90旺季备货上界",
            "factory": "all",
        },
    )
    assert r1.status_code == 200
    d1 = r1.json()["data"]
    assert d1["status"] == "待人工审核"
    sd = d1["shadow_diff"]
    assert sd["total_12w_p10"] <= sd["total_12w_after"] <= sd["total_12w_p90"]
    assert sd["reconciled_categories"] >= 1
    assert len(d1["result_summary"]["weekly_band_series"]) == 12
    assert len(d1["result_summary"]["fva_layers"]) == 3

    # 3. 退回沉淀经验为 KB 规则并重算 v2，随后批准发布新预测版本
    r2 = client.post(
        f"/api/v1/demand/orchestration/drafts/{d1['draft_id']}/review",
        json={
            "decision": "revise",
            "feedback_text": "关闭断货还原，收紧VIF≤4.0，保守降库存导向",
            "save_as_kb_rule": True,
            "reorchestrate": True,
        },
    )
    assert r2.status_code == 200
    rev = r2.json()["data"]
    assert rev["created_rule"]["rule_id"].startswith("KB-")
    d2 = rev["new_draft"]
    assert d2 is not None and d2["version_no"] == 2
    assert d2["shadow_diff"]["uncensored_weeks"] == 0

    r3 = client.post(
        f"/api/v1/demand/orchestration/drafts/{d2['draft_id']}/review",
        json={"decision": "approve", "feedback_text": "", "save_as_kb_rule": False},
    )
    assert r3.status_code == 200
    pub = r3.json()["data"]["published"]
    assert pub["version"].startswith("v1.")

    # 4. AI 侧边栏直接编排预测并返回可批准 Action Card
    chat = client.post(
        "/api/v1/agent/chat",
        json={"question": "请用旺季大促预测剧本帮我编排预测，开启断货还原并输出P90", "context": {"page": "/demand"}, "history": []},
    ).json()["data"]
    assert any(t["tool"] == "run_ai_demand_orchestration" for t in chat["tool_calls"])
    assert chat["action_draft"]["kind"] == "demand_draft_approve"


def test_stage2_aps_cross_line_routing_atp_unlock_and_mes_calibration(isolated_app):
    client, db_path = isolated_app

    # 为测试动态 ATP 解锁，确保某缺料工单（MO-2612-006 / SKU-1003）所需缺料原料有本周内到货在途量
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    bom_mats = [str(r["material_id"]) for r in conn.execute("SELECT material_id FROM bom_items WHERE sku_id = 'SKU-1003'").fetchall()]
    for mid in bom_mats:
        conn.execute(
            "UPDATE material_inventory SET in_transit = 50000, eta_date = '2026-12-09' WHERE material_id = ?",
            (mid,),
        )
    # v14.1 将 L4 日班次校准为 12h（周产能 72h）；为触发 L4 禁加班跨线自动分流，显式注入两笔首周单使 L4 超出 72h 且尾单可完整切入备线
    for _mid, _qty, _hrs in (("MO-P6-L4-OVF1", 3054.0, 22.0), ("MO-P6-L4-OVF2", 2221.0, 16.0)):
        conn.execute(
            """
            INSERT OR REPLACE INTO work_orders
            (mo_id, sku_id, sku_name, line_code, line_name, factory_code, plan_qty, plan_hours,
             setup_hours, net_rate, due_date, priority, is_frozen, kitting_status, shortage_detail, notes)
            VALUES (?, 'SKU-1002', '酥心糖礼盒 500g', 'L4', 'L4 礼盒线', 'DG',
                    ?, ?, 0.5, 138.8, '2026-12-13', '高', 0, '齐套', '', 'Phase6 跨线分流验证工单')
            """,
            (_mid, _qty, _hrs),
        )
    conn.commit()
    conn.close()

    # 运行包含 L4 禁加班 + 跨线自动分流 + ATP 到料解锁 + 局部寻优的编排草案
    r = client.post(
        "/api/v1/aps/orchestration/run",
        json={
            "playbook_id": "PB-SPRINT",
            "user_intent": "L4禁止加班，启用跨线自动分流、在途到料ATP解锁与两阶段局部数学寻优",
            "factory": "all",
        },
    )
    assert r.status_code == 200
    draft = r.json()["data"]
    plan = draft["result_plan"]
    # L4 被禁加班后，溢出工单被跨线自动分流消除（rerouted_jobs >= 1 且 overflow_jobs == 0）
    assert plan["rerouted_jobs"] >= 1
    assert plan["overflow_jobs"] == 0
    # MO-2612-006 通过在途到料 ETA 2026-12-09 动态解锁并自周三起排产
    assert plan["atp_unlocked_jobs"] >= 1
    unlocked = next(it for it in plan["items"] if it["mo_id"] == "MO-2612-006")
    assert unlocked["atp_unlocked"] is True
    assert unlocked["status"] == "已排产"
    assert unlocked["start_date"] >= "2026-12-09"
    assert plan["optimizer_gain"]["enabled"] is True

    # 测试 MES 实绩节拍校准写回产线主数据
    exec_ov = client.get("/api/v1/execution/overview").json()["data"]
    cals = exec_ov["rate_calibrations"]
    assert len(cals) >= 1
    target_lc = cals[0]["line_code"]
    target_rate = cals[0]["suggested_net_rate"]
    cal_res = client.post(
        "/api/v1/execution/calibrate-rate",
        json={"line_code": target_lc, "new_net_rate": target_rate},
    )
    assert cal_res.status_code == 200
    assert cal_res.json()["data"]["new_net_rate"] == target_rate


def test_stage3_proactive_packs_roi_dashboard_and_experience_router(isolated_app):
    client, _ = isolated_app

    # 1. 主动巡检待拍板方案包
    pk = client.get("/api/v1/cockpit/proactive-packs").json()["data"]
    assert pk["pack_count"] >= 2
    assert all(p["endpoint"].startswith("/") and p["impact_chain"] for p in pk["packs"])

    # 2. 一句话全链路经验路由（自动归类至有限排产并绑定算子）
    rt_aps = client.post(
        "/api/v1/ops/experience/route",
        json={"experience_text": "L2线严禁加班，并启用主备产线跨线自动分流"},
    )
    assert rt_aps.status_code == 200
    d_aps = rt_aps.json()["data"]
    assert d_aps["routed_domain"] == "有限排产"
    assert d_aps["created_rule"]["rule_id"].startswith("KB-")
    assert "op_overtime_policy" in d_aps["bound_operators"]
    assert "op_alt_line_routing" in d_aps["bound_operators"]

    # 3. 一句话全链路经验路由（自动归类至需求预测并绑定算子）
    rt_dem = client.post(
        "/api/v1/ops/experience/route",
        json={"experience_text": "需求预测关闭断货还原并收紧VIF≤4.0"},
    )
    assert rt_dem.status_code == 200
    d_dem = rt_dem.json()["data"]
    assert d_dem["routed_domain"] == "需求预测"
    assert "dop_stockout_uncensor" in d_dem["bound_operators"]

    # 4. 全链路 AI 价值与 KB ROI 复盘台
    roi = client.get("/api/v1/ops/roi-dashboard").json()["data"]
    assert roi["orchestration_metrics"]["user_distilled_kb_rules"] >= 2
    assert len(roi["fva"]["layers"]) == 3
    assert len(roi["kb_ledger"]) >= 16
