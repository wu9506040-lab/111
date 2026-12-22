"""v14.2 WP-15 验收测试：统一 Schema / Alembic 迁移骨架、PostgreSQL 15+ 兼容性清理与重启幂等性守卫。"""

from __future__ import annotations

import ast
import configparser
import hashlib
import json
import re
from pathlib import Path

from backend.app.db import adapter
from backend.app.db.connection import append_audit, db_session
from backend.app.main import ensure_platform_ready
from backend.app.services import data_foundation

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
DB_DIR = BACKEND_DIR / "app" / "db"
SVC_DIR = BACKEND_DIR / "app" / "services"

WP15_OWNED_SERVICES = (
    "data_foundation.py",
    "medium_factory_scale.py",
    "food_factory_seed.py",
    "sop.py",
    "consensus.py",
    "forecasting.py",
    "cockpit.py",
    "config_center.py",
    "v14_1_audit_fix.py",
    "snapshots.py",
    "plan_versions.py",
    "industry_intel.py",
    "weather.py",
    "lot_lifecycle.py",
    "order_feasibility.py",
    "allocation.py",
    "shelf_life.py",
    "importer.py",
    "sandbox_engine.py",
    "simulator.py",
)


def _audit_snapshot(conn) -> tuple[int, str]:
    rows = conn.execute(
        "SELECT id, logged_at, actor, action_type, target_obj, before_val, after_val, approval_status, notes "
        "FROM audit_logs ORDER BY id ASC"
    ).fetchall()
    payload = [tuple(r[k] for k in ("id", "logged_at", "actor", "action_type", "target_obj", "before_val", "after_val", "approval_status", "notes")) for r in rows]
    digest = hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode("utf-8")).hexdigest()
    return len(rows), digest


def test_wp15_ensure_platform_ready_3x_idempotent_and_audit_immutable(isolated_app):
    """连续调用 ensure_platform_ready() 3 次：audit_logs 行数/SHA-256 哈希与用户编辑的 skus.unit 必须 100% 不变。"""
    _client, db_file = isolated_app

    # 模拟用户修改某个 SKU 的计量单位，并插入一条含「件」字样的审计日志（验证审计日志绝对不可被清洗篡改）
    with db_session(db_file) as conn:
        conn.execute("UPDATE skus SET unit = '提' WHERE sku_id = 'SKU-1001'")
        append_audit(
            conn,
            actor="质检管理员",
            action_type="手工核验留痕",
            target_obj="SKU-1001",
            before_val="10 件",
            after_val="10 提",
            approval_status="已生效",
            notes="验证不可变审计记录含 10 件 文本永不被重启清洗",
        )
        baseline_count, baseline_hash = _audit_snapshot(conn)
        baseline_unit = str(conn.execute("SELECT unit FROM skus WHERE sku_id = 'SKU-1001'").fetchone()["unit"])
        assert baseline_unit == "提"

    # 连续重启 3 次 ensure_platform_ready()
    for _ in range(3):
        ensure_platform_ready()

    with db_session(db_file) as conn:
        after_count, after_hash = _audit_snapshot(conn)
        after_unit = str(conn.execute("SELECT unit FROM skus WHERE sku_id = 'SKU-1001'").fetchone()["unit"])
        assert after_count == baseline_count, f"重启导致 audit_logs 行数漂移: {baseline_count} -> {after_count}"
        assert after_hash == baseline_hash, "重启意外篡改了不可变 audit_logs 内容哈希"
        assert after_unit == "提", f"重启覆写了用户手工编辑的 skus.unit: 期望 '提'，实际 {after_unit!r}"

        # 显式调用 ensure_v74_integrity(conn) 同样不得修改 audit_logs 或 skus.unit
        res = data_foundation.ensure_v74_integrity(conn)
        assert res["sku_unit_fixed"] == 0
        c2, h2 = _audit_snapshot(conn)
        assert c2 == baseline_count and h2 == baseline_hash
        assert str(conn.execute("SELECT unit FROM skus WHERE sku_id = 'SKU-1001'").fetchone()["unit"]) == "提"


def test_wp15_static_scan_zero_sqlite_only_idioms_in_owned_services():
    """静态正则+AST 扫描：WP-15 归属全部 service 文件 0 残留 sqlite_master / datetime('now') / INSERT OR REPLACE / rowid / 2参MAXMIN / done_at / 静默except pass。"""
    pat_sqlite_master = re.compile(r"sqlite_master", re.IGNORECASE)
    pat_datetime_now = re.compile(r"datetime\s*\(\s*'now'", re.IGNORECASE)
    pat_insert_replace = re.compile(r"INSERT\s+OR\s+REPLACE", re.IGNORECASE)
    pat_rowid = re.compile(r"\browid\b", re.IGNORECASE)
    pat_done_at = re.compile(r"\bdone_at\b", re.IGNORECASE)
    pat_max_min_2arg = re.compile(r"\b(MAX|MIN)\s*\([^()\n]+,[^()\n]+\)")

    violations: list[str] = []
    for fname in WP15_OWNED_SERVICES:
        fpath = SVC_DIR / fname
        assert fpath.is_file(), f"缺少归属服务文件: {fpath}"
        txt = fpath.read_text(encoding="utf-8")

        for label, pat in (
            ("sqlite_master", pat_sqlite_master),
            ("datetime('now')", pat_datetime_now),
            ("INSERT OR REPLACE", pat_insert_replace),
            ("rowid", pat_rowid),
            ("done_at", pat_done_at),
            ("2-arg SQL MAX/MIN", pat_max_min_2arg),
        ):
            for m in pat.finditer(txt):
                line_no = txt[: m.start()].count("\n") + 1
                violations.append(f"{fname}:{line_no} [{label}] -> {m.group(0)!r}")

        # AST 检查：不允许裸 `except Exception: pass`
        tree = ast.parse(txt, filename=str(fpath))
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler):
                if len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
                    if node.type is None or (isinstance(node.type, ast.Name) and node.type.id == "Exception"):
                        violations.append(f"{fname}:{node.lineno} [silent except pass]")

    assert violations == [], "检测到未清理的 SQLite 专属语法或静默异常:\n" + "\n".join(violations[:20])


def test_wp15_adapter_helpers_and_unified_schema_pg_parity(isolated_app):
    """验证 adapter 跨方言探针函数、schema.sql / schema_pg.sql 表级 100% 对齐及 PG 方言转译无 SQLite 专属语法。"""
    _client, db_file = isolated_app

    with db_session(db_file) as conn:
        tables = adapter.list_tables(conn)
        assert len(tables) >= 90, f"统一表数量异常偏低: {len(tables)}"
        for expected_tbl in (
            "processes",
            "process_line_compat",
            "channel_shelf_life_rules",
            "sku_line_rates",
            "plan_versions",
            "system_seed_flags",
            "inventory_lots",
            "atp_soft_pegs",
            "material_alternates",
            "safety_stock_schedules",
            "industry_intel_batches",
        ):
            assert adapter.table_exists(conn, expected_tbl), f"表不存在: {expected_tbl}"
        assert not adapter.table_exists(conn, "nonexistent_wp15_table_xyz")
        assert adapter.column_exists(conn, "system_seed_flags", "applied_at")
        assert adapter.column_exists(conn, "skus", "sku_id")
        assert not adapter.column_exists(conn, "skus", "nonexistent_col_xyz")

    # 校验 schema.sql 与 schema_pg.sql 表集合 100% 对齐，且 schema_pg.sql 0 残留 SQLite 专属 DDL
    re_ct = re.compile(r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+([a-zA-Z0-9_]+)", re.IGNORECASE)
    schema_sql = (DB_DIR / "schema.sql").read_text(encoding="utf-8")
    schema_pg = (DB_DIR / "schema_pg.sql").read_text(encoding="utf-8")
    sqlite_tables = {m.lower() for m in re_ct.findall(schema_sql)}
    pg_tables = {m.lower() for m in re_ct.findall(schema_pg)}
    assert sqlite_tables == pg_tables, f"schema.sql 与 schema_pg.sql 表集不一致: diff={sqlite_tables ^ pg_tables}"

    assert "AUTOINCREMENT" not in schema_pg.upper()
    assert "PRAGMA" not in schema_pg.upper()
    assert "sqlite_master" not in schema_pg.lower()

    # 校验 translate_sql_for_pg 对典型查询和 DDL 的转译
    pg_q = adapter.translate_sql_for_pg(
        "INSERT INTO system_seed_flags (flag_key, applied_at) VALUES (?, ?) ON CONFLICT(flag_key) DO UPDATE SET applied_at = excluded.applied_at"
    )
    assert "%s" in pg_q and "?" not in pg_q
    pg_dt = adapter.translate_sql_for_pg("SELECT datetime('now')")
    assert "CURRENT_TIMESTAMP" in pg_dt and "datetime('now')" not in pg_dt.lower()


def test_wp15_alembic_files_exist_and_valid():
    """验证 Alembic 工程骨架文件存在且 INI / Python 语法完全合法。"""
    ini_path = BACKEND_DIR / "alembic.ini"
    env_path = BACKEND_DIR / "alembic" / "env.py"
    mako_path = BACKEND_DIR / "alembic" / "script.py.mako"
    rev_path = BACKEND_DIR / "alembic" / "versions" / "0001_unified_schema.py"

    for p in (ini_path, env_path, mako_path, rev_path):
        assert p.is_file(), f"缺少 Alembic 文件: {p}"

    cfg = configparser.ConfigParser()
    cfg.read(ini_path, encoding="utf-8")
    assert cfg.has_section("alembic")
    assert cfg.get("alembic", "script_location") == "alembic"

    for py_file in (env_path, rev_path):
        source = py_file.read_text(encoding="utf-8")
        ast.parse(source, filename=str(py_file))

    rev_src = rev_path.read_text(encoding="utf-8")
    assert 'revision = "0001_unified_schema"' in rev_src
    assert "def upgrade()" in rev_src and "def downgrade()" in rev_src
