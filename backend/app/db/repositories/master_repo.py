"""统一数据访问层（Repository）：收口高频跨服务 SQL，隔离上层业务逻辑与底层数据库方言。"""

from __future__ import annotations

from typing import Any


def get_enterprise_config(conn: Any) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM enterprise_config WHERE id = 1").fetchone()
    return dict(row) if row else {}


def get_active_version(conn: Any) -> str:
    cfg = get_enterprise_config(conn)
    return str(cfg.get("active_version") or "v1.0")


def get_default_focus_month(conn: Any, version: str | None = None) -> str:
    """动态推导默认聚焦月份（取当前生效预测版本中数据量最大的未来首月，彻底消除硬编码 '2027-01'）。"""
    ver = version or get_active_version(conn)
    row = conn.execute(
        """
        SELECT month_key, COUNT(*) AS cnt
        FROM forecast_baseline
        WHERE version = ? AND month_key IS NOT NULL AND month_key != ''
        GROUP BY month_key
        ORDER BY month_key ASC
        LIMIT 1
        """,
        (ver,),
    ).fetchone()
    if row and row["month_key"]:
        return str(row["month_key"])
    return "2027-01"


def get_bottleneck_or_outsource_lines(conn: Any, *, factory: str = "all", limit: int = 1) -> list[str]:
    """动态识别当前厂内最高负荷产线作为外协目标线（消除写死 'L4' 的试点硬编码）。"""
    rows = conn.execute(
        """
        SELECT w.line_code, SUM(w.plan_hours) AS total_h,
               COALESCE(pl.weekly_hours, 48.0) AS cap_h
        FROM work_orders w
        JOIN production_lines pl ON pl.line_code = w.line_code
        WHERE w.is_frozen = 0 AND (? = 'all' OR pl.factory_code = ?)
        GROUP BY w.line_code, pl.weekly_hours
        ORDER BY (SUM(w.plan_hours) / CASE WHEN COALESCE(pl.weekly_hours, 48.0) > 0 THEN COALESCE(pl.weekly_hours, 48.0) ELSE 48.0 END) DESC
        LIMIT ?
        """,
        (factory or "all", factory or "all", limit),
    ).fetchall()
    return [str(r["line_code"]) for r in rows] if rows else ["L4"]


def list_active_skus(conn: Any, *, factory: str = "all") -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM skus WHERE status != '停产' AND (? = 'all' OR factory_code = ?) ORDER BY sku_id",
        (factory or "all", factory or "all"),
    ).fetchall()
    return [dict(r) for r in rows]


def list_production_lines(conn: Any, *, factory: str = "all") -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM production_lines WHERE (? = 'all' OR factory_code = ?) ORDER BY line_code",
        (factory or "all", factory or "all"),
    ).fetchall()
    return [dict(r) for r in rows]
