"""P0/P1/P2 深度审计缺陷专项回归测试（覆盖全部 14 项问题：WAPE/FVA真实性、PG转译、安全守卫、APS/S&OP求解内核、回滚完整性、僵尸任务与测试隔离）。"""

from __future__ import annotations

import os
from datetime import date, timedelta

from fastapi.testclient import TestClient

from backend.app.agent import llm_client
from backend.app.db import adapter, security
from backend.app.db.connection import db_session
from backend.app.main import app
from backend.app.services import (
    aps,
    aps_cpsat,
    autonomy_and_docs,
    execution,
    forecasting,
    job_runner,
    snapshots,
    sop,
)

client = TestClient(app, headers={"X-Platform-Token": security.issue_session_token("U-ADMIN", "admin", "管理层")})


def test_p0_wape_fva_no_fabrication():
    """P0-1: 严禁集成乘 0.94 或对未来事件捏造 -1.2pt FVA。"""
    with db_session() as conn:
        sim = forecasting.simulate_demand_with_operators(
            conn,
            operator_config={"dop_global_ensemble": {"enabled": True, "params": {"cv_folds": 2, "enable_top2_ensemble": True}}},
        )
        assert sim["avg_wape"] > 0
        # 校验 run_demand_pipeline 在未来预测周尚无真实出库实绩时，不捏造 wape_with_events / fva
        res = forecasting.run_demand_pipeline(conn, trigger_by="审计回归", actor="审计员")
        assert res["adjusted_wape"] is None
        assert res["fva"] is None


def test_p0_postgres_translator_handles_replace_group_concat_and_stable_lock():
    """P0-2: PG 转译器完整支持 INSERT OR REPLACE、GROUP_CONCAT 与跨进程确定性锁键。"""
    pg_rep1 = adapter.translate_sql_for_pg("INSERT OR REPLACE INTO factories VALUES (?,?,?,?,?,?,?)")
    assert "ON CONFLICT (factory_code) DO UPDATE SET" in pg_rep1
    assert "%s" in pg_rep1 and "OR REPLACE" not in pg_rep1.upper()

    pg_rep2 = adapter.translate_sql_for_pg(
        "INSERT OR REPLACE INTO bom_items (sku_id, sku_name, material_id, material_name, unit, usage_per_unit, notes) VALUES (?,?,?,?,?,?,?)"
    )
    assert "ON CONFLICT (sku_id, material_id) DO UPDATE SET" in pg_rep2

    pg_gc = adapter.translate_sql_for_pg("SELECT GROUP_CONCAT(DISTINCT quality_flag) AS flags FROM sales_history")
    assert "STRING_AGG(DISTINCT (quality_flag)::text, ',')" in pg_gc

    assert adapter._stable_lock_key("auto_plan_scheduler") == adapter._stable_lock_key("auto_plan_scheduler")
    assert adapter._stable_lock_key("a") != adapter._stable_lock_key("b")


def test_p0_security_seed_upload_and_llm_ssrf_guards():
    """P0-3 & P0-4: /ops/import/seed 需管理层且不清空 audit_logs；/ops/import/upload 限流校验；/config/llm/test 鉴权+防 SSRF。"""
    planner_tok = security.issue_session_token("U-PLAN", "planner", "需求计划员", ttl_sec=3600)
    admin_tok = security.issue_session_token("U-ADMIN", "admin", "管理层", ttl_sec=3600)

    # 非管理层调 /ops/import/seed 返回 403
    r_seed_deny = client.post("/api/v1/ops/import/seed", headers={"Authorization": f"Bearer {planner_tok}"})
    assert r_seed_deny.status_code == 403

    # /ops/import/upload 拦截非法扩展名与空文件
    r_up_bad = client.post(
        "/api/v1/ops/import/upload",
        files={"file": ("malware.exe", b"MZ12345", "application/octet-stream")},
    )
    assert r_up_bad.status_code == 422

    # /config/llm/test 非管理层/数据管理员被 403 拦截
    r_llm_deny = client.post(
        "/api/v1/config/llm/test",
        json={"base_url": "http://169.254.169.254/latest/meta-data", "model": "x"},
        headers={"Authorization": f"Bearer {planner_tok}"},
    )
    assert r_llm_deny.status_code == 403

    # 管理层传入云元数据或私网 IP 被 SSRF 防火墙拦截
    r_ssrf = client.post(
        "/api/v1/config/llm/test",
        json={"base_url": "http://169.254.169.254/latest/meta-data", "model": "x", "api_key": "sk-test"},
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert r_ssrf.status_code == 200
    assert r_ssrf.json()["data"]["ok"] is False
    assert "安全拦截" in r_ssrf.json()["data"]["error"]

    # 白名单内的本地 Ollama 127.0.0.1:11434 校验通过
    assert llm_client.validate_llm_target_url("http://127.0.0.1:11434/v1", preset="ollama").startswith("http://127.0.0.1:11434")


def test_p1_aps_weekend_cap_prev_cat_sec_usage_freeze_and_cpsat():
    """P1-1~P1-5: 可配置周末加班上限、跨品类换线触发、共享班组纯净可复现、冻结原位锁定、CP-SAT 工作日交期与大单量分窗。"""
    # 1) 非工作日加班受 weekend_ot_cap_h 限制（绝不给满 8h 正常班），且 allow_weekend_ot=False 直接跳过休息日
    d_no, h_no, _, ot_no, oth_no = aps._advance_slot(
        5, 8.0, 4.0, workdays=[0, 1, 2, 3, 4], day_start=8.0, day_end=16.0,
        allow_overtime=True, overtime_cap_h=2.0, allow_weekend_ot=False, weekend_ot_cap_h=0.0, max_day=13,
    )
    assert d_no == 7  # 跳过周六(5)、周日(6)，落到下周一(7)
    assert oth_no == 0.0

    d_cap, h_cap, _, ot_cap_flag, oth_cap = aps._advance_slot(
        5, 8.0, 6.0, workdays=[0, 1, 2, 3, 4], day_start=8.0, day_end=16.0,
        allow_overtime=True, overtime_cap_h=2.0, allow_weekend_ot=True, weekend_ot_cap_h=3.0, max_day=13,
    )
    # 周六最多 3h + 周日最多 3h = 6h，不会在周六一天排满 6h
    assert d_cap == 6 and h_cap == 11.0 and ot_cap_flag is True and oth_cap == 6.0

    # 2) 企业文档可自动提取周末加班上限与费率配置
    with db_session() as conn:
        imp = autonomy_and_docs.parse_rule_document(
            conn,
            filename="工厂加班制度.md",
            raw_text="工作日加班不超过 2 小时，周末加班上限 3 小时，加班费率 1380 元/小时，外协成本 36 元/件。",
            auto_apply=True,
        )
        cp = aps.load_planning_cost_params(conn)
        assert cp["weekend_ot_cap_h"] == 3.0
        assert cp["overtime_cost_per_hour"] == 1380.0
        assert cp["subcontract_cost_per_unit"] == 36.0
        assert imp["status"] in ("已应用", "已自动生效")

    # 3) prev_cat 跨品类换线真实触发 + sec_day_usage 局部搜索纯净可复现 + 冻结原位锁定
    ws = date(2026, 12, 7)
    lines = {"L1": {"line_code": "L1", "line_name": "测试线", "factory_code": "F1", "category": "品类A", "workdays_per_wk": 5, "hours_per_day": 8.0, "changeover_min": 15.0}}
    wos = [
        {"mo_id": "MO-FRZ", "sku_id": "S1", "sku_name": "商品A", "category": "品类A", "line_code": "L1", "plan_qty": 100, "plan_hours": 2.0, "due_date": "2026-12-10", "priority": "高", "is_frozen": 1, "kitting_status": "齐套", "shortage_detail": ""},
        {"mo_id": "MO-B1", "sku_id": "S2", "sku_name": "商品B", "category": "品类B", "line_code": "L1", "plan_qty": 100, "plan_hours": 3.0, "due_date": "2026-12-11", "priority": "中", "is_frozen": 0, "kitting_status": "齐套", "shortage_detail": ""},
        {"mo_id": "MO-A2", "sku_id": "S3", "sku_name": "商品C", "category": "品类A", "line_code": "L1", "plan_qty": 100, "plan_hours": 3.0, "due_date": "2026-12-11", "priority": "中", "is_frozen": 0, "kitting_status": "齐套", "shortage_detail": ""},
    ]
    frozen_locks = {
        "MO-FRZ": {
            "line_code": "L1", "start_day": 1, "start_hour": 10.0, "end_day": 1, "end_hour": 12.0,
            "start_date": "2026-12-08", "end_date": "2026-12-08", "setup_hours": 0.0, "setup_type": "",
        }
    }
    res1 = aps._solve_single_plan(
        plan_id="T1", strategy="测试", week_start=ws, lines=lines, work_orders=wos,
        line_avail_h={"L1": 40.0}, downtime_events=[], setup_matrix={"同品类换 SKU": 15.0, "跨品类换线": 60.0},
        allow_overtime=False, overtime_cap_h=0.0, enforce_freeze=True, enforce_kitting=True,
        due_weight=0.6, setup_weight=0.3,
        operator_config={"op_local_search_opt": {"enabled": True}, "op_secondary_resource": {"enabled": True, "params": {"shared_lines": ["L1"], "daily_shared_cap_h": 8.0}}},
        frozen_locks=frozen_locks,
    )
    res2 = aps._solve_single_plan(
        plan_id="T1", strategy="测试", week_start=ws, lines=lines, work_orders=wos,
        line_avail_h={"L1": 40.0}, downtime_events=[], setup_matrix={"同品类换 SKU": 15.0, "跨品类换线": 60.0},
        allow_overtime=False, overtime_cap_h=0.0, enforce_freeze=True, enforce_kitting=True,
        due_weight=0.6, setup_weight=0.3,
        operator_config={"op_local_search_opt": {"enabled": True}, "op_secondary_resource": {"enabled": True, "params": {"shared_lines": ["L1"], "daily_shared_cap_h": 8.0}}},
        frozen_locks=frozen_locks,
    )
    # 局部搜索 + 共享班组 100% 可复现
    assert res1["setup_hours"] == res2["setup_hours"]
    # 跨品类换线 60min = 1.0h 确实触发（而非永远 0.25h）
    assert res1["setup_hours"] >= 1.0
    # 冻结工单真正锁定在原槽位 Day 1, 10:00~12:00，未从 Day 0 重算
    frz_item = next(x for x in res1["items"] if x["mo_id"] == "MO-FRZ")
    assert frz_item["start_day"] == 1 and frz_item["start_hour"] == 10.0 and frz_item["end_hour"] == 12.0

    # 4) CP-SAT 工作日交期扣除周末 & n > 16 分窗不丢换线约束
    dl_5d = aps_cpsat._real_deadline_tenths("2026-12-14", ws, hours_per_day=8.0, workdays_per_wk=5)
    dl_7d = aps_cpsat._real_deadline_tenths("2026-12-14", ws, hours_per_day=8.0, workdays_per_wk=7)
    assert dl_5d < dl_7d  # 5天制扣除了周六周日 2 天

    big_jobs = [
        {"mo_id": f"M{i}", "sku_id": f"SKU-{i%4}", "sku_name": "坚果礼盒" if i % 2 == 0 else "常规饼干", "plan_hours": 1.5, "due_date": (ws + timedelta(days=i % 5)).isoformat()}
        for i in range(18)
    ]
    _, cp_meta = aps_cpsat.optimize_line_order_cpsat(
        big_jobs, line_code="L4", asym_map={("ALL", "坚果", "常规"): (55.0, True)},
        week_start=ws, hours_per_day=8.0, workdays_per_wk=6, time_limit_sec=1.5,
    )
    assert cp_meta["solver"] == "ortools_cpsat_windowed" and cp_meta["windows"] == 2


def test_p1_sop_kitting_missing_material_safety_stock_and_scrap_rate():
    """P1-6 & P1-7: BOM 缺失库存台账必判缺料、保留安全库存底线、BOM 损耗率生效、成本参数化。"""
    with db_session() as conn:
        # 写入一个带 10% 损耗率且缺失库存台账的测试 BOM 边
        conn.execute(
            """
            INSERT INTO bom_items (sku_id, sku_name, material_id, material_name, unit, usage_per_unit, scrap_rate, notes)
            VALUES ('SKU-1001', '原味苏打饼干', 'M-GHOST-999', '测试缺失包材', '个', 1.0, 0.10, '审计测试')
            ON CONFLICT(sku_id, material_id) DO UPDATE SET scrap_rate = 0.10
            """
        )
        # 验证 BOM 展开含 10% 损耗率
        graph = sop._load_bom_graph(conn)
        leaves = sop._explode_bom_recursive(graph, "SKU-1001", 100.0)
        ghost = next(x for x in leaves if x["material_id"] == "M-GHOST-999")
        assert abs(ghost["req_qty"] - 110.0) < 1e-6

        # 验证缺台账工单严格判缺料（绝不 continue 当齐套）
        mat_ov = sop.get_materials_and_kitting(conn)
        sku1_wos = [w for w in mat_ov["work_order_kitting"] if w["sku_id"] == "SKU-1001"]
        if sku1_wos:
            assert all(w["computed_kitting_status"] == "缺料" for w in sku1_wos)
            assert any("缺少库存台账" in w["shortage_detail"] for w in sku1_wos)

        # 清理测试 BOM 边
        conn.execute("DELETE FROM bom_items WHERE material_id = 'M-GHOST-999'")

        sop_ov = sop.get_sop_overview(conn)
        assert "cost_params" in sop_ov and "otd_calibration_basis" in sop_ov


def test_p2_rollbacks_stale_jobs_and_isolated_db():
    """P2-2~P2-4: 清洗回滚补回被删行、MES 回滚不改历史周历、僵尸异步任务启动恢复、测试隔离不碰生产库。"""
    assert "platform_test.db" in os.environ.get("PLATFORM_DB_PATH", "")

    with db_session() as conn:
        # 1) 清洗快照回滚可完整补回被删除行
        snap_id = snapshots.create_snapshot(conn, domain="cleaning", action_label="测试删行回滚", actor="审计员")
        victim = conn.execute("SELECT id FROM sales_history ORDER BY id DESC LIMIT 1").fetchone()
        assert victim is not None
        vid = int(victim["id"])
        conn.execute("DELETE FROM sales_history WHERE id = ?", (vid,))
        assert conn.execute("SELECT 1 FROM sales_history WHERE id = ?", (vid,)).fetchone() is None

        rb = snapshots.rollback_snapshot(conn, snapshot_id=snap_id, actor="审计员")
        assert "补回被删 1 行" in rb["detail"]
        assert conn.execute("SELECT 1 FROM sales_history WHERE id = ?", (vid,)).fetchone() is not None

        # 2) MES 节拍校准与回滚绝不覆写历史周历（week_start < 当前计划周）
        cur_wk = aps._resolve_plan_week_start(conn).isoformat()
        conn.execute(
            """
            INSERT INTO line_weekly_calendar
            (week_start, week_end, month_key, factory_code, line_code, line_name, available_hours, std_rate, eff_ratio, net_rate, theoretical_cap, effective_cap)
            VALUES ('2025-01-06', '2025-01-12', '2025-01', 'F1', 'L1', '历史测试线', 48.0, 100.0, 0.90, 90.0, 4800.0, 4320.0)
            ON CONFLICT(week_start, line_code) DO UPDATE SET net_rate=90.0, effective_cap=4320.0
            """
        )
        cal_res = execution.apply_mes_rate_calibration(conn, line_code="L1", new_net_rate=111.0, actor="审计员")
        hist_after_cal = conn.execute(
            "SELECT net_rate FROM line_weekly_calendar WHERE line_code = 'L1' AND week_start = '2025-01-06'"
        ).fetchone()
        assert float(hist_after_cal["net_rate"]) == 90.0  # 历史周历毫发无损

        snapshots.rollback_snapshot(conn, snapshot_id=cal_res["snapshot_id"], actor="审计员")
        hist_after_rb = conn.execute(
            "SELECT net_rate FROM line_weekly_calendar WHERE line_code = 'L1' AND week_start = '2025-01-06'"
        ).fetchone()
        assert float(hist_after_rb["net_rate"]) == 90.0
        conn.execute("DELETE FROM line_weekly_calendar WHERE week_start = '2025-01-06' AND line_code = 'L1'")

        # 3) 僵尸 running 任务启动恢复
        conn.execute(
            """
            INSERT INTO async_jobs
            (job_id, job_type, title, status, progress_pct, stage_label, actor, payload_json, result_json, error_msg, elapsed_ms, created_at, finished_at)
            VALUES ('JOB-ZOMBIE-1', 'demand_recompute', '崩溃残留', 'running', 45, '运行中', '测试', '{}', '{}', '', 0, '2026-12-09 00:00:00', '')
            """
        )
        recovered = job_runner.recover_stale_jobs(conn)
        assert recovered >= 1
        j_after = job_runner.get_job(conn, "JOB-ZOMBIE-1")
        assert j_after is not None and j_after["status"] == "failed" and "重启" in j_after["error_msg"]
        assert cur_wk
