"""Phase 7 行为测试：
1. 12 步可配置 AI 诊断式数据清洗（先体检、按需选步、跳过无问题步骤、大促防误杀、硬护栏锁定）；
2. 企业自助因子工坊（零外生表自动衍生、自定义因子、CSV 外部因子导入、分品类 Pearson/Spearman/Lag/防泄漏矩阵与岭回归重算）；
3. 企业规则文档一键自动配置 4 域算子 + 不确定口径主动追问（带 owner_role）；
4. 分级自治策略 + 全局追问回答自动沉淀 KB + 一键/定时全链路智能计划。
"""

from __future__ import annotations


def test_12_step_cleaning_studio_selective_diagnosis_and_guardrail(isolated_app):
    client, _ = isolated_app

    st = client.get("/api/v1/cleaning/studio").json()["data"]
    assert len(st["operators"]) == 12
    assert len(st["playbooks"]) == 3
    assert 0 < st["profile_report"]["health_score"] <= 100

    # 硬护栏 cop_01_dirty_rows 不可关闭
    res_lock = client.put("/api/v1/cleaning/operators/cop_01_dirty_rows", json={"is_enabled": False})
    assert res_lock.status_code == 422

    # AI 按体检结果按需选步，绝不盲目全跑 12 步
    diag = client.post(
        "/api/v1/cleaning/diagnose",
        json={
            "playbook_id": "CPB-FOOD-CPG",
            "user_intent": "1箱=12件，保留大促高峰不压扁",
            "auto_execute": False,
        },
    ).json()["data"]
    assert diag["shadow_diff"]["selected_step_count"] + diag["shadow_diff"]["skipped_step_count"] == 12
    assert diag["shadow_diff"]["skipped_step_count"] >= 1  # 证明不会无脑全跑 12 步

    # 批准执行清洗草案
    app = client.post(
        f"/api/v1/cleaning/drafts/{diag['draft_id']}/apply",
        json={"decision": "approve", "feedback_text": "商超箱规按1箱=12件核算"},
    ).json()["data"]
    assert app["draft"]["status"] == "已批准生效"
    assert app["created_kb_rule_id"].startswith("KB-")


def test_enterprise_factor_studio_stratified_matrix_and_csv_import(isolated_app):
    client, _ = isolated_app

    st0 = client.get("/api/v1/factors/studio").json()["data"]
    assert len(st0["definitions"]) >= 4
    assert len(st0["categories"]) >= 3

    # 零代码创建企业自定义因子（仅适用饮料，已知未来）
    cr = client.post(
        "/api/v1/factors/studio/definitions",
        json={
            "factor_name": "暑期饮料高温脉冲",
            "factor_type": "企业自建",
            "source_mode": "auto_derived",
            "future_availability": "known_future",
            "applicable_categories": ["饮料"],
            "formula_spec": {"kind": "summer_heat"},
        },
    )
    assert cr.status_code == 200

    # 上传外部 CSV 因子表（绑定至礼盒品类）
    csv_body = (
        "week_start,value\n"
        "2026-09-21,1.0\n2026-09-28,1.2\n2026-10-05,1.4\n2026-10-12,1.6\n"
        "2026-10-19,1.8\n2026-10-26,2.0\n2026-11-02,2.4\n2026-11-09,2.8\n"
        "2026-11-16,3.0\n2026-11-23,3.2\n2026-11-30,3.5\n2026-12-07,3.8\n"
        "2026-12-14,4.0\n2026-12-21,4.2\n"
    ).encode("utf-8")
    imp = client.post(
        "/api/v1/factors/studio/import?factor_name=礼盒团购热度指数&future_availability=known_future&categories=礼盒",
        files={"file": ("gift_index.csv", csv_body, "text/csv")},
    )
    assert imp.status_code == 200
    imp_data = imp.json()["data"]
    assert imp_data["factor_name"] == "礼盒团购热度指数"
    assert imp_data["imported_points"] > 0

    # 验证分品类矩阵存在「礼盒」vs「非礼盒不适用」的分层判定（绝不全局平均误杀）
    matrix = imp_data["screening"]["matrix"]
    gift_cell = next(m for m in matrix if m["factor_name"] == "礼盒团购热度指数" and m["category"] == "礼盒")
    other_cell = next(m for m in matrix if m["factor_name"] == "礼盒团购热度指数" and m["category"] != "礼盒")
    assert gift_cell["verdict"] != "不适用"
    assert other_cell["verdict"] == "不适用"


def test_rule_doc_auto_config_clarifications_role_filter_and_scheduled_auto_plan(isolated_app):
    client, _ = isolated_app

    # 1. 上传/粘贴企业制度文档（故意不写 CIP 分钟数，验证 AI 主动生成带 owner_role 的追问！）
    sop_doc = (
        "1. 商超按箱发货 1箱=12件，双11大促高峰保留不平滑，退货按2周内红冲抵消。\n"
        "2. 饮料强受暑期高温影响，礼盒看春节年货季。\n"
        "3. 需求预测开启断货还原2倍上限。\n"
        "4. L2 禁止周末加班，含花生和乳酸菌产品需做 CIP 清洗隔离。"
    )
    parsed = client.post(
        "/api/v1/rule-docs/parse-text",
        json={"filename": "华南食品厂计划制度.md", "raw_text": sop_doc, "auto_apply": True},
    )
    assert parsed.status_code == 200
    doc_data = parsed.json()["data"]
    assert doc_data["status"] == "已自动生效"
    assert len(doc_data["extracted_rules"]) >= 5
    assert len(doc_data["clarifications"]) >= 1

    # 2. 全局追问中心支持按角色过滤（未来多角色 RBAC 无痛扩展）
    cl_all = client.get("/api/v1/clarifications?owner_role=all&status=待回答").json()["data"]
    assert len(cl_all["items"]) >= 1
    assert "排程主管" in cl_all["roles"]

    cl_aps = client.get("/api/v1/clarifications?owner_role=排程主管&status=待回答").json()["data"]["items"]
    assert len(cl_aps) >= 1
    first_cid = cl_aps[0]["clarification_id"]

    # 回答追问后自动写入 KB 并标为「已解答生效」
    ans = client.post(
        f"/api/v1/clarifications/{first_cid}/answer",
        json={"answer_value": "45 分钟 CIP 清洗（推荐）"},
    )
    assert ans.status_code == 200
    assert ans.json()["data"]["clarification"]["status"] == "已解答生效"
    assert ans.json()["data"]["clarification"]["created_kb_rule_id"].startswith("KB-")

    # 3. 分级自治策略 + 定时调度配置 + 一键全链路智能计划
    pol = client.put(
        "/api/v1/autonomy/policy",
        json={"autonomy_mode": "exception_auto", "max_demand_total_delta_pct": 12.0},
    ).json()["data"]
    assert pol["autonomy_mode"] == "exception_auto"

    sched = client.put(
        "/api/v1/auto-plan/schedule",
        json={"is_enabled": True, "cadence": "weekly", "run_weekday": 0, "run_time": "06:30"},
    ).json()["data"]
    assert sched["is_enabled"] is True
    assert sched["next_run_at"] != ""

    run_res = client.post("/api/v1/auto-plan/run", json={"factory": "all", "trigger_source": "测试一键"}).json()["data"]
    assert run_res["run_id"].startswith("AUTO-RUN-")
    assert len(run_res["steps_summary"]) == 5
    assert run_res["auto_executed_count"] >= 1
