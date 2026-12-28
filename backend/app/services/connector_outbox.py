"""外部连接器 Outbox 发件箱存储原语（低耦合底座模块，消除 connectors <-> sop 互引）。"""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from backend.app.db.connection import now_iso
from backend.app.db.repositories import platform_ops_repo

DEFAULT_CONNECTORS: list[dict[str, Any]] = [
    {
        "connector_id": "CONN-MES-PUSH",
        "name": "MES 车间派工单自动回推",
        "system_type": "MES Webhook",
        "direction": "push",
        "endpoint_url": "https://mes.internal.example/api/dispatch/sync",
        "target_table": "active_aps_schedule",
        "schedule_cron": "on_approve",
        "is_enabled": 1,
    },
    {
        "connector_id": "CONN-ERP-PO",
        "name": "金蝶/用友 ERP 紧急请购单回推",
        "system_type": "ERP Webhook",
        "direction": "push",
        "endpoint_url": "https://erp.internal.example/api/po/requisitions",
        "target_table": "procurement_requisitions",
        "schedule_cron": "manual",
        "is_enabled": 1,
    },
]


def ensure_connectors_seeded(conn: sqlite3.Connection) -> None:
    ts = now_iso()
    for c in DEFAULT_CONNECTORS:
        if not conn.execute("SELECT 1 FROM external_connectors WHERE connector_id = ?", (c["connector_id"],)).fetchone():
            platform_ops_repo.insert_external_connector(
                conn,
                connector_id=c["connector_id"], name=c["name"], system_type=c["system_type"],
                direction=c["direction"], endpoint_url=c["endpoint_url"], auth_header_enc="",
                target_table=c["target_table"], schedule_cron=c["schedule_cron"],
                is_enabled=c["is_enabled"], created_at=ts,
            )


def enqueue_outbox(
    conn: Any,
    *,
    connector_id: str,
    idempotency_key: str,
    payload: dict[str, Any],
    max_retries: int = 5,
) -> str:
    """Outbox 发件箱幂等入队：相同 idempotency_key 绝不重复创建投递记录。"""
    existing = conn.execute(
        "SELECT outbox_id FROM connector_outbox WHERE idempotency_key = ?",
        (idempotency_key,),
    ).fetchone()
    if existing:
        return str(existing["outbox_id"])
    oid = f"OBX-{uuid.uuid4().hex[:10].upper()}"
    ts = now_iso()
    try:
        platform_ops_repo.insert_outbox_pending(
            conn,
            outbox_id=oid,
            connector_id=connector_id,
            idempotency_key=idempotency_key,
            payload_json=json.dumps(payload, ensure_ascii=False, default=str),
            max_retries=max_retries,
            created_at=ts,
        )
    except Exception:
        row_dup = conn.execute(
            "SELECT outbox_id FROM connector_outbox WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        if row_dup:
            return str(row_dup["outbox_id"])
        raise
    return oid


def _mark_outbox_result(
    conn: Any,
    *,
    outbox_id: str,
    ok_flag: bool,
    http_code: int,
    err_msg: str,
) -> None:
    if not outbox_id:
        return
    ts = now_iso()
    if ok_flag:
        platform_ops_repo.mark_outbox_delivered(conn, outbox_id, http_code=http_code, delivered_at=ts)
        return
    row = conn.execute("SELECT retry_count, max_retries FROM connector_outbox WHERE outbox_id = ?", (outbox_id,)).fetchone()
    retries = int(row["retry_count"]) + 1 if row else 1
    max_r = int(row["max_retries"]) if row else 5
    if retries >= max_r:
        platform_ops_repo.mark_outbox_dead_letter(conn, outbox_id, retry_count=retries, http_code=http_code, last_error=err_msg[:200])
    else:
        backoff_sec = min(1800, 30 * (4 ** (retries - 1)))
        next_at = (datetime.now(timezone.utc) + timedelta(seconds=backoff_sec)).strftime("%Y-%m-%d %H:%M:%S")
        platform_ops_repo.mark_outbox_retry_pending(
            conn, outbox_id, retry_count=retries, next_retry_at=next_at, http_code=http_code, last_error=err_msg[:200]
        )


def list_outbox(conn: Any, *, limit: int = 30) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM connector_outbox ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]
