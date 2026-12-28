"""WP-01 RBAC 全量写路由回归：路由守卫静态遍历 + 匿名 401 + 越权 403 + 演示开关默认关闭。

覆盖四条 DoD：
  a) 递归收集 app 全部 APIRoute（兼容懒加载 _IncludedRouter），逐条校验写接口守卫依赖；
  b) 无任何 Token/Header 匿名调用 6 个高危写接口，全部返回 401；
  c) 需求计划员 Token 调用受限写接口返回 403；
  d) 默认配置下 /auth/switch 返回 403，/auth/login 登录成功，/auth/me 鉴权通过，匿名 /auth/me 返回 401。
"""

from __future__ import annotations

from typing import Any, Iterator

from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from backend.app.db import security
from backend.app.main import app

WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

# 公开白名单：账号密码登录本身不要求登录态；其余写接口一律必须挂 RBAC 守卫。
PUBLIC_WRITE_PATH = "/api/v1/auth/login"
# 免密角色切换接口单独挂演示开关守卫，而不是 require_roles。
DEMO_SWITCH_PATH = "/api/v1/auth/switch"

# 非业务 API（健康检查、静态资源、SPA 回退等）不参与写接口守卫校验。
_SKIP_PREFIXES = ("/health", "/assets", "/docs", "/redoc", "/openapi.json", "/{")


def _iter_router_nodes(obj: Any) -> Iterator[Any]:
    """递归展开懒加载 _IncludedRouter 与普通 APIRouter，产出原始节点。"""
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


def _collect_routes() -> list[APIRoute]:
    """递归收集 app 中全部 APIRoute（含嵌套懒加载子路由树）。"""
    collected: list[APIRoute] = []
    for node in _iter_router_nodes(app.routes):
        if isinstance(node, APIRoute):
            collected.append(node)
    return collected


def _normalize_path(path: str) -> str:
    """子路由路径可能不带 /api/v1 前缀，规范化时补齐；健康检查/静态资源等除外。"""
    if any(path.startswith(prefix) for prefix in _SKIP_PREFIXES):
        return path
    if not path.startswith("/api/v1"):
        return f"/api/v1{path}"
    return path


def _dep_call_names(route: APIRoute) -> set[str]:
    names: set[str] = set()
    for dep in route.dependant.dependencies:
        call = getattr(dep, "call", None)
        if call is not None:
            names.add(getattr(call, "__name__", ""))
    return names


# --------------------------------------------------------------------------- #
# DoD a: 全量写接口守卫静态校验
# --------------------------------------------------------------------------- #


def test_all_write_routes_declare_rbac_guard():
    """除登录与演示切换外，每条写接口必须挂 require_roles（依赖调用名 _checker）。"""
    routes = _collect_routes()
    # 递归必须真正穿透到嵌套子路由树，否则收集数量会明显偏低。
    assert len(routes) >= 300, f"递归收集到的 APIRoute 数量异常偏少: {len(routes)}"

    unprotected: list[str] = []
    seen: set[tuple[str, str]] = set()

    for route in routes:
        write_methods = (route.methods or set()) & WRITE_METHODS
        if not write_methods:
            continue
        normalized = _normalize_path(route.path)
        if any(normalized.startswith(prefix) for prefix in _SKIP_PREFIXES):
            continue

        for method in sorted(write_methods):
            key = (method, normalized)
            assert key not in seen, f"发现重复的写路由: {method} {normalized}"
            seen.add(key)

        dep_names = _dep_call_names(route)
        if normalized == PUBLIC_WRITE_PATH:
            continue
        if normalized == DEMO_SWITCH_PATH:
            if "require_demo_quick_switch_enabled" not in dep_names:
                unprotected.append(f"{sorted(write_methods)} {normalized} 缺少 require_demo_quick_switch_enabled")
            continue
        if "_checker" not in dep_names:
            unprotected.append(f"{sorted(write_methods)} {normalized} 缺少 require_roles(_checker)")

    assert unprotected == [], f"发现未受权限守卫保护的写接口: {unprotected}"


def test_no_duplicate_write_routes():
    """不存在重复的 (method, normalized_path) 写路由。"""
    seen: list[tuple[str, str]] = []
    for route in _collect_routes():
        write_methods = (route.methods or set()) & WRITE_METHODS
        if not write_methods:
            continue
        normalized = _normalize_path(route.path)
        if any(normalized.startswith(prefix) for prefix in _SKIP_PREFIXES):
            continue
        for method in sorted(write_methods):
            seen.append((method, normalized))
    duplicates = {key for key in seen if seen.count(key) > 1}
    assert not duplicates, f"发现重复写路由: {sorted(duplicates)}"


# --------------------------------------------------------------------------- #
# DoD b: 匿名高危写接口一律 401
# --------------------------------------------------------------------------- #

ANONYMOUS_WRITE_CASES: list[tuple[str, str, dict[str, Any]]] = [
    ("POST", "/api/v1/versions/publish", {}),
    ("POST", "/api/v1/sop/shortage-auto-schedule", {}),
    ("POST", "/api/v1/aps/alt-bom/apply", {}),
    ("PUT", "/api/v1/platform/industry-pack", {}),
    ("POST", "/api/v1/sop/lots/LOT-TEST/release", {}),
    ("POST", "/api/v1/ingestion/jobs/1/rollback", {}),
]


def test_anonymous_high_risk_writes_rejected_401():
    client = TestClient(app)
    for method, path, body in ANONYMOUS_WRITE_CASES:
        if method == "POST":
            resp = client.post(path, json=body)
        elif method == "PUT":
            resp = client.put(path, json=body)
        elif method == "PATCH":
            resp = client.patch(path, json=body)
        else:
            resp = client.delete(path, json=body)
        assert resp.status_code == 401, f"匿名 {method} {path} 应返回 401，实际 {resp.status_code}: {resp.text}"


# --------------------------------------------------------------------------- #
# DoD c: 需求计划员越权写操作 403
# --------------------------------------------------------------------------- #


def test_planner_role_blocked_from_restricted_writes_403():
    planner_tok = security.issue_session_token("U-PLAN", "planner", "需求计划员")
    headers = {"X-Platform-Token": planner_tok}
    client = TestClient(app)

    r_industry = client.put("/api/v1/platform/industry-pack", headers=headers, json={})
    assert r_industry.status_code == 403, f"需求计划员改行业包应返回 403，实际 {r_industry.status_code}: {r_industry.text}"

    r_alt_bom = client.post("/api/v1/aps/alt-bom/apply", headers=headers, json={})
    assert r_alt_bom.status_code == 403, f"需求计划员启用替代料应返回 403，实际 {r_alt_bom.status_code}: {r_alt_bom.text}"


# --------------------------------------------------------------------------- #
# DoD d: 默认配置演示开关关闭、登录与会话校验
# --------------------------------------------------------------------------- #


def test_default_config_switch_disabled_login_and_me(monkeypatch):
    # 清除演示/环境类开关，保证用例落在默认配置口径；monkeypatch 测试结束后自动还原。
    for env_key in ("ALLOW_DEMO_AUTH", "DEMO_QUICK_SWITCH", "DEMO_MODE", "PLATFORM_ENV"):
        monkeypatch.delenv(env_key, raising=False)

    client = TestClient(app)

    # 默认配置下免密角色切换即被拦截 403（不依赖生产环境才关闭）。
    r_switch = client.post("/api/v1/auth/switch", json={"username": "admin"})
    assert r_switch.status_code == 403, f"默认配置 /auth/switch 应返回 403，实际 {r_switch.status_code}: {r_switch.text}"

    # P0 #007/#071：先通过管理员创建标准随机盐 PBKDF2 账号，再验证标准账号密码登录（禁止 local-auth 弱口令后门）。
    admin_hdr = {"X-Platform-Token": security.issue_session_token("U-ADMIN", "admin", "管理层")}
    client.post(
        "/api/v1/auth/users",
        json={"username": "rbac_login_test", "password": "StrongLogin#2026", "display_name": "RBAC测试员", "role": "需求计划员"},
        headers=admin_hdr,
    )
    r_login = client.post("/api/v1/auth/login", json={"username": "rbac_login_test", "password": "StrongLogin#2026"})
    assert r_login.status_code == 200, f"登录应返回 200，实际 {r_login.status_code}: {r_login.text}"
    token = r_login.json()["data"]["token"]
    assert token, "登录响应 data.token 不能为空"

    # 携带会话 Token 访问 /auth/me，鉴权通过且 authenticated=True。
    r_me = client.get("/api/v1/auth/me", headers={"X-Platform-Token": token})
    assert r_me.status_code == 200, f"已登录 /auth/me 应返回 200，实际 {r_me.status_code}: {r_me.text}"
    assert r_me.json()["data"]["authenticated"] is True

    # 匿名访问 /auth/me 必须 401，不再静默放行访客身份。
    r_anon_me = client.get("/api/v1/auth/me")
    assert r_anon_me.status_code == 401, f"匿名 /auth/me 应返回 401，实际 {r_anon_me.status_code}: {r_anon_me.text}"
