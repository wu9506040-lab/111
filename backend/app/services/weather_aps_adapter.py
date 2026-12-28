"""天气中心面向 APS 排程概览与沙箱事件篮子的适配模块（无反向依赖）。"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Callable


def get_aps_weather_analysis_impl(
    conn: Any,
    *,
    factory: str | None = None,
    start_date: str = "",
    horizon_days: int = 14,
    ensure_tables_fn: Callable[[Any], None],
    parse_date_fn: Callable[..., Any],
    today_fn: Callable[[], Any],
    round_fn: Callable[..., float],
) -> dict[str, Any]:
    """APS 概览附带的天气风险摘要（纯读缓存，不触发外部请求）。"""
    try:
        ensure_tables_fn(conn)
        ent = conn.execute("SELECT active_version FROM enterprise_config WHERE id = 1").fetchone()
        ver = str(ent["active_version"]) if ent is not None else ""
        start_d = parse_date_fn(start_date, today_fn())
        end_d = start_d + timedelta(days=max(1, int(horizon_days or 14)) - 1)
        weeks: list[str] = []
        cursor = start_d - timedelta(days=start_d.weekday())
        while cursor <= end_d:
            weeks.append(cursor.isoformat())
            cursor += timedelta(days=7)
        if not weeks:
            return {"available": False, "notes": [], "source_status": "unavailable"}
        fac_clause = ""
        params: list[Any] = [ver]
        if factory and str(factory).lower() != "all":
            fac_clause = " AND factory_code = ?"
            params.append(str(factory).upper())
        marks = ",".join("?" for _ in weeks)
        rows = conn.execute(
            f"""
            SELECT category, SUM(delta_qty) AS delta_qty, AVG(uplift_pct) AS uplift_pct,
                   AVG(week_max_temp) AS max_temp, MIN(week_min_temp) AS min_temp, SUM(precip_mm) AS precip_mm,
                   SUM(rain_days) AS rain_days, MAX(data_kind) AS data_kind
            FROM weather_demand_adjustments
            WHERE version = ?{fac_clause} AND week_start IN ({marks})
            GROUP BY category
            """,
            (*params, *weeks),
        ).fetchall()
        if not rows:
            return {"available": False, "version": ver, "weeks": weeks, "source_status": "unavailable", "notes": [], "category_impacts": []}
        impacts = [
            {
                "category": str(r["category"]),
                "delta_qty": round(float(r["delta_qty"] or 0.0), 1),
                "uplift_pct": round(float(r["uplift_pct"] or 0.0), 2),
                "max_temp": round_fn(r["max_temp"], 1),
                "min_temp": round_fn(r["min_temp"], 1),
                "precip_mm": round_fn(r["precip_mm"], 1),
                "rain_days": int(r["rain_days"] or 0),
                "data_kind": str(r["data_kind"] or ""),
            }
            for r in rows
            if abs(float(r["delta_qty"] or 0.0)) >= 1.0
        ]
        impacts.sort(key=lambda x: -abs(x["delta_qty"]))
        total = round(sum(x["delta_qty"] for x in impacts), 1)
        notes = []
        if impacts:
            top = impacts[0]
            notes.append(f"天气因子已计入 APS 需求口径：{top['category']}未来两周需求修正 {top['delta_qty']:+.0f} 箱（{top['uplift_pct']:+.1f}%），净需求与产能负荷按修正后结果计算。")
        min_temp = min((float(r["min_temp"] or 99) for r in rows), default=99)
        max_temp = max((float(r["max_temp"] or 0) for r in rows), default=0)
        rain_days = max((int(r["rain_days"] or 0) for r in rows), default=0)
        if min_temp <= 8.0:
            notes.append(f"低温风险：窗口内最低温 {min_temp:.0f}°C，饮料动销承压，建议控制成品库存与冷链发运节奏。")
        if max_temp >= 28.0:
            notes.append(f"高温机会：窗口内最高温 {max_temp:.0f}°C，饮料/冲调需求上修，需关注瓶颈线加班与备料。")
        if rain_days >= 2:
            notes.append(f"降水扰动：窗口内 ≥10mm 降雨 {rain_days} 天，礼赠/烘焙线下动销与配送效率可能下降。")
        return {
            "available": bool(impacts),
            "version": ver,
            "weeks": weeks,
            "source_status": "live",
            "total_delta_qty": total,
            "category_impacts": impacts,
            "notes": notes,
        }
    except Exception:
        return {"available": False, "notes": [], "source_status": "unavailable"}


def weather_preset_for_sandbox_impl(
    conn: Any,
    *,
    location: str,
    start_date: str,
    end_date: str,
    force: bool = False,
    query_weather_fn: Callable[..., dict[str, Any]],
    compute_uplift_fn: Callable[..., tuple[float, str]],
    weather_cats: tuple[str, ...],
    default_cats: tuple[str, ...],
) -> dict[str, Any]:
    """根据查询到的天气生成事件篮子条目（含原始输入、来源引用、结构化解析结果）。"""
    q = query_weather_fn(conn, location=location, start_date=start_date, end_date=end_date, force=force)
    s = q.get("summary") or {}
    loc_disp = (q.get("location") or {}).get("display_name") or (q.get("location") or {}).get("name") or location
    kind_label = q.get("data_kind_label") or q.get("data_kind") or ""
    raw_input = (
        f"天气信号｜{loc_disp} {q.get('start_date')} ~ {q.get('end_date')}："
        f"平均气温 {s.get('avg_temp', 0):.1f}°C（最高 {s.get('avg_max', 0):.1f}°C / 最低 {s.get('avg_min', 0):.1f}°C），"
        f"累计降水 {s.get('total_precip', 0):.1f}mm（≥10mm 降雨 {s.get('rain_days', 0)} 天），"
        f"数据性质：{kind_label}（来源：Open-Meteo）"
    )
    tmax, tmin = float(s.get("avg_max") or 0.0), float(s.get("avg_min") or 0.0)
    precip, rain_days = float(s.get("total_precip") or 0.0), int(s.get("rain_days") or 0)
    effects: list[tuple[str, float, str]] = []
    for cat in weather_cats:
        up, note = compute_uplift_fn(cat, tmax=tmax, tmin=tmin, precip_mm=precip, rain_days=rain_days)
        if abs(up) > 0.05:
            effects.append((cat, up, note))
    effects.sort(key=lambda x: -abs(x[1]))
    warnings: list[str] = []
    if effects:
        cat, up, note = effects[0]
        params = {
            "factor_type": "weather",
            "scope_type": "category",
            "categories": [cat],
            "pct": round(up, 1),
            "weeks_count": min(4, max(1, (datetime.strptime(q.get("end_date"), "%Y-%m-%d").date() - datetime.strptime(q.get("start_date"), "%Y-%m-%d").date()).days // 7 + 1)),
            "location": loc_disp,
            "start_date": q.get("start_date"),
            "end_date": q.get("end_date"),
            "data_kind": q.get("data_kind"),
        }
        factor_label = f"{cat}需求 {up:+.1f}%（天气驱动）"
        summary = f"{cat} · {params['weeks_count']} 周 · {up:+.1f}% · {loc_disp}"
        basis = f"天气规则：{note}（{s.get('avg_temp', 0):.1f}°C / 降水 {precip:.1f}mm）"
        if len(effects) > 1:
            others = "；".join(f"{c} {u:+.1f}%" for c, u, _ in effects[1:3])
            warnings.append(f"同时触发其他品类影响：{others}，可在编辑中改为全盘或调整品类")
    else:
        params = {
            "factor_type": "weather",
            "scope_type": "category",
            "categories": list(default_cats),
            "pct": 0.0,
            "weeks_count": 1,
            "location": loc_disp,
            "start_date": q.get("start_date"),
            "end_date": q.get("end_date"),
            "data_kind": q.get("data_kind"),
        }
        factor_label = "天气冲击中性（0.0%）"
        summary = f"天气处于舒适区间，未触发品类敏感阈值 · {loc_disp}"
        basis = f"天气规则：平均 {s.get('avg_temp', 0):.1f}°C、降水 {precip:.1f}mm，未达到饮料/冲调/烘焙敏感阈值；可手动设定幅度做压力测试"
        warnings.append("当前天气未触发自动阈值，带入后影响为 0%，可编辑幅度后再推演")
    if q.get("data_kind") in ("fallback_climate", "mixed_fallback") or q.get("data_kind") == "unavailable":
        warnings.append("该日期为离线季节估算数据，仅作参考，不代表真实逐日预报")
    return {
        "raw_input": raw_input,
        "source_type": "weather",
        "source_ref": {
            "location": loc_disp,
            "latitude": (q.get("location") or {}).get("latitude"),
            "longitude": (q.get("location") or {}).get("longitude"),
            "start_date": q.get("start_date"),
            "end_date": q.get("end_date"),
            "data_kind": q.get("data_kind"),
            "data_kind_label": kind_label,
            "source_name": "Open-Meteo",
            "source_status": (q.get("source") or {}).get("status"),
            "source_url": "https://open-meteo.com/",
        },
        "preset": {
            "factor_type": "weather",
            "factor_label": factor_label,
            "summary": summary,
            "params": params,
            "interpretation_basis": basis,
            "confidence": 0.78 if q.get("data_kind") not in ("fallback_climate", "mixed_fallback") else 0.4,
            "warnings": warnings,
        },
    }


import threading as _w_threading
import time as _w_time

_WEATHER_CB_LOCK = _w_threading.Lock()
_WEATHER_CB_FAILS = 0
_WEATHER_CB_OPEN_UNTIL = 0.0


def weather_cb_is_open() -> bool:
    with _WEATHER_CB_LOCK:
        return _w_time.monotonic() < _WEATHER_CB_OPEN_UNTIL


def weather_cb_record(ok_flag: bool) -> None:
    global _WEATHER_CB_FAILS, _WEATHER_CB_OPEN_UNTIL
    with _WEATHER_CB_LOCK:
        if ok_flag:
            _WEATHER_CB_FAILS = 0
            _WEATHER_CB_OPEN_UNTIL = 0.0
        else:
            _WEATHER_CB_FAILS += 1
            if _WEATHER_CB_FAILS >= 3:
                _WEATHER_CB_OPEN_UNTIL = _w_time.monotonic() + 120.0
