"""APS 当前排程主表（active_aps_meta / active_aps_schedule）、排产约束（aps_constraints）与缺货分货配额（shortage_allocations）唯一写入仓储。

收口业务服务对 active_aps_meta / active_aps_schedule / aps_constraints / shortage_allocations 的散落写入，
提供统一的失效清理、原子覆写、约束同步与渠道配额维护入口。
"""

from __future__ import annotations

import logging
import sqlite3
from typing import Any, Iterable, Sequence

_LOG = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# active_aps_meta & active_aps_schedule
# ---------------------------------------------------------------------------


def invalidate_active_schedule(conn: sqlite3.Connection, *, reason: str = "") -> None:
    """原子清空当前持久化排程缓存，使下次读取基于最新约束与工单重排。"""
    conn.execute("DELETE FROM active_aps_meta")
    conn.execute("DELETE FROM active_aps_schedule")
    if reason:
        _LOG.debug("active_aps_schedule invalidated: %s", reason)


def invalidate_active_schedule_lines(
    conn: sqlite3.Connection,
    line_codes: Sequence[str],
    *,
    reason: str = "",
) -> int:
    """仅失效受影响产线的持久化排程行，保留其他产线已冻结/已排程工单（避免全表清空）。"""
    codes = [str(c or "").strip().upper() for c in (line_codes or []) if str(c or "").strip()]
    if not codes:
        invalidate_active_schedule(conn, reason=reason or "empty_line_codes")
        return 0
    ph = ", ".join("?" for _ in codes)
    cur = conn.execute(f"DELETE FROM active_aps_schedule WHERE UPPER(line_code) IN ({ph})", tuple(codes))
    if reason:
        _LOG.debug("active_aps_schedule local invalidated lines=%s reason=%s", codes, reason)
    return int(cur.rowcount or 0)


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


# ---------------------------------------------------------------------------
# aps_constraints
# ---------------------------------------------------------------------------


def upsert_constraint_from_doc(
    conn: sqlite3.Connection,
    item_name: str,
    *,
    value_num: float | None,
    is_enabled: bool | None,
    description: str,
    impact_note: str,
) -> str:
    """文档规则自动落库：存在则按 COALESCE 保底更新，不存在则新增为「文档提取」约束。"""
    exists = conn.execute(
        "SELECT 1 FROM aps_constraints WHERE item_name = ?",
        (str(item_name),),
    ).fetchone()
    if exists:
        conn.execute(
            "UPDATE aps_constraints SET value_num = COALESCE(?, value_num), is_enabled = COALESCE(?, is_enabled), impact_note = ? WHERE item_name = ?",
            (
                value_num,
                (1 if is_enabled else 0) if is_enabled is not None else None,
                str(impact_note),
                str(item_name),
            ),
        )
        return "updated"
    conn.execute(
        """
        INSERT INTO aps_constraints
        (item_name, item_type, value_num, unit, description, is_editable, is_enabled, impact_note)
        VALUES (?, '文档提取', ?, '', ?, 1, ?, ?)
        """,
        (
            str(item_name),
            float(value_num or 0.0),
            str(description),
            1 if (is_enabled is None or is_enabled) else 0,
            str(impact_note),
        ),
    )
    return "inserted"


def upsert_constraint_mirror(
    conn: sqlite3.Connection,
    item_name: str,
    *,
    item_type: str,
    value_num: float,
    unit: str,
    description: str,
    impact_note: str,
) -> str:
    """统一规划策略镜像同步到 aps_constraints。"""
    exists = conn.execute(
        "SELECT 1 FROM aps_constraints WHERE item_name = ?",
        (str(item_name),),
    ).fetchone()
    if exists:
        conn.execute(
            "UPDATE aps_constraints SET value_num = ?, unit = ?, item_type = ?, description = ?, impact_note = ? WHERE item_name = ?",
            (float(value_num), str(unit), str(item_type), str(description), str(impact_note), str(item_name)),
        )
        return "updated"
    conn.execute(
        "INSERT INTO aps_constraints (item_name, item_type, value_num, unit, description, is_editable, is_enabled, impact_note) VALUES (?,?,?,?,?,1,1,?)",
        (str(item_name), str(item_type), float(value_num), str(unit), str(description), str(impact_note)),
    )
    return "inserted"


# ---------------------------------------------------------------------------
# shortage_allocations
# ---------------------------------------------------------------------------


def upsert_shortage_allocation(
    conn: sqlite3.Connection,
    *,
    sku_id: str,
    channel_name: str,
    priority_rank: int,
    share_pct: float,
    updated_at: str,
) -> None:
    conn.execute(
        "INSERT INTO shortage_allocations (sku_id, channel_name, priority_rank, share_pct, updated_at) "
        "VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(sku_id, channel_name) DO UPDATE SET "
        "priority_rank=excluded.priority_rank, share_pct=excluded.share_pct, updated_at=excluded.updated_at",
        (str(sku_id), str(channel_name), int(priority_rank), float(share_pct), str(updated_at)),
    )


def replace_shortage_allocations_for_sku(
    conn: sqlite3.Connection,
    sku_id: str,
    rows: Sequence[tuple[str, int, float]],
    *,
    updated_at: str,
) -> int:
    """原子替换单个 SKU（或 '*' 兜底）的缺货渠道优先分货配额。"""
    sid = str(sku_id)
    conn.execute("DELETE FROM shortage_allocations WHERE sku_id = ?", (sid,))
    count = 0
    for channel_name, priority_rank, share_pct in rows:
        conn.execute(
            "INSERT INTO shortage_allocations (sku_id, channel_name, priority_rank, share_pct, updated_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (sid, str(channel_name), int(priority_rank), float(share_pct), str(updated_at)),
        )
        count += 1
    return count


def anchor_frozen_schedule_locks(
    conn: sqlite3.Connection,
    items: Sequence[dict[str, Any]],
) -> int:
    """失效 active_aps_meta 以触发重排，但仅锚定已冻结已排产工单的原始槽位供 _load_frozen_locks 锁定原位。"""
    import json

    invalidate_active_schedule(conn, reason="anchor_frozen_locks")
    seen: set[str] = set()
    inserted = 0
    sql = (
        "INSERT INTO active_aps_schedule "
        "(mo_id, sku_id, sku_name, category, line_code, line_name, factory_code, "
        "plan_qty, plan_hours, setup_hours, setup_type, start_date, end_date, due_date, "
        "status, on_time, is_frozen, rerouted_from, atp_unlocked, material_eta_date, item_json) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(mo_id) DO UPDATE SET "
        "line_code=excluded.line_code, start_date=excluded.start_date, end_date=excluded.end_date, "
        "status=excluded.status, is_frozen=excluded.is_frozen, item_json=excluded.item_json"
    )
    for it in items or ():
        if not bool(it.get("is_frozen")) or str(it.get("status") or "") != "已排产":
            continue
        if it.get("start_day") is None or it.get("end_day") is None:
            continue
        mid = str(it.get("mo_id") or "").strip()
        if not mid or mid in seen:
            continue
        seen.add(mid)
        conn.execute(
            sql,
            (
                mid,
                str(it.get("sku_id") or ""),
                str(it.get("sku_name") or ""),
                str(it.get("category") or ""),
                str(it.get("line_code") or ""),
                str(it.get("line_name") or ""),
                str(it.get("factory_code") or ""),
                float(it.get("plan_qty") or 0.0),
                float(it.get("plan_hours") or 0.0),
                float(it.get("setup_hours") or 0.0),
                str(it.get("setup_type") or ""),
                str(it.get("start_date") or ""),
                str(it.get("end_date") or ""),
                str(it.get("due_date") or ""),
                "已排产",
                1 if it.get("on_time") else 0,
                1,
                str(it.get("rerouted_from") or ""),
                1 if it.get("atp_unlocked") else 0,
                str(it.get("material_eta_date") or ""),
                json.dumps(it, ensure_ascii=False),
            ),
        )
        inserted += 1
    return inserted
