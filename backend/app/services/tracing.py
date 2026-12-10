"""全链路统一 Trace 追踪引擎（OpenTelemetry 风格 trace_id + 父子 span 树），贯穿 HTTP → Agent → LLM → Tool → Verifier → AsyncJob → Outbox。"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from backend.app.db.connection import now_iso

_CURRENT_TRACE_ID: ContextVar[str] = ContextVar("smart_mfg_trace_id", default="")
_CURRENT_SPAN_ID: ContextVar[str] = ContextVar("smart_mfg_span_id", default="")


def new_trace_id() -> str:
    return f"TRC-{uuid.uuid4().hex[:12].upper()}"


def get_current_trace_id() -> str:
    tid = _CURRENT_TRACE_ID.get()
    if not tid:
        tid = new_trace_id()
        _CURRENT_TRACE_ID.set(tid)
    return tid


def bind_trace(trace_id: str | None = None) -> tuple[str, Any, Any]:
    tid = (trace_id or "").strip() or new_trace_id()
    t_tok = _CURRENT_TRACE_ID.set(tid)
    s_tok = _CURRENT_SPAN_ID.set("")
    return tid, t_tok, s_tok


def unbind_trace(t_tok: Any, s_tok: Any) -> None:
    _CURRENT_TRACE_ID.reset(t_tok)
    _CURRENT_SPAN_ID.reset(s_tok)


def record_span(
    conn: Any,
    *,
    span_kind: str,
    name: str,
    elapsed_ms: int,
    status: str = "ok",
    attributes: dict[str, Any] | None = None,
    trace_id: str | None = None,
    parent_span_id: str | None = None,
    span_id: str | None = None,
) -> str:
    tid = trace_id or get_current_trace_id()
    pid = parent_span_id if parent_span_id is not None else _CURRENT_SPAN_ID.get()
    sid = span_id or f"SPN-{uuid.uuid4().hex[:10].upper()}"
    try:
        conn.execute(
            """
            INSERT INTO trace_spans
            (span_id, trace_id, parent_span_id, span_kind, name, status, started_at, elapsed_ms, attributes_json)
            VALUES (?,?,?,?,?,?,?,?,?)
            """,
            (
                sid,
                tid,
                pid or "",
                span_kind,
                name[:120],
                status,
                now_iso(),
                int(max(0, elapsed_ms)),
                json.dumps(attributes or {}, ensure_ascii=False, default=str)[:1000],
            ),
        )
    except Exception:
        pass
    return sid


@contextmanager
def start_span(
    conn: Any,
    *,
    span_kind: str,
    name: str,
    attributes: dict[str, Any] | None = None,
) -> Iterator[dict[str, Any]]:
    tid = get_current_trace_id()
    parent_id = _CURRENT_SPAN_ID.get()
    sid = f"SPN-{uuid.uuid4().hex[:10].upper()}"
    tok = _CURRENT_SPAN_ID.set(sid)
    meta: dict[str, Any] = {"span_id": sid, "trace_id": tid, "attrs": dict(attributes or {})}
    t0 = time.perf_counter()
    status = "ok"
    try:
        yield meta
    except Exception as exc:
        status = "error"
        meta["attrs"]["error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
        raise
    finally:
        ms = int((time.perf_counter() - t0) * 1000)
        _CURRENT_SPAN_ID.reset(tok)
        record_span(
            conn,
            span_kind=span_kind,
            name=name,
            elapsed_ms=ms,
            status=status,
            attributes=meta["attrs"],
            trace_id=tid,
            parent_span_id=parent_id,
            span_id=sid,
        )


def list_recent_traces(conn: Any, *, limit: int = 20) -> list[dict[str, Any]]:
    """按 trace_id 聚合最近全链路调用树概要（含总耗时、Span 数与瓶颈环节）。"""
    rows = conn.execute(
        """
        SELECT trace_id,
               MIN(started_at) AS started_at,
               COUNT(*) AS span_count,
               MAX(elapsed_ms) AS max_span_ms,
               SUM(elapsed_ms) AS sum_ms
        FROM trace_spans
        GROUP BY trace_id
        ORDER BY MIN(started_at) DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        tid = str(r["trace_id"])
        spans = conn.execute(
            "SELECT span_id, parent_span_id, span_kind, name, status, elapsed_ms, started_at, attributes_json "
            "FROM trace_spans WHERE trace_id = ? ORDER BY started_at ASC, rowid ASC",
            (tid,),
        ).fetchall()
        span_list = []
        for s in spans:
            sd = dict(s)
            try:
                sd["attributes"] = json.loads(sd.pop("attributes_json", "{}") or "{}")
            except Exception:
                sd["attributes"] = {}
            span_list.append(sd)
        root_name = span_list[0]["name"] if span_list else tid
        bottleneck = max(span_list, key=lambda x: x["elapsed_ms"]) if span_list else None
        out.append({
            "trace_id": tid,
            "root_name": root_name,
            "started_at": str(r["started_at"]),
            "span_count": int(r["span_count"]),
            "total_ms": int(r["max_span_ms"] or r["sum_ms"] or 0),
            "bottleneck": f"{bottleneck['span_kind']}:{bottleneck['name']} ({bottleneck['elapsed_ms']}ms)" if bottleneck else "",
            "spans": span_list,
        })
    return out


def get_trace_waterfall(conn: Any, trace_id: str) -> dict[str, Any] | None:
    spans = conn.execute(
        "SELECT span_id, parent_span_id, span_kind, name, status, elapsed_ms, started_at, attributes_json "
        "FROM trace_spans WHERE trace_id = ? ORDER BY started_at ASC",
        (trace_id,),
    ).fetchall()
    if not spans:
        return None
    items = []
    for s in spans:
        sd = dict(s)
        try:
            sd["attributes"] = json.loads(sd.pop("attributes_json", "{}") or "{}")
        except Exception:
            sd["attributes"] = {}
        items.append(sd)
    return {
        "trace_id": trace_id,
        "span_count": len(items),
        "total_ms": max((x["elapsed_ms"] for x in items), default=0),
        "spans": items,
    }
