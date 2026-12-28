"""库存核心三表（material_inventory / warehouse_sku_stock / finished_goods_inventory）唯一写入仓储。

Wave 4 限界上下文收口：
消除全部业务服务对原料库存、分仓库存与成品汇总库存表的散落 INSERT/UPDATE，
提供带列名白名单校验与语义化库存增减的统一仓储入口。
"""

from __future__ import annotations

import sqlite3
from typing import Any, Mapping


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(r[1]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


# ── 1. material_inventory ────────────────────────────────────────────────────


def update_material_fields(
    conn: sqlite3.Connection,
    material_id: str,
    fields: Mapping[str, Any],
) -> int:
    allowed = _table_columns(conn, "material_inventory")
    cols = [str(c) for c in fields.keys()]
    invalid = [c for c in cols if c not in allowed]
    if invalid:
        raise ValueError(f"material_inventory 非法列名：{invalid}")
    if not cols:
        return 0
    set_sql = ", ".join(f"{c} = ?" for c in cols)
    cur = conn.execute(
        f"UPDATE material_inventory SET {set_sql} WHERE material_id = ?",
        tuple(fields[c] for c in cols) + (str(material_id),),
    )
    return int(cur.rowcount or 0)


def add_material_in_transit(
    conn: sqlite3.Connection,
    material_id: str,
    delta_qty: float,
    eta_date: str,
) -> int:
    cur = conn.execute(
        """
        UPDATE material_inventory
        SET in_transit = COALESCE(in_transit, 0) + ?,
            eta_date = CASE WHEN COALESCE(eta_date, '') = '' OR eta_date > ? THEN ? ELSE eta_date END
        WHERE material_id = ?
        """,
        (round(float(delta_qty), 1), str(eta_date), str(eta_date), str(material_id)),
    )
    return int(cur.rowcount or 0)


def subtract_material_in_transit(
    conn: sqlite3.Connection,
    material_id: str,
    delta_qty: float,
) -> int:
    cur = conn.execute(
        "UPDATE material_inventory SET in_transit = MAX(0, COALESCE(in_transit, 0) - ?) WHERE material_id = ?",
        (float(delta_qty), str(material_id)),
    )
    return int(cur.rowcount or 0)


def upsert_material_inventory(
    conn: sqlite3.Connection,
    *,
    material_id: str,
    material_name: str,
    unit: str,
    on_hand: float,
    safety_stock: float,
    in_transit: float,
    eta_date: str,
    lead_time_days: int,
    supplier: str,
    material_type: str = "原料",
    status: str = "充足",
) -> None:
    conn.execute(
        """
        INSERT INTO material_inventory
        (material_id, material_name, material_type, unit, on_hand, safety_stock, in_transit, eta_date, lead_time_days, supplier, status)
        VALUES (?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(material_id) DO UPDATE SET
            material_name = excluded.material_name,
            unit = excluded.unit,
            on_hand = excluded.on_hand,
            safety_stock = excluded.safety_stock,
            in_transit = excluded.in_transit,
            eta_date = excluded.eta_date,
            lead_time_days = excluded.lead_time_days,
            supplier = excluded.supplier
        """,
        (
            str(material_id),
            str(material_name),
            str(material_type),
            str(unit),
            float(on_hand),
            float(safety_stock),
            float(in_transit),
            str(eta_date),
            int(lead_time_days),
            str(supplier),
            str(status),
        ),
    )


# ── 2. warehouse_sku_stock ───────────────────────────────────────────────────


def insert_warehouse_stock(
    conn: sqlite3.Connection,
    *,
    warehouse_code: str,
    sku_id: str,
    on_hand: float,
    in_transit: float = 0.0,
    safety_stock: float = 0.0,
    avg_wk_demand: float = 0.0,
    min_shelf_life_days: int | None = None,
    total_shelf_life_days: int | None = None,
) -> None:
    if min_shelf_life_days is not None and total_shelf_life_days is not None:
        conn.execute(
            """
            INSERT INTO warehouse_sku_stock
            (warehouse_code, sku_id, on_hand, in_transit, safety_stock, avg_wk_demand, min_shelf_life_days, total_shelf_life_days)
            VALUES (?,?,?,?,?,?,?,?)
            """,
            (
                str(warehouse_code),
                str(sku_id),
                float(on_hand),
                float(in_transit),
                float(safety_stock),
                float(avg_wk_demand),
                int(min_shelf_life_days),
                int(total_shelf_life_days),
            ),
        )
    else:
        conn.execute(
            """
            INSERT INTO warehouse_sku_stock
            (warehouse_code, sku_id, on_hand, in_transit, safety_stock, avg_wk_demand)
            VALUES (?,?,?,?,?,?)
            """,
            (
                str(warehouse_code),
                str(sku_id),
                float(on_hand),
                float(in_transit),
                float(safety_stock),
                float(avg_wk_demand),
            ),
        )


def upsert_warehouse_stock(
    conn: sqlite3.Connection,
    *,
    warehouse_code: str,
    sku_id: str,
    on_hand: float,
    in_transit: float,
    safety_stock: float,
    avg_wk_demand: float,
    min_shelf_life_days: int,
    total_shelf_life_days: int,
    preserve_positive_demand: bool = False,
) -> None:
    if preserve_positive_demand:
        conn.execute(
            """
            INSERT INTO warehouse_sku_stock
            (warehouse_code, sku_id, on_hand, in_transit, safety_stock, avg_wk_demand, min_shelf_life_days, total_shelf_life_days)
            VALUES (?,?,?,?,?,?,?,?)
            ON CONFLICT(warehouse_code, sku_id) DO UPDATE SET
                on_hand = excluded.on_hand,
                in_transit = excluded.in_transit,
                safety_stock = excluded.safety_stock,
                avg_wk_demand = CASE WHEN excluded.avg_wk_demand > 0 THEN excluded.avg_wk_demand ELSE warehouse_sku_stock.avg_wk_demand END,
                min_shelf_life_days = CASE WHEN excluded.min_shelf_life_days > 0 THEN excluded.min_shelf_life_days ELSE warehouse_sku_stock.min_shelf_life_days END,
                total_shelf_life_days = CASE WHEN excluded.total_shelf_life_days > 0 THEN excluded.total_shelf_life_days ELSE warehouse_sku_stock.total_shelf_life_days END
            """,
            (
                str(warehouse_code),
                str(sku_id),
                float(on_hand),
                float(in_transit),
                float(safety_stock),
                float(avg_wk_demand),
                int(min_shelf_life_days),
                int(total_shelf_life_days),
            ),
        )
    else:
        conn.execute(
            """
            INSERT INTO warehouse_sku_stock
            (warehouse_code, sku_id, on_hand, in_transit, safety_stock, avg_wk_demand, min_shelf_life_days, total_shelf_life_days)
            VALUES (?,?,?,?,?,?,?,?)
            ON CONFLICT(warehouse_code, sku_id) DO UPDATE SET
                on_hand = excluded.on_hand,
                in_transit = excluded.in_transit,
                safety_stock = excluded.safety_stock,
                avg_wk_demand = excluded.avg_wk_demand,
                min_shelf_life_days = excluded.min_shelf_life_days,
                total_shelf_life_days = excluded.total_shelf_life_days
            """,
            (
                str(warehouse_code),
                str(sku_id),
                float(on_hand),
                float(in_transit),
                float(safety_stock),
                float(avg_wk_demand),
                int(min_shelf_life_days),
                int(total_shelf_life_days),
            ),
        )


def set_warehouse_on_hand(
    conn: sqlite3.Connection,
    warehouse_code: str,
    sku_id: str,
    on_hand: float,
) -> int:
    cur = conn.execute(
        "UPDATE warehouse_sku_stock SET on_hand = ? WHERE warehouse_code = ? AND sku_id = ?",
        (float(on_hand), str(warehouse_code), str(sku_id)),
    )
    return int(cur.rowcount or 0)


def add_warehouse_on_hand(
    conn: sqlite3.Connection,
    warehouse_code: str,
    sku_id: str,
    delta_qty: float,
    *,
    min_total_shelf_life_days: int | None = None,
) -> int:
    if min_total_shelf_life_days is not None:
        cur = conn.execute(
            "UPDATE warehouse_sku_stock SET on_hand = ROUND(on_hand + ?, 2), total_shelf_life_days = MAX(total_shelf_life_days, ?) WHERE warehouse_code = ? AND sku_id = ?",
            (round(float(delta_qty), 2), int(min_total_shelf_life_days), str(warehouse_code), str(sku_id)),
        )
    else:
        cur = conn.execute(
            "UPDATE warehouse_sku_stock SET on_hand = on_hand + ? WHERE sku_id = ? AND warehouse_code = ?",
            (float(delta_qty), str(sku_id), str(warehouse_code)),
        )
    return int(cur.rowcount or 0)


def subtract_warehouse_on_hand(
    conn: sqlite3.Connection,
    warehouse_code: str,
    sku_id: str,
    delta_qty: float,
    *,
    clamp_zero: bool = True,
) -> int:
    if clamp_zero:
        cur = conn.execute(
            "UPDATE warehouse_sku_stock SET on_hand = MAX(0, ROUND(COALESCE(on_hand, 0) - ?, 2)) WHERE warehouse_code = ? AND sku_id = ?",
            (round(float(delta_qty), 2), str(warehouse_code), str(sku_id)),
        )
    else:
        cur = conn.execute(
            "UPDATE warehouse_sku_stock SET on_hand = on_hand - ? WHERE sku_id = ? AND warehouse_code = ?",
            (float(delta_qty), str(sku_id), str(warehouse_code)),
        )
    return int(cur.rowcount or 0)


def add_warehouse_in_transit(
    conn: sqlite3.Connection,
    warehouse_code: str,
    sku_id: str,
    delta_qty: float,
) -> int:
    cur = conn.execute(
        "UPDATE warehouse_sku_stock SET in_transit = COALESCE(in_transit, 0) + ? WHERE warehouse_code = ? AND sku_id = ?",
        (float(delta_qty), str(warehouse_code), str(sku_id)),
    )
    return int(cur.rowcount or 0)


def receive_warehouse_in_transit(
    conn: sqlite3.Connection,
    warehouse_code: str,
    sku_id: str,
    qty: float,
    *,
    has_in_transit_col: bool = True,
) -> int:
    if has_in_transit_col:
        cur = conn.execute(
            "UPDATE warehouse_sku_stock SET in_transit = MAX(0, COALESCE(in_transit, 0) - ?), on_hand = on_hand + ? WHERE sku_id = ? AND warehouse_code = ?",
            (float(qty), float(qty), str(sku_id), str(warehouse_code)),
        )
    else:
        cur = conn.execute(
            "UPDATE warehouse_sku_stock SET on_hand = on_hand + ? WHERE sku_id = ? AND warehouse_code = ?",
            (float(qty), str(sku_id), str(warehouse_code)),
        )
    return int(cur.rowcount or 0)


def set_warehouse_safety_stock(
    conn: sqlite3.Connection,
    warehouse_code: str,
    sku_id: str,
    safety_stock: float,
) -> int:
    cur = conn.execute(
        "UPDATE warehouse_sku_stock SET safety_stock = ? WHERE warehouse_code = ? AND sku_id = ?",
        (float(safety_stock), str(warehouse_code), str(sku_id)),
    )
    return int(cur.rowcount or 0)


# ── 3. finished_goods_inventory ──────────────────────────────────────────────


def insert_fg_cold_start_if_missing(
    conn: sqlite3.Connection,
    *,
    sku_id: str,
    sku_name: str,
    safety_stock: float,
    avg_wk_demand: float,
) -> None:
    conn.execute(
        """
        INSERT INTO finished_goods_inventory
        (sku_id, sku_name, on_hand, in_transit, safety_stock, avg_wk_demand, coverage_weeks, status, notes)
        VALUES (?,?,0,0,?,?,0.0,'新品冷启动','新品首次排产自动建账')
        ON CONFLICT(sku_id) DO NOTHING
        """,
        (str(sku_id), str(sku_name), float(safety_stock), float(avg_wk_demand)),
    )


def upsert_fg_inventory(
    conn: sqlite3.Connection,
    *,
    sku_id: str,
    sku_name: str,
    on_hand: float,
    in_transit: float,
    safety_stock: float,
    avg_wk_demand: float,
    coverage_weeks: float,
    status: str,
) -> None:
    conn.execute(
        """
        INSERT INTO finished_goods_inventory (sku_id, sku_name, on_hand, in_transit, safety_stock, avg_wk_demand, coverage_weeks, status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(sku_id) DO UPDATE SET
            on_hand = excluded.on_hand,
            in_transit = excluded.in_transit,
            safety_stock = CASE WHEN excluded.safety_stock > 0 THEN excluded.safety_stock ELSE finished_goods_inventory.safety_stock END,
            avg_wk_demand = CASE WHEN excluded.avg_wk_demand > 0 THEN excluded.avg_wk_demand ELSE finished_goods_inventory.avg_wk_demand END,
            coverage_weeks = CASE WHEN excluded.avg_wk_demand > 0 THEN excluded.coverage_weeks ELSE finished_goods_inventory.coverage_weeks END,
            status = excluded.status
        """,
        (
            str(sku_id),
            str(sku_name),
            float(on_hand),
            float(in_transit),
            float(safety_stock),
            float(avg_wk_demand),
            float(coverage_weeks),
            str(status),
        ),
    )


def set_fg_on_hand(conn: sqlite3.Connection, sku_id: str, on_hand: float) -> int:
    cur = conn.execute(
        "UPDATE finished_goods_inventory SET on_hand = ? WHERE sku_id = ?",
        (float(on_hand), str(sku_id)),
    )
    return int(cur.rowcount or 0)


def add_fg_on_hand(conn: sqlite3.Connection, sku_id: str, delta_qty: float) -> int:
    cur = conn.execute(
        "UPDATE finished_goods_inventory SET on_hand = ROUND(COALESCE(on_hand, 0) + ?, 2) WHERE sku_id = ?",
        (round(float(delta_qty), 2), str(sku_id)),
    )
    return int(cur.rowcount or 0)


def subtract_fg_on_hand(conn: sqlite3.Connection, sku_id: str, delta_qty: float) -> int:
    cur = conn.execute(
        "UPDATE finished_goods_inventory SET on_hand = MAX(0, ROUND(on_hand - ?, 2)) WHERE sku_id = ?",
        (round(float(delta_qty), 2), str(sku_id)),
    )
    return int(cur.rowcount or 0)


def set_fg_safety_stock(conn: sqlite3.Connection, sku_id: str, safety_stock: float) -> int:
    cur = conn.execute(
        "UPDATE finished_goods_inventory SET safety_stock = ? WHERE sku_id = ?",
        (float(safety_stock), str(sku_id)),
    )
    return int(cur.rowcount or 0)
