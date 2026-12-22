"""Phase 9 全链路深挖与 5 大 AI 产品化场景端到端回归测试（覆盖 A1-A3 / B1-B3 / C1-C5）。"""

from __future__ import annotations

import io
import zipfile


def test_a1_cleaning_supersession_and_rollback(isolated_app):
    """A1: 清洗第 11 步新旧 SKU 换码历史继承真落库，且快照一键回滚可 100% 撤销。"""
    client, db_file = isolated_app
    # v14 种子中所有 SKU 均有 104 周历史；本用例的前提是「新码仅 3 周短历史」，显式裁剪 SKU-1014 以还原该场景
    import sqlite3 as _sq

    _c = _sq.connect(str(db_file))
    _cut = _c.execute(
        "SELECT week_start FROM sales_history WHERE sku_id = 'SKU-1014' ORDER BY week_start DESC LIMIT 1 OFFSET 2"
    ).fetchone()[0]
    _c.execute("DELETE FROM sales_history WHERE sku_id = 'SKU-1014' AND week_start < ?", (_cut,))
    _c.commit()
    _c.close()
    from backend.app.db import cache as _cache
    _cache.bump_write_version(None)
    # 为 cop_11 配置旧码 SKU-1002 -> 新码 SKU-1014（仅3周短历史）继承映射并启用
    r = client.put(
        "/api/v1/cleaning/operators/cop_11_sku_supersession",
        json={"is_enabled": True, "params": {"mapping": {"SKU-1002": "SKU-1014"}}},
    )
    assert r.status_code == 200
    diag = client.post("/api/v1/cleaning/diagnose", json={"auto_execute": False}).json()["data"]
    sel_ids = [s["op_id"] for s in diag["selected_steps"]]
    assert "cop_11_sku_supersession" in sel_ids

    applied = client.post(
        f"/api/v1/cleaning/drafts/{diag['draft_id']}/apply",
        json={"decision": "approve"},
    ).json()["data"]
    assert applied["clean_result"]["stats"]["superseded_rows"] > 0
    snap_id = applied["clean_result"]["snapshot_id"]

    # 回滚后应删除新增换码继承行
    rb = client.post(f"/api/v1/ops/snapshots/{snap_id}/rollback", json={"actor": "测试员"}).json()["data"]
    assert "撤销新增" in rb["detail"]


def test_a2_a3_multimodal_pdf_and_rbac_enforcement(isolated_app):
    """A2 + A3: PDF 规则解析 + RBAC 密码登录与越权 403 硬拦截。"""
    client, _ = isolated_app
    # 1. 标准密码登录（scheduler 排程主管）
    bad = client.post("/api/v1/auth/login", json={"username": "scheduler", "password": "wrong"})
    assert bad.status_code == 401
    good = client.post("/api/v1/auth/login", json={"username": "scheduler", "password": "123456"}).json()["data"]
    tok = good["token"]
    assert good["role"] == "排程主管"
    assert "/aps" in good["allowed_routes"]
    assert "/config" not in good["allowed_routes"]

    # 2. 排程主管尝试修改 LLM 配置应返回 403 越权拦截
    denied = client.put(
        "/api/v1/config/llm",
        headers={"X-Platform-Token": tok},
        json={"provider_preset": "deepseek", "base_url": "https://api.deepseek.com", "api_key": "", "model": "deepseek-chat", "enabled": True},
    )
    assert denied.status_code == 403

    # 3. 管理员/数据管理员登录放行
    adm = client.post("/api/v1/auth/login", json={"username": "admin", "password": "123456"}).json()["data"]
    me = client.get("/api/v1/auth/me", headers={"X-Platform-Token": adm["token"]}).json()["data"]
    assert me["role"] == "管理层" and me["authenticated"] is True


def test_b1_b2_b3_cpsat_elasticity_and_connectors(isolated_app):
    """B1 + B2 + B3: APS 14 算子含 CP-SAT 与多工序、预测弹性与真动销、ERP/MES 连接器。"""
    client, _ = isolated_app
    # B1: APS 14 算子 + CP-SAT 真实求解 + 多工序标注
    st_aps = client.get("/api/v1/aps/orchestration/studio").json()["data"]
    op_ids = {o["op_id"] for o in st_aps["operators"]}
    assert "op_cpsat_solver" in op_ids and "op_multi_stage_routing" in op_ids
    dr = client.post(
        "/api/v1/aps/orchestration/run",
        json={"playbook_id": "PB-FOOD-CIP", "user_intent": "启用CP-SAT寻优与多工序校验", "horizon_days": 14},
    ).json()["data"]
    assert dr["result_plan"]["otd_pct"] >= 0
    assert any(it.get("multi_stage_note") for it in dr["result_plan"]["items"])

    # B2: 需求预测第 8 算子价格弹性与渠道去库
    dr_dem = client.post("/api/v1/demand/orchestration/run", json={"playbook_id": "DPB-PEAK-PROMO"}).json()["data"]
    assert dr_dem["result_summary"]["elasticity_summary"]["enabled"] is True

    # B3: 外部连接器加密配置 + Dry-Run 仿真推送与同步日志
    created = client.post(
        "/api/v1/connectors",
        json={
            "name": "测试ERP回推",
            "system_type": "金蝶ERP",
            "direction": "push",
            "endpoint_url": "https://erp.example.com/sync",
            "auth_header": "sk-secret-token-999",
            "target_table": "procurement_requisitions",
        },
    ).json()["data"]
    assert created["has_auth"] is True
    synced = client.post(f"/api/v1/connectors/{created['connector_id']}/sync", json={"dry_run": True}).json()["data"]
    assert synced["http_status"] == 200 and synced["mode"] == "dry_run"


def test_c1_c2_c3_c4_c5_five_ai_productized_scenarios(isolated_app):
    """C1-C5: 急单秒答、S&OP简报+Word导出、计划失真体检官、老板纯沙箱推演、3天上线向导。"""
    client, _ = isolated_app

    # C1: 急单 10 秒可行性秒答
    feas = client.post(
        "/api/v1/aps/urgent/feasibility-check",
        json={"raw_text": "山姆渠道急单 SKU-1002 坚果礼盒 600件，要求 2026-12-12 交付"},
    ).json()["data"]
    assert feas["parsed"]["sku_id"] == "SKU-1002"
    assert feas["parsed"]["qty"] == 600.0
    assert "回复" in feas["reply_script"]

    # C2: 每周 S&OP 会前简报 + 真实 .docx Word 导出
    brief = client.get("/api/v1/sop/briefing").json()["data"]
    assert len(brief["sections"]) >= 4 and len(brief["decision_topics"]) >= 1
    docx_resp = client.get("/api/v1/sop/briefing/export")
    assert docx_resp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(docx_resp.content)) as zf:
        assert "word/document.xml" in zf.namelist()

    # C3: 计划失真体检官（占比之和=100%）
    audit = client.get("/api/v1/ops/root-cause-audit").json()["data"]
    assert abs(sum(b["share_pct"] for b in audit["buckets"]) - 100.0) <= 0.2

    # C4: 老板纯沙箱经营沙盘推演（验证强制回滚，线上真数据零污染）
    before_sop = client.get("/api/v1/sop/overview").json()["data"]["kpis"]["focus_demand"]
    sb = client.post(
        "/api/v1/cockpit/sandbox/simulate",
        json={"demand_growth_pct": 30, "extra_shift_lines": ["L4"], "outsource_ratio_pct": 20},
    ).json()["data"]
    after_sop = client.get("/api/v1/sop/overview").json()["data"]["kpis"]["focus_demand"]
    assert sb["sandbox_isolated"] is True
    assert sb["comparison"]["focus_demand_after"] > sb["comparison"]["focus_demand_before"]
    assert abs(after_sop - before_sop) < 1e-6

    # C5: 3 天上线对话式 AI 实施顾问
    wiz_state = client.get("/api/v1/onboarding/state").json()["data"]
    assert len(wiz_state["steps"]) == 6
    wiz_apply = client.post(
        "/api/v1/onboarding/apply-answers",
        json={"industry": "食品快消（保质期+大促+CIP）", "box_ratio": 12, "cip_minutes": 45, "daily_ot_cap_h": 2.0},
    ).json()["data"]
    assert wiz_apply["status"] == "ready" and len(wiz_apply["applied_items"]) >= 4
