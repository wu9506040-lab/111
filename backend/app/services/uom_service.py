"""全栈多单位换算单一真值源（SSOT, #093）。

统一收口清洗、订单、MRP 与 APS 的单位换算，优先读取 `sku_unit_conversions` 主数据表，
缺省回退至全局标准换算系数，杜绝多处硬编码 12/6/1 字典导致的量纲错位。
"""

from __future__ import annotations

import logging
import sqlite3
from typing import Any

_LOG = logging.getLogger(__name__)

DEFAULT_UOM_FACTORS: dict[str, float] = {
    "箱": 12.0,
    "提": 6.0,
    "件": 1.0,
    "盒": 1.0,
    "袋": 1.0,
    "瓶": 1.0,
    "kg": 1.0,
    "g": 0.001,
    "吨": 1000.0,
    "t": 1000.0,
}


def get_factor_to_base(conn: sqlite3.Connection | None, sku_id: str, uom: str) -> float:
    """返回 1 个 `uom` 等于多少基本单位（优先查 `sku_unit_conversions`）。"""
    u = str(uom or "").strip()
    if not u:
        return 1.0
    if conn is not None and sku_id:
        try:
            row = conn.execute(
                "SELECT factor_to_base FROM sku_unit_conversions WHERE sku_id = ? AND unit_name = ? LIMIT 1",
                (str(sku_id).strip(), u),
            ).fetchone()
            if row is not None and float(row["factor_to_base"] or 0.0) > 0:
                return float(row["factor_to_base"])
        except sqlite3.OperationalError as exc:
            _LOG.debug("uom_service sku_unit_conversions lookup skipped: %s", exc)
    return float(DEFAULT_UOM_FACTORS.get(u, DEFAULT_UOM_FACTORS.get(u.lower(), 1.0)))


def convert(
    conn: sqlite3.Connection | None,
    sku_id: str,
    qty: float,
    from_uom: str,
    to_uom: str,
) -> float:
    """将 `qty` 从 `from_uom` 精确换算为 `to_uom`（保留 4 位小数）。"""
    q = float(qty or 0.0)
    fu = str(from_uom or "").strip()
    tu = str(to_uom or "").strip()
    if abs(q) <= 1e-12 or not fu or not tu or fu == tu:
        return round(q, 4)
    f_from = get_factor_to_base(conn, sku_id, fu)
    f_to = max(1e-9, get_factor_to_base(conn, sku_id, tu))
    return round(q * f_from / f_to, 4)
