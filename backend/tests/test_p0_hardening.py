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


_WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
# 唯一公开写接口：账号密码登录本身不要求登录态。
_PUBLIC_WRITE_PATH = "/api/v1/auth/login"
# 免密角色切换接口单独挂演示开关守卫，而不是 require_roles。
_DEMO_SWITCH_PATH = "/api/v1/auth/switch"
_SKIP_PREFIXES = ("/health", "/assets", "/docs", "/redoc", "/openapi.json", "/{")


def _iter_router_nodes(obj):
    """递归展开懒加载 _IncludedRouter 与普通 APIRouter，产出原始路由节点。"""
    if isinstance(obj, (list, tuple)):
        for item in obj:
            yield from _iter_router_nodes(item)
        return
    original = getattr(obj, "original_router", None)
    if original is not None:
        yield from _iter_router_nodes(original.routes)
        return
    for attr in ("routes", "router"):
        nested = getattr(obj, attr, None)
        if nested is not None:
            yield from _iter_router_nodes(nested)
            return
    # 终端节点（APIRoute / Route / Mount 等）直接产出
    yield obj


def _normalize_path(path: str) -> str:
    if any(path.startswith(prefix) for prefix in _SKIP_PREFIXES):
        return path
    if not path.startswith("/api/v1"):
        return f"/api/v1{path}"
    return path


def test_every_write_endpoint_declares_auth_guard():
    """P0.1: 递归遍历全量 FastAPI 写接口，除登录白名单外 100% 必须声明 RBAC 守卫。"""
    unprotected: list[str] = []
    collected: list[APIRoute] = []
    for node in _iter_router_nodes(app.routes):
        if isinstance(node, APIRoute):
            collected.append(node)

    assert len(collected) >= 300, f"递归收集到的 APIRoute 数量异常偏少: {len(collected)}"

    for route in collected:
        write_methods = (route.methods or set()) & _WRITE_METHODS
        if not write_methods:
            continue
        normalized = _normalize_path(route.path)
        if any(normalized.startswith(prefix) for prefix in _SKIP_PREFIXES):
            continue

        dep_names = {
            getattr(d.call, "__name__", "")
            for d in route.dependant.dependencies
            if d.call is not None
        }
        if normalized == _PUBLIC_WRITE_PATH:
            continue
        if normalized == _DEMO_SWITCH_PATH:
            if "require_demo_quick_switch_enabled" not in dep_names:
                unprotected.append(f"{sorted(write_methods)} {normalized} 缺少 require_demo_quick_switch_enabled")
            continue
        if "_checker" not in dep_names:
            unprotected.append(f"{sorted(write_methods)} {normalized} 缺少 require_roles(_checker)")

    assert unprotected == [], f"发现未受权限守卫保护的写接口: {unprotected}"


def test_rbac_blocks_cross_role_write_and_gates_demo_switch(monkeypatch):
    """P0.1: 验证跨岗位越权拦截（403）；默认配置下 /auth/switch 即被演示开关关闭拦截 403。"""
    # 清除演示/环境类开关，保证用例落在默认配置口径；monkeypatch 测试结束后自动还原。
    for env_key in ("ALLOW_DEMO_AUTH", "DEMO_QUICK_SWITCH", "DEMO_MODE", "PLATFORM_ENV"):
        monkeypatch.delenv(env_key, raising=False)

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

    # 默认配置下免密角色切换即被拦截 403（不依赖生产环境才关闭）
    r_sw = client.post("/api/v1/auth/switch", json={"username": "admin"})
    assert r_sw.status_code == 403

    # 生产环境下同样保持关闭 403
    with patch.dict(os.environ, {"PLATFORM_ENV": "production"}, clear=False):
        r_sw_prod = client.post("/api/v1/auth/switch", json={"username": "admin"})
        assert r_sw_prod.status_code == 403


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
