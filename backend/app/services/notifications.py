"""统一异常提醒规则与消息通知总线：用户只在设置里定好异常门槛，超标才发轻量通知并直达主线对应位置。"""

from __future__ import annotations

import re
import sqlite3
from typing import Any

from backend.app.db.connection import append_audit, now_iso
from backend.app.services import aps, execution, sop


def _ensure_tables(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS alert_rules (
            id INTEGER PRIMARY KEY,
            load_warn_pct REAL NOT NULL DEFAULT 95.0,
            inventory_min_days REAL NOT NULL DEFAULT 7.0,
            forecast_drift_pct REAL NOT NULL DEFAULT 15.0,
            notify_material_shortage INTEGER NOT NULL DEFAULT 1,
            notify_data_anomaly INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    if not conn.execute("SELECT 1 FROM alert_rules WHERE id = 1").fetchone():
        conn.execute(
            """
            INSERT INTO alert_rules
            (id, load_warn_pct, inventory_min_days, forecast_drift_pct, notify_material_shortage, notify_data_anomaly, updated_at)
            VALUES (1, 95.0, 7.0, 15.0, 1, 1, ?)
            """,
            (now_iso(),),
        )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS notification_states (
            notif_key TEXT PRIMARY KEY,
            status TEXT NOT NULL DEFAULT 'unread',
            updated_at TEXT NOT NULL DEFAULT ''
        )
        """
    )


def get_alert_rules(conn: sqlite3.Connection) -> dict[str, Any]:
    _ensure_tables(conn)
    row = conn.execute("SELECT * FROM alert_rules WHERE id = 1").fetchone()
    assert row is not None
    return {
        "load_warn_pct": float(row["load_warn_pct"]),
        "inventory_min_days": float(row["inventory_min_days"]),
        "forecast_drift_pct": float(row["forecast_drift_pct"]),
        "notify_material_shortage": bool(row["notify_material_shortage"]),
        "notify_data_anomaly": bool(row["notify_data_anomaly"]),
        "updated_at": str(row["updated_at"] or ""),
    }


def update_alert_rules(
    conn: sqlite3.Connection,
    *,
    load_warn_pct: float | None = None,
    inventory_min_days: float | None = None,
    forecast_drift_pct: float | None = None,
    notify_material_shortage: bool | None = None,
    notify_data_anomaly: bool | None = None,
    actor: str = "管理员",
) -> dict[str, Any]:
    cur = get_alert_rules(conn)
    new_load = cur["load_warn_pct"] if load_warn_pct is None else max(60.0, min(150.0, float(load_warn_pct)))
    new_inv = cur["inventory_min_days"] if inventory_min_days is None else max(1.0, min(60.0, float(inventory_min_days)))
    new_drift = cur["forecast_drift_pct"] if forecast_drift_pct is None else max(5.0, min(80.0, float(forecast_drift_pct)))
    new_mat = cur["notify_material_shortage"] if notify_material_shortage is None else bool(notify_material_shortage)
    new_data = cur["notify_data_anomaly"] if notify_data_anomaly is None else bool(notify_data_anomaly)
    ts = now_iso()

    conn.execute(
        """
        UPDATE alert_rules
        SET load_warn_pct=?, inventory_min_days=?, forecast_drift_pct=?,
            notify_material_shortage=?, notify_data_anomaly=?, updated_at=?
        WHERE id = 1
        """,
        (new_load, new_inv, new_drift, 1 if new_mat else 0, 1 if new_data else 0, ts),
    )
    append_audit(
        conn,
        actor=actor,
        action_type="更新异常提醒规则",
        target_obj="alert_rules",
        before_val=f"负荷>{cur['load_warn_pct']}% / 库存<{cur['inventory_min_days']}天",
        after_val=f"负荷>{new_load}% / 库存<{new_inv}天",
        approval_status="已生效",
        notes="用户自定义异常消息触发门槛",
    )
    return get_alert_rules(conn)


def list_notifications(
    conn: sqlite3.Connection,
    *,
    factory: str = "all",
    include_dismissed: bool = False,
) -> dict[str, Any]:
    """严格按用户配置的异常提醒规则扫描当前主线，输出干净的轻量消息列表。"""
    rules = get_alert_rules(conn)
    state_rows = conn.execute("SELECT notif_key, status FROM notification_states").fetchall()
    states = {str(r["notif_key"]): str(r["status"]) for r in state_rows}

    raw_items: list[dict[str, Any]] = []

    # 1. 产线超载提醒（受 load_warn_pct 阈值控制）
    aps_ov = aps.get_aps_overview(conn, factory=factory)
    active = aps_ov["active_plan"]
    for ls in active.get("line_summary") or []:
        lp = float(ls.get("load_pct") or 0.0)
        if lp >= rules["load_warn_pct"]:
            raw_items.append({
                "notif_key": f"LINE_LOAD_{ls['line_code']}",
                "category": "产能超载",
                "severity": "高" if lp >= 105 else "中",
                "title": f"{ls['line_name']} 负荷达到 {lp:.1f}%",
                "detail": f"已超过您设定的 {rules['load_warn_pct']:.0f}% 警戒线（已排 {ls['scheduled_hours']}h / 可用 {ls['available_hours']}h），可在主线对比扩能或分流方案。",
                "route": "/aps",
                "action_label": "去排产查看",
            })

    # 2. 物料缺料提醒（受 notify_material_shortage 开关控制）
    mat_ov = sop.get_materials_and_kitting(conn, factory=factory)
    if rules["notify_material_shortage"]:
        short_mats = [m for m in mat_ov.get("materials") or [] if m.get("status") == "缺料"]
        if short_mats:
            sample = "、".join(str(m.get("material_name") or m.get("material_code")) for m in short_mats[:3])
            raw_items.append({
                "notif_key": f"MAT_SHORTAGE_{len(short_mats)}",
                "category": "物料齐套",
                "severity": "高",
                "title": f"{len(short_mats)} 种物料存在缺料风险",
                "detail": f"涉及 {sample} 等，当前有 {active['shortage_jobs']} 张工单因此暂缓排产。",
                "route": "/sop",
                "action_label": "查看齐套与采购",
            })

    # 3. 成品库存覆盖不足提醒（受 inventory_min_days 阈值控制）
    low_fgs = [
        fg for fg in (mat_ov.get("finished_goods") or [])
        if float(fg.get("avg_wk_demand") or 0.0) > 0
        and (999.0 if fg.get("coverage_days") is None else float(fg["coverage_days"])) < rules["inventory_min_days"]
    ]
    if low_fgs:
        sample_fg = "、".join(str(x.get("sku_name") or x.get("sku_id")) for x in low_fgs[:3])
        raw_items.append({
            "notif_key": f"LOW_FG_{len(low_fgs)}",
            "category": "库存预警",
            "severity": "中",
            "title": f"{len(low_fgs)} 款商品库存低于 {rules['inventory_min_days']:.0f} 天",
            "detail": f"涉及 {sample_fg} 等，建议核对近期预测与补产安排。",
            "route": "/demand",
            "action_label": "查看需求与库存",
        })

    # 4. 待确认业务/数据异常（受 notify_data_anomaly 开关控制）
    if rules["notify_data_anomaly"]:
        todos = conn.execute(
            "SELECT todo_id, todo_type, title, ai_advice FROM review_todos WHERE status = '待审核' ORDER BY submitted_at DESC LIMIT 5"
        ).fetchall()
        for td in todos:
            advice = re.sub(r"^AI\s*建议[：:]\s*", "", str(td["ai_advice"] or "").strip())
            raw_items.append({
                "notif_key": f"TODO_{td['todo_id']}",
                "category": str(td["todo_type"] or "数据异常"),
                "severity": "中",
                "title": str(td["title"]),
                "detail": advice or "后台巡检发现异常数据或待确认事件，确认后自动更新主线。",
                "route": "/ops",
                "action_label": "去确认处理",
            })

    # 5. 实测节拍明显偏离提醒
    drifted = [c for c in execution.compute_mes_rate_calibrations(conn, factory=factory) if c.get("needs_calibration")]
    if drifted:
        worst = max(drifted, key=lambda x: abs(float(x.get("drift_pct") or 0.0)))
        raw_items.append({
            "notif_key": f"MES_DRIFT_{worst['line_code']}",
            "category": "执行偏差",
            "severity": "中",
            "title": f"{worst['line_name']} 实测节拍偏离 {worst['drift_pct']:+.1f}%",
            "detail": f"近 {worst['report_count']} 单实测 {worst['actual_mes_rate']} 件/h（标准 {worst['configured_net_rate']} 件/h），可一键校准。",
            "route": "/execution",
            "action_label": "去校准节拍",
        })

    items: list[dict[str, Any]] = []
    for it in raw_items:
        st = states.get(it["notif_key"], "unread")
        if st == "dismissed" and not include_dismissed:
            continue
        it["status"] = st
        items.append(it)

    sev_rank = {"高": 0, "中": 1, "低": 2}
    items.sort(key=lambda x: (0 if x["status"] == "unread" else 1, sev_rank.get(x["severity"], 9)))
    unread_count = sum(1 for x in items if x["status"] == "unread")

    return {
        "unread_count": unread_count,
        "total_count": len(items),
        "rules": rules,
        "items": items,
    }


def mark_notification(
    conn: sqlite3.Connection,
    *,
    notif_key: str | None = None,
    status: str = "read",
    mark_all: bool = False,
    factory: str = "all",
) -> dict[str, Any]:
    _ensure_tables(conn)
    eff_status = status if status in ("unread", "read", "dismissed") else "read"
    ts = now_iso()

    if mark_all:
        cur = list_notifications(conn, factory=factory, include_dismissed=False)
        for it in cur["items"]:
            conn.execute(
                """
                INSERT INTO notification_states (notif_key, status, updated_at)
                VALUES (?,?,?)
                ON CONFLICT(notif_key) DO UPDATE SET status=excluded.status, updated_at=excluded.updated_at
                """,
                (it["notif_key"], eff_status, ts),
            )
    elif notif_key:
        conn.execute(
            """
            INSERT INTO notification_states (notif_key, status, updated_at)
            VALUES (?,?,?)
            ON CONFLICT(notif_key) DO UPDATE SET status=excluded.status, updated_at=excluded.updated_at
            """,
            (notif_key, eff_status, ts),
        )

    return list_notifications(conn, factory=factory)
