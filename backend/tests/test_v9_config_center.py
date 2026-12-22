"""V9 配置与排障中心验收：单一数据源、真实主数据、多单位换算、真实导入隔离修正、变更审批回滚与 AI 证据链。"""

from __future__ import annotations

from backend.app.db.connection import db_session


def _hdr(client) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "123456"})
    token = (resp.json().get("data") or {}).get("token")
    assert token, f"管理员密码登录未返回 token: {resp.status_code} {resp.text}"
    return {"X-Platform-Token": token}


def _count(db_file, sql: str, params: tuple = ()) -> int:
    with db_session(db_file) as conn:
        row = conn.execute(sql, params).fetchone()
        return int(row[0] if row else 0)


def test_v9_single_source_rules_preset_diff_approval_and_rollback(isolated_app):
    client, db_file = isolated_app
    hdr = _hdr(client)

    # 启动即清理演示假数据；新接口扁平分组建模
    with db_session(db_file) as conn:
        assert conn.execute("SELECT COUNT(*) AS c FROM gov_shadow_runs").fetchone()["c"] == 0
        assert conn.execute("SELECT COUNT(*) AS c FROM trace_spans WHERE span_id LIKE 'SPN-DEMO-%'").fetchone()["c"] == 0
        assert conn.execute("SELECT COUNT(*) AS c FROM gov_unit_conversions").fetchone()["c"] == 0

    boot = client.get("/api/v1/config-center/bootstrap", headers=hdr).json()["data"]
    assert boot["rules"]["single_source"] == "planning_policies（唯一权威存储）"
    group_titles = [g["title"] for g in boot["rules"]["groups"]]
    assert len(group_titles) >= 5
    blob = " ".join(group_titles + [f["label"] for g in boot["rules"]["groups"] for f in g["fields"]])
    for banned in ("L0", "L1", "L2", "治理层", "通用制造内核"):
        assert banned not in blob, f"规则界面仍出现工程黑话：{banned}"
    assert boot["quarantine"]["pending_count"] == 0
    assert boot["quarantine"]["items"] == []
    assert boot["rules"]["preset"]["template_code"] == "fmcg_standard"

    shared = client.get("/api/v1/policies/shared", headers=hdr).json()["data"]
    assert len(shared["templates"]) == 1
    assert shared["templates"][0]["code"] == "fmcg_standard"

    # 唯一入口即时修改：冻结期 3→2、加班上限 2→3，投影表/下游排程同时变化
    r_upd = client.post(
        "/api/v1/config-center/rules",
        json={"updates": {"freeze_days": 2, "overtime_hours_cap": 3.0}, "mode": "immediate", "actor": "测试计划经理"},
        headers=hdr,
    )
    assert r_upd.status_code == 200, r_upd.text
    upd = r_upd.json()["data"]
    assert {d["key"] for d in upd["diff"]} == {"freeze_days", "overtime_hours_cap"}
    assert upd["policy"]["freeze_days"] == 2 and upd["policy"]["overtime_hours_cap"] == 3.0
    aps_after = client.get("/api/v1/aps/overview?horizon_days=14", headers=hdr).json()["data"]
    assert aps_after["freeze_days"] == 2
    shared2 = client.get("/api/v1/policies/shared", headers=hdr).json()["data"]
    assert shared2["policy"]["freeze_days"] == 2
    with db_session(db_file) as conn:
        gp = conn.execute("SELECT value_num FROM gov_policies WHERE policy_key='aps_freeze_days'").fetchone()
        assert gp and float(gp["value_num"]) == 2.0
        ac = conn.execute("SELECT value_num FROM aps_constraints WHERE item_name='加班工时上限'").fetchone()
        assert ac and float(ac["value_num"]) == 3.0
        ac_f = conn.execute("SELECT value_num FROM aps_constraints WHERE item_name='冻结期'").fetchone()
        assert ac_f and float(ac_f["value_num"]) == 2.0

    # 变更单：提交后不生效，驳回不生效，批准生效，快照可回滚
    r_cr = client.post(
        "/api/v1/config-center/rules",
        json={"updates": {"freeze_days": 4}, "mode": "pending", "actor": "测试计划经理", "note": "风险演练"},
        headers=hdr,
    )
    assert r_cr.status_code == 200, r_cr.text
    cr1 = r_cr.json()["data"]["change_request"]
    assert cr1["status"] == "待审批" and cr1["diff"] and cr1["diff"][0]["before"] == 2 and cr1["diff"][0]["after"] == 4
    assert client.get("/api/v1/policies/shared", headers=hdr).json()["data"]["policy"]["freeze_days"] == 2
    r_rej = client.post(f"/api/v1/config-center/change-requests/{cr1['cr_no']}/reject", json={"actor": "测试管理员", "reason": "不同意"}, headers=hdr)
    assert r_rej.status_code == 200 and r_rej.json()["data"]["status"] == "已驳回"
    assert client.get("/api/v1/policies/shared", headers=hdr).json()["data"]["policy"]["freeze_days"] == 2

    r_cr2 = client.post(
        "/api/v1/config-center/rules",
        json={"updates": {"freeze_days": 5}, "mode": "pending", "actor": "测试计划经理", "note": "同意后生效"},
        headers=hdr,
    )
    cr2 = r_cr2.json()["data"]["change_request"]
    r_ok = client.post(f"/api/v1/config-center/change-requests/{cr2['cr_no']}/approve", json={"actor": "测试管理员"}, headers=hdr)
    assert r_ok.status_code == 200, r_ok.text
    approved = r_ok.json()["data"]
    assert approved["status"] == "已批准" and approved["snapshot_id"].startswith("SNAP-")
    assert client.get("/api/v1/policies/shared", headers=hdr).json()["data"]["policy"]["freeze_days"] == 5
    assert client.get("/api/v1/aps/overview?horizon_days=14", headers=hdr).json()["data"]["freeze_days"] == 5

    r_back = client.post(f"/api/v1/ops/snapshots/{approved['snapshot_id']}/rollback", json={"actor": "测试管理员"}, headers=hdr)
    assert r_back.status_code == 200, r_back.text
    assert client.get("/api/v1/policies/shared", headers=hdr).json()["data"]["policy"]["freeze_days"] == 2
    assert client.get("/api/v1/aps/overview?horizon_days=14", headers=hdr).json()["data"]["freeze_days"] == 2

    # 一键回填开箱默认（仍写同一权威存储）
    r_pre = client.post("/api/v1/config-center/rules/apply-preset", json={"mode": "immediate", "actor": "测试计划经理"}, headers=hdr)
    assert r_pre.status_code == 200, r_pre.text
    assert client.get("/api/v1/policies/shared", headers=hdr).json()["data"]["policy"]["freeze_days"] == 3


def test_v9_multi_units_and_editable_master_data(isolated_app):
    client, db_file = isolated_app
    hdr = _hdr(client)

    # 单位 A：1箱=24瓶，1板=40箱（基础单位 箱）
    r1 = client.put(
        "/api/v1/config-center/units/SKU-1001",
        json={"base_unit": "箱", "conversions": [{"unit_name": "瓶", "factor_to_base": 0.041667}, {"unit_name": "板", "factor_to_base": 40}], "actor": "测试"},
        headers=hdr,
    )
    assert r1.status_code == 200, r1.text
    u1 = r1.json()["data"]
    assert u1["base_unit"] == "箱" and len(u1["conversions"]) == 3
    # 单位 B：基础 粒，1包=50粒，1捆=10包=500粒
    r2 = client.put(
        "/api/v1/config-center/units/SKU-1002",
        json={"base_unit": "粒", "conversions": [{"unit_name": "包", "factor_to_base": 50}, {"unit_name": "捆", "factor_to_base": 500}], "actor": "测试"},
        headers=hdr,
    )
    assert r2.status_code == 200, r2.text
    # 单位 C：基础 kg，1吨=1000kg
    r3 = client.put(
        "/api/v1/config-center/units/SKU-1003",
        json={"base_unit": "kg", "conversions": [{"unit_name": "吨", "factor_to_base": 1000}], "actor": "测试"},
        headers=hdr,
    )
    assert r3.status_code == 200, r3.text
    bad = client.put("/api/v1/config-center/units/SKU-1001", json={"base_unit": "箱", "conversions": [{"unit_name": "坏", "factor_to_base": 0}]}, headers=hdr)
    assert bad.status_code == 422
    boot = client.get("/api/v1/config-center/bootstrap", headers=hdr).json()["data"]
    by_sku = {u["sku_id"]: u for u in boot["units"]}
    assert by_sku["SKU-1002"]["base_unit"] == "粒"
    assert any(c["unit_name"] == "捆" and float(c["factor_to_base"]) == 500 for c in by_sku["SKU-1002"]["conversions"])

    # 产线：新增 → 编辑 → 停用
    r_ln = client.post(
        "/api/v1/config-center/lines",
        json={"line_name": "L9 测试柔性线", "factory_code": "DG", "category": "通用", "workdays_per_wk": 5, "hours_per_day": 10, "net_rate": 88, "changeover_min": 12, "status": "启用", "actor": "测试"},
        headers=hdr,
    )
    assert r_ln.status_code == 200, r_ln.text
    new_code = r_ln.json()["data"]["line"]["line_code"]
    assert new_code and new_code.startswith("L")
    boot2 = client.get("/api/v1/config-center/bootstrap", headers=hdr).json()["data"]
    assert any(l["line_code"] == new_code and float(l["hours_per_day"]) == 10.0 for l in boot2["master"]["lines"])
    r_ln_up = client.put(
        f"/api/v1/config-center/lines/{new_code}",
        json={"line_name": "L9 测试柔性线(已改名)", "hours_per_day": 9, "workdays_per_wk": 6, "net_rate": 91, "status": "启用", "actor": "测试"},
        headers=hdr,
    )
    assert r_ln_up.status_code == 200, r_ln_up.text
    assert float(r_ln_up.json()["data"]["line"]["hours_per_day"]) == 9.0
    r_ln_off = client.delete(f"/api/v1/config-center/lines/{new_code}?actor=测试", headers=hdr)
    assert r_ln_off.status_code == 200 and r_ln_off.json()["data"]["line"]["status"] == "停用"
    from backend.app.services import capacity
    with db_session(db_file) as conn:
        base = capacity.load_capacity_base(conn, factory="DG")
        assert new_code not in base["lines"], "停用产线不应再参与标准工时产能计算"

    # 停机：新增 → 编辑 → 删除
    r_dt = client.post(
        "/api/v1/config-center/downtime",
        json={"line_code": "L2", "down_type": "计划检修", "start_date": "2026-12-22", "end_date": "2026-12-22", "impact_h": 3.5, "reason": "测试停机", "event_category": "PM", "actor": "测试"},
        headers=hdr,
    )
    assert r_dt.status_code == 200, r_dt.text
    dt_id = r_dt.json()["data"]["item"]["id"]
    r_dt_up = client.post(
        "/api/v1/config-center/downtime",
        json={"id": dt_id, "line_code": "L2", "down_type": "计划检修", "start_date": "2026-12-23", "end_date": "2026-12-23", "impact_h": 5.0, "reason": "测试停机改期", "event_category": "PM", "actor": "测试"},
        headers=hdr,
    )
    assert r_dt_up.status_code == 200 and float(r_dt_up.json()["data"]["item"]["impact_h"]) == 5.0
    assert any(int(d["id"]) == int(dt_id) for d in client.get("/api/v1/config-center/bootstrap", headers=hdr).json()["data"]["master"]["downtime"])
    r_dt_del = client.delete(f"/api/v1/config-center/downtime/{dt_id}?actor=测试", headers=hdr)
    assert r_dt_del.status_code == 200
    assert all(int(d["id"]) != int(dt_id) for d in client.get("/api/v1/config-center/bootstrap", headers=hdr).json()["data"]["master"]["downtime"])

    # 换线矩阵：编辑同品类换 SKU 同步回唯一规则源；新增/删除自定义场景
    r_co = client.post("/api/v1/config-center/changeover", json={"scenario": "同品类换 SKU", "duration_min": 22, "description": "测试校准", "applicable": "同品类", "actor": "测试"}, headers=hdr)
    assert r_co.status_code == 200
    assert client.get("/api/v1/policies/shared", headers=hdr).json()["data"]["policy"]["standard_changeover_minutes"] == 22
    r_co2 = client.post("/api/v1/config-center/changeover", json={"scenario": "乳品 CIP 隔离", "duration_min": 50, "description": "测试场景", "applicable": "乳品线", "actor": "测试"}, headers=hdr)
    assert r_co2.status_code == 200
    r_co3 = client.post("/api/v1/config-center/changeover", json={"scenario": "乳品 CIP 隔离", "delete": True}, headers=hdr)
    assert r_co3.status_code == 200
    with db_session(db_file) as conn:
        assert conn.execute("SELECT 1 FROM changeover_matrix WHERE scenario='乳品 CIP 隔离'").fetchone() is None


def test_v9_real_upload_quarantine_fix_writes_back_and_zero_pending(isolated_app):
    client, db_file = isolated_app
    hdr = _hdr(client)

    # 先给 SKU-1001 配好多单位（1 箱 = 24 瓶）
    client.put(
        "/api/v1/config-center/units/SKU-1001",
        json={"base_unit": "箱", "conversions": [{"unit_name": "瓶", "factor_to_base": 0.041667}], "actor": "测试"},
        headers=hdr,
    )
    # 给 SKU-1002 配 1包=50粒（基础 粒），SKU-1003 配 1吨=1000kg（基础 kg）
    client.put("/api/v1/config-center/units/SKU-1002", json={"base_unit": "粒", "conversions": [{"unit_name": "包", "factor_to_base": 50}]}, headers=hdr)
    client.put("/api/v1/config-center/units/SKU-1003", json={"base_unit": "kg", "conversions": [{"unit_name": "吨", "factor_to_base": 1000}]}, headers=hdr)

    csv_text = "\n".join([
        "SKU,周起始,销量,单位,仓库编码,渠道",
        "SKU-1001,2027-03-01,48,瓶,WH-DG,商超",
        "SKU-1001,2027-03-08,10,托,WH-DG,商超",
        "SKU-1002,2027-03-01,5,包,,电商",
        "SKU-1003,2027-03-01,2,吨,WH-DG,商超",
        "SKU-1003,2027-03-01,2,吨,WH-DG,商超",
    ])
    r_up = client.post(
        "/api/v1/ops/import/upload",
        files={"file": ("v9_unit_warehouse.csv", csv_text.encode("utf-8"), "text/csv")},
        headers=hdr,
    )
    assert r_up.status_code == 200, r_up.text
    res = r_up.json()["data"]
    assert int(res["total_rows"]) == 5
    assert int(res["inserted_rows"]) + int(res["updated_rows"]) == 2
    assert int(res["quarantined_rows"]) == 3
    assert res["cleaning_summary"]["invalid_unit"] == 1
    assert res["cleaning_summary"]["missing_warehouse"] == 1
    assert res["cleaning_summary"]["duplicate_row"] == 1

    with db_session(db_file) as conn:
        r1001 = conn.execute("SELECT actual_qty FROM sales_history WHERE sku_id='SKU-1001' AND week_start='2027-03-01'").fetchone()
        assert r1001 and abs(float(r1001["actual_qty"]) - 2.0) < 0.02, f"48 瓶应折算为 2 箱，实际 {dict(r1001) if r1001 else None}"
        r1003 = conn.execute("SELECT actual_qty FROM sales_history WHERE sku_id='SKU-1003' AND week_start='2027-03-01'").fetchone()
        assert r1003 and abs(float(r1003["actual_qty"]) - 2000.0) < 0.01
        assert conn.execute("SELECT COUNT(*) AS c FROM sales_history WHERE sku_id='SKU-1001' AND week_start='2027-03-08'").fetchone()["c"] == 0

    q = client.get("/api/v1/config-center/quarantine", headers=hdr).json()["data"]
    assert q["pending_count"] == 3
    unit_item = next(i for i in q["items"] if "单位" in str(i["issue"]))
    wh_item = next(i for i in q["items"] if "仓库" in str(i["issue"]))
    dup_item = next(i for i in q["items"] if "重复" in str(i["issue"]))

    # 修正异常单位行：10 托改为 240 瓶（=10 箱）
    r_fix1 = client.post(
        f"/api/v1/config-center/quarantine/{unit_item['item_id']}/fix",
        json={"fields": {"sku_id": "SKU-1001", "week_start": "2027-03-08", "actual_qty": "240", "unit": "瓶", "warehouse_code": "WH-DG", "channel": "商超"}, "actor": "测试"},
        headers=hdr,
    )
    assert r_fix1.status_code == 200, r_fix1.text
    # 修正缺仓码行：5 包（=250 粒）补 WH-DG
    r_fix2 = client.post(
        f"/api/v1/config-center/quarantine/{wh_item['item_id']}/fix",
        json={"fields": {"sku_id": "SKU-1002", "week_start": "2027-03-01", "actual_qty": "5", "unit": "包", "warehouse_code": "WH-DG", "channel": "电商"}, "actor": "测试"},
        headers=hdr,
    )
    assert r_fix2.status_code == 200, r_fix2.text
    # 仍然异常（未知单位）的修正应被拒绝且保持待处置
    r_fix_bad = client.post(
        f"/api/v1/config-center/quarantine/{dup_item['item_id']}/fix",
        json={"fields": {"sku_id": "SKU-1003", "week_start": "2027-03-01", "actual_qty": "2", "unit": "未知单位", "warehouse_code": "WH-DG", "channel": "商超"}, "actor": "测试"},
        headers=hdr,
    )
    assert r_fix_bad.status_code == 422
    q_after_bad = client.get("/api/v1/config-center/quarantine", headers=hdr).json()["data"]
    assert q_after_bad["pending_count"] == 1

    r_ignore = client.post(f"/api/v1/config-center/quarantine/{dup_item['item_id']}/ignore", json={"actor": "测试"}, headers=hdr)
    assert r_ignore.status_code == 200
    q_done = client.get("/api/v1/config-center/quarantine", headers=hdr).json()["data"]
    assert q_done["pending_count"] == 0
    with db_session(db_file) as conn:
        r1001b = conn.execute("SELECT actual_qty FROM sales_history WHERE sku_id='SKU-1001' AND week_start='2027-03-08'").fetchone()
        assert r1001b and abs(float(r1001b["actual_qty"]) - 10.0) < 0.05
        r1002 = conn.execute("SELECT actual_qty FROM sales_history WHERE sku_id='SKU-1002' AND week_start='2027-03-01'").fetchone()
        assert r1002 and abs(float(r1002["actual_qty"]) - 250.0) < 0.5


def test_v9_ai_evidence_chain_and_trace_filters(isolated_app):
    client, db_file = isolated_app
    hdr = _hdr(client)

    # 1) AI 问答证据链
    r_chat = client.post(
        "/api/v1/agent/chat",
        json={"question": "SKU-1001 库存与缺口如何？", "context": {"factory": "all"}},
        headers=hdr,
    )
    assert r_chat.status_code == 200, r_chat.text
    trace_id = r_chat.json()["data"]["trace_id"]
    assert trace_id

    lst = client.get("/api/v1/traces/evidence", headers=hdr).json()["data"]
    chat_items = [i for i in lst["items"] if i["trace_id"] == trace_id]
    assert chat_items and chat_items[0]["module"] == "ai_chat" and chat_items[0]["status"] == "ok"

    ev = client.get(f"/api/v1/traces/{trace_id}/evidence", headers=hdr).json()["data"]
    assert "SKU-1001" in ev["question"]
    assert ev["final_answer"] and len(ev["final_answer"]) > 20
    assert len(ev["steps"]) >= 3
    tool_steps = [s for s in ev["steps"] if s["span_kind"] == "tool"]
    assert tool_steps, "证据链缺少工具调用步骤"
    assert any(str(s["input"]).strip() not in ("", "{}") for s in tool_steps), "工具步骤缺少入参"
    assert any(str(s["output"]).strip() not in ("", "None") for s in tool_steps), "工具步骤缺少返回数据"
    assert any(s["citations"] for s in tool_steps) or ev["citations"], "证据链缺少数据引用/规则来源"
    assert all("steps" in ev and "started_at" in ev for _ in [0])

    # 2) 排产诊断、智能清洗诊断、上传导入各自生成真实证据链
    r_diag = client.get("/api/v1/aps/diagnostics?factory=all", headers=hdr)
    assert r_diag.status_code == 200
    r_clean = client.post("/api/v1/cleaning/diagnose", json={"user_intent": "检查销量脏点", "auto_execute": False, "actor": "测试"}, headers=hdr)
    assert r_clean.status_code == 200, r_clean.text
    csv_text = "SKU,周起始,销量,单位,仓库编码\nSKU-1001,2027-04-05,1,箱,WH-DG\n"
    r_up = client.post("/api/v1/ops/import/upload", files={"file": ("trace_import.csv", csv_text.encode("utf-8"), "text/csv")}, headers=hdr)
    assert r_up.status_code == 200, r_up.text

    all_tr = client.get("/api/v1/traces/evidence", headers=hdr).json()["data"]
    mods = {i["module"] for i in all_tr["items"]}
    assert {"ai_chat", "aps_diag", "ai_cleaning", "data_import"}.issubset(mods), f"缺少模块证据链：{mods}"

    for mod in ("ai_chat", "aps_diag", "ai_cleaning", "data_import"):
        flt = client.get("/api/v1/traces/evidence", headers=hdr, params={"module": mod}).json()["data"]
        assert flt["items"], f"模块筛选 {mod} 无结果"
        assert all(x["module"] == mod for x in flt["items"])
        first = flt["items"][0]
        detail = client.get(f"/api/v1/traces/{first['trace_id']}/evidence", headers=hdr).json()["data"]
        assert detail["steps"]
        assert detail["final_answer"] or detail["steps"][0]["output"] or detail["steps"][0]["data_recalled"] is not None

    ok_only = client.get("/api/v1/traces/evidence", headers=hdr, params={"status": "ok"}).json()["data"]
    assert ok_only["items"] and all(x["status"] == "ok" for x in ok_only["items"])
    err_only = client.get("/api/v1/traces/evidence", headers=hdr, params={"status": "error"}).json()["data"]
    assert all(x["status"] == "error" for x in err_only["items"])
    future = client.get("/api/v1/traces/evidence", headers=hdr, params={"since": "2099-01-01"}).json()["data"]
    assert future["items"] == []

    # 3) 演示 Trace 已被彻底清除
    with db_session(db_file) as conn:
        assert conn.execute("SELECT COUNT(*) AS c FROM trace_spans WHERE span_id LIKE 'SPN-DEMO-%'").fetchone()["c"] == 0


def test_v9_tooltip_metrics_cost_rate_and_legacy_change_request_guard(isolated_app):
    """悬浮窗指标口径一致性：临期资金/健康度分母/换线停机费率来自单一规则；历史无 Diff 变更单不可空批准。"""
    client, db_file = isolated_app
    hdr = _hdr(client)

    ck = client.get("/api/v1/cockpit/overview?horizon_weeks=12", headers=hdr).json()["data"]
    k = ck["kpis"]
    sop = client.get("/api/v1/sop/health?factory=all&warehouse=all&category=all", headers=hdr).json()["data"]
    # 临期资金占用口径：经营总览=库存健康临期占压，不等于全网总库存资金
    assert float(k["inventory_slow_value"]) == round(float(sop["kpis"]["expiry_risk"]["near_expiry_value_wan"]) * 10000, 1)
    assert float(k["inventory_slow_value"]) < float(k["inventory_value"])
    # 库存健康五色占比分母必须等于 SKU×仓组合数，所有分仓 Top SKU 占比均已计算
    total_slots = int(sop["kpis"]["health_total_slots"])
    expected_slots = len(sop["products"]) * len(sop["warehouses"])
    assert total_slots == sum(int(b["count"]) for b in sop["kpis"]["health_buckets"]) == expected_slots
    assert total_slots >= 78
    assert abs(sum(float(b["pct"]) for b in sop["kpis"]["health_buckets"]) - 100.0) <= 0.2
    for w in sop["warehouses"]:
        for ts in w.get("top_skus") or []:
            assert ts.get("share_pct") is not None and 0 < float(ts["share_pct"]) <= 100.0

    # 换线/CIP 停机损失单价来自计划规则，可由配置中心修改并即时驱动 APS 成本白盒
    pol = client.get("/api/v1/policies/shared", headers=hdr).json()["data"]["policy"]
    assert float(pol["changeover_downtime_cost_per_hour"]) == 380.0
    aps0 = client.get("/api/v1/aps/overview?horizon_days=14", headers=hdr).json()["data"]
    cb0 = aps0["cost_breakdown"]
    assert float(cb0["changeover_cost_rate_yuan"]) == 380.0
    assert abs(float(cb0["setup_cip_loss_yuan"]) - (float(cb0["setup_hours"]) + float(cb0["cip_hours"])) * 380.0) <= 1.0
    r_upd = client.post(
        "/api/v1/config-center/rules",
        json={"updates": {"changeover_downtime_cost_per_hour": 500.0}, "mode": "immediate", "actor": "测试"},
        headers=hdr,
    )
    assert r_upd.status_code == 200, r_upd.text
    aps1 = client.get("/api/v1/aps/overview?horizon_days=14", headers=hdr).json()["data"]
    cb1 = aps1["cost_breakdown"]
    assert float(cb1["changeover_cost_rate_yuan"]) == 500.0
    assert float(cb1["setup_cip_loss_yuan"]) > float(cb0["setup_cip_loss_yuan"])

    # 历史无 Diff 的变更单不能批准生效
    with db_session(db_file) as conn:
        conn.execute(
            "INSERT INTO gov_change_requests (cr_no, created_at, scenario, scope, kpi_preview_json, status, actor, note, kind, before_json, after_json, diff_json, payload_json) "
            "VALUES ('CR-LEGACY-01','2026-12-01 09:00:00','历史沙箱记录','历史','{}','待审批','系统','','policy','{}','{}','[]','{}')"
        )
    r_bad = client.post("/api/v1/config-center/change-requests/CR-LEGACY-01/approve", json={"actor": "测试"}, headers=hdr)
    assert r_bad.status_code == 422
    assert "历史" in r_bad.text or "差异" in r_bad.text


def test_v9_pipeline_batch_ids_unique_under_rapid_runs(isolated_app):
    """同秒连续触发预测重算不得因批次号撞号触发唯一键冲突（原 time.time()%100 偶发缺陷）。"""
    client, _ = isolated_app
    hdr = _hdr(client)
    ids = []
    for i in range(3):
        r = client.post("/api/v1/demand/pipeline/run", json={"trigger_by": f"连跑批次号测试{i}", "actor": "测试"}, headers=hdr)
        assert r.status_code == 200, r.text
        ids.append(r.json()["data"]["batch_id"])
    assert len(set(ids)) == 3, f"连续预测批次号重复：{ids}"
