"""SQLite 数据中台连接管理：统一 WAL、RowFactory 与事务上下文。"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from backend.app.config import get_settings
from backend.app.db.adapter import get_dialect, is_pg_dsn, open_pg_connection

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"
SCHEMA_PG_PATH = Path(__file__).resolve().parent / "schema_pg.sql"


_CN_TZ = timezone(timedelta(hours=8))


def now_iso() -> str:
    return datetime.now(_CN_TZ).strftime("%Y-%m-%d %H:%M:%S")


def get_connection(db_path: Path | str | None = None) -> Any:
    """自动路由数据库连接：配置 DATABASE_URL=postgresql:// 时使用 PG 连接池，否则使用 SQLite WAL。"""
    settings = get_settings()
    if db_path is None and is_pg_dsn(settings.database_url):
        return open_pg_connection(settings.database_url)
    target = Path(db_path) if db_path is not None else settings.db_path
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=15000")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(db_path: Path | str | None = None) -> Path:
    from backend.app.db.migrations import run_migrations

    settings = get_settings()
    target = Path(db_path) if db_path is not None else settings.db_path
    conn = get_connection(db_path)
    try:
        if get_dialect(conn) == "postgresql" and SCHEMA_PG_PATH.is_file():
            conn.executescript(SCHEMA_PG_PATH.read_text(encoding="utf-8"))
        else:
            conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        run_migrations(conn)
        conn.commit()
    finally:
        conn.close()
    return target


@contextmanager
def db_session(db_path: Path | str | None = None) -> Iterator[Any]:
    from backend.app.db.cache import bump_write_version

    conn = get_connection(db_path)
    before_changes = conn.total_changes
    try:
        yield conn
        conn.commit()
        if conn.total_changes > before_changes:
            bump_write_version(conn)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def is_seeded(conn: sqlite3.Connection) -> bool:
    row = conn.execute("SELECT COUNT(*) AS cnt FROM skus").fetchone()
    return bool(row and int(row["cnt"]) > 0)


def append_audit(
    conn: sqlite3.Connection,
    *,
    actor: str,
    action_type: str,
    target_obj: str,
    before_val: str = "",
    after_val: str = "",
    approval_status: str = "已生效",
    notes: str = "",
) -> None:
    conn.execute(
        """
        INSERT INTO audit_logs (logged_at, actor, action_type, target_obj, before_val, after_val, approval_status, notes)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (now_iso(), actor, action_type, target_obj, before_val, after_val, approval_status, notes),
    )
