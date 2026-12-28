"""APS 核心博弈层闭环引擎（阶段二 & 阶段三）：
1. 实时红绿灯校验（green / red / yellow_override）与待补采提醒元数据；
2. 甘特图三向调节后端：检修窗平移/压缩、产线日产能与节拍调整（联动重算工时与产能日历）；
3. 4 大人工干预动作 + 黄色警告兜底放行（催采购改 ETA、挪用远期公用料并挂待补采、启用替代料、拆单/加班、带警告放行）；
4. 向下输出：车间生产派工单 + 仓库领料清单（按车间 → 产线 → 日期 → SKU 汇总）。
"""

from __future__ import annotations

import re
import sqlite3
from backend.app.db.repositories import capacity_repo
from backend.app.db.repositories import inventory_repo
from backend.app.db.repositories import aps_schedule_repo, mfg_engineering_repo, work_order_repo
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from backend.app.db.cache import bump_write_version
from backend.app.db.connection import append_audit, now_iso


def ensure_intervention_table(conn: sqlite3.Connection) -> None:
    from backend.app.db import migrations

    migrations.ensure_v4_schema_columns(conn)
    try:
        from backend.app.db.adapter import column_exists

        if not column_exists(conn, "work_orders", "supervisor_unfrozen"):
            conn.execute("ALTER TABLE work_orders ADD COLUMN supervisor_unfrozen INTEGER NOT NULL DEFAULT 0")
    except Exception:
        pass
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS aps_wo_interventions (
            mo_id TEXT PRIMARY KEY,
            check_status TEXT NOT NULL DEFAULT '',
            override_reason TEXT NOT NULL DEFAULT '',
            replenish_warning TEXT NOT NULL DEFAULT '',
            overtime_hours REAL NOT NULL DEFAULT 0,
            expedite_note TEXT NOT NULL DEFAULT '',
            updated_by TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sku_line_rates (
            sku_id TEXT NOT NULL,
            line_code TEXT NOT NULL,
            net_rate REAL NOT NULL DEFAULT 60.0,
            eff_factor REAL NOT NULL DEFAULT 1.0,
            is_primary INTEGER NOT NULL DEFAULT 0,
            is_enabled INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (sku_id, line_code)
        )
        """
    )
    try:
        from backend.app.db.adapter import column_exists

        if not column_exists(conn, "sku_line_rates", "is_enabled"):
            conn.execute("ALTER TABLE sku_line_rates ADD COLUMN is_enabled INTEGER NOT NULL DEFAULT 1")
    except Exception:
        pass
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS line_daily_calendar (
            line_code TEXT NOT NULL,
            plan_date TEXT NOT NULL,
            shift_mode TEXT NOT NULL DEFAULT 'standard',
            base_hours REAL NOT NULL DEFAULT 8.0,
            overtime_hours REAL NOT NULL DEFAULT 0.0,
            is_off INTEGER NOT NULL DEFAULT 0,
            overtime_cost_rate REAL NOT NULL DEFAULT 1240.0,
            notes TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (line_code, plan_date)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS shortage_allocations (
            sku_id TEXT NOT NULL,
            channel_name TEXT NOT NULL,
            priority_rank INTEGER NOT NULL DEFAULT 1,
            share_pct REAL NOT NULL DEFAULT 25.0,
            updated_at TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (sku_id, channel_name)
        )
        """
    )


DEFAULT_ALLOCATION_CHANNELS: tuple[tuple[str, int, float], ...] = (
    ("华南商超直供", 1, 35.0),
    ("华东电商大促", 2, 30.0),
    ("华北KA连锁", 3, 20.0),
    ("特通/大宗渠道", 4, 15.0),
)



def _refresh_aps_after_mutation(
    conn: sqlite3.Connection,
    factory: str = "all",
    *,
    plan_id: str = "方案C",
    horizon_days: int = 14,
) -> dict[str, Any]:
    """统一清理 APS 生效缓存、递增写版本号并重算最新总览。"""
    from backend.app.services import aps

    from backend.app.db.repositories.aps_schedule_repo import invalidate_active_schedule
    invalidate_active_schedule(conn, reason="aps_closed_loop.py")
    bump_write_version(conn)
    return aps.get_aps_overview(conn, factory=factory, plan_id=plan_id, horizon_days=horizon_days)


def _snapshot_before_aps_mutation(conn: sqlite3.Connection, action_label: str, target_ref: str, actor: str) -> str:
    from backend.app.services import snapshots as snapshot_service

    return snapshot_service.create_snapshot(
        conn,
        domain="plan_bundle",
        action_label=action_label,
        target_ref=target_ref,
        actor=actor,
    )


from backend.app.services.aps_solver import _is_category_compatible, get_sku_line_rates as _solver_get_sku_line_rates


def get_sku_line_rates(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    """确保介入表已建后委托 aps_solver.get_sku_line_rates（消除 aps <-> aps_closed_loop 互引）。"""
    ensure_intervention_table(conn)
    return _solver_get_sku_line_rates(conn)


def build_sku_rows_by_line(
    conn: sqlite3.Connection,
    items: list[dict[str, Any]],
    sku_line_rates: dict[str, dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """为 Y 轴「产线 ▸ 多 SKU」双层折叠甘特图构建每条产线下的独立 SKU 子行元数据。"""
    by_line: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for it in items:
        lc = str(it.get("line_code") or "")
        sid = str(it.get("sku_id") or "")
        if not lc or not sid:
            continue
        rinfo = sku_line_rates.get(f"{sid}@{lc}") or {}
        entry = by_line[lc].get(sid)
        if entry is None:
            entry = {
                "sku_id": sid,
                "sku_name": str(it.get("sku_name") or sid),
                "line_code": lc,
                "net_rate": float(rinfo.get("net_rate") or it.get("net_rate") or 60.0),
                "eff_factor": float(rinfo.get("eff_factor") or 1.0),
                "is_primary": bool(rinfo.get("is_primary", True)),
                "job_count": 0,
                "total_qty": 0.0,
                "total_hours": 0.0,
            }
            by_line[lc][sid] = entry
        entry["job_count"] += 1
        entry["total_qty"] = round(entry["total_qty"] + float(it.get("plan_qty") or 0.0), 0)
        entry["total_hours"] = round(entry["total_hours"] + float(it.get("plan_hours") or 0.0), 1)

    return {
        lc: sorted(sku_map.values(), key=lambda x: (-x["total_hours"], x["sku_id"]))
        for lc, sku_map in by_line.items()
    }


def get_undo_history(conn: sqlite3.Connection, limit: int = 8) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT snapshot_id, action_label, target_ref, actor, created_at
        FROM operation_snapshots
        WHERE domain = 'plan_bundle' AND status = '可回滚'
        ORDER BY created_at DESC, snapshot_id DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]


def undo_last_aps_action(
    conn: sqlite3.Connection,
    *,
    snapshot_id: str | None = None,
    factory: str = "all",
    actor: str = "排程员",
) -> dict[str, Any]:
    """一键撤销最近一次 APS / 需求人工干预操作并刷新 14 天排程。"""
    from backend.app.services import aps, snapshots as snapshot_service

    target_snap = snapshot_id
    if not target_snap:
        hist = get_undo_history(conn, limit=1)
        if not hist:
            raise ValueError("当前没有可撤销的操作记录")
        target_snap = str(hist[0]["snapshot_id"])
    res = snapshot_service.rollback_snapshot(conn, snapshot_id=target_snap, actor=actor)
    bump_write_version(conn)
    ov = aps.get_aps_overview(conn, factory=factory, plan_id="方案C", horizon_days=14)
    return {
        "undone_snapshot_id": target_snap,
        "detail": res.get("detail") or "已撤销上一步操作",
        "overview": ov,
    }


def enrich_aps_items_with_traffic_light(
    conn: sqlite3.Connection,
    items: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """为每笔排程工单注入实时红绿灯状态、缺口明细、待补采提醒及可借调远期单列表。"""
    ensure_intervention_table(conn)
    inv_map = {
        str(r["mo_id"]): dict(r)
        for r in conn.execute("SELECT * FROM aps_wo_interventions").fetchall()
    }
    # 可借调的远期弹性工单（第 2 周且非冻结且齐套）
    donor_candidates = [
        {
            "mo_id": str(it["mo_id"]),
            "sku_id": str(it["sku_id"]),
            "sku_name": str(it["sku_name"]),
            "line_name": str(it.get("line_name") or it.get("line_code") or ""),
            "due_date": str(it.get("due_date") or ""),
            "plan_qty": float(it.get("plan_qty") or 0.0),
        }
        for it in items
        if not bool(it.get("is_frozen") or it.get("locked"))
        and str(it.get("kitting_status") or "") == "齐套"
        and (it.get("start_day") is None or int(it.get("start_day") or 0) >= 5)
    ]

    meta_by_mo: dict[str, dict[str, Any]] = {}
    for it in items:
        mid = str(it.get("mo_id") or "")
        rec = inv_map.get(mid) or {}
        issues: list[str] = []
        is_shortage = str(it.get("status") or "") == "缺料待排" or str(it.get("kitting_status") or "") == "缺料"
        is_late = str(it.get("status") or "") == "排不下" or it.get("on_time") is False

        if is_shortage:
            detail = str(it.get("shortage_detail") or "关键原料/包材库存不足")
            issues.append(f"物料齐套红灯：{detail}")
        if is_late:
            rc_type = str(it.get("root_cause_type") or "")
            rc_detail = str(it.get("root_cause_detail") or "")
            if rc_type == "设备故障/检修顺延" and rc_detail:
                issues.append(f"设备故障顺延红灯：{rc_detail}")
            else:
                issues.append(f"交期/班次红灯：排产完工日超出承诺交期 {it.get('due_date') or ''}")

        saved_status = str(rec.get("check_status") or "")
        if saved_status == "yellow_override":
            check_status = "yellow_override"
        elif issues:
            check_status = "red"
        else:
            check_status = "green"

        replenish_warning = str(rec.get("replenish_warning") or "")
        override_reason = str(rec.get("override_reason") or "")
        overtime_hours = float(rec.get("overtime_hours") or 0.0)

        it["check_status"] = check_status
        it["check_issues"] = issues
        it["replenish_warning"] = replenish_warning
        it["override_reason"] = override_reason
        it["overtime_hours_added"] = overtime_hours
        meta_by_mo[mid] = {
            "check_status": check_status,
            "check_issues": issues,
            "replenish_warning": replenish_warning,
            "override_reason": override_reason,
            "donor_candidates": [d for d in donor_candidates if d["mo_id"] != mid][:6],
        }
    return meta_by_mo


def get_line_capacities(conn: sqlite3.Connection, factory: str = "all") -> list[dict[str, Any]]:
    from backend.app.services import aps

    rows = conn.execute(
        """
        SELECT line_code, line_name, factory_code, category, hours_per_day, workdays_per_wk, net_rate
        FROM production_lines
        WHERE (? = 'all' OR factory_code = ?)
        ORDER BY line_code
        """,
        (factory or "all", factory or "all"),
    ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        lc = str(r["line_code"])
        hpd = float(r["hours_per_day"] or 8.0)
        rate = float(r["net_rate"] or 60.0)
        out.append(
            {
                "line_code": lc,
                "line_name": aps._format_line_display(lc, str(r["line_name"])),
                "factory_code": str(r["factory_code"]),
                "category": str(r["category"]),
                "hours_per_day": hpd,
                "workdays_per_wk": int(r["workdays_per_wk"] or 6),
                "net_rate": round(rate, 2),
                "daily_capacity_cases": round(rate * hpd, 0),
            }
        )
    out.sort(key=lambda x: aps._line_sort_key(x["line_code"]))
    return out


def update_line_capacity(
    conn: sqlite3.Connection,
    *,
    line_code: str,
    daily_capacity_cases: float | None = None,
    net_rate: float | None = None,
    hours_per_day: float | None = None,
    factory: str = "all",
    actor: str = "排程员",
) -> dict[str, Any]:
    """三向调节（长短）：调整产线日产能/工艺节拍，重算该线弹性工单所需工时与产能日历，甘特图条宽同步变窄/变宽。"""
    from backend.app.services import aps

    lc = line_code.strip().upper()
    row = conn.execute("SELECT * FROM production_lines WHERE line_code = ?", (lc,)).fetchone()
    if row is None:
        raise ValueError(f"未找到产线 {lc}")

    old_hpd = float(row["hours_per_day"] or 8.0)
    old_rate = float(row["net_rate"] or 60.0)
    old_daily = round(old_rate * old_hpd, 0)
    wk_days = int(row["workdays_per_wk"] or 6)

    _snapshot_before_aps_mutation(conn, f"调整产线日产能：{lc}", lc, actor)

    new_hpd = max(4.0, min(20.0, float(hours_per_day))) if hours_per_day is not None else old_hpd
    if daily_capacity_cases is not None and float(daily_capacity_cases) > 0:
        new_rate = round(max(10.0, float(daily_capacity_cases) / new_hpd), 2)
    elif net_rate is not None and float(net_rate) > 0:
        new_rate = round(max(10.0, float(net_rate)), 2)
    else:
        new_rate = old_rate

    new_daily = round(new_rate * new_hpd, 0)
    ratio = new_rate / max(old_rate, 1e-6)

    capacity_repo.update_line_fields(
        conn,
        lc,
        {"net_rate": new_rate, "hours_per_day": new_hpd, "weekly_hours": round(new_hpd * wk_days, 1)},
    )
    # 同步重算该产线工单所需工时（使甘特图工单条宽度真实变化）
    wo_rows = conn.execute("SELECT mo_id, plan_qty FROM work_orders WHERE line_code = ?", (lc,)).fetchall()
    for w in wo_rows:
        qty = float(w["plan_qty"] or 0.0)
        new_hours = round(max(0.25, qty / max(new_rate, 1.0)), 2)
        work_order_repo.update_work_order_fields(
            conn, str(w["mo_id"]), {"plan_hours": new_hours, "net_rate": new_rate}
        )
    # 同步更新周产能日历，驱动经营总览与销售预测向上回传联动
    capacity_repo.scale_line_calendar_caps(conn, lc, ratio)

    ov = _refresh_aps_after_mutation(conn, factory=factory, horizon_days=14)
    append_audit(
        conn,
        actor=actor,
        action_type="调整产线日产能与节拍",
        target_obj=f"{lc} ({row['line_name']})",
        before_val=f"日产能 {old_daily:,.0f} 箱/天（{old_rate:.1f} 箱/h）",
        after_val=f"日产能 {new_daily:,.0f} 箱/天（{new_rate:.1f} 箱/h）· 14天 OTD {ov['active_plan']['otd_pct']}%",
        approval_status="已生效",
        notes="三向调节（长短）：重算工单耗时与周产能日历",
    )
    return {
        "line_code": lc,
        "old_daily_capacity": old_daily,
        "new_daily_capacity": new_daily,
        "new_net_rate": new_rate,
        "overview": ov,
    }


_WO_PRIO_RANK: dict[str, int] = {"急": 0, "高": 1, "中": 2, "低": 3}


def _resolve_alt_supply(
    conn: sqlite3.Connection,
    applied_alt_rules: dict[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """解析可用于替代主料的已审批替代料库存（已启用 material_alternates + 显式替换规则）。"""
    supply: dict[str, dict[str, Any]] = {}
    try:
        alt_rows = conn.execute(
            "SELECT material_id, alt_material_id, alt_material_name, available_qty, conversion_ratio, is_enabled FROM material_alternates"
        ).fetchall()
    except Exception:
        alt_rows = []
    for r in alt_rows:
        if int(r["is_enabled"] or 0) != 1:
            continue
        ratio = max(0.0, float(r["conversion_ratio"] or 1.0))
        supply[str(r["material_id"])] = {
            "alt_material_id": str(r["alt_material_id"]),
            "alt_material_name": str(r["alt_material_name"] or r["alt_material_id"]),
            "available_qty": max(0.0, float(r["available_qty"] or 0.0) * ratio),
        }
    if applied_alt_rules:
        inv_map = {
            str(r["material_id"]): dict(r)
            for r in conn.execute("SELECT material_id, on_hand, in_transit FROM material_inventory").fetchall()
        }
        for raw_mid, spec in applied_alt_rules.items():
            mid = str(raw_mid)
            if spec is None:
                continue
            if isinstance(spec, str):
                alt_id = spec.strip()
                alt_name = alt_id
                avail: float | None = None
                for r in alt_rows:
                    if str(r["material_id"]) == mid and str(r["alt_material_id"]) == alt_id:
                        avail = float(r["available_qty"] or 0.0) * float(r["conversion_ratio"] or 1.0)
                        alt_name = str(r["alt_material_name"] or alt_id)
                        break
                if avail is None:
                    for r in alt_rows:
                        if str(r["material_id"]) == mid:
                            avail = float(r["available_qty"] or 0.0) * float(r["conversion_ratio"] or 1.0)
                            alt_name = str(r["alt_material_name"] or alt_id)
                            break
                if avail is None:
                    q = inv_map.get(alt_id)
                    avail = (float(q["on_hand"] or 0.0) + float(q["in_transit"] or 0.0)) if q else 0.0
                supply[mid] = {"alt_material_id": alt_id, "alt_material_name": alt_name, "available_qty": max(0.0, float(avail))}
            elif isinstance(spec, dict):
                alt_id = str(spec.get("alt_material_id") or "")
                alt_name = str(spec.get("alt_material_name") or alt_id or mid)
                raw_avail = spec.get("available_qty")
                if raw_avail is None:
                    q = inv_map.get(alt_id)
                    raw_avail = (float(q["on_hand"] or 0.0) + float(q["in_transit"] or 0.0)) if q else 0.0
                ratio = max(0.0, float(spec.get("conversion_ratio") or 1.0))
                supply[mid] = {
                    "alt_material_id": alt_id,
                    "alt_material_name": alt_name,
                    "available_qty": max(0.0, float(raw_avail) * ratio),
                }
    return supply


def evaluate_wo_kitting(
    conn: sqlite3.Connection,
    sku_id: str,
    qty: float,
    *,
    exclude_mo_id: str | None = None,
    applied_alt_rules: dict[str, Any] | None = None,
    due_date: str | None = None,
    extra_borrow_in: dict[str, float] | None = None,
    extra_borrow_out: dict[str, float] | None = None,
) -> dict[str, Any]:
    """KB-010 单一权威齐套评估：真实多级 BOM 展开 + 同窗口既有工单累计占用 + 在途 ETA 门控。

    规则（与既有齐套口径一致）：
    1. 按多级 BOM（含损耗率）展开本工单的全部物料需求；
    2. 交期不晚于本单的既有未完工工单优先占用现货与在途（交期顺序占用，缺料工单不重复占用）；
    3. 本单可用量 = 剩余现货 + ETA ≤ 本单交期的剩余在途（+ 借入 - 借出）+ 已审批替代料可用量；
    4. 任一物料仍存在缺口即判 `缺料` 并返回逐项 `missing_materials`，绝不硬编码 `齐套`。
    """
    from backend.app.services import sop

    qty_f = round(float(qty or 0.0), 2)
    due_s = str(due_date or "").strip()[:10]
    if not due_s and exclude_mo_id:
        row_d = conn.execute("SELECT due_date FROM work_orders WHERE mo_id = ?", (exclude_mo_id,)).fetchone()
        if row_d is not None and row_d["due_date"]:
            due_s = str(row_d["due_date"])[:10]

    empty_result = {
        "sku_id": sku_id,
        "qty": qty_f,
        "due_date": due_s,
        "kitting_status": "齐套",
        "missing_materials": [],
        "shortage_detail": "",
        "max_gap_ratio": 0.0,
        "mat_demand_total": 0.0,
        "mat_gap_total": 0.0,
    }
    if qty_f <= 0:
        return empty_result

    bom_graph = sop._load_bom_graph(conn)
    leaves = sop._explode_bom_recursive(bom_graph, sku_id, qty_f)
    if not leaves:
        return empty_result

    needs: dict[str, dict[str, Any]] = {}
    for leaf in leaves:
        mid = str(leaf["material_id"])
        rec = needs.setdefault(
            mid,
            {
                "material_id": mid,
                "material_name": str(leaf.get("material_name") or mid),
                "unit": str(leaf.get("unit") or ""),
                "need": 0.0,
            },
        )
        rec["need"] += float(leaf.get("req_qty") or 0.0)

    inv_map = {
        str(r["material_id"]): dict(r)
        for r in conn.execute(
            "SELECT material_id, material_name, on_hand, in_transit, eta_date, unit FROM material_inventory"
        ).fetchall()
    }
    oh_rem: dict[str, float] = {mid: max(0.0, float(m.get("on_hand") or 0.0)) for mid, m in inv_map.items()}
    tr_rem: dict[str, float] = {mid: max(0.0, float(m.get("in_transit") or 0.0)) for mid, m in inv_map.items()}

    # 同窗口既有工单按交期顺序优先占用物料（现货优先，其次在途；排除本工单自身）
    try:
        wo_rows = conn.execute(
            """
            SELECT mo_id, sku_id, plan_qty, due_date, priority, kitting_status, exec_status
            FROM work_orders
            """
        ).fetchall()
    except Exception:
        wo_rows = conn.execute(
            "SELECT mo_id, sku_id, plan_qty, due_date, priority, kitting_status FROM work_orders"
        ).fetchall()
    prior_wos: list[dict[str, Any]] = []
    for r in wo_rows:
        rd = dict(r)
        mid_mo = str(rd.get("mo_id") or "")
        if exclude_mo_id and mid_mo == exclude_mo_id:
            continue
        kst = str(rd.get("kitting_status") or "")
        exst = str(rd.get("exec_status") or "")
        if kst in ("已取消", "已完工") or exst in ("已取消", "已完工", "已完成"):
            continue
        mo_due = str(rd.get("due_date") or "")[:10]
        if due_s and mo_due and mo_due > due_s:
            continue
        prior_wos.append(rd)
    prior_wos.sort(
        key=lambda x: (
            str(x.get("due_date") or ""),
            _WO_PRIO_RANK.get(str(x.get("priority") or "中"), 2),
            str(x.get("mo_id") or ""),
        )
    )
    for pwo in prior_wos:
        p_qty = float(pwo.get("plan_qty") or 0.0)
        if p_qty <= 0:
            continue
        for leaf in sop._explode_bom_recursive(bom_graph, str(pwo.get("sku_id") or ""), p_qty):
            mid = str(leaf["material_id"])
            req = float(leaf.get("req_qty") or 0.0)
            if req <= 0:
                continue
            take_oh = min(oh_rem.get(mid, 0.0), req)
            oh_rem[mid] = max(0.0, oh_rem.get(mid, 0.0) - take_oh)
            left = req - take_oh
            if left > 1e-9:
                take_tr = min(tr_rem.get(mid, 0.0), left)
                tr_rem[mid] = max(0.0, tr_rem.get(mid, 0.0) - take_tr)

    alt_supply = _resolve_alt_supply(conn, applied_alt_rules)
    borrow_in = {str(k): float(v) for k, v in (extra_borrow_in or {}).items()}
    borrow_out = {str(k): float(v) for k, v in (extra_borrow_out or {}).items()}

    missing: list[dict[str, Any]] = []
    demand_total = 0.0
    gap_total = 0.0
    max_ratio = 0.0
    for mid in sorted(needs):
        meta = needs[mid]
        req = float(meta["need"])
        demand_total += req
        m = inv_map.get(mid)
        if m is None:
            avail = 0.0
        else:
            avail = oh_rem.get(mid, 0.0)
            eta_s = str(m.get("eta_date") or "").strip()[:10]
            if eta_s and due_s and eta_s <= due_s:
                avail += tr_rem.get(mid, 0.0)
        avail += borrow_in.get(mid, 0.0)
        avail -= borrow_out.get(mid, 0.0)
        avail = max(0.0, avail)
        if avail + 1e-6 >= req:
            continue
        gap = req - avail
        alt = alt_supply.get(mid)
        if alt:
            alt_left = max(0.0, float(alt.get("available_qty") or 0.0) - borrow_out.get(f"ALT::{mid}", 0.0))
            if alt_left > 0:
                gap = max(0.0, gap - alt_left)
                avail = min(req, avail + min(req - avail, alt_left))
        if gap <= 1e-6:
            continue
        ratio = gap / max(req, 1e-6)
        max_ratio = max(max_ratio, ratio)
        gap_total += gap
        missing.append(
            {
                "material_id": mid,
                "material_name": str(meta["material_name"] or (m or {}).get("material_name") or mid),
                "unit": str(meta.get("unit") or (m or {}).get("unit") or ""),
                "need": round(req, 2),
                "available": round(avail, 2),
                "gap": round(gap, 2),
            }
        )

    shortage_detail = "；".join(
        f"{x['material_name']}({x['material_id']}) 缺 {x['gap']:.1f}{x['unit']}" for x in missing
    )
    return {
        "sku_id": sku_id,
        "qty": qty_f,
        "due_date": due_s,
        "kitting_status": "缺料" if missing else "齐套",
        "missing_materials": missing,
        "shortage_detail": shortage_detail,
        "max_gap_ratio": round(max_ratio, 3),
        "mat_demand_total": round(demand_total, 2),
        "mat_gap_total": round(gap_total, 2),
    }


def sync_work_order_kitting(conn: sqlite3.Connection, mo_id: str, result: dict[str, Any]) -> None:
    """把权威齐套评估结果如实写回工单（供所有建单/改单/干预动作统一调用）。"""
    work_order_repo.update_work_order_fields(
        conn,
        mo_id,
        {
            "kitting_status": str(result.get("kitting_status") or "缺料"),
            "shortage_detail": str(result.get("shortage_detail") or ""),
            "mat_demand_total": round(float(result.get("mat_demand_total") or 0.0), 2),
            "mat_gap_total": round(float(result.get("mat_gap_total") or 0.0), 2),
            "max_gap_ratio": round(float(result.get("max_gap_ratio") or 0.0), 3),
        },
    )


def apply_wo_intervention(
    conn: sqlite3.Connection,
    *,
    mo_id: str,
    action: str,
    new_eta_date: str = "",
    donor_mo_id: str = "",
    material_id: str = "",
    split_qty: float = 0.0,
    overtime_hours: int = 0,
    reason: str = "",
    factory: str = "all",
    actor: str = "排程员",
) -> dict[str, Any]:
    """工单红灯 4 大人工干预动作 + 黄色警告兜底放行，全部落库并写入治理中心审计留痕。"""
    from backend.app.services import aps, sop

    ensure_intervention_table(conn)
    wo = conn.execute("SELECT * FROM work_orders WHERE mo_id = ?", (mo_id,)).fetchone()
    if wo is None:
        raise ValueError(f"未找到工单 {mo_id}")

    _snapshot_before_aps_mutation(conn, f"工单人工干预({action})：{mo_id}", mo_id, actor)

    ts = now_iso()
    act = action.strip().lower()
    receipt = ""

    if act == "expedite_po":
        eta = (new_eta_date or str(wo["due_date"])[:10]).strip()[:10]
        target_mid = material_id.strip()
        if not target_mid:
            # 从 shortage_detail 或缺料表定位首个缺料
            m_row = conn.execute(
                "SELECT material_id, material_name FROM material_inventory WHERE status = '缺料' ORDER BY plan_week_gap DESC LIMIT 1"
            ).fetchone()
            target_mid = str(m_row["material_id"]) if m_row else "M-003"
        inventory_repo.update_material_fields(
            conn,
            target_mid,
            {"eta_date": eta, "status": "齐套充足", "plan_week_gap": 0},
        )
        exp_res = evaluate_wo_kitting(
            conn,
            str(wo["sku_id"]),
            float(wo["plan_qty"] or 0.0),
            exclude_mo_id=mo_id,
            due_date=str(wo["due_date"] or "")[:10],
        )
        sync_work_order_kitting(conn, mo_id, exp_res)
        work_order_repo.upsert_wo_intervention(
            conn,
            {
                "mo_id": mo_id,
                "check_status": "green" if exp_res["kitting_status"] == "齐套" else "red",
                "expedite_note": f"采购加急：{target_mid} ETA 提前至 {eta}",
                "updated_by": actor,
                "updated_at": ts,
            },
        )
        receipt = f"PO-EXP-{mo_id.replace('MO-', '')}"
        append_audit(
            conn,
            actor=actor,
            action_type="人工干预·催采购提前",
            target_obj=f"{mo_id} / {target_mid}",
            before_val=f"缺料拦截 ({wo['shortage_detail'] or '缺料'})",
            after_val=f"采购加急单 {receipt} · ETA 调整至 {eta} · 齐套校验 {exp_res['kitting_status']}"
            + (f"（{exp_res['shortage_detail']}）" if exp_res["shortage_detail"] else ""),
            approval_status="已生效",
            notes=reason or "催采购提前到货解锁齐套",
        )

    elif act == "borrow_shared_material":
        from backend.app.services import sop as sop_svc

        bom_graph = sop_svc._load_bom_graph(conn)
        tgt_sku = str(wo["sku_id"])
        tgt_qty = float(wo["plan_qty"] or 0.0)
        tgt_due = str(wo["due_date"] or "")[:10]
        pre_res = evaluate_wo_kitting(conn, tgt_sku, tgt_qty, exclude_mo_id=mo_id, due_date=tgt_due)
        missing_map: dict[str, float] = {
            str(x["material_id"]): float(x["gap"]) for x in pre_res["missing_materials"]
        }
        if not missing_map:
            raise ValueError(f"工单 {mo_id} 当前已齐套，无需借调物料")

        def _wo_material_needs(w_sku: str, w_qty: float) -> dict[str, float]:
            out: dict[str, float] = {}
            for leaf in sop_svc._explode_bom_recursive(bom_graph, w_sku, w_qty):
                mid_l = str(leaf["material_id"])
                out[mid_l] = out.get(mid_l, 0.0) + float(leaf.get("req_qty") or 0.0)
            return out

        tgt_need = _wo_material_needs(tgt_sku, tgt_qty)
        donor = donor_mo_id.strip()
        if not donor:
            cand_rows = conn.execute(
                "SELECT mo_id, sku_id, plan_qty, kitting_status FROM work_orders WHERE mo_id != ? AND is_frozen = 0 ORDER BY due_date DESC",
                (mo_id,),
            ).fetchall()
            picked = ""
            for c in cand_rows:
                if str(c["kitting_status"] or "") != "齐套":
                    continue
                if set(_wo_material_needs(str(c["sku_id"]), float(c["plan_qty"] or 0.0))).intersection(tgt_need):
                    picked = str(c["mo_id"])
                    break
            if not picked:
                for c in cand_rows:
                    if set(_wo_material_needs(str(c["sku_id"]), float(c["plan_qty"] or 0.0))).intersection(tgt_need):
                        picked = str(c["mo_id"])
                        break
            if not picked:
                raise ValueError("未找到与本单存在共同物料的远期可借调工单")
            donor = picked
        if donor == mo_id:
            raise ValueError("借出工单不能与缺料工单相同")
        d_wo = conn.execute("SELECT * FROM work_orders WHERE mo_id = ?", (donor,)).fetchone()
        if d_wo is None:
            raise ValueError(f"借出工单不存在：{donor}")
        if int(d_wo["is_frozen"] or 0) == 1:
            raise ValueError(f"借出工单 {donor} 处于冻结锁定区，禁止借调物料")
        donor_sku = str(d_wo["sku_id"])
        donor_qty = float(d_wo["plan_qty"] or 0.0)
        donor_due = str(d_wo["due_date"] or "")[:10]
        donor_need = _wo_material_needs(donor_sku, donor_qty)
        shared = [mid_b for mid_b in tgt_need if mid_b in donor_need]
        if not shared:
            raise ValueError(
                f"借出工单 {donor}（{donor_sku}）与缺料单 {mo_id}（{tgt_sku}）无共同物料，禁止借料"
            )
        borrow_qty: dict[str, float] = {}
        for mid_b in shared:
            base_claim = float(missing_map[mid_b]) if float(missing_map.get(mid_b, 0.0)) > 0 else float(tgt_need[mid_b])
            bq = min(base_claim, float(donor_need[mid_b]))
            if bq > 1e-6:
                borrow_qty[mid_b] = round(bq, 2)
        if not borrow_qty:
            raise ValueError(f"借出工单 {donor} 无可用物料配额可借给 {mo_id}")

        tgt_res = evaluate_wo_kitting(
            conn, tgt_sku, tgt_qty, exclude_mo_id=mo_id, due_date=tgt_due, extra_borrow_in=borrow_qty
        )
        sync_work_order_kitting(conn, mo_id, tgt_res)
        don_res = evaluate_wo_kitting(
            conn, donor_sku, donor_qty, exclude_mo_id=donor, due_date=donor_due, extra_borrow_out=borrow_qty
        )
        sync_work_order_kitting(conn, donor, don_res)
        borrow_desc = "、".join(f"{k}×{v:g}" for k, v in borrow_qty.items())

        work_order_repo.upsert_wo_intervention(
            conn,
            {
                "mo_id": mo_id,
                "check_status": "green" if tgt_res["kitting_status"] == "齐套" else "red",
                "expedite_note": f"已向远期单 {donor} 借调公用原料 {borrow_desc}",
                "updated_by": actor,
                "updated_at": ts,
            },
        )
        warn_txt = f"待补采提醒：公用料 {borrow_desc} 已借调给 {mo_id}（本单校验 {don_res['kitting_status']}）"
        if don_res["shortage_detail"]:
            warn_txt += f"；缺料：{don_res['shortage_detail']}"
        work_order_repo.upsert_wo_intervention(
            conn,
            {
                "mo_id": donor,
                "check_status": "green" if don_res["kitting_status"] == "齐套" else "red",
                "replenish_warning": warn_txt,
                "updated_by": actor,
                "updated_at": ts,
            },
        )
        receipt = f"BORROW-{mo_id}-FROM-{donor}"
        append_audit(
            conn,
            actor=actor,
            action_type="人工干预·挪用远期公用料",
            target_obj=f"{mo_id} ← {donor}",
            before_val="当前工单缺料红灯",
            after_val=(
                f"{mo_id} 校验 {tgt_res['kitting_status']}"
                + (f"（仍缺：{tgt_res['shortage_detail']}）" if tgt_res["shortage_detail"] else "")
                + f"；{donor} 校验 {don_res['kitting_status']}（借出 {borrow_desc}），挂载「待补采提醒」"
            ),
            approval_status="已生效",
            notes=reason or warn_txt,
        )

    elif act == "use_alternate":
        target_mid = material_id.strip()
        if not target_mid:
            pre_alt = evaluate_wo_kitting(
                conn,
                str(wo["sku_id"]),
                float(wo["plan_qty"] or 0.0),
                exclude_mo_id=mo_id,
                due_date=str(wo["due_date"] or "")[:10],
            )
            if pre_alt["missing_materials"]:
                target_mid = str(pre_alt["missing_materials"][0]["material_id"])
        if not target_mid:
            target_mid = "M-003"
        alt_enabled = True
        try:
            sop.toggle_material_alternate(conn, target_mid, enabled=True, actor=actor)
        except ValueError:
            alt_enabled = False
        alt_res = evaluate_wo_kitting(
            conn,
            str(wo["sku_id"]),
            float(wo["plan_qty"] or 0.0),
            exclude_mo_id=mo_id,
            due_date=str(wo["due_date"] or "")[:10],
        )
        sync_work_order_kitting(conn, mo_id, alt_res)
        work_order_repo.upsert_wo_intervention(
            conn,
            {
                "mo_id": mo_id,
                "check_status": "green" if alt_res["kitting_status"] == "齐套" else "red",
                "expedite_note": f"已启用审批替代料（主料 {target_mid}{'' if alt_enabled else '，未找到已审批替代料台账'}）",
                "updated_by": actor,
                "updated_at": ts,
            },
        )
        receipt = f"ALT-{target_mid}-{mo_id}"
        append_audit(
            conn,
            actor=actor,
            action_type="人工干预·启用替代料",
            target_obj=f"{mo_id} / {target_mid}",
            before_val="缺料拦截",
            after_val=(
                f"启用已审批替代料后齐套校验 {alt_res['kitting_status']}"
                + (f"（仍缺：{alt_res['shortage_detail']}）" if alt_res["shortage_detail"] else "")
            ),
            approval_status="已生效",
            notes=reason or "APS 抽屉一键启用替代料",
        )

    elif act == "split_or_overtime":
        cur_qty = float(wo["plan_qty"] or 0.0)
        cur_hours = float(wo["plan_hours"] or 4.0)
        details: list[str] = []
        if split_qty > 0 and split_qty < cur_qty:
            rem_qty = round(cur_qty - split_qty, 0)
            ratio = split_qty / max(cur_qty, 1.0)
            first_h = round(max(0.25, cur_hours * ratio), 2)
            rem_h = round(max(0.25, cur_hours - first_h), 2)
            work_order_repo.update_work_order_fields(
                conn, mo_id, {"plan_qty": round(split_qty, 0), "plan_hours": first_h}
            )
            wo_due = str(wo["due_date"] or "")[:10]
            first_res = evaluate_wo_kitting(
                conn, str(wo["sku_id"]), round(split_qty, 0), exclude_mo_id=mo_id, due_date=wo_due
            )
            sync_work_order_kitting(conn, mo_id, first_res)
            rem_mo = f"{mo_id}-B"
            try:
                rem_due = (date.fromisoformat(wo_due) + timedelta(days=4)).isoformat()
            except ValueError:
                rem_due = wo_due
            rem_res = evaluate_wo_kitting(
                conn, str(wo["sku_id"]), rem_qty, exclude_mo_id=rem_mo, due_date=rem_due
            )
            work_order_repo.upsert_work_order(
                conn,
                {
                    "mo_id": rem_mo,
                    "sku_id": str(wo["sku_id"]),
                    "sku_name": str(wo["sku_name"]),
                    "line_code": str(wo["line_code"]),
                    "line_name": str(wo["line_name"]),
                    "factory_code": str(wo["factory_code"]),
                    "plan_qty": rem_qty,
                    "plan_hours": rem_h,
                    "setup_hours": float(wo["setup_hours"] or 0.25),
                    "net_rate": float(wo["net_rate"] or 60.0),
                    "due_date": rem_due,
                    "priority": str(wo["priority"] or "中"),
                    "is_frozen": 0,
                    "kitting_status": str(rem_res["kitting_status"]),
                    "shortage_detail": str(rem_res["shortage_detail"]),
                    "mat_demand_total": round(float(rem_res["mat_demand_total"]), 2),
                    "mat_gap_total": round(float(rem_res["mat_gap_total"]), 2),
                    "max_gap_ratio": round(float(rem_res["max_gap_ratio"]), 3),
                    "freeze_note": f"拆单剩余批次（源单 {mo_id}）",
                    "notes": f"由 {mo_id} 拆分出的尾单（齐套校验 {rem_res['kitting_status']}）",
                },
            )
            details.append(
                f"拆单：批1 {split_qty:,.0f} 箱（校验 {first_res['kitting_status']}） + 尾单 {rem_mo} ({rem_qty:,.0f} 箱，校验 {rem_res['kitting_status']})"
            )
        if overtime_hours in (4, 8):
            lc = str(wo["line_code"])
            # 仅写入当日临时加班日历，严禁污染 production_lines.weekly_hours 主数据
            sched_row = conn.execute(
                "SELECT start_date FROM active_aps_schedule WHERE mo_id = ? LIMIT 1", (mo_id,)
            ).fetchone()
            ot_date = ""
            if sched_row is not None and sched_row["start_date"]:
                ot_date = str(sched_row["start_date"])[:10]
            if not ot_date and str(wo["pinned_start_date"] or "").strip():
                ot_date = str(wo["pinned_start_date"])[:10]
            if not ot_date and str(wo["due_date"] or "").strip():
                ot_date = str(wo["due_date"])[:10]
            if not ot_date:
                cfg_row = conn.execute("SELECT as_of_date FROM enterprise_config WHERE id = 1").fetchone()
                ot_date = str(cfg_row["as_of_date"])[:10] if cfg_row and cfg_row["as_of_date"] else date.today().isoformat()
            try:
                ot_d_obj = date.fromisoformat(ot_date)
            except ValueError:
                ot_d_obj = date.today()
                ot_date = ot_d_obj.isoformat()
            lrow = conn.execute("SELECT hours_per_day FROM production_lines WHERE line_code = ?", (lc,)).fetchone()
            base_default = 0.0 if ot_d_obj.weekday() == 6 else float((lrow["hours_per_day"] if lrow else 8.0) or 8.0)
            cal_row = conn.execute(
                "SELECT shift_mode, base_hours, overtime_hours, is_off, overtime_cost_rate, notes FROM line_daily_calendar WHERE line_code = ? AND plan_date = ?",
                (lc, ot_date),
            ).fetchone()
            if cal_row is not None:
                new_base = 0.0 if int(cal_row["is_off"] or 0) == 1 and float(cal_row["base_hours"] or 0.0) <= 0 else float(cal_row["base_hours"] or 0.0)
                new_ot = float(cal_row["overtime_hours"] or 0.0) + float(overtime_hours)
                new_mode = str(cal_row["shift_mode"] or "standard")
                new_rate = float(cal_row["overtime_cost_rate"] or 1240.0)
                new_notes = (str(cal_row["notes"] or "") + f"；工单 {mo_id} 临时加班 +{overtime_hours}h").strip("；")
            else:
                new_base = base_default
                new_ot = float(overtime_hours)
                new_mode = "weekend_open" if ot_d_obj.weekday() == 6 else "standard"
                new_rate = 1240.0
                new_notes = f"工单 {mo_id} 临时加班 +{overtime_hours}h"
            conn.execute(
                """
                INSERT INTO line_daily_calendar (line_code, plan_date, shift_mode, base_hours, overtime_hours, is_off, overtime_cost_rate, notes, updated_at)
                VALUES (?,?,?,?,?,0,?,?,?)
                ON CONFLICT(line_code, plan_date) DO UPDATE SET
                    shift_mode=excluded.shift_mode, base_hours=excluded.base_hours,
                    overtime_hours=excluded.overtime_hours, is_off=0,
                    overtime_cost_rate=excluded.overtime_cost_rate, notes=excluded.notes, updated_at=excluded.updated_at
                """,
                (lc, ot_date, new_mode, round(new_base, 2), round(new_ot, 2), new_rate, new_notes, ts),
            )
            work_order_repo.upsert_wo_intervention(
                conn,
                {
                    "mo_id": mo_id,
                    "check_status": "green",
                    "overtime_hours": float(overtime_hours),
                    "expedite_note": f"当日临时加班 +{overtime_hours}h（{lc} @ {ot_date}）",
                    "updated_by": actor,
                    "updated_at": ts,
                },
            )
            details.append(f"当日临时加班 +{overtime_hours}h（{lc} @ {ot_date}，仅写日日历，不改主数据周工时）")
        if not details:
            raise ValueError("请指定合理的拆单数量或加班小时数（4h / 8h）")
        receipt = f"SPLIT-OT-{mo_id}"
        append_audit(
            conn,
            actor=actor,
            action_type="人工干预·拆单与加班",
            target_obj=mo_id,
            before_val=f"原批量 {cur_qty:,.0f} 箱",
            after_val="；".join(details),
            approval_status="已生效",
            notes=reason or "拆单/加班保交付",
        )

    elif act == "yellow_override":
        note = reason.strip() or "计划主管确认风险后特批带警告放行"
        y_res = evaluate_wo_kitting(
            conn,
            str(wo["sku_id"]),
            float(wo["plan_qty"] or 0.0),
            exclude_mo_id=mo_id,
            due_date=str(wo["due_date"] or "")[:10],
        )
        sync_work_order_kitting(conn, mo_id, y_res)
        work_order_repo.upsert_wo_intervention(
            conn,
            {
                "mo_id": mo_id,
                "check_status": "yellow_override",
                "override_reason": note,
                "updated_by": actor,
                "updated_at": ts,
            },
        )
        receipt = f"OVR-{mo_id}"
        append_audit(
            conn,
            actor=actor,
            action_type="人工干预·黄色警告兜底放行",
            target_obj=mo_id,
            before_val="红灯阻断",
            after_val=(
                f"带黄色警告放行（原因：{note}）；齐套校验如实保持 {y_res['kitting_status']}"
                + (f"（{y_res['shortage_detail']}）" if y_res["shortage_detail"] else "")
            ),
            approval_status="特批放行",
            notes=note,
        )
    else:
        raise ValueError(f"不支持的干预动作：{action}")

    ov = _refresh_aps_after_mutation(conn, factory=factory, horizon_days=14)
    return {
        "mo_id": mo_id,
        "action": act,
        "receipt": receipt,
        "overview": ov,
    }


def unfreeze_work_order(
    conn: sqlite3.Connection,
    *,
    mo_id: str,
    reason: str,
    factory: str = "all",
    horizon_days: int = 14,
    actor: str = "排程主管",
) -> dict[str, Any]:
    """主管授权单笔工单临时解冻：允许该工单解除前 N 天冻结区限制并支持拖拽改排，完整落库并记审计。"""
    from backend.app.services import aps

    ensure_intervention_table(conn)
    reason_clean = str(reason or "").strip()
    if not reason_clean:
        raise ValueError("临时解冻必须填写非空授权原因")

    wo = conn.execute("SELECT * FROM work_orders WHERE mo_id = ?", (mo_id,)).fetchone()
    if wo is None:
        raise ValueError(f"未找到工单：{mo_id}")

    snap_id = _snapshot_before_aps_mutation(conn, f"主管授权临时解冻：{mo_id}", mo_id, actor)
    note_txt = f"主管授权临时解冻（{actor}）：{reason_clean}"
    work_order_repo.update_work_order_fields(
        conn, mo_id, {"is_frozen": 0, "supervisor_unfrozen": 1, "freeze_note": note_txt}
    )
    ov = _refresh_aps_after_mutation(conn, factory=factory, horizon_days=horizon_days)
    append_audit(
        conn,
        actor=actor,
        action_type="主管授权临时解冻",
        target_obj=f"{mo_id} ({wo['sku_name']})",
        before_val=f"冻结保护（is_frozen={int(wo['is_frozen'] or 0)}）",
        after_val=f"已授权临时解冻（supervisor_unfrozen=1，可拖拽改排）· 快照 {snap_id}",
        approval_status="已授权",
        notes=reason_clean,
    )
    return {
        "mo_id": mo_id,
        "unfrozen": True,
        "supervisor_unfrozen": True,
        "reason": reason_clean,
        "actor": actor,
        "snapshot_id": snap_id,
        "overview": ov,
    }



def drag_move_work_order(
    conn: sqlite3.Connection,
    *,
    mo_id: str,
    target_line_code: str,
    target_start_date: str,
    target_due_date: str | None = None,
    target_start_hour: float | None = None,
    factory: str = "all",
    actor: str = "排程员",
) -> dict[str, Any]:
    """甘特图精细班次拖拽改期 / 跨产线换线：支持班次小时级吸附、冻结区/锁单拦截、目标线 SKU 独立节拍重算与瓶颈超载冲突实时告警。"""
    from backend.app.services import aps

    ensure_intervention_table(conn)
    wo = conn.execute("SELECT * FROM work_orders WHERE mo_id = ?", (mo_id,)).fetchone()
    if wo is None:
        raise ValueError(f"未找到工单：{mo_id}")

    week_start = aps._resolve_plan_week_start(conn)
    from backend.app.services import planning_policy as _pp_drag

    spol = _pp_drag.get_shared_policy(conn)["policy"]
    freeze_mode = str(spol.get("freeze_mode") or "hybrid")
    allow_gap_insert = bool(spol.get("allow_freeze_gap_insert", False))
    pol = conn.execute("SELECT value_num FROM gov_policies WHERE policy_key = 'aps_freeze_days'").fetchone()
    default_fd = int(spol["freeze_days"]) if spol.get("freeze_days") is not None else 3
    freeze_days = max(0, min(7, int(float(pol["value_num"])))) if (pol and pol["value_num"] is not None) else max(0, default_fd)

    if int(wo["is_locked"] or 0) == 1:
        raise ValueError(f"工单 {mo_id}（{wo['sku_name']}）已被排产员人工锁单，请先解锁后再移动")

    before_ov = aps.get_aps_overview(conn, factory=factory, plan_id="方案C", horizon_days=14)
    before_items = before_ov.get("active_plan", {}).get("items") or []
    cur_item = next((it for it in before_items if str(it.get("mo_id")) == mo_id), None)
    cur_start_day = cur_item.get("start_day") if cur_item else None
    wo_keys = set(wo.keys())
    sup_unfrozen = int(wo["supervisor_unfrozen"] or 0) if "supervisor_unfrozen" in wo_keys else 0
    if aps.is_mo_frozen(
        cur_start_day,
        freeze_days,
        wo["is_frozen"],
        supervisor_unfrozen=sup_unfrozen,
        freeze_mode=freeze_mode,
    ):
        raise ValueError(
            f"工单 {mo_id}（{wo['sku_name']}）处于前 {freeze_days} 天硬冻结区，禁止直接拖拽改排（需主管授权临时解冻）"
        )

    sd_clean = target_start_date.strip()[:10]
    try:
        sd_dt = date.fromisoformat(sd_clean)
    except ValueError as exc:
        raise ValueError(f"目标日期无效：{target_start_date}") from exc
    day_offset = (sd_dt - week_start).days
    block_freeze_drop = (
        day_offset < freeze_days
        and (freeze_mode == "fixed_days" or (freeze_mode == "hybrid" and not allow_gap_insert))
    )
    if block_freeze_drop:
        raise ValueError(
            f"目标日期 {sd_clean} 位于前 {freeze_days} 天硬冻结区（D1–D{freeze_days}），防误触已拦截（如需向冻结期空闲产能槽插单，可在策略中心开启「允许冻结期空闲槽插单」或切为「按工单状态冻结」）"
        )

    t_lc = target_line_code.strip().upper()
    lrow = conn.execute("SELECT * FROM production_lines WHERE line_code = ?", (t_lc,)).fetchone()
    if lrow is None:
        raise ValueError(f"目标产线不存在：{t_lc}")

    # 物料齐套硬约束：优先读取工单实体上已同步的物料 ETA（与 APS 白盒/甘特图同源），再按 BOM 余额复核
    try:
        keys_wo = set(wo.keys())
        eta_entity = str(wo["material_eta_date"] or "")[:10] if "material_eta_date" in keys_wo else ""
        kitting_wo = str(wo["kitting_status"] or "") if "kitting_status" in keys_wo else ""
        usable_entity = str(wo["material_usable_date"] or "")[:10] if "material_usable_date" in keys_wo else ""
        # 仅对「缺料」硬阻断工单执行 ETA 硬钉拦截；部分齐套（缺口≤20%）仍按原规则允许弹性排产
        if kitting_wo == "缺料" and eta_entity and sd_clean < eta_entity:
            raise ValueError(
                f"物料齐套硬约束拦截：工单 {mo_id} 物料最早到货 ETA 为 {eta_entity}，禁止早于到货日开工（目标 {sd_clean} 被拦截）"
            )
        if kitting_wo == "缺料" and usable_entity and sd_clean < usable_entity:
            raise ValueError(
                f"物料质检放行硬约束拦截：工单 {mo_id} 原料到货后须完成待检放行，最早可用日 {usable_entity}（目标 {sd_clean} 被拦截）"
            )
    except ValueError:
        raise
    except Exception:
        pass
    try:
        need_rows = conn.execute(
            """
            SELECT bi.material_id, bi.material_name, bi.usage_per_unit, COALESCE(bi.scrap_rate, 0) AS scrap_rate,
                   mi.on_hand, mi.eta_date, mi.material_name AS inv_name
            FROM bom_items bi
            LEFT JOIN material_inventory mi ON mi.material_id = bi.material_id
            WHERE bi.sku_id = ?
            """,
            (str(wo["sku_id"]),),
        ).fetchall()
        blocking_eta = ""
        blocking_names: list[str] = []
        plan_qty_chk = float(wo["plan_qty"] or 0.0)
        for nr in need_rows:
            if not nr["eta_date"]:
                continue
            required = float(nr["usage_per_unit"] or 0.0) * plan_qty_chk * (1.0 + float(nr["scrap_rate"] or 0.0))
            on_hand = float(nr["on_hand"] or 0.0)
            if required > on_hand:
                eta_s = str(nr["eta_date"])[:10]
                if eta_s > sd_clean:
                    if eta_s > blocking_eta:
                        blocking_eta = eta_s
                    blocking_names.append(f"{nr['inv_name'] or nr['material_name']}（缺 {required - on_hand:,.1f}，ETA {eta_s}）")
        if blocking_eta and sd_clean < blocking_eta:
            raise ValueError(
                f"物料齐套硬约束拦截：{'、'.join(blocking_names[:3])} 尚未到货，最早可开工日不得早于 ETA {blocking_eta}（禁止左移至 {sd_clean}）"
            )
    except ValueError:
        raise
    except Exception:
        pass

    before_by_mo = {
        str(it["mo_id"]): (str(it.get("start_date") or ""), str(it.get("end_date") or ""), bool(it.get("on_time", True)))
        for it in before_items
    }

    rates = get_sku_line_rates(conn)
    sid = str(wo["sku_id"])
    old_lc = str(wo["line_code"])
    old_hours = round(float(cur_item.get("plan_hours") if cur_item else (wo["plan_hours"] or 4.0)), 1)
    plan_qty = float(wo["plan_qty"] or 0.0)
    rate_info = rates.get(f"{sid}@{t_lc}")
    if t_lc == old_lc:
        new_rate = round(float(rate_info["net_rate"]) if rate_info else float(wo["net_rate"] or lrow["net_rate"] or 60.0), 1)
        new_hours = round(old_hours, 1)
    else:
        new_rate = round(float(rate_info["net_rate"]) if rate_info else float(lrow["net_rate"] or 60.0), 1)
        new_hours = round(max(0.25, plan_qty / max(new_rate, 1.0)), 2)
    new_due = (target_due_date.strip()[:10] if (target_due_date and target_due_date.strip()) else str(wo["due_date"]))
    snapped_h = round(max(0.0, min(16.0, float(target_start_hour))), 2) if target_start_hour is not None else None

    snap_id = _snapshot_before_aps_mutation(conn, f"拖拽调产：{mo_id} → {t_lc} ({sd_clean})", mo_id, actor)

    work_order_repo.update_work_order_fields(
        conn,
        mo_id,
        {
            "line_code": t_lc,
            "line_name": str(lrow["line_name"]),
            "factory_code": str(lrow["factory_code"]),
            "net_rate": new_rate,
            "plan_hours": new_hours,
            "pinned_start_date": sd_clean,
            "pinned_start_hour": snapped_h,
            "due_date": new_due,
        },
    )
    after_ov = _refresh_aps_after_mutation(conn, factory=factory, horizon_days=14)
    squeezed: list[dict[str, Any]] = []
    moved_item = None
    for it in (after_ov.get("active_plan", {}).get("items") or []):
        mid = str(it["mo_id"])
        if mid == mo_id:
            moved_item = it
            continue
        if mid not in before_by_mo:
            continue
        b_sd, b_ed, b_ot = before_by_mo[mid]
        a_sd, a_ed, a_ot = str(it.get("start_date") or ""), str(it.get("end_date") or ""), bool(it.get("on_time", True))
        if a_sd > b_sd or a_ed > b_ed or (b_ot and not a_ot):
            squeezed.append(
                {
                    "mo_id": mid,
                    "sku_name": str(it.get("sku_name") or ""),
                    "line_code": str(it.get("line_code") or ""),
                    "from_start": b_sd,
                    "to_start": a_sd,
                    "became_late": b_ot and not a_ot,
                }
            )

    conflict_warnings: list[str] = []
    t_ls = next((ls for ls in (after_ov.get("active_plan", {}).get("line_summary") or []) if ls["line_code"] == t_lc), None)
    if t_ls and float(t_ls.get("load_pct") or 0.0) >= 95.0:
        conflict_warnings.append(f"瓶颈超载告警：{t_lc} 负荷已升至 {t_ls['load_pct']}%，建议加班或改派备线")
    if moved_item and moved_item.get("status") == "排不下":
        conflict_warnings.append(f"排不下告警：{mo_id} 在 {t_lc} 产能不足已溢出排程窗口")
    elif moved_item and moved_item.get("on_time") is False:
        conflict_warnings.append(f"交期延期告警：{mo_id} 预计完工日 {moved_item.get('end_date')} 晚于交期 {moved_item.get('due_date')}")
    if moved_item and str(moved_item.get("kitting_status") or "") == "缺料":
        conflict_warnings.append(f"物料缺料拦截：{moved_item.get('shortage_detail') or '上游原料不足'}")

    append_audit(
        conn,
        actor=actor,
        action_type="甘特图拖拽调产",
        target_obj=f"{mo_id} ({wo['sku_name']})",
        before_val=f"{old_lc} · {old_hours}h",
        after_val=f"{t_lc} · 起始 {sd_clean}{f' {int(8 + snapped_h):02d}:{int(round((snapped_h % 1) * 60)):02d} (+{snapped_h:g}h)' if snapped_h is not None else ''} · 节拍 {new_rate:.1f}箱/h → {new_hours}h（快照 {snap_id}）",
        approval_status="已生效",
        notes=f"受影响顺延工单 {len(squeezed)} 笔" + (f"；{'；'.join(conflict_warnings)}" if conflict_warnings else ""),
    )
    return {
        "mo_id": mo_id,
        "from_line": old_lc,
        "to_line": t_lc,
        "target_start_date": sd_clean,
        "target_start_hour": snapped_h,
        "old_hours": old_hours,
        "new_hours": new_hours,
        "new_rate": new_rate,
        "squeezed_orders": squeezed,
        "conflict_warnings": conflict_warnings,
        "snapshot_id": snap_id,
        "overview": after_ov,
    }


def update_work_order_qty_or_lock(
    conn: sqlite3.Connection,
    *,
    mo_id: str,
    new_qty: float | None = None,
    is_locked: bool | None = None,
    factory: str = "all",
    actor: str = "排程员",
) -> dict[str, Any]:
    """微调单张工单计划产量（自动按 SKU×产线节拍重算工时）或人工锁单/解锁（支持完整撤销）。"""
    from backend.app.services import aps

    ensure_intervention_table(conn)
    wo = conn.execute("SELECT * FROM work_orders WHERE mo_id = ?", (mo_id,)).fetchone()
    if wo is None:
        raise ValueError(f"未找到工单：{mo_id}")
    if int(wo["is_frozen"] or 0) == 1 and new_qty is not None:
        raise ValueError(f"工单 {mo_id} 处于硬冻结区，禁止修改计划数量")

    snap_id = _snapshot_before_aps_mutation(conn, f"微调工单：{mo_id}", mo_id, actor)
    cur_qty = float(wo["plan_qty"] or 0.0)
    cur_locked = int(wo["is_locked"] or 0)
    eff_qty = round(max(20.0, float(new_qty)), 0) if (new_qty is not None and float(new_qty) > 0) else cur_qty
    eff_locked = (1 if is_locked else 0) if is_locked is not None else cur_locked

    rates = get_sku_line_rates(conn)
    rinfo = rates.get(f"{wo['sku_id']}@{wo['line_code']}")
    rate_val = float(rinfo["net_rate"]) if rinfo else float(wo["net_rate"] or 60.0)
    new_hours = round(max(0.25, eff_qty / max(rate_val, 1.0)), 2)

    work_order_repo.update_work_order_fields(
        conn,
        mo_id,
        {"plan_qty": eff_qty, "plan_hours": new_hours, "net_rate": rate_val, "is_locked": eff_locked},
    )
    ov = _refresh_aps_after_mutation(conn, factory=factory, horizon_days=14)
    append_audit(
        conn,
        actor=actor,
        action_type="工单数量与锁单微调",
        target_obj=mo_id,
        before_val=f"{cur_qty:,.0f} 箱 / 锁单={cur_locked}",
        after_val=f"{eff_qty:,.0f} 箱 ({new_hours}h) / 锁单={eff_locked}（快照 {snap_id}）",
        approval_status="已生效",
        notes="实时重算工时并联动排程",
    )
    return {
        "mo_id": mo_id,
        "plan_qty": eff_qty,
        "plan_hours": new_hours,
        "is_locked": bool(eff_locked),
        "snapshot_id": snap_id,
        "overview": ov,
    }



def update_sku_line_rate(
    conn: sqlite3.Connection,
    *,
    sku_id: str,
    line_code: str,
    net_rate: float | None = None,
    eff_factor: float | None = None,
    is_enabled: bool | None = None,
    factory: str = "all",
    actor: str = "排程员",
) -> dict[str, Any]:
    """调整 SKU × 产线生产节拍/效率系数及启用开关：实时重算该产线下该 SKU 全部工单工时（调大条变窄，调小条变宽）。"""
    from backend.app.services import aps

    ensure_intervention_table(conn)
    sid = sku_id.strip()
    lc = line_code.strip().upper()
    lrow = conn.execute("SELECT * FROM production_lines WHERE line_code = ?", (lc,)).fetchone()
    if lrow is None:
        raise ValueError(f"未找到产线 {lc}")
    srow = conn.execute("SELECT * FROM skus WHERE sku_id = ?", (sid,)).fetchone()
    if srow is None:
        raise ValueError(f"未找到 SKU {sid}")

    existing_slr = conn.execute(
        "SELECT net_rate, eff_factor, is_enabled FROM sku_line_rates WHERE sku_id = ? AND line_code = ?",
        (sid, lc),
    ).fetchone()
    line_base_rate = float(lrow["net_rate"] or 60.0)
    if net_rate is not None and float(net_rate) > 0:
        new_rate = round(max(5.0, min(1000.0, float(net_rate))), 2)
        new_eff = round(new_rate / max(line_base_rate, 1.0), 3)
    elif eff_factor is not None and float(eff_factor) > 0:
        new_eff = round(max(0.3, min(2.5, float(eff_factor))), 3)
        new_rate = round(max(5.0, line_base_rate * new_eff), 2)
    elif is_enabled is not None:
        new_rate = round(float(existing_slr["net_rate"]) if existing_slr else line_base_rate, 2)
        new_eff = round(float(existing_slr["eff_factor"]) if existing_slr else 1.0, 3)
    else:
        raise ValueError("请指定有效的节拍（箱/h）或效率系数")

    eff_enabled = (
        (1 if is_enabled else 0)
        if is_enabled is not None
        else (int(existing_slr["is_enabled"]) if (existing_slr is not None and existing_slr["is_enabled"] is not None) else 1)
    )

    snap_id = _snapshot_before_aps_mutation(conn, f"调整SKU工艺节拍：{sid}@{lc} → {new_rate}箱/h", f"{sid}@{lc}", actor)
    ts = now_iso()
    mfg_engineering_repo.upsert_sku_line_rate_basic(
        conn,
        sku_id=sid,
        line_code=lc,
        net_rate=new_rate,
        eff_factor=new_eff,
        is_primary=1 if str(srow["main_line"]) == lc else 0,
        is_enabled=eff_enabled,
        updated_at=ts,
    )

    wo_rows = conn.execute("SELECT mo_id, plan_qty, plan_hours FROM work_orders WHERE sku_id = ? AND line_code = ?", (sid, lc)).fetchall()
    updated_mos: list[str] = []
    for w in wo_rows:
        qty = float(w["plan_qty"] or 0.0)
        new_h = round(max(0.25, qty / max(new_rate, 1.0)), 2)
        work_order_repo.update_work_order_fields(conn, str(w["mo_id"]), {"plan_hours": new_h, "net_rate": new_rate})
        updated_mos.append(str(w["mo_id"]))

    # 联动刷新该产线未来周历加权有效产能（使需求页与经营总览的 8 周负荷与产能缺口立即按新节拍重算）
    primary_rates = [
        float(r["net_rate"])
        for r in conn.execute(
            "SELECT net_rate FROM sku_line_rates WHERE line_code = ? AND is_primary = 1 AND net_rate > 0",
            (lc,),
        ).fetchall()
    ]
    if primary_rates:
        avg_line_rate = round(sum(primary_rates) / len(primary_rates), 2)
        wk_start_iso = aps._resolve_plan_week_start(conn).isoformat()
        capacity_repo.update_line_calendar_rate(
            conn,
            lc,
            net_rate=avg_line_rate,
            from_week=wk_start_iso,
            enforce_theoretical_floor=True,
        )

    ov = _refresh_aps_after_mutation(conn, factory=factory, horizon_days=14)
    append_audit(
        conn,
        actor=actor,
        action_type="调整SKU工艺节拍",
        target_obj=f"{sid} ({srow['sku_name']}) @ {lc}",
        before_val=f"基准 {line_base_rate:.1f} 箱/h",
        after_val=f"新节拍 {new_rate:.1f} 箱/h (效率 {new_eff:.0%}) · 重算 {len(updated_mos)} 张工单",
        approval_status="已生效",
        notes=f"快照 {snap_id}",
    )
    return {
        "sku_id": sid,
        "line_code": lc,
        "net_rate": new_rate,
        "eff_factor": new_eff,
        "updated_mos": updated_mos,
        "snapshot_id": snap_id,
        "overview": ov,
    }



def update_line_daily_calendar(
    conn: sqlite3.Connection,
    *,
    line_code: str,
    plan_date: str,
    shift_mode: str = "standard",
    base_hours: float | None = None,
    overtime_hours: float | None = None,
    is_off: bool = False,
    notes: str = "",
    factory: str = "all",
    actor: str = "排程员",
) -> dict[str, Any]:
    """按产线 × 日期精细调节班次与加班（常规/加班+2h/+4h/双班16h/三班22h/周末开班/停线），实时更新容量、负荷与加班成本。"""
    from backend.app.services import aps

    ensure_intervention_table(conn)
    lc = line_code.strip().upper()
    lrow = conn.execute("SELECT * FROM production_lines WHERE line_code = ?", (lc,)).fetchone()
    if lrow is None:
        raise ValueError(f"未找到产线 {lc}")
    p_date = plan_date.strip()[:10]
    try:
        d_obj = date.fromisoformat(p_date)
    except ValueError as exc:
        raise ValueError(f"无效日期：{plan_date}") from exc

    preset_map: dict[str, tuple[float, float, bool]] = {
        "standard": (8.0, 0.0, False),
        "overtime_2h": (8.0, 2.0, False),
        "overtime_4h": (8.0, 4.0, False),
        "double_shift": (16.0, 0.0, False),
        "triple_shift": (22.0, 0.0, False),
        "weekend_open": (8.0, 2.0, False),
        "shutdown": (0.0, 0.0, True),
    }
    def_base, def_ot, def_off = preset_map.get(shift_mode, (8.0, 0.0, is_off))
    eff_off = bool(is_off or def_off or shift_mode == "shutdown")
    eff_base = 0.0 if eff_off else max(0.0, min(24.0, float(base_hours if base_hours is not None else def_base)))
    eff_ot = 0.0 if eff_off else max(0.0, min(12.0, float(overtime_hours if overtime_hours is not None else def_ot)))

    snap_id = _snapshot_before_aps_mutation(conn, f"调整班次加班：{lc} {p_date} ({shift_mode})", f"{lc}@{p_date}", actor)

    cost_params = aps.load_planning_cost_params(conn)
    ot_rate = float(cost_params.get("overtime_cost_per_hour") or 1240.0)
    ts = now_iso()

    # 计算与旧日历的工时差值以同步 line_weekly_calendar
    prev_rec = conn.execute(
        "SELECT base_hours, overtime_hours, is_off FROM line_daily_calendar WHERE line_code = ? AND plan_date = ?",
        (lc, p_date),
    ).fetchone()
    default_day_h = 0.0 if d_obj.weekday() == 6 else float(lrow["hours_per_day"] or 8.0)
    old_day_h = (0.0 if int(prev_rec["is_off"] or 0) == 1 else float(prev_rec["base_hours"] or 0.0) + float(prev_rec["overtime_hours"] or 0.0)) if prev_rec else default_day_h
    new_day_h = 0.0 if eff_off else (eff_base + eff_ot)
    delta_h = round(new_day_h - old_day_h, 2)

    conn.execute(
        """
        INSERT INTO line_daily_calendar (line_code, plan_date, shift_mode, base_hours, overtime_hours, is_off, overtime_cost_rate, notes, updated_at)
        VALUES (?,?,?,?,?,?,?,?,?)
        ON CONFLICT(line_code, plan_date) DO UPDATE SET
            shift_mode=excluded.shift_mode, base_hours=excluded.base_hours,
            overtime_hours=excluded.overtime_hours, is_off=excluded.is_off,
            overtime_cost_rate=excluded.overtime_cost_rate, notes=excluded.notes, updated_at=excluded.updated_at
        """,
        (lc, p_date, shift_mode, eff_base, eff_ot, 1 if eff_off else 0, ot_rate, notes, ts),
    )

    if abs(delta_h) > 1e-4:
        wk_start = (d_obj - timedelta(days=d_obj.weekday())).isoformat()
        rate = float(lrow["net_rate"] or 60.0)
        capacity_repo.adjust_line_week_hours(conn, lc, wk_start, delta_h, round(delta_h * rate, 1))

    ov = _refresh_aps_after_mutation(conn, factory=factory, horizon_days=14)
    append_audit(
        conn,
        actor=actor,
        action_type="调整产线日班次与加班",
        target_obj=f"{lc} · {p_date}",
        before_val=f"{old_day_h:.1f}h",
        after_val=f"{shift_mode} · {new_day_h:.1f}h (正班 {eff_base}h + 加班 {eff_ot}h) · OTD {ov['active_plan']['otd_pct']}%",
        approval_status="已生效",
        notes=notes or f"快照 {snap_id}",
    )
    return {
        "line_code": lc,
        "plan_date": p_date,
        "shift_mode": shift_mode,
        "base_hours": eff_base,
        "overtime_hours": eff_ot,
        "is_off": eff_off,
        "delta_hours": delta_h,
        "snapshot_id": snap_id,
        "overview": ov,
    }



def update_line_daily_calendar_batch(
    conn: sqlite3.Connection,
    *,
    line_code: str,
    plan_dates: list[str],
    shift_mode: str = "standard",
    base_hours: float | None = None,
    overtime_hours: float | None = None,
    is_off: bool = False,
    notes: str = "",
    factory: str = "all",
    actor: str = "排程员",
) -> dict[str, Any]:
    """按产线 × 多日期批量调节班次与加班（仅生成 1 条 Undo 快照，支持一键整周/多日排班）。"""
    from backend.app.services import aps

    ensure_intervention_table(conn)
    lc = line_code.strip().upper()
    lrow = conn.execute("SELECT * FROM production_lines WHERE line_code = ?", (lc,)).fetchone()
    if lrow is None:
        raise ValueError(f"未找到产线 {lc}")
    clean_dates = sorted({str(d).strip()[:10] for d in (plan_dates or []) if str(d).strip()})
    if not clean_dates:
        raise ValueError("请至少选择 1 个需要调班的日期")

    preset_map: dict[str, tuple[float, float, bool]] = {
        "standard": (8.0, 0.0, False),
        "overtime_2h": (8.0, 2.0, False),
        "overtime_4h": (8.0, 4.0, False),
        "double_shift": (16.0, 0.0, False),
        "triple_shift": (22.0, 0.0, False),
        "weekend_open": (8.0, 2.0, False),
        "shutdown": (0.0, 0.0, True),
    }
    def_base, def_ot, def_off = preset_map.get(shift_mode, (8.0, 0.0, is_off))
    eff_off = bool(is_off or def_off or shift_mode == "shutdown")
    eff_base = 0.0 if eff_off else max(0.0, min(24.0, float(base_hours if base_hours is not None else def_base)))
    eff_ot = 0.0 if eff_off else max(0.0, min(12.0, float(overtime_hours if overtime_hours is not None else def_ot)))

    snap_id = _snapshot_before_aps_mutation(conn, f"批量调班：{lc} ({len(clean_dates)}天 · {shift_mode})", f"{lc}@batch", actor)
    cost_params = aps.load_planning_cost_params(conn)
    ot_rate = float(cost_params.get("overtime_cost_per_hour") or 1240.0)
    ts = now_iso()
    rate = float(lrow["net_rate"] or 60.0)
    total_delta = 0.0

    for p_date in clean_dates:
        try:
            d_obj = date.fromisoformat(p_date)
        except ValueError as exc:
            raise ValueError(f"无效日期：{p_date}") from exc
        prev_rec = conn.execute(
            "SELECT base_hours, overtime_hours, is_off FROM line_daily_calendar WHERE line_code = ? AND plan_date = ?",
            (lc, p_date),
        ).fetchone()
        default_day_h = 0.0 if d_obj.weekday() == 6 else float(lrow["hours_per_day"] or 8.0)
        old_day_h = (0.0 if int(prev_rec["is_off"] or 0) == 1 else float(prev_rec["base_hours"] or 0.0) + float(prev_rec["overtime_hours"] or 0.0)) if prev_rec else default_day_h
        new_day_h = 0.0 if eff_off else (eff_base + eff_ot)
        delta_h = round(new_day_h - old_day_h, 2)
        total_delta += delta_h
        conn.execute(
            """
            INSERT INTO line_daily_calendar (line_code, plan_date, shift_mode, base_hours, overtime_hours, is_off, overtime_cost_rate, notes, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?)
            ON CONFLICT(line_code, plan_date) DO UPDATE SET
                shift_mode=excluded.shift_mode, base_hours=excluded.base_hours,
                overtime_hours=excluded.overtime_hours, is_off=excluded.is_off,
                overtime_cost_rate=excluded.overtime_cost_rate, notes=excluded.notes, updated_at=excluded.updated_at
            """,
            (lc, p_date, shift_mode, eff_base, eff_ot, 1 if eff_off else 0, ot_rate, notes or "批量排班", ts),
        )
        if abs(delta_h) > 1e-4:
            wk_start = (d_obj - timedelta(days=d_obj.weekday())).isoformat()
            capacity_repo.adjust_line_week_hours(conn, lc, wk_start, delta_h, round(delta_h * rate, 1))

    ov = _refresh_aps_after_mutation(conn, factory=factory, horizon_days=14)
    append_audit(
        conn,
        actor=actor,
        action_type="批量调整产线班次与加班",
        target_obj=f"{lc} · {len(clean_dates)} 天",
        before_val="原排班",
        after_val=f"{shift_mode} · 净增 {total_delta:+.1f}h · OTD {ov['active_plan']['otd_pct']}%",
        approval_status="已生效",
        notes=f"日期：{','.join(clean_dates[:5])}（快照 {snap_id}）",
    )
    return {
        "line_code": lc,
        "plan_dates": clean_dates,
        "updated_days": len(clean_dates),
        "shift_mode": shift_mode,
        "delta_hours": round(total_delta, 1),
        "snapshot_id": snap_id,
        "overview": ov,
    }



# Wave 27: 设备停机窗口与故障/预警生命周期处置已拆出至 aps_downtime.py，此处保持 100% 向后兼容重导出
from backend.app.services.aps_downtime import (  # noqa: E402, F401
    create_downtime_event,
    delete_downtime_event,
    update_downtime_lifecycle,
    update_downtime_window,
)


def create_work_order_managed(
    conn: sqlite3.Connection,
    *,
    sku_id: str,
    line_code: str = "",
    qty: float = 500.0,
    due_date: str = "",
    priority: str = "高",
    is_urgent_insert: bool = False,
    pinned_start_date: str = "",
    factory: str = "all",
    actor: str = "排程员",
) -> dict[str, Any]:
    """新增工单 / 急单插队：按 SKU×产线节拍建单、自动重排并明确提示被挤占的工单及影响。"""
    from backend.app.services import aps

    ensure_intervention_table(conn)
    before_ov = aps.get_aps_overview(conn, factory=factory, plan_id="方案C", horizon_days=14)
    before_map = {
        str(it["mo_id"]): (str(it.get("start_date") or ""), str(it.get("end_date") or ""), bool(it.get("on_time", True)))
        for it in (before_ov.get("active_plan", {}).get("items") or [])
    }

    eff_prio = "急" if is_urgent_insert else (priority if priority in ("急", "高", "中", "低") else "高")
    created = aps.create_work_order_or_new_sku(
        conn,
        is_new_sku=False,
        sku_id=sku_id,
        line_code=line_code,
        qty=qty,
        due_date=due_date,
        priority=eff_prio,
        actor=actor,
    )
    new_mo_id = str(created["mo_id"])
    # 按 SKU×产线独立节拍修正工时；齐套状态一律交由权威评估如实给出（急单插队缺料也绝不硬标齐套）
    rates = get_sku_line_rates(conn)
    rinfo = rates.get(f"{created['sku_id']}@{created['line_code']}")
    if rinfo:
        r_val = float(rinfo["net_rate"])
        new_h = round(max(0.25, float(qty) / max(r_val, 1.0)), 2)
        work_order_repo.update_work_order_fields(conn, new_mo_id, {"net_rate": r_val, "plan_hours": new_h})
        created["net_rate"] = r_val
        created["plan_hours"] = new_h
    if pinned_start_date.strip():
        work_order_repo.update_work_order_fields(conn, new_mo_id, {"pinned_start_date": pinned_start_date.strip()[:10]})
    due_s = due_date.strip()[:10] if due_date else str(created.get("due_date") or "")[:10]
    kit_res = evaluate_wo_kitting(conn, str(created["sku_id"]), float(qty), exclude_mo_id=new_mo_id, due_date=due_s)
    sync_work_order_kitting(conn, new_mo_id, kit_res)
    if kit_res["kitting_status"] != "齐套":
        miss_ids = ",".join(str(x["material_id"]) for x in kit_res["missing_materials"])
        queue_note = f"催料/替代料队列：缺 {kit_res['shortage_detail']}（缺料物料 {miss_ids}）"
        work_order_repo.upsert_wo_intervention(
            conn,
            {
                "mo_id": new_mo_id,
                "check_status": "red",
                "replenish_warning": queue_note,
                "updated_by": actor,
                "updated_at": now_iso(),
            },
            conflict_update_cols=("replenish_warning", "updated_by", "updated_at"),
        )

    after_ov = _refresh_aps_after_mutation(conn, factory=factory, horizon_days=14)
    squeezed: list[dict[str, Any]] = []
    for it in (after_ov.get("active_plan", {}).get("items") or []):
        mid = str(it["mo_id"])
        if mid == new_mo_id or mid not in before_map:
            continue
        b_sd, b_ed, b_ot = before_map[mid]
        a_sd, a_ed, a_ot = str(it.get("start_date") or ""), str(it.get("end_date") or ""), bool(it.get("on_time", True))
        if a_sd > b_sd or a_ed > b_ed or (b_ot and not a_ot) or it.get("status") == "排不下":
            squeezed.append(
                {
                    "mo_id": mid,
                    "sku_name": str(it.get("sku_name") or ""),
                    "line_code": str(it.get("line_code") or ""),
                    "from_date": b_sd,
                    "to_date": a_sd or "排不下",
                    "became_late": b_ot and not a_ot,
                }
            )
    return {
        **created,
        "is_urgent_insert": is_urgent_insert,
        "kitting_status": kit_res["kitting_status"],
        "shortage_detail": kit_res["shortage_detail"],
        "missing_materials": kit_res["missing_materials"],
        "squeezed_orders": squeezed,
        "overview": after_ov,
    }


def cancel_work_order(
    conn: sqlite3.Connection,
    *,
    mo_id: str,
    reason: str = "",
    factory: str = "all",
    actor: str = "排程员",
) -> dict[str, Any]:
    """取消非冻结工单并释放产线产能（支持一键 Undo）。"""
    from backend.app.services import aps

    wo = conn.execute("SELECT * FROM work_orders WHERE mo_id = ?", (mo_id,)).fetchone()
    if wo is None:
        raise ValueError(f"未找到工单：{mo_id}")
    if int(wo["is_frozen"] or 0) == 1:
        raise ValueError(f"工单 {mo_id}（{wo['sku_name']}）处于冻结锁定区，禁止直接取消")

    snap_id = _snapshot_before_aps_mutation(conn, f"取消工单：{mo_id} ({wo['sku_name']})", mo_id, actor)
    work_order_repo.delete_work_order(conn, mo_id)
    work_order_repo.delete_wo_intervention(conn, mo_id)
    ov = _refresh_aps_after_mutation(conn, factory=factory, horizon_days=14)
    append_audit(
        conn,
        actor=actor,
        action_type="取消生产工单",
        target_obj=f"{mo_id} ({wo['sku_name']})",
        before_val=f"{wo['line_code']} · {wo['plan_qty']:,.0f} 箱 · {wo['plan_hours']}h",
        after_val=f"已取消释放产能 · 剩余 {ov['active_plan']['total_jobs']} 单 · OTD {ov['active_plan']['otd_pct']}%",
        approval_status="已生效",
        notes=reason or f"快照 {snap_id}",
    )
    return {"cancelled_mo_id": mo_id, "snapshot_id": snap_id, "overview": ov}


def split_work_order(
    conn: sqlite3.Connection,
    *,
    mo_id: str,
    split_qty: float,
    target_line_code: str = "",
    target_due_date: str = "",
    factory: str = "all",
    actor: str = "排程员",
) -> dict[str, Any]:
    """将弹性工单拆分为 2 笔独立工单（支持尾单换至备用产线或延后交期分批交付）。"""
    from backend.app.services import aps

    ensure_intervention_table(conn)
    wo = conn.execute("SELECT * FROM work_orders WHERE mo_id = ?", (mo_id,)).fetchone()
    if wo is None:
        raise ValueError(f"未找到工单：{mo_id}")
    if int(wo["is_frozen"] or 0) == 1:
        raise ValueError(f"工单 {mo_id} 处于冻结锁定区，不可拆分")

    cur_qty = float(wo["plan_qty"] or 0.0)
    q1 = round(float(split_qty), 0)
    if q1 <= 0 or q1 >= cur_qty:
        raise ValueError(f"拆分首批量必须在 1 ~ {int(cur_qty - 1)} 箱之间")
    q2 = round(cur_qty - q1, 0)

    lc1 = str(wo["line_code"])
    lc2 = target_line_code.strip().upper() or lc1
    l2 = conn.execute("SELECT * FROM production_lines WHERE line_code = ?", (lc2,)).fetchone()
    if l2 is None:
        raise ValueError(f"目标产线不存在：{lc2}")

    rates = get_sku_line_rates(conn)
    sid = str(wo["sku_id"])
    r1 = float((rates.get(f"{sid}@{lc1}") or {}).get("net_rate") or wo["net_rate"] or 60.0)
    r2 = float((rates.get(f"{sid}@{lc2}") or {}).get("net_rate") or l2["net_rate"] or 60.0)
    h1 = round(max(0.25, q1 / max(r1, 1.0)), 2)
    h2 = round(max(0.25, q2 / max(r2, 1.0)), 2)

    due2 = target_due_date.strip()[:10] if target_due_date.strip() else str(wo["due_date"])
    suffix = "B"
    new_mo_id = f"{mo_id}-{suffix}"
    idx = 2
    while conn.execute("SELECT 1 FROM work_orders WHERE mo_id = ?", (new_mo_id,)).fetchone():
        new_mo_id = f"{mo_id}-S{idx}"
        idx += 1

    snap_id = _snapshot_before_aps_mutation(conn, f"拆单：{mo_id} → {q1:.0f}+{q2:.0f}箱", mo_id, actor)
    work_order_repo.update_work_order_fields(conn, mo_id, {"plan_qty": q1, "plan_hours": h1})
    due1 = str(wo["due_date"] or "")[:10]
    kit1 = evaluate_wo_kitting(conn, sid, q1, exclude_mo_id=mo_id, due_date=due1)
    sync_work_order_kitting(conn, mo_id, kit1)
    kit2 = evaluate_wo_kitting(conn, sid, q2, exclude_mo_id=new_mo_id, due_date=due2[:10])
    work_order_repo.insert_work_order(
        conn,
        {
            "mo_id": new_mo_id,
            "sku_id": sid,
            "sku_name": str(wo["sku_name"]),
            "line_code": lc2,
            "line_name": str(l2["line_name"]),
            "factory_code": str(l2["factory_code"]),
            "plan_qty": q2,
            "plan_hours": h2,
            "setup_hours": float(wo["setup_hours"] or 0.25),
            "net_rate": r2,
            "due_date": due2,
            "priority": str(wo["priority"] or "中"),
            "is_frozen": 0,
            "kitting_status": str(kit2["kitting_status"]),
            "shortage_detail": str(kit2["shortage_detail"]),
            "mat_demand_total": round(float(kit2["mat_demand_total"]), 2),
            "mat_gap_total": round(float(kit2["mat_gap_total"]), 2),
            "max_gap_ratio": round(float(kit2["max_gap_ratio"]), 3),
            "freeze_note": "",
            "notes": f"由 {mo_id} 拆分出批次（{q2:,.0f}箱，齐套校验 {kit2['kitting_status']}）",
            "pinned_start_date": "",
        },
    )
    ov = _refresh_aps_after_mutation(conn, factory=factory, horizon_days=14)
    append_audit(
        conn,
        actor=actor,
        action_type="工单拆单",
        target_obj=f"{mo_id} → {mo_id} + {new_mo_id}",
        before_val=f"{cur_qty:,.0f} 箱 ({lc1})",
        after_val=f"批1 {q1:,.0f} 箱({lc1}, {h1}h, 齐套 {kit1['kitting_status']}) + 批2 {q2:,.0f} 箱({lc2}, {h2}h, 交期 {due2}, 齐套 {kit2['kitting_status']})",
        approval_status="已生效",
        notes=f"快照 {snap_id}",
    )
    return {
        "mo_id": mo_id,
        "new_mo_id": new_mo_id,
        "qty_1": q1,
        "qty_2": q2,
        "kitting_status_1": kit1["kitting_status"],
        "kitting_status_2": kit2["kitting_status"],
        "snapshot_id": snap_id,
        "overview": ov,
    }



def merge_work_orders(
    conn: sqlite3.Connection,
    *,
    mo_ids: list[str],
    target_due_date: str = "",
    factory: str = "all",
    actor: str = "排程员",
) -> dict[str, Any]:
    """合并 2 笔及以上同 SKU 非冻结工单，减少换线/CIP 清洗次数并重算工时。"""
    from backend.app.services import aps

    clean_ids = [str(m).strip() for m in mo_ids if str(m).strip()]
    if len(clean_ids) < 2:
        raise ValueError("合单至少需要选择 2 笔工单")
    placeholders = ",".join("?" for _ in clean_ids)
    rows = [dict(r) for r in conn.execute(f"SELECT * FROM work_orders WHERE mo_id IN ({placeholders})", clean_ids).fetchall()]
    if len(rows) < 2:
        raise ValueError("未找到足够的可合并工单")
    if any(int(r.get("is_frozen") or 0) == 1 for r in rows):
        raise ValueError("包含已冻结工单，禁止合单")
    skus = {str(r["sku_id"]) for r in rows}
    if len(skus) > 1:
        raise ValueError("合单仅支持相同 SKU 的工单合并（避免混料与过敏原风险）")

    # 严格防呆：禁止跨工厂或跨不兼容产线合单
    factories = {str(r.get("factory_code") or "") for r in rows}
    if len(factories) > 1:
        raise ValueError("合单失败：所选工单分属不同工厂，禁止跨厂合并")
    lines_by_code = {
        str(r["line_code"]): dict(r)
        for r in conn.execute("SELECT * FROM production_lines").fetchall()
    }
    allowed_map = aps._load_sku_allowed_lines(conn, lines_by_code)
    sid_only = next(iter(skus))
    allowed_for_sku = set(allowed_map.get(sid_only) or [])
    wo_lines = {str(r["line_code"]) for r in rows}
    if len(wo_lines) > 1:
        # 校验每条涉及产线均在允许的兼容路线中，且品类工艺兼容（或其中之一为通用/备用线）
        cats = {str((lines_by_code.get(lc) or {}).get("category") or "") for lc in wo_lines}
        non_generic_cats = {c for c in cats if c and c not in ("通用", "备用")}
        if len(non_generic_cats) > 1 or (allowed_for_sku and not wo_lines.issubset(allowed_for_sku)):
            raise ValueError(
                f"合单已拦截：工单分属工艺不兼容的产线（{' / '.join(sorted(wo_lines))}），请先跨线调整至同一兼容产线后再合单"
            )

    rows.sort(key=lambda x: (str(x["due_date"]), str(x["mo_id"])))
    primary = rows[0]
    keep_mo = str(primary["mo_id"])
    drop_mos = [str(r["mo_id"]) for r in rows[1:]]
    tot_qty = round(sum(float(r["plan_qty"] or 0.0) for r in rows), 0)
    rate = float(primary.get("net_rate") or 60.0)
    new_h = round(max(0.25, tot_qty / max(rate, 1.0)), 2)
    eff_due = target_due_date.strip()[:10] if target_due_date.strip() else str(primary["due_date"])

    snap_id = _snapshot_before_aps_mutation(conn, f"合单：{','.join(clean_ids[:3])} → {keep_mo}", keep_mo, actor)
    work_order_repo.update_work_order_fields(
        conn,
        keep_mo,
        {
            "plan_qty": tot_qty,
            "plan_hours": new_h,
            "due_date": eff_due,
            "notes": f"合并工单 {', '.join(drop_mos)}（减少换线/CIP损耗）",
        },
    )
    for dmo in drop_mos:
        work_order_repo.delete_work_order(conn, dmo)
        work_order_repo.delete_wo_intervention(conn, dmo)

    ov = _refresh_aps_after_mutation(conn, factory=factory, horizon_days=14)
    append_audit(
        conn,
        actor=actor,
        action_type="工单合单",
        target_obj=f"{keep_mo} ← {', '.join(drop_mos)}",
        before_val=f"{len(rows)} 笔独立工单",
        after_val=f"合并为 {keep_mo}（{tot_qty:,.0f} 箱 · {new_h}h · 交期 {eff_due}）",
        approval_status="已生效",
        notes=f"快照 {snap_id}",
    )
    return {"kept_mo_id": keep_mo, "merged_mo_ids": drop_mos, "total_qty": tot_qty, "snapshot_id": snap_id, "overview": ov}


# ============================================================================
# 缺货分货配额、班制并发、安全库存蓄水池与分批交付（已抽离至 aps_closed_loop_boards.py，零循环导入）
# ============================================================================
from backend.app.services import aps_closed_loop_boards as _boards


def _board_deps() -> dict[str, Any]:
    return {
        "ensure_intervention_table": ensure_intervention_table,
        "_snapshot_before_aps_mutation": _snapshot_before_aps_mutation,
        "_refresh_aps_after_mutation": _refresh_aps_after_mutation,
        "evaluate_wo_kitting": evaluate_wo_kitting,
        "get_sku_line_rates": get_sku_line_rates,
    }


def get_shortage_allocations(conn: sqlite3.Connection, *, factory: str = "all") -> dict[str, Any]:
    return _boards.get_shortage_allocations(conn, factory=factory, deps=_board_deps())


def _get_shortage_allocations_uncached(conn: sqlite3.Connection, *, factory: str = "all") -> dict[str, Any]:
    return _boards._get_shortage_allocations_uncached(conn, factory=factory, deps=_board_deps())


def update_shortage_allocations(
    conn: sqlite3.Connection,
    *,
    sku_id: str,
    allocations: list[dict[str, Any]],
    factory: str = "all",
    actor: str = "排程员",
) -> dict[str, Any]:
    return _boards.update_shortage_allocations(
        conn, sku_id=sku_id, allocations=allocations, factory=factory, actor=actor, deps=_board_deps()
    )


# 车间生产派工单与 Excel 导出已抽离至 aps_dispatch_sheet.py（此处透传以保持 100% 向后兼容）
from backend.app.services.aps_dispatch_sheet import (  # noqa: F401
    _get_dispatch_sheet_uncached,
    export_dispatch_sheet_xlsx,
    get_dispatch_sheet,
)


def update_line_calendar_policy(
    conn: sqlite3.Connection,
    *,
    line_code: str,
    continuous_ops: bool = False,
    rest_weekday: int = 6,
    parallel_stations: int | None = None,
    factory: str = "all",
    actor: str = "排程员",
) -> dict[str, Any]:
    return _boards.update_line_calendar_policy(
        conn,
        line_code=line_code,
        continuous_ops=continuous_ops,
        rest_weekday=rest_weekday,
        parallel_stations=parallel_stations,
        factory=factory,
        actor=actor,
        deps=_board_deps(),
    )


def resolve_sku_line_rate(conn: sqlite3.Connection, sku_id: str, line_code: str) -> float:
    return _boards.resolve_sku_line_rate(conn, sku_id, line_code, deps=_board_deps())


def parallel_add_sku_to_line(
    conn: sqlite3.Connection,
    *,
    line_code: str,
    sku_id: str,
    plan_date: str,
    qty: float,
    station_slot: int = 2,
    overlap_ratio: float = 0.35,
    ss_borrow_qty: float = 0.0,
    replenish_date: str = "",
    due_date: str = "",
    note: str = "",
    factory: str = "all",
    actor: str = "排程员",
) -> dict[str, Any]:
    return _boards.parallel_add_sku_to_line(
        conn,
        line_code=line_code,
        sku_id=sku_id,
        plan_date=plan_date,
        qty=qty,
        station_slot=station_slot,
        overlap_ratio=overlap_ratio,
        ss_borrow_qty=ss_borrow_qty,
        replenish_date=replenish_date,
        due_date=due_date,
        note=note,
        factory=factory,
        actor=actor,
        deps=_board_deps(),
    )


def update_wo_overlap_and_station(
    conn: sqlite3.Connection,
    *,
    mo_id: str,
    overlap_ratio: float | None = None,
    station_slot: int | None = None,
    manual_override_note: str | None = None,
    factory: str = "all",
    actor: str = "排程员",
) -> dict[str, Any]:
    return _boards.update_wo_overlap_and_station(
        conn,
        mo_id=mo_id,
        overlap_ratio=overlap_ratio,
        station_slot=station_slot,
        manual_override_note=manual_override_note,
        factory=factory,
        actor=actor,
        deps=_board_deps(),
    )


def get_safety_stock_balance_board(conn: sqlite3.Connection, *, factory: str = "all") -> dict[str, Any]:
    return _boards.get_safety_stock_balance_board(conn, factory=factory, deps=_board_deps())


def apply_safety_stock_balance(
    conn: sqlite3.Connection,
    *,
    adjustments: list[dict[str, Any]],
    factory: str = "all",
    actor: str = "排程员",
) -> dict[str, Any]:
    return _boards.apply_safety_stock_balance(
        conn, adjustments=adjustments, factory=factory, actor=actor, deps=_board_deps()
    )


def apply_partial_delivery(
    conn: sqlite3.Connection,
    *,
    mo_id: str,
    first_batch_qty: float,
    backorder_due_date: str,
    reason: str = "",
    factory: str = "all",
    actor: str = "排程员",
) -> dict[str, Any]:
    return _boards.apply_partial_delivery(
        conn,
        mo_id=mo_id,
        first_batch_qty=first_batch_qty,
        backorder_due_date=backorder_due_date,
        reason=reason,
        factory=factory,
        actor=actor,
        deps=_board_deps(),
    )

def _build_closed_loop_meta(conn: sqlite3.Connection, items: list[dict[str, Any]]) -> dict[str, Any]:
    """为 aps_kpis._build_aps_v3_meta 提供红绿灯、产能、独立节拍、SKU子行与撤销栈聚合（零反向导入）。"""
    traffic_meta = enrich_aps_items_with_traffic_light(conn, items)
    line_capacities = get_line_capacities(conn, factory="all")
    sku_line_rates = get_sku_line_rates(conn)
    sku_rows_by_line = build_sku_rows_by_line(conn, items, sku_line_rates)
    undo_stack = get_undo_history(conn, limit=8)
    return {
        "traffic_meta": traffic_meta,
        "line_capacities": line_capacities,
        "sku_line_rates": sku_line_rates,
        "sku_rows_by_line": sku_rows_by_line,
        "undo_stack": undo_stack,
    }


from backend.app.core import hooks as _hooks

_hooks.register_hook("aps.evaluate_wo_kitting", evaluate_wo_kitting)
_hooks.register_hook("aps.build_closed_loop_meta", _build_closed_loop_meta)
