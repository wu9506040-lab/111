"""L2 core 通用轻量工具原语：统一 safe_json 与 load_policy_dict，消除多服务重复定义。"""

from __future__ import annotations

import json
import sqlite3
from typing import Any
import logging
_LOG = logging.getLogger(__name__)


def safe_json(raw: Any, default: Any) -> Any:
    """安全反序列化 JSON 字符串/对象；空值或解析失败时返回 default。"""
    if isinstance(raw, (dict, list)):
        return raw
    if not raw:
        return default
    try:
        return json.loads(str(raw))
    except Exception as _exc:
        _LOG.debug("fallback after error in core/utils.py:18: %s", _exc)
        return default


def load_policy_dict(conn: sqlite3.Connection) -> dict[str, Any]:
    """统一读取 planning_policies 策略字典（只读安全、自动复用版本感知缓存）。"""
    from backend.app.db.cache import cached_fast

    def _load() -> dict[str, Any]:
        try:
            row = conn.execute("SELECT policy_json FROM planning_policies WHERE id = 1").fetchone()
            if row and row["policy_json"]:
                parsed = json.loads(str(row["policy_json"]))
                if isinstance(parsed, dict):
                    return parsed
        except Exception as _exc:
            _LOG.debug("ignored non-fatal error in core/utils.py:33: %s", _exc)
        return {}

    return dict(cached_fast(conn, "raw_policy_dict", (), _load))
