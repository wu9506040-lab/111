"""跨进程写版本号自动失效只读缓存：通过数据库 system_kv 同步写版本，多 Worker 部署零脏读，事务/沙箱自动旁路。"""

from __future__ import annotations

import copy
import logging
import threading
import time
from typing import Any, Callable, TypeVar

T = TypeVar("T")
_LOG = logging.getLogger(__name__)

_LOCK = threading.RLock()
_LOCAL_WRITE_VERSION = 1
_STORE: dict[tuple[Any, ...], tuple[float, Any]] = {}
_MAX_ENTRIES = 128


def _read_db_write_version(conn: Any) -> int:
    from backend.app.db.adapter import safe_execute_optional

    cur = safe_execute_optional(conn, "SELECT val FROM system_kv WHERE k = 'db_write_version'")
    if cur is not None:
        try:
            row = cur.fetchone()
            if row and row["val"] is not None:
                return int(row["val"])
        except Exception as exc:
            _LOG.warning("cache write_version read failed: %s", exc)
    return _LOCAL_WRITE_VERSION


def get_write_version(conn: Any | None = None) -> int:
    if conn is not None:
        return max(_LOCAL_WRITE_VERSION, _read_db_write_version(conn))
    with _LOCK:
        return _LOCAL_WRITE_VERSION


def bump_write_version(conn: Any | None = None) -> int:
    global _LOCAL_WRITE_VERSION
    with _LOCK:
        _LOCAL_WRITE_VERSION += 1
        _STORE.clear()
        new_ver = _LOCAL_WRITE_VERSION
    if conn is not None:
        try:
            cur_db = _read_db_write_version(conn)
            next_v = max(new_ver, cur_db + 1)
            conn.execute(
                """
                INSERT INTO system_kv (k, val, updated_at)
                VALUES ('db_write_version', ?, ?)
                ON CONFLICT(k) DO UPDATE SET val = excluded.val, updated_at = excluded.updated_at
                """,
                (str(next_v), str(int(time.time()))),
            )
            conn.commit()
            with _LOCK:
                _LOCAL_WRITE_VERSION = next_v
            return next_v
        except Exception as exc:
            _LOG.warning("cache write_version read failed: %s", exc)
    return new_ver


def cached_read(
    conn: Any,
    namespace: str,
    key_parts: tuple[Any, ...],
    loader: Callable[[], T],
    *,
    ttl_sec: float = 90.0,
) -> T:
    """按 (跨进程 db_write_version, namespace, key_parts) 缓存只读视图；事务/沙箱内自动旁路。"""
    if getattr(conn, "in_transaction", False) or getattr(conn, "total_changes", 0) > 0:
        return loader()

    ver = max(_LOCAL_WRITE_VERSION, _read_db_write_version(conn))
    now = time.monotonic()
    with _LOCK:
        cache_key = (ver, namespace, key_parts)
        hit = _STORE.get(cache_key)
        if hit is not None and hit[0] > now:
            return copy.deepcopy(hit[1])

    val = loader()
    with _LOCK:
        if len(_STORE) >= _MAX_ENTRIES:
            _STORE.clear()
        _STORE[(ver, namespace, key_parts)] = (now + ttl_sec, copy.deepcopy(val))
    return val
