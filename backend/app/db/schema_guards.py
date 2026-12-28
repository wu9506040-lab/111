"""数据库层 Schema-on-Write 强约束触发器守卫（Wave 2B）。

在 SQLite 层通过幂等 BEFORE INSERT / BEFORE UPDATE 触发器阻断：
1. 核心数量/单价/主数据字段为负数（skus.unit_price、materials.safety_stock/moq/lead_time_days、
   material_inventory.on_hand/in_transit、inventory_lots.qty、bom_items.usage_per_unit、work_orders.plan_qty）；
2. 核心关联表的孤儿外键脏写（work_orders.sku_id 必须存在于 skus；
   bom_items.sku_id 必须存在于 skus 且 bom_items.material_id 必须存在于 materials）。

注：sales_history 属于清洗前原始入库表，允许保留原始退货/负值以便 KB-005 清洗护栏归零 actual_qty 并保留 raw_qty，
故不在 sales_history 上加负值阻断触发器。

所有触发器使用 CREATE TRIGGER IF NOT EXISTS，零锁表、零重建风险，且无法被任意 SQL 写路径绕过。
"""

from __future__ import annotations

import logging
import sqlite3

_LOG = logging.getLogger(__name__)

_DEPRECATED_TRIGGERS: tuple[str, ...] = (
    "trg_guard_sales_history_nonneg_qty_ins",
    "trg_guard_sales_history_nonneg_qty_upd",
)

_TRIGGER_SPECS: list[tuple[str, str, str]] = [
    # (target_table, trigger_name, create_sql)
    (
        "skus",
        "trg_guard_skus_nonneg_price_ins",
        """
        CREATE TRIGGER IF NOT EXISTS trg_guard_skus_nonneg_price_ins
        BEFORE INSERT ON skus
        FOR EACH ROW
        WHEN NEW.unit_price IS NOT NULL AND NEW.unit_price < 0
        BEGIN
            SELECT RAISE(ABORT, 'SCHEMA_GUARD: skus.unit_price must be >= 0');
        END;
        """,
    ),
    (
        "skus",
        "trg_guard_skus_nonneg_price_upd",
        """
        CREATE TRIGGER IF NOT EXISTS trg_guard_skus_nonneg_price_upd
        BEFORE UPDATE ON skus
        FOR EACH ROW
        WHEN NEW.unit_price IS NOT NULL AND NEW.unit_price < 0
        BEGIN
            SELECT RAISE(ABORT, 'SCHEMA_GUARD: skus.unit_price must be >= 0');
        END;
        """,
    ),
    (
        "materials",
        "trg_guard_materials_nonneg_ins",
        """
        CREATE TRIGGER IF NOT EXISTS trg_guard_materials_nonneg_ins
        BEFORE INSERT ON materials
        FOR EACH ROW
        WHEN (NEW.safety_stock IS NOT NULL AND NEW.safety_stock < 0)
          OR (NEW.moq IS NOT NULL AND NEW.moq < 0)
          OR (NEW.lead_time_days IS NOT NULL AND NEW.lead_time_days < 0)
        BEGIN
            SELECT RAISE(ABORT, 'SCHEMA_GUARD: materials.safety_stock/moq/lead_time_days must be >= 0');
        END;
        """,
    ),
    (
        "materials",
        "trg_guard_materials_nonneg_upd",
        """
        CREATE TRIGGER IF NOT EXISTS trg_guard_materials_nonneg_upd
        BEFORE UPDATE ON materials
        FOR EACH ROW
        WHEN (NEW.safety_stock IS NOT NULL AND NEW.safety_stock < 0)
          OR (NEW.moq IS NOT NULL AND NEW.moq < 0)
          OR (NEW.lead_time_days IS NOT NULL AND NEW.lead_time_days < 0)
        BEGIN
            SELECT RAISE(ABORT, 'SCHEMA_GUARD: materials.safety_stock/moq/lead_time_days must be >= 0');
        END;
        """,
    ),
    (
        "material_inventory",
        "trg_guard_material_inv_nonneg_ins",
        """
        CREATE TRIGGER IF NOT EXISTS trg_guard_material_inv_nonneg_ins
        BEFORE INSERT ON material_inventory
        FOR EACH ROW
        WHEN (NEW.on_hand IS NOT NULL AND NEW.on_hand < 0)
          OR (NEW.in_transit IS NOT NULL AND NEW.in_transit < 0)
        BEGIN
            SELECT RAISE(ABORT, 'SCHEMA_GUARD: material_inventory.on_hand/in_transit must be >= 0');
        END;
        """,
    ),
    (
        "material_inventory",
        "trg_guard_material_inv_nonneg_upd",
        """
        CREATE TRIGGER IF NOT EXISTS trg_guard_material_inv_nonneg_upd
        BEFORE UPDATE ON material_inventory
        FOR EACH ROW
        WHEN (NEW.on_hand IS NOT NULL AND NEW.on_hand < 0)
          OR (NEW.in_transit IS NOT NULL AND NEW.in_transit < 0)
        BEGIN
            SELECT RAISE(ABORT, 'SCHEMA_GUARD: material_inventory.on_hand/in_transit must be >= 0');
        END;
        """,
    ),
    (
        "inventory_lots",
        "trg_guard_inventory_lots_nonneg_ins",
        """
        CREATE TRIGGER IF NOT EXISTS trg_guard_inventory_lots_nonneg_ins
        BEFORE INSERT ON inventory_lots
        FOR EACH ROW
        WHEN NEW.qty IS NOT NULL AND NEW.qty < 0
        BEGIN
            SELECT RAISE(ABORT, 'SCHEMA_GUARD: inventory_lots.qty must be >= 0');
        END;
        """,
    ),
    (
        "inventory_lots",
        "trg_guard_inventory_lots_nonneg_upd",
        """
        CREATE TRIGGER IF NOT EXISTS trg_guard_inventory_lots_nonneg_upd
        BEFORE UPDATE ON inventory_lots
        FOR EACH ROW
        WHEN NEW.qty IS NOT NULL AND NEW.qty < 0
        BEGIN
            SELECT RAISE(ABORT, 'SCHEMA_GUARD: inventory_lots.qty must be >= 0');
        END;
        """,
    ),
    (
        "work_orders",
        "trg_guard_work_orders_ins",
        """
        CREATE TRIGGER IF NOT EXISTS trg_guard_work_orders_ins
        BEFORE INSERT ON work_orders
        FOR EACH ROW
        BEGIN
            SELECT RAISE(ABORT, 'SCHEMA_GUARD: work_orders.plan_qty must be >= 0')
            WHERE NEW.plan_qty IS NOT NULL AND NEW.plan_qty < 0;
            SELECT RAISE(ABORT, 'SCHEMA_GUARD: work_orders.sku_id must exist in skus')
            WHERE NEW.sku_id IS NOT NULL AND TRIM(NEW.sku_id) != ''
              AND NOT EXISTS (SELECT 1 FROM skus WHERE sku_id = NEW.sku_id);
        END;
        """,
    ),
    (
        "work_orders",
        "trg_guard_work_orders_upd",
        """
        CREATE TRIGGER IF NOT EXISTS trg_guard_work_orders_upd
        BEFORE UPDATE ON work_orders
        FOR EACH ROW
        BEGIN
            SELECT RAISE(ABORT, 'SCHEMA_GUARD: work_orders.plan_qty must be >= 0')
            WHERE NEW.plan_qty IS NOT NULL AND NEW.plan_qty < 0;
            SELECT RAISE(ABORT, 'SCHEMA_GUARD: work_orders.sku_id must exist in skus')
            WHERE NEW.sku_id IS NOT NULL AND TRIM(NEW.sku_id) != ''
              AND NOT EXISTS (SELECT 1 FROM skus WHERE sku_id = NEW.sku_id);
        END;
        """,
    ),
    (
        "bom_items",
        "trg_guard_bom_items_ins",
        """
        CREATE TRIGGER IF NOT EXISTS trg_guard_bom_items_ins
        BEFORE INSERT ON bom_items
        FOR EACH ROW
        BEGIN
            SELECT RAISE(ABORT, 'SCHEMA_GUARD: bom_items.usage_per_unit must be >= 0')
            WHERE NEW.usage_per_unit IS NOT NULL AND NEW.usage_per_unit < 0;
            SELECT RAISE(ABORT, 'SCHEMA_GUARD: bom_items.sku_id must exist in skus')
            WHERE NEW.sku_id IS NOT NULL AND TRIM(NEW.sku_id) != ''
              AND NOT EXISTS (SELECT 1 FROM skus WHERE sku_id = NEW.sku_id);
            SELECT RAISE(ABORT, 'SCHEMA_GUARD: bom_items.material_id must exist in materials')
            WHERE NEW.material_id IS NOT NULL AND TRIM(NEW.material_id) != ''
              AND NOT EXISTS (SELECT 1 FROM materials WHERE material_id = NEW.material_id);
        END;
        """,
    ),
    (
        "bom_items",
        "trg_guard_bom_items_upd",
        """
        CREATE TRIGGER IF NOT EXISTS trg_guard_bom_items_upd
        BEFORE UPDATE ON bom_items
        FOR EACH ROW
        BEGIN
            SELECT RAISE(ABORT, 'SCHEMA_GUARD: bom_items.usage_per_unit must be >= 0')
            WHERE NEW.usage_per_unit IS NOT NULL AND NEW.usage_per_unit < 0;
            SELECT RAISE(ABORT, 'SCHEMA_GUARD: bom_items.sku_id must exist in skus')
            WHERE NEW.sku_id IS NOT NULL AND TRIM(NEW.sku_id) != ''
              AND NOT EXISTS (SELECT 1 FROM skus WHERE sku_id = NEW.sku_id);
            SELECT RAISE(ABORT, 'SCHEMA_GUARD: bom_items.material_id must exist in materials')
            WHERE NEW.material_id IS NOT NULL AND TRIM(NEW.material_id) != ''
              AND NOT EXISTS (SELECT 1 FROM materials WHERE material_id = NEW.material_id);
        END;
        """,
    ),
]


def ensure_schema_on_write_triggers(conn: sqlite3.Connection) -> list[str]:
    """幂等安装全部 Schema-on-Write 强约束触发器（仅在对应表存在时安装）。"""
    try:
        qrow = conn.execute("PRAGMA query_only").fetchone()
        if qrow is not None and int(qrow[0] or 0) == 1:
            return []
    except Exception as exc:
        _LOG.debug("PRAGMA query_only check skipped in schema_guards: %s", exc)

    for old_trg in _DEPRECATED_TRIGGERS:
        conn.execute(f"DROP TRIGGER IF EXISTS {old_trg}")

    existing_tables = {
        str(r[0])
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    installed: list[str] = []
    for tbl, trg_name, sql in _TRIGGER_SPECS:
        if tbl not in existing_tables:
            continue
        if tbl == "bom_items" and ("skus" not in existing_tables or "materials" not in existing_tables):
            continue
        if tbl == "work_orders" and "skus" not in existing_tables:
            continue
        conn.execute(sql)
        installed.append(trg_name)
    return installed
