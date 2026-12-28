"""APS 计划周日历、滚动排程视界与工单节拍归一化模块（从 aps.py 拆分）。"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any
import logging
_LOG = logging.getLogger(__name__)

WEEKDAY_CN = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")

def _resolve_plan_week_start(conn: sqlite3.Connection) -> date:
    """动态推导当前排产计划周的周一日期，优先读取 enterprise_config.as_of_date 或最早日历周。"""
    ent = conn.execute("SELECT as_of_date FROM enterprise_config WHERE id = 1").fetchone()
    if ent and ent["as_of_date"]:
        try:
            d = date.fromisoformat(str(ent["as_of_date"])[:10])
            return d - timedelta(days=d.weekday())
        except ValueError as _exc:
            _LOG.debug("ignored non-fatal error in services/aps_calendar.py:18: %s", _exc)
    cal = conn.execute("SELECT MIN(week_start) AS ws FROM line_weekly_calendar").fetchone()
    if cal and cal["ws"]:
        try:
            d = date.fromisoformat(str(cal["ws"])[:10])
            return d - timedelta(days=d.weekday())
        except ValueError as _exc:
            _LOG.debug("ignored non-fatal error in services/aps_calendar.py:25: %s", _exc)
    today = date.today()
    return today - timedelta(days=today.weekday())


def _build_day_labels(week_start: date, horizon_days: int = 7) -> list[tuple[str, str]]:
    h = max(3, min(90, int(horizon_days)))
    out: list[tuple[str, str]] = []
    for i in range(h):
        cur = week_start + timedelta(days=i)
        wd = WEEKDAY_CN[cur.weekday()]
        if h <= 14:
            prefix = "下" if i >= 7 else ""
            lbl = f"{prefix}{wd}"
        else:
            lbl = wd
        out.append((lbl, cur.isoformat()))
    return out


def _resolve_effective_horizon(
    week_start: date,
    horizon_days: int | None,
    end_date: str | None,
    fallback_horizon: int = 7,
) -> int:
    """结合 start_date / end_date / horizon_days 自动推算实际视界天数（3~60 天，无 end_date 时兼容 3~90 天）。"""
    if end_date:
        try:
            end_dt = date.fromisoformat(str(end_date).strip()[:10])
            span = (end_dt - week_start).days + 1
            return max(3, min(60, int(span)))
        except ValueError as _exc:
            _LOG.debug("ignored non-fatal error in services/aps_calendar.py:58: %s", _exc)
    raw = horizon_days if horizon_days is not None else fallback_horizon
    return max(3, min(90, int(raw)))


def _normalize_wo_rates_and_hours(
    conn: sqlite3.Connection,
    work_orders: list[dict[str, Any]],
    lines: dict[str, dict[str, Any]],
) -> None:
    """V10 A-01: 严格统一工单节拍与工时，优先按 sku_line_rates / routing_operations 重算 plan_hours = round(plan_qty / net_rate, 2)。"""
    from backend.app.db.adapter import safe_execute_optional

    sku_line_rate_map: dict[tuple[str, str], tuple[float, float, str]] = {}
    sl_cur = safe_execute_optional(conn, "SELECT * FROM sku_line_rates")
    if sl_cur is not None:
        for r in sl_cur.fetchall():
            rd = dict(r)
            if "is_enabled" in rd and int(rd.get("is_enabled") if rd.get("is_enabled") is not None else 1) == 0:
                continue
            sid = str(rd.get("sku_id") or "")
            lc = str(rd.get("line_code") or "")
            nr = float(rd.get("net_rate") or 0.0)
            ef = float(rd.get("eff_factor") or 1.0)
            upd = str(rd.get("updated_at") or "").strip()
            if sid and lc and nr > 0:
                sku_line_rate_map[(sid, lc)] = (nr, ef, upd)

    # 同 SKU×产线若配置多道工序，有效节拍取瓶颈工序（min std_rate），避免被较快前道拉高节拍
    route_rate_by_sku_line: dict[tuple[str, str], float] = {}
    route_min_rate_by_sku: dict[str, float] = {}
    r_cur = safe_execute_optional(conn, "SELECT sku_id, line_code, std_rate FROM routing_operations ORDER BY sku_id, op_seq ASC")
    if r_cur is not None:
        for r in r_cur.fetchall():
            sid = str(r["sku_id"] or "")
            lc = str(r["line_code"] or "")
            sr = float(r["std_rate"] or 0.0)
            if sid and sr > 0:
                if lc:
                    prev = route_rate_by_sku_line.get((sid, lc))
                    route_rate_by_sku_line[(sid, lc)] = sr if prev is None else min(prev, sr)
                prev_sku = route_min_rate_by_sku.get(sid)
                route_min_rate_by_sku[sid] = sr if prev_sku is None else min(prev_sku, sr)

    for w in work_orders:
        sid = str(w.get("sku_id") or "")
        lc = str(w.get("line_code") or "")
        qty = float(w.get("plan_qty") or 0.0)
        line_nr = float((lines.get(lc) or {}).get("net_rate") or 0.0)
        eff_rate = 0.0
        wo_nr = float(w.get("net_rate") or 0.0)
        sl_hit = sku_line_rate_map.get((sid, lc))
        if sl_hit is not None:
            nr, ef, upd = sl_hit
            # 若为产线日产能调速（work_orders.net_rate 已被同步为最新 line_nr）或未手工覆写节拍，按 line_nr * eff_factor 同步缩放
            if line_nr > 0 and ef > 0 and (not upd or abs(wo_nr - line_nr) < 0.25):
                eff_rate = round(line_nr * ef, 2)
            else:
                eff_rate = nr
        if eff_rate <= 0:
            r_rate = route_rate_by_sku_line.get((sid, lc))
            # 若产线日产能被调速且 wo_nr 已同步为最新 line_nr，不让静态旧 routing_operations.std_rate 盖掉调速结果
            if line_nr > 0 and abs(wo_nr - line_nr) < 0.25 and (r_rate is None or abs(line_nr - r_rate) > 0.5):
                eff_rate = line_nr
            else:
                eff_rate = (
                    r_rate
                    or line_nr
                    or route_min_rate_by_sku.get(sid)
                    or wo_nr
                )
        if eff_rate > 0:
            w["net_rate"] = round(eff_rate, 2)
            if qty > 0:
                w["plan_hours"] = round(max(0.25, qty / eff_rate), 2)


