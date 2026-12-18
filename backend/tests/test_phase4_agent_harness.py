"""Phase 4 行为测试：Agent Harness 异构接入、关系中台图谱、画像编排草案、对话内图表与 LLM 可视化配置。"""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_llm_config_save_mask_and_meta_reflection(isolated_app):
    client, _ = isolated_app
    r0 = client.get("/api/v1/config/llm").json()["data"]
    assert r0["configured"] is False

    # 保存本地 Ollama 配置（无需 API Key 即视为 configured）
    r1 = client.put(
        "/api/v1/config/llm",
        json={
            "provider_preset": "ollama",
            "base_url": "http://127.0.0.1:11434/v1",
            "model": "qwen2.5:14b",
            "api_key": "",
            "temperature": 0.1,
            "enabled": True,
        },
    ).json()["data"]
    assert r1["configured"] is True
    assert r1["model"] == "qwen2.5:14b"

    meta = client.get("/api/v1/meta/context").json()["data"]
    assert meta["llm_configured"] is True
    assert meta["llm_model"] == "qwen2.5:14b"

    # 测试云端密钥掩码 & 关闭后回到降级模式
    r2 = client.put(
        "/api/v1/config/llm",
        json={
            "provider_preset": "deepseek",
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-chat",
            "api_key": "sk-test-1234567890abcdef",
            "enabled": False,
        },
    ).json()["data"]
    assert r2["has_api_key"] is True
    assert "****" in r2["api_key_masked"]
    assert r2["configured"] is False


def test_ai_heterogeneous_ingestion_daily_to_weekly_and_recipe_reuse(isolated_app):
    client, _ = isolated_app
    messy_csv = (
        "货号,出库日期,出库量,销售渠道,备注杂项列\n"
        "SKU-1002,2026-12-01,120,电商,正常\n"
        "SKU-1002,2026-12-02,150,电商,正常\n"
        "SKU-1002,2026-12-03,130,电商,正常\n"
        "SKU-1002,2026-12-03,130,电商,重复行\n"
        "SKU-1002,2026-12-04,-50,电商,退货负值\n"
    ).encode("utf-8")

    # 第 1 步：AI 探查异构表（日度粒度 + 怪列名 + 异常行）
    resp = client.post(
        "/api/v1/ingestion/preview",
        files={"file": ("erp_daily_export.csv", messy_csv, "text/csv")},
    )
    assert resp.status_code == 200
    preview = resp.json()["data"]
    assert preview["detected_table"] == "sales_history"
    assert preview["granularity"] == "daily"
    assert preview["recipe_matched"] is False
    assert len(preview["auto_mapped"]) >= 3
    assert any(c["source_col"] == "备注杂项列" for c in preview["review_columns"])
    assert preview["row_stats"]["anomaly_rows"] >= 2

    # 第 2 步：人工确认入库并沉淀企业表头指纹配方
    commit = client.post(
        "/api/v1/ingestion/commit",
        json={
            "job_id": preview["job_id"],
            "target_table": "sales_history",
            "granularity": "daily",
            "unit_multiplier": 1.0,
            "skip_anomalies": True,
            "save_recipe": True,
            "recipe_name": "ERP日度出库单标准配方",
        },
    ).json()["data"]
    # 3 条干净日度记录聚合到同一周(2026-11-30 周一) = 1 条周度记录（已存在则幂等更新）；重复+负值被跳过
    assert commit["inserted_rows"] + commit["updated_rows"] == 1
    assert commit["skipped_rows"] == 2
    assert commit["saved_recipe_id"].startswith("RCP-")
    sku_total = len(client.get("/api/v1/demand/overview").json()["data"]["skus"])
    assert commit["refreshed_profiles"] == sku_total and sku_total >= 26

    # 第 3 步：再次上传同表头格式的文件，自动命中已沉淀的企业配方
    resp2 = client.post(
        "/api/v1/ingestion/preview",
        files={"file": ("erp_daily_export_next_week.csv", messy_csv, "text/csv")},
    )
    preview2 = resp2.json()["data"]
    assert preview2["recipe_matched"] is True
    assert preview2["confidence"] == 1.0


def test_entity_graph_and_flexible_metrics(isolated_app):
    client, _ = isolated_app
    g_sku = client.get("/api/v1/graph/sku/SKU-1002").json()["data"]
    assert g_sku["entity_id"] == "SKU-1002"
    assert len(g_sku["impact_chain"]) >= 4
    assert len(g_sku["upstream"]["bom_materials"]) >= 1

    # 任意取一条关联物料反查下游受影响 SKU 和工单
    mat_id = g_sku["upstream"]["bom_materials"][0]["material_id"]
    g_mat = client.get(f"/api/v1/graph/material/{mat_id}").json()["data"]
    assert any(s["sku_id"] == "SKU-1002" for s in g_mat["downstream"]["skus"])

    # 灵活指标聚合：查询 SKU-1002 2027-01 月每周预测 + chart_spec
    m = client.get("/api/v1/graph/metrics", params={"metric": "sku_forecast_series", "sku_id": "SKU-1002", "month": "2027-01"}).json()["data"]
    assert m["sku_id"] == "SKU-1002"
    assert len(m["rows"]) >= 4
    assert m["chart_spec"]["type"] == "line"
    assert len(m["chart_spec"]["data"]) == len(m["rows"])


def test_profile_analog_cold_start_draft_and_ai_enrich(isolated_app):
    client, _ = isolated_app
    analogs = client.get("/api/v1/profiles/SKU-1012/analogs").json()["data"]
    assert len(analogs["analogs"]) >= 1
    assert analogs["analogs"][0]["similarity"] > 0

    draft = client.post(
        "/api/v1/profiles/SKU-1012/scenario-draft",
        json={"scenario_type": "cold_start", "weeks": 4},
    ).json()["data"]
    assert draft["sku_id"] == "SKU-1012"
    assert len(draft["weeks"]) == 4
    assert draft["chart_spec"]["type"] == "bar"
    assert draft["submit_payload"]["auto_adopt"] is False

    # AI 深度重写画像：只增版本不覆盖历史
    before = client.get("/api/v1/profiles/SKU-1002").json()["data"]
    after = client.post("/api/v1/profiles/SKU-1002/ai-enrich").json()["data"]
    assert after["profile_version"] == before["profile_version"] + 1
    assert after["review_status"] == "unseen"


def test_agent_chat_returns_inline_chart_impact_chain_and_draft(isolated_app):
    client, _ = isolated_app
    # 1. 问看板外的单品下月预测：必须返回数字 + 动态折线图 + 上下游影响链 + 白盒证据
    r1 = client.post("/api/v1/agent/chat", json={"question": "SKU-1002 下个月每周预测情况？"}).json()["data"]
    assert r1["chart_spec"] is not None
    assert r1["chart_spec"]["type"] == "line"
    assert len(r1["impact_chain"]) >= 3
    assert any(tc["tool"] == "query_flexible_metrics" for tc in r1["tool_calls"])

    # 2. 问新品冷启动草案：必须返回可确认草案卡 + 柱状图
    r2 = client.post("/api/v1/agent/chat", json={"question": "给新品 SKU-1012 按画像类比品出冷启动草案"}).json()["data"]
    assert r2["action_draft"] is not None
    assert r2["action_draft"]["submit_payload"]["sku_id"] == "SKU-1012"
    assert r2["chart_spec"] is not None

    # 3. 问某物料上下游影响链：必须调用关系图谱穿透工具
    r3 = client.post("/api/v1/agent/chat", json={"question": "M-003 缺料影响哪些商品和工单？"}).json()["data"]
    assert any(tc["tool"] == "query_entity_graph" for tc in r3["tool_calls"])
    assert len(r3["impact_chain"]) >= 3


def test_ingestion_strips_summary_rows_and_upserts_idempotently(isolated_app):
    client, _ = isolated_app
    csv_v1 = (
        "货号,出库日期,出库量,销售渠道\n"
        "SKU-1002,2026-12-01,200,电商\n"
        "SKU-1002,2026-12-02,300,电商\n"
        "合计,,500,\n"
    ).encode("utf-8")
    p1 = client.post("/api/v1/ingestion/preview", files={"file": ("s1.csv", csv_v1, "text/csv")}).json()["data"]
    assert p1["row_stats"]["stripped_summary_rows"] == 1
    assert p1["row_stats"]["anomaly_rows"] == 0

    c1 = client.post("/api/v1/ingestion/commit", json={"job_id": p1["job_id"], "save_recipe": True}).json()["data"]
    assert c1["stripped_summary_rows"] == 1
    assert c1["inserted_rows"] + c1["updated_rows"] == 1

    # 同周次修正后重新上传：应幂等覆盖更新(updated_rows == 1, inserted_rows == 0)，不双计
    csv_v2 = (
        "货号,出库日期,出库量,销售渠道\n"
        "SKU-1002,2026-12-01,250,电商\n"
        "SKU-1002,2026-12-02,350,电商\n"
        "总计,,600,\n"
    ).encode("utf-8")
    p2 = client.post("/api/v1/ingestion/preview", files={"file": ("s2.csv", csv_v2, "text/csv")}).json()["data"]
    assert p2["recipe_matched"] is True
    c2 = client.post("/api/v1/ingestion/commit", json={"job_id": p2["job_id"], "save_recipe": True}).json()["data"]
    assert c2["updated_rows"] == 1
    assert c2["inserted_rows"] == 0
    assert c2["stripped_summary_rows"] == 1


def test_profile_follows_active_forecast_version(isolated_app):
    client, _ = isolated_app
    # 运行 8 步重算流水线发布 v1.1，并核验新版本画像读取的是 v1.1 的 12 周预测而非硬编码 v1.0
    pipe = client.post("/api/v1/demand/pipeline/run", json={"trigger_by": "版本联动测试"}).json()["data"]
    new_ver = pipe["version"]
    assert new_ver != "v1.0"

    sku_detail = client.get(f"/api/v1/demand/skus/SKU-1002?version={new_ver}").json()["data"]
    expected_12w = round(sum(float(w["current_qty"]) for w in sku_detail["forecast"]), 1)
    prof = client.get("/api/v1/profiles/SKU-1002").json()["data"]
    assert abs(float(prof["facts"]["forecast_12w_total"]) - expected_12w) <= 2.0


def test_sop_to_mps_to_aps_closed_loop(isolated_app):
    client, _ = isolated_app
    # 预览净需求建议工单
    mps = client.get("/api/v1/sop/mps/preview", params={"horizon_weeks": 2}).json()["data"]
    assert mps["total_suggested_orders"] >= 1
    first_sku = mps["items"][0]["sku_id"]

    # 提交下发所选 1 张 MPS 工单至 APS
    commit = client.post(
        "/api/v1/sop/mps/commit",
        json={"selected_skus": [first_sku], "horizon_weeks": 2},
    ).json()["data"]
    assert commit["created_count"] == 1
    new_mo_id = commit["created_mos"][0]["mo_id"]
    assert new_mo_id.startswith("MO-MPS-")
    assert "otd_pct" in commit["aps_after"]

    # 在 APS 排产工单清单中应立刻查到刚下发的 MO-MPS-*
    aps_ov = client.get("/api/v1/aps/overview").json()["data"]
    mo_ids = [x["mo_id"] for x in aps_ov["active_plan"]["items"]]
    assert new_mo_id in mo_ids


def test_agent_chat_multi_turn_memory(isolated_app):
    client, _ = isolated_app
    r1 = client.post("/api/v1/agent/chat", json={"question": "SKU-1009 下个月预测情况怎么样？"}).json()["data"]
    assert "SKU-1009" in r1["answer"]

    # 第二轮使用代词追问（不出现 SKU-1009 字样），应从 history 自动继承 SKU-1009
    r2 = client.post(
        "/api/v1/agent/chat",
        json={
            "question": "那它如果断货 20% 怎么权衡？",
            "history": [
                {"role": "user", "content": "SKU-1009 下个月预测情况怎么样？"},
                {"role": "assistant", "content": r1["answer"]},
            ],
        },
    ).json()["data"]
    assert "SKU-1009" in r2["answer"]
    assert r2["action_draft"] is not None
    assert r2["action_draft"]["submit_payload"]["sku_id"] == "SKU-1009"


def test_changeover_matrix_edit_directly_changes_aps_setup_hours(isolated_app):
    client, _ = isolated_app
    before = client.get("/api/v1/aps/overview").json()["data"]["active_plan"]["setup_hours"]
    client.put("/api/v1/config/changeover", json={"scenario": "同品类换 SKU", "duration_min": 45})
    after = client.get("/api/v1/aps/overview").json()["data"]["active_plan"]["setup_hours"]
    assert after > before


def test_urgent_order_w3_outsourcing_reduces_inhouse_hours_and_checks_kitting(isolated_app):
    client, _ = isolated_app
    sim = client.post("/api/v1/aps/urgent/simulate", json={"sku_id": "SKU-1002", "qty": 600, "due_date": "2026-12-11"}).json()["data"]
    assert "kitting_status" in sim

    w2 = client.post(
        "/api/v1/aps/urgent/commit",
        json={"sku_id": "SKU-1002", "qty": 600, "due_date": "2026-12-11", "option_id": "W2"},
    ).json()["data"]
    w3 = client.post(
        "/api/v1/aps/urgent/commit",
        json={"sku_id": "SKU-1002", "qty": 600, "due_date": "2026-12-11", "option_id": "W3"},
    ).json()["data"]
    # W3 外协包装仅占用约 35% 厂内工时，明显低于 W2 整单排产
    assert w3["scheduled_hours"] < w2["scheduled_hours"] * 0.5


def test_sop_scenario_selection_links_to_aps_plan(isolated_app):
    client, _ = isolated_app
    r0 = client.post("/api/v1/sop/scenarios/select", json={"scenario_name": "S0 基准"}).json()["data"]
    assert r0["linked_aps_plan"] == "方案A"
    assert client.get("/api/v1/aps/overview").json()["data"]["selected_plan_id"] == "方案A"

    r1 = client.post("/api/v1/sop/scenarios/select", json={"scenario_name": "S1 加班扩能"}).json()["data"]
    assert r1["linked_aps_plan"] == "方案C"
    assert client.get("/api/v1/aps/overview").json()["data"]["selected_plan_id"] == "方案C"


def test_execution_report_entry_and_real_rolling_replan(isolated_app):
    client, _ = isolated_app
    # 取一条未冻结在制工单，录入 50% 实际报工，验证滚动重排真实刷新了其剩余工时
    aps_before = client.get("/api/v1/aps/overview").json()["data"]["active_plan"]["items"]
    target = next(x for x in aps_before if not x["is_frozen"] and x["status"] == "已排产" and x["plan_hours"] >= 4.0)
    rep = client.post(
        "/api/v1/execution/reports",
        json={
            "mo_id": target["mo_id"],
            "actual_qty": round(target["plan_qty"] * 0.5),
            "actual_hours": round(target["plan_hours"] * 0.5, 1),
            "dev_cause": "正常推进中",
        },
    ).json()["data"]
    assert rep["mo_id"] == target["mo_id"]

    replan = client.post("/api/v1/execution/rolling-replan").json()["data"]
    assert target["mo_id"] in replan["progress_adjusted_mos"]


def test_data_readiness_and_multidomain_agent_action_cards(isolated_app):
    client, _ = isolated_app
    state = client.get("/api/v1/ingestion/state").json()["data"]
    assert state["readiness"]["total_domains"] == 6
    assert state["readiness"]["score_pct"] == 100.0

    # 对话提出调优工单优先级，应输出可确认 aps_move Action Card（不直接静默修改）
    r = client.post("/api/v1/agent/chat", json={"question": "把 MO-2612-014 优先级提为急"}).json()["data"]
    assert r["action_draft"] is not None
    assert r["action_draft"]["kind"] == "aps_move"
    assert r["action_draft"]["endpoint"] == "/aps/work-orders/MO-2612-014/move"

    # 对话执行数据中台完备度体检
    r_chk = client.post("/api/v1/agent/chat", json={"question": "帮我体检一下数据中台完备度，还缺什么表？"}).json()["data"]
    assert any(tc["tool"] == "check_data_readiness" for tc in r_chk["tool_calls"])
