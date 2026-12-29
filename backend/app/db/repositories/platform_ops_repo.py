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
        INSERT INTO connector_outbox
        (outbox_id, connector_id, idempotency_key, payload_json, status, retry_count, max_retries, next_retry_at, last_http_code, last_error, created_at, delivered_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING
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


# ── 7. audit_logs (Wave 12) ──────────────────────────────────────────────────


def insert_audit_log_simple(
    conn: sqlite3.Connection,
    *,
    actor: str,
    action: str,
    target: str,
    detail: str,
    created_at: str,
) -> None:
    conn.execute(
        "INSERT INTO audit_logs (actor, action, target, detail, created_at) VALUES (?, ?, ?, ?, ?)",
        (str(actor), str(action), str(target), str(detail), str(created_at)),
    )


def insert_audit_log_imported(
    conn: sqlite3.Connection,
    *,
    logged_at: str,
    actor: str,
    action_type: str,
    target_obj: str,
    before_val: str,
    after_val: str,
    approval_status: str,
    notes: str,
) -> None:
    conn.execute(
        """
        INSERT INTO audit_logs
        (logged_at, actor, action_type, target_obj, before_val, after_val, approval_status, notes)
        VALUES (?,?,?,?,?,?,?,?)
        """,
        (
            str(logged_at), str(actor), str(action_type), str(target_obj),
            str(before_val), str(after_val), str(approval_status), str(notes),
        ),
    )


# ── 8. auto_plan_schedule & autonomy_policy (Wave 12) ────────────────────────


def seed_default_autonomy_policy(conn: sqlite3.Connection, *, updated_at: str) -> None:
    conn.execute(
        """
        INSERT INTO autonomy_policy
        (id, autonomy_mode, auto_clean_low_risk, max_demand_total_delta_pct, max_aps_ot_cost_increase, auto_adopt_clean_factors,
         auto_merge_delay_minutes, auto_merge_clock_mode, auto_merge_work_start, auto_merge_work_end, auto_merge_risk_ceiling,
         revert_window_hours, max_auto_merges_per_day, trust_window_days, trust_min_samples, trust_adoption_threshold, updated_at)
        VALUES (1, 'branch_confirm', 1, 12.0, 5000.0, 1, 120, 'work_hours_only', '08:30', '18:00', 'low_only', 48, 3, 14, 10, 0.90, ?)
        """,
        (str(updated_at),),
    )


def update_autonomy_policy_fields(
    conn: sqlite3.Connection,
    fields: Mapping[str, Any],
    *,
    updated_at: str,
) -> int:
    from backend.app.db.adapter import table_columns
    allowed = set(table_columns(conn, "autonomy_policy")) - {"id"}
    clean_cols = [str(k) for k in fields.keys()]
    invalid = [c for c in clean_cols if c not in allowed]
    if invalid:
        raise ValueError(f"autonomy_policy 非法更新列：{invalid}")
    if not clean_cols:
        return 0
    set_sql = ", ".join(f"{c} = ?" for c in clean_cols)
    vals = [fields[c] for c in clean_cols] + [str(updated_at)]
    cur = conn.execute(f"UPDATE autonomy_policy SET {set_sql}, updated_at = ? WHERE id = 1", tuple(vals))
    return int(cur.rowcount or 0)


def seed_default_auto_plan_schedule(
    conn: sqlite3.Connection,
    *,
    next_run_at: str,
    updated_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO auto_plan_schedule
        (id, is_enabled, cadence, run_weekday, run_time, run_times_json, run_weekdays_json, timezone,
         interval_hours, factory, notify_mode, notify_time, quiet_hours_start, quiet_hours_end,
         notify_channels_json, remind_before_auto_merge_minutes, escalate_after_minutes, escalate_target_role,
         last_run_at, next_run_at, last_run_id, updated_at)
        VALUES (1, 1, 'daily', 0, '06:30', '["06:30"]', '[1,2,3,4,5]', 'Asia/Shanghai',
                24, 'all', 'scheduled_window', '08:30', '22:00', '08:00',
                '["in_app"]', 30, 180, '管理层', '', ?, '', ?)
        """,
        (str(next_run_at), str(updated_at)),
    )


def enable_schedule_v15_1_upgrade(
    conn: sqlite3.Connection,
    *,
    next_run_at: str,
    updated_at: str,
) -> int:
    cur = conn.execute(
        "UPDATE auto_plan_schedule SET is_enabled = 1, cadence = CASE WHEN cadence = 'weekly' THEN 'daily' ELSE cadence END, "
        "next_run_at = CASE WHEN next_run_at = '' THEN ? ELSE next_run_at END, updated_at = ? WHERE id = 1",
        (str(next_run_at), str(updated_at)),
    )
    return int(cur.rowcount or 0)


def update_auto_plan_schedule_fields(
    conn: sqlite3.Connection,
    fields: Mapping[str, Any],
    *,
    updated_at: str,
) -> int:
    from backend.app.db.adapter import table_columns
    allowed = set(table_columns(conn, "auto_plan_schedule")) - {"id"}
    clean_cols = [str(k) for k in fields.keys()]
    invalid = [c for c in clean_cols if c not in allowed]
    if invalid:
        raise ValueError(f"auto_plan_schedule 非法更新列：{invalid}")
    if not clean_cols:
        return 0
    set_sql = ", ".join(f"{c} = ?" for c in clean_cols)
    vals = [fields[c] for c in clean_cols] + [str(updated_at)]
    cur = conn.execute(f"UPDATE auto_plan_schedule SET {set_sql}, updated_at = ? WHERE id = 1", tuple(vals))
    return int(cur.rowcount or 0)


def acquire_auto_plan_schedule_lock(
    conn: sqlite3.Connection,
    *,
    token: str,
    lease_until: str,
    now_str: str,
) -> int:
    cur = conn.execute(
        """
        UPDATE auto_plan_schedule
        SET lock_token = ?, locked_until = ?
        WHERE id = 1 AND is_enabled = 1 AND (locked_until = '' OR locked_until < ?)
        """,
        (str(token), str(lease_until), str(now_str)),
    )
    return int(cur.rowcount or 0)


def release_auto_plan_schedule_lock(conn: sqlite3.Connection, *, token: str) -> int:
    cur = conn.execute(
        "UPDATE auto_plan_schedule SET lock_token = '', locked_until = '' WHERE id = 1 AND lock_token = ?",
        (str(token),),
    )
    return int(cur.rowcount or 0)


# ── 9. external_connectors (Wave 12) ─────────────────────────────────────────


def insert_external_connector(
    conn: sqlite3.Connection,
    *,
    connector_id: str,
    name: str,
    system_type: str,
    direction: str,
    endpoint_url: str,
    auth_header_enc: str,
    target_table: str,
    schedule_cron: str,
    is_enabled: int,
    created_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO external_connectors
        (connector_id, name, system_type, direction, endpoint_url, auth_header_enc, target_table, schedule_cron, is_enabled, last_sync_at, last_status, created_at)
        VALUES (?,?,?,?,?,?,?,?,?,'','就绪',?)
        """,
        (
            str(connector_id), str(name), str(system_type), str(direction), str(endpoint_url),
            str(auth_header_enc), str(target_table), str(schedule_cron), int(is_enabled), str(created_at),
        ),
    )


def update_external_connector(
    conn: sqlite3.Connection,
    connector_id: str,
    *,
    name: str,
    system_type: str,
    direction: str,
    endpoint_url: str,
    target_table: str,
    schedule_cron: str,
    is_enabled: int,
    auth_header_enc: str | None = None,
) -> int:
    if auth_header_enc is not None:
        cur = conn.execute(
            """
            UPDATE external_connectors
            SET name=?, system_type=?, direction=?, endpoint_url=?, auth_header_enc=?, target_table=?, schedule_cron=?, is_enabled=?
            WHERE connector_id=?
            """,
            (
                str(name), str(system_type), str(direction), str(endpoint_url),
                str(auth_header_enc), str(target_table), str(schedule_cron), int(is_enabled), str(connector_id),
            ),
        )
    else:
        cur = conn.execute(
            """
            UPDATE external_connectors
            SET name=?, system_type=?, direction=?, endpoint_url=?, target_table=?, schedule_cron=?, is_enabled=?
            WHERE connector_id=?
            """,
            (
                str(name), str(system_type), str(direction), str(endpoint_url),
                str(target_table), str(schedule_cron), int(is_enabled), str(connector_id),
            ),
        )
    return int(cur.rowcount or 0)


def update_external_connector_sync_status(
    conn: sqlite3.Connection,
    connector_id: str,
    *,
    last_sync_at: str,
    last_status: str,
) -> int:
    cur = conn.execute(
        "UPDATE external_connectors SET last_sync_at=?, last_status=? WHERE connector_id=?",
        (str(last_sync_at), str(last_status), str(connector_id)),
    )
    return int(cur.rowcount or 0)


# ── 10. gov_change_requests (Wave 12) ────────────────────────────────────────


def archive_legacy_change_requests(conn: sqlite3.Connection) -> int:
    cur = conn.execute(
        """
        UPDATE gov_change_requests
        SET status='已归档',
            note=CASE WHEN COALESCE(note,'') LIKE '%历史记录%' THEN note ELSE COALESCE(note,'') || '（历史记录：无逐字段 Diff，仅留痕，不参与审批）' END
        WHERE status='待审批' AND (diff_json IS NULL OR TRIM(diff_json) IN ('', '[]'))
        """
    )
    return int(cur.rowcount or 0)


def insert_change_request_full(
    conn: sqlite3.Connection,
    *,
    cr_no: str,
    created_at: str,
    scenario: str,
    scope: str,
    kpi_preview_json: str,
    status: str,
    actor: str,
    note: str,
    kind: str,
    before_json: str,
    after_json: str,
    diff_json: str,
    payload_json: str,
) -> None:
    conn.execute(
        """
        INSERT INTO gov_change_requests
        (cr_no, created_at, scenario, scope, kpi_preview_json, status, actor, note,
         kind, before_json, after_json, diff_json, payload_json, decided_by, decided_at, snapshot_id)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,'','','')
        """,
        (
            str(cr_no), str(created_at), str(scenario), str(scope), str(kpi_preview_json),
            str(status), str(actor), str(note), str(kind),
            str(before_json), str(after_json), str(diff_json), str(payload_json),
        ),
    )


def insert_change_request_simple(
    conn: sqlite3.Connection,
    *,
    cr_no: str,
    created_at: str,
    scenario: str,
    scope: str,
    kpi_preview_json: str,
    status: str,
    actor: str,
    note: str,
) -> None:
    conn.execute(
        "INSERT INTO gov_change_requests (cr_no, created_at, scenario, scope, kpi_preview_json, status, actor, note) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (str(cr_no), str(created_at), str(scenario), str(scope), str(kpi_preview_json), str(status), str(actor), str(note)),
    )


def decide_change_request(
    conn: sqlite3.Connection,
    cr_no: str,
    *,
    status: str,
    decided_by: str,
    decided_at: str,
    snapshot_id: str | None = None,
) -> int:
    if snapshot_id is not None:
        cur = conn.execute(
            "UPDATE gov_change_requests SET status=?, decided_by=?, decided_at=?, snapshot_id=? WHERE cr_no=?",
            (str(status), str(decided_by), str(decided_at), str(snapshot_id), str(cr_no)),
        )
    else:
        cur = conn.execute(
            "UPDATE gov_change_requests SET status=?, decided_by=?, decided_at=? WHERE cr_no=?",
            (str(status), str(decided_by), str(decided_at), str(cr_no)),
        )
    return int(cur.rowcount or 0)


def rename_change_request_no(conn: sqlite3.Connection, old_cr_no: str, new_cr_no: str) -> int:
    cur = conn.execute(
        "UPDATE gov_change_requests SET cr_no = ? WHERE cr_no = ?",
        (str(new_cr_no), str(old_cr_no)),
    )
    return int(cur.rowcount or 0)


# ── 11. gov_quarantine (Wave 12) ─────────────────────────────────────────────


def delete_quarantine_by_sources(conn: sqlite3.Connection, sources: tuple[str, ...]) -> int:
    if not sources:
        return 0
    ph = ", ".join("?" for _ in sources)
    cur = conn.execute(f"DELETE FROM gov_quarantine WHERE source_system IN ({ph})", sources)
    return int(cur.rowcount or 0)


def resolve_quarantine_item(
    conn: sqlite3.Connection,
    item_id: str,
    *,
    status: str,
    resolved_at: str,
    resolved_by: str,
    fixed_json: str | None = None,
) -> int:
    if fixed_json is not None:
        cur = conn.execute(
            "UPDATE gov_quarantine SET status=?, resolved_at=?, fixed_json=?, resolved_by=? WHERE item_id=?",
            (str(status), str(resolved_at), str(fixed_json), str(resolved_by), str(item_id)),
        )
    else:
        cur = conn.execute(
            "UPDATE gov_quarantine SET status=?, resolved_at=?, resolved_by=? WHERE item_id=?",
            (str(status), str(resolved_at), str(resolved_by), str(item_id)),
        )
    return int(cur.rowcount or 0)


def upsert_quarantine_item(
    conn: sqlite3.Connection,
    *,
    item_id: str,
    detected_at: str,
    source_system: str,
    entity: str,
    issue: str,
    raw_value: str,
    expected_value: str,
    affected_rows: int,
    owner: str,
    note: str,
    has_ext: bool,
    raw_json: str = "",
    target_table: str = "",
    batch_ref: str = "",
) -> str:
    exists = conn.execute("SELECT 1 FROM gov_quarantine WHERE item_id = ?", (str(item_id),)).fetchone()
    if exists:
        if has_ext:
            conn.execute(
                """
                UPDATE gov_quarantine
                SET detected_at = ?, source_system = ?, entity = ?, issue = ?, raw_value = ?,
                    expected_value = ?, affected_rows = ?, owner = ?, note = ?, raw_json = ?,
                    target_table = ?, batch_ref = ?, status = '待处置', resolved_at = '', fixed_json = ''
                WHERE item_id = ?
                """,
                (
                    str(detected_at), str(source_system), str(entity), str(issue), str(raw_value)[:4000],
                    str(expected_value)[:300], int(affected_rows), str(owner), str(note)[:500],
                    str(raw_json)[:8000], str(target_table), str(batch_ref), str(item_id),
                ),
            )
        else:
            conn.execute(
                """
                UPDATE gov_quarantine
                SET detected_at = ?, source_system = ?, entity = ?, issue = ?, raw_value = ?,
                    expected_value = ?, affected_rows = ?, owner = ?, note = ?
                WHERE item_id = ?
                """,
                (
                    str(detected_at), str(source_system), str(entity), str(issue), str(raw_value)[:500],
                    str(expected_value)[:300], int(affected_rows), str(owner), str(note)[:500], str(item_id),
                ),
            )
        return "updated"
    if has_ext:
        conn.execute(
            """
            INSERT INTO gov_quarantine
            (item_id, detected_at, source_system, entity, issue, raw_value, expected_value,
             affected_rows, status, owner, note, resolved_at, raw_json, target_table, batch_ref)
            VALUES (?,?,?,?,?,?,?,?, '待处置', ?, ?, '', ?, ?, ?)
            """,
            (
                str(item_id), str(detected_at), str(source_system), str(entity), str(issue),
                str(raw_value)[:4000], str(expected_value)[:300], int(affected_rows), str(owner),
                str(note)[:500], str(raw_json)[:8000], str(target_table), str(batch_ref),
            ),
        )
    else:
        conn.execute(
            """
            INSERT INTO gov_quarantine
            (item_id, detected_at, source_system, entity, issue, raw_value, expected_value,
             affected_rows, status, owner, note, resolved_at)
            VALUES (?,?,?,?,?,?,?,?, '待处置', ?, ?, '')
            """,
            (
                str(item_id), str(detected_at), str(source_system), str(entity), str(issue),
                str(raw_value)[:500], str(expected_value)[:300], int(affected_rows), str(owner), str(note)[:500],
            ),
        )
    return "inserted"


# ── 12. review_todos (Wave 12) ───────────────────────────────────────────────


def insert_review_todo(
    conn: sqlite3.Connection,
    row_values: tuple[Any, ...],
) -> None:
    conn.execute(
        "INSERT INTO review_todos VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        row_values,
    )


def update_review_todo_status(
    conn: sqlite3.Connection,
    todo_id: str,
    *,
    status: str,
    handler: str,
    handled_at: str,
    conclusion: str,
) -> int:
    cur = conn.execute(
        "UPDATE review_todos SET status = ?, handler = ?, handled_at = ?, conclusion = ? WHERE todo_id = ?",
        (str(status), str(handler), str(handled_at), str(conclusion), str(todo_id)),
    )
    return int(cur.rowcount or 0)


# ── 13. trace_spans (Wave 12) ────────────────────────────────────────────────


def insert_trace_span(
    conn: sqlite3.Connection,
    *,
    span_id: str,
    trace_id: str,
    parent_span_id: str,
    span_kind: str,
    name: str,
    status: str,
    started_at: str,
    elapsed_ms: int,
    attributes_json: str,
) -> None:
    conn.execute(
        """
        INSERT INTO trace_spans
        (span_id, trace_id, parent_span_id, span_kind, name, status, started_at, elapsed_ms, attributes_json)
        VALUES (?,?,?,?,?,?,?,?,?)
        """,
        (
            str(span_id), str(trace_id), str(parent_span_id), str(span_kind),
            str(name), str(status), str(started_at), int(elapsed_ms), str(attributes_json),
        ),
    )


def delete_demo_trace_spans(conn: sqlite3.Connection) -> int:
    cur = conn.execute("DELETE FROM trace_spans WHERE span_id LIKE 'SPN-DEMO-%'")
    return int(cur.rowcount or 0)
