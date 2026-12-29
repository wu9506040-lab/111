"""急单 CTP 模拟与落地承诺服务（从 aps_order_mutations 拆分，#081/#082）。"""

from __future__ import annotations

import json
import logging
import math
import re
import sqlite3
from datetime import date, timedelta
from typing import Any

from backend.app.db.connection import append_audit, now_iso
from backend.app.db.repositories import (
    capacity_repo,
    inventory_repo,
    knowledge_rule_repo,
    mfg_engineering_repo,
    sku_repo,
    work_order_repo,
)
from backend.app.services.aps_calendar import _resolve_plan_week_start
from backend.app.services.aps_solver import (
    _check_urgent_kitting,
    _load_changeover_min,
    _load_frozen_locks,
    _resolve_setup_minutes,
    is_mo_frozen,
    load_planning_cost_params,
)
from backend.app.services.aps_timeline_and_eta import sync_all_work_order_material_etas

_LOG = logging.getLogger(__name__)



def simulate_urgent_order(
    conn: sqlite3.Connection,
    *,
    sku_id: str,
    qty: float,
    due_date: str,
    overview_loader: Any,
) -> dict[str, Any]:
    """急单/插单 What-if 影响试算：不修改数据库，真实检 BOM 齐套 + 工时缺口 + W1/W2/W3 方案。"""
    if qty <= 0:
        raise ValueError("插单数量必须大于 0")
    sku = conn.execute("SELECT * FROM skus WHERE sku_id = ?", (sku_id,)).fetchone()
    if sku is None:
        raise ValueError(f"未找到 SKU：{sku_id}")

    line_code = str(sku["main_line"])
    line = conn.execute("SELECT * FROM production_lines WHERE line_code = ?", (line_code,)).fetchone()
    if line is None:
        raise ValueError(f"SKU {sku_id} 缺少主产线配置")

    setup_matrix = _load_changeover_min(conn)
    # #081: 优先读取 SKU-产线专属速率与 CIP 工时，并按 due_date 截断可用产能窗口
    rate_row = conn.execute(
        "SELECT net_rate FROM sku_line_rates WHERE sku_id = ? AND line_code = ?", (sku_id, line_code)
    ).fetchone()
    net_rate = float((rate_row["net_rate"] if rate_row else None) or line["net_rate"] or 65.0)
    setup_h = round(_resolve_setup_minutes(dict(line), setup_matrix, None, str(line["category"])) / 60.0, 2)
    cip_h = round(float(setup_matrix.get("跨品类CIP清洗", 45.0)) / 60.0, 2) if str(sku["category"] or "") != str(line["category"] or "") else 0.0
    need_hours = round(qty / max(net_rate, 1.0) + setup_h + cip_h, 2)

    overview = overview_loader(conn)
    active = overview["active_plan"]
    l_stat = next((x for x in active["line_summary"] if x["line_code"] == line_code), None)
    wk_start = _resolve_plan_week_start(conn)
    hpd = max(4.0, float(line["hours_per_day"] or 12.0))
    try:
        due_dt = date.fromisoformat(str(due_date)[:10])
    except ValueError:
        due_dt = wk_start + timedelta(days=7)
    days_to_due = max(1, min(14, (due_dt - wk_start).days + 1))
    avail_14d = float(l_stat["available_hours"]) if l_stat else (hpd * 12.0)
    avail_before_due = round(avail_14d * (days_to_due / 14.0), 2)
    sched_before_due = round(
        sum(
            float(it.get("plan_hours") or 0.0) + float(it.get("setup_hours") or 0.0)
            for it in active["items"]
            if it["line_code"] == line_code and it["status"] == "已排产" and str(it.get("due_date") or "")[:10] <= due_dt.isoformat()
        ),
        2,
    )
    free_hours = max(0.0, round(avail_before_due - sched_before_due, 2))
    gap_hours = max(0.0, round(need_hours - free_hours, 2))

    kit_status, kit_detail, _ = _check_urgent_kitting(conn, sku_id, qty, due_date=due_date)

    # #082: 返回结构化 affected_mos 对象数组（含 delay_days/plan_qty/orig_due_date），并计算真实 promised_date
    extra_delay_days = max(1, int(math.ceil(gap_hours / hpd))) if gap_hours > 0 else 0
    affected_objs = [
        {
            "mo_id": str(item["mo_id"]),
            "sku_id": str(item.get("sku_id") or ""),
            "sku_name": str(item.get("sku_name") or ""),
            "orig_due_date": str(item.get("due_date") or ""),
            "due_date": str(item.get("due_date") or ""),
            "delay_days": extra_delay_days,
            "plan_qty": round(float(item.get("plan_qty") or 0.0), 1),
        }
        for item in active["items"]
        if item["line_code"] == line_code
        and item["status"] == "已排产"
        and not item["is_frozen"]
        and str(item["due_date"])[:10] >= due_dt.isoformat()
    ] if gap_hours > 0 else []
    affected = [a["mo_id"] for a in affected_objs]
    promised_date = (due_dt + timedelta(days=extra_delay_days)).isoformat() if extra_delay_days > 0 else due_dt.isoformat()

    cost_params = load_planning_cost_params(conn)
    half_qty = int(round(qty / 2.0))
    rem_qty = int(round(qty - half_qty))
    w1_cost = 0
    w2_cost = round(max(gap_hours, 2.0) * float(cost_params["overtime_cost_per_hour"]), 0)
    w3_inhouse_h = round(max(1.0, need_hours * 0.35), 2)
    w3_cost = round(qty * float(cost_params["subcontract_cost_per_unit"]) * 0.5, 0)

    options = [
        {
            "option_id": "W1",
            "name": "W1 拆批交付",
            "recommendation": "推荐" if gap_hours > 0 else "可选",
            "description": f"{qty:.0f} 箱拆为 2 批：{due_date} 交 {half_qty} 箱，下周交 {rem_qty} 箱",
            "due_impact": "首批准时，第 2 批顺延 5 天",
            "cost_impact": w1_cost,
            "affected_orders": 0,
            "conclusion": "对现有排产冲击最小、零额外加班/外协成本",
        },
        {
            "option_id": "W2",
            "name": f"W2 整单排入 {line_code}",
            "recommendation": "推荐" if gap_hours == 0 else "可选",
            "description": f"{qty:.0f} 箱整单插入 {line['line_name']}（需 {need_hours:.1f}h）",
            "due_impact": f"本单准时；{'挤压 ' + ', '.join(affected[:3]) if affected else '不影响现有工单'}",
            "cost_impact": 0 if gap_hours == 0 else w2_cost,
            "affected_orders": len(affected),
            "conclusion": "可保本急单交期，缺口需靠加班或协商顺延被挤占工单",
        },
        {
            "option_id": "W3",
            "name": "W3 外协包装/加工",
            "recommendation": "不推荐" if gap_hours < 15 else "备选",
            "description": f"{qty:.0f} 箱外协包装，厂内仅占主工序 {w3_inhouse_h}h（较整单减负 65%）",
            "due_impact": "本单准时且大幅缓解产线瓶颈",
            "cost_impact": w3_cost,
            "affected_orders": 0,
            "conclusion": "成本最高，且需提前核验包材/内托是否额外缺料",
        },
    ]

    return {
        "sku_id": sku_id,
        "sku_name": str(sku["sku_name"]),
        "line_code": line_code,
        "line_name": str(line["line_name"]),
        "qty": qty,
        "due_date": due_date,
        "need_hours": need_hours,
        "free_hours": free_hours,
        "gap_hours": gap_hours,
        "kitting_status": kit_status,
        "shortage_detail": kit_detail,
        "affected_mos": affected_objs,
        "affected_mo_ids": affected,
        "promised_date": promised_date,
        "can_fit_directly": gap_hours <= 0 and kit_status != "缺料",
        "options": options,
    }


def commit_urgent_order(
    conn: sqlite3.Connection,
    *,
    sku_id: str,
    qty: float,
    due_date: str,
    option_id: str = "W1",
    actor: str = "排程员",
) -> dict[str, Any]:
    """确认插单：真实执行 BOM 齐套检查，W1 拆批 / W2 整单 / W3 外协按 35% 厂内工时落库。"""
    sim = simulate_urgent_order(conn, sku_id=sku_id, qty=qty, due_date=due_date)
    line = conn.execute("SELECT * FROM production_lines WHERE line_code = ?", (sim["line_code"],)).fetchone()
    assert line is not None
    net_rate = float(line["net_rate"] or 65.0)
    setup_matrix = _load_changeover_min(conn)
    setup_h = round(_resolve_setup_minutes(dict(line), setup_matrix, None, str(line["category"])) / 60.0, 2)

    week_start = _resolve_plan_week_start(conn)
    ym_tag = week_start.strftime("%y%m")
    mo_rows = conn.execute("SELECT mo_id FROM work_orders").fetchall()
    max_mo = max([int(m.group(1)) for r in mo_rows if (m := re.search(r"(\d+)$", str(r["mo_id"])))], default=20)
    ins_rows = conn.execute("SELECT insert_id FROM urgent_orders").fetchall()
    max_ins = max([int(m.group(1)) for r in ins_rows if (m := re.search(r"(\d+)$", str(r["insert_id"])))], default=6)

    new_mo_id = f"MO-{ym_tag}-{max_mo + 1:03d}"
    new_ins_id = f"INS-{ym_tag}-{max_ins + 1:03d}"

    eff_qty = round(qty / 2.0) if option_id == "W1" else qty
    raw_hours = eff_qty / max(net_rate, 1.0)
    # W3 外协包装/加工：厂内仅消耗 35% 核心前道工时，65% 包装工时由外协承担
    eff_hours = round(max(1.0, raw_hours * 0.35 if option_id == "W3" else raw_hours), 2)
    kit_status, kit_detail, max_ratio = _check_urgent_kitting(conn, sku_id, eff_qty, due_date=due_date)
    bom_rows_c = conn.execute("SELECT material_id, qty_per_unit FROM bom_items WHERE sku_id = ?", (sku_id,)).fetchall()
    mat_demand_tot = round(sum(eff_qty * float(b["qty_per_unit"] or 0.0) for b in bom_rows_c), 2)
    mat_gap_tot = round(mat_demand_tot * float(max_ratio or 0.0), 2)

    work_order_repo.insert_work_order(
        conn,
        {
            "mo_id": new_mo_id,
            "sku_id": sku_id,
            "sku_name": sim["sku_name"],
            "line_code": sim["line_code"],
            "line_name": sim["line_name"],
            "factory_code": str(line["factory_code"]),
            "plan_qty": eff_qty,
            "plan_hours": eff_hours,
            "setup_hours": setup_h,
            "net_rate": net_rate,
            "due_date": due_date,
            "priority": "急",
            "is_frozen": 0,
            "kitting_status": kit_status,
            "shortage_detail": kit_detail,
            "mat_demand_total": mat_demand_tot,
            "mat_gap_total": mat_gap_tot,
            "max_gap_ratio": max_ratio,
            "freeze_note": "",
            "notes": f"来自插单 {new_ins_id}（{option_id}{'·外协减负65%' if option_id == 'W3' else ''}）",
        },
    )
    # #081: W1 拆批落库第 2 批尾单，不再静默丢弃；W3 外协自动建委外单
    second_mo_id = ""
    if option_id == "W1" and (qty - eff_qty) > 0:
        rem_q2 = round(qty - eff_qty, 1)
        second_mo_id = f"{new_mo_id}-B"
        try:
            due2_str = (date.fromisoformat(str(due_date)[:10]) + timedelta(days=5)).isoformat()
        except ValueError:
            due2_str = due_date
        k2, d2, r2 = _check_urgent_kitting(conn, sku_id, rem_q2, due_date=due2_str)
        work_order_repo.insert_work_order(
            conn,
            {
                "mo_id": second_mo_id,
                "sku_id": sku_id,
                "sku_name": sim["sku_name"],
                "line_code": sim["line_code"],
                "line_name": sim["line_name"],
                "factory_code": str(line["factory_code"]),
                "plan_qty": rem_q2,
                "plan_hours": round(max(0.5, rem_q2 / max(net_rate, 1.0)), 2),
                "setup_hours": 0.0,
                "net_rate": net_rate,
                "due_date": due2_str,
                "priority": "高",
                "is_frozen": 0,
                "kitting_status": k2,
                "shortage_detail": d2,
                "mat_demand_total": round(sum(rem_q2 * float(b["qty_per_unit"] or 0.0) for b in bom_rows_c), 2),
                "mat_gap_total": round(sum(rem_q2 * float(b["qty_per_unit"] or 0.0) for b in bom_rows_c) * float(r2 or 0.0), 2),
                "max_gap_ratio": r2,
                "freeze_note": "",
                "notes": f"来自插单 {new_ins_id}（W1 拆批第2批）",
            },
        )
    elif option_id == "W3":
        try:
            from backend.app.services import aps_enterprise_constraints as _aec
            _aec.ensure_v13_tables(conn)
            vrow = conn.execute("SELECT vendor_code FROM subcontractor_calendars ORDER BY vendor_code LIMIT 1").fetchone()
            if vrow:
                _aec.dispatch_subcontract_order(
                    conn,
                    vendor_code=str(vrow["vendor_code"]),
                    sku_id=sku_id,
                    sku_name=sim["sku_name"],
                    qty=round(qty * 0.65, 1),
                    dispatch_date=week_start.isoformat(),
                    source_mo_id="",
                    notes=f"急单 {new_ins_id} W3 外协包装",
                    actor=actor,
                )
        except Exception as exc:
            _LOG.warning("commit_urgent_order W3 subcontract skipped: %s", exc)

    aff_ids_str = ",".join(sim.get("affected_mo_ids") or [a["mo_id"] if isinstance(a, dict) else str(a) for a in (sim.get("affected_mos") or [])])
    conn.execute(
        """
        INSERT INTO urgent_orders VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            new_ins_id, f"SO-URG-{max_ins + 1:03d}", sku_id, sim["sku_name"], qty,
            now_iso(), due_date, sim.get("promised_date") or due_date, aff_ids_str,
            f"需工时 {sim['need_hours']}h，缺口 {sim['gap_hours']}h，齐套：{kit_status}",
            f"已按 {option_id} 写入工单 {new_mo_id}" + (f" + {second_mo_id}" if second_mo_id else "") + f"（本周厂内 {eff_qty:.0f} 箱 / {eff_hours}h）",
            "已处理", f"由 {actor} 确认加入排程",
        ),
    )
    work_order_repo.clear_active_aps_cache(conn)
    from backend.app.db.cache import bump_write_version
    bump_write_version(conn)
    append_audit(
        conn, actor=actor, action_type="确认插单", target_obj=f"{new_ins_id} → {new_mo_id}",
        before_val="模拟态", after_val=f"{sku_id} {eff_qty:.0f}箱 / {eff_hours}h / 齐套:{kit_status} ({option_id})",
        approval_status="已生效", notes="写入工单并触发 APS 重排",
    )
    return {
        "insert_id": new_ins_id,
        "mo_id": new_mo_id,
        "option_id": option_id,
        "scheduled_qty": eff_qty,
        "scheduled_hours": eff_hours,
        "kitting_status": kit_status,
        "shortage_detail": kit_detail,
    }


