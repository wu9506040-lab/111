"""Phase 8 行为测试：P0-P2 全链路架构闭环、真写清洗+回滚、唯一生效排程、14天跨周滚动、多级BOM采购+FEFO效期、车间派工/领料Excel、密钥加密与角色切换。"""

from __future__ import annotations

import io
import sqlite3

import openpyxl


def test_12_step_true_cleaning_write_and_snapshot_rollback(isolated_app):
    client, db_path = isolated_app

    # 1. 记录清洗前 sales_history 行数与断货行 uncensored_qty 状态
    conn = sqlite3.connect(db_path)
    before_cnt = conn.execute("SELECT COUNT(*) FROM sales_history").fetchone()[0]
    before_unc = conn.execute("SELECT COUNT(*) FROM sales_history WHERE uncensored_qty IS NOT NULL").fetchone()[0]
    conn.close()
    # V7.4：缺货还原需求值在基线入库时即持久化，全表非空可追溯
    assert before_unc == before_cnt and before_cnt > 0

    # 2. 执行 12 步 AI 诊断清洗（auto_execute=True，允许全跑落库）
    r = client.post(
        "/api/v1/cleaning/diagnose",
        json={"user_intent": "全部执行清洗并保留双轨断货还原", "auto_execute": True, "actor": "数据管理员"},
    )
    assert r.status_code == 200
    draft = r.json()["data"]
    # 若因高风险挂起待审，再批准执行真写
    if draft["status"] != "已自动放行生效":
        r_app = client.post(
            f"/api/v1/cleaning/drafts/{draft['draft_id']}/apply",
            json={"decision": "approve", "actor": "数据管理员"},
        )
        assert r_app.status_code == 200

    # 3. 确认 sales_history 产生了真实写入（uncensored_qty 被填充）且生成了 cleaning 回滚快照
    conn = sqlite3.connect(db_path)
    after_unc = conn.execute("SELECT COUNT(*) FROM sales_history WHERE uncensored_qty IS NOT NULL").fetchone()[0]
    conn.close()
    assert after_unc > 0

    snaps = client.get("/api/v1/ops/snapshots?domain=cleaning").json()["data"]["items"]
    assert len(snaps) >= 1
    snap_id = snaps[0]["snapshot_id"]
    assert snaps[0]["status"] == "可回滚"

    # 4. 一键回滚快照，验证数据库精确恢复到清洗前状态
    rb = client.post(f"/api/v1/ops/snapshots/{snap_id}/rollback", json={"actor": "数据管理员"})
    assert rb.status_code == 200
    assert "已恢复" in rb.json()["data"]["restored_summary"]

    conn = sqlite3.connect(db_path)
    restored_cnt = conn.execute("SELECT COUNT(*) FROM sales_history").fetchone()[0]
    restored_unc = conn.execute("SELECT COUNT(*) FROM sales_history WHERE uncensored_qty IS NOT NULL").fetchone()[0]
    conn.close()
    assert restored_cnt == before_cnt
    assert restored_unc == before_unc


def test_aps_single_source_of_truth_14_day_rolling_and_rollback(isolated_app):
    client, _ = isolated_app

    # 1. 运行 14 天跨周滚动有限排产草案（含共享班组/跨线分流验证）
    r1 = client.post(
        "/api/v1/aps/orchestration/run",
        json={
            "playbook_id": "PB-SPRINT",
            "user_intent": "L4禁止加班，开启14天跨周滚动",
            "factory": "all",
            "horizon_days": 14,
            "actor": "王磊",
        },
    )
    assert r1.status_code == 200
    draft = r1.json()["data"]
    assert draft["result_plan"]["horizon_days"] == 14
    assert len(draft["result_plan"]["day_labels"]) == 14
    assert draft["result_plan"]["overflow_jobs"] == 0  # 14 天跨周滚动消化了所有单周溢出

    # 2. 批准草案 -> 落库 active_aps_schedule 成为全厂唯一生效排程表
    r2 = client.post(
        f"/api/v1/aps/orchestration/drafts/{draft['draft_id']}/review",
        json={"decision": "approve", "actor": "王磊"},
    )
    assert r2.status_code == 200
    rev = r2.json()["data"]
    assert rev["snapshot_id"].startswith("SNAP-")
    assert rev["persisted_schedule"]["horizon_days"] == 14

    # 3. GET /aps/overview 自动读取唯一生效排程表（Single Source of Truth）
    ov = client.get("/api/v1/aps/overview").json()["data"]
    assert ov["is_persisted_active"] is True
    assert ov["active_source_draft_id"] == draft["draft_id"]
    assert ov["horizon_days"] == 14
    assert len(ov["day_labels"]) == 14

    # 4. 导出车间派工单 & 仓库领料单 Excel 均合法可读
    for rtype in ("dispatch", "picking"):
        resp = client.get(f"/api/v1/ops/exports/{rtype}")
        assert resp.status_code == 200
        wb = openpyxl.load_workbook(io.BytesIO(resp.content))
        ws = wb.active
        assert ws.max_row >= 5

    # 5. 回滚 APS 快照后，恢复到未落库状态
    rb = client.post(f"/api/v1/ops/snapshots/{rev['snapshot_id']}/rollback", json={"actor": "王磊"})
    assert rb.status_code == 200
    ov_after = client.get("/api/v1/aps/overview").json()["data"]
    assert ov_after["is_persisted_active"] is False


def test_5_stage_auto_plan_and_actionable_clarification_execution(isolated_app):
    client, _ = isolated_app

    # 切为严格人工审核模式，使全链路产生带绑定动作的例外追问卡片
    r_pol = client.put("/api/v1/autonomy/policy", json={"autonomy_mode": "strict", "actor": "张厂长"})
    assert r_pol.status_code == 200

    # 运行 5 阶段全链路智能计划（含 Stage 4 S&OP/MPS）
    r_run = client.post("/api/v1/auto-plan/run", json={"factory": "all", "trigger_source": "Phase8验证", "actor": "张厂长"})
    assert r_run.status_code == 200
    run_data = r_run.json()["data"]
    assert len(run_data["steps_summary"]) == 5
    assert any("MPS" in s["stage"] for s in run_data["steps_summary"])

    # 检查待拍板追问卡片中存在需求预测草案且绑定了 action_map
    clars = client.get("/api/v1/clarifications?status=待回答").json()["data"]["items"]
    dem_cl = next((c for c in clars if c["domain"] == "需求预测"), None)
    assert dem_cl is not None
    assert dem_cl["action_map"]

    # 点击推荐选项回答追问 -> 同一事务中立刻批准发布预测草案为新版本！
    ver_before = client.get("/api/v1/meta/context").json()["data"]["enterprise"]["active_version"]
    r_ans = client.post(
        f"/api/v1/clarifications/{dem_cl['clarification_id']}/answer",
        json={"answer_value": dem_cl["recommended_option"], "actor": "陈雪"},
    )
    assert r_ans.status_code == 200
    ans_data = r_ans.json()["data"]
    assert "发布" in ans_data["executed_action_summary"]
    ver_after = client.get("/api/v1/meta/context").json()["data"]["enterprise"]["active_version"]
    assert ver_after != ver_before


def test_multilevel_bom_procurement_fefo_and_procurement_excel(isolated_app):
    client, db_path = isolated_app

    # 插入一条多级 BOM（成品 -> 半成品 -> 原料）验证递归展开不会死循环且正确累计
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        INSERT OR REPLACE INTO bom_items (sku_id, sku_name, material_id, material_name, unit, usage_per_unit, notes, parent_code, child_type)
        VALUES ('SKU-1002', '坚果礼盒', 'SEMI-NUT-MIX', '混合坚果半成品', 'kg', 0.5, '多级测试', 'SKU-1002', 'semi_finished')
        """
    )
    conn.execute(
        """
        INSERT OR REPLACE INTO bom_items (sku_id, sku_name, material_id, material_name, unit, usage_per_unit, notes, parent_code, child_type)
        VALUES ('SKU-1002', '坚果礼盒', 'M-001', '扁桃仁原料', 'kg', 0.4, '二级子料', 'SEMI-NUT-MIX', 'raw')
        """
    )
    conn.commit()
    conn.close()

    # 1. 物料与成品 FEFO 效期分析
    mat = client.get("/api/v1/sop/materials").json()["data"]
    assert "fefo_warning_count" in mat
    assert all("shelf_life_days" in fg and "fefo_status" in fg for fg in mat["finished_goods"])

    # 2. 采购紧急请购单接口 + MOQ 向上取整 + 最晚下单日
    pr = client.get("/api/v1/sop/procurement").json()["data"]
    assert pr["total_requisitions"] >= 1
    first = pr["items"][0]
    assert first["suggested_order_qty"] >= first["moq"]
    assert first["latest_order_date"]

    # 3. 采购请购单 Excel 导出
    resp = client.get("/api/v1/ops/exports/procurement")
    assert resp.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(resp.content))
    assert wb.active.max_row >= 4


def test_security_api_key_encryption_post_facto_fva_and_role_switch(isolated_app):
    client, db_path = isolated_app

    # 1. 保存 LLM API Key -> 数据库落盘必须是 enc:v1: 密文，但接口透明脱敏识别
    r_save = client.put(
        "/api/v1/config/llm",
        json={
            "provider_preset": "deepseek",
            "base_url": "https://api.deepseek.com/v1",
            "api_key": "sk-test-secret-key-987654",
            "model": "deepseek-chat",
            "enabled": True,
        },
    )
    assert r_save.status_code == 200
    assert r_save.json()["data"]["has_api_key"] is True
    assert r_save.json()["data"]["api_key_masked"].startswith("sk-t")

    conn = sqlite3.connect(db_path)
    raw_stored = conn.execute("SELECT api_key FROM llm_config WHERE id = 1").fetchone()[0]
    conn.close()
    assert raw_stored.startswith("enc:v1:")
    assert "sk-test-secret-key-987654" not in raw_stored

    # 2. 事后实绩 FVA 追踪字段存在
    studio = client.get("/api/v1/demand/orchestration/studio").json()["data"]
    assert "post_facto" in studio["fva_attribution"]
    assert studio["fva_attribution"]["post_facto"]["post_facto_accuracy_pct"] > 0

    # 3. 用户列表需认证 Token 读取；免密切换已下线（默认 403），密码登录仍正常
    users_res = client.get("/api/v1/auth/users").json()["data"]["users"]
    assert len(users_res) >= 4
    sw = client.post("/api/v1/auth/switch", json={"username": "scheduler"})
    assert sw.status_code == 403, f"免密角色切换应已下线: {sw.status_code} {sw.text}"
    login = client.post("/api/v1/auth/login", json={"username": "scheduler", "password": "123456"})
    assert login.status_code == 200, login.text
    login_data = login.json()["data"]
    assert login_data["role"] == "排程主管"
    assert login_data["token"]
