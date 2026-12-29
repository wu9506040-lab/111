"""V8 核心主闭环服务：全要素企业配置底座、可执行生产计划表、报工/入库/质检放行/出货/实绩回流。

设计边界：
- 外围模块（经营概览、多仓调拨参考、沙箱推演、治理中心）保持可用，不在此重复实现；
- 本模块聚焦真实工厂主链路：配置 → 计划表 → 车间执行 → 库存与预测回流。
"""

from __future__ import annotations

import csv
import io
import json
import math
import sqlite3
from backend.app.db.repositories import inventory_repo
from backend.app.db.repositories import demand_forecast_repo
from backend.app.db.repositories import mfg_engineering_repo
import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any

from backend.app.db.cache import bump_write_version
from backend.app.db.connection import append_audit, now_iso
import logging
_LOG = logging.getLogger(__name__)


# ============================================================================
# 1. Schema / 基础配置种子
# ============================================================================


def _cols(conn: sqlite3.Connection, table: str) -> set[str]:
    from backend.app.db.adapter import table_columns

    return set(table_columns(conn, table))


def _add_col(conn: sqlite3.Connection, table: str, col: str, ddl: str) -> bool:
    if col in _cols(conn, table):
        return False
    conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
    return True


def _anchor_date(conn: sqlite3.Connection) -> date:
    row = conn.execute("SELECT as_of_date FROM enterprise_config WHERE id = 1").fetchone()
    try:
        return date.fromisoformat(str(row["as_of_date"])[:10]) if row and row["as_of_date"] else date.today()
    except ValueError:
        return date.today()


_V8_ENSURED_DBS: set[str] = set()


def ensure_v8_schema(conn: sqlite3.Connection) -> None:
    """幂等建表/加列：工艺副资源、执行进度、成品批次、出货、报工、客户效期红线与类比映射（只读连接安全跳过）。"""
    from backend.app.db.cache import get_conn_db_key, is_readonly_conn

    db_key = get_conn_db_key(conn)
    if db_key in _V8_ENSURED_DBS or is_readonly_conn(conn):
        return
    # 工艺路线：最大等待时限、班组/模具副资源、主备标记
    _add_col(conn, "routing_operations", "max_wait_hours", "REAL NOT NULL DEFAULT 0.0")
    _add_col(conn, "routing_operations", "crew_count", "INTEGER NOT NULL DEFAULT 0")
    _add_col(conn, "routing_operations", "mold_count", "INTEGER NOT NULL DEFAULT 0")
    _add_col(conn, "routing_operations", "is_primary", "INTEGER NOT NULL DEFAULT 1")

    # 工单执行进度与收货
    _add_col(conn, "work_orders", "completed_qty", "REAL NOT NULL DEFAULT 0.0")
    _add_col(conn, "work_orders", "scrap_qty", "REAL NOT NULL DEFAULT 0.0")
    _add_col(conn, "work_orders", "original_plan_qty", "REAL NOT NULL DEFAULT 0.0")
    _add_col(conn, "work_orders", "received_qty", "REAL NOT NULL DEFAULT 0.0")
    _add_col(conn, "work_orders", "remaining_qty", "REAL NOT NULL DEFAULT 0.0")
    _add_col(conn, "work_orders", "material_usable_date", "TEXT NOT NULL DEFAULT ''")
    _add_col(conn, "work_orders", "material_qa_hold_hours", "REAL NOT NULL DEFAULT 0.0")
    _add_col(conn, "work_orders", "exec_status", "TEXT NOT NULL DEFAULT '未开工'")

    _add_col(conn, "sales_orders", "shipped_qty", "REAL NOT NULL DEFAULT 0.0")
    _add_col(conn, "sales_orders", "shipped_at", "TEXT NOT NULL DEFAULT ''")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS customer_shelf_life_rules (
            rule_id TEXT PRIMARY KEY,
            customer_name TEXT NOT NULL DEFAULT '',
            channel TEXT NOT NULL DEFAULT '',
            min_accept_pct REAL NOT NULL DEFAULT 33.33,
            qa_hold_hours REAL NOT NULL DEFAULT 0.0,
            priority INTEGER NOT NULL DEFAULT 10,
            notes TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS finished_goods_batches (
            batch_no TEXT PRIMARY KEY,
            sku_id TEXT NOT NULL,
            sku_name TEXT NOT NULL,
            mo_id TEXT NOT NULL DEFAULT '',
            line_code TEXT NOT NULL DEFAULT '',
            warehouse_code TEXT NOT NULL DEFAULT 'WH-DG',
            production_date TEXT NOT NULL,
            expiry_date TEXT NOT NULL,
            total_shelf_life_days INTEGER NOT NULL DEFAULT 180,
            qty REAL NOT NULL DEFAULT 0.0,
            remaining_qty REAL NOT NULL DEFAULT 0.0,
            status TEXT NOT NULL DEFAULT '待检',
            qa_release_at TEXT NOT NULL DEFAULT '',
            qa_checked_at TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sales_shipments (
            shipment_id TEXT PRIMARY KEY,
            order_id TEXT NOT NULL DEFAULT '',
            customer TEXT NOT NULL DEFAULT '',
            channel TEXT NOT NULL DEFAULT '',
            sku_id TEXT NOT NULL,
            sku_name TEXT NOT NULL DEFAULT '',
            batch_no TEXT NOT NULL DEFAULT '',
            qty REAL NOT NULL DEFAULT 0.0,
            warehouse_code TEXT NOT NULL DEFAULT '',
            ship_date TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS mes_production_reports (
            report_id TEXT PRIMARY KEY,
            mo_id TEXT NOT NULL,
            report_date TEXT NOT NULL DEFAULT '',
            good_qty REAL NOT NULL DEFAULT 0.0,
            scrap_qty REAL NOT NULL DEFAULT 0.0,
            actual_hours REAL NOT NULL DEFAULT 0.0,
            operator TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS stock_ledger (
            ledger_id TEXT PRIMARY KEY,
            move_type TEXT NOT NULL DEFAULT '',
            ref_id TEXT NOT NULL DEFAULT '',
            sku_id TEXT NOT NULL DEFAULT '',
            material_id TEXT NOT NULL DEFAULT '',
            batch_no TEXT NOT NULL DEFAULT '',
            warehouse_code TEXT NOT NULL DEFAULT '',
            qty REAL NOT NULL DEFAULT 0.0,
            occurred_at TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sku_analog_map (
            sku_id TEXT PRIMARY KEY,
            analog_sku_id TEXT NOT NULL DEFAULT '',
            scale_factor REAL NOT NULL DEFAULT 1.0,
            updated_at TEXT NOT NULL DEFAULT ''
        )
        """
    )

    _ensure_default_routes(conn)
    _seed_customer_rules(conn)
    _V8_ENSURED_DBS.add(db_key)


def _ensure_default_routes(conn: sqlite3.Connection) -> int:
    """确保每个在售 SKU 至少有一条可执行工艺路线（缺省从 SKU×产线节拍/产线节拍生成单工序，不写死箱数）。"""
    try:
        from backend.app.services import aps_cpsat

        aps_cpsat.ensure_routing_and_matrix_seeded(conn)
    except Exception as _exc:
        _LOG.debug("ignored non-fatal error in services/core_loop.py:189: %s", _exc)
    existing = {str(r[0]) for r in conn.execute("SELECT DISTINCT sku_id FROM routing_operations").fetchall()}
    lines = {
        str(r["line_code"]): dict(r)
        for r in conn.execute("SELECT * FROM production_lines ORDER BY line_code").fetchall()
    }
    if not lines:
        return 0
    rates = {(str(r["sku_id"]), str(r["line_code"])): dict(r) for r in conn.execute("SELECT * FROM sku_line_rates").fetchall()}
    created = 0
    for s in conn.execute("SELECT sku_id, sku_name, category, main_line, status FROM skus ORDER BY sku_id").fetchall():
        sid = str(s["sku_id"])
        if sid in existing or str(s["status"] or "") in ("停产", "半成品"):
            continue
        primary = next((rec for (s2, lc), rec in rates.items() if s2 == sid and int(rec.get("is_primary") or 0) == 1), None)
        lc = str(primary["line_code"]) if primary else str(s["main_line"] or "")
        if lc not in lines:
            lc = next(iter(lines.keys()))
        rate = float(primary["net_rate"]) if primary and float(primary.get("net_rate") or 0) > 0 else 0.0
        if rate <= 0 and (sid, lc) in rates:
            rate = float(rates[(sid, lc)].get("net_rate") or 0.0)
        if rate <= 0:
            rate = float(lines[lc].get("net_rate") or 60.0)
        mfg_engineering_repo.insert_default_routing_op(
            conn,
            sku_id=sid,
            op_name=f"{s['category'] or '通用'}标准工序",
            line_code=lc,
            std_rate=round(max(1.0, rate), 2),
        )
        created += 1
    return created


def _seed_customer_rules(conn: sqlite3.Connection) -> None:
    if int(conn.execute("SELECT COUNT(*) AS c FROM customer_shelf_life_rules").fetchone()["c"] or 0) > 0:
        return
    ts = now_iso()
    for rid, customer, channel, pct, qa, prio, notes in (
        ("CSL-SUPERMARKET", "", "商超", 33.33, 0.0, 20, "商超渠道默认剩余保质期须 ≥ 1/3（33.33%）"),
        ("CSL-ECOM", "", "电商", 50.0, 0.0, 20, "电商渠道默认剩余保质期须 ≥ 50%"),
        ("CSL-DEFAULT", "", "", 33.33, 0.0, 1, "兜底客户允收红线（可在配置中心按客户/渠道覆盖）"),
    ):
        inventory_repo.insert_customer_shelf_life_rule_ignore(
            conn,
            rule_id=rid,
            customer_name=customer,
            channel=channel,
            min_accept_pct=pct,
            qa_hold_hours=qa,
            priority=prio,
            notes=notes,
            updated_at=ts,
        )


# ============================================================================
# 2. 配置读取与在线修改
# ============================================================================


def _policy(conn: sqlite3.Connection) -> dict[str, Any]:
    from backend.app.services import planning_policy

    return planning_policy.get_shared_policy(conn)["policy"]


def customer_acceptance_rule(
    conn: sqlite3.Connection,
    *,
    customer: str = "",
    channel: str = "",
    policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """解析客户/渠道效期允收红线与质检放行时长：客户专属 > 渠道 > 默认 > 全局策略。"""
    pol = policy or _policy(conn)
    rows = [
        dict(r)
        for r in conn.execute("SELECT * FROM customer_shelf_life_rules ORDER BY priority DESC, rule_id ASC").fetchall()
    ]
    cust = (customer or "").strip()
    chan = (channel or "").strip()
    matched = None
    for r in rows:
        rc = str(r.get("customer_name") or "").strip()
        rch = str(r.get("channel") or "").strip()
        if rc and rc == cust:
            matched = r
            break
    if matched is None:
        for r in rows:
            rc = str(r.get("customer_name") or "").strip()
            rch = str(r.get("channel") or "").strip()
            if not rc and rch and rch == chan:
                matched = r
                break
    if matched is None:
        for r in rows:
            if str(r.get("rule_id") or "") == "CSL-DEFAULT" or (
                not str(r.get("customer_name") or "").strip() and not str(r.get("channel") or "").strip()
            ):
                matched = r
                break
    if matched is not None:
        pct = float(matched.get("min_accept_pct") or 0.0)
        ratio = pct / 100.0 if pct > 1.0 else pct
        qa_rule = float(matched.get("qa_hold_hours") or 0.0)
        return {
            "rule_id": str(matched.get("rule_id") or "default"),
            "min_accept_ratio": round(max(0.0, min(1.0, ratio)), 4),
            "min_accept_pct": round(max(0.0, min(1.0, ratio)) * 100.0, 2),
            "qa_hold_hours": qa_rule if qa_rule > 0 else float(pol.get("fg_qa_hold_hours") or 0.0),
        }
    return {
        "rule_id": "policy",
        "min_accept_ratio": round(max(0.0, min(1.0, float(pol.get("shelf_life_acceptance_ratio") or 0.333))), 4),
        "min_accept_pct": round(max(0.0, min(1.0, float(pol.get("shelf_life_acceptance_ratio") or 0.333))) * 100.0, 2),
        "qa_hold_hours": float(pol.get("fg_qa_hold_hours") or 0.0),
    }


def get_core_config(conn: sqlite3.Connection) -> dict[str, Any]:
    """核心主闭环配置视图：预测规则 / 库存策略 / 质检红线 / 工艺路线与换线 / 多级 BOM / 类比映射。"""
    ensure_v8_schema(conn)
    pol = _policy(conn)
    lines = [dict(r) for r in conn.execute("SELECT * FROM production_lines ORDER BY line_code").fetchall()]
    skus = [
        dict(r)
        for r in conn.execute(
            "SELECT sku_id, sku_name, category, main_line, factory_code, unit, shelf_life_days, status FROM skus ORDER BY sku_id"
        ).fetchall()
    ]
    routes: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in conn.execute("SELECT * FROM routing_operations ORDER BY sku_id, op_seq").fetchall():
        d = dict(r)
        routes[str(d["sku_id"])].append(d)
    bom: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in conn.execute("SELECT * FROM bom_items ORDER BY sku_id, id").fetchall():
        bom[str(r["sku_id"])].append(dict(r))
    return {
        "policy": {k: pol.get(k) for k in (
            "order_consume_window_days", "promo_cannibalization_pct", "cold_start_enabled",
            "cold_start_analog_source", "cold_start_min_weeks", "dynamic_safety_stock_enabled",
            "safety_stock_service_level_pct", "safety_stock_lead_time_cv_pct",
            "peak_prebuild_weeks", "peak_prebuild_uplift_pct", "fg_qa_hold_hours", "raw_qa_hold_hours",
            "shelf_life_acceptance_ratio", "default_safety_stock_days", "default_transit_lead_days",
            "consumption_mode", "lot_sizing_rule", "lot_multiple_cases", "moq_cases",
            "process_scrap_pct", "wo_release_fence_days", "parallel_stations_enabled",
        )},
        "customer_shelf_life_rules": [dict(r) for r in conn.execute("SELECT * FROM customer_shelf_life_rules ORDER BY priority DESC, rule_id").fetchall()],
        "routes": [{"sku_id": sid, "operations": ops} for sid, ops in sorted(routes.items())],
        "line_rates": [dict(r) for r in conn.execute("SELECT * FROM sku_line_rates ORDER BY sku_id, is_primary DESC, line_code").fetchall()],
        "asymmetric_changeover": [dict(r) for r in conn.execute("SELECT * FROM sku_changeover_matrix ORDER BY line_code, from_tag, to_tag").fetchall()],
        "boms": [{"sku_id": sid, "items": items} for sid, items in sorted(bom.items())],
        "analog_map": [dict(r) for r in conn.execute("SELECT * FROM sku_analog_map ORDER BY sku_id").fetchall()],
        "skus": skus,
        "lines": lines,
        "lines_map": {str(x["line_code"]): x for x in lines},
        "warehouses": [dict(r) for r in conn.execute("SELECT * FROM warehouses ORDER BY warehouse_code").fetchall()],
        "materials": [dict(r) for r in conn.execute("SELECT material_id, material_name, unit, on_hand, safety_stock, in_transit, eta_date, lead_time_days, supplier FROM material_inventory ORDER BY material_id").fetchall()],
    }


def update_forecast_and_inventory_policy(conn: sqlite3.Connection, patch: dict[str, Any], actor: str = "计划经理") -> dict[str, Any]:
    """更新预测/库存/质检等企业策略参数（配置驱动，即时联动净需求与排程）。"""
    from backend.app.services import planning_policy

    allowed = {
        "order_consume_window_days", "promo_cannibalization_pct", "cold_start_enabled",
        "cold_start_analog_source", "cold_start_min_weeks", "dynamic_safety_stock_enabled",
        "safety_stock_service_level_pct", "safety_stock_lead_time_cv_pct",
        "peak_prebuild_weeks", "peak_prebuild_uplift_pct", "fg_qa_hold_hours", "raw_qa_hold_hours",
        "shelf_life_acceptance_ratio", "default_safety_stock_days", "default_transit_lead_days",
        "consumption_mode", "lot_sizing_rule", "lot_multiple_cases", "moq_cases", "process_scrap_pct",
        "wo_release_fence_days", "safety_stock_deadband_pct", "qc_hold_hours_default",
        "allergen_cip_minutes", "standard_changeover_minutes",
    }
    clean = {k: v for k, v in (patch or {}).items() if k in allowed}
    if not clean:
        raise ValueError("未提供可更新的策略字段")
    # 额外显式范围校验（_coerce 内部还会 clamp，防止绕过 UI 的极端值）
    if "order_consume_window_days" in clean and not (1 <= int(float(clean["order_consume_window_days"])) <= 28):
        raise ValueError("订单冲减窗口须在 1~28 天之间")
    if "promo_cannibalization_pct" in clean and not (0.0 <= float(clean["promo_cannibalization_pct"]) <= 80.0):
        raise ValueError("促销跨品蚕食比例须在 0%~80% 之间")
    if "safety_stock_service_level_pct" in clean and not (50.0 <= float(clean["safety_stock_service_level_pct"]) <= 99.9):
        raise ValueError("安全库存服务水平须在 50%~99.9% 之间")
    if "fg_qa_hold_hours" in clean and not (0.0 <= float(clean["fg_qa_hold_hours"]) <= 72.0):
        raise ValueError("成品质检放行时长须在 0~72 小时之间")
    if "raw_qa_hold_hours" in clean and not (0.0 <= float(clean["raw_qa_hold_hours"]) <= 72.0):
        raise ValueError("原料质检放行时长须在 0~72 小时之间")
    res = planning_policy.update_shared_policy(conn, patch=clean, actor=actor)
    bump_write_version(conn)
    return {"policy": res["policy"], "updated": clean}


def upsert_customer_rule(conn: sqlite3.Connection, payload: dict[str, Any], actor: str = "计划经理") -> dict[str, Any]:
    rid = str(payload.get("rule_id") or "").strip()
    customer = str(payload.get("customer_name") or "").strip()
    channel = str(payload.get("channel") or "").strip()
    if not rid:
        rid = "CSL-" + uuid.uuid4().hex[:8].upper()
    pct = float(payload.get("min_accept_pct") if payload.get("min_accept_pct") is not None else 33.33)
    if pct > 1.0:
        pct = pct
    else:
        pct = pct * 100.0
    if not (0.0 <= pct <= 100.0):
        raise ValueError("客户效期允收红线须在 0%~100% 之间")
    qa = float(payload.get("qa_hold_hours") if payload.get("qa_hold_hours") is not None else 0.0)
    if not (0.0 <= qa <= 72.0):
        raise ValueError("客户专属质检放行时长须在 0~72 小时之间")
    if rid != "CSL-DEFAULT" and not customer and not channel:
        raise ValueError("客户专属规则须至少填写客户名称或渠道")
    prio = int(payload.get("priority") or (50 if customer else (30 if channel else 1)))
    inventory_repo.upsert_customer_shelf_life_rule(
        conn,
        rule_id=rid,
        customer_name=customer,
        channel=channel,
        min_accept_pct=round(pct, 2),
        qa_hold_hours=round(qa, 2),
        priority=prio,
        notes=str(payload.get("notes") or ""),
        updated_at=now_iso(),
    )
    append_audit(
        conn, actor=actor, action_type="配置客户效期红线", target_obj=rid,
        before_val="—", after_val=f"{customer or channel or '默认'} ≥{pct:.2f}% · QA {qa:g}h",
        approval_status="已生效", notes="净需求与销售出货校验即时生效",
    )
    bump_write_version(conn)
    return customer_acceptance_rule(conn, customer=customer, channel=channel)


def upsert_sku_routing(conn: sqlite3.Connection, sku_id: str, payload: dict[str, Any], actor: str = "工艺工程师") -> dict[str, Any]:
    """更新 SKU 多工序路线 / 主备产线 / 工序节拍 / 等待上下限 / 班组模具副资源。"""
    sid = sku_id.strip().upper()
    sku = conn.execute("SELECT * FROM skus WHERE sku_id = ?", (sid,)).fetchone()
    if sku is None:
        raise ValueError(f"未找到 SKU：{sid}")
    ops = payload.get("operations")
    if not isinstance(ops, list) or not ops:
        raise ValueError("至少配置 1 道工序")
    valid_lines = {str(r["line_code"]) for r in conn.execute("SELECT line_code FROM production_lines").fetchall()}
    for idx, op in enumerate(ops, start=1):
        if not isinstance(op, dict):
            raise ValueError("工序配置格式错误")
        lc = str(op.get("line_code") or "").strip()
        if lc not in valid_lines:
            raise ValueError(f"工序 {idx} 产线不存在：{lc}")
        rate = float(op.get("std_rate") or 0.0)
        if not (0.5 <= rate <= 100000.0):
            raise ValueError(f"工序 {idx} 标准节拍须在 0.5~100000 箱/h 之间")
        wait_h = float(op.get("wait_after_hours") or 0.0)
        max_wait = float(op.get("max_wait_hours") or 0.0)
        if wait_h < 0 or max_wait < 0:
            raise ValueError(f"工序 {idx} 等待时长不能为负数")
        if max_wait > 0 and max_wait < wait_h:
            raise ValueError(f"工序 {idx} 最大等待时限不得小于最小静置时长")
        if int(op.get("station_count") or 1) < 1:
            raise ValueError(f"工序 {idx} 工位数至少为 1")
        if int(op.get("crew_count") or 0) < 0 or int(op.get("mold_count") or 0) < 0:
            raise ValueError(f"工序 {idx} 班组/模具数量不能为负")

    # 先清后插（同一 SKU 路线整体替换）
    old_rows = [dict(r) for r in conn.execute("SELECT * FROM routing_operations WHERE sku_id = ? ORDER BY op_seq", (sid,)).fetchall()]
    mfg_engineering_repo.replace_sku_routing_ops(conn, sid, ops)
    # 主/备产线节拍矩阵同步：末道工序为成品主产线，其它工序产线记录备选节拍
    last_line = str(ops[-1].get("line_code")).strip()
    mfg_engineering_repo.clear_primary_line_for_sku(conn, sid)
    seen_lines: set[str] = set()
    for op in reversed(ops):
        lc = str(op.get("line_code")).strip()
        if lc in seen_lines:
            continue
        seen_lines.add(lc)
        is_primary = 1 if lc == last_line else 0
        rate = round(float(op["std_rate"]), 2)
        mfg_engineering_repo.upsert_sku_line_rate_basic(
            conn,
            sku_id=sid,
            line_code=lc,
            net_rate=rate,
            eff_factor=0.95,
            is_primary=is_primary,
            updated_at=now_iso(),
        )
    # 主备产线：显式 backup_lines 以非主产线 0.88x 效率写入 SKU×产线节拍矩阵
    for bl in payload.get("backup_lines") or []:
        blc = str(bl.get("line_code") if isinstance(bl, dict) else bl).strip()
        if blc not in valid_lines or blc == last_line:
            continue
        lrow = conn.execute("SELECT net_rate FROM production_lines WHERE line_code = ?", (blc,)).fetchone()
        brate = float(bl.get("net_rate") if isinstance(bl, dict) and bl.get("net_rate") else (float(lrow["net_rate"] or 60.0) * 0.88 if lrow else 52.8))
        mfg_engineering_repo.upsert_sku_line_rate_basic(
            conn,
            sku_id=sid,
            line_code=blc,
            net_rate=round(max(1.0, brate), 2),
            eff_factor=0.88,
            is_primary=0,
            updated_at=now_iso(),
        )
    # 已生成但未完工的工单按新路线重算工时，排程立即响应
    line_rate_map = {str(op.get("line_code")).strip(): float(op["std_rate"]) for op in ops}
    last_rate = float(ops[-1]["std_rate"])
    open_wos = conn.execute(
        "SELECT mo_id, line_code, plan_qty FROM work_orders WHERE sku_id = ? AND COALESCE(exec_status,'') != '已完工' AND COALESCE(plan_qty,0) > 0",
        (sid,),
    ).fetchall()
    for wo in open_wos:
        rate = line_rate_map.get(str(wo["line_code"]), last_rate)
        qty = float(wo["plan_qty"] or 0.0)
        from backend.app.db.repositories import work_order_repo
        work_order_repo.update_work_order_fields(conn, str(wo["mo_id"]), {"plan_hours": round(max(0.5, qty / max(rate, 1.0)), 2), "net_rate": rate})
    from backend.app.db.repositories.aps_schedule_repo import invalidate_active_schedule
    invalidate_active_schedule(conn, reason="core_loop.py")
    append_audit(
        conn, actor=actor, action_type="配置SKU工艺路线与节拍", target_obj=sid,
        before_val=f"{len(old_rows)} 道工序", after_val=f"{len(ops)} 道工序 / 主产线 {last_line}",
        approval_status="已生效", notes="工序、等待时限、副资源与主备线节拍即时作用于净需求与排程",
    )
    bump_write_version(conn)
    return {"sku_id": sid, "operations": [dict(r) for r in conn.execute("SELECT * FROM routing_operations WHERE sku_id = ? ORDER BY op_seq", (sid,)).fetchall()]}


def upsert_asymmetric_changeover(conn: sqlite3.Connection, payload: dict[str, Any], actor: str = "工艺工程师") -> dict[str, Any]:
    line_code = str(payload.get("line_code") or "ALL").strip().upper()
    from_tag = str(payload.get("from_tag") or "").strip()
    to_tag = str(payload.get("to_tag") or "").strip()
    if not from_tag or not to_tag:
        raise ValueError("换线矩阵须填写 from_tag 与 to_tag")
    if line_code != "ALL":
        ok = conn.execute("SELECT 1 FROM production_lines WHERE line_code = ?", (line_code,)).fetchone()
        if not ok:
            raise ValueError(f"产线不存在：{line_code}")
    dur = float(payload.get("duration_min") if payload.get("duration_min") is not None else 15.0)
    if not (0.0 <= dur <= 600.0):
        raise ValueError("换线/CIP 时长须在 0~600 分钟之间")
    cip = 1 if payload.get("needs_cip") else 0
    existing = conn.execute(
        "SELECT id FROM sku_changeover_matrix WHERE line_code = ? AND from_tag = ? AND to_tag = ?",
        (line_code, from_tag, to_tag),
    ).fetchone()
    mfg_engineering_repo.upsert_sku_changeover(
        conn,
        line_code=line_code,
        from_tag=from_tag,
        to_tag=to_tag,
        duration_min=round(dur, 1),
        needs_cip=cip,
        notes=str(payload.get("notes") or ""),
        existing_id=int(existing["id"]) if existing else None,
    )
    from backend.app.db.repositories.aps_schedule_repo import invalidate_active_schedule
    invalidate_active_schedule(conn, reason="core_loop.py")
    append_audit(
        conn, actor=actor, action_type="配置非对称换线/CIP矩阵", target_obj=f"{line_code} {from_tag}→{to_tag}",
        before_val="—", after_val=f"{dur:g} 分钟 · CIP={bool(cip)}", approval_status="已生效",
        notes="排程换线工时可解释可复算",
    )
    bump_write_version(conn)
    return {"line_code": line_code, "from_tag": from_tag, "to_tag": to_tag, "duration_min": dur, "needs_cip": bool(cip)}


def upsert_bom_config(conn: sqlite3.Connection, sku_id: str, payload: dict[str, Any], actor: str = "工艺工程师") -> dict[str, Any]:
    """更新产品多级 BOM（支持半成品节点：child_type='半成品' 的 material_id 可继续在另一 SKU/BOM 组中展开）。"""
    sid = sku_id.strip().upper()
    _sku_row = conn.execute("SELECT sku_name FROM skus WHERE sku_id = ?", (sid,)).fetchone()
    if _sku_row is None and not sid.startswith("SFG-"):
        raise ValueError(f"未找到 SKU：{sid}")
    _sku_name_for_bom = str(_sku_row["sku_name"]) if _sku_row is not None else str(payload.get("sku_name") or sid)
    items = payload.get("items")
    if not isinstance(items, list) or not items:
        raise ValueError("BOM 至少包含 1 行物料")
    clean: list[dict[str, Any]] = []
    for idx, it in enumerate(items, start=1):
        if not isinstance(it, dict):
            raise ValueError("BOM 行格式错误")
        mid = str(it.get("material_id") or "").strip()
        if not mid:
            raise ValueError(f"第 {idx} 行缺少物料编码")
        qty = float(it.get("usage_per_unit") or 0.0)
        if not (0.0 < qty <= 100000.0):
            raise ValueError(f"第 {idx} 行单耗必须为正数且在合理范围")
        clean.append(
            {
                "material_id": mid,
                "material_name": str(it.get("material_name") or mid).strip(),
                "unit": str(it.get("unit") or "kg").strip() or "kg",
                "usage_per_unit": round(qty, 4),
                "child_type": str(it.get("child_type") or ("半成品" if mid.upper().startswith("SFG-") else "原料")).strip(),
                "stage_name": str(it.get("stage_name") or "").strip(),
                "parent_code": str(it.get("parent_code") or "").strip(),
            }
        )
    mfg_engineering_repo.replace_sku_bom(conn, sku_id=sid, sku_name=_sku_name_for_bom, items=clean)
    for it in clean:
        if it["child_type"] != "半成品":
            # 原料/包材登记到 materials（库存记录由采购/库存导入维护，不覆盖已有库存）
            mfg_engineering_repo.ensure_material_placeholder(
                conn,
                material_id=it["material_id"],
                material_name=it["material_name"],
                unit=it["unit"],
            )
    from backend.app.db.repositories.aps_schedule_repo import invalidate_active_schedule
    invalidate_active_schedule(conn, reason="core_loop.py")
    append_audit(
        conn, actor=actor, action_type="配置多级BOM", target_obj=sid,
        before_val="—", after_val=f"{len(clean)} 行（含 {sum(1 for x in clean if x['child_type']=='半成品')} 个半成品）",
        approval_status="已生效", notes="净需求展开、齐套校验与动态物料追溯即时生效",
    )
    bump_write_version(conn)
    return {"sku_id": sid, "items": clean}


def upsert_sku_analog(conn: sqlite3.Connection, sku_id: str, analog_sku_id: str, scale_factor: float = 1.0, actor: str = "计划经理") -> dict[str, Any]:
    sid = sku_id.strip().upper()
    aid = analog_sku_id.strip().upper()
    if conn.execute("SELECT 1 FROM skus WHERE sku_id = ?", (sid,)).fetchone() is None:
        raise ValueError(f"未找到新品 SKU：{sid}")
    if aid and conn.execute("SELECT 1 FROM skus WHERE sku_id = ?", (aid,)).fetchone() is None:
        raise ValueError(f"未找到类比品 SKU：{aid}")
    sf = float(scale_factor or 1.0)
    if not (0.05 <= sf <= 20.0):
        raise ValueError("类比缩放系数须在 0.05~20 之间")
    if aid:
        conn.execute(
            "INSERT INTO sku_analog_map (sku_id, analog_sku_id, scale_factor, updated_at) VALUES (?,?,?,?) "
            "ON CONFLICT(sku_id) DO UPDATE SET analog_sku_id=excluded.analog_sku_id, scale_factor=excluded.scale_factor, updated_at=excluded.updated_at",
            (sid, aid, round(sf, 4), now_iso()),
        )
    else:
        conn.execute("DELETE FROM sku_analog_map WHERE sku_id = ?", (sid,))
    append_audit(conn, actor=actor, action_type="配置新品冷启动类比源", target_obj=sid, before_val="—", after_val=f"{aid or '同品类自动'} × {sf:g}", approval_status="已生效", notes="新品预测冷启动即时生效")
    bump_write_version(conn)
    return {"sku_id": sid, "analog_sku_id": aid, "scale_factor": sf}


# ============================================================================
# 3. 多级 BOM / 动态安全库存 / 旺季备货 / 质检放行辅助
# ============================================================================


def expand_bom_tree(conn: sqlite3.Connection, sku_id: str, qty: float = 1.0, *, max_level: int = 5) -> dict[str, Any]:
    """递归展开多级 BOM（成品 → 半成品 → 原辅料/包材），返回树、半成品节点与叶子原料需求汇总。"""
    rows_by_sku: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in conn.execute("SELECT * FROM bom_items ORDER BY id").fetchall():
        rows_by_sku[str(r["sku_id"])].append(dict(r))
    semi_nodes: list[dict[str, Any]] = []
    leaf_need: dict[str, dict[str, Any]] = {}

    def walk(parent: str, parent_qty: float, level: int, path: list[str]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for b in rows_by_sku.get(parent, []):
            mid = str(b["material_id"])
            usage = float(b["usage_per_unit"] or 0.0)
            need = round(parent_qty * usage, 4)
            is_semi = str(b.get("child_type") or "") == "半成品" or bool(rows_by_sku.get(mid))
            node: dict[str, Any] = {
                "level": level,
                "sku_id": parent,
                "material_id": mid,
                "material_name": str(b.get("material_name") or mid),
                "unit": str(b.get("unit") or "kg"),
                "usage_per_unit": usage,
                "qty": need,
                "child_type": str(b.get("child_type") or ("半成品" if is_semi else "原料")),
                "stage_name": str(b.get("stage_name") or ""),
                "parent_code": str(b.get("parent_code") or ""),
                "is_semi_finished": is_semi,
            }
            if is_semi:
                semi_nodes.append(
                    {
                        "semi_id": mid,
                        "semi_name": node["material_name"],
                        "parent_sku_id": parent,
                        "qty": need,
                        "usage_per_unit": usage,
                        "unit": node["unit"],
                        "level": level,
                        "stage_name": node["stage_name"],
                    }
                )
                if level < max_level and mid not in path:
                    node["children"] = walk(mid, need, level + 1, path + [mid])
            else:
                if mid not in leaf_need:
                    leaf_need[mid] = {
                        "material_id": mid,
                        "material_name": node["material_name"],
                        "unit": node["unit"],
                        "qty": 0.0,
                    }
                leaf_need[mid]["qty"] = round(float(leaf_need[mid]["qty"]) + need, 4)
            out.append(node)
        return out

    tree = walk(sku_id, qty, 1, [sku_id])
    return {
        "sku_id": sku_id,
        "qty": qty,
        "tree": tree,
        "semi_finished": semi_nodes,
        "leaf_requirements": list(leaf_need.values()),
        "has_multi_level": bool(semi_nodes),
    }


def dynamic_safety_stock(conn: sqlite3.Connection, sku_id: str, policy: dict[str, Any], transit_days: int) -> dict[str, Any]:
    """按需求波动、供应交期波动与目标服务水平动态计算安全库存。"""
    anchor = _anchor_date(conn)
    rows = conn.execute(
        """
        SELECT week_start, SUM(COALESCE(uncensored_qty, actual_qty, 0)) AS qty
        FROM sales_history
        WHERE sku_id = ? AND is_duplicate = '否' AND week_start <= ?
        GROUP BY week_start ORDER BY week_start DESC LIMIT 52
        """,
        (sku_id, anchor.isoformat()),
    ).fetchall()
    vals = [max(0.0, float(r["qty"] or 0.0)) for r in reversed(rows)]
    service = max(0.5, min(0.999, float(policy.get("safety_stock_service_level_pct") or 95.0) / 100.0))
    lt_cv = max(0.0, min(1.0, float(policy.get("safety_stock_lead_time_cv_pct") or 20.0) / 100.0))
    raw_hold_h = max(0.0, float(policy.get("raw_qa_hold_hours") or 0.0))
    lead_days = max(0.0, float(transit_days) + raw_hold_h / 24.0)
    if len(vals) < 4:
        return {"available": False, "safety_stock_qty": None, "reason": f"历史样本不足（{len(vals)} 周）"}
    mean_wk = sum(vals) / len(vals)
    var_wk = sum((v - mean_wk) ** 2 for v in vals) / max(1, len(vals) - 1)
    std_wk = math.sqrt(max(0.0, var_wk))
    try:
        from statistics import NormalDist

        z = NormalDist().inv_cdf(service)
    except Exception:
        z = 1.65
    daily_mean = mean_wk / 7.0
    sigma_demand = math.sqrt(max(0.0, lead_days * var_wk))
    sigma_lead = abs(daily_mean) * lead_days * lt_cv
    safety = z * math.sqrt(sigma_demand**2 + sigma_lead**2)
    return {
        "available": True,
        "safety_stock_qty": round(max(0.0, safety), 0),
        "weekly_mean": round(mean_wk, 1),
        "weekly_std": round(std_wk, 1),
        "lead_time_days": round(lead_days, 2),
        "z_value": round(z, 3),
        "service_level_pct": round(service * 100.0, 1),
    }


def peak_prebuild_qty(conn: sqlite3.Connection, sku_id: str, source_week: str, avg_wk: float, policy: dict[str, Any]) -> dict[str, Any]:
    """旺季分时段提前备货：在下一需求峰值周到来前 N 周自动抬升安全库存水位（可配置窗口/抬升幅度）。"""
    weeks = max(0, int(policy.get("peak_prebuild_weeks") or 0))
    uplift_pct = max(0.0, float(policy.get("peak_prebuild_uplift_pct") or 0.0))
    if weeks <= 0 or uplift_pct <= 0 or avg_wk <= 0:
        return {"prebuild_qty": 0.0, "peak_month": None, "in_window": False, "peak_week": None}
    try:
        source_dt = date.fromisoformat(source_week[:10])
    except ValueError:
        return {"prebuild_qty": 0.0, "peak_month": None, "in_window": False, "peak_week": None}
    # 优先使用当前生效预测基线，识别未来 N 周内的需求峰值周
    peak_week = ""
    peak_q = 0.0
    try:
        ent = conn.execute("SELECT active_version FROM enterprise_config WHERE id = 1").fetchone()
        ver = str(ent["active_version"]) if ent and ent["active_version"] else ""
        if ver:
            rows = conn.execute(
                """
                SELECT week_start, baseline_qty FROM forecast_baseline
                WHERE version = ? AND sku_id = ? AND week_start >= ? AND week_start < ?
                ORDER BY week_start
                """,
                (ver, sku_id, source_dt.isoformat(), (source_dt + timedelta(days=(weeks + 1) * 7)).isoformat()),
            ).fetchall()
            for r in rows:
                q = float(r["baseline_qty"] or 0.0)
                if q > peak_q:
                    peak_q = q
                    peak_week = str(r["week_start"])[:10]
    except Exception:
        peak_week = ""
    if peak_week:
        try:
            peak_dt = date.fromisoformat(peak_week)
        except ValueError:
            peak_dt = source_dt
        in_window = source_dt < peak_dt <= source_dt + timedelta(days=weeks * 7)
        qty = round(avg_wk * uplift_pct / 100.0, 0) if in_window else 0.0
        return {
            "prebuild_qty": qty,
            "peak_month": peak_dt.month,
            "peak_week": peak_week,
            "window_start": source_dt.isoformat(),
            "in_window": in_window,
        }
    # 兜底：按历史月度均值峰值月判断
    rows = conn.execute(
        """
        SELECT substr(week_start, 6, 2) AS mm, AVG(qty) AS avg_q
        FROM (
            SELECT week_start, SUM(COALESCE(uncensored_qty, actual_qty, 0)) AS qty
            FROM sales_history WHERE sku_id = ? AND is_duplicate = '否'
            GROUP BY week_start
        ) t GROUP BY substr(week_start, 6, 2)
        """,
        (sku_id,),
    ).fetchall()
    if not rows:
        return {"prebuild_qty": 0.0, "peak_month": None, "in_window": False, "peak_week": None}
    peak_mm, _peak_avg = max(((str(r["mm"]), float(r["avg_q"] or 0.0)) for r in rows), key=lambda x: x[1])
    try:
        peak_month = int(peak_mm)
        peak_start = date(source_dt.year, peak_month, 1)
        if peak_start <= source_dt:
            peak_start = date(source_dt.year + 1, peak_month, 1)
    except ValueError:
        return {"prebuild_qty": 0.0, "peak_month": None, "in_window": False, "peak_week": None}
    window_start = peak_start - timedelta(days=weeks * 7)
    in_window = window_start <= source_dt < peak_start
    qty = round(avg_wk * uplift_pct / 100.0, 0) if in_window else 0.0
    return {
        "prebuild_qty": qty,
        "peak_month": peak_month,
        "peak_start": peak_start.isoformat(),
        "window_start": window_start.isoformat(),
        "in_window": in_window,
    }


def pending_qa_qty_by_sku(conn: sqlite3.Connection) -> dict[str, float]:
    try:
        rows = conn.execute(
            "SELECT sku_id, SUM(remaining_qty) AS q FROM finished_goods_batches WHERE status = '待检' GROUP BY sku_id"
        ).fetchall()
    except sqlite3.OperationalError:
        return {}
    return {str(r["sku_id"]): round(float(r["q"] or 0.0), 1) for r in rows}


def trace_material_impact(conn: sqlite3.Connection, material_id: str) -> dict[str, Any]:
    """动态物料追溯：原料异常 → 受影响半成品/成品 SKU → 在排工单 → 客户订单（含 pegging 关联单号）。"""
    mid = material_id.strip().upper()
    mat = conn.execute("SELECT * FROM material_inventory WHERE material_id = ?", (mid,)).fetchone()
    material = dict(mat) if mat else {"material_id": mid, "material_name": mid}
    # 反向递归：找出直接/间接使用该原料的 SKU
    bom_rows = [dict(r) for r in conn.execute("SELECT * FROM bom_items ORDER BY sku_id, id").fetchall()]
    by_parent: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for b in bom_rows:
        by_parent[str(b["sku_id"])].append(b)
    affected_semi: set[str] = set()
    affected_fg: set[str] = set()
    for b in bom_rows:
        if str(b["material_id"]).upper() == mid:
            parent = str(b["sku_id"])
            if str(b.get("child_type") or "") == "半成品" or parent.upper().startswith("SFG-"):
                affected_semi.add(parent)
            else:
                affected_fg.add(parent)
    # 半成品向上反查成品
    changed = True
    while changed:
        changed = False
        for b in bom_rows:
            if str(b["material_id"]) in affected_semi and str(b["sku_id"]) not in affected_fg and str(b["sku_id"]) not in affected_semi:
                affected_fg.add(str(b["sku_id"]))
                changed = True
    sku_ids = sorted(affected_fg | affected_semi)
    wos: list[dict[str, Any]] = []
    if sku_ids:
        ph = ",".join(["?"] * len(sku_ids))
        for r in conn.execute(
            f"SELECT mo_id, sku_id, sku_name, line_code, plan_qty, due_date, kitting_status, material_eta_date, notes FROM work_orders WHERE sku_id IN ({ph}) ORDER BY due_date, mo_id",
            tuple(sku_ids),
        ).fetchall():
            wos.append(dict(r))
    orders: list[dict[str, Any]] = []
    fg_ids = sorted(affected_fg)
    if fg_ids:
        ph = ",".join(["?"] * len(fg_ids))
        for r in conn.execute(
            f"SELECT order_id, customer, channel, sku_id, sku_name, qty, due_date, status, linked_mo FROM sales_orders WHERE sku_id IN ({ph}) AND status NOT IN ('已取消','已关闭') ORDER BY due_date, order_id",
            tuple(fg_ids),
        ).fetchall():
            orders.append(dict(r))
    return {
        "material": material,
        "downstream": {
            "semi_finished": sorted(affected_semi),
            "finished_skus": fg_ids,
            "affected_skus": sku_ids,
        },
        "affected_work_orders": wos,
        "affected_orders": orders,
        "summary": f"原料 {mid} 影响 {len(sku_ids)} 个 SKU / {len(wos)} 张在排工单 / {len(orders)} 张客户订单",
    }


# ============================================================================
# 4. 可执行生产计划表（可下发车间）
# ============================================================================


def _clock(hour_val: float) -> str:
    try:
        h = float(hour_val)
    except (TypeError, ValueError):
        return "—"
    h = max(0.0, min(48.0, h))
    hh = int(h) % 24
    mm = int(round((h - int(h)) * 60))
    if mm >= 60:
        hh = (hh + 1) % 24
        mm = 0
    return f"{hh:02d}:{mm:02d}"


def _shift_name(start_hour: float) -> str:
    h = float(start_hour or 0.0) % 24
    if 6.0 <= h < 14.0:
        return "早班"
    if 14.0 <= h < 22.0:
        return "中班"
    return "夜班"


def build_executable_plan(
    conn: sqlite3.Connection,
    *,
    factory: str = "all",
    horizon_days: int = 14,
    start_date: str | None = None,
    actor: str = "计划经理",
) -> dict[str, Any]:
    """生成按 产线 × 日期 × 班次 组织的可执行生产计划表（含开机起止时刻/工序/换线CIP/领料清单/交期注意事项）。"""
    from backend.app.db.cache import cached_read

    return cached_read(
        conn,
        "core:executable_plan",
        (str(factory or "all"), int(horizon_days), str(start_date or "")),
        lambda: _build_executable_plan_uncached(conn, factory=factory, horizon_days=horizon_days, start_date=start_date, actor=actor),
        ttl_sec=120.0,
    )


def _build_executable_plan_uncached(
    conn: sqlite3.Connection,
    *,
    factory: str = "all",
    horizon_days: int = 14,
    start_date: str | None = None,
    actor: str = "计划经理",
) -> dict[str, Any]:
    ensure_v8_schema(conn)
    from backend.app.services import aps

    ov = aps.get_aps_overview(conn, factory=factory, horizon_days=horizon_days, start_date=start_date, include_alternatives=False)
    plan = ov.get("active_plan") or {}
    week_start = str(ov.get("start_date") or date.today().isoformat())[:10]
    day_labels = list(ov.get("day_labels") or [])
    day_dates = [str(d.get("date") or "")[:10] for d in day_labels]
    items = list(plan.get("items") or [])
    routes: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in conn.execute("SELECT * FROM routing_operations ORDER BY sku_id, op_seq").fetchall():
        routes[str(r["sku_id"])].append(dict(r))
    bom_by_sku: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in conn.execute("SELECT * FROM bom_items ORDER BY id").fetchall():
        bom_by_sku[str(r["sku_id"])].append(dict(r))
    mat_stock = {
        str(r["material_id"]): dict(r)
        for r in conn.execute("SELECT material_id, material_name, unit, on_hand, in_transit, eta_date, supplier FROM material_inventory").fetchall()
    }
    calendar = ov.get("active_plan", {}).get("daily_calendar_matrix") or {}
    # 从排程日负荷明细中提取每个 产线 × 日期 × 班次 的切片（真实小时级起止）
    rows: list[dict[str, Any]] = []
    # 逐条工单按其 start_day/end_day 及 day_usage_map（如有）拆分到日；若缺失按跨日均分
    for it in items:
        if str(it.get("status") or "") != "已排产":
            continue
        sid = str(it.get("sku_id") or "")
        mo_id = str(it.get("mo_id") or "")
        sday = it.get("start_day")
        eday = it.get("end_day")
        if sday is None or eday is None:
            continue
        sday, eday = int(sday), int(eday)
        span_dates = [day_dates[d] if 0 <= d < len(day_dates) else "" for d in range(max(0, sday), min(len(day_dates), eday) + 1)]
        span_dates = [d for d in span_dates if d]
        if not span_dates:
            continue
        qty_total = float(it.get("plan_qty") or 0.0)
        usage_map = it.get("day_usage_map") if isinstance(it.get("day_usage_map"), dict) else {}
        # 工单在每日的切片：优先取当日日负荷 ledger 中该工单的切片，缺省按天均分
        line_code = str(it.get("line_code") or "")
        lcal = calendar.get(line_code) or []
        day_qty_map: dict[str, float] = defaultdict(float)
        day_time_map: dict[str, tuple[float, float]] = {}
        for d_iso in span_dates:
            cell = next((c for c in lcal if str(c.get("plan_date") or "")[:10] == d_iso), None)
            if cell:
                runs = [s for s in (cell.get("slices") or []) if str(s.get("mo_id") or "") == mo_id and str(s.get("kind") or "run") != "cip"]
                if runs:
                    st = min(float(s.get("start_hour") or 8.0) for s in runs)
                    en = max(float(s.get("end_hour") or st + 1.0) for s in runs)
                    day_time_map[d_iso] = (st, en)
                    day_qty_map[d_iso] = sum(float(s.get("qty") or 0.0) for s in runs)
        if not day_qty_map:
            for d_iso in span_dates:
                day_qty_map[d_iso] = round(qty_total / max(1, len(span_dates)), 1)
                day_time_map[d_iso] = (float(it.get("start_hour") or 8.0), min(24.0, float(it.get("start_hour") or 8.0) + float(it.get("plan_hours") or 1.0) / max(1, len(span_dates))))
        # 工序：路由中匹配当前产线的工序（优先），否则该 SKU 的主工序/末道
        sku_ops = routes.get(sid, [])
        line_ops = [op for op in sku_ops if str(op.get("line_code") or "") == line_code]
        op = line_ops[0] if line_ops else (sku_ops[-1] if sku_ops else None)
        op_name = str(op.get("op_name") if op else f"{it.get('sku_name') or sid} 生产")
        std_rate = float(op.get("std_rate") if op else (it.get("net_rate") or 0.0))
        # 换线/CIP 窗口：当日该工单切片前 setup 时长
        setup_h = float(it.get("setup_hours") or 0.0)
        setup_note = str(it.get("setup_type") or "")
        for d_iso in span_dates:
            if d_iso not in day_qty_map:
                continue
            st_h, en_h = day_time_map.get(d_iso, (8.0, 8.0 + max(1.0, float(it.get("plan_hours") or 1.0))))
            # 若首日含换线，开工时刻前移显示 CIP/换线窗口
            cip_start = st_h - setup_h if (d_iso == span_dates[0] and setup_h > 0 and st_h - setup_h >= 0) else None
            q_d = round(float(day_qty_map[d_iso]), 1)
            # 逐日 BOM 领料清单（多级展开）
            tree = expand_bom_tree(conn, sid, q_d)
            pick_rows: list[dict[str, Any]] = []
            for leaf in tree["leaf_requirements"]:
                mid = leaf["material_id"]
                st = mat_stock.get(mid) or {}
                need = round(float(leaf["qty"]), 2)
                on_hand = float(st.get("on_hand") or 0.0)
                transit = float(st.get("in_transit") or 0.0)
                pick_rows.append(
                    {
                        "material_id": mid,
                        "material_name": leaf["material_name"],
                        "unit": leaf["unit"],
                        "required_qty": need,
                        "on_hand": round(on_hand, 2),
                        "in_transit": round(transit, 2),
                        "adequate": on_hand + transit + 1e-6 >= need,
                        "eta_date": str(st.get("eta_date") or ""),
                    }
                )
            # 半成品投料（若有）也列出
            for semi in tree["semi_finished"]:
                pick_rows.append(
                    {
                        "material_id": semi["semi_id"],
                        "material_name": f"{semi['semi_name']}（半成品）",
                        "unit": semi["unit"],
                        "required_qty": round(float(semi["qty"]), 2),
                        "on_hand": None,
                        "in_transit": None,
                        "adequate": True,
                        "eta_date": "",
                    }
                )
            due = str(it.get("due_date") or "")
            notes_parts = []
            if it.get("is_frozen"):
                notes_parts.append("冻结区锁定")
            if str(it.get("kitting_status") or "") == "缺料":
                notes_parts.append(f"缺料：{it.get('shortage_detail') or '待齐套'}")
            if it.get("root_cause_detail"):
                notes_parts.append(str(it.get("root_cause_detail")))
            rows.append(
                {
                    "plan_date": d_iso,
                    "day_label": next((str(d.get("label") or "") for d in day_labels if str(d.get("date") or "")[:10] == d_iso), ""),
                    "factory_code": str(it.get("factory_code") or ""),
                    "line_code": line_code,
                    "line_name": str(it.get("line_name") or line_code),
                    "shift": _shift_name(st_h),
                    "shift_hours": f"{_clock(st_h)}-{_clock(en_h)}",
                    "start_clock": _clock(st_h),
                    "end_clock": _clock(en_h),
                    "mo_id": mo_id,
                    "sku_id": sid,
                    "sku_name": str(it.get("sku_name") or sid),
                    "op_seq": int(op.get("op_seq") or 1) if op else 1,
                    "op_name": op_name,
                    "std_rate": round(std_rate, 2),
                    "plan_qty": q_d,
                    "plan_hours": round(max(0.0, en_h - st_h), 2),
                    "cip_window": f"{_clock(cip_start)}-{_clock(st_h)} {setup_note or '换线/CIP'}" if cip_start is not None else "",
                    "setup_hours": round(setup_h, 2) if d_iso == span_dates[0] else 0.0,
                    "due_date": due,
                    "priority": str(it.get("priority") or ""),
                    "operation_waits": [
                        {
                            "op_seq": int(x.get("op_seq") or i + 1),
                            "op_name": str(x.get("op_name") or ""),
                            "line_code": str(x.get("line_code") or ""),
                            "wait_after_hours": float(x.get("wait_after_hours") or 0.0),
                            "max_wait_hours": float(x.get("max_wait_hours") or 0.0),
                        }
                        for i, x in enumerate(sku_ops)
                    ],
                    "picking_list": pick_rows,
                    "notes": "；".join(notes_parts),
                }
            )
    # 按 产线 → 日期 → 开机时刻 排序
    rows.sort(key=lambda x: (x["line_code"], x["plan_date"], x["start_clock"], x["mo_id"]))
    # 每日每线汇总
    summaries: dict[tuple[str, str], dict[str, Any]] = {}
    for r in rows:
        key = (r["line_code"], r["plan_date"])
        s = summaries.setdefault(
            key,
            {"line_code": r["line_code"], "line_name": r["line_name"], "plan_date": r["plan_date"], "orders": set(), "total_qty": 0.0, "total_hours": 0.0, "cip_hours": 0.0, "shifts": set()},
        )
        s["orders"].add(r["mo_id"])
        s["total_qty"] = round(s["total_qty"] + r["plan_qty"], 1)
        s["total_hours"] = round(s["total_hours"] + r["plan_hours"], 2)
        s["cip_hours"] = round(s["cip_hours"] + r["setup_hours"], 2)
        s["shifts"].add(r["shift"])
    summary_rows = [
        {**{k: v for k, v in s.items() if k not in ("orders", "shifts")}, "order_count": len(s["orders"]), "shifts": sorted(s["shifts"])}
        for _, s in sorted(summaries.items(), key=lambda kv: (kv[0][0], kv[0][1]))
    ]
    return {
        "factory": factory or "all",
        "plan_id": str(plan.get("plan_id") or ov.get("selected_plan_id") or ""),
        "start_date": week_start,
        "horizon_days": horizon_days,
        "generated_at": now_iso(),
        "generated_by": actor,
        "columns": ["产线", "日期", "班次", "开机-收工", "工单号", "SKU/品名", "工序", "节拍(箱/h)", "计划产量(箱)", "换线/CIP窗口", "交期", "领料清单", "注意事项"],
        "summary": summary_rows,
        "rows": rows,
        "totals": {
            "row_count": len(rows),
            "mo_count": len({r["mo_id"] for r in rows}),
            "plan_qty": round(sum(r["plan_qty"] for r in rows), 1),
            "plan_hours": round(sum(r["plan_hours"] for r in rows), 2),
            "setup_hours": round(sum(r["setup_hours"] for r in rows), 2),
        },
    }


def export_executable_plan_xlsx(conn: sqlite3.Connection, *, factory: str = "all", horizon_days: int = 14, start_date: str | None = None) -> tuple[bytes, str]:
    """生成可下发车间的 Excel 生产计划表（含汇总页 + 明细页 + 领料清单页）。"""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill

    plan = build_executable_plan(conn, factory=factory, horizon_days=horizon_days, start_date=start_date)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "可执行生产计划表"
    headers = ["产线", "日期", "班次", "开机-收工", "工单号", "SKU", "品名", "工序", "节拍(箱/h)", "计划产量(箱)", "换线/CIP窗口", "交期", "注意事项"]
    ws.append(headers)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1D4ED8")
        c.alignment = Alignment(horizontal="center", vertical="center")
    for r in plan["rows"]:
        ws.append([
            f"{r['line_code']} {r['line_name']}", r["plan_date"], r["shift"], f"{r['start_clock']}-{r['end_clock']}",
            r["mo_id"], r["sku_id"], r["sku_name"], r["op_name"], r["std_rate"], r["plan_qty"], r["cip_window"], r["due_date"], r["notes"],
        ])
    widths = [16, 12, 8, 13, 16, 11, 18, 18, 10, 11, 20, 12, 28]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w

    ws2 = wb.create_sheet("领料清单")
    ws2.append(["日期", "产线", "工单号", "SKU", "物料编码（半成品）", "物料名称", "单位", "需求量", "可用在库", "在途", "是否齐套", "到货ETA"])
    for c in ws2[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="0F766E")
    for r in plan["rows"]:
        for p in r["picking_list"]:
            ws2.append([
                r["plan_date"], r["line_code"], r["mo_id"], r["sku_id"], p["material_id"], p["material_name"],
                p["unit"], p["required_qty"], p["on_hand"], p["in_transit"], "是" if p["adequate"] else "否", p["eta_date"],
            ])
    for i, w in enumerate([12, 8, 16, 11, 16, 22, 7, 11, 10, 8, 9, 12], start=1):
        ws2.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w

    ws3 = wb.create_sheet("产线日汇总")
    ws3.append(["产线", "日期", "班次", "工单数", "计划产量(箱)", "占用工时(h)", "换线/CIP(h)"])
    for srow in plan["summary"]:
        ws3.append([f"{srow['line_code']} {srow['line_name']}", srow["plan_date"], " / ".join(srow["shifts"]), srow["order_count"], srow["total_qty"], srow["total_hours"], srow["cip_hours"]])
    for i, w in enumerate([18, 12, 14, 9, 12, 12, 12], start=1):
        ws3.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w

    buf = io.BytesIO()
    wb.save(buf)
    fname = f"可执行生产计划表_{plan['start_date']}_{plan['horizon_days']}天.xlsx"
    return buf.getvalue(), fname


# ============================================================================
# 车间执行闭环（已抽离至 core_loop_execution.py，零循环导入）
# ============================================================================
from backend.app.services import core_loop_execution as _exec_loop  # noqa: E402
from backend.app.services.core_loop_execution import (  # noqa: E402,F401
    _SUB_PACK_UNITS,
    _convert_qty_to_base,
    _next_id,
    _writeback_actual_sales,
)


def _resolve_sku_line_rate_bridge(conn: sqlite3.Connection, sku_id: str, line_code: str) -> float:
    from backend.app.services import aps_closed_loop

    return aps_closed_loop.resolve_sku_line_rate(conn, sku_id, line_code)


def _read_tabular_bytes_bridge(content: bytes, filename: str) -> Any:
    from backend.app.services.ingestion import _read_tabular_bytes

    return _read_tabular_bytes(content, filename)


def _exec_deps() -> dict[str, Any]:
    return {
        "_anchor_date": _anchor_date,
        "_policy": _policy,
        "customer_acceptance_rule": customer_acceptance_rule,
        "ensure_v8_schema": ensure_v8_schema,
        "expand_bom_tree": expand_bom_tree,
        "resolve_sku_line_rate": _resolve_sku_line_rate_bridge,
        "read_tabular_bytes": _read_tabular_bytes_bridge,
    }


def report_work_order(
    conn: sqlite3.Connection,
    *,
    mo_id: str,
    good_qty: float,
    scrap_qty: float = 0.0,
    actual_hours: float = 0.0,
    report_date: str | None = None,
    operator: str = "车间班长",
    notes: str = "",
) -> dict[str, Any]:
    return _exec_loop.report_work_order(
        conn,
        mo_id=mo_id,
        good_qty=good_qty,
        scrap_qty=scrap_qty,
        actual_hours=actual_hours,
        report_date=report_date,
        operator=operator,
        notes=notes,
        deps=_exec_deps(),
    )


def receipt_finished_goods(
    conn: sqlite3.Connection,
    *,
    mo_id: str,
    qty: float,
    warehouse_code: str = "WH-DG",
    production_date: str | None = None,
    auto_release: bool = False,
    operator: str = "仓库管理员",
) -> dict[str, Any]:
    return _exec_loop.receipt_finished_goods(
        conn,
        mo_id=mo_id,
        qty=qty,
        warehouse_code=warehouse_code,
        production_date=production_date,
        auto_release=auto_release,
        operator=operator,
        deps=_exec_deps(),
    )


def release_finished_batch(
    conn: sqlite3.Connection,
    *,
    batch_no: str = "",
    mo_id: str = "",
    decision: str = "release",
    actor: str = "质检员",
) -> dict[str, Any]:
    return _exec_loop.release_finished_batch(
        conn, batch_no=batch_no, mo_id=mo_id, decision=decision, actor=actor, deps=_exec_deps()
    )


def ensure_initial_finished_batches(conn: sqlite3.Connection) -> int:
    return _exec_loop.ensure_initial_finished_batches(conn, deps=_exec_deps())


def ship_sales_order(
    conn: sqlite3.Connection,
    *,
    order_id: str | None = None,
    sku_id: str | None = None,
    qty: float | None = None,
    customer: str = "",
    channel: str = "",
    ship_date: str | None = None,
    warehouse_code: str | None = None,
    actor: str = "仓库发货员",
    refresh_forecast: bool = False,
) -> dict[str, Any]:
    return _exec_loop.ship_sales_order(
        conn,
        order_id=order_id,
        sku_id=sku_id,
        qty=qty,
        customer=customer,
        channel=channel,
        ship_date=ship_date,
        warehouse_code=warehouse_code,
        actor=actor,
        refresh_forecast=refresh_forecast,
        deps=_exec_deps(),
    )


def get_execution_dashboard(conn: sqlite3.Connection, factory: str | None = None) -> dict[str, Any]:
    return _exec_loop.get_execution_dashboard(conn, factory=factory, deps=_exec_deps())


def import_reports_bulk(conn: sqlite3.Connection, content: bytes, filename: str, actor: str = "车间班长") -> dict[str, Any]:
    return _exec_loop.import_reports_bulk(conn, content, filename, actor=actor, deps=_exec_deps())


def import_receipts_bulk(conn: sqlite3.Connection, content: bytes, filename: str, actor: str = "仓库管理员") -> dict[str, Any]:
    return _exec_loop.import_receipts_bulk(conn, content, filename, actor=actor, deps=_exec_deps())


def import_shipments_bulk(
    conn: sqlite3.Connection,
    content: bytes,
    filename: str,
    actor: str = "仓库发货员",
    *,
    default_ship_date: str | None = None,
    refresh_forecast: bool = False,
) -> dict[str, Any]:
    return _exec_loop.import_shipments_bulk(
        conn,
        content,
        filename,
        actor=actor,
        default_ship_date=default_ship_date,
        refresh_forecast=refresh_forecast,
        deps=_exec_deps(),
    )
