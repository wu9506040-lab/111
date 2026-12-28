"""全链路统一 Trace 追踪引擎（OpenTelemetry 风格 trace_id + 父子 span 树），贯穿 HTTP → Agent → LLM → Tool → Verifier → AsyncJob → Outbox。"""

from __future__ import annotations

import json
import time
import traceback
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta
from typing import Any

from backend.app.db.connection import now_iso
import logging
_LOG = logging.getLogger(__name__)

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


def ensure_trace_feedback_schema(conn: Any) -> None:
    """确保 Langfuse 级 Trace 人工标注反馈表存在。"""
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS trace_feedback (
                trace_id TEXT PRIMARY KEY,
                rating TEXT NOT NULL DEFAULT '',
                comment TEXT NOT NULL DEFAULT '',
                actor TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL DEFAULT ''
            )
            """
        )
    except Exception as _exc:
        _LOG.debug("ignored non-fatal error in services/tracing.py:59: %s", _exc)


def save_trace_feedback(
    conn: Any,
    trace_id: str,
    *,
    rating: str,
    comment: str = "",
    actor: str = "业务员",
) -> dict[str, Any]:
    """保存或更新业务员对单条 Trace 的人工评价（up=有帮助 / down=有偏差）与备注。"""
    ensure_trace_feedback_schema(conn)
    tid = str(trace_id or "").strip()
    if not tid:
        raise ValueError("trace_id 不能为空")
    norm_rating = str(rating or "").strip().lower()
    if norm_rating in ("helpful", "good", "1", "true", "👍"):
        norm_rating = "up"
    elif norm_rating in ("unhelpful", "bad", "-1", "false", "👎"):
        norm_rating = "down"
    if norm_rating not in ("up", "down", ""):
        raise ValueError("rating 仅支持 up / down / 空")
    clean_comment = str(comment or "").strip()[:500]
    clean_actor = str(actor or "业务员").strip()[:60] or "业务员"
    ts = now_iso()
    if not norm_rating and not clean_comment:
        conn.execute("DELETE FROM trace_feedback WHERE trace_id = ?", (tid,))
        return {
            "trace_id": tid,
            "rating": "",
            "comment": "",
            "actor": clean_actor,
            "updated_at": ts,
        }
    conn.execute(
        """
        INSERT INTO trace_feedback (trace_id, rating, comment, actor, updated_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(trace_id) DO UPDATE SET
            rating = excluded.rating,
            comment = excluded.comment,
            actor = excluded.actor,
            updated_at = excluded.updated_at
        """,
        (tid, norm_rating, clean_comment, clean_actor, ts),
    )
    return {
        "trace_id": tid,
        "rating": norm_rating,
        "comment": clean_comment,
        "actor": clean_actor,
        "updated_at": ts,
    }


def get_trace_feedback(conn: Any, trace_id: str) -> dict[str, Any] | None:
    ensure_trace_feedback_schema(conn)
    try:
        row = conn.execute(
            "SELECT trace_id, rating, comment, actor, updated_at FROM trace_feedback WHERE trace_id = ?",
            (str(trace_id or "").strip(),),
        ).fetchone()
        return dict(row) if row is not None else None
    except Exception:
        return None


def _load_feedback_map(conn: Any) -> dict[str, dict[str, Any]]:
    ensure_trace_feedback_schema(conn)
    try:
        rows = conn.execute("SELECT trace_id, rating, comment, actor, updated_at FROM trace_feedback").fetchall()
        return {str(r["trace_id"]): dict(r) for r in rows}
    except Exception:
        return {}


def _estimate_trace_cost(tokens_in: int, tokens_out: int, model: str = "") -> dict[str, float]:
    """根据 Token 用量与模型名称估算单次调用成本（人民币元 / 美元）。"""
    tin = max(0, int(tokens_in or 0))
    tout = max(0, int(tokens_out or 0))
    if tin == 0 and tout == 0:
        return {"estimated_cost_yuan": 0.0, "estimated_cost_usd": 0.0}
    ml = str(model or "").lower()
    if any(k in ml for k in ("gpt-4o", "claude", "sonnet", "opus", "pro", "max")):
        in_per_1k, out_per_1k = 0.018, 0.054
    elif any(k in ml for k in ("mini", "flash", "deepseek", "qwen", "glm", "doubao", "moonshot")):
        in_per_1k, out_per_1k = 0.002, 0.006
    else:
        in_per_1k, out_per_1k = 0.004, 0.012
    yuan = (tin / 1000.0) * in_per_1k + (tout / 1000.0) * out_per_1k
    return {
        "estimated_cost_yuan": round(yuan, 6),
        "estimated_cost_usd": round(yuan / 7.2, 6),
    }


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
        from backend.app.db.repositories import platform_ops_repo as _ops_repo
        _ops_repo.insert_trace_span(
            conn,
            span_id=sid, trace_id=tid, parent_span_id=pid or "", span_kind=span_kind,
            name=name[:120], status=status, started_at=now_iso(),
            elapsed_ms=int(max(0, elapsed_ms)),
            attributes_json=json.dumps(attributes or {}, ensure_ascii=False, default=str)[:20000],
        )
    except Exception as _exc:
        _LOG.debug("ignored non-fatal error in services/tracing.py:181: %s", _exc)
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
        meta["attrs"]["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
        meta["attrs"]["error_stack"] = traceback.format_exc()[-4000:]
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


MODULE_LABELS: dict[str, str] = {
    "ai_chat": "AI 问答与决策",
    "data_import": "表格导入与校验",
    "ai_cleaning": "智能清洗诊断",
    "aps_diag": "排产诊断",
    "config_change": "配置变更",
    "other": "其他执行",
}


def purge_demo_traces(conn: Any) -> int:
    """清理历史演示 Trace（V9 起不生成任何虚构调用链，只保留真实执行证据）。"""
    from backend.app.db.repositories import platform_ops_repo as _ops_repo
    try:
        return _ops_repo.delete_demo_trace_spans(conn)
    except Exception:
        return 0


def ensure_demo_traces(conn: Any) -> None:
    """兼容旧启动钩子：不再补种演示数据，仅清理旧演示 Span。"""
    purge_demo_traces(conn)


def _load_spans(conn: Any, trace_id: str) -> list[dict[str, Any]]:
    spans = conn.execute(
        "SELECT span_id, trace_id, parent_span_id, span_kind, name, status, elapsed_ms, started_at, attributes_json "
        "FROM trace_spans WHERE trace_id = ? ORDER BY started_at ASC, rowid ASC",
        (trace_id,),
    ).fetchall()
    out: list[dict[str, Any]] = []
    for s in spans:
        sd = dict(s)
        try:
            sd["attributes"] = json.loads(sd.pop("attributes_json", "{}") or "{}")
        except Exception:
            sd["attributes"] = {}
        out.append(sd)
    return out


def _infer_module(span: dict[str, Any], spans: list[dict[str, Any]]) -> str:
    for s in spans:
        attrs = s.get("attributes") or {}
        mod = str(attrs.get("module") or "").strip()
        if mod:
            return mod
    root = spans[0] if spans else span
    kind = str(root.get("span_kind") or "")
    name = str(root.get("name") or "")
    if kind == "agent" or "ask_agent" in name:
        return "ai_chat"
    if kind in ("data_import", "ingestion") or "导入" in name or "import" in name.lower():
        return "data_import"
    if kind in ("cleaning", "ai_cleaning") or "清洗" in name:
        return "ai_cleaning"
    if kind in ("aps_diag", "diagnostics") or "诊断" in name or "diagnostic" in name.lower():
        return "aps_diag"
    if kind == "config_change" or "变更" in name:
        return "config_change"
    return "other"


def _pick_root(spans: list[dict[str, Any]]) -> dict[str, Any]:
    if not spans:
        return {}
    for sp in spans:
        if not str(sp.get("parent_span_id") or "").strip():
            return sp
    for sp in spans:
        if str(sp.get("span_kind") or "") == "agent":
            return sp
    return spans[0]


def _trace_summary(
    conn: Any,
    trace_id: str,
    spans: list[dict[str, Any]],
    feedback_map: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    root = _pick_root(spans)
    root_attrs = root.get("attributes") or {}
    any_error = any(str(s.get("status") or "") == "error" for s in spans)
    status = "error" if any_error or str(root.get("status") or "") == "error" else "ok"
    module = _infer_module(root, spans)
    # 兼容旧版本 root span 未带 answer 的情况：通过 plan_id 关联 agent_runs
    plan_id = str(root_attrs.get("plan_id") or "")
    model = str(root_attrs.get("model") or "")
    mode = str(root_attrs.get("mode") or "")
    span_tin = 0
    span_tout = 0
    for s in spans:
        a = s.get("attributes") or {}
        if not plan_id and a.get("plan_id"):
            plan_id = str(a.get("plan_id"))
        if not model and a.get("model"):
            model = str(a.get("model"))
        if not mode and a.get("mode"):
            mode = str(a.get("mode"))
        span_tin += int(a.get("tokens_in") or 0)
        span_tout += int(a.get("tokens_out") or 0)
    title = str(root_attrs.get("question") or root.get("name") or trace_id)
    tokens = {
        "in": int(root_attrs.get("tokens_in") or span_tin or 0),
        "out": int(root_attrs.get("tokens_out") or span_tout or 0),
    }
    total_ms = max([int(s.get("elapsed_ms") or 0) for s in spans], default=0)
    if plan_id:
        try:
            run = conn.execute("SELECT * FROM agent_runs WHERE plan_id = ?", (plan_id,)).fetchone()
            if run is not None:
                rd = dict(run)
                if not root_attrs.get("question"):
                    title = str(rd.get("question") or title)
                tokens["in"] = int(rd.get("tokens_in") or tokens["in"] or 0)
                tokens["out"] = int(rd.get("tokens_out") or tokens["out"] or 0)
                if not model and rd.get("model"):
                    model = str(rd.get("model"))
                if not mode and rd.get("mode"):
                    mode = str(rd.get("mode"))
                if str(rd.get("status") or "").lower() in ("error", "failed"):
                    status = "error"
                if not total_ms:
                    total_ms = int(rd.get("elapsed_ms") or 0)
        except Exception as _exc:
            _LOG.debug("ignored non-fatal error in services/tracing.py:419: %s", _exc)
    tokens["total"] = int(tokens["in"]) + int(tokens["out"])
    cost = _estimate_trace_cost(tokens["in"], tokens["out"], model)
    started_at = str(root.get("started_at") or "")
    fb = feedback_map.get(trace_id) if feedback_map is not None else get_trace_feedback(conn, trace_id)
    return {
        "trace_id": trace_id,
        "plan_id": plan_id,
        "module": module,
        "module_label": MODULE_LABELS.get(module, MODULE_LABELS["other"]),
        "title": title,
        "status": status,
        "span_count": len(spans),
        "total_ms": total_ms,
        "started_at": started_at,
        "model": model,
        "mode": mode,
        "tokens": tokens,
        "estimated_cost_yuan": cost["estimated_cost_yuan"],
        "estimated_cost_usd": cost["estimated_cost_usd"],
        "feedback": fb,
        "error_summary": next((str((s.get("attributes") or {}).get("error") or "") for s in spans if str(s.get("status")) == "error"), ""),
    }


def list_evidence_traces(
    conn: Any,
    *,
    status: str | None = None,
    module: str | None = None,
    since: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """按执行批次聚合 AI/导入/清洗/诊断证据链，支持按状态、模块、时间筛选。"""
    fb_map = _load_feedback_map(conn)
    rows = conn.execute(
        "SELECT trace_id, MAX(started_at) AS last_at, COUNT(*) AS c FROM trace_spans "
        "WHERE trace_id NOT LIKE 'REQ-%' OR 1=1 GROUP BY trace_id ORDER BY last_at DESC LIMIT ?",
        (200,),
    ).fetchall()
    all_summaries: list[dict[str, Any]] = []
    for r in rows:
        tid = str(r["trace_id"])
        spans = _load_spans(conn, tid)
        if not spans:
            continue
        all_summaries.append(_trace_summary(conn, tid, spans, feedback_map=fb_map))
    all_modules: dict[str, int] = {}
    for it in all_summaries:
        all_modules[it["module"]] = all_modules.get(it["module"], 0) + 1

    items: list[dict[str, Any]] = []
    for summary in all_summaries:
        if status and status != "all" and summary["status"] != status:
            continue
        if module and module != "all" and summary["module"] != module:
            continue
        if since and str(summary["started_at"]) < since:
            continue
        items.append(summary)
    items.sort(key=lambda x: str(x.get("started_at") or ""), reverse=True)
    # 统计各模块真实条数（供筛选展示）
    modules: dict[str, int] = {}
    statuses = {"ok": 0, "error": 0}
    for it in items:
        modules[it["module"]] = modules.get(it["module"], 0) + 1
        statuses[it["status"]] = statuses.get(it["status"], 0) + 1
    return {
        "items": items[: max(1, limit)],
        "total": len(items),
        "modules": modules,
        "all_modules": all_modules,
        "module_labels": MODULE_LABELS,
        "statuses": statuses,
    }


def get_trace_evidence(conn: Any, trace_id: str) -> dict[str, Any] | None:
    """还原一次完整执行的证据链：输入 → 每一步工具/检索及入参 → 召回数据/规则 → 最终输出/错误堆栈。"""
    spans = _load_spans(conn, trace_id)
    if not spans:
        return None
    summary = _trace_summary(conn, trace_id, spans)
    root = _pick_root(spans)
    steps: list[dict[str, Any]] = []
    ordered = [root] + [sp for sp in spans if sp is not root]
    denom_ms = max(
        int(summary.get("total_ms") or 0),
        sum(int(sp.get("elapsed_ms") or 0) for sp in ordered),
        1,
    )
    for idx, s in enumerate(ordered, start=1):
        attrs = s.get("attributes") or {}
        step_status = "error" if str(s.get("status") or "") == "error" else "ok"
        output_val = attrs.get("answer") or attrs.get("result_preview") or attrs.get("output") or attrs.get("summary") or ""
        data_recalled = attrs.get("data_recalled") or attrs.get("citations") or attrs.get("cites") or attrs.get("rules") or []
        el_ms = int(s.get("elapsed_ms") or 0)
        steps.append({
            "step_index": idx,
            "span_id": s.get("span_id"),
            "parent_span_id": s.get("parent_span_id") or "",
            "span_kind": s.get("span_kind"),
            "name": s.get("name"),
            "status": step_status,
            "elapsed_ms": el_ms,
            "duration_pct": round(min(100.0, (el_ms / denom_ms) * 100.0), 1),
            "started_at": s.get("started_at"),
            "input": attrs.get("args") if attrs.get("args") is not None else (attrs.get("input") or attrs.get("question") or attrs.get("context") or ""),
            "output": output_val,
            "data_recalled": data_recalled,
            "citations": attrs.get("citations") or [],
            "rules": attrs.get("rules") or [],
            "error": attrs.get("error") or "",
            "error_stack": attrs.get("error_stack") or "",
            "attributes": {k: v for k, v in attrs.items() if k not in ("answer", "result_preview")},
        })
    root_attrs = root.get("attributes") or {}
    final_answer = ""
    for s in reversed(spans):
        a = s.get("attributes") or {}
        if a.get("answer"):
            final_answer = str(a["answer"])
            break
    if not final_answer and summary.get("plan_id"):
        try:
            run = conn.execute("SELECT answer_json FROM agent_runs WHERE plan_id = ?", (summary["plan_id"],)).fetchone()
            if run is not None:
                ans = json.loads(str(run["answer_json"] or "{}"))
                final_answer = str(ans.get("answer") or "")
                if not summary["title"]:
                    summary["title"] = str(ans.get("question") or "")
        except Exception as _exc:
            _LOG.debug("ignored non-fatal error in services/tracing.py:551: %s", _exc)
    error_step = next((st for st in steps if st["status"] == "error"), None)
    return {
        **summary,
        "question": str(root_attrs.get("question") or summary["title"]),
        "context": root_attrs.get("context") or {},
        "model": summary.get("model") or root_attrs.get("model") or "",
        "mode": summary.get("mode") or root_attrs.get("mode") or "",
        "final_answer": final_answer,
        "steps": steps,
        "raw_spans": spans,
        "error_step": error_step["name"] if error_step else "",
        "error_stack": error_step["error_stack"] if error_step else "",
        "error": error_step["error"] if error_step else summary.get("error_summary") or "",
        "citations": root_attrs.get("citations") or [],
        "rules": root_attrs.get("rules") or [],
        "generated_at": now_iso(),
    }
