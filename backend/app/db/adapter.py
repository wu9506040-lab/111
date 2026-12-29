"""PostgreSQL + SQLite 双引擎数据库适配层：透明方言转译、连接池管理与统一 Connection 契约。"""

from __future__ import annotations

import logging

import atexit
import contextlib
import re
import sqlite3
import threading
import uuid
import zlib

_logger = logging.getLogger(__name__)
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_CN_TZ = timezone(timedelta(hours=8))


def cn_today():
    """统一使用东八区 UTC+8 日期，消除容器 UTC 时区跨日漂移（#064）。"""
    return datetime.now(_CN_TZ).date()


def now_iso() -> str:
    return datetime.now(_CN_TZ).strftime("%Y-%m-%d %H:%M:%S")

_PG_POOL_LOCK = threading.Lock()
_PG_POOLS: dict[str, Any] = {}
_SCHEMA_META_CACHE: dict[str, dict[str, Any]] | None = None


def is_pg_dsn(dsn: str | None) -> bool:
    s = (dsn or "").strip().lower()
    return s.startswith("postgresql://") or s.startswith("postgres://")



_SAFE_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def safe_ident(ident: str) -> str:
    """校验 SQL 标识符（表名/列名），防止拼接注入与非法字符（#059）。"""
    cleaned = str(ident or "").strip()
    if not cleaned or not _SAFE_IDENT_RE.match(cleaned):
        raise ValueError(f"非法 SQL 标识符: {ident!r}")
    return cleaned


def get_dialect(conn: Any) -> str:
    return getattr(conn, "dialect", "sqlite")


def list_tables(conn: Any) -> list[str]:
    """跨方言列出当前库所有业务表名（PostgreSQL 查 information_schema.tables，SQLite 查 sqlite_master）。"""
    if get_dialect(conn) == "postgresql":
        rows = conn.execute(
            "SELECT table_name AS name FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' ORDER BY table_name"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    return [str(r["name"] if isinstance(r, dict) or hasattr(r, "keys") else r[0]) for r in rows]


def table_exists(conn: Any, table_name: str) -> bool:
    """跨方言判断指定表是否存在（PostgreSQL 查 information_schema.tables，SQLite 查 sqlite_master）。"""
    tbl = (table_name or "").strip()
    if not tbl:
        return False
    if get_dialect(conn) == "postgresql":
        row = conn.execute(
            "SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = ?",
            (tbl.lower(),),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?",
            (tbl,),
        ).fetchone()
    return row is not None


def table_columns(conn: Any, table_name: str) -> list[str]:
    """跨方言列出指定表的全部列名。"""
    tbl = (table_name or "").strip()
    if not tbl or not re.match(r"^[a-zA-Z_][a-zA-Z0-9_]*$", tbl):
        return []
    if get_dialect(conn) == "postgresql":
        rows = conn.execute(
            "SELECT column_name AS name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = ? ORDER BY ordinal_position",
            (tbl.lower(),),
        ).fetchall()
    else:
        rows = conn.execute(f"PRAGMA table_info({tbl})").fetchall()
    return [str(r["name"] if isinstance(r, dict) or hasattr(r, "keys") else r[1]) for r in rows]


def column_exists(conn: Any, table_name: str, col_name: str) -> bool:
    """跨方言判断指定表是否包含指定列。"""
    target = (col_name or "").strip().lower()
    if not target:
        return False
    return any(c.lower() == target for c in table_columns(conn, table_name))


def is_readonly_conn(conn: Any) -> bool:
    """跨方言检测当前连接是否处于物理只读模式（PG 查 SHOW transaction_read_only，SQLite 查 PRAGMA query_only）。"""
    try:
        if get_dialect(conn) == "postgresql":
            row = conn.execute("SHOW transaction_read_only").fetchone()
            if row is None:
                return False
            val = row["transaction_read_only"] if isinstance(row, dict) or hasattr(row, "keys") else row[0]
            return str(val or "").strip().lower() == "on"
        row = conn.execute("PRAGMA query_only").fetchone()
        if row is None:
            return False
        val = row[0] if not isinstance(row, dict) else next(iter(row.values()), 0)
        return int(val or 0) == 1
    except Exception as exc:
        _logger.debug("is_readonly_conn probe skipped: %s", exc)
        return False


def _load_schema_table_meta() -> dict[str, dict[str, Any]]:
    """从 schema.sql 解析每张表的有序字段与冲突主键/唯一键，用于将 INSERT OR REPLACE 精准转译为 PG ON CONFLICT DO UPDATE。"""
    global _SCHEMA_META_CACHE
    if _SCHEMA_META_CACHE is not None:
        return _SCHEMA_META_CACHE

    schema_path = Path(__file__).resolve().parent / "schema.sql"
    meta: dict[str, dict[str, Any]] = {}
    if not schema_path.is_file():
        _SCHEMA_META_CACHE = meta
        return meta

    text = schema_path.read_text(encoding="utf-8")
    for m in re.finditer(
        r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+([a-zA-Z0-9_]+)\s*\((.*?)\);",
        text,
        re.IGNORECASE | re.DOTALL,
    ):
        tbl = m.group(1).lower()
        body = m.group(2)
        cols: list[str] = []
        pk_cols: list[str] = []
        uniq_cols: list[str] = []
        auto_pk = False
        for raw_ln in body.splitlines():
            ln = re.sub(r"--.*$", "", raw_ln).strip().rstrip(",")
            if not ln:
                continue
            low_ln = ln.lower()
            m_pk = re.match(r"primary\s+key\s*\(([^)]+)\)", ln, re.IGNORECASE)
            if m_pk:
                pk_cols = [c.strip().strip('"`') for c in m_pk.group(1).split(",") if c.strip()]
                continue
            m_uq = re.match(r"unique\s*\(([^)]+)\)", ln, re.IGNORECASE)
            if m_uq:
                if not uniq_cols:
                    uniq_cols = [c.strip().strip('"`') for c in m_uq.group(1).split(",") if c.strip()]
                continue
            if low_ln.startswith(("foreign ", "check ", "constraint ")):
                continue
            col_name = ln.split()[0].strip('"`')
            if not col_name or not re.match(r"^[a-zA-Z_][a-zA-Z0-9_]*$", col_name):
                continue
            cols.append(col_name)
            if "primary key" in low_ln:
                pk_cols = [col_name]
                if "autoincrement" in low_ln:
                    auto_pk = True
        conflict = uniq_cols if (auto_pk and uniq_cols) else (pk_cols or uniq_cols)
        meta[tbl] = {"columns": cols, "conflict": conflict, "auto_pk": auto_pk}

    _SCHEMA_META_CACHE = meta
    return meta


def _translate_insert_or_replace(sql: str) -> str:
    """将 SQLite 的 INSERT OR REPLACE 精准转译为标准 PostgreSQL INSERT ... ON CONFLICT (...) DO UPDATE SET ...。"""
    m = re.match(
        r"^\s*INSERT\s+OR\s+REPLACE\s+INTO\s+([a-zA-Z0-9_]+)\s*(\(([^)]*)\))?\s*(VALUES\b.*)$",
        sql.strip().rstrip(";"),
        re.IGNORECASE | re.DOTALL,
    )
    if not m:
        return sql
    tbl = m.group(1)
    col_group = m.group(3)
    values_part = m.group(4)
    meta = _load_schema_table_meta().get(tbl.lower())
    if not meta or not meta.get("conflict"):
        _logger.warning("_translate_insert_or_replace: table %s missing PK/UNIQUE meta; falling back to ON CONFLICT DO NOTHING", tbl)
        base = re.sub(r"(?i)^INSERT\s+OR\s+REPLACE\s+INTO\b", "INSERT INTO", sql.strip().rstrip(";"), count=1)
        return f"{base} ON CONFLICT DO NOTHING"

    if col_group is not None:
        cols = [c.strip().strip('"`') for c in col_group.split(",") if c.strip()]
        col_clause = f" ({', '.join(cols)})"
    else:
        cols = list(meta["columns"])
        col_clause = f" ({', '.join(cols)})" if cols else ""

    conflict_cols = [c for c in meta["conflict"] if c in cols] or list(meta["conflict"])
    update_cols = [c for c in cols if c not in conflict_cols]
    if update_cols:
        set_clause = ", ".join(f"{c} = EXCLUDED.{c}" for c in update_cols)
        on_conflict = f" ON CONFLICT ({', '.join(conflict_cols)}) DO UPDATE SET {set_clause}"
    else:
        on_conflict = f" ON CONFLICT ({', '.join(conflict_cols)}) DO NOTHING"
    return f"INSERT INTO {tbl}{col_clause} {values_part}{on_conflict}"


def _translate_group_concat(sql: str) -> str:
    """括号配对解析 GROUP_CONCAT([DISTINCT] expr [, sep]) -> STRING_AGG([DISTINCT] (expr)::text, sep)。"""
    out: list[str] = []
    i = 0
    n = len(sql)
    pat = re.compile(r"\bGROUP_CONCAT\s*\(", re.IGNORECASE)
    while i < n:
        m = pat.search(sql, i)
        if not m:
            out.append(sql[i:])
            break
        out.append(sql[i:m.start()])
        j = m.end()
        depth = 1
        in_sq = False
        comma_pos = -1
        while j < n and depth > 0:
            ch = sql[j]
            if ch == "'":
                if in_sq and j + 1 < n and sql[j + 1] == "'":
                    j += 2
                    continue
                in_sq = not in_sq
            elif not in_sq:
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth == 0:
                        break
                elif ch == "," and depth == 1 and comma_pos == -1:
                    comma_pos = j
            j += 1
        if depth != 0:
            out.append(sql[m.start():])
            break
        inner = sql[m.end():j].strip()
        if comma_pos != -1:
            expr = sql[m.end():comma_pos].strip()
            sep = sql[comma_pos + 1:j].strip() or "','"
        else:
            expr = inner
            sep = "','"
        distinct_m = re.match(r"(?i)^DISTINCT\s+(.+)$", expr, re.DOTALL)
        if distinct_m:
            out.append(f"STRING_AGG(DISTINCT ({distinct_m.group(1).strip()})::text, {sep})")
        else:
            out.append(f"STRING_AGG(({expr})::text, {sep})")
        i = j + 1
    return "".join(out)


def _split_sql_statements(sql_script: str) -> list[str]:
    """安全切分 SQL 脚本：识别单引号、-- 行注释、/* 块注释 */ 与 PG $$ 美元引号（#012）。"""
    stmts: list[str] = []
    buf: list[str] = []
    i = 0
    n = len(sql_script)
    in_sq = False
    dollar_tag: str | None = None
    while i < n:
        ch = sql_script[i]
        nxt = sql_script[i + 1] if i + 1 < n else ""
        if dollar_tag is not None:
            if sql_script.startswith(dollar_tag, i):
                buf.append(dollar_tag)
                i += len(dollar_tag)
                dollar_tag = None
            else:
                buf.append(ch)
                i += 1
            continue
        if in_sq:
            buf.append(ch)
            if ch == "'":
                if nxt == "'":
                    buf.append(nxt)
                    i += 2
                    continue
                in_sq = False
            i += 1
            continue
        if ch == "-" and nxt == "-":
            while i < n and sql_script[i] != "\n":
                i += 1
            continue
        if ch == "/" and nxt == "*":
            i += 2
            while i + 1 < n and not (sql_script[i] == "*" and sql_script[i + 1] == "/"):
                i += 1
            i += 2
            continue
        if ch == "'":
            in_sq = True
            buf.append(ch)
            i += 1
            continue
        if ch == "$":
            m_tag = re.match(r"\$[a-zA-Z0-9_]*\$", sql_script[i:])
            if m_tag:
                dollar_tag = m_tag.group(0)
                buf.append(dollar_tag)
                i += len(dollar_tag)
                continue
        if ch == ";":
            st = "".join(buf).strip()
            if st:
                stmts.append(st)
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        stmts.append(tail)
    return stmts


def _replace_qmarks_outside_quotes(sql: str) -> str:
    """将 SQL 中单引号字符串之外的 ? 占位符安全替换为 PostgreSQL 的 %s。"""
    out: list[str] = []
    in_single = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            if in_single and i + 1 < n and sql[i + 1] == "'":
                out.append("''")
                i += 2
                continue
            in_single = not in_single
            out.append(ch)
        elif ch == "?" and not in_single:
            out.append("%s")
        elif ch == "%" and not in_single:
            out.append("%%")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def translate_sql_for_pg(sql: str) -> str:
    """将 SQLite 常用语法平滑转译为标准 PostgreSQL 16 语法（含 INSERT OR REPLACE、GROUP_CONCAT、PRAGMA）。"""
    s = sql.strip()
    low = s.lower()

    # PRAGMA 兼容转译
    if low.startswith("pragma "):
        m_ti = re.match(r"pragma\s+table_info\(\s*([a-zA-Z0-9_]+)\s*\)", s, re.IGNORECASE)
        if m_ti:
            tbl = m_ti.group(1).lower()
            return (
                "SELECT column_name AS name FROM information_schema.columns "
                f"WHERE table_schema = 'public' AND table_name = '{tbl}'"
            )
        return "SELECT 1"

    # INSERT OR REPLACE -> INSERT ... ON CONFLICT(...) DO UPDATE SET ...
    if re.match(r"insert\s+or\s+replace\s+into\b", s, re.IGNORECASE):
        s = _translate_insert_or_replace(s)

    # INSERT OR IGNORE -> INSERT ... ON CONFLICT DO NOTHING
    if re.match(r"insert\s+or\s+ignore\s+into\b", s, re.IGNORECASE):
        s = re.sub(r"(?i)^insert\s+or\s+ignore\s+into\b", "INSERT INTO", s, count=1)
        if "on conflict" not in s.lower():
            s = s.rstrip(";") + " ON CONFLICT DO NOTHING"

    # GROUP_CONCAT(...) 括号配对安全转译，支持嵌套函数与双参数自定义分隔符（#011）
    s = _translate_group_concat(s)

    # ALTER TABLE ... ADD COLUMN -> ADD COLUMN IF NOT EXISTS（#067：仅对 ALTER TABLE 语句生效）
    if low.startswith("alter table"):
        s = re.sub(
            r"(?i)\bADD\s+COLUMN\s+(?!IF\s+NOT\s+EXISTS\b)",
            "ADD COLUMN IF NOT EXISTS ",
            s,
        )

    # DDL 类型兼容
    s = re.sub(r"(?i)\bINTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT\b", "SERIAL PRIMARY KEY", s)
    s = re.sub(r"(?i)\bAUTOINCREMENT\b", "", s)
    s = re.sub(r"(?i)\bdatetime\s*\(\s*'now'\s*\)", "CURRENT_TIMESTAMP", s)

    return _replace_qmarks_outside_quotes(s)


def close_all_pools() -> None:
    """优雅关闭所有已缓存的 PostgreSQL 连接池（#061）。"""
    with _PG_POOL_LOCK:
        pools = list(_PG_POOLS.values())
        _PG_POOLS.clear()
    for pool in pools:
        try:
            pool.close()
        except Exception as exc:
            _logger.debug("close_all_pools error ignored: %s", exc)


atexit.register(close_all_pools)


def _get_pg_pool(dsn: str) -> Any:
    with _PG_POOL_LOCK:
        pool = _PG_POOLS.get(dsn)
        if pool is not None:
            return pool
        from psycopg.rows import dict_row  # type: ignore
        from psycopg_pool import ConnectionPool  # type: ignore

        min_sz = max(1, int(os.environ.get("PG_POOL_MIN_SIZE", "2") or 2))
        max_sz = max(min_sz, int(os.environ.get("PG_POOL_MAX_SIZE", "20") or 20))
        timeout_s = max(5.0, float(os.environ.get("PG_POOL_TIMEOUT", "30") or 30))
        max_life = max(60.0, float(os.environ.get("PG_POOL_MAX_LIFETIME", "1800") or 1800))

        pool = ConnectionPool(
            conninfo=dsn,
            min_size=min_sz,
            max_size=max_sz,
            timeout=timeout_s,
            max_lifetime=max_life,
            kwargs={"row_factory": dict_row, "autocommit": False},
            open=True,
        )
        _PG_POOLS[dsn] = pool
        return pool


class PgCompatConnection:
    """将 psycopg3 连接包装为与 sqlite3.Connection 100% 兼容的统一接口。"""

    dialect = "postgresql"

    def __init__(self, raw_conn: Any, pool: Any | None = None) -> None:
        self._conn = raw_conn
        self._pool = pool
        self._total_changes = 0

    @property
    def total_changes(self) -> int:
        return self._total_changes

    @property
    def in_transaction(self) -> bool:
        try:
            from psycopg.pq import TransactionStatus  # type: ignore

            return self._conn.info.transaction_status in (
                TransactionStatus.INTRANS,
                TransactionStatus.INERROR,
            )
        except Exception as exc:
            _logger.warning("PgCompatConnection.in_transaction probe failed (assuming True): %s", exc)
            return True

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> Any:
        pg_sql = translate_sql_for_pg(sql)
        cur = self._conn.cursor()
        if params:
            cur.execute(pg_sql, tuple(params))
        else:
            cur.execute(pg_sql)
        verb = pg_sql.lstrip().split(" ", 1)[0].upper() if pg_sql.strip() else ""
        if verb in ("CREATE", "ALTER", "DROP"):
            self._total_changes += 1
        elif verb in ("INSERT", "UPDATE", "DELETE"):
            rc = cur.rowcount
            self._total_changes += max(0, int(rc)) if rc is not None and rc > 0 else 0
        return cur

    def executescript(self, sql_script: str) -> None:
        for st in _split_sql_statements(sql_script):
            self.execute(st)

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        # 归还连接池前强制清理未提交/出错事务；回滚失败则销毁连接绝不归还池中（#014）
        broken = False
        if self.in_transaction:
            try:
                self._conn.rollback()
            except Exception as exc:
                broken = True
                _logger.warning("PgCompatConnection.close rollback failed, discarding conn: %s", exc)
        if broken:
            try:
                self._conn.close()
            except Exception as exc:
                _logger.debug("PgCompatConnection broken close ignored: %s", exc)
            if self._pool is not None:
                try:
                    self._pool.putconn(self._conn)
                except Exception as exc:
                    _logger.debug("PgCompatConnection broken putconn ignored: %s", exc)
            return
        if self._pool is not None:
            self._pool.putconn(self._conn)
        else:
            self._conn.close()


def open_pg_connection(dsn: str) -> PgCompatConnection:
    pool = _get_pg_pool(dsn)
    raw = pool.getconn()
    return PgCompatConnection(raw, pool=pool)


def safe_execute_optional(conn: Any, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> Any | None:
    """在双引擎下安全执行可选探测查询：PG 使用 SAVEPOINT 防止单条探针失败令外层事务进入 INERROR。"""
    if get_dialect(conn) == "postgresql":
        sp = f"sp_opt_{uuid.uuid4().hex[:8]}"
        try:
            conn.execute(f"SAVEPOINT {sp}")
            cur = conn.execute(sql, params)
            conn.execute(f"RELEASE SAVEPOINT {sp}")
            return cur
        except Exception:
            try:
                conn.execute(f"ROLLBACK TO SAVEPOINT {sp}")
                conn.execute(f"RELEASE SAVEPOINT {sp}")
            except Exception as exc:
                _logger.warning("safe_execute_optional rollback to savepoint %s failed: %s", sp, exc)
            return None
    try:
        return conn.execute(sql, params)
    except sqlite3.OperationalError as exc:
        msg = str(exc).lower()
        if "no such table" in msg or "no such column" in msg:
            return None
        _logger.warning("safe_execute_optional sqlite operational error: %s", exc)
        return None
    except Exception as exc:
        _logger.warning("safe_execute_optional unexpected error: %s", exc)
        return None


def _stable_lock_key(lock_name: str) -> int:
    """跨进程确定性 32 位锁键（替代随机加盐的内置 hash()）。"""
    return int(zlib.crc32(lock_name.encode("utf-8")) & 0x7FFFFFFF)


def acquire_distributed_lock(conn: Any, lock_name: str, ttl_seconds: int = 120) -> bool:
    """多 Worker 安全的分布式锁：PostgreSQL 走事务级 pg_try_advisory_xact_lock（自动释放不泄漏），SQLite 走原子租约表。"""
    if get_dialect(conn) == "postgresql":
        lock_key = _stable_lock_key(lock_name)
        row = conn.execute("SELECT pg_try_advisory_xact_lock(?) AS ok", (lock_key,)).fetchone()
        return bool(row and row["ok"])
    # SQLite 租约兜底（使用 system_kv 表）
    import time

    now_ts = int(time.time())
    exp_ts = now_ts + max(10, ttl_seconds)
    k = f"lock:{lock_name}"
    try:
        cur = conn.execute(
            "INSERT INTO system_kv (k, val, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(k) DO UPDATE SET val = excluded.val, updated_at = excluded.updated_at "
            "WHERE CAST(system_kv.val AS INTEGER) <= ?",
            (k, str(exp_ts), str(now_ts), now_ts),
        )
        return bool(getattr(cur, "rowcount", 0) == 1)
    except Exception as exc:
        _logger.warning("acquire_distributed_lock failed (fail-closed) for %s: %s", lock_name, exc)
        return False


@contextlib.contextmanager
def bootstrap_lock(conn: Any, lock_name: str = "platform_bootstrap") -> Iterator[None]:
    """多 Worker 启动期互斥锁：PG 使用阻塞式 pg_advisory_lock 确保首次建库/Seed 仅由单个 Worker 执行，其余 Worker 等待就绪。"""
    if get_dialect(conn) == "postgresql":
        lock_key = _stable_lock_key(lock_name)
        conn.execute("SELECT pg_advisory_lock(?)", (lock_key,))
        try:
            yield
        finally:
            try:
                conn.execute("SELECT pg_advisory_unlock(?)", (lock_key,))
            except Exception as exc:
                _logger.warning("bootstrap_lock unlock failed for %s: %s", lock_name, exc)
    else:
        yield
