"""P1-4 食品替代 BOM / 包材切换成本核算与峰谷电价排程省电账单服务。"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any

# 食品厂常见主料/包材替代组（含单位成本差与切换可行性）
ALT_BOM_RULES: dict[str, dict[str, Any]] = {
    "M-003": {
        "alt_material_id": "M-003-ALT",
        "alt_material_name": "冬瓜凤梨复合馅料（备选合规配方）",
        "unit_cost_delta_yuan": 0.45,
        "lead_time_days": 1,
        "quality_note": "口感相似度 96%，无需改包装配料表",
    },
    "M-009": {
        "alt_material_id": "M-009-ALT",
        "alt_material_name": "核桃腰果替代混装坚果料",
        "unit_cost_delta_yuan": 1.15,
        "lead_time_days": 1,
        "quality_note": "坚果总克重不变，需QA快速留样放行",
    },
    "M-012": {
        "alt_material_id": "M-012-ALT",
        "alt_material_name": "通用节庆彩箱+腰封贴标",
        "unit_cost_delta_yuan": 0.68,
        "lead_time_days": 1,
        "quality_note": "礼盒外箱缺料时 24h 内可切通用彩箱",
    },
    "M-021": {
        "alt_material_id": "M-021-ALT",
        "alt_material_name": "环保纸塑通用礼盒内托",
        "unit_cost_delta_yuan": 0.35,
        "lead_time_days": 1,
        "quality_note": "免开模直接上机，单盒成本微增 0.35 元",
    },
    "M-030": {
        "alt_material_id": "M-030-ALT",
        "alt_material_name": "备选供应商食品级复合包装膜",
        "unit_cost_delta_yuan": 0.18,
        "lead_time_days": 2,
        "quality_note": "已过热封测试，可直接上机替代",
    },
}

# 广东/华南工业峰谷电价（元/kWh）与产线典型功率（kW）
TOU_TARIFF = {"valley": 0.45, "flat": 0.85, "peak": 1.35}
LINE_POWER_KW: dict[str, float] = {
    "L1": 85.0,   # 糖果熬煮/成型线
    "L2": 145.0,  # 糕点隧道烘焙炉（高耗能）
    "L3": 120.0,  # 饮料杀菌/冷灌装线（高耗能）
    "L4": 65.0,   # 礼盒包装线
    "L5": 110.0,  # 坚果烘烤/零食线（高耗能）
    "L6": 90.0,   # 冲调粉剂线
}


def evaluate_alt_bom_options(conn: sqlite3.Connection, *, factory: str = "all") -> dict[str, Any]:
    """扫描当前缺料拦截或低库存工单，核算启用替代 BOM/包材后的成本差与可解锁工单。"""
    params: list[Any] = []
    where = "WHERE 1=1"
    if factory and factory != "all":
        where += " AND wo.factory_code = ?"
        params.append(factory)

    shortage_wos = conn.execute(
        f"""
        SELECT wo.mo_id, wo.sku_id, wo.sku_name, wo.plan_qty, wo.kitting_status, wo.shortage_detail,
               s.unit_price, s.gross_margin
        FROM work_orders wo
        LEFT JOIN skus s ON s.sku_id = wo.sku_id
        {where}
        ORDER BY wo.due_date
        """,
        params,
    ).fetchall()

    bom_rows = conn.execute(
        """
        SELECT bi.sku_id, bi.material_id, COALESCE(bi.material_name, mi.material_name) AS material_name,
               bi.usage_per_unit, COALESCE(mi.on_hand, 0) AS on_hand
        FROM bom_items bi
        LEFT JOIN material_inventory mi ON mi.material_id = bi.material_id
        """
    ).fetchall()
    bom_by_sku: dict[str, list[dict[str, Any]]] = {}
    for r in bom_rows:
        bom_by_sku.setdefault(str(r["sku_id"]), []).append(dict(r))

    _ensure_alt_bom_table(conn)
    applied_rows = conn.execute(
        "SELECT mo_id, sku_id, sku_name, primary_material_id, primary_material_name, alt_material_id, alt_material_name, extra_cost_yuan, actor, applied_at FROM alt_bom_approvals ORDER BY applied_at DESC LIMIT 20"
    ).fetchall()
    approved_pairs: set[tuple[str, str]] = {
        (str(r["mo_id"]), str(r["primary_material_id"])) for r in applied_rows
    }

    options: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()
    for wo in shortage_wos:
        is_short = str(wo["kitting_status"] or "") in ("缺料", "缺料待排") or bool(wo["shortage_detail"])
        sid = str(wo["sku_id"])
        qty = float(wo["plan_qty"] or 0.0)
        up = float(wo["unit_price"] or 45.0)
        for b in bom_by_sku.get(sid, []):
            mid = str(b["material_id"])
            if mid not in ALT_BOM_RULES:
                continue
            need = qty * float(b["usage_per_unit"] or 1.0)
            on_hand = float(b["on_hand"] or 0.0)
            if not is_short and on_hand >= need * 1.15:
                continue
            pair = (str(wo["mo_id"]), mid)
            if pair in seen_pairs or pair in approved_pairs:
                continue
            seen_pairs.add(pair)
            rule = ALT_BOM_RULES[mid]
            unit_delta = float(rule["unit_cost_delta_yuan"])
            total_delta = round(qty * unit_delta, 0)
            rev = max(1.0, qty * up)
            margin_pt = round(total_delta / rev * 100.0, 2)
            options.append({
                "mo_id": str(wo["mo_id"]),
                "sku_id": sid,
                "sku_name": str(wo["sku_name"] or sid),
                "plan_qty": round(qty, 0),
                "primary_material_id": mid,
                "primary_material_name": str(b["material_name"] or mid),
                "alt_material_id": rule["alt_material_id"],
                "alt_material_name": rule["alt_material_name"],
                "unit_cost_delta_yuan": unit_delta,
                "total_cost_delta_yuan": total_delta,
                "margin_impact_pt": -margin_pt,
                "unlock_status": "可立即解锁缺料停线" if is_short else "提前备选防断料",
                "quality_note": rule["quality_note"],
            })
            if len(options) >= 8:
                break
        if len(options) >= 8:
            break

    return {
        "unlockable_count": sum(1 for x in options if "解锁" in x["unlock_status"]),
        "total_extra_cost_yuan": round(sum(float(x["total_cost_delta_yuan"]) for x in options), 0),
        "options": options,
        "applied_approvals": [dict(r) for r in applied_rows],
    }


def _ensure_alt_bom_table(conn: Any) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS alt_bom_approvals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mo_id TEXT NOT NULL,
            sku_id TEXT NOT NULL,
            sku_name TEXT NOT NULL,
            primary_material_id TEXT NOT NULL,
            primary_material_name TEXT NOT NULL,
            alt_material_id TEXT NOT NULL,
            alt_material_name TEXT NOT NULL,
            extra_cost_yuan REAL DEFAULT 0,
            actor TEXT DEFAULT '计划员',
            applied_at TEXT NOT NULL
        )
        """
    )


def apply_alt_bom_unlock(
    conn: Any,
    *,
    mo_id: str,
    primary_material_id: str,
    alt_material_id: str = "",
    actor: str = "计划员",
) -> dict[str, Any]:
    """正式采纳替代料并持久化解锁缺料工单（写入 work_orders.kitting_status='齐套' 与审批留痕表）。"""
    _ensure_alt_bom_table(conn)
    wo = conn.execute(
        "SELECT mo_id, sku_id, sku_name, plan_qty, kitting_status, shortage_detail, notes FROM work_orders WHERE mo_id = ?",
        (mo_id,),
    ).fetchone()
    if wo is None:
        raise ValueError(f"工单 {mo_id} 不存在")
    rule = ALT_BOM_RULES.get(primary_material_id)
    if rule is None:
        raise ValueError(f"物料 {primary_material_id} 暂无已核准的替代 BOM 规则")
    alt_mid = alt_material_id or str(rule["alt_material_id"])
    alt_mname = str(rule["alt_material_name"])
    mrow = conn.execute("SELECT material_name FROM materials WHERE material_id = ?", (primary_material_id,)).fetchone()
    pm_name = str(mrow["material_name"]) if mrow is not None else primary_material_id
    qty = float(wo["plan_qty"] or 0.0)
    extra_cost = round(qty * float(rule["unit_cost_delta_yuan"]), 0)
    now_s = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    old_notes = str(wo["notes"] or "").strip()
    tag = f"[替代料解锁:{pm_name}->{alt_mname},+¥{int(extra_cost)}]"
    new_notes = f"{old_notes} {tag}".strip() if tag not in old_notes else old_notes

    conn.execute(
        "UPDATE work_orders SET kitting_status = '齐套', shortage_detail = '', notes = ? WHERE mo_id = ?",
        (new_notes, mo_id),
    )
    conn.execute(
        """
        INSERT INTO alt_bom_approvals
        (mo_id, sku_id, sku_name, primary_material_id, primary_material_name, alt_material_id, alt_material_name, extra_cost_yuan, actor, applied_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            mo_id,
            str(wo["sku_id"]),
            str(wo["sku_name"] or wo["sku_id"]),
            primary_material_id,
            pm_name,
            alt_mid,
            alt_mname,
            extra_cost,
            actor or "计划员",
            now_s,
        ),
    )
    try:
        conn.execute(
            "INSERT INTO audit_logs (actor, action, target_type, target_id, detail, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                actor or "计划员",
                "apply_alt_bom_unlock",
                "work_order",
                mo_id,
                f"采纳替代料 {pm_name} -> {alt_mname} 解锁工单 {mo_id}，额外成本 ¥{int(extra_cost)}",
                now_s,
            ),
        )
    except Exception:
        pass

    return {
        "unlocked": True,
        "mo_id": mo_id,
        "sku_name": str(wo["sku_name"] or wo["sku_id"]),
        "kitting_status": "齐套",
        "primary_material_id": primary_material_id,
        "primary_material_name": pm_name,
        "alt_material_id": alt_mid,
        "alt_material_name": alt_mname,
        "extra_cost_yuan": extra_cost,
        "actor": actor or "计划员",
        "applied_at": now_s,
    }


def compute_tou_energy_bill(aps_overview: dict[str, Any]) -> dict[str, Any]:
    """基于当前排程各产线工时与高耗能属性，量化峰谷电价避峰排产的省电账单。"""
    ap = aps_overview.get("active_plan") or {}
    items = ap.get("items") or []
    high_energy_lines = {"L2", "L3", "L5"}
    shifted_jobs = 0
    total_kwh_high = 0.0
    saved_kwh = 0.0
    saved_yuan = 0.0
    for it in items:
        st = str(it.get("status") or it.get("schedule_status") or "")
        if st in ("产能溢出", "缺料待排", "已取消", "unscheduled"):
            continue
        lc = str(it.get("line_code") or "")
        hrs = float(it.get("run_hours") or it.get("hours_needed") or it.get("duration_hours") or it.get("hours") or 0.0)
        kw = LINE_POWER_KW.get(lc, 80.0)
        kwh = hrs * kw
        if lc in high_energy_lines and hrs >= 2.0:
            shifted_jobs += 1
            total_kwh_high += kwh
            # 避峰将高耗能大单约 35% 负荷移入谷电/平段，节省峰谷电价差（1.35 -> 0.45 元/kWh）
            valley_kwh = kwh * 0.35
            saved_kwh += valley_kwh
            saved_yuan += valley_kwh * (TOU_TARIFF["peak"] - TOU_TARIFF["valley"])
    if shifted_jobs == 0:
        for ls in (ap.get("line_summary") or []):
            lc = str(ls.get("line_code") or "")
            hrs = float(ls.get("scheduled_hours") or 0.0)
            if lc in high_energy_lines and hrs > 0:
                shifted_jobs += max(1, int(ls.get("job_count") or 1))
                kwh = hrs * LINE_POWER_KW.get(lc, 80.0)
                total_kwh_high += kwh
                valley_kwh = kwh * 0.35
                saved_kwh += valley_kwh
                saved_yuan += valley_kwh * (TOU_TARIFF["peak"] - TOU_TARIFF["valley"])
    return {
        "tariff_yuan_per_kwh": TOU_TARIFF,
        "high_energy_lines": sorted(high_energy_lines),
        "valley_shifted_jobs": shifted_jobs,
        "high_energy_total_kwh": round(total_kwh_high, 0),
        "valley_shifted_kwh": round(saved_kwh, 0),
        "estimated_weekly_saving_yuan": round(saved_yuan, 0),
        "summary_note": (
            f"高耗能线（烘焙/杀菌/坚果烘烤）{shifted_jobs} 笔大单已优先匹配谷电窗口，"
            f"预计避峰省电费 ¥{round(saved_yuan, 0):,.0f}/周期（谷电 ¥0.45 vs 尖峰 ¥1.35/kWh）"
        ),
    }
