"""主数据全量 CRUD 与引用完整性校验服务（WP-D5）。

覆盖：工厂 / 仓库 / 渠道 / 产线 / SKU / 物料 / BOM / 单位换算。
红线：
- 新增或修改产线、SKU 时必须校验 factory_code 存在于 factories，绝不隐式兜底 DG；
- 新增或修改 BOM 时必须校验 sku_id 与 material_id 存在；
- shelf_life_days 允许显式 NULL（无保质期行业）和 9999（永久），绝不强制改写为 180；
- 所有写操作统一 bump_write_version 并写入不可篡改 audit_logs。
"""

from __future__ import annotations

import sqlite3
from backend.app.db.repositories import capacity_repo
from backend.app.db.repositories import sku_repo
from backend.app.db.repositories import mfg_engineering_repo
from typing import Any

from backend.app.db.cache import bump_write_version
from backend.app.db.connection import append_audit, now_iso
import logging
_LOG = logging.getLogger(__name__)


def _ensure_factory_exists(conn: sqlite3.Connection, factory_code: str) -> str:
    fc = str(factory_code or "").strip()
    if not fc:
        raise ValueError("factory_code 不能为空（请先创建工厂主数据）")
    row = conn.execute("SELECT 1 FROM factories WHERE factory_code = ?", (fc,)).fetchone()
    if not row:
        raise ValueError(f"工厂编码「{fc}」不存在，请先在工厂主数据中创建")
    return fc


# ── 1. Factories ─────────────────────────────────────────────────────────────


def list_factories(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute("SELECT * FROM factories ORDER BY factory_code").fetchall()]


def upsert_factory(conn: sqlite3.Connection, data: dict[str, Any], *, actor: str = "数据管理员") -> dict[str, Any]:
    fc = str(data.get("factory_code") or "").strip()
    fn = str(data.get("factory_name") or "").strip()
    if not fc or not fn:
        raise ValueError("factory_code 与 factory_name 均为必填")
    existed = conn.execute("SELECT 1 FROM factories WHERE factory_code = ?", (fc,)).fetchone()
    conn.execute(
        """
        INSERT INTO factories (factory_code, factory_name, location, lines_text, planner, timezone, status)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(factory_code) DO UPDATE SET
            factory_name = excluded.factory_name,
            location = excluded.location,
            lines_text = excluded.lines_text,
            planner = excluded.planner,
            timezone = excluded.timezone,
            status = excluded.status
        """,
        (
            fc,
            fn,
            str(data.get("location") or "").strip(),
            str(data.get("lines_text") or "").strip(),
            str(data.get("planner") or "").strip(),
            str(data.get("timezone") or "Asia/Shanghai").strip(),
            str(data.get("status") or "启用").strip(),
        ),
    )
    bump_write_version(conn)
    append_audit(
        conn, actor=actor, action_type="修改工厂" if existed else "新增工厂",
        target_obj=fc, before_val="", after_val=fn, approval_status="已生效", notes="WP-D5 主数据 CRUD",
    )
    return dict(conn.execute("SELECT * FROM factories WHERE factory_code = ?", (fc,)).fetchone())



def _assert_no_active_refs(conn: sqlite3.Connection, entity_label: str, checks: list[tuple[str, str, tuple[Any, ...]]]) -> None:
    """#088: 主数据删除前活跃引用完整性审计，存在引用时阻断硬删并建议软停用。"""
    hits: list[str] = []
    for label, sql, params in checks:
        try:
            cnt = int(conn.execute(sql, params).fetchone()[0] or 0)
            if cnt > 0:
                hits.append(f"{label}({cnt}条)")
        except sqlite3.OperationalError:
            continue
    if hits:
        raise ValueError(f"无法硬删除{entity_label}：仍被 {'、'.join(hits)} 引用，请先清理关联或改用软停用（is_active=0）")

def delete_factory(conn: sqlite3.Connection, factory_code: str, *, actor: str = "数据管理员") -> dict[str, Any]:
    fc = str(factory_code or "").strip()
    row = conn.execute("SELECT 1 FROM factories WHERE factory_code = ?", (fc,)).fetchone()
    if not row:
        raise ValueError(f"工厂 {fc} 不存在")
    used_lines = int(conn.execute("SELECT COUNT(*) AS c FROM production_lines WHERE factory_code = ?", (fc,)).fetchone()["c"])
    used_skus = int(conn.execute("SELECT COUNT(*) AS c FROM skus WHERE factory_code = ?", (fc,)).fetchone()["c"])
    if used_lines > 0 or used_skus > 0:
        raise ValueError(f"工厂 {fc} 仍被 {used_lines} 条产线 / {used_skus} 个 SKU 引用，请先迁移或删除子项")
    conn.execute("DELETE FROM factories WHERE factory_code = ?", (fc,))
    bump_write_version(conn)
    append_audit(conn, actor=actor, action_type="删除工厂", target_obj=fc, before_val=fc, after_val="已删除", approval_status="已生效", notes="WP-D5 主数据 CRUD")
    return {"deleted": True, "factory_code": fc}


# ── 2. Warehouses ────────────────────────────────────────────────────────────


def list_warehouses(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute("SELECT * FROM warehouses ORDER BY warehouse_code").fetchall()]


def upsert_warehouse(conn: sqlite3.Connection, data: dict[str, Any], *, actor: str = "数据管理员") -> dict[str, Any]:
    wc = str(data.get("warehouse_code") or "").strip()
    wn = str(data.get("warehouse_name") or "").strip()
    if not wc or not wn:
        raise ValueError("warehouse_code 与 warehouse_name 均为必填")
    cap = float(data.get("capacity_cases") if data.get("capacity_cases") is not None else 10000.0)
    if cap <= 0:
        raise ValueError("capacity_cases 必须大于 0")
    existed = conn.execute("SELECT 1 FROM warehouses WHERE warehouse_code = ?", (wc,)).fetchone()
    from backend.app.db.repositories import inventory_repo
    inventory_repo.upsert_warehouse(
        conn,
        warehouse_code=wc,
        warehouse_name=wn,
        role=str(data.get("role") or "RDC").strip(),
        region=str(data.get("region") or "").strip(),
        capacity_cases=cap,
        freight_per_truck=float(data.get("freight_per_truck") if data.get("freight_per_truck") is not None else 10000.0),
        cases_per_truck=float(data.get("cases_per_truck") if data.get("cases_per_truck") is not None else 1500.0),
        is_active=int(1 if data.get("is_active", True) else 0),
    )
    bump_write_version(conn)
    append_audit(
        conn, actor=actor, action_type="修改仓库" if existed else "新增仓库",
        target_obj=wc, before_val="", after_val=f"{wn} cap={cap}", approval_status="已生效", notes="WP-D5 主数据 CRUD",
    )
    return dict(conn.execute("SELECT * FROM warehouses WHERE warehouse_code = ?", (wc,)).fetchone())


def delete_warehouse(conn: sqlite3.Connection, warehouse_code: str, *, actor: str = "数据管理员") -> dict[str, Any]:
    wc = str(warehouse_code or "").strip()
    if not conn.execute("SELECT 1 FROM warehouses WHERE warehouse_code = ?", (wc,)).fetchone():
        raise ValueError(f"仓库 {wc} 不存在")
    from backend.app.db.repositories import inventory_repo
    inventory_repo.delete_warehouse(conn, wc)
    bump_write_version(conn)
    append_audit(conn, actor=actor, action_type="删除仓库", target_obj=wc, before_val=wc, after_val="已删除", approval_status="已生效", notes="WP-D5 主数据 CRUD")
    return {"deleted": True, "warehouse_code": wc}


# ── 3. Channels ──────────────────────────────────────────────────────────────


def list_channels(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute("SELECT * FROM channels ORDER BY channel_name").fetchall()]


def upsert_channel(conn: sqlite3.Connection, data: dict[str, Any], *, actor: str = "数据管理员") -> dict[str, Any]:
    cn = str(data.get("channel_name") or "").strip()
    if not cn:
        raise ValueError("channel_name 不能为空")
    existed = conn.execute("SELECT 1 FROM channels WHERE channel_name = ?", (cn,)).fetchone()
    conn.execute(
        """
        INSERT INTO channels (channel_name, description, order_trait, data_source, owner)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(channel_name) DO UPDATE SET
            description = excluded.description,
            order_trait = excluded.order_trait,
            data_source = excluded.data_source,
            owner = excluded.owner
        """,
        (
            cn,
            str(data.get("description") or "").strip(),
            str(data.get("order_trait") or "").strip(),
            str(data.get("data_source") or "").strip(),
            str(data.get("owner") or "").strip(),
        ),
    )
    bump_write_version(conn)
    append_audit(
        conn, actor=actor, action_type="修改渠道" if existed else "新增渠道",
        target_obj=cn, before_val="", after_val=cn, approval_status="已生效", notes="WP-D5 主数据 CRUD",
    )
    return dict(conn.execute("SELECT * FROM channels WHERE channel_name = ?", (cn,)).fetchone())


def delete_channel(conn: sqlite3.Connection, channel_name: str, *, actor: str = "数据管理员") -> dict[str, Any]:
    cn = str(channel_name or "").strip()
    if not conn.execute("SELECT 1 FROM channels WHERE channel_name = ?", (cn,)).fetchone():
        raise ValueError(f"渠道 {cn} 不存在")
    conn.execute("DELETE FROM channels WHERE channel_name = ?", (cn,))
    bump_write_version(conn)
    append_audit(conn, actor=actor, action_type="删除渠道", target_obj=cn, before_val=cn, after_val="已删除", approval_status="已生效", notes="WP-D5 主数据 CRUD")
    return {"deleted": True, "channel_name": cn}


# ── 4. Production Lines ──────────────────────────────────────────────────────


def list_production_lines(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute("SELECT * FROM production_lines ORDER BY line_code").fetchall()]


def upsert_production_line(conn: sqlite3.Connection, data: dict[str, Any], *, actor: str = "数据管理员") -> dict[str, Any]:
    lc = str(data.get("line_code") or "").strip()
    ln = str(data.get("line_name") or "").strip()
    if not lc or not ln:
        raise ValueError("line_code 与 line_name 均为必填")
    fc = _ensure_factory_exists(conn, str(data.get("factory_code") or ""))
    hpd = float(data.get("hours_per_day") if data.get("hours_per_day") is not None else 12.0)
    wpw = int(data.get("workdays_per_wk") if data.get("workdays_per_wk") is not None else 6)
    std_rate = float(data.get("std_rate") if data.get("std_rate") is not None else 100.0)
    eff_ratio = float(data.get("eff_ratio") if data.get("eff_ratio") is not None else 0.92)
    net_rate = float(data.get("net_rate") if data.get("net_rate") is not None else round(std_rate * eff_ratio, 2))
    existed = conn.execute("SELECT 1 FROM production_lines WHERE line_code = ?", (lc,)).fetchone()
    capacity_repo.upsert_line(
        conn,
        line_code=lc,
        line_name=ln,
        factory_code=fc,
        category=str(data.get("category") or "通用").strip(),
        shift_text=str(data.get("shift_text") or "08:00-20:00").strip(),
        workdays_per_wk=wpw,
        hours_per_day=hpd,
        weekly_hours=round(hpd * wpw, 1),
        std_rate=std_rate,
        eff_ratio=eff_ratio,
        net_rate=net_rate,
        changeover_min=float(data.get("changeover_min") if data.get("changeover_min") is not None else 30.0),
        status=str(data.get("status") or "启用").strip(),
        notes=str(data.get("notes") or "").strip(),
    )
    bump_write_version(conn)
    append_audit(
        conn, actor=actor, action_type="修改产线" if existed else "新增产线",
        target_obj=lc, before_val="", after_val=f"{ln} @ {fc}", approval_status="已生效", notes="WP-D5 主数据 CRUD",
    )
    return dict(conn.execute("SELECT * FROM production_lines WHERE line_code = ?", (lc,)).fetchone())


def delete_production_line(conn: sqlite3.Connection, line_code: str, *, actor: str = "数据管理员") -> dict[str, Any]:
    lc = str(line_code or "").strip()
    if not conn.execute("SELECT 1 FROM production_lines WHERE line_code = ?", (lc,)).fetchone():
        raise ValueError(f"产线 {lc} 不存在")
    capacity_repo.delete_line(conn, lc)
    bump_write_version(conn)
    append_audit(conn, actor=actor, action_type="删除产线", target_obj=lc, before_val=lc, after_val="已删除", approval_status="已生效", notes="WP-D5 主数据 CRUD")
    return {"deleted": True, "line_code": lc}


# ── 5. SKUs ──────────────────────────────────────────────────────────────────


def list_skus(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute("SELECT * FROM skus ORDER BY sku_id").fetchall()]


def _normalize_shelf_life(raw: Any) -> int | None:
    if raw is None or str(raw).strip() == "":
        return None
    val = int(float(str(raw).strip()))
    if val < 0:
        raise ValueError("shelf_life_days 不能为负数")
    return val


def upsert_sku(conn: sqlite3.Connection, data: dict[str, Any], *, actor: str = "数据管理员") -> dict[str, Any]:
    sid = str(data.get("sku_id") or "").strip()
    sn = str(data.get("sku_name") or "").strip()
    if not sid or not sn:
        raise ValueError("sku_id 与 sku_name 均为必填")
    fc = _ensure_factory_exists(conn, str(data.get("factory_code") or ""))
    ml = str(data.get("main_line") or "").strip()
    if ml and not conn.execute("SELECT 1 FROM production_lines WHERE line_code = ?", (ml,)).fetchone():
        raise ValueError(f"主产线「{ml}」不存在，请先创建产线")
    ppc = str(data.get("primary_process_code") or "").strip()
    if ppc:
        _ensure_process_exists(conn, ppc)
    from backend.app.services import fulfillment_archetype
    f_mode = fulfillment_archetype.normalize_fulfillment_mode(data.get("fulfillment_mode"))
    is_dp = 1 if data.get("is_decoupling_point") else 0
    sl_days = _normalize_shelf_life(data.get("shelf_life_days"))
    up = float(data.get("unit_price") if data.get("unit_price") is not None else 0.0)
    uc = float(data.get("unit_cost") if data.get("unit_cost") is not None else 0.0)
    gm = round((up - uc) / up, 4) if (up > 0 and uc >= 0) else float(data.get("gross_margin") or 0.0)
    existed = conn.execute("SELECT 1 FROM skus WHERE sku_id = ?", (sid,)).fetchone()
    sku_repo.upsert_sku_master(
        conn,
        sku_id=sid,
        sku_name=sn,
        brand=str(data.get("brand") or "").strip(),
        category=str(data.get("category") or "通用").strip(),
        main_channel=str(data.get("main_channel") or "").strip(),
        main_line=ml,
        factory_code=fc,
        unit=str(data.get("unit") or "").strip() or "件",
        shelf_life_days=sl_days,
        demand_class=str(data.get("demand_class") or "B-Y").strip(),
        status=str(data.get("status") or "在售").strip(),
        unit_price=up,
        unit_cost=uc,
        gross_margin=gm,
        owner=str(data.get("owner") or "").strip(),
        primary_process_code=ppc,
        fulfillment_mode=f_mode,
        is_decoupling_point=is_dp,
    )
    bump_write_version(conn)
    append_audit(
        conn, actor=actor, action_type="修改SKU" if existed else "新增SKU",
        target_obj=sid, before_val="", after_val=f"{sn} unit={data.get('unit') or '件'} sl={sl_days}", approval_status="已生效", notes="WP-D5 主数据 CRUD",
    )
    return dict(conn.execute("SELECT * FROM skus WHERE sku_id = ?", (sid,)).fetchone())


def delete_sku(conn: sqlite3.Connection, sku_id: str, *, actor: str = "数据管理员") -> dict[str, Any]:
    sid = str(sku_id or "").strip()
    if not conn.execute("SELECT 1 FROM skus WHERE sku_id = ?", (sid,)).fetchone():
        raise ValueError(f"SKU {sid} 不存在")
    _assert_no_active_refs(conn, f"SKU {sid}", [
        ("work_orders", "SELECT COUNT(1) FROM work_orders WHERE sku_id = ?", (sid,)),
        ("sales_orders", "SELECT COUNT(1) FROM sales_orders WHERE sku_id = ?", (sid,)),
        ("bom_items", "SELECT COUNT(1) FROM bom_items WHERE sku_id = ?", (sid,)),
    ])
    sku_repo.delete_sku(conn, sid)
    bump_write_version(conn)
    append_audit(conn, actor=actor, action_type="删除SKU", target_obj=sid, before_val=sid, after_val="已删除", approval_status="已生效", notes="WP-D5 主数据 CRUD")
    return {"deleted": True, "sku_id": sid}


# ── 6. Materials ─────────────────────────────────────────────────────────────


def list_materials(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute("SELECT * FROM materials ORDER BY material_id").fetchall()]


def upsert_material(conn: sqlite3.Connection, data: dict[str, Any], *, actor: str = "数据管理员") -> dict[str, Any]:
    mid = str(data.get("material_id") or "").strip()
    mn = str(data.get("material_name") or "").strip()
    if not mid or not mn:
        raise ValueError("material_id 与 material_name 均为必填")
    existed = conn.execute("SELECT 1 FROM materials WHERE material_id = ?", (mid,)).fetchone()
    mfg_engineering_repo.upsert_material_master(
        conn,
        material_id=mid,
        material_name=mn,
        unit=str(data.get("unit") or "kg").strip(),
        supplier=str(data.get("supplier") or "").strip(),
        lead_time_days=int(data.get("lead_time_days") if data.get("lead_time_days") is not None else 7),
        safety_stock=float(data.get("safety_stock") if data.get("safety_stock") is not None else 0.0),
        moq=float(data.get("moq") if data.get("moq") is not None else 0.0),
        notes=str(data.get("notes") or "").strip(),
    )
    try:
        has_wo = conn.execute("SELECT 1 FROM work_orders LIMIT 1").fetchone()
        if has_wo:
            from backend.app.services import aps

            aps.sync_all_work_order_material_etas(conn)
    except Exception as _exc:
        _LOG.debug("ignored non-fatal error in services/master_data.py:336: %s", _exc)
    bump_write_version(conn)
    append_audit(
        conn, actor=actor, action_type="修改物料" if existed else "新增物料",
        target_obj=mid, before_val="", after_val=mn, approval_status="已生效", notes="WP-D5 主数据 CRUD",
    )
    return dict(conn.execute("SELECT * FROM materials WHERE material_id = ?", (mid,)).fetchone())


def delete_material(conn: sqlite3.Connection, material_id: str, *, actor: str = "数据管理员") -> dict[str, Any]:
    mid = str(material_id or "").strip()
    if not conn.execute("SELECT 1 FROM materials WHERE material_id = ?", (mid,)).fetchone():
        raise ValueError(f"物料 {mid} 不存在")
    mfg_engineering_repo.delete_material(conn, mid)
    bump_write_version(conn)
    append_audit(conn, actor=actor, action_type="删除物料", target_obj=mid, before_val=mid, after_val="已删除", approval_status="已生效", notes="WP-D5 主数据 CRUD")
    return {"deleted": True, "material_id": mid}


# ── 7. BOM Items ─────────────────────────────────────────────────────────────


def list_bom_items(conn: sqlite3.Connection, sku_id: str | None = None) -> list[dict[str, Any]]:
    if sku_id:
        return [dict(r) for r in conn.execute("SELECT * FROM bom_items WHERE sku_id = ? ORDER BY id", (sku_id,)).fetchall()]
    return [dict(r) for r in conn.execute("SELECT * FROM bom_items ORDER BY sku_id, id").fetchall()]


def upsert_bom_item(conn: sqlite3.Connection, data: dict[str, Any], *, actor: str = "数据管理员") -> dict[str, Any]:
    sid = str(data.get("sku_id") or "").strip()
    mid = str(data.get("material_id") or "").strip()
    if not sid or not mid:
        raise ValueError("sku_id 与 material_id 均为必填")
    srow = conn.execute("SELECT sku_name FROM skus WHERE sku_id = ?", (sid,)).fetchone()
    mrow = conn.execute("SELECT material_name, unit FROM materials WHERE material_id = ?", (mid,)).fetchone()
    if not srow:
        raise ValueError(f"SKU「{sid}」不存在")
    if not mrow:
        raise ValueError(f"物料「{mid}」不存在")
    usage = float(data.get("usage_per_unit") if data.get("usage_per_unit") is not None else (data.get("qty_per_unit") or 0.0))
    if usage <= 0:
        raise ValueError("usage_per_unit 必须大于 0")
    mfg_engineering_repo.upsert_bom_item_master(
        conn,
        sku_id=sid,
        sku_name=str(srow["sku_name"]),
        material_id=mid,
        material_name=str(mrow["material_name"]),
        unit=str(data.get("unit") or mrow["unit"] or "").strip(),
        usage_per_unit=usage,
        scrap_rate=float(data.get("scrap_rate") if data.get("scrap_rate") is not None else 0.0),
        notes=str(data.get("notes") or "").strip(),
    )
    bump_write_version(conn)
    append_audit(
        conn, actor=actor, action_type="维护BOM",
        target_obj=f"{sid}->{mid}", before_val="", after_val=f"usage={usage}", approval_status="已生效", notes="WP-D5 主数据 CRUD",
    )
    return dict(conn.execute("SELECT * FROM bom_items WHERE sku_id = ? AND material_id = ?", (sid, mid)).fetchone())


def delete_bom_item(conn: sqlite3.Connection, sku_id: str, material_id: str, *, actor: str = "数据管理员") -> dict[str, Any]:
    mfg_engineering_repo.delete_bom_item(conn, sku_id, material_id)
    bump_write_version(conn)
    append_audit(conn, actor=actor, action_type="删除BOM", target_obj=f"{sku_id}->{material_id}", before_val="", after_val="已删除", approval_status="已生效", notes="WP-D5 主数据 CRUD")
    return {"deleted": True, "sku_id": sku_id, "material_id": material_id}


# ── 8. Unit Conversions (sku_unit_conversions) ───────────────────────────────


def list_unit_conversions(conn: sqlite3.Connection, sku_id: str | None = None) -> list[dict[str, Any]]:
    if sku_id:
        return [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM sku_unit_conversions WHERE sku_id = ? OR sku_id = '*' ORDER BY sku_id, unit_name",
                (sku_id,),
            ).fetchall()
        ]
    return [dict(r) for r in conn.execute("SELECT * FROM sku_unit_conversions ORDER BY sku_id, unit_name").fetchall()]


def upsert_unit_conversion(conn: sqlite3.Connection, data: dict[str, Any], *, actor: str = "数据管理员") -> dict[str, Any]:
    sid = str(data.get("sku_id") or "*").strip() or "*"
    uname = str(data.get("unit_name") or data.get("from_unit") or "").strip()
    if not uname:
        raise ValueError("unit_name 不能为空")
    factor = float(data.get("factor_to_base") if data.get("factor_to_base") is not None else 1.0)
    if factor <= 0:
        raise ValueError("factor_to_base 必须大于 0")
    sku_repo.upsert_unit_conversion(
        conn,
        sku_id=sid,
        unit_name=uname,
        factor_to_base=factor,
        is_base=int(1 if data.get("is_base") else 0),
        notes=str(data.get("notes") or "").strip(),
        updated_at=now_iso(),
    )
    bump_write_version(conn)
    append_audit(
        conn, actor=actor, action_type="维护单位换算",
        target_obj=f"{sid}:{uname}", before_val="", after_val=f"factor={factor}", approval_status="已生效", notes="WP-D5 单位换算",
    )
    return dict(conn.execute("SELECT * FROM sku_unit_conversions WHERE sku_id = ? AND unit_name = ?", (sid, uname)).fetchone())


def delete_unit_conversion(conn: sqlite3.Connection, sku_id: str, unit_name: str, *, actor: str = "数据管理员") -> dict[str, Any]:
    sku_repo.delete_unit_conversion(conn, sku_id, unit_name)
    bump_write_version(conn)
    append_audit(conn, actor=actor, action_type="删除单位换算", target_obj=f"{sku_id}:{unit_name}", before_val="", after_val="已删除", approval_status="已生效", notes="WP-D5 单位换算")
    return {"deleted": True, "sku_id": sku_id, "unit_name": unit_name}


# ── 9. Wave P1: Processes / Process-Line Compat / Routing Operations ────────


def _ensure_process_exists(conn: sqlite3.Connection, process_code: str) -> str:
    pc = str(process_code or "").strip()
    if not pc:
        raise ValueError("process_code 不能为空")
    if not conn.execute("SELECT 1 FROM processes WHERE process_code = ?", (pc,)).fetchone():
        raise ValueError(f"工艺编码「{pc}」不存在，请先在工艺主数据中创建")
    return pc


def _ensure_line_exists(conn: sqlite3.Connection, line_code: str) -> str:
    lc = str(line_code or "").strip()
    if not lc:
        raise ValueError("line_code 不能为空")
    if not conn.execute("SELECT 1 FROM production_lines WHERE line_code = ?", (lc,)).fetchone():
        raise ValueError(f"产线编码「{lc}」不存在，请先创建产线")
    return lc


def list_processes(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute("SELECT * FROM processes ORDER BY process_code").fetchall()]


def upsert_process(conn: sqlite3.Connection, data: dict[str, Any], *, actor: str = "数据管理员") -> dict[str, Any]:
    pc = str(data.get("process_code") or "").strip()
    pn = str(data.get("process_name") or "").strip()
    if not pc or not pn:
        raise ValueError("process_code 与 process_name 均为必填")
    base_rate = float(data.get("default_rate") if data.get("default_rate") is not None else 100.0)
    eff = float(data.get("process_eff_factor") if data.get("process_eff_factor") is not None else 1.0)
    if base_rate <= 0 or eff <= 0:
        raise ValueError("default_rate 与 process_eff_factor 必须大于 0")
    existed = conn.execute("SELECT 1 FROM processes WHERE process_code = ?", (pc,)).fetchone()
    mfg_engineering_repo.upsert_process_master(
        conn,
        process_code=pc,
        process_name=pn,
        category=str(data.get("category") or "").strip(),
        default_rate=base_rate,
        notes=str(data.get("notes") or "").strip(),
        process_eff_factor=eff,
        updated_at=now_iso(),
    )
    bump_write_version(conn)
    append_audit(conn, actor=actor, action_type="修改工艺" if existed else "新增工艺", target_obj=pc, before_val="", after_val=f"{pn} base={base_rate} eff={eff}", approval_status="已生效", notes="Wave P1 工艺主数据")
    return dict(conn.execute("SELECT * FROM processes WHERE process_code = ?", (pc,)).fetchone())


def delete_process(conn: sqlite3.Connection, process_code: str, *, actor: str = "数据管理员") -> dict[str, Any]:
    pc = _ensure_process_exists(conn, process_code)
    _assert_no_active_refs(conn, f"工艺 {pc}", [
        ("skus", "SELECT COUNT(1) FROM skus WHERE primary_process_code = ?", (pc,)),
        ("routing_operations", "SELECT COUNT(1) FROM routing_operations WHERE process_code = ?", (pc,)),
        ("sku_line_rates", "SELECT COUNT(1) FROM sku_line_rates WHERE process_code = ?", (pc,)),
        ("process_line_compat", "SELECT COUNT(1) FROM process_line_compat WHERE process_code = ?", (pc,)),
    ])
    mfg_engineering_repo.delete_process_master(conn, pc)
    bump_write_version(conn)
    append_audit(conn, actor=actor, action_type="删除工艺", target_obj=pc, before_val=pc, after_val="已删除", approval_status="已生效", notes="Wave P1 工艺主数据")
    return {"deleted": True, "process_code": pc}


def list_process_line_compat(conn: sqlite3.Connection, process_code: str | None = None) -> list[dict[str, Any]]:
    if process_code:
        return [dict(r) for r in conn.execute("SELECT * FROM process_line_compat WHERE process_code = ? ORDER BY priority ASC, line_code ASC", (process_code.strip(),)).fetchall()]
    return [dict(r) for r in conn.execute("SELECT * FROM process_line_compat ORDER BY process_code ASC, priority ASC, line_code ASC").fetchall()]


def upsert_process_line_compat(conn: sqlite3.Connection, data: dict[str, Any], *, actor: str = "数据管理员") -> dict[str, Any]:
    pc = _ensure_process_exists(conn, str(data.get("process_code") or ""))
    lc = _ensure_line_exists(conn, str(data.get("line_code") or ""))
    prio = max(1, int(data.get("priority") if data.get("priority") is not None else 1))
    eff = float(data.get("eff_factor") if data.get("eff_factor") is not None else 1.0)
    if eff <= 0:
        raise ValueError("eff_factor 必须大于 0")
    enabled = 1 if data.get("is_enabled", True) else 0
    conn.execute(
        """
        INSERT INTO process_line_compat (process_code, line_code, priority, eff_factor, is_enabled)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(process_code, line_code) DO UPDATE SET
            priority = excluded.priority, eff_factor = excluded.eff_factor, is_enabled = excluded.is_enabled
        """,
        (pc, lc, prio, eff, enabled),
    )
    bump_write_version(conn)
    append_audit(conn, actor=actor, action_type="维护工艺产线兼容", target_obj=f"{pc}@{lc}", before_val="", after_val=f"prio={prio} eff={eff} en={enabled}", approval_status="已生效", notes="Wave P1 工艺兼容矩阵")
    return dict(conn.execute("SELECT * FROM process_line_compat WHERE process_code = ? AND line_code = ?", (pc, lc)).fetchone())


def list_routing_operations(conn: sqlite3.Connection, sku_id: str) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute("SELECT * FROM routing_operations WHERE sku_id = ? ORDER BY op_seq ASC, id ASC", (sku_id.strip(),)).fetchall()]


def replace_sku_routing_operations(conn: sqlite3.Connection, sku_id: str, operations: list[dict[str, Any]], *, actor: str = "数据管理员") -> list[dict[str, Any]]:
    sid = str(sku_id or "").strip()
    if not conn.execute("SELECT 1 FROM skus WHERE sku_id = ?", (sid,)).fetchone():
        raise ValueError(f"SKU「{sid}」不存在")
    cleaned: list[tuple[Any, ...]] = []
    used_seqs: set[int] = set()
    for idx, op in enumerate(operations or [], start=1):
        op_name = str(op.get("op_name") or f"工序{idx}").strip()
        is_sub = 1 if op.get("is_subcontract") else 0
        pc = str(op.get("process_code") or "").strip()
        if not is_sub or pc:
            pc = _ensure_process_exists(conn, pc)
        lc = str(op.get("line_code") or "").strip()
        if lc:
            _ensure_line_exists(conn, lc)
        lead_d = int(op.get("subcontract_lead_days") or 0)
        fee = float(op.get("unit_subcontract_fee") or 0.0)
        if lead_d < 0 or fee < 0:
            raise ValueError("委外提前期与委外单价不能为负数")
        rg_id = str(op.get("routing_group_id") or "PRIMARY").strip() or "PRIMARY"
        v_code = str(op.get("vendor_code") or "").strip()
        std_rate = float(op.get("std_rate") if op.get("std_rate") is not None else 100.0)
        wait_h = max(0.0, float(op.get("wait_after_hours") if op.get("wait_after_hours") is not None else 0.0))
        seq = int(op.get("op_seq") or idx)
        if seq in used_seqs:
            seq = max(used_seqs) + 1
        used_seqs.add(seq)
        cleaned.append((sid, seq, op_name, lc, pc, max(1.0, std_rate), wait_h, str(op.get("notes") or "").strip(), rg_id, is_sub, v_code, lead_d, fee))
    conn.execute("DELETE FROM routing_operations WHERE sku_id = ?", (sid,))
    for row_vals in cleaned:
        conn.execute(
            "INSERT INTO routing_operations (sku_id, op_seq, op_name, line_code, process_code, std_rate, wait_after_hours, notes, routing_group_id, is_subcontract, vendor_code, subcontract_lead_days, unit_subcontract_fee) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            row_vals,
        )
    bump_write_version(conn)
    append_audit(conn, actor=actor, action_type="更新SKU工艺路线", target_obj=sid, before_val="", after_val=f"{len(cleaned)} 道工序", approval_status="已生效", notes="Wave P1 工艺路线编排")
    return list_routing_operations(conn, sid)


# ── 10. Wave P2: Co-product / By-product BOM Outputs ─────────────────────────


def list_bom_outputs(conn: sqlite3.Connection, parent_sku_id: str | None = None) -> list[dict[str, Any]]:
    if parent_sku_id:
        return [dict(r) for r in conn.execute("SELECT * FROM bom_outputs WHERE parent_sku_id = ? ORDER BY id ASC", (parent_sku_id.strip(),)).fetchall()]
    return [dict(r) for r in conn.execute("SELECT * FROM bom_outputs ORDER BY parent_sku_id ASC, id ASC").fetchall()]


def upsert_bom_output(conn: sqlite3.Connection, data: dict[str, Any], *, actor: str = "数据管理员") -> dict[str, Any]:
    from backend.app.services import fulfillment_archetype
    p_sid = str(data.get("parent_sku_id") or "").strip()
    o_sid = str(data.get("output_sku_id") or "").strip()
    if not p_sid or not o_sid:
        raise ValueError("parent_sku_id 与 output_sku_id 均为必填")
    if p_sid == o_sid:
        raise ValueError("联副产品 output_sku_id 不能与主产品相同")
    if not conn.execute("SELECT 1 FROM skus WHERE sku_id = ?", (p_sid,)).fetchone():
        raise ValueError(f"主产品 SKU「{p_sid}」不存在")
    if not conn.execute("SELECT 1 FROM skus WHERE sku_id = ?", (o_sid,)).fetchone():
        raise ValueError(f"联副产品 SKU「{o_sid}」不存在")
    out_type = fulfillment_archetype.normalize_output_type(data.get("output_type"))
    yr = float(data.get("yield_ratio") if data.get("yield_ratio") is not None else 0.0)
    cr = float(data.get("cost_alloc_ratio") if data.get("cost_alloc_ratio") is not None else 0.0)
    if yr <= 0:
        raise ValueError("产出率 yield_ratio 必须大于 0")
    if cr < 0 or cr > 1:
        raise ValueError("成本分摊比例 cost_alloc_ratio 必须在 [0, 1] 之间")
    mfg_engineering_repo.upsert_bom_output_row(
        conn, parent_sku_id=p_sid, output_sku_id=o_sid, output_type=out_type,
        yield_ratio=yr, cost_alloc_ratio=cr, notes=str(data.get("notes") or "").strip(), updated_at=now_iso(),
    )
    bump_write_version(conn)
    append_audit(conn, actor=actor, action_type="维护联副产BOM", target_obj=f"{p_sid}->{o_sid}", before_val="", after_val=f"{out_type} yield={yr} cost={cr}", approval_status="已生效", notes="Wave P2 联副产")
    return dict(conn.execute("SELECT * FROM bom_outputs WHERE parent_sku_id = ? AND output_sku_id = ?", (p_sid, o_sid)).fetchone())


def delete_bom_output(conn: sqlite3.Connection, output_id: int, *, actor: str = "数据管理员") -> dict[str, Any]:
    row = conn.execute("SELECT * FROM bom_outputs WHERE id = ?", (int(output_id),)).fetchone()
    if not row:
        raise ValueError(f"联副产记录 {output_id} 不存在")
    mfg_engineering_repo.delete_bom_output_row(conn, int(output_id))
    bump_write_version(conn)
    append_audit(conn, actor=actor, action_type="删除联副产BOM", target_obj=f"{row['parent_sku_id']}->{row['output_sku_id']}", before_val=str(output_id), after_val="已删除", approval_status="已生效", notes="Wave P2 联副产")
    return {"deleted": True, "id": int(output_id)}
