"""Wave 58 — 200 点审计 Phase 1（17 项 P0 紧急止血）永久防回归门禁测试。

覆盖全部 17 项 P0：
- #001~#004: 全仓禁裸 PRAGMA table_info + r[1]，consensus 禁运行期 ALTER TABLE
- #005: 全仓禁裸 PRAGMA query_only 读探针，统一走 adapter.is_readonly_conn 兼容 PG16
- #006: MRP 净需求 QMS 质量隔离校验故障关闭（fail-closed），绝不静默放行齐套
- #007/#071: 迁移禁写 local-auth 明文占位符，verify_password 全环境永久禁用 local-auth 后门
- #008: SQLite 分布式锁原子条件 UPSERT，异常时 fail-closed 返回 False
- #070: 永久下线无过期时间 4 段会话令牌，改密/登出/禁用立即递增 token_version 吊销旧令牌
- #072: 全局 /api/v1 路由默认鉴权门禁，生产态/强制读鉴权态下 100% 业务 GET 匿名返 401
- #073: 外部知识库桥接器强制 SSRF 防火墙与禁止 HTTP 重定向
- #074: 全量写路由禁止采信请求体 body.actor/req.actor/payload.actor
- #139~#142: 前端禁全局快照兜底回滚、禁 canAct 空角色提权、禁硬注入 /governance、禁硬编码张厂长
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.db import adapter, connection, security
from backend.app.main import app
from backend.app.services import demand_mrp_engine, enterprise_kb_bridge

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_APP = REPO_ROOT / "backend" / "app"
FRONTEND_SRC = REPO_ROOT / "frontend" / "src"


def test_p0_001_to_005_zero_bare_pragma_and_pg16_dict_row_compat() -> None:
    """#001-#005: 除 adapter.py 与 connection.py 设置只读外，全仓禁止裸 PRAGMA table_info / query_only。"""
    bad_table_info: list[str] = []
    bad_query_only: list[str] = []

    for py_file in sorted(BACKEND_APP.rglob("*.py")):
        rel = py_file.relative_to(REPO_ROOT).as_posix()
        txt = py_file.read_text(encoding="utf-8")
        if rel != "backend/app/db/adapter.py":
            if re.search(r"PRAGMA\s+table_info", txt, re.IGNORECASE):
                bad_table_info.append(rel)
            # 允许 connection.py 设置 PRAGMA query_only=ON 及注释/docstring 中说明
            for idx, line in enumerate(txt.splitlines(), 1):
                stripped = line.strip()
                if stripped.startswith("#") or '"""' in stripped or "PRAGMA query_only=ON" in stripped:
                    continue
                if re.search(r'execute\s*\(\s*["\']PRAGMA\s+query_only["\']', stripped, re.IGNORECASE):
                    bad_query_only.append(f"{rel}:{idx}")

    assert not bad_table_info, f"发现未收口的裸 PRAGMA table_info: {bad_table_info}"
    assert not bad_query_only, f"发现未收口的裸 PRAGMA query_only 探针: {bad_query_only}"

    # #003: consensus.py 禁止运行期 ALTER TABLE sop_consensus
    consensus_txt = (BACKEND_APP / "services" / "consensus.py").read_text(encoding="utf-8")
    assert "ALTER TABLE sop_consensus" not in consensus_txt

    # 模拟 PG16 dict_row 连接验证 table_columns 与 is_readonly_conn
    class _FakePgCursor:
        def __init__(self, rows: list[dict[str, Any]]):
            self._rows = rows

        def fetchall(self) -> list[dict[str, Any]]:
            return self._rows

        def fetchone(self) -> dict[str, Any] | None:
            return self._rows[0] if self._rows else None

    class _FakePgConn:
        dialect = "postgresql"

        def __init__(self, ro: str = "off"):
            self._ro = ro

        def execute(self, sql: str, params: tuple[Any, ...] = ()) -> _FakePgCursor:
            if "SHOW transaction_read_only" in sql:
                return _FakePgCursor([{"transaction_read_only": self._ro}])
            if "information_schema.columns" in sql:
                return _FakePgCursor([{"name": "id"}, {"name": "manual_adj_qty"}])
            return _FakePgCursor([])

    assert adapter.table_columns(_FakePgConn("off"), "sop_consensus") == ["id", "manual_adj_qty"]
    assert adapter.is_readonly_conn(_FakePgConn("off")) is False
    assert adapter.is_readonly_conn(_FakePgConn("on")) is True


def test_p0_006_mrp_qms_check_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """#006: QMS 质量隔离校验抛异常时必须 fail-closed（待QMS复核），严禁静默放行齐套。"""
    from backend.app.services import inventory_truth

    def _boom(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("QMS service unavailable")

    monkeypatch.setattr(inventory_truth, "evaluate_wo_kitting", _boom)

    with connection.get_read_connection() as conn:
        res = demand_mrp_engine.compute_net_requirements(conn)

    planned_items = [it for it in (res.get("items") or []) if float(it.get("planned_order_qty") or 0.0) > 0]
    if planned_items:
        assert all(it.get("kitting_status") != "齐套" for it in planned_items)
        assert any(it.get("kitting_status") == "待QMS复核" for it in planned_items)


def test_p0_007_071_no_local_auth_weak_password_backdoor(monkeypatch: pytest.MonkeyPatch) -> None:
    """#007/#071: 全环境（含 development）禁止 local-auth 弱口令后门，migrations 不再写入 local-auth。"""
    mig_txt = (BACKEND_APP / "db" / "migrations.py").read_text(encoding="utf-8")
    assert "'local-auth'" not in mig_txt
    assert '"local-auth"' not in mig_txt

    for env in ("development", "staging", "production"):
        monkeypatch.setenv("PLATFORM_ENV", env)
        assert security.verify_password("123456", "local-auth") is False
        assert security.verify_password("admin123", "local-auth") is False
        assert security.verify_password("local-auth", "local-auth") is False


def test_p0_007_legacy_unhashed_dev_users_auto_upgraded_on_migration(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """非生产环境下，存量未哈希占位符账号自动升级为随机盐 PBKDF2 且保持幂等，生产环境不改写。"""
    from backend.app.db import migrations

    db_file = tmp_path / "mig_upgrade.db"
    monkeypatch.setenv("PLATFORM_DB_PATH", str(db_file))
    connection.init_db()
    conn = sqlite3.connect(str(db_file))
    conn.row_factory = sqlite3.Row
    try:
        conn.execute(
            "INSERT OR REPLACE INTO local_users (user_id, username, display_name, role, password_hash, is_active, created_at) "
            "VALUES ('U-ADMIN', 'admin', '张厂长', '管理层', 'local-auth', 1, '2026-12-09')"
        )
        conn.commit()

        monkeypatch.setenv("PLATFORM_ENV", "development")
        monkeypatch.setenv("PLATFORM_DEMO_SEED_PASSWORD", "UpgradePass#2026")
        migrations.run_migrations(conn)
        conn.commit()

        row = conn.execute(
            "SELECT password_hash, must_change_password FROM local_users WHERE user_id = 'U-ADMIN'"
        ).fetchone()
        assert row is not None
        new_hash = str(row["password_hash"])
        assert new_hash.startswith("pbkdf2_sha256$")
        assert int(row["must_change_password"]) == 1
        assert security.verify_password("UpgradePass#2026", new_hash) is True
        assert security.verify_password("123456", new_hash) is False

        # 幂等：已为有效 PBKDF2 哈希时不再被覆盖
        monkeypatch.setenv("PLATFORM_DEMO_SEED_PASSWORD", "AnotherPass#2026")
        migrations.run_migrations(conn)
        conn.commit()
        row2 = conn.execute("SELECT password_hash FROM local_users WHERE user_id = 'U-ADMIN'").fetchone()
        assert str(row2["password_hash"]) == new_hash

        # 生产环境不自动改写存量账号密码占位符
        conn.execute("UPDATE local_users SET password_hash = 'local-auth' WHERE user_id = 'U-ADMIN'")
        conn.commit()
        monkeypatch.setenv("PLATFORM_ENV", "production")
        migrations.run_migrations(conn)
        conn.commit()
        row3 = conn.execute("SELECT password_hash FROM local_users WHERE user_id = 'U-ADMIN'").fetchone()
        assert str(row3["password_hash"]) == "local-auth"
    finally:
        conn.close()


def test_p0_008_distributed_lock_atomic_and_fail_closed() -> None:
    """#008: SQLite 分布式锁必须原子互斥，异常时 fail-closed 返回 False。"""
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.execute("CREATE TABLE system_kv (k TEXT PRIMARY KEY, val TEXT, updated_at TEXT)")

    assert adapter.acquire_distributed_lock(con, "unit_lock_test", ttl_seconds=60) is True
    assert adapter.acquire_distributed_lock(con, "unit_lock_test", ttl_seconds=60) is False

    # 过期后可重新抢占
    con.execute("UPDATE system_kv SET val = '1' WHERE k = 'lock:unit_lock_test'")
    assert adapter.acquire_distributed_lock(con, "unit_lock_test", ttl_seconds=60) is True

    # 异常路径必须 fail-closed 返回 False
    broken = sqlite3.connect(":memory:")
    assert adapter.acquire_distributed_lock(broken, "missing_table_lock", ttl_seconds=60) is False


def test_p0_070_reject_legacy_4part_token_and_revoke_on_logout() -> None:
    """#070: 永久拒收无过期时间的 4 段旧令牌；登出后旧令牌立即被 token_version 吊销。"""
    payload_4 = "U-ADMIN|admin|管理层"
    sig_4 = hmac.new(security._get_master_key(), payload_4.encode("utf-8"), hashlib.sha256).hexdigest()[:24]
    legacy_4part = base64.urlsafe_b64encode(f"{payload_4}|{sig_4}".encode("utf-8")).decode("ascii")
    assert security.verify_session_token(legacy_4part) is None

    client = TestClient(app)
    admin_hdr = {"X-Platform-Token": security.issue_session_token("U-ADMIN", "admin", "管理层")}
    client.post(
        "/api/v1/auth/users",
        json={"username": "logout_test_u", "password": "LogoutPass#2026", "display_name": "登出测试", "role": "需求计划员"},
        headers=admin_hdr,
    )
    r_login = client.post("/api/v1/auth/login", json={"username": "logout_test_u", "password": "LogoutPass#2026"})
    assert r_login.status_code == 200
    tok = r_login.json()["data"]["token"]

    assert client.get("/api/v1/auth/me", headers={"X-Platform-Token": tok}).status_code == 200
    r_out = client.post("/api/v1/auth/logout", headers={"X-Platform-Token": tok})
    assert r_out.status_code == 200
    assert client.get("/api/v1/auth/me", headers={"X-Platform-Token": tok}).status_code == 401


def test_p0_072_global_get_auth_guard_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    """#072: 生产态或 AUTH_ENFORCE_READ=1 下，原 102 个裸奔业务 GET 端点匿名访问全部 401。"""
    monkeypatch.setenv("AUTH_ENFORCE_READ", "1")
    client = TestClient(app)
    admin_hdr = {"X-Platform-Token": security.issue_session_token("U-ADMIN", "admin", "管理层")}

    sample_business_gets = [
        "/api/v1/agent/runs",
        "/api/v1/cockpit/overview",
        "/api/v1/aps/overview?horizon_days=14",
        "/api/v1/features/registry",
        "/api/v1/autonomy/policy",
    ]
    for ep in sample_business_gets:
        r_anon = client.get(ep)
        assert r_anon.status_code == 401, f"{ep} 匿名应返回 401，实际 {r_anon.status_code}"
        r_ok = client.get(ep, headers=admin_hdr)
        assert r_ok.status_code == 200, f"{ep} 持令牌应返回 200，实际 {r_ok.status_code}"


def test_p0_073_kb_bridge_ssrf_and_redirect_blocked() -> None:
    """#073: 外部知识库桥接器拦截 file://、回环、云元数据 IP 与 HTTP 重定向。"""
    for bad_url in (
        "file:///etc/passwd",
        "http://127.0.0.1:8000/internal",
        "http://169.254.169.254/latest/meta-data/",
        "http://localhost:6379/",
    ):
        with pytest.raises(ValueError):
            enterprise_kb_bridge._safe_urlopen_json(bad_url, method="GET", headers={})

    handler = enterprise_kb_bridge._NoRedirectHandler()
    with pytest.raises(ValueError, match="重定向"):
        handler.redirect_request(None, None, 302, "Found", {}, "http://169.254.169.254/")


def test_p0_074_no_untrusted_body_actor_in_routers() -> None:
    """#074: 全部域路由禁止采信前端传入的 body.actor / req.actor / payload.actor。"""
    routers_dir = BACKEND_APP / "api" / "routers"
    offenders: list[str] = []
    for py_file in sorted(routers_dir.glob("*.py")):
        if py_file.name.startswith("_"):
            continue
        txt = py_file.read_text(encoding="utf-8")
        for idx, line in enumerate(txt.splitlines(), 1):
            if re.search(r"\b(body|req|payload)\.actor\b", line):
                offenders.append(f"{py_file.name}:{idx}: {line.strip()}")
    assert not offenders, "发现仍在使用不可信请求体 actor 的路由:\n" + "\n".join(offenders)


def test_p0_139_to_142_frontend_security_invariants() -> None:
    """#139-#142: 前端安全红线静态守卫。"""
    ai_sidebar = (FRONTEND_SRC / "components" / "AiSidebar.tsx").read_text(encoding="utf-8")
    assert "/ops/snapshots?limit=1" not in ai_sidebar

    auth_slice = (FRONTEND_SRC / "store" / "useAuthSlice.ts").read_text(encoding="utf-8")
    assert "withGovernanceRoute" not in auth_slice
    assert "|| '管理层'" not in auth_slice

    sim_bar = (FRONTEND_SRC / "components" / "GlobalSimBar.tsx").read_text(encoding="utf-8")
    assert "actor: '张厂长'" not in sim_bar
