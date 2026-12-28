"""APS 当前排程主表（active_aps_meta / active_aps_schedule）唯一写入仓储。

收口全站 12 个业务服务对 active_aps_meta 与 active_aps_schedule 的散落 DELETE/INSERT，
提供统一的失效清理、原子覆写与快照恢复入口。
"""

from __future__ import annotations

import logging
import sqlite3
from typing import Any, Iterable, Sequence

_LOG = logging.getLogger(__name__)


def invalidate_active_schedule(conn: sqlite3.Connection, *, reason: str = "") -> None:
    """原子清空当前持久化排程缓存，使下次读取基于最新约束与工单重排。"""
    conn.execute("DELETE FROM active_aps_meta")
    conn.execute("DELETE FROM active_aps_schedule")
    if reason:
        _LOG.debug("active_aps_schedule invalidated: %s", reason)


def replace_active_schedule(
    conn: sqlite3.Connection,
    meta_sql_cols: Sequence[str],
    meta_values: Sequence[Any],
    schedule_sql_cols: Sequence[str],
    schedule_rows: Iterable[Sequence[Any]],
) -> None:
    """原子替换 active_aps_meta 与 active_aps_schedule。"""
    invalidate_active_schedule(conn, reason="replace_active_schedule")
    meta_cols_str = ", ".join(meta_sql_cols)
    meta_ph = ", ".join("?" for _ in meta_sql_cols)
    conn.execute(
        f"INSERT INTO active_aps_meta ({meta_cols_str}) VALUES ({meta_ph})",
        tuple(meta_values),
    )
    sched_cols_str = ", ".join(schedule_sql_cols)
    sched_ph = ", ".join("?" for _ in schedule_sql_cols)
    sql = f"INSERT INTO active_aps_schedule ({sched_cols_str}) VALUES ({sched_ph})"
    for row in schedule_rows:
        conn.execute(sql, tuple(row))


def restore_active_schedule_rows(
    conn: sqlite3.Connection,
    meta_dicts: Sequence[dict[str, Any]],
    schedule_dicts: Sequence[dict[str, Any]],
) -> None:
    """从快照字典列表原子恢复 active_aps_meta 与 active_aps_schedule。"""
    invalidate_active_schedule(conn, reason="restore_snapshot")
    for r in meta_dicts:
        cols = list(r.keys())
        if not cols:
            continue
        conn.execute(
            f"INSERT INTO active_aps_meta ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})",
            [r[c] for c in cols],
        )
    for r in schedule_dicts:
        cols = list(r.keys())
        if not cols:
            continue
        conn.execute(
            f"INSERT INTO active_aps_schedule ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})",
            [r[c] for c in cols],
        )
