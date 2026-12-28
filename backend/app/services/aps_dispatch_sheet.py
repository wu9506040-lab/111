"""APS 阶段三向下输出：车间生产派工单与仓库领料清单（100% 只读与 Excel 导出）。

由 aps_closed_loop.py 抽离（Wave 26），包含：
- get_dispatch_sheet（带读缓存）
- _get_dispatch_sheet_uncached（按 日期 × 产线 × SKU 生成派工单与领料清单）
- export_dispatch_sheet_xlsx（openpyxl 车间生产计划指令单导出）
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from datetime import date, timedelta
from typing import Any


def get_dispatch_sheet(
    conn: sqlite3.Connection,
    *,
    factory: str = "all",
    target_date: str = "all",
    line_code: str = "all",
) -> dict[str, Any]:
    """阶段三向下输出：按「日期 × 产线 × SKU」生成车间可执行生产计划指令单 + 仓库领料清单。"""
    from backend.app.db.cache import cached_read

    return cached_read(
        conn,
        "aps:dispatch_sheet",
        (str(factory or "all"), str(target_date or "all"), str(line_code or "all")),
        lambda: _get_dispatch_sheet_uncached(conn, factory=factory, target_date=target_date, line_code=line_code),
        ttl_sec=120.0,
    )


def _get_dispatch_sheet_uncached(
    conn: sqlite3.Connection,
    *,
    factory: str = "all",
    target_date: str = "all",
    line_code: str = "all",
) -> dict[str, Any]:
    from backend.app.services import aps

    ov = aps.get_aps_overview(conn, factory=factory, plan_id="方案C", horizon_days=14, include_alternatives=False)
    freeze_days = int(ov["freeze_days"]) if ov.get("freeze_days") is not None else 3
    freeze_mode = str((ov.get("policy_ui") or {}).get("freeze_mode") or "hybrid")
    items = [it for it in (ov.get("active_plan", {}).get("items") or []) if str(it.get("status") or "") == "已排产"]
    abnormal_items = [
        {
            "mo_id": str(it["mo_id"]),
            "sku_id": str(it["sku_id"]),
            "sku_name": str(it.get("sku_name") or ""),
            "line_code": str(it.get("line_code") or ""),
            "line_name": str(it.get("line_name") or ""),
            "status": str(it.get("status") or ""),
            "due_date": str(it.get("due_date") or ""),
            "root_cause_type": str(it.get("root_cause_type") or ""),
            "root_cause_detail": str(it.get("root_cause_detail") or ""),
        }
        for it in (ov.get("active_plan", {}).get("items") or [])
        if str(it.get("status") or "") in ("缺料待排", "排不下") or it.get("on_time") is False
    ]
    daily_cal = ov.get("daily_calendar_matrix") or {}
    sku_rates = ov.get("sku_line_rates") or {}
    fac_names = {
        str(r["factory_code"]): str(r["factory_name"])
        for r in conn.execute("SELECT factory_code, factory_name FROM factories").fetchall()
    }
    bom_by_sku: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for b in conn.execute(
        "SELECT sku_id, material_id, material_name, unit, usage_per_unit, COALESCE(scrap_rate, 0.0) AS scrap_rate, COALESCE(stage_name, '后道包装') AS stage_name FROM bom_items"
    ).fetchall():
        bom_by_sku[str(b["sku_id"])].append(dict(b))
    mat_inv = {
        str(r["material_id"]): dict(r)
        for r in conn.execute("SELECT material_id, on_hand, in_transit, eta_date, unit, status FROM material_inventory").fetchall()
    }
    mat_master = {
        str(r["material_id"]): dict(r)
        for r in conn.execute("SELECT material_id, material_name, supplier, lead_time_days FROM materials").fetchall()
    }
    alt_by_mat = {
        str(r["material_id"]): dict(r)
        for r in conn.execute("SELECT * FROM material_alternates").fetchall()
    }

    week_start = date.fromisoformat(str(ov.get("start_date") or aps._resolve_plan_week_start(conn).isoformat())[:10])
    horizon_days = int(ov.get("horizon_days") or 14)

    # 按日 × 产线 × SKU 展开每日可执行计划明细（严格采用求解器精确逐日工时 day_usage_map，确保单班工时与排产工时 100% 自洽，冻结状态严格对齐 D1-D3）
    shift_label_map = {
        "standard": "常规单班(8h)",
        "overtime_2h": "平日加班(8+2h)",
        "overtime_4h": "平日加班(8+4h)",
        "double_shift": "双班(16h)",
        "triple_shift": "三班(22h)",
        "weekend_open": "周末开班(8+2h)",
        "weekend_ot": "周末弹性加班",
        "shutdown": "计划停线",
        "weekend_off": "周日休息",
    }
    daily_plan_rows: list[dict[str, Any]] = []
    lc_filter = (line_code or "all").strip()
    td = (target_date or "all").strip()

    for it in items:
        lc_it = str(it.get("line_code") or "")
        if lc_filter != "all" and lc_it != lc_filter:
            continue
        sd_idx = it.get("start_day")
        ed_idx = it.get("end_day")
        if sd_idx is None or ed_idx is None:
            continue
        tot_q = float(it.get("plan_qty") or 0.0)
        tot_h = float(it.get("plan_hours") or 0.0)
        setup_h = float(it.get("setup_hours") or 0.0)
        sid = str(it.get("sku_id") or "")
        from backend.app.db.repositories import master_repo as _mr
        fcode = str(it.get("factory_code") or _mr.get_default_factory_code(conn))
        fname = fac_names.get(fcode, fcode)
        rate_val = float((sku_rates.get(f"{sid}@{lc_it}") or {}).get("net_rate") or it.get("net_rate") or 60.0)
        cal_days = {int(c["day_idx"]): c for c in (daily_cal.get(lc_it) or [])}

        usage_map: dict[str, float] = dict(it.get("day_usage_map") or {})
        day_entries: list[tuple[int, str, float]] = []
        if usage_map:
            for d_str, hrs in sorted(usage_map.items()):
                try:
                    d_i = (date.fromisoformat(d_str[:10]) - week_start).days
                except ValueError:
                    continue
                if 0 <= d_i < horizon_days and float(hrs) > 1e-4:
                    day_entries.append((d_i, d_str[:10], float(hrs)))
        if not day_entries:
            span_days = [d for d in range(max(0, int(sd_idx)), min(horizon_days - 1, int(ed_idx)) + 1)]
            valid_span = [d for d in span_days if float((cal_days.get(d) or {}).get("cap_hours") or 0.0) > 0.1] or span_days
            for d_i in valid_span:
                p_date = (week_start + timedelta(days=d_i)).isoformat()
                day_entries.append((d_i, p_date, (tot_h + setup_h) / max(1, len(valid_span))))

        sum_h_entries = sum(x[2] for x in day_entries) or 1.0
        mo_is_frozen = aps.is_mo_frozen(
            sd_idx,
            freeze_days,
            it.get("is_frozen"),
            supervisor_unfrozen=it.get("supervisor_unfrozen"),
            freeze_mode=freeze_mode,
        )
        line_display = aps._format_line_display(lc_it, it.get("line_name") or lc_it)
        for pos, (d_idx, p_date, raw_day_h) in enumerate(day_entries):
            if td != "all" and p_date != td:
                continue
            cinfo = cal_days.get(d_idx) or {}
            smode = str(cinfo.get("shift_mode") or "standard")
            cap_h = float(cinfo.get("cap_hours") or 8.0)
            # 当日工时严格不超过当日班次上限，且产量按精确工时占比拆分
            eff_day_h = round(min(raw_day_h, cap_h) if cap_h > 0 else raw_day_h, 1)
            eff_day_q = round(tot_q * (raw_day_h / sum_h_entries), 0)
            daily_plan_rows.append(
                {
                    "plan_date": p_date,
                    "day_label": f"D{d_idx + 1}",
                    "workshop_name": f"{fname}·生产车间",
                    "line_code": lc_it,
                    "line_name": line_display,
                    "shift_label": shift_label_map.get(smode, smode),
                    "day_cap_hours": cap_h,
                    "day_load_pct": float(cinfo.get("load_pct") or 0.0),
                    "mo_id": str(it["mo_id"]),
                    "sku_id": sid,
                    "sku_name": str(it.get("sku_name") or ""),
                    "daily_qty": eff_day_q,
                    "daily_hours": eff_day_h,
                    "net_rate": round(rate_val, 1),
                    "setup_note": (str(it.get("setup_type") or "换线") + f" {setup_h:g}h") if (pos == 0 and setup_h > 0) else "连产免换线",
                    "due_date": str(it.get("due_date") or ""),
                    "is_frozen": mo_is_frozen,
                    "freeze_status_label": (f"冻结执行 (D1–D{freeze_days})" if freeze_days > 0 else "冻结执行") if mo_is_frozen else "弹性计划",
                    "check_status": str(it.get("check_status") or "green"),
                    "on_time": bool(it.get("on_time", True)),
                    "root_cause_type": str(it.get("root_cause_type") or "正常"),
                    "root_cause_detail": str(it.get("root_cause_detail") or ""),
                }
            )
    daily_plan_rows.sort(key=lambda x: (x["plan_date"], aps._line_sort_key(x["line_code"]), x["sku_id"], x["mo_id"]))

    available_dates = sorted({str(it.get("start_date") or "")[:10] for it in items if it.get("start_date")} | {r["plan_date"] for r in daily_plan_rows})
    available_lines = sorted(
        {
            (str(it.get("line_code") or ""), aps._format_line_display(it.get("line_code"), it.get("line_name")))
            for it in items
        },
        key=lambda x: aps._line_sort_key(x[0]),
    )
    scoped = [
        it for it in items
        if (td == "all" or str(it.get("start_date") or "")[:10] == td)
        and (lc_filter == "all" or str(it.get("line_code") or "") == lc_filter)
    ]
    scoped.sort(
        key=lambda x: (
            str(x.get("factory_code") or ""),
            aps._line_sort_key(x.get("line_code") or ""),
            str(x.get("start_date") or ""),
            str(x.get("sku_id") or ""),
        )
    )

    dispatch_rows: list[dict[str, Any]] = []
    picking_rows: list[dict[str, Any]] = []
    picking_agg: dict[str, dict[str, Any]] = {}

    for it in scoped:
        from backend.app.db.repositories import master_repo as _mr
        fcode = str(it.get("factory_code") or _mr.get_default_factory_code(conn))
        fname = fac_names.get(fcode, fcode)
        qty = float(it.get("plan_qty") or 0.0)
        sid = str(it.get("sku_id") or "")
        lc_it = str(it.get("line_code") or "")
        line_display = aps._format_line_display(lc_it, it.get("line_name") or lc_it)
        mo_is_frozen = aps.is_mo_frozen(
            it.get("start_day"),
            freeze_days,
            it.get("is_frozen"),
            supervisor_unfrozen=it.get("supervisor_unfrozen"),
            freeze_mode=freeze_mode,
        )
        dispatch_rows.append(
            {
                "mo_id": str(it["mo_id"]),
                "factory_code": fcode,
                "workshop_name": f"{fname}·包装生产车间",
                "line_code": lc_it,
                "line_name": line_display,
                "start_date": str(it.get("start_date") or ""),
                "due_date": str(it.get("due_date") or ""),
                "sku_id": sid,
                "sku_name": str(it.get("sku_name") or ""),
                "plan_qty": round(qty, 0),
                "plan_hours": float(it.get("plan_hours") or 0.0),
                "is_frozen": mo_is_frozen,
                "check_status": str(it.get("check_status") or "green"),
            }
        )

    # 严格按 (start_date, 自然产线序, mo_id) 顺序累加扣减在库余额，杜绝同一物料超卖虚标「库存充足」
    remaining_on_hand: dict[str, float] = {
        mid: round(max(0.0, float(minfo.get("on_hand") or 0.0)), 4)
        for mid, minfo in mat_inv.items()
    }
    remaining_alt_on_hand: dict[str, float] = {}
    for _mid_k, _alt_rec in alt_by_mat.items():
        if int(_alt_rec.get("is_enabled") or 0) == 1:
            _amid = str(_alt_rec.get("alt_material_id") or "")
            if _amid and _amid not in remaining_alt_on_hand:
                _a_oh = float((mat_inv.get(_amid) or {}).get("on_hand") or _alt_rec.get("alt_on_hand") or 0.0)
                remaining_alt_on_hand[_amid] = round(max(0.0, _a_oh), 4)

    picking_scoped = sorted(
        scoped,
        key=lambda x: (
            str(x.get("start_date") or ""),
            aps._line_sort_key(x.get("line_code") or ""),
            str(x.get("mo_id") or ""),
        ),
    )
    for it in picking_scoped:
        qty = float(it.get("plan_qty") or 0.0)
        sid = str(it.get("sku_id") or "")
        lc_it = str(it.get("line_code") or "")
        line_display = aps._format_line_display(lc_it, it.get("line_name") or lc_it)
        boms = bom_by_sku.get(sid) or [
            {"material_id": "M-001", "material_name": "食品级主辅原料包", "unit": "kg", "usage_per_unit": 0.45, "scrap_rate": 0.02}
        ]
        for b in boms:
            mid = str(b["material_id"])
            req_qty = round(qty * float(b["usage_per_unit"] or 0.5) * (1.0 + float(b.get("scrap_rate") or 0.0)), 1)
            minfo = mat_inv.get(mid) or {}
            unit = str(b.get("unit") or minfo.get("unit") or "kg")
            orig_oh = round(float(minfo.get("on_hand") or 0.0), 1)
            rem_before = round(float(remaining_on_hand.get(mid, 0.0)), 4)

            shortage_gap = 0.0
            if rem_before + 1e-6 >= req_qty:
                remaining_on_hand[mid] = round(max(0.0, rem_before - req_qty), 4)
                row_status = "库存充足"
            else:
                primary_gap = round(max(0.0, req_qty - rem_before), 1)
                alt = alt_by_mat.get(mid)
                if alt and int(alt.get("is_enabled") or 0) == 1:
                    alt_mid = str(alt.get("alt_material_id") or "")
                    conv = max(1e-6, float(alt.get("conversion_ratio") or 1.0))
                    alt_rem = round(float(remaining_alt_on_hand.get(alt_mid, 0.0)), 4)
                    alt_equiv = alt_rem / conv
                    if alt_equiv + 1e-6 >= primary_gap:
                        remaining_on_hand[mid] = 0.0
                        remaining_alt_on_hand[alt_mid] = round(max(0.0, alt_rem - primary_gap * conv), 4)
                        row_status = f"替代料补足({alt.get('alt_material_name') or alt_mid})"
                        shortage_gap = 0.0
                    else:
                        remaining_on_hand[mid] = 0.0
                        remaining_alt_on_hand[alt_mid] = 0.0
                        shortage_gap = round(max(0.0, primary_gap - alt_equiv), 1)
                        row_status = f"缺料(缺口 {shortage_gap:g}{unit})"
                else:
                    remaining_on_hand[mid] = 0.0
                    shortage_gap = primary_gap
                    row_status = f"缺料(缺口 {shortage_gap:g}{unit})"

            picking_rows.append(
                {
                    "mo_id": str(it["mo_id"]),
                    "line_code": lc_it,
                    "line_name": line_display,
                    "start_date": str(it.get("start_date") or ""),
                    "stage_name": str(b.get("stage_name") or ("前道配料" if unit in ("kg", "L") else "后道包装")),
                    "sku_id": sid,
                    "sku_name": str(it.get("sku_name") or ""),
                    "material_id": mid,
                    "material_name": str(b["material_name"]),
                    "required_qty": req_qty,
                    "unit": unit,
                    "on_hand": orig_oh,
                    "remaining_before": round(rem_before, 1),
                    "remaining_after": round(float(remaining_on_hand.get(mid, 0.0)), 1),
                    "shortage_gap": shortage_gap,
                    "status": row_status,
                }
            )
            agg = picking_agg.get(mid)
            if agg is None:
                picking_agg[mid] = {
                    "material_id": mid,
                    "material_name": str(b["material_name"]),
                    "total_required_qty": req_qty,
                    "unit": unit,
                    "on_hand": orig_oh,
                    "mo_count": 1,
                }
            else:
                agg["total_required_qty"] = round(agg["total_required_qty"] + req_qty, 1)
                agg["mo_count"] += 1

    # 3. 缺料加急催料 / 替代料确认单（闭环 BOM 缺口到采购催料与替代料确认执行）
    expedite_and_alternate_rows: list[dict[str, Any]] = []
    shortage_mos_by_mat: dict[str, list[str]] = defaultdict(list)
    for pr in picking_rows:
        if pr["status"] != "库存充足":
            shortage_mos_by_mat[pr["material_id"]].append(pr["mo_id"])
    for it_ab in abnormal_items:
        if "缺料" in it_ab.get("root_cause_type", ""):
            for b in bom_by_sku.get(it_ab["sku_id"], []):
                shortage_mos_by_mat[str(b["material_id"])].append(it_ab["mo_id"])

    for mid, agg in sorted(picking_agg.items()):
        minfo = mat_inv.get(mid) or {}
        oh = float(minfo.get("on_hand") or 0.0)
        it_qty = float(minfo.get("in_transit") or 0.0)
        tot_req = float(agg["total_required_qty"] or 0.0)
        gap_qty = round(max(0.0, tot_req - oh), 1)
        alt = alt_by_mat.get(mid)
        if gap_qty <= 0 and not shortage_mos_by_mat.get(mid) and not alt:
            continue
        mm = mat_master.get(mid) or {}
        impacted = sorted(set(shortage_mos_by_mat.get(mid) or []))
        expedite_and_alternate_rows.append(
            {
                "material_id": mid,
                "material_name": agg["material_name"],
                "supplier": str(mm.get("supplier") or "主供应商"),
                "required_qty": tot_req,
                "on_hand": round(oh, 1),
                "in_transit": round(it_qty, 1),
                "shortage_gap": gap_qty,
                "unit": agg["unit"],
                "current_eta": str(minfo.get("eta_date") or "待确认"),
                "impacted_mos": impacted,
                "has_alternate": alt is not None,
                "alt_material_id": str(alt["alt_material_id"]) if alt else "",
                "alt_material_name": str(alt["alt_material_name"]) if alt else "无替代料",
                "alt_enabled": bool(int(alt.get("is_enabled") or 0)) if alt else False,
                "recommended_action": (
                    f"已启用替代料 {alt['alt_material_name']}" if (alt and int(alt.get("is_enabled") or 0))
                    else f"可一键启用替代料 {alt['alt_material_name']} 或催采提前到货" if alt
                    else "加急催采提前到货 ETA"
                ),
            }
        )

    return {
        "factory": factory,
        "target_date": td,
        "line_code": lc_filter,
        "freeze_days": freeze_days,
        "available_dates": available_dates,
        "available_lines": [{"line_code": c, "line_name": n} for c, n in available_lines],
        "summary": {
            "total_orders": len(dispatch_rows),
            "total_daily_rows": len(daily_plan_rows),
            "total_qty": round(sum(r["plan_qty"] for r in dispatch_rows), 0),
            "total_hours": round(sum(r["plan_hours"] for r in dispatch_rows), 1),
            "total_materials": len(picking_agg),
            "abnormal_count": len(abnormal_items),
            "expedite_count": len(expedite_and_alternate_rows),
        },
        "abnormal_items": abnormal_items,
        "daily_plan_rows": daily_plan_rows,
        "dispatch_rows": dispatch_rows,
        "picking_rows": picking_rows,
        "expedite_and_alternate_rows": expedite_and_alternate_rows,
        "picking_summary": sorted(picking_agg.values(), key=lambda x: -x["total_required_qty"]),
    }


def export_dispatch_sheet_xlsx(
    conn: sqlite3.Connection,
    *,
    factory: str = "all",
    target_date: str = "all",
    line_code: str = "all",
) -> tuple[bytes, str]:
    """将车间生产计划指令单导出为带样式的多工作表真实 Excel (.xlsx) 文件。"""
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    sheet = get_dispatch_sheet(conn, factory=factory, target_date=target_date, line_code=line_code)
    wb = Workbook()
    header_fill = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF", size=10)
    zebra_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")

    def _populate(ws: Any, headers: list[str], rows: list[list[Any]]) -> None:
        ws.append(headers)
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=1, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")
        for r_idx, row in enumerate(rows, start=2):
            ws.append(row)
            if r_idx % 2 == 1:
                for col_idx in range(1, len(headers) + 1):
                    ws.cell(row=r_idx, column=col_idx).fill = zebra_fill
        ws.freeze_panes = "A2"
        for col in ws.columns:
            max_len = max(len(str(c.value or "")) for c in col)
            ws.column_dimensions[col[0].column_letter].width = min(38, max(11, int(max_len * 1.45) + 3))

    ws_daily = wb.active
    ws_daily.title = "按日生产计划指令单"
    _populate(
        ws_daily,
        ["计划日期", "日序", "车间", "产线", "当日班次", "班次上限(h)", "工单号", "SKU编码", "商品名称", "当日计划(箱)", "当日工时(h)", "节拍(箱/h)", "换线/CIP说明", "承诺交期", "区域状态", "异常根因"],
        [
            [
                r["plan_date"], r["day_label"], r["workshop_name"], r["line_name"], r["shift_label"], r["day_cap_hours"],
                r["mo_id"], r["sku_id"], r["sku_name"], r["daily_qty"], r["daily_hours"], r["net_rate"], r["setup_note"],
                r["due_date"], r["freeze_status_label"], r["root_cause_type"],
            ]
            for r in sheet["daily_plan_rows"]
        ],
    )

    ws_wo = wb.create_sheet("工单派工汇总")
    _populate(
        ws_wo,
        ["车间", "产线", "排产开工日", "承诺交期", "工单号", "SKU编码", "商品名称", "计划产量(箱)", "工时(h)", "冻结区", "校验状态"],
        [
            [
                r["workshop_name"], r["line_name"], r["start_date"], r["due_date"], r["mo_id"], r["sku_id"],
                r["sku_name"], r["plan_qty"], r["plan_hours"], "是" if r["is_frozen"] else "否",
                "绿灯" if r["check_status"] == "green" else ("黄灯特批" if r["check_status"] == "yellow_override" else "红灯预警"),
            ]
            for r in sheet["dispatch_rows"]
        ],
    )

    ws_pick = wb.create_sheet("仓库按工单工序领料单")
    _populate(
        ws_pick,
        ["排产日期", "产线", "工单号", "工序段", "SKU编码", "商品名称", "物料编码", "物料名称", "需领用量", "单位", "当前在库", "库存状态"],
        [
            [
                r["start_date"], r["line_name"], r["mo_id"], r.get("stage_name", "后道包装"), r["sku_id"], r["sku_name"],
                r["material_id"], r["material_name"], r["required_qty"], r["unit"], r["on_hand"], r["status"],
            ]
            for r in sheet["picking_rows"]
        ],
    )

    ws_exp = wb.create_sheet("缺料催料与替代料确认单")
    _populate(
        ws_exp,
        ["物料编码", "物料名称", "供应商", "总需用量", "在库", "在途", "缺口", "单位", "当前ETA", "受影响工单", "替代料方案", "处置建议"],
        [
            [
                r["material_id"], r["material_name"], r["supplier"], r["required_qty"], r["on_hand"], r["in_transit"],
                r["shortage_gap"], r["unit"], r["current_eta"], ", ".join(r["impacted_mos"]), r["alt_material_name"], r["recommended_action"],
            ]
            for r in (sheet.get("expedite_and_alternate_rows") or [])
        ],
    )

    buf = io.BytesIO()
    wb.save(buf)
    stamp = (sheet["available_dates"][0] if sheet["available_dates"] else "plan")
    filename = f"车间生产计划指令单-{line_code}-{target_date}-{stamp}.xlsx"
    return buf.getvalue(), filename
