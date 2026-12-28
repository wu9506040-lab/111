"""中大厂生产级异步重算任务引擎（解决 500~2,000 SKU 同步预测/排产阻塞 HTTP 请求的问题）。"""

from __future__ import annotations

import atexit
import json
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from backend.app.db.adapter import table_columns
from backend.app.db.connection import db_session, now_iso

_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="plan-worker")
_ACTIVE_JOBS_LOCK = threading.Lock()
_ACTIVE_JOB_COUNT = 0
atexit.register(lambda: _EXECUTOR.shutdown(wait=False, cancel_futures=True))


def _update_job(
    job_id: str,
    *,
    status: str | None = None,
    progress_pct: int | None = None,
    stage_label: str | None = None,
    result: dict[str, Any] | None = None,
    error_msg: str | None = None,
    elapsed_ms: int | None = None,
    finished_at: str | None = None,
) -> None:
    fields: list[str] = []
    params: list[Any] = []
    if status is not None:
        fields.append("status = ?")
        params.append(status)
    if progress_pct is not None:
        fields.append("progress_pct = ?")
        params.append(int(max(0, min(100, progress_pct))))
    if stage_label is not None:
        fields.append("stage_label = ?")
        params.append(stage_label)
    if result is not None:
        fields.append("result_json = ?")
        params.append(json.dumps(result, ensure_ascii=False, default=str))
    if error_msg is not None:
        fields.append("error_msg = ?")
        params.append(error_msg[:500])
    if elapsed_ms is not None:
        fields.append("elapsed_ms = ?")
        params.append(int(elapsed_ms))
    if finished_at is not None:
        fields.append("finished_at = ?")
        params.append(finished_at)
    if not fields:
        return
    params.append(job_id)
    with db_session() as conn:
        conn.execute(f"UPDATE async_jobs SET {', '.join(fields)} WHERE job_id = ?", tuple(params))


def submit_job(
    *,
    job_type: str,
    title: str,
    actor: str,
    payload: dict[str, Any],
    worker_fn: Callable[[Callable[[int, str], None]], dict[str, Any]],
) -> dict[str, Any]:
    """持久化创建异步任务并提交后台线程池执行，立即返回 job_id 供前端轮询进度。"""
    job_id = f"JOB-{uuid.uuid4().hex[:10].upper()}"
    ts = now_iso()
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO async_jobs
            (job_id, job_type, title, status, progress_pct, stage_label, actor, payload_json, result_json, error_msg, elapsed_ms, created_at, finished_at)
            VALUES (?,?,?,'pending',5,'已入队等待执行',?,?,'{}','',0,?,'')
            """,
            (job_id, job_type, title, actor, json.dumps(payload, ensure_ascii=False, default=str), ts),
        )

    def _runner() -> None:
        t0 = time.perf_counter()
        _update_job(job_id, status="running", progress_pct=15, stage_label="正在启动计算引擎…")

        def report(pct: int, label: str) -> None:
            _update_job(job_id, progress_pct=pct, stage_label=label)

        try:
            res = worker_fn(report)
            ms = int((time.perf_counter() - t0) * 1000)
            _update_job(
                job_id,
                status="done",
                progress_pct=100,
                stage_label="计算完成",
                result=res,
                elapsed_ms=ms,
                finished_at=now_iso(),
            )
        except Exception as exc:
            ms = int((time.perf_counter() - t0) * 1000)
            _update_job(
                job_id,
                status="failed",
                progress_pct=100,
                stage_label="执行失败",
                error_msg=f"任务执行异常（{type(exc).__name__}）",
                elapsed_ms=ms,
                finished_at=now_iso(),
            )

    _EXECUTOR.submit(_runner)
    return {
        "job_id": job_id,
        "job_type": job_type,
        "title": title,
        "status": "pending",
        "progress_pct": 5,
        "stage_label": "已入队等待执行",
        "created_at": ts,
    }


def _hydrate(row: Any) -> dict[str, Any]:
    d = dict(row)
    try:
        d["payload"] = json.loads(d.pop("payload_json", "{}") or "{}")
    except Exception:
        d["payload"] = {}
    try:
        d["result"] = json.loads(d.pop("result_json", "{}") or "{}")
    except Exception:
        d["result"] = {}
    return d


def recover_stale_jobs(conn: Any, *, stale_after_sec: int = 120) -> int:
    """多 Worker 安全的僵尸任务回收（#095）：仅回收心跳/创建超时的陈旧任务，避免误杀其他 Worker 正在运行的任务。"""
    from datetime import datetime, timedelta

    now_dt = datetime.now()
    ts = now_dt.strftime("%Y-%m-%d %H:%M:%S")
    cutoff = (now_dt - timedelta(seconds=max(0, int(stale_after_sec)))).strftime("%Y-%m-%d %H:%M:%S")
    cols = table_columns(conn, "async_jobs")
    ts_expr = "COALESCE(updated_at, created_at, '')" if "updated_at" in cols else "COALESCE(created_at, '')"
    cur = conn.execute(
        f"""
        UPDATE async_jobs
        SET status = 'failed',
            progress_pct = 100,
            stage_label = '服务重启中断',
            error_msg = '服务进程重启或心跳超时导致后台任务中断，请重新提交计算',
            finished_at = ?
        WHERE status IN ('running', 'pending')
          AND ({ts_expr} = '' OR {ts_expr} <= ?)
        """,
        (ts, cutoff),
    )
    return int(cur.rowcount or 0)


def get_job(conn: Any, job_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM async_jobs WHERE job_id = ?", (job_id,)).fetchone()
    return _hydrate(row) if row else None


def list_jobs(conn: Any, *, limit: int = 20) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM async_jobs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    return [_hydrate(r) for r in rows]
