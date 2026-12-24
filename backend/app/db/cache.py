"""跨进程写版本号自动失效只读缓存：默认零依赖进程内 LRU 内存缓存；配置 REDIS_URL 时无缝切换 Redis 集群缓存，事务/沙箱自动旁路。"""

from __future__ import annotations

from collections import OrderedDict
import copy
import json
import logging
import os
import threading
import time
from typing import Any, Callable, TypeVar

T = TypeVar("T")
_LOG = logging.getLogger(__name__)

_LOCK = threading.RLock()
_LOCAL_WRITE_VERSION = 1
_STORE: OrderedDict[tuple[Any, ...], tuple[float, Any]] = OrderedDict()
_MAX_ENTRIES = 256
_STATS = {"hits": 0, "misses": 0, "bypasses": 0, "backend": "memory"}
_REDIS_CLIENT: Any = None
_REDIS_INIT_DONE = False


def _get_redis_client() -> Any:
    global _REDIS_CLIENT, _REDIS_INIT_DONE
    if _REDIS_INIT_DONE:
        return _REDIS_CLIENT
    _REDIS_INIT_DONE = True
    url = os.getenv("REDIS_URL", "").strip()
    if not url:
        return None
    try:
        import redis  # type: ignore[import-not-found]
        client = redis.from_url(url, decode_responses=True, socket_connect_timeout=1.5, socket_timeout=1.5)
        client.ping()
        _REDIS_CLIENT = client
        _STATS["backend"] = "redis"
        _LOG.info("Read cache backend switched to Redis (%s)", url.split("@")[-1])
    except Exception as exc:
        _LOG.warning("Redis unavailable (%s); falling back to in-process LRU memory cache", exc)
        _REDIS_CLIENT = None
        _STATS["backend"] = "memory"
    return _REDIS_CLIENT


def get_cache_stats() -> dict[str, Any]:
    with _LOCK:
        return {
            "backend": _STATS["backend"],
            "entries": len(_STORE),
            "max_entries": _MAX_ENTRIES,
            "write_version": _LOCAL_WRITE_VERSION,
            "hits": _STATS["hits"],
            "misses": _STATS["misses"],
            "bypasses": _STATS["bypasses"],
        }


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


def bump_write_version(conn: Any) -> int:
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
    ttl_sec: float = 300.0,
) -> T:
    """按 (跨进程 db_write_version, namespace, key_parts) 缓存只读视图；事务/沙箱内自动旁路。"""
    if getattr(conn, "in_transaction", False) or getattr(conn, "total_changes", 0) > 0:
        with _LOCK:
            _STATS["bypasses"] += 1
        return loader()

    ver = max(_LOCAL_WRITE_VERSION, _read_db_write_version(conn))
    cache_key = (ver, namespace, key_parts)

    # Optional Redis path when REDIS_URL is configured
    rclient = _get_redis_client()
    if rclient is not None:
        rkey = f"smfg:v{ver}:{namespace}:{json.dumps(key_parts, ensure_ascii=False, default=str)}"
        try:
            raw = rclient.get(rkey)
            if raw is not None:
                with _LOCK:
                    _STATS["hits"] += 1
                return json.loads(raw)
        except Exception as exc:
            _LOG.warning("Redis read failed, falling back to loader: %s", exc)
        with _LOCK:
            _STATS["misses"] += 1
        val = loader()
        try:
            rclient.setex(rkey, int(max(1, ttl_sec)), json.dumps(val, ensure_ascii=False, default=str))
        except Exception as exc:
            _LOG.warning("Redis write failed: %s", exc)
        return val

    now = time.monotonic()
    with _LOCK:
        hit = _STORE.get(cache_key)
        if hit is not None and hit[0] > now:
            _STORE.move_to_end(cache_key)
            _STATS["hits"] += 1
            return copy.deepcopy(hit[1])
        if hit is not None:
            _STORE.pop(cache_key, None)
        _STATS["misses"] += 1

    val = loader()
    with _LOCK:
        _STORE[cache_key] = (now + ttl_sec, copy.deepcopy(val))
        _STORE.move_to_end(cache_key)
        while len(_STORE) > _MAX_ENTRIES:
            _STORE.popitem(last=False)
    return val
