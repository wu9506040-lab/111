"""关系型网状数据中台（Entity-Relationship Graph）与灵活指标查询引擎。

将 SKU、画像、产线、工厂、BOM 物料、成品库存、需求事件、工单、客户订单与知识规则
连接成双向可穿透的关系网络，供 AI Agent Harness 秒级检索与动态生成图表。
"""

from __future__ import annotations

import sqlite3
from typing import Any


def _latest_version(conn: sqlite3.Connection, version: str | None = None) -> str:
    if version:
        return version
    row = conn.execute("SELECT active_version FROM enterprise_config WHERE id = 1").fetchone()
    return str(row["active_version"]) if row else "v1.0"


def get_bottleneck_lines(conn: sqlite3.Connection, version: str | None = None) -> set[str]:
    """动态识别当前中台任意月度负荷超过 100% 的真实瓶颈产线集合（零硬编码 L4）。"""
    ver = _latest_version(conn, version)
    rows = conn.execute(
        """
        WITH line_dem AS (
            SELECT s.main_line AS line_code, fb.month_key,
                   SUM(fb.baseline_qty
                       + COALESCE((SELECT SUM(ei.delta_qty) FROM event_weekly_impacts ei WHERE ei.sku_id=fb.sku_id AND ei.week_start=fb.week_start AND ei.status='已采纳'), 0)
                   ) AS dem
            FROM forecast_baseline fb
            JOIN skus s ON s.sku_id = fb.sku_id
            WHERE fb.version = ? AND s.status != '停产'
            GROUP BY s.main_line, fb.month_key
        ),
        line_cap AS (
            SELECT line_code, month_key, SUM(effective_cap) AS cap
            FROM line_weekly_calendar
            GROUP BY line_code, month_key
        )
        SELECT d.line_code
        FROM line_dem d
        JOIN line_cap c ON c.line_code = d.line_code AND c.month_key = d.month_key
        WHERE c.cap > 0 AND (d.dem / c.cap) > 1.0
        GROUP BY d.line_code
        """,
        (ver,),
    ).fetchall()
    return {str(r["line_code"]) for r in rows}


def query_entity_graph(
    conn: sqlite3.Connection,
    *,
    entity_type: str,
    entity_id: str,
    version: str | None = None,
) -> dict[str, Any]:
    """按实体类型与编号做上下游全链路穿透检索，返回结构化关联事实与精简影响链。"""
    etype = entity_type.strip().lower()
    eid = entity_id.strip().upper()
    ver = _latest_version(conn, version)

    if etype in ("sku", "product"):
        return _graph_for_sku(conn, eid, ver)
    if etype in ("material", "mat", "bom"):
        return _graph_for_material(conn, eid)
    if etype in ("line", "production_line"):
        return _graph_for_line(conn, eid, ver)
    if etype in ("work_order", "mo"):
        return _graph_for_work_order(conn, eid)
    if etype in ("factory",):
        return _graph_for_factory(conn, eid, ver)
    raise ValueError(f"不支持的实体类型：{entity_type}（支持 sku / material / line / work_order / factory）")


def _graph_for_sku(conn: sqlite3.Connection, sku_id: str, version: str) -> dict[str, Any]:
    sku = conn.execute("SELECT * FROM skus WHERE sku_id = ?", (sku_id,)).fetchone()
    if sku is None:
        raise ValueError(f"未找到 SKU：{sku_id}")

    line = conn.execute("SELECT * FROM production_lines WHERE line_code = ?", (sku["main_line"],)).fetchone()
    factory = conn.execute("SELECT * FROM factories WHERE factory_code = ?", (sku["factory_code"],)).fetchone()
    inv = conn.execute("SELECT * FROM finished_goods_inventory WHERE sku_id = ?", (sku_id,)).fetchone()
    prof = conn.execute(
        "SELECT profile_version, review_status, human_verified, tags_json, ai_summary, manual_notes, risk_explanation "
        "FROM sku_profiles WHERE sku_id = ? ORDER BY profile_version DESC LIMIT 1",
        (sku_id,),
    ).fetchone()
    bom_rows = conn.execute(
        """
        SELECT b.material_id, b.material_name, b.usage_per_unit AS qty_per_unit, b.unit,
               m.supplier, m.lead_time_days,
               mi.on_hand AS on_hand_qty, mi.in_transit AS in_transit_qty, mi.status AS mat_status
        FROM bom_items b
        LEFT JOIN materials m ON m.material_id = b.material_id
        LEFT JOIN material_inventory mi ON mi.material_id = b.material_id
        WHERE b.sku_id = ?
        ORDER BY b.material_id
        """,
        (sku_id,),
    ).fetchall()
    ev_rows = conn.execute(
        "SELECT event_id, event_type, start_week, end_week, total_impact, status, reason "
        "FROM demand_events WHERE sku_id = ? ORDER BY created_at DESC LIMIT 8",
        (sku_id,),
    ).fetchall()
    wo_rows = conn.execute(
        "SELECT mo_id, line_code, plan_qty, due_date, priority, is_frozen, kitting_status, shortage_detail "
        "FROM work_orders WHERE sku_id = ? ORDER BY due_date",
        (sku_id,),
    ).fetchall()
    so_rows = conn.execute(
        "SELECT order_id, customer, channel, qty AS order_qty, due_date, status "
        "FROM sales_orders WHERE sku_id = ? ORDER BY due_date LIMIT 8",
        (sku_id,),
    ).fetchall()
    fc_total = conn.execute(
        """
        SELECT SUM(fb.baseline_qty) AS base_sum,
               SUM(fb.baseline_qty
                   + COALESCE((SELECT SUM(fc.delta_qty) FROM factor_contributions fc WHERE fc.sku_id=fb.sku_id AND fc.week_start=fb.week_start), 0)
                   + COALESCE((SELECT SUM(ei.delta_qty) FROM event_weekly_impacts ei WHERE ei.sku_id=fb.sku_id AND ei.week_start=fb.week_start AND ei.status='已采纳'), 0)
               ) AS curr_sum
        FROM forecast_baseline fb
        WHERE fb.version = ? AND fb.sku_id = ?
        """,
        (version, sku_id),
    ).fetchone()

    impact_chain: list[dict[str, Any]] = []
    if factory:
        impact_chain.append({
            "role": "所属工厂", "entity_type": "factory", "id": factory["factory_code"],
            "label": f"{factory['factory_code']} {factory['factory_name']}", "level": "neutral",
        })
    if line:
        bn_lines = get_bottleneck_lines(conn, version)
        is_bn = str(line["line_code"]) in bn_lines
        impact_chain.append({
            "role": "主产线", "entity_type": "line", "id": line["line_code"],
            "label": f"{line['line_code']} {line['line_name']} ({round(float(line['weekly_hours']) * float(line['net_rate']))}箱/周{' · 瓶颈' if is_bn else ''})",
            "level": "warn" if is_bn else "brand",
        })
    short_mats = [r for r in bom_rows if str(r["mat_status"] or "") in ("紧张", "缺料")]
    impact_chain.append({
        "role": "上游BOM物料", "entity_type": "material",
        "id": short_mats[0]["material_id"] if short_mats else (bom_rows[0]["material_id"] if bom_rows else ""),
        "label": f"{len(bom_rows)} 项物料（{len(short_mats)} 项紧张/缺料）",
        "level": "risk" if short_mats else "ok",
    })
    if inv:
        cov = float(inv["coverage_weeks"] or 0.0)
        impact_chain.append({
            "role": "成品库存", "entity_type": "inventory", "id": sku_id,
            "label": f"在库 {round(float(inv['on_hand'] or 0))} · 覆盖 {cov:.2f} 周",
            "level": "risk" if cov < 1.0 else "ok",
        })
    short_wos = [w for w in wo_rows if str(w["kitting_status"]) == "缺料"]
    impact_chain.append({
        "role": "关联工单", "entity_type": "work_order",
        "id": wo_rows[0]["mo_id"] if wo_rows else "",
        "label": f"{len(wo_rows)} 张工单（{len(short_wos)} 张缺料拦截）",
        "level": "risk" if short_wos else "brand",
    })
    adopted_evs = [e for e in ev_rows if str(e["status"]) == "已采纳"]
    pending_evs = [e for e in ev_rows if str(e["status"]) == "待审核"]
    impact_chain.append({
        "role": "业务事件", "entity_type": "event", "id": sku_id,
        "label": f"已采纳 {len(adopted_evs)} / 待审 {len(pending_evs)}",
        "level": "warn" if pending_evs else "ok",
    })

    return {
        "entity_type": "sku",
        "entity_id": sku_id,
        "center": dict(sku),
        "forecast_summary": {
            "version": version,
            "baseline_12w": round(float(fc_total["base_sum"] or 0.0), 1) if fc_total else 0.0,
            "current_12w": round(float(fc_total["curr_sum"] or 0.0), 1) if fc_total else 0.0,
        },
        "profile": dict(prof) if prof else None,
        "upstream": {
            "factory": dict(factory) if factory else None,
            "line": dict(line) if line else None,
            "bom_materials": [dict(r) for r in bom_rows],
        },
        "downstream": {
            "inventory": dict(inv) if inv else None,
            "events": [dict(r) for r in ev_rows],
            "work_orders": [dict(r) for r in wo_rows],
            "customer_orders": [dict(r) for r in so_rows],
        },
        "impact_chain": impact_chain,
    }


def _graph_for_material(conn: sqlite3.Connection, material_id: str) -> dict[str, Any]:
    mat = conn.execute(
        """
        SELECT m.*, mi.on_hand AS on_hand_qty, mi.in_transit AS in_transit_qty, mi.eta_date AS next_eta, mi.status AS inv_status
        FROM materials m
        LEFT JOIN material_inventory mi ON mi.material_id = m.material_id
        WHERE m.material_id = ?
        """,
        (material_id,),
    ).fetchone()
    if mat is None:
        raise ValueError(f"未找到物料：{material_id}")

    used_by = conn.execute(
        """
        SELECT b.sku_id, s.sku_name, s.category, s.main_line, b.usage_per_unit AS qty_per_unit
        FROM bom_items b
        JOIN skus s ON s.sku_id = b.sku_id
        WHERE b.material_id = ?
        ORDER BY b.sku_id
        """,
        (material_id,),
    ).fetchall()
    sku_ids = [str(r["sku_id"]) for r in used_by]

    affected_wos: list[dict[str, Any]] = []
    affected_orders: list[dict[str, Any]] = []
    if sku_ids:
        ph = ",".join("?" for _ in sku_ids)
        affected_wos = [
            dict(r)
            for r in conn.execute(
                f"SELECT mo_id, sku_id, sku_name, line_code, plan_qty, due_date, kitting_status, shortage_detail "
                f"FROM work_orders WHERE sku_id IN ({ph}) ORDER BY due_date",
                sku_ids,
            ).fetchall()
        ]
        affected_orders = [
            dict(r)
            for r in conn.execute(
                f"SELECT order_id, customer, sku_id, qty AS order_qty, due_date, status "
                f"FROM sales_orders WHERE sku_id IN ({ph}) ORDER BY due_date LIMIT 10",
                sku_ids,
            ).fetchall()
        ]

    blocked_wos = [w for w in affected_wos if w["kitting_status"] == "缺料"]
    impact_chain = [
        {
            "role": "物料主数据", "entity_type": "material", "id": material_id,
            "label": f"{material_id} {mat['material_name']}（供应商：{mat['supplier']}）",
            "level": "risk" if str(mat["inv_status"] or "") in ("缺料", "紧张") else "ok",
        },
        {
            "role": "下游受影响SKU", "entity_type": "sku", "id": sku_ids[0] if sku_ids else "",
            "label": f"{len(sku_ids)} 个商品：{', '.join(sku_ids[:4])}{'...' if len(sku_ids) > 4 else ''}",
            "level": "warn" if sku_ids else "neutral",
        },
        {
            "role": "受影响工单", "entity_type": "work_order",
            "id": blocked_wos[0]["mo_id"] if blocked_wos else (affected_wos[0]["mo_id"] if affected_wos else ""),
            "label": f"关联 {len(affected_wos)} 单（其中 {len(blocked_wos)} 单缺料拦截）",
            "level": "risk" if blocked_wos else "brand",
        },
        {
            "role": "波及客户订单", "entity_type": "customer_order", "id": "",
            "label": f"{len(affected_orders)} 张客户订单",
            "level": "warn" if (blocked_wos and affected_orders) else "neutral",
        },
    ]

    return {
        "entity_type": "material",
        "entity_id": material_id,
        "center": dict(mat),
        "upstream": {"supplier": mat["supplier"], "lead_time_days": mat["lead_time_days"], "moq": mat["moq"]},
        "downstream": {
            "skus": [dict(r) for r in used_by],
            "work_orders": affected_wos,
            "customer_orders": affected_orders,
        },
        "impact_chain": impact_chain,
    }


def _graph_for_line(conn: sqlite3.Connection, line_code: str, version: str) -> dict[str, Any]:
    line = conn.execute("SELECT * FROM production_lines WHERE line_code = ?", (line_code,)).fetchone()
    if line is None:
        raise ValueError(f"未找到产线：{line_code}")
    skus = [dict(r) for r in conn.execute("SELECT sku_id, sku_name, category, status FROM skus WHERE main_line = ? ORDER BY sku_id", (line_code,)).fetchall()]
    wos = [dict(r) for r in conn.execute("SELECT mo_id, sku_id, plan_qty, plan_hours, due_date, is_frozen, kitting_status FROM work_orders WHERE line_code = ? ORDER BY due_date", (line_code,)).fetchall()]
    downs = [dict(r) for r in conn.execute("SELECT down_type, start_date, end_date, impact_h, reason FROM downtime_events WHERE line_code = ? ORDER BY start_date", (line_code,)).fetchall()]
    cap_per_wk = round(float(line["weekly_hours"]) * float(line["net_rate"]), 1)

    impact_chain = [
        {"role": "产线", "entity_type": "line", "id": line_code, "label": f"{line_code} {line['line_name']}（周有效产能 {cap_per_wk} 箱）", "level": "brand"},
        {"role": "承载SKU", "entity_type": "sku", "id": skus[0]["sku_id"] if skus else "", "label": f"{len(skus)} 个商品", "level": "neutral"},
        {"role": "本周排产工单", "entity_type": "work_order", "id": wos[0]["mo_id"] if wos else "", "label": f"{len(wos)} 张工单（冻结 {sum(1 for w in wos if w['is_frozen'])} 单）", "level": "warn" if len(wos) >= 4 else "ok"},
        {"role": "计划停机窗口", "entity_type": "downtime", "id": line_code, "label": f"{len(downs)} 次停机记录", "level": "warn" if downs else "ok"},
    ]
    return {
        "entity_type": "line",
        "entity_id": line_code,
        "center": {**dict(line), "effective_weekly_cap": cap_per_wk, "version": version},
        "upstream": {"downtime_events": downs},
        "downstream": {"skus": skus, "work_orders": wos},
        "impact_chain": impact_chain,
    }


def _graph_for_work_order(conn: sqlite3.Connection, mo_id: str) -> dict[str, Any]:
    wo = conn.execute("SELECT * FROM work_orders WHERE mo_id = ?", (mo_id,)).fetchone()
    if wo is None:
        raise ValueError(f"未找到工单：{mo_id}")
    sku_graph = _graph_for_sku(conn, str(wo["sku_id"]), _latest_version(conn))
    impact_chain = [
        {
            "role": "工单", "entity_type": "work_order", "id": mo_id,
            "label": f"{mo_id} · {wo['sku_id']} ({round(float(wo['plan_qty']))} 箱 · 交期 {wo['due_date']})",
            "level": "risk" if wo["kitting_status"] == "缺料" else ("warn" if wo["is_frozen"] else "ok"),
        },
        *sku_graph["impact_chain"][:4],
    ]
    return {
        "entity_type": "work_order",
        "entity_id": mo_id,
        "center": dict(wo),
        "upstream": sku_graph["upstream"],
        "downstream": {"sku_profile": sku_graph["profile"]},
        "impact_chain": impact_chain,
    }


def _graph_for_factory(conn: sqlite3.Connection, factory_code: str, version: str) -> dict[str, Any]:
    fac = conn.execute("SELECT * FROM factories WHERE factory_code = ?", (factory_code,)).fetchone()
    if fac is None:
        raise ValueError(f"未找到工厂：{factory_code}")
    lines = [dict(r) for r in conn.execute("SELECT line_code, line_name, category, weekly_hours, net_rate FROM production_lines WHERE factory_code = ? ORDER BY line_code", (factory_code,)).fetchall()]
    sku_cnt = int(conn.execute("SELECT COUNT(*) c FROM skus WHERE factory_code = ?", (factory_code,)).fetchone()["c"])
    wo_cnt = int(conn.execute("SELECT COUNT(*) c FROM work_orders WHERE factory_code = ?", (factory_code,)).fetchone()["c"])
    return {
        "entity_type": "factory",
        "entity_id": factory_code,
        "center": dict(fac),
        "upstream": {},
        "downstream": {"lines": lines, "sku_count": sku_cnt, "work_order_count": wo_cnt, "version": version},
        "impact_chain": [
            {"role": "工厂", "entity_type": "factory", "id": factory_code, "label": f"{factory_code} {fac['factory_name']}", "level": "brand"},
            {"role": "下辖产线", "entity_type": "line", "id": lines[0]["line_code"] if lines else "", "label": f"{len(lines)} 条产线", "level": "neutral"},
            {"role": "负责商品/工单", "entity_type": "sku", "id": "", "label": f"{sku_cnt} 个 SKU · {wo_cnt} 张工单", "level": "ok"},
        ],
    }


def query_flexible_metrics(
    conn: sqlite3.Connection,
    *,
    metric: str,
    sku_id: str | None = None,
    month: str | None = None,
    category: str | None = None,
    factory: str = "all",
    version: str | None = None,
) -> dict[str, Any]:
    """灵活中台指标聚合引擎：支持看板上没直接画出的任意维度切片，并返回可直接渲染的 chart_spec。"""
    ver = _latest_version(conn, version)
    m = metric.strip().lower()

    if m == "sku_forecast_series":
        from backend.app.db.repositories import master_repo as _mr
        target_sku = (sku_id or _mr.get_default_sku_id(conn)).upper()
        sku = conn.execute("SELECT sku_id, sku_name, unit, category, main_line FROM skus WHERE sku_id = ?", (target_sku,)).fetchone()
        if sku is None:
            raise ValueError(f"未找到 SKU：{target_sku}")
        rows = conn.execute(
            """
            SELECT fb.week_start, fb.month_key, fb.baseline_qty, fb.ci_lower, fb.ci_upper,
                   COALESCE((SELECT SUM(fc.delta_qty) FROM factor_contributions fc WHERE fc.sku_id=fb.sku_id AND fc.week_start=fb.week_start), 0) AS factor_delta,
                   COALESCE((SELECT SUM(ei.delta_qty) FROM event_weekly_impacts ei WHERE ei.sku_id=fb.sku_id AND ei.week_start=fb.week_start AND ei.status='已采纳'), 0) AS event_delta
            FROM forecast_baseline fb
            WHERE fb.version = ? AND fb.sku_id = ?
              AND (? IS NULL OR ? = '' OR fb.month_key = ?)
            ORDER BY fb.week_start
            """,
            (ver, target_sku, month, month, month),
        ).fetchall()
        series = []
        for r in rows:
            base = round(float(r["baseline_qty"] or 0.0), 1)
            f_d = round(float(r["factor_delta"] or 0.0), 1)
            e_d = round(float(r["event_delta"] or 0.0), 1)
            curr = round(max(0.0, base + f_d + e_d), 1)
            series.append({
                "label": str(r["week_start"])[5:],
                "week_start": str(r["week_start"]),
                "month_key": str(r["month_key"]),
                "baseline": base,
                "current": curr,
                "factor_delta": f_d,
                "event_delta": e_d,
            })
        title_scope = f"{month} 月" if month else "未来 12 周"
        return {
            "metric": m,
            "sku_id": target_sku,
            "sku_name": str(sku["sku_name"]),
            "unit": str(sku["unit"]),
            "month": month or "all",
            "total_baseline": round(sum(x["baseline"] for x in series), 1),
            "total_current": round(sum(x["current"] for x in series), 1),
            "total_event_delta": round(sum(x["event_delta"] for x in series), 1),
            "rows": series,
            "chart_spec": {
                "type": "line",
                "title": f"{target_sku} {sku['sku_name']} · {title_scope}预测走势（{sku['unit']}）",
                "xKey": "label",
                "unit": str(sku["unit"]),
                "series": [
                    {"key": "baseline", "name": "统计基线", "color": "#2563eb", "dashed": True},
                    {"key": "current", "name": "当前调整预测", "color": "#6d28d9"},
                ],
                "data": series,
            },
        }

    if m == "category_monthly_demand":
        rows = conn.execute(
            """
            SELECT s.category, fb.month_key,
                   SUM(fb.baseline_qty) AS base_qty,
                   SUM(fb.baseline_qty
                       + COALESCE((SELECT SUM(fc.delta_qty) FROM factor_contributions fc WHERE fc.sku_id=fb.sku_id AND fc.week_start=fb.week_start), 0)
                       + COALESCE((SELECT SUM(ei.delta_qty) FROM event_weekly_impacts ei WHERE ei.sku_id=fb.sku_id AND ei.week_start=fb.week_start AND ei.status='已采纳'), 0)
                   ) AS curr_qty
            FROM forecast_baseline fb
            JOIN skus s ON s.sku_id = fb.sku_id
            WHERE fb.version = ?
              AND (? = 'all' OR s.factory_code = ?)
              AND (? IS NULL OR ? = '' OR fb.month_key = ?)
              AND (? IS NULL OR ? = '' OR s.category = ?)
            GROUP BY s.category, fb.month_key
            ORDER BY fb.month_key, curr_qty DESC
            """,
            (ver, factory, factory, month, month, month, category, category, category),
        ).fetchall()
        data_rows = [
            {
                "label": f"{r['category']} ({str(r['month_key'])[5:]}月)" if not month else str(r["category"]),
                "category": str(r["category"]),
                "month_key": str(r["month_key"]),
                "baseline": round(float(r["base_qty"] or 0.0), 0),
                "current": round(float(r["curr_qty"] or 0.0), 0),
            }
            for r in rows
        ]
        return {
            "metric": m,
            "month": month or "all",
            "rows": data_rows,
            "chart_spec": {
                "type": "bar",
                "title": f"各品类预测需求对比（{month or '未来3个月'} · 件）",
                "xKey": "label",
                "unit": "件",
                "series": [
                    {"key": "baseline", "name": "统计基线", "color": "#94a3b8"},
                    {"key": "current", "name": "当前预测", "color": "#2563eb"},
                ],
                "data": data_rows,
            },
        }

    if m == "channel_demand_breakdown":
        rows = conn.execute(
            """
            SELECT s.main_channel AS channel,
                   COUNT(DISTINCT s.sku_id) AS sku_cnt,
                   SUM(fb.baseline_qty
                       + COALESCE((SELECT SUM(fc.delta_qty) FROM factor_contributions fc WHERE fc.sku_id=fb.sku_id AND fc.week_start=fb.week_start), 0)
                       + COALESCE((SELECT SUM(ei.delta_qty) FROM event_weekly_impacts ei WHERE ei.sku_id=fb.sku_id AND ei.week_start=fb.week_start AND ei.status='已采纳'), 0)
                   ) AS curr_qty
            FROM forecast_baseline fb
            JOIN skus s ON s.sku_id = fb.sku_id
            WHERE fb.version = ?
              AND (? = 'all' OR s.factory_code = ?)
              AND (? IS NULL OR ? = '' OR fb.month_key = ?)
            GROUP BY s.main_channel
            ORDER BY curr_qty DESC
            """,
            (ver, factory, factory, month, month, month),
        ).fetchall()
        data_rows = [
            {"label": str(r["channel"] or "未分渠道"), "sku_cnt": int(r["sku_cnt"]), "current": round(float(r["curr_qty"] or 0.0), 0)}
            for r in rows
        ]
        return {
            "metric": m,
            "rows": data_rows,
            "chart_spec": {
                "type": "bar",
                "title": f"按主渠道预测需求分布（{month or '未来12周'} · 件）",
                "xKey": "label",
                "unit": "件",
                "series": [{"key": "current", "name": "预测需求", "color": "#2563eb"}],
                "data": data_rows,
            },
        }

    if m == "inventory_coverage_rank":
        rows = conn.execute(
            """
            SELECT i.sku_id, s.sku_name, i.on_hand AS on_hand_qty, i.safety_stock, i.coverage_weeks
            FROM finished_goods_inventory i
            JOIN skus s ON s.sku_id = i.sku_id
            WHERE (? = 'all' OR s.factory_code = ?) AND s.status != '停产'
            ORDER BY i.coverage_weeks ASC
            """,
            (factory, factory),
        ).fetchall()
        data_rows = [
            {
                "label": str(r["sku_id"]),
                "sku_name": str(r["sku_name"]),
                "on_hand": round(float(r["on_hand_qty"] or 0.0), 0),
                "coverage_weeks": round(float(r["coverage_weeks"] or 0.0), 2),
            }
            for r in rows
        ]
        return {
            "metric": m,
            "rows": data_rows,
            "chart_spec": {
                "type": "bar",
                "title": "各在售 SKU 成品库存覆盖周数（低库存预警排序）",
                "xKey": "label",
                "unit": "周",
                "series": [{"key": "coverage_weeks", "name": "库存覆盖周数", "color": "#d97706"}],
                "data": data_rows,
            },
        }

    raise ValueError(f"不支持的指标类型：{metric}")
