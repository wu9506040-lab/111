"""Phase 2 行为与数值测试：S&OP 产能与齐套、APS 硬约束与多方案求解、插单模拟、执行回流与审核知识库。"""

from __future__ import annotations


def test_sop_capacity_bottleneck_and_bom_kitting(isolated_app):
    client, _ = isolated_app
    ov = client.get("/api/v1/sop/overview").json()["data"]
    bal = {x["month"]: x["capacity_qty"] for x in ov["monthly_balance"]}
    # V8 标准工时口径：月度等效产能箱数 >0 且需求/计划产出/瓶颈缺口逐月闭合
    assert all(v > 0 for v in bal.values()) and len(bal) >= 3
    for x in ov["monthly_balance"]:
        assert abs((x["capacity_qty"] - x["demand_qty"]) - x["gap_qty"]) <= 0.2
        assert abs((x["planned_output_qty"] + x["bottleneck_gap_qty"]) - x["demand_qty"]) <= 0.2
        assert x["demand_hours"] > 0 and x["available_hours"] > 0
    assert str(ov["kpis"]["bottleneck_line"]).endswith("线")
    assert ov["kpis"]["bottleneck_load_pct"] > 100.0

    mat = client.get("/api/v1/sop/materials").json()["data"]
    assert len(mat["materials"]) >= 28
    assert len(mat["work_order_kitting"]) >= 32
    short_wos = [w for w in mat["work_order_kitting"] if w["kitting_status"] == "缺料"]
    assert len(short_wos) >= 2


def test_aps_hard_constraints_plans_and_urgent_whatif(isolated_app):
    client, _ = isolated_app
    ov = client.get("/api/v1/aps/overview").json()["data"]
    plans = {p["plan_id"]: p for p in ov["plans_comparison"]}

    # 1) 缺料不排产（KB-010）：三套方案均保留缺料待排工单
    for pid, p in plans.items():
        assert p["shortage_jobs"] >= 2, f"{pid} 未拦截缺料工单"

    # 2) 换线优先方案 B 的换线工时 <= 交期优先方案 A
    assert plans["方案B"]["setup_hours"] <= plans["方案A"]["setup_hours"]

    # 3) 加班扩能方案 C 的排不下工单数 <= 方案 A，且准时率 >= 方案 A
    assert plans["方案C"]["overflow_jobs"] <= plans["方案A"]["overflow_jobs"]
    assert plans["方案C"]["otd_pct"] >= plans["方案A"]["otd_pct"]

    # 4) 冻结期工单禁止移动（KB-014）
    active_items = ov["active_plan"]["items"]
    frozen_mo = next((x["mo_id"] for x in active_items if x["is_frozen"]), None)
    assert frozen_mo is not None
    r_freeze = client.post(
        f"/api/v1/aps/work-orders/{frozen_mo}/move",
        json={"new_due_date": "2026-12-13"},
    )
    assert r_freeze.status_code == 422
    assert r_freeze.json()["code"] == "WORK_ORDER_MOVE_REJECTED"

    # 5) 急单插单模拟不改数据库，确认提交才新增工单
    before_jobs = ov["active_plan"]["total_jobs"]
    r_sim = client.post(
        "/api/v1/aps/urgent/simulate",
        json={"sku_id": "SKU-1002", "qty": 800, "due_date": "2026-12-11"},
    )
    assert r_sim.status_code == 200
    assert len(r_sim.json()["data"]["options"]) == 3
    assert client.get("/api/v1/aps/overview").json()["data"]["active_plan"]["total_jobs"] == before_jobs

    r_commit = client.post(
        "/api/v1/aps/urgent/commit",
        json={"sku_id": "SKU-1002", "qty": 800, "due_date": "2026-12-11", "option_id": "W1"},
    )
    assert r_commit.status_code == 200
    assert client.get("/api/v1/aps/overview").json()["data"]["active_plan"]["total_jobs"] == before_jobs + 1


def test_execution_feedback_and_review_to_kb_loop(isolated_app):
    client, _ = isolated_app
    # 1) 执行偏差回流更新换线矩阵
    fb = client.post("/api/v1/execution/feedback", json={"cause_code": "R03"})
    assert fb.status_code == 200
    assert "校准" in fb.json()["data"]["applied_action"]

    # 2) 审核待办采纳并自动回流知识库规则 + 联动更新需求事件 E04
    act = client.post(
        "/api/v1/ops/reviews/R1/act",
        json={"action": "adopt", "conclusion": "确认内托缺货影响，按建议下调", "write_kb_rule": True},
    )
    assert act.status_code == 200
    res = act.json()["data"]
    assert res["status"] == "已采纳"
    assert res["created_rule_id"].startswith("KB-")
    assert "E04" in res["updated_events"]

    # 3) 强制底线规则 KB-010 不允许停用
    r_forbid = client.patch("/api/v1/ops/knowledge-rules/KB-010", json={"status": "停用"})
    assert r_forbid.status_code == 422
