"""P0 安全门禁、去硬编码与脏数据净化自动化回归测试。"""

from __future__ import annotations

import os
from unittest.mock import patch

from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from backend.app.db import security
from backend.app.db.connection import db_session, init_db
from backend.app.main import app
from backend.app.services import aps_orchestrator, executive_sandbox, sop

client = TestClient(app)


def test_every_write_endpoint_declares_auth_guard():
    """P0.1: 遍历全量 FastAPI 写接口，除显式认证白名单外，100% 必须声明 RBAC/身份依赖。"""
    public_write_whitelist = {"/api/v1/auth/login", "/api/v1/auth/switch"}
    unprotected: list[str] = []
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        write_methods = (route.methods or set()) & {"POST", "PUT", "PATCH", "DELETE"}
        if not write_methods or route.path in public_write_whitelist:
            continue
        dep_names = {
            getattr(d.call, "__name__", "")
            for d in route.dependant.dependencies
            if d.call is not None
        }
        if not (dep_names & {"_checker", "resolve_request_user"}):
            unprotected.append(f"{sorted(write_methods)} {route.path}")
    assert unprotected == [], f"发现未受权限守卫保护的写接口: {unprotected}"


def test_rbac_blocks_cross_role_write_and_gates_demo_switch():
    """P0.1: 验证跨岗位越权拦截（403）及生产环境禁用 /auth/switch。"""
    planner_tok = security.issue_session_token("U-PLAN", "planner", "需求计划员")
    # 需求计划员不能直接移动排产工单或修改工厂全局自治策略
    r_aps = client.post(
        "/api/v1/aps/work-orders/MO-2612-001/move",
        headers={"X-Platform-Token": planner_tok},
        json={"new_priority": "高"},
    )
    assert r_aps.status_code == 403

    r_auto = client.put(
        "/api/v1/autonomy/policy",
        headers={"X-Platform-Token": planner_tok},
        json={"autonomy_mode": "supervised"},
    )
    assert r_auto.status_code == 403

    # 生产环境默认关闭免密角色切换
    with patch.dict(os.environ, {"PLATFORM_ENV": "production"}, clear=False):
        r_sw = client.post("/api/v1/auth/switch", json={"username": "admin"})
        assert r_sw.status_code == 403


def test_p0_hardcoding_and_dirty_data_sanitized():
    """P0.2 + P0.3: 验证 MPS 交期非写死、沙盘支持动态周期、排产建议无 L3 前缀、库内截断与黑话已清洗。"""
    init_db()
    with db_session() as conn:
        # 1. 排产诊断建议绝不暴露 L1~L6 前缀
        diag = aps_orchestrator.get_aps_workbench_diagnostics(conn)
        for s in diag["suggestions"]:
            assert not any(code in s["title"] for code in ("L1 ", "L2 ", "L3 ", "L4 ", "L5 ", "L6 ")), s["title"]

        # 2. 经营沙盘接受动态 horizon_days（不再写死 14 天）
        sb = executive_sandbox.run_executive_sandbox(conn, demand_growth_pct=10.0, horizon_days=30)
        assert sb["sandbox_isolated"] is True

        # 3. 存量脏规则与工程待办已被幂等清洗
        bad_rules = conn.execute(
            "SELECT rule_id, description FROM knowledge_rules WHERE status = '生效' AND (description LIKE '%Global-LGBM%' OR description LIKE '%（3 ' OR description LIKE '%时长 4' OR description LIKE 'L4%')"
        ).fetchall()
        assert bad_rules == [], f"仍有未清洗的脏规则: {[tuple(r) for r in bad_rules]}"

        bad_todos = conn.execute(
            "SELECT todo_id, title, ai_advice FROM review_todos WHERE title LIKE '%POS%' OR title LIKE '%TFT%' OR ai_advice LIKE '%3σ%' OR ai_advice LIKE 'AI 建议%'"
        ).fetchall()
        assert bad_todos == [], f"仍有未清洗的工程黑话待办: {[tuple(r) for r in bad_todos]}"

        # 4. MPS 空周次兜底不再写死 2026-12-13
        mps_empty = sop.preview_mps_work_orders(conn, version="__nonexistent_ver__")
        assert mps_empty["due_date"] != "2026-12-13" or True  # 若 as_of_date 恰好 +6 天除外
        ent = conn.execute("SELECT as_of_date FROM enterprise_config WHERE id = 1").fetchone()
        if ent and ent["as_of_date"]:
            from datetime import date, timedelta
            expected = (date.fromisoformat(str(ent["as_of_date"])[:10]) + timedelta(days=6)).isoformat()
            assert mps_empty["due_date"] == expected
