"""统一三层节拍解析器（Leaf Domain Service — 仅依赖标准库与 sqlite3，零循环依赖）。

唯一权威公式：
    effective_rate = manual_rate                           (若 manual_rate_override = 1 且 manual_rate > 0)
                   = process_base_rate
                     * process_eff_factor
                     * line_eff_factor
                     * sku_maturity_factor                 (否则)

供 config_center / capacity / aps_solver / aps 共同调用，确保改一次工艺效率或 SKU 成熟度，
全站产能核算、预排、排产工时与负荷即时同源联动。
"""

from __future__ import annotations

import logging
import sqlite3
from collections import defaultdict
from typing import Any

_LOG = logging.getLogger(__name__)


def calc_three_tier_rate(
    process_base_rate: float,
    process_eff_factor: float = 1.0,
    line_eff_factor: float = 1.0,
    sku_maturity_factor: float = 1.0,
    *,
    manual_override: bool = False,
    manual_rate: float = 0.0,
) -> float:
    """计算单条 (SKU × 产线) 的三层联动有效节拍（箱/h）。"""
    if manual_override and float(manual_rate or 0.0) > 0.0:
        return round(max(1.0, float(manual_rate)), 2)
    base = max(1.0, float(process_base_rate or 100.0))
    peff = max(0.1, float(process_eff_factor if process_eff_factor is not None else 1.0))
    leff = max(0.1, float(line_eff_factor if line_eff_factor is not None else 1.0))
    mat = max(0.1, float(sku_maturity_factor if sku_maturity_factor is not None else 1.0))
    return round(max(1.0, base * peff * leff * mat), 2)


def load_effective_rates(
    conn: sqlite3.Connection,
    *,
    factory: str = "all",
    include_disabled: bool = False,
) -> dict[str, Any]:
    """动态读取并按三层公式计算全站 (SKU × 产线) 有效节拍与兼容产线拓扑。"""
    fac = (factory or "all").strip()
    by_pair: dict[tuple[str, str], dict[str, Any]] = {}
    by_sku_raw: dict[str, list[dict[str, Any]]] = defaultdict(list)
    line_primary_rates: dict[str, list[float]] = defaultdict(list)
    line_fallback_rates: dict[str, float] = {}

    try:
        for lr in conn.execute("SELECT line_code, net_rate FROM production_lines").fetchall():
            line_fallback_rates[str(lr["line_code"])] = max(1.0, float(lr["net_rate"] or 60.0))
    except sqlite3.OperationalError as exc:
        _LOG.warning("rate_resolver production_lines read skipped: %s", exc)

    rows: list[sqlite3.Row] = []
    try:
        rows = conn.execute(
            """
            SELECT r.sku_id,
                   r.line_code,
                   r.net_rate,
                   COALESCE(r.eff_factor, 1.0) AS eff_factor,
                   COALESCE(r.is_primary, 0) AS is_primary,
                   COALESCE(r.is_enabled, 1) AS is_enabled,
                   COALESCE(r.process_code, '') AS process_code,
                   COALESCE(r.sku_maturity_factor, 1.0) AS sku_maturity_factor,
                   COALESCE(r.manual_rate_override, 0) AS manual_rate_override,
                   p.default_rate AS process_base_rate,
                   COALESCE(p.process_eff_factor, 1.0) AS process_eff_factor,
                   COALESCE(l.line_name, r.line_code) AS line_name,
                   COALESCE(l.factory_code, '') AS line_factory_code,
                   COALESCE(l.net_rate, 60.0) AS line_net_rate,
                   COALESCE(l.status, '启用') AS line_status,
                   COALESCE(s.factory_code, '') AS sku_factory_code,
                   COALESCE(plc.priority, 99) AS priority,
                   COALESCE(plc.is_enabled, 1) AS compat_enabled
            FROM sku_line_rates r
            LEFT JOIN processes p ON p.process_code = r.process_code
            LEFT JOIN production_lines l ON l.line_code = r.line_code
            LEFT JOIN skus s ON s.sku_id = r.sku_id
            LEFT JOIN process_line_compat plc
              ON plc.process_code = r.process_code AND plc.line_code = r.line_code
            """
        ).fetchall()
    except sqlite3.OperationalError as exc:
        _LOG.warning("rate_resolver 3-tier join fallback to base sku_line_rates: %s", exc)
        try:
            rows = conn.execute(
                """
                SELECT r.sku_id,
                       r.line_code,
                       r.net_rate,
                       COALESCE(r.eff_factor, 1.0) AS eff_factor,
                       COALESCE(r.is_primary, 0) AS is_primary,
                       COALESCE(r.is_enabled, 1) AS is_enabled,
                       '' AS process_code,
                       1.0 AS sku_maturity_factor,
                       1 AS manual_rate_override,
                       NULL AS process_base_rate,
                       1.0 AS process_eff_factor,
                       r.line_code AS line_name,
                       '' AS line_factory_code,
                       r.net_rate AS line_net_rate,
                       '启用' AS line_status,
                       '' AS sku_factory_code,
                       99 AS priority,
                       1 AS compat_enabled
                FROM sku_line_rates r
                """
            ).fetchall()
        except sqlite3.OperationalError as exc2:
            _LOG.warning("rate_resolver sku_line_rates unavailable: %s", exc2)
            rows = []

    for r in rows:
        rd = dict(r)
        sid = str(rd.get("sku_id") or "")
        lc = str(rd.get("line_code") or "")
        if not sid or not lc:
            continue
        is_en = int(rd.get("is_enabled") if rd.get("is_enabled") is not None else 1) == 1
        line_fac = str(rd.get("line_factory_code") or "")
        sku_fac = str(rd.get("sku_factory_code") or "")
        if not include_disabled and (not is_en or str(rd.get("line_status") or "启用") == "停用"):
            continue
        if fac != "all" and line_fac and line_fac != fac and sku_fac != fac:
            continue

        manual_ov = int(rd.get("manual_rate_override") or 0) == 1
        stored_net = float(rd.get("net_rate") or 0.0)
        p_base = rd.get("process_base_rate")
        p_eff = float(rd.get("process_eff_factor") if rd.get("process_eff_factor") is not None else 1.0)
        l_eff = float(rd.get("eff_factor") if rd.get("eff_factor") is not None else 1.0)
        mat_f = float(rd.get("sku_maturity_factor") if rd.get("sku_maturity_factor") is not None else 1.0)

        if p_base is not None and float(p_base) > 0.0 and not manual_ov:
            eff_rate = calc_three_tier_rate(
                float(p_base),
                p_eff,
                l_eff,
                mat_f,
                manual_override=False,
            )
        else:
            eff_rate = round(max(1.0, stored_net if stored_net > 0 else float(rd.get("line_net_rate") or 60.0)), 2)

        is_primary = int(rd.get("is_primary") or 0) == 1
        entry = {
            "sku_id": sid,
            "line_code": lc,
            "line_name": str(rd.get("line_name") or lc),
            "factory_code": line_fac,
            "sku_factory_code": sku_fac,
            "same_factory": bool(sku_fac and line_fac and sku_fac == line_fac),
            "process_code": str(rd.get("process_code") or ""),
            "effective_rate": eff_rate,
            "stored_net_rate": round(stored_net, 2),
            "process_base_rate": round(float(p_base), 2) if p_base is not None else None,
            "process_eff_factor": round(p_eff, 4),
            "eff_factor": round(l_eff, 4),
            "sku_maturity_factor": round(mat_f, 4),
            "manual_rate_override": manual_ov,
            "is_primary": is_primary,
            "is_enabled": is_en,
            "priority": int(rd.get("priority") if rd.get("priority") is not None else 99),
        }
        by_pair[(sid, lc)] = entry
        if is_en and str(rd.get("line_status") or "启用") != "停用":
            by_sku_raw[sid].append(entry)
            if is_primary:
                line_primary_rates[lc].append(eff_rate)

    by_sku: dict[str, list[dict[str, Any]]] = {}
    for sid, items in by_sku_raw.items():
        items.sort(
            key=lambda x: (
                0 if x["is_primary"] else 1,
                0 if x["same_factory"] else 1,
                int(x["priority"]),
                -float(x["effective_rate"]),
                str(x["line_code"]),
            )
        )
        by_sku[sid] = items

    line_avg_rate: dict[str, float] = dict(line_fallback_rates)
    for lc, vals in line_primary_rates.items():
        if vals:
            line_avg_rate[lc] = round(sum(vals) / len(vals), 2)

    return {
        "by_pair": by_pair,
        "by_sku": by_sku,
        "line_avg_rate": line_avg_rate,
    }


def resolve_rate(
    rates_ctx: dict[str, Any] | None,
    sku_id: str,
    line_code: str,
    fallback_line_rate: float = 60.0,
) -> float:
    """从预加载的 rates_ctx 中解析单条 (SKU × 产线) 的有效节拍（箱/h）。"""
    sid = str(sku_id or "")
    lc = str(line_code or "")
    if rates_ctx:
        entry = (rates_ctx.get("by_pair") or {}).get((sid, lc))
        if entry is not None and float(entry.get("effective_rate") or 0.0) > 0.0:
            return float(entry["effective_rate"])
        line_avg = (rates_ctx.get("line_avg_rate") or {}).get(lc)
        if line_avg is not None and float(line_avg) > 0.0:
            return float(line_avg)
    return round(max(1.0, float(fallback_line_rate or 60.0)), 2)


def get_line_processes_map(conn: sqlite3.Connection) -> dict[str, list[dict[str, Any]]]:
    """返回每条产线支持的工艺列表（按 priority ASC, process_code ASC 排序）。"""
    out: dict[str, list[dict[str, Any]]] = defaultdict(list)
    try:
        rows = conn.execute(
            """
            SELECT plc.line_code, plc.process_code, COALESCE(plc.priority, 99) AS priority,
                   COALESCE(plc.eff_factor, 1.0) AS eff_factor,
                   COALESCE(p.process_name, plc.process_code) AS process_name,
                   COALESCE(p.default_rate, 100.0) AS default_rate,
                   COALESCE(p.process_eff_factor, 1.0) AS process_eff_factor
            FROM process_line_compat plc
            LEFT JOIN processes p ON p.process_code = plc.process_code
            WHERE COALESCE(plc.is_enabled, 1) = 1
            ORDER BY plc.line_code ASC, COALESCE(plc.priority, 99) ASC, plc.process_code ASC
            """
        ).fetchall()
        for r in rows:
            out[str(r["line_code"])].append(dict(r))
    except sqlite3.OperationalError as exc:
        _LOG.debug("get_line_processes_map skipped: %s", exc)
    return dict(out)


def enrich_line_summary(conn: sqlite3.Connection, line_summary: list[dict[str, Any]]) -> None:
    """为 APS line_summary 原地补充主工艺编码/名称与兼任工艺清单（1 条物理产线 1 个泳道）。"""
    if not line_summary:
        return
    lp_map = get_line_processes_map(conn)
    for ls in line_summary:
        lc = str(ls.get("line_code") or "")
        procs = lp_map.get(lc) or []
        if procs:
            ls["primary_process_code"] = str(procs[0].get("process_code") or "")
            ls["primary_process_name"] = str(procs[0].get("process_name") or procs[0].get("process_code") or "")
            ls["supported_processes"] = [str(p.get("process_name") or p.get("process_code") or "") for p in procs]
        else:
            ls.setdefault("primary_process_code", "")
            ls.setdefault("primary_process_name", "")
            ls.setdefault("supported_processes", [])


def resolve_operation_candidates(
    conn: sqlite3.Connection,
    sku_id: str,
    op_row: dict[str, Any],
    *,
    factory: str = "all",
    rate_ctx: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """按工序绑定的 process_code 解析合法产线池与三层联动有效节拍（preferred line 排首位）。"""
    sid = str(sku_id or "")
    pcode = str(op_row.get("process_code") or "").strip()
    pref_lc = str(op_row.get("line_code") or "").strip()
    fac = (factory or "all").strip() or "all"
    by_pair = (rate_ctx or {}).get("by_pair") or {}
    if not pcode:
        if not pref_lc:
            return []
        pair = by_pair.get((sid, pref_lc))
        rate = float(pair["effective_rate"]) if pair else max(1.0, float(op_row.get("std_rate") or 60.0))
        return [{"line_code": pref_lc, "line_name": pref_lc, "factory_code": "", "process_code": "", "priority": 1, "effective_rate": round(rate, 2), "is_preferred": True}]
    sku_mat = 1.0
    try:
        sr = conn.execute(
            "SELECT COALESCE(sku_maturity_factor, 1.0) AS mf FROM sku_line_rates WHERE sku_id = ? AND COALESCE(is_enabled, 1) = 1 ORDER BY COALESCE(is_primary, 0) DESC LIMIT 1",
            (sid,),
        ).fetchone()
        if sr and sr["mf"] is not None:
            sku_mat = max(0.1, float(sr["mf"]))
    except sqlite3.OperationalError:
        sku_mat = 1.0
    try:
        rows = conn.execute(
            """
            SELECT plc.line_code, COALESCE(plc.priority, 99) AS priority, COALESCE(plc.eff_factor, 1.0) AS line_eff,
                   COALESCE(l.line_name, plc.line_code) AS line_name, COALESCE(l.factory_code, '') AS factory_code,
                   COALESCE(p.default_rate, 100.0) AS base_rate, COALESCE(p.process_eff_factor, 1.0) AS proc_eff
            FROM process_line_compat plc
            LEFT JOIN production_lines l ON l.line_code = plc.line_code
            LEFT JOIN processes p ON p.process_code = plc.process_code
            WHERE plc.process_code = ? AND COALESCE(plc.is_enabled, 1) = 1
              AND COALESCE(l.status, '启用') != '停用'
              AND (? = 'all' OR l.factory_code = ?)
            """,
            (pcode, fac, fac),
        ).fetchall()
    except sqlite3.OperationalError as exc:
        _LOG.debug("resolve_operation_candidates skipped: %s", exc)
        return []
    out: list[dict[str, Any]] = []
    for r in rows:
        lc = str(r["line_code"])
        pair = by_pair.get((sid, lc))
        if pair is not None and str(pair.get("process_code") or "") == pcode:
            eff_r = float(pair["effective_rate"])
        else:
            eff_r = calc_three_tier_rate(float(r["base_rate"] or 100.0), float(r["proc_eff"] or 1.0), float(r["line_eff"] or 1.0), sku_mat)
        out.append({
            "line_code": lc,
            "line_name": str(r["line_name"] or lc),
            "factory_code": str(r["factory_code"] or ""),
            "process_code": pcode,
            "priority": int(r["priority"] or 99),
            "effective_rate": round(eff_r, 2),
            "is_preferred": bool(pref_lc and lc == pref_lc),
        })
    out.sort(key=lambda x: (0 if x["is_preferred"] else 1, int(x["priority"]), -float(x["effective_rate"]), str(x["line_code"])))
    return out


def get_operation_effective_rate(
    sku_id: str,
    op_row: dict[str, Any],
    *,
    fallback_line_code: str = "",
    rate_ctx: dict[str, Any] | None = None,
    proc_eff_map: dict[str, float] | None = None,
) -> float:
    """计算单道工序的有效节拍，严格按该工序自身的 process_code 隔离联动。"""
    raw_op_rate = max(1.0, float(op_row.get("std_rate") or 60.0))
    op_lc = str(op_row.get("line_code") or fallback_line_code or "")
    op_pc = str(op_row.get("process_code") or "").strip()
    rate_entry = ((rate_ctx or {}).get("by_pair") or {}).get((str(sku_id), op_lc))
    if rate_entry is not None and not rate_entry.get("manual_rate_override"):
        entry_pc = str(rate_entry.get("process_code") or "").strip()
        if not op_pc or entry_pc == op_pc:
            _pe = float(rate_entry.get("process_eff_factor") or 1.0)
            _le = float(rate_entry.get("eff_factor") or 1.0)
            _sm = float(rate_entry.get("sku_maturity_factor") or 1.0)
            return max(1.0, raw_op_rate * _pe * _le * _sm)
    if op_pc and proc_eff_map and op_pc in proc_eff_map:
        return max(1.0, raw_op_rate * max(0.1, float(proc_eff_map[op_pc])))
    return raw_op_rate
