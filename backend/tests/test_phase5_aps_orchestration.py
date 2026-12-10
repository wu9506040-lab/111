"""Phase 5 行为测试：有限排产可配置编排层（8算子 + 3剧本）、CIP深度清洗与禁加班算子、AI编排草案与人工审核沉淀KB闭环。"""

from __future__ import annotations


def test_aps_orchestration_studio_seeded_and_hard_guardrail_locked(isolated_app):
    client, _ = isolated_app
    resp = client.get("/api/v1/aps/orchestration/studio")
    assert resp.status_code == 200
    data = resp.json()["data"]

    assert len(data["operators"]) >= 12
    assert len(data["playbooks"]) == 3
    pb_ids = {p["playbook_id"] for p in data["playbooks"]}
    assert {"PB-SPRINT", "PB-LEAN", "PB-FOOD-CIP"}.issubset(pb_ids)

    # 硬护栏 op_kitting_gate (KB-010) 不可关闭
    res_lock = client.put(
        "/api/v1/aps/orchestration/operators/op_kitting_gate",
        json={"is_enabled": False},
    )
    assert res_lock.status_code == 422
    assert "禁止关闭" in res_lock.json()["message"]

    # 普通算子可自由开关与改参，并可保存为自定义剧本
    res_upd = client.put(
        "/api/v1/aps/orchestration/operators/op_maintenance_buffer",
        json={"is_enabled": True, "params": {"buffer_hours_per_line": 2.5, "target_lines": ["L4"]}},
    )
    assert res_upd.status_code == 200
    upd_op = res_upd.json()["data"]
    assert upd_op["is_enabled"] is True
    assert upd_op["params"]["buffer_hours_per_line"] == 2.5

    res_pb = client.post(
        "/api/v1/aps/orchestration/playbooks",
        json={"name": "年货礼盒安全缓冲剧本", "description": "L4 预留 2.5h 保养缓冲"},
    )
    assert res_pb.status_code == 200
    pb = res_pb.json()["data"]
    assert pb["playbook_id"].startswith("PB-CUSTOM-")
    assert pb["is_builtin"] is False


def test_aps_operators_allergen_cip_banned_overtime_and_buffer_math(isolated_app):
    client, _ = isolated_app

    # 场景 1：食品合规 + L4 禁止加班 + 过敏原按交期强制插 45 分钟 CIP 清洗 + L2 预留 2h 缓冲
    r = client.post(
        "/api/v1/aps/orchestration/run",
        json={
            "playbook_id": "PB-FOOD-CIP",
            "user_intent": "L4禁止加班，含花生和乳酸菌按交期强制插45分钟CIP清洗，L2预留2小时保养缓冲",
            "factory": "all",
        },
    )
    assert r.status_code == 200
    draft = r.json()["data"]
    assert draft["status"] == "待人工审核"
    assert draft["version_no"] == 1
    assert len(draft["trace"]) == 5
    assert any(rule["rule_id"] == "KB-010" for rule in draft["matched_rules"])

    plan = draft["result_plan"]
    # L4 禁止加班生效：L4 overtime_hours 严格为 0，overtime_allowed 为 False
    l4 = next(ls for ls in plan["line_summary"] if ls["line_code"] == "L4")
    assert l4["overtime_allowed"] is False
    assert l4["overtime_hours"] == 0.0

    # L2 预留 2h 维护缓冲生效
    l2 = next(ls for ls in plan["line_summary"] if ls["line_code"] == "L2")
    assert l2["buffer_hours"] == 2.0

    # 强制按交期排产且开启过敏原 CIP：L3 (乳酸菌->冰糖雪梨) 与 L5 (花生酥->牛肉粒) 必须产生真实 CIP 深度清洗块
    assert plan["cip_hours"] > 0
    cip_items = [it for it in plan["items"] if it.get("setup_type") == "CIP深度清洗"]
    assert len(cip_items) >= 1
    assert all(it["setup_hours"] >= 0.75 for it in cip_items)  # 45 分钟 = 0.75h

    # KB-010 硬护栏依旧生效：缺料工单绝不进入已排产
    shortage_items = [it for it in plan["items"] if it["kitting_status"] == "缺料"]
    assert len(shortage_items) >= 1
    assert all(it["status"] == "缺料待排" for it in shortage_items)


def test_aps_human_review_experience_kb_flywheel_and_reorchestrate(isolated_app):
    client, _ = isolated_app

    # 1. 先跑一版交期冲刺草案 v1
    r1 = client.post(
        "/api/v1/aps/orchestration/run",
        json={"playbook_id": "PB-SPRINT", "user_intent": "", "factory": "all"},
    )
    assert r1.status_code == 200
    d1 = r1.json()["data"]
    assert d1["status"] == "待人工审核"
    assert d1["draft_id"] == "APS-DRAFT-001"

    # 2. 计划主管退回并沉淀一条工厂经验："L4禁止加班，含花生和乳酸菌排最后做60分钟CIP清洗"
    r2 = client.post(
        f"/api/v1/aps/orchestration/drafts/{d1['draft_id']}/review",
        json={
            "decision": "revise",
            "feedback_text": "L4禁止加班，含花生和乳酸菌排最后做60分钟CIP清洗",
            "save_as_kb_rule": True,
            "reorchestrate": True,
            "actor": "排程主管",
        },
    )
    assert r2.status_code == 200
    rev = r2.json()["data"]
    assert rev["draft"]["status"] == "已退回重排"
    assert rev["created_rule"] is not None
    new_kb_id = rev["created_rule"]["rule_id"]
    assert new_kb_id.startswith("KB-")

    # 立刻重排出的 v2 草案必须自动命中刚刚沉淀的新 KB 规则，且 L4 加班为 0
    d2 = rev["new_draft"]
    assert d2 is not None
    assert d2["version_no"] == 2
    assert d2["parent_draft_id"] == d1["draft_id"]
    assert d2["status"] == "待人工审核"
    assert any(rule["rule_id"] == new_kb_id for rule in d2["matched_rules"])
    l4_v2 = next(ls for ls in d2["result_plan"]["line_summary"] if ls["line_code"] == "L4")
    assert l4_v2["overtime_allowed"] is False
    assert l4_v2["overtime_hours"] == 0.0

    # 3. 批准 v2 草案生效，验证算子库配置与审计同步落地
    r3 = client.post(
        f"/api/v1/aps/orchestration/drafts/{d2['draft_id']}/review",
        json={"decision": "approve", "feedback_text": "", "save_as_kb_rule": False, "actor": "排程主管"},
    )
    assert r3.status_code == 200
    assert r3.json()["data"]["draft"]["status"] == "已批准生效"

    # 确认 studio 生效知识库列表已包含新沉淀规则
    st = client.get("/api/v1/aps/orchestration/studio").json()["data"]
    assert any(kb["rule_id"] == new_kb_id for kb in st["active_aps_kb_rules"])


def test_agent_sidebar_run_ai_aps_orchestration_returns_action_card(isolated_app):
    client, _ = isolated_app
    resp = client.post(
        "/api/v1/agent/chat",
        json={
            "question": "请按食品合规防清洗剧本帮我编排一版排产，L2禁止加班",
            "context": {"page": "/aps", "factory": "all"},
            "history": [],
        },
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert any(t["tool"] == "run_ai_aps_orchestration" for t in data["tool_calls"])
    assert data["chart_spec"] is not None
    assert data["action_draft"] is not None
    assert data["action_draft"]["kind"] == "aps_draft_approve"
    assert "/aps/orchestration/drafts/" in data["action_draft"]["endpoint"]
