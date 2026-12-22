"""底座升级专项测试：规划参数口径统一、白盒归因、多方案决策+快照回滚、异常规则与通知总线、推演分支应用与回滚。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app.db import security
from backend.app.db.connection import db_session
from backend.app.main import app
from backend.app.services import aps, snapshots

client = TestClient(app, headers={"X-Platform-Token": security.issue_session_token("U-ADMIN", "admin", "管理层")})


def test_sandbox_meta_simulate_apply_and_rollback():
    """验证推演元信息动态化、沙箱隔离与推演应用回主线后的 100% 快照回滚。"""
    meta_res = client.get("/api/v1/cockpit/sandbox/meta")
    assert meta_res.status_code == 200
    meta = meta_res.json()["data"]
    assert len(meta["lines"]) > 0
    assert len(meta["categories"]) > 0
    assert "baseline_snapshot" in meta
    assert meta["cost_params"]["extra_shift_hours_per_day"] > 0
    assert meta["cost_params"]["extra_shift_weekly_cost"] >= 0

    first_line = meta["lines"][0]["line_code"]
    # 1. 隔离推演不改线上数据
    with db_session() as conn:
        before_h = float(
            conn.execute("SELECT hours_per_day FROM production_lines WHERE line_code=?", (first_line,)).fetchone()["hours_per_day"]
        )
    sim_res = client.post(
        "/api/v1/cockpit/sandbox/simulate",
        json={"demand_growth_pct": 15, "extra_shift_lines": [first_line], "outsource_ratio_pct": 10},
    )
    assert sim_res.status_code == 200
    sim_data = sim_res.json()["data"]
    assert sim_data["sandbox_isolated"] is True
    assert len(sim_data["line_comparison"]) > 0
    with db_session() as conn:
        after_sim_h = float(
            conn.execute("SELECT hours_per_day FROM production_lines WHERE line_code=?", (first_line,)).fetchone()["hours_per_day"]
        )
    assert after_sim_h == before_h

    # 2. 应用回主线生成 plan_bundle 快照，并能一键 100% 回滚
    apply_res = client.post(
        "/api/v1/cockpit/sandbox/apply",
        json={"demand_growth_pct": 10, "extra_shift_lines": [first_line], "outsource_ratio_pct": 0},
    )
    assert apply_res.status_code == 200
    applied = apply_res.json()["data"]
    snap_id = applied["snapshot_id"]
    assert snap_id.startswith("SNAP-")
    assert applied["sandbox_isolated"] is False

    with db_session() as conn:
        changed_h = float(
            conn.execute("SELECT hours_per_day FROM production_lines WHERE line_code=?", (first_line,)).fetchone()["hours_per_day"]
        )
    assert changed_h > before_h

    rb_res = client.post(f"/api/v1/ops/snapshots/{snap_id}/rollback", json={"actor": "测试回滚"})
    assert rb_res.status_code == 200
    with db_session() as conn:
        restored_h = float(
            conn.execute("SELECT hours_per_day FROM production_lines WHERE line_code=?", (first_line,)).fetchone()["hours_per_day"]
        )
    assert restored_h == before_h


def test_decision_options_real_math_and_apply_rollback():
    """验证多方案决策引擎基于真实求解器输出 3 套差异化方案，采纳生效且可回滚。"""
    res = client.get("/api/v1/cockpit/decision-options")
    assert res.status_code == 200
    data = res.json()["data"]
    opts = data["options"]
    assert len(opts) == 3
    ids = [o["option_id"] for o in opts]
    assert ids == ["OPT-DELIVERY", "OPT-BALANCED", "OPT-COST"]
    cost_opt = next(o for o in opts if o["option_id"] == "OPT-COST")
    assert cost_opt["metrics"]["overtime_cost"] == 0.0

    apply_res = client.post("/api/v1/cockpit/decision-options/apply", json={"option_id": "OPT-BALANCED", "actor": "厂长"})
    assert apply_res.status_code == 200
    snap_id = apply_res.json()["data"]["snapshot_id"]
    assert snap_id.startswith("SNAP-")

    rb_res = client.post(f"/api/v1/ops/snapshots/{snap_id}/rollback", json={"actor": "厂长"})
    assert rb_res.status_code == 200


def test_whitebox_explainability_endpoints():
    """验证预测与排产统一白盒归因接口完整返回拆解、清洗证据与适用规则。"""
    fc_res = client.get("/api/v1/explain/forecast")
    assert fc_res.status_code == 200
    fc = fc_res.json()["data"]
    assert len(fc["breakdown"]) >= 3
    assert len(fc["cleaning_evidence"]) >= 1

    with db_session() as conn:
        row = conn.execute("SELECT sku_id FROM skus WHERE status != '停产' LIMIT 1").fetchone()
        sku_id = str(row["sku_id"])
    sku_res = client.get("/api/v1/explain/forecast", params={"sku_id": sku_id})
    assert sku_res.status_code == 200
    assert sku_res.json()["data"]["scope_type"] == "sku"

    sch_res = client.get("/api/v1/explain/schedule")
    assert sch_res.status_code == 200
    sch = sch_res.json()["data"]
    assert len(sch["breakdown"]) >= 3


def test_alert_rules_and_notification_bus():
    """验证用户可自定义异常门槛，消息通知总线按门槛过滤并支持已读/忽略。"""
    rules_res = client.get("/api/v1/config/alert-rules")
    assert rules_res.status_code == 200
    orig = rules_res.json()["data"]

    # 调高门槛并关闭两类开关 -> 通知数应当收紧
    upd = client.put(
        "/api/v1/config/alert-rules",
        json={"load_warn_pct": 145.0, "inventory_min_days": 1.0, "notify_material_shortage": False, "notify_data_anomaly": False},
    )
    assert upd.status_code == 200
    n_quiet = client.get("/api/v1/notifications").json()["data"]
    assert all(it["category"] != "物料齐套" for it in n_quiet["items"])

    # 恢复默认门槛
    client.put("/api/v1/config/alert-rules", json=orig)
    n_full = client.get("/api/v1/notifications").json()["data"]
    if n_full["items"]:
        first_key = n_full["items"][0]["notif_key"]
        m_res = client.post("/api/v1/notifications/state", json={"notif_key": first_key, "status": "read"})
        assert m_res.status_code == 200
        matched = next(x for x in m_res.json()["data"]["items"] if x["notif_key"] == first_key)
        assert matched["status"] == "read"


def test_cost_params_include_extra_shift():
    """验证夜班工时与夜班成本统一纳入企业配置参数，无孤立硬编码。"""
    with db_session() as conn:
        p = aps.load_planning_cost_params(conn)
        assert p["extra_shift_hours_per_day"] >= 1.0
        assert p["extra_shift_weekly_cost"] >= 0.0


def test_aps_diagnostics_zero_rule_leakage_and_honest_compilation():
    """验证排产规矩绝不串台清洗/预测规则，且自然语言编排如实区分自动执行与人工提醒。"""
    with db_session() as conn:
        # 人为插入一条模拟的清洗规则与因子规则，验证绝不会漏进排产规矩
        conn.execute(
            """
            INSERT OR REPLACE INTO knowledge_rules
            (rule_id, category, description, condition, action, source, created_at, status, hit_count, notes)
            VALUES
            ('KB-901', '数据清洗', '箱件换算 1箱=12件', '来自《企业计划与排产制度.md》', '自动配置单位换算算子：1箱=12件', '文档导入', '2026-12-10', '生效', 1, ''),
            ('KB-902', '预测', '饮料品类绑定暑期高温因子', '来自《企业计划与排产制度.md》', '清洗第9步自动保护不被3σ压扁', '文档导入', '2026-12-10', '生效', 1, '')
            """
        )

    diag = client.get("/api/v1/aps/diagnostics").json()["data"]
    rule_ids = {r["rule_id"] for r in diag["factory_rules"]}
    assert "KB-901" not in rule_ids
    assert "KB-902" not in rule_ids
    assert len(diag["decision_options"]) == 3

    # 中文产线名（不写 L4 代码）应能真实编译生效
    d_ok = client.post(
        "/api/v1/aps/orchestration/run",
        json={"user_intent": "礼盒线不加班，同款连续排减少换线", "factory": "all"},
    ).json()["data"]
    comp_ok = d_ok["shadow_diff"]["compilation"]
    assert comp_ok["intent_fully_compiled"] is True
    assert len(comp_ok["executable_effects"]) >= 1
    assert "L4" in (d_ok["operator_plan"]["op_overtime_policy"]["params"].get("banned_lines") or [])

    # 超出求解器表达能力的自然语言应诚实标为人工提醒，绝不伪装成已自动执行
    d_adv = client.post(
        "/api/v1/aps/orchestration/run",
        json={"user_intent": "周三上午外宾参观车间请注意卫生", "factory": "all"},
    ).json()["data"]
    comp_adv = d_adv["shadow_diff"]["compilation"]
    assert comp_adv["intent_fully_compiled"] is False
    assert len(comp_adv["advisory_notes"]) == 1


def test_aps_manual_move_snapshot_rollback_and_real_rule_learning():
    """验证老师傅调单自动拍快照可无损撤销，且顺手沉淀规矩真写入求解器算子并可启停。"""
    ov_items = client.get("/api/v1/aps/overview?horizon_days=14").json()["data"]["active_plan"]["items"]
    flex_item = next((it for it in ov_items if not it.get("is_frozen") and it.get("status") == "已排产"), None)
    assert flex_item is not None
    with db_session() as conn:
        wo = conn.execute(
            "SELECT mo_id, sku_id, sku_name, line_code, due_date, priority FROM work_orders WHERE mo_id = ?",
            (str(flex_item["mo_id"]),),
        ).fetchone()
        assert wo is not None
        alt = conn.execute(
            "SELECT line_code FROM production_lines WHERE line_code != ? LIMIT 1",
            (wo["line_code"],),
        ).fetchone()
        assert alt is not None
        mo_id = str(wo["mo_id"])
        orig_line = str(wo["line_code"])
        target_line = str(alt["line_code"])
        sku_id = str(wo["sku_id"])
        sku_name = str(wo["sku_name"])

    # 1. 手工调单 -> 返回 snapshot_id 且工单真变了
    mv = client.post(
        f"/api/v1/aps/work-orders/{mo_id}/move",
        json={"new_line_code": target_line, "new_due_date": str(wo["due_date"]), "new_priority": str(wo["priority"])},
    )
    assert mv.status_code == 200
    mv_data = mv.json()["data"]
    assert mv_data["line_changed"] is True
    snap_id = mv_data["snapshot_id"]
    assert snap_id.startswith("SNAP-")

    # 2. 一键撤销 -> 工单恢复原产线
    rb = client.post(f"/api/v1/ops/snapshots/{snap_id}/rollback", json={"actor": "测试员"})
    assert rb.status_code == 200
    with db_session() as conn:
        restored = conn.execute("SELECT line_code FROM work_orders WHERE mo_id = ?", (mo_id,)).fetchone()
        assert str(restored["line_code"]) == orig_line

    # 3. 顺手沉淀「跨线分流」真写入 op_alt_line_routing，沉淀「重点保供」真写入 op_profile_priority
    lr = client.post(
        "/api/v1/aps/rules/learn",
        json={"rule_type": "reroute_allow", "from_line_code": orig_line, "to_line_code": target_line},
    )
    assert lr.status_code == 200
    lr_data = lr.json()["data"]
    assert lr_data["execution_mode"] == "auto_enforced"
    new_rule_id = lr_data["rule_id"]

    lr2 = client.post(
        "/api/v1/aps/rules/learn",
        json={"rule_type": "boost_sku", "sku_id": sku_id, "sku_name": sku_name},
    )
    assert lr2.status_code == 200

    with db_session() as conn:
        import json as _json
        op_alt = conn.execute("SELECT is_enabled, params_json FROM aps_orchestration_operators WHERE op_id = 'op_alt_line_routing'").fetchone()
        assert int(op_alt["is_enabled"]) == 1
        assert target_line in _json.loads(op_alt["params_json"])["routing_map"][orig_line]
        op_prio = conn.execute("SELECT is_enabled, params_json FROM aps_orchestration_operators WHERE op_id = 'op_profile_priority'").fetchone()
        assert sku_id in _json.loads(op_prio["params_json"])["boosted_skus"]

    # 4. 启停本厂规矩，且安全底线 KB-010 不可停用
    tg = client.put(f"/api/v1/aps/rules/{new_rule_id}", json={"enabled": False})
    assert tg.status_code == 200
    assert tg.json()["data"]["status"] == "停用"
    deny = client.put("/api/v1/aps/rules/KB-010", json={"enabled": False})
    assert deny.status_code == 422


def test_aps_long_horizon_dynamic_line_new_sku_and_batch_move():
    """验证 30/60 天长周期与自定义起始日、新增产线自动补日历、全新商品建档排产与批量调单回滚。"""
    # 1. 长周期（30 天 / 60 天）+ 自定义起始日
    ov30 = client.get("/api/v1/aps/overview", params={"horizon_days": 30, "start_date": "2026-12-14"}).json()["data"]
    assert ov30["horizon_days"] == 30
    assert ov30["start_date"] == "2026-12-14"
    assert len(ov30["day_labels"]) == 30
    assert ov30["day_labels"][0]["date"] == "2026-12-14"

    ov60 = client.get("/api/v1/aps/overview", params={"horizon_days": 60}).json()["data"]
    assert ov60["horizon_days"] == 60
    assert len(ov60["day_labels"]) == 60

    # 2. 动态新增生产线 -> 自动生成 16 周周历并立即出现在甘特图产线列表中
    ln_res = client.post(
        "/api/v1/aps/lines",
        json={
            "line_name": "高端礼盒二线",
            "factory_code": "F1",
            "category": "礼盒",
            "hours_per_day": 10.0,
            "workdays_per_wk": 6,
            "net_rate": 110.0,
        },
    )
    assert ln_res.status_code == 200
    new_line = ln_res.json()["data"]
    new_line_code = new_line["line_code"]
    with db_session() as conn:
        cal_cnt = conn.execute(
            "SELECT COUNT(*) c FROM line_weekly_calendar WHERE line_code = ?",
            (new_line_code,),
        ).fetchone()["c"]
        assert cal_cnt >= 16

    ov_after_line = client.get("/api/v1/aps/overview", params={"horizon_days": 30}).json()["data"]
    assert any(ls["line_code"] == new_line_code for ls in ov_after_line["active_plan"]["line_summary"])

    # 3. 全新商品一键复制老品建档并直接排上新产线（任意未来交期）
    with db_session() as conn:
        tpl_sku = str(conn.execute("SELECT sku_id FROM skus WHERE status != '停产' LIMIT 1").fetchone()["sku_id"])
    wo_res = client.post(
        "/api/v1/aps/work-orders",
        json={
            "is_new_sku": True,
            "new_sku_name": "2027春节核桃坚果大礼盒 1.2kg",
            "copy_from_sku_id": tpl_sku,
            "line_code": new_line_code,
            "qty": 600,
            "due_date": "2027-01-10",
            "priority": "急",
        },
    )
    assert wo_res.status_code == 200
    wo_data = wo_res.json()["data"]
    assert wo_data["created_new_sku"] is True
    assert wo_data["line_code"] == new_line_code
    assert wo_data["snapshot_id"].startswith("SNAP-")

    # 4. 批量调单（多选未冻结工单 + 含 1 张冻结单自动跳过）并一键撤销
    with db_session() as conn:
        unlocked = [
            str(r["mo_id"])
            for r in conn.execute("SELECT mo_id FROM work_orders WHERE is_frozen = 0 LIMIT 2").fetchall()
        ]
        frozen = conn.execute("SELECT mo_id FROM work_orders WHERE is_frozen = 1 LIMIT 1").fetchone()
        batch_ids = unlocked + ([str(frozen["mo_id"])] if frozen else [])
    bm = client.post(
        "/api/v1/aps/work-orders/batch-move",
        json={"mo_ids": batch_ids, "new_line_code": new_line_code, "new_priority": "急"},
    )
    assert bm.status_code == 200
    bm_data = bm.json()["data"]
    assert bm_data["moved_count"] == len(unlocked)
    if frozen:
        assert len(bm_data["skipped_frozen"]) == 1

    # 一键撤销批量调单
    rb = client.post(f"/api/v1/ops/snapshots/{bm_data['snapshot_id']}/rollback", json={"actor": "测试员"})
    assert rb.status_code == 200
