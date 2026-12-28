"""管理层驾驶舱辅助函数、时间窗解析、异常处置记录与区间裁剪（从 cockpit.py 抽离，零循环导入）。"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from datetime import date, timedelta
from typing import Any

from backend.app.db.connection import now_iso
from backend.app.services.aps_pegging import build_work_order_breakdown

_LOG = logging.getLogger(__name__)


def _monday(raw: str) -> str:
    try:
        d = date.fromisoformat(raw[:10])
    except ValueError:
        return raw[:10]
    return (d - timedelta(days=d.weekday())).isoformat()


def _kv_float(conn: sqlite3.Connection, key: str, fallback: float) -> float:
    row = conn.execute("SELECT val FROM system_kv WHERE k = ?", (key,)).fetchone()
    try:
        return float(row["val"]) if row and row["val"] is not None else fallback
    except (TypeError, ValueError):
        return fallback


def _compact_money(val: float) -> str:
    if abs(val) >= 1e8:
        return f"{val / 1e8:.2f} 亿元"
    if abs(val) >= 1e4:
        return f"{val / 1e4:.1f} 万元"
    return f"{val:,.0f} 元"


def _classify_region_from_location(location: str) -> str:
    """从工厂地理描述（如 '广东省佛山市'、'江苏省苏州市'）推断所属大区（数据驱动，不写死厂名）。"""
    loc = str(location or "").strip()
    if not loc:
        return ""
    rules = (
        ("华南", ("广东", "广西", "海南", "深圳", "广州", "东莞", "佛山", "珠海", "惠州", "中山", "南宁", "海口")),
        ("华东", ("江苏", "浙江", "上海", "安徽", "福建", "江西", "苏州", "无锡", "杭州", "宁波", "嘉兴", "南京", "合肥", "厦门", "福州")),
        ("华北", ("北京", "天津", "河北", "山西", "内蒙古", "山东", "石家庄", "太原", "济南", "青岛")),
        ("东北", ("辽宁", "吉林", "黑龙江", "沈阳", "大连", "长春", "哈尔滨")),
        ("西南", ("四川", "重庆", "云南", "贵州", "西藏", "成都", "昆明", "贵阳")),
        ("华中", ("湖北", "湖南", "河南", "武汉", "长沙", "郑州")),
        ("西北", ("陕西", "甘肃", "青海", "宁夏", "新疆", "西安", "兰州", "乌鲁木齐")),
    )
    for region, tokens in rules:
        if any(tok in loc for tok in tokens):
            return region
    return ""


def _resolve_factory_warehouses(conn: sqlite3.Connection, factory: str) -> list[dict[str, Any]]:
    """解析指定工厂的供货拓扑分仓列表（优先读取 system_kv 覆盖，否则按工厂所在大区匹配活跃仓）。"""
    all_whs = [
        dict(r)
        for r in conn.execute(
            "SELECT warehouse_code, warehouse_name, COALESCE(region, '') AS region, COALESCE(role, '') AS role "
            "FROM warehouses WHERE COALESCE(is_active, 1) = 1 ORDER BY warehouse_code"
        ).fetchall()
    ]
    fac = str(factory or "all").strip()
    if fac == "all" or not all_whs:
        return all_whs

    # 1) 优先支持企业显式配置 factory_warehouse_topology（system_kv JSON: {"FAC_A": ["WH-1", ...]}）
    try:
        kv_row = conn.execute("SELECT val FROM system_kv WHERE k = 'factory_warehouse_topology'").fetchone()
        if kv_row and kv_row["val"]:
            topo = json.loads(str(kv_row["val"]))
            if isinstance(topo, dict) and isinstance(topo.get(fac), list):
                allowed = {str(x).strip().upper() for x in topo[fac] if str(x).strip()}
                matched_kv = [w for w in all_whs if str(w["warehouse_code"]).upper() in allowed]
                if matched_kv:
                    return matched_kv
    except Exception as exc:
        _LOG.debug("factory_warehouse_topology kv read skipped: %s", exc)

    # 2) 按工厂所在地匹配同大区仓 + 同编码仓（WH-{factory_code}）
    fac_row = conn.execute(
        "SELECT factory_code, COALESCE(location, '') AS location FROM factories WHERE factory_code = ?",
        (fac,),
    ).fetchone()
    fac_region = _classify_region_from_location(str(fac_row["location"]) if fac_row else "")
    matched = [
        w for w in all_whs
        if (fac_region and str(w.get("region") or "").strip() == fac_region)
        or str(w["warehouse_code"]).upper() == f"WH-{fac.upper()}"
    ]
    if matched:
        return matched

    # 3) 兜底：若为全新/自定义企业无大区匹配，仅返回实际持有该厂 SKU 库存的活跃仓
    held = {
        str(r["warehouse_code"])
        for r in conn.execute(
            """
            SELECT DISTINCT ws.warehouse_code
            FROM warehouse_sku_stock ws
            JOIN skus s ON s.sku_id = ws.sku_id
            WHERE s.factory_code = ? AND COALESCE(ws.on_hand, 0) > 0
            """,
            (fac,),
        ).fetchall()
    }
    return [w for w in all_whs if str(w["warehouse_code"]) in held] or all_whs


def _anchor_monday(conn: sqlite3.Connection) -> date:
    """读取企业基准日（enterprise_config.as_of_date）作为滚动时间轴预测起点，避免跳周。"""
    row = conn.execute("SELECT as_of_date FROM enterprise_config WHERE id = 1").fetchone()
    if row and row["as_of_date"]:
        try:
            d = date.fromisoformat(str(row["as_of_date"])[:10])
            return d - timedelta(days=d.weekday())
        except ValueError as _exc:
            _LOG.debug("ignored non-fatal error in services/cockpit_helpers.py:125: %s", _exc)
    from backend.app.db.connection import get_as_of_date_obj

    today = get_as_of_date_obj(conn)
    return today - timedelta(days=today.weekday())


def _resolve_window_split(horizon_weeks: int) -> tuple[int, int]:
    """将滚动窗口总周数映射为 (历史周数, 未来周数)，默认支持 2年(52+52)、1个月/2个月/3个月/半年/一年 档位并向后兼容旧档位。"""
    h = max(4, min(104, int(horizon_weeks)))
    if h == 6:
        return 2, 4   # 未来 1 个月
    if h == 8:
        return 2, 6   # 兼容旧 8 周档
    if h == 12:
        return 4, 8   # 近 3 个月（4周实绩+8周计划）
    if h == 16:
        return 4, 12  # 兼容旧 16 周档
    if h == 17:
        return 4, 13  # 未来 3 个月（1 季）
    if h == 34:
        return 8, 26  # 未来半年
    if h == 64:
        return 12, 52 # 未来一年
    if h == 104:
        return 52, 52 # 历史 1 年 + 预测 1 年（合计 2 年 / 24 个月）
    if h > 64:
        return min(52, h - 52), 52
    hist_n = 2 if h <= 8 else (8 if h >= 30 and h < 56 else (12 if h >= 56 else 4))
    return hist_n, max(4, min(52, h - hist_n))


def _resolve_custom_weeks(
    anchor_dt: date,
    hist_n: int,
    future_n: int,
    start_date: str | None,
    end_date: str | None,
) -> tuple[list[str], list[str], bool, str, str]:
    """解析任意起止日期为连续周一序列，并按 anchor_dt 切分为历史周与未来预测周。"""
    default_start = anchor_dt - timedelta(days=7 * hist_n)
    default_end = anchor_dt + timedelta(days=7 * max(0, future_n - 1))
    if not start_date and not end_date:
        hist_wks = [(anchor_dt - timedelta(days=7 * i)).isoformat() for i in range(hist_n, 0, -1)]
        fut_wks = [(anchor_dt + timedelta(days=7 * i)).isoformat() for i in range(future_n)]
        return hist_wks, fut_wks, False, "", ""

    def _parse_mon(raw: str | None, fallback: date) -> date:
        if not raw:
            return fallback
        try:
            d = date.fromisoformat(str(raw)[:10])
            return d - timedelta(days=d.weekday())
        except ValueError:
            return fallback

    sd_dt = _parse_mon(start_date, default_start)
    ed_dt = _parse_mon(end_date, default_end)
    if ed_dt < sd_dt:
        sd_dt, ed_dt = ed_dt, sd_dt
    # 安全上限：最多 104 周，避免极端日期拖垮聚合
    max_end = sd_dt + timedelta(days=7 * 103)
    if ed_dt > max_end:
        ed_dt = max_end
    all_wks: list[str] = []
    cur = sd_dt
    while cur <= ed_dt:
        all_wks.append(cur.isoformat())
        cur += timedelta(days=7)
    anchor_iso = anchor_dt.isoformat()
    hist_wks = [w for w in all_wks if w < anchor_iso]
    fut_wks = [w for w in all_wks if w >= anchor_iso]
    return hist_wks, fut_wks, True, sd_dt.isoformat(), ed_dt.isoformat()


def _build_fill_breakdown(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """交付率全量工单互斥分类：直接复用 APS 唯一分类器（含单号），保证总览与排产页 100% 同源。"""
    return build_work_order_breakdown(items)


def _ensure_resolution_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS cockpit_alert_resolutions (
            alert_id TEXT PRIMARY KEY,
            playbook_type TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL DEFAULT '',
            resolved_at TEXT NOT NULL DEFAULT '',
            before_json TEXT NOT NULL DEFAULT '{}',
            after_json TEXT NOT NULL DEFAULT '{}',
            receipt_text TEXT NOT NULL DEFAULT ''
        )
        """
    )


def list_alert_resolutions(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    _ensure_resolution_table(conn)
    out: dict[str, dict[str, Any]] = {}
    for r in conn.execute("SELECT * FROM cockpit_alert_resolutions ORDER BY resolved_at DESC").fetchall():
        d = dict(r)
        try:
            d["before"] = json.loads(d.pop("before_json") or "{}")
            d["after"] = json.loads(d.pop("after_json") or "{}")
        except (TypeError, ValueError):
            d["before"], d["after"] = {}, {}
        out[str(d["alert_id"])] = d
    return out


def record_alert_resolution(
    conn: sqlite3.Connection,
    *,
    alert_id: str,
    playbook_type: str,
    title: str,
    actor: str,
    before: dict[str, Any],
    after: dict[str, Any],
    note: str = "",
) -> dict[str, Any]:
    """记录处置生效回执：总览对应红灯自动消灯，并保留处置前后量化改善。"""
    _ensure_resolution_table(conn)
    from backend.app.db.connection import append_audit, now_iso

    b, a = dict(before or {}), dict(after or {})
    parts: list[str] = []
    if playbook_type == "slow_inventory_clearance":
        metric_defs = (
            ("促销拉动共识需求", "demand_total_qty", "箱"),
            ("额外加班成本", "overtime_cost_yuan", "元"),
            ("准时交付率", "otd_pct", "%"),
        )
    else:
        metric_defs = (
            ("准时交付率", "otd_pct", "%"),
            ("最大产线负荷", "max_line_load_pct", "%"),
            ("额外加班成本", "overtime_cost_yuan", "元"),
            ("产销缺口", "gap_cases", "箱"),
        )
    for label, key, unit in metric_defs:
        if key in b and key in a and b.get(key) is not None and a.get(key) is not None:
            try:
                bv, av = float(b[key]), float(a[key])
            except (TypeError, ValueError):
                continue
            diff = av - bv
            if abs(diff) >= 0.05:
                parts.append(f"{label} {bv:,.1f}{unit} → {av:,.1f}{unit}（{diff:+,.1f}{unit}）")
    receipt = "；".join(parts) if parts else (note or "处置已生效，风险指示灯已熄灭")
    ts = now_iso()
    conn.execute(
        """
        INSERT INTO cockpit_alert_resolutions
        (alert_id, playbook_type, title, actor, resolved_at, before_json, after_json, receipt_text)
        VALUES (?,?,?,?,?,?,?,?)
        ON CONFLICT(alert_id) DO UPDATE SET
            playbook_type=excluded.playbook_type, title=excluded.title, actor=excluded.actor,
            resolved_at=excluded.resolved_at, before_json=excluded.before_json,
            after_json=excluded.after_json, receipt_text=excluded.receipt_text
        """,
        (alert_id, playbook_type, title, actor, ts, json.dumps(b, ensure_ascii=False), json.dumps(a, ensure_ascii=False), receipt),
    )
    try:
        append_audit(
            conn, actor=actor, action_type="控制塔警示处置消灯", target_obj=f"{alert_id} · {title}",
            before_val=json.dumps(b, ensure_ascii=False)[:180], after_val=json.dumps(a, ensure_ascii=False)[:180],
            approval_status="已处置", notes=receipt,
        )
    except Exception as exc:
        _LOG.warning("resolve_cockpit_alert append_audit failed: %s", exc)
    return {
        "alert_id": alert_id,
        "playbook_type": playbook_type,
        "title": title,
        "resolved_at": ts,
        "before": b,
        "after": a,
        "receipt_text": receipt,
    }


def clip_cockpit_range(result: dict[str, Any], start_date: str | None, end_date: str | None) -> dict[str, Any]:
    """自由日历区间兼容入口：若已由底层引擎按 start_date/end_date 真实查库延伸则直接透传。"""
    if not start_date and not end_date:
        return result
    if (result.get("range_summary") or {}).get("active"):
        return result
    sd = (start_date or "")[:10]
    ed = (end_date or "")[:10]

    def _in(ws: str) -> bool:
        w = str(ws)[:10]
        if sd and w < sd:
            return False
        if ed and w > ed:
            return False
        return True

    bt = [p for p in (result.get("balance_trend") or []) if _in(str(p.get("week") or ""))]
    it = [p for p in (result.get("inventory_trend") or []) if _in(str(p.get("week") or ""))]
    if not bt and not it:
        result["range_summary"] = {"active": True, "empty": True, "message": "所选区间无数据，请调整起止日期"}
        return result
    hist_n = sum(1 for p in bt if p.get("phase") == "history")
    fut_n = sum(1 for p in bt if p.get("phase") != "history")
    fc_total = sum(float(p.get("forecast_need") or 0.0) for p in bt)
    sales_total = sum(float(p.get("actual_sales") or 0.0) for p in bt)
    gap_total = sum(float(p.get("gap") or 0.0) for p in bt)
    result["balance_trend"] = bt
    result["inventory_trend"] = it
    result["window_meta"] = {
        **(result.get("window_meta") or {}),
        "history_weeks": hist_n,
        "future_weeks": fut_n,
        "total_weeks": len(bt),
        "range_start": bt[0]["week"] if bt else sd,
        "range_end": bt[-1]["week"] if bt else ed,
    }
    result["range_summary"] = {
        "active": True,
        "empty": False,
        "start": bt[0]["week"] if bt else sd,
        "end": bt[-1]["week"] if bt else ed,
        "total_weeks": len(bt),
        "history_weeks": hist_n,
        "future_weeks": fut_n,
        "forecast_need_total": round(fc_total, 1),
        "actual_sales_total": round(sales_total, 1),
        "supply_gap_total": round(gap_total, 1),
    }
    return result
