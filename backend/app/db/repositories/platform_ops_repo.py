"""平台运维与编排三表（aps_orchestration_operators / operation_snapshots / connector_outbox）唯一写入仓储。

Wave 8 限界上下文收口：
消除全部业务服务对 APS 编排算子配置、操作快照与回滚台账、外部连接器发件箱（Outbox）三表的散落直写，
提供带语义状态流转与锁保护的统一仓储入口。
"""

from __future__ import annotations

import sqlite3
from typing import Any, Mapping


# ── 1. aps_orchestration_operators ───────────────────────────────────────────


def insert_operator_if_absent(
    conn: sqlite3.Connection,
    *,
    op_id: str,
    name: str,
    stage: str,
    description: str,
    is_enabled: int,
    is_locked: int,
    seq_order: int,
    params_json: str,
    kb_binding: str,
    updated_at: str,
) -> bool:
    if conn.execute("SELECT 1 FROM aps_orchestration_operators WHERE op_id = ?", (str(op_id),)).fetchone():
        return False
    conn.execute(
        """
        INSERT INTO aps_orchestration_operators
        (op_id, name, stage, description, is_enabled, is_locked, seq_order, params_json, kb_binding, updated_at)
        VALUES (?,?,?,?,?,?,?,?,?,?)
        """,
        (
            str(op_id),
            str(name),
            str(stage),
            str(description),
            int(is_enabled),
            int(is_locked),
            int(seq_order),
            str(params_json),
            str(kb_binding),
            str(updated_at),
        ),
    )
    return True


def update_operator(
    conn: sqlite3.Connection,
    op_id: str,
    *,
    is_enabled: int | None = None,
    seq_order: int | None = None,
    params_json: str | None = None,
    updated_at: str | None = None,
    only_unlocked: bool = False,
) -> None:
    sets: list[str] = []
    vals: list[Any] = []
    if is_enabled is not None:
        sets.append("is_enabled = ?")
        vals.append(int(is_enabled))
    if seq_order is not None:
        sets.append("seq_order = ?")
        vals.append(int(seq_order))
    if params_json is not None:
        sets.append("params_json = ?")
        vals.append(str(params_json))
    if updated_at is not None:
        sets.append("updated_at = ?")
        vals.append(str(updated_at))
    if not sets:
        return
    where = "op_id = ? AND is_locked = 0" if only_unlocked else "op_id = ?"
    vals.append(str(op_id))
    conn.execute(f"UPDATE aps_orchestration_operators SET {', '.join(sets)} WHERE {where}", tuple(vals))


# ── 2. operation_snapshots ───────────────────────────────────────────────────


def insert_operation_snapshot(
    conn: sqlite3.Connection,
    *,
    snapshot_id: str,
    domain: str,
    action_label: str,
    target_ref: str,
    payload_json: str,
    actor: str,
    created_at: str,
    status: str = "可回滚",
    rolled_back_at: str = "",
    version_name: str | None = None,
    module_type: str | None = None,
    note: str | None = None,
) -> None:
    if version_name is not None or module_type is not None or note is not None:
        conn.execute(
            """
            INSERT INTO operation_snapshots
            (snapshot_id, domain, action_label, target_ref, payload_json, status, actor, version_name, module_type, note, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                str(snapshot_id),
                str(domain),
                str(action_label),
                str(target_ref),
                str(payload_json),
                str(status),
                str(actor),
                str(version_name or ""),
                str(module_type or ""),
                str(note or ""),
                str(created_at),
            ),
        )
    else:
        conn.execute(
            """
            INSERT INTO operation_snapshots
            (snapshot_id, domain, action_label, target_ref, payload_json, status, actor, created_at, rolled_back_at)
            VALUES (?,?,?,?,?,?,?,?,?)
            """,
            (
                str(snapshot_id),
                str(domain),
                str(action_label),
                str(target_ref),
                str(payload_json),
                str(status),
                str(actor),
                str(created_at),
                str(rolled_back_at),
            ),
        )


def mark_snapshot_rolled_back(
    conn: sqlite3.Connection,
    snapshot_id: str,
    rolled_back_at: str,
) -> None:
    conn.execute(
        "UPDATE operation_snapshots SET status = '已回滚', rolled_back_at = ? WHERE snapshot_id = ?",
        (str(rolled_back_at), str(snapshot_id)),
    )


def normalize_invalid_snapshot_actors(conn: sqlite3.Connection) -> None:
    conn.execute(
        "UPDATE operation_snapshots SET actor = '系统' WHERE LOWER(COALESCE(actor, '')) IN ('undefined', 'null', 'none', '')"
    )


# ── 3. connector_outbox ──────────────────────────────────────────────────────


def insert_outbox_pending(
    conn: sqlite3.Connection,
    *,
    outbox_id: str,
    connector_id: str,
    idempotency_key: str,
    payload_json: str,
    max_retries: int,
    created_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO connector_outbox
        (outbox_id, connector_id, idempotency_key, payload_json, status, retry_count, max_retries, next_retry_at, last_http_code, last_error, created_at, delivered_at)
        VALUES (?,?,?,?,'pending',0,?,?,0,'',?,'')
        """,
        (str(outbox_id), str(connector_id), str(idempotency_key), str(payload_json), int(max_retries), str(created_at), str(created_at)),
    )


def insert_outbox_if_absent(
    conn: sqlite3.Connection,
    *,
    outbox_id: str,
    connector_id: str,
    idempotency_key: str,
    payload_json: str,
    status: str,
    retry_count: int,
    max_retries: int,
    next_retry_at: str,
    last_http_code: int,
    last_error: str,
    created_at: str,
    delivered_at: str,
) -> None:
    conn.execute(
        """
        INSERT OR IGNORE INTO connector_outbox
        (outbox_id, connector_id, idempotency_key, payload_json, status, retry_count, max_retries, next_retry_at, last_http_code, last_error, created_at, delivered_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            str(outbox_id),
            str(connector_id),
            str(idempotency_key),
            str(payload_json),
            str(status),
            int(retry_count),
            int(max_retries),
            str(next_retry_at),
            int(last_http_code),
            str(last_error),
            str(created_at),
            str(delivered_at),
        ),
    )


def mark_outbox_delivered(
    conn: sqlite3.Connection,
    outbox_id: str,
    *,
    http_code: int,
    delivered_at: str,
    retry_count: int | None = None,
) -> None:
    if retry_count is not None:
        conn.execute(
            """
            UPDATE connector_outbox
            SET status = 'delivered',
                retry_count = ?,
                last_http_code = ?,
                last_error = '',
                delivered_at = ?
            WHERE outbox_id = ?
            """,
            (int(retry_count), int(http_code), str(delivered_at), str(outbox_id)),
        )
    else:
        conn.execute(
            "UPDATE connector_outbox SET status = 'delivered', last_http_code = ?, last_error = '', delivered_at = ? WHERE outbox_id = ?",
            (int(http_code), str(delivered_at), str(outbox_id)),
        )


def mark_outbox_dead_letter(
    conn: sqlite3.Connection,
    outbox_id: str,
    *,
    retry_count: int,
    http_code: int,
    last_error: str,
) -> None:
    conn.execute(
        "UPDATE connector_outbox SET status = 'dead_letter', retry_count = ?, last_http_code = ?, last_error = ? WHERE outbox_id = ?",
        (int(retry_count), int(http_code), str(last_error), str(outbox_id)),
    )


def mark_outbox_retry_pending(
    conn: sqlite3.Connection,
    outbox_id: str,
    *,
    retry_count: int,
    next_retry_at: str,
    http_code: int,
    last_error: str,
) -> None:
    conn.execute(
        "UPDATE connector_outbox SET status = 'pending', retry_count = ?, next_retry_at = ?, last_http_code = ?, last_error = ? WHERE outbox_id = ?",
        (int(retry_count), str(next_retry_at), int(http_code), str(last_error), str(outbox_id)),
    )


def replay_outbox_pending(conn: sqlite3.Connection, outbox_id: str) -> None:
    conn.execute(
        "UPDATE connector_outbox SET status = 'pending', retry_count = 0, next_retry_at = '', last_error = '' WHERE outbox_id = ?",
        (str(outbox_id),),
    )


# ── 4. pipeline_batches & pipeline_steps (Wave 11) ───────────────────────────


def insert_pipeline_batch(
    conn: sqlite3.Connection,
    *,
    batch_id: str,
    batch_type: str,
    started_at: str,
    ended_at: str,
    duration: str,
    status: str,
    input_desc: str,
    output_desc: str,
    anomaly_cnt: int,
    notes: str,
) -> None:
    conn.execute(
        """
        INSERT INTO pipeline_batches
        (batch_id, batch_type, started_at, ended_at, duration, status, input_desc, output_desc, anomaly_cnt, notes)
        VALUES (?,?,?,?,?,?,?,?,?,?)
        """,
        (
            str(batch_id), str(batch_type), str(started_at), str(ended_at), str(duration),
            str(status), str(input_desc), str(output_desc), int(anomaly_cnt), str(notes),
        ),
    )


def insert_pipeline_step(
    conn: sqlite3.Connection,
    *,
    batch_id: str,
    step_no: int,
    step_name: str,
    status: str,
    duration_ms: int,
    input_rows: int,
    output_rows: int,
    anomaly_msg: str,
    notes: str,
) -> None:
    conn.execute(
        """
        INSERT INTO pipeline_steps
        (batch_id, step_no, step_name, status, duration_ms, input_rows, output_rows, anomaly_msg, notes)
        VALUES (?,?,?,?,?,?,?,?,?)
        """,
        (
            str(batch_id), int(step_no), str(step_name), str(status), int(duration_ms),
            int(input_rows), int(output_rows), str(anomaly_msg), str(notes),
        ),
    )


# ── 5. plan_branches (Wave 11) ───────────────────────────────────────────────


def insert_plan_branch(conn: sqlite3.Connection, row: Mapping[str, Any]) -> None:
    cols = (
        "branch_id", "parent_branch_id", "base_version_id", "kind", "source", "status",
        "risk_level", "owner_role", "title", "trigger_reason", "payload_json", "options_json",
        "chosen_option", "impact_json", "diff_summary_json", "snapshot_id", "merged_version_id",
        "auto_merge_paused", "notify_at", "notified_at", "pre_merge_reminded_at", "auto_merge_at",
        "escalate_at", "escalated_at", "actor", "trace_id", "created_at", "merged_at",
    )
    ph = ", ".join("?" for _ in cols)
    conn.execute(
        f"INSERT INTO plan_branches ({', '.join(cols)}) VALUES ({ph})",
        tuple(row[c] for c in cols),
    )


def update_plan_branch_fields(
    conn: sqlite3.Connection,
    branch_id: str,
    fields: Mapping[str, Any],
) -> int:
    allowed = {
        "status", "chosen_option", "snapshot_id", "merged_version_id", "merged_at",
        "auto_merge_paused", "notify_at", "notified_at", "pre_merge_reminded_at",
        "auto_merge_at", "escalate_at", "escalated_at",
    }
    cols = [c for c in fields.keys() if c in allowed]
    invalid = [c for c in fields.keys() if c not in allowed]
    if invalid:
        raise ValueError(f"plan_branches 非法更新列：{invalid}")
    if not cols:
        return 0
    set_sql = ", ".join(f"{c} = ?" for c in cols)
    cur = conn.execute(
        f"UPDATE plan_branches SET {set_sql} WHERE branch_id = ?",
        tuple(fields[c] for c in cols) + (str(branch_id),),
    )
    return int(cur.rowcount or 0)


# ── 6. plan_versions (Wave 11) ───────────────────────────────────────────────


def insert_plan_version(
    conn: sqlite3.Connection,
    *,
    version_id: str,
    domain: str,
    version_tag: str,
    status: str,
    is_active: int,
    created_by: str,
    created_at: str,
    notes: str,
    kpi_summary_json: str,
    snapshot_payload_json: str,
    ignore_conflict: bool = False,
) -> None:
    verb = "INSERT OR IGNORE INTO" if ignore_conflict else "INSERT INTO"
    conn.execute(
        f"""
        {verb} plan_versions
            (version_id, domain, version_tag, status, is_active, created_by, created_at, notes, kpi_summary_json, snapshot_payload_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            str(version_id), str(domain), str(version_tag), str(status), int(is_active),
            str(created_by), str(created_at), str(notes), str(kpi_summary_json), str(snapshot_payload_json),
        ),
    )


def deactivate_plan_versions_for_domain(conn: sqlite3.Connection, domain: str) -> int:
    cur = conn.execute("UPDATE plan_versions SET is_active = 0 WHERE domain = ?", (str(domain),))
    return int(cur.rowcount or 0)


def set_plan_version_active(conn: sqlite3.Connection, version_id: str, is_active: int) -> int:
    cur = conn.execute(
        "UPDATE plan_versions SET is_active = ? WHERE version_id = ?",
        (int(is_active), str(version_id)),
    )
    return int(cur.rowcount or 0)
