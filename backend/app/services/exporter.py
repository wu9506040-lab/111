"""多域 Excel 报表导出服务（预测结果 / 月度产销平衡 / APS 排产方案 / 执行偏差报表）。"""

from __future__ import annotations

import logging
import re
import time
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from backend.app.config import BRAND_NAME, get_settings
from backend.app.services import aps, execution, forecasting, sop
import logging
_LOG = logging.getLogger(__name__)


def _safe_excel_cell(val: Any) -> Any:
    """中和 Excel/CSV 公式注入（#084）：对以 =/+/-/@/\t/\r 开头的字符串前置单引号。"""
    if isinstance(val, str) and val and val[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + val
    return val


def _safe_append(ws: Any, row: list[Any]) -> None:
    ws.append([_safe_excel_cell(v) for v in row])


def _natural_line_key(val: Any) -> tuple[int, str]:
    s = str(val or "").strip()
    return (int(re.sub(r"\D", "", s) or 9999), s)


def _get_base_unit(conn: sqlite3.Connection) -> str:
    try:
        from backend.app.core.industry_packs import get_platform_capabilities

        uom = (get_platform_capabilities(conn).get("uom") or {}).get("base_uom")
        if uom and str(uom).strip():
            return str(uom).strip()
    except Exception as _exc:
        _LOG.debug("ignored non-fatal error in services/exporter.py:30: %s", _exc)
    return "箱"


def _resolve_focus_month_label(
    conn: sqlite3.Connection,
    ov: dict[str, Any],
    mat: dict[str, Any],
) -> str:
    """从物料齐套/预测月份动态推导峰值月标签（YYYY-MM），彻底替代硬编码 '1月需求'。"""
    for m in mat.get("materials") or []:
        fm = str(m.get("focus_month") or "").strip()
        if fm:
            return fm
    fm = str(ov.get("focus_month") or "").strip()
    if fm:
        return fm
    mb = ov.get("monthly_balance") or []
    if mb:
        peak = max(mb, key=lambda x: float(x.get("demand_qty") or 0.0))
        pm = str(peak.get("month") or "").strip()
        if pm:
            return pm
    try:
        row = conn.execute(
            """
            SELECT month_key FROM forecast_baseline
            WHERE version = (SELECT MAX(version) FROM forecast_baseline)
            GROUP BY month_key
            ORDER BY SUM(baseline_qty) DESC
            LIMIT 1
            """
        ).fetchone()
        if row and row[0]:
            return str(row[0]).strip()
    except Exception as _exc:
        _LOG.debug("ignored non-fatal error in services/exporter.py:66: %s", _exc)
    return "峰值月"


def _style_header(ws, headers: list[str], title: str) -> None:
    _safe_append(ws, [title])
    ws["A1"].font = Font(bold=True, size=12, color="0F172A")
    _safe_append(ws, [])
    _safe_append(ws, headers)
    fill = PatternFill("solid", fgColor="1E3A8A")
    font = Font(bold=True, color="FFFFFF")
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=3, column=col_idx)
        cell.fill = fill
        cell.font = font
        cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.freeze_panes = "A4"


def export_report(
    conn: sqlite3.Connection,
    report_type: str,
    *,
    version: str | None = None,
    factory: str | None = None,
) -> tuple[Path, str]:
    """生成真实 Excel 报表落盘到 var/exports/，返回 (文件路径, 下载文件名)。"""
    settings = get_settings()
    settings.exports_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    unit = _get_base_unit(conn)
    wb = Workbook()
    ws = wb.active

    if report_type == "forecast":
        rows = forecasting.get_three_layer_weekly_rows(conn, version=version, factory=factory)
        rows = sorted(
            rows,
            key=lambda r: (
                str(r.get("week_start") or ""),
                _natural_line_key(r.get("main_line")),
                str(r.get("sku_id") or ""),
            ),
        )
        ver = rows[0]["version"] if rows else (version or "v1.0")
        ws.title = "需求预测明细"
        _style_header(
            ws,
            ["周起始", "周结束", "月份", "SKU", "商品名称", "品类", "工厂", "主产线",
             f"统计基线({unit})", f"因子贡献({unit})", f"已采纳事件({unit})", f"当前预测({unit})",
             "调整幅度%", "阈值判定", f"置信下限({unit})", f"置信上限({unit})", "优选模型"],
            f"{BRAND_NAME} · 需求预测导出（版本 {ver} · 单位：{unit} · 三层结构：基线+因子+已采纳事件 · 生成时间 {stamp}）",
        )
        for r in rows:
            _safe_append(ws, [
                r["week_start"], r["week_end"], r["month_key"], r["sku_id"], r["sku_name"],
                r["category"], r["factory_code"], r["main_line"], r["baseline_qty"],
                r["factor_qty"], r["event_qty"], r["current_qty"], round(r["adj_ratio"] * 100, 1),
                r["threshold_flag"], r["ci_lower"], r["ci_upper"], r["selected_model"],
            ])
        fname = f"需求预测_{ver}_{stamp}.xlsx"

    elif report_type == "sop":
        ov = sop.get_sop_overview(conn, version=version, factory=factory)
        mat = sop.get_materials_and_kitting(conn, version=version, factory=factory)
        focus_month = _resolve_focus_month_label(conn, ov, mat)
        ws.title = "月度供需平衡"
        _style_header(
            ws,
            ["月份", f"需求合计({unit})", f"有效产能合计({unit})", f"供需缺口({unit})", "缺口率%", "状态", "建议措施"],
            f"{BRAND_NAME} · S&OP 月度产销平衡报表（当前方案：{ov['selected_scene']} · 单位：{unit} · {stamp}）",
        )
        for r in ov["monthly_balance"]:
            _safe_append(ws, [r["month"], r["demand_qty"], r["capacity_qty"], r["gap_qty"], r["gap_rate_pct"], r["status"], r["note"]])

        ws2 = wb.create_sheet("品类缺口与RCCP")
        _style_header(
            ws2,
            ["月份", "品类", "产线", f"需求({unit})", f"有效产能({unit})", f"缺口({unit})", "负荷率%", "状态", "建议"],
            f"分品类供需缺口（单位：{unit}）",
        )
        cat_gaps = sorted(
            ov["category_gaps"],
            key=lambda r: (str(r.get("month") or ""), _natural_line_key(r.get("line_code")), str(r.get("category") or "")),
        )
        for r in cat_gaps:
            ws2.append([r["month"], r["category"], r["line_code"], r["demand_qty"], r["capacity_qty"], r["gap_qty"], r["load_pct"], r["status"], r["advice"]])

        ws3 = wb.create_sheet("物料齐套与库存")
        _style_header(
            ws3,
            ["物料编码", "物料名称", "单位", "现有库存", "在途", "到货日", "计划周需求", "计划周净缺口",
             f"{focus_month} 需求", f"{focus_month} 缺口", "状态"],
            f"BOM 展开物料与齐套（峰值月：{focus_month}）",
        )
        for m in mat["materials"]:
            ws3.append([m["material_id"], m["material_name"], m["unit"], m["on_hand"], m["in_transit"], m["eta_date"], m["plan_week_demand"], m["plan_week_gap"], m["jan_demand"], m["jan_gap"], m["status"]])
        fname = f"产销平衡S&OP_{stamp}.xlsx"

    elif report_type == "aps":
        ov = aps.get_aps_overview(conn, factory=factory)
        active = ov["active_plan"]
        ws.title = "APS排产明细"
        _style_header(
            ws,
            ["方案", "工单号", "SKU", "商品名称", "产线", "工厂", f"计划数量({unit})", "计划工时(h)",
             "换线工时(h)", "开工日", "完工日", "交期", "是否冻结", "齐套状态", "准时", "排产状态"],
            f"{BRAND_NAME} · APS 排产方案导出（{ov['selected_plan_id']} · 准时率 {active['otd_pct']}% · 负荷 {active['load_pct']}% · {stamp}）",
        )
        aps_items = sorted(
            active["items"],
            key=lambda x: (
                _natural_line_key(x.get("line_code")),
                str(x.get("start_date") or "9999-12-31"),
                str(x.get("mo_id") or ""),
            ),
        )
        for item in aps_items:
            _safe_append(ws, [
                item["plan_id"], item["mo_id"], item["sku_id"], item["sku_name"],
                item["line_name"], item["factory_code"], item["plan_qty"], item["plan_hours"],
                item["setup_hours"], item["start_date"], item["end_date"], item["due_date"],
                "是" if item["is_frozen"] else "否", item["kitting_status"],
                "是" if item["on_time"] else "否", item["status"],
            ])
        fname = f"APS排产方案_{ov['selected_plan_id']}_{stamp}.xlsx"

    elif report_type == "execution":
        ov = execution.get_execution_overview(conn, factory=factory)
        ws.title = "工单报工与偏差"
        _style_header(
            ws,
            ["工单号", "SKU", "商品名称", "产线", "计划工时", "实际工时", "偏差工时",
             f"计划数量({unit})", f"实际数量({unit})", "达成率%", "偏差原因", "准时判定"],
            f"{BRAND_NAME} · 执行闭环报工报表（计划达成率 {ov['kpis']['plan_achieve_pct']}% · 损失工时 {ov['kpis']['lost_hours_total']}h · {stamp}）",
        )
        reports = sorted(
            ov["reports"],
            key=lambda r: (_natural_line_key(r.get("line_code") or r.get("line_name")), str(r.get("mo_id") or "")),
        )
        for r in reports:
            _safe_append(ws, [
                r["mo_id"], r["sku_id"], r["sku_name"], r["line_name"], r["plan_hours"],
                r["actual_hours"], r["dev_hours"], r["plan_qty"], r["actual_qty"],
                round(float(r["achieve_rate"]) * 100, 1), r["dev_cause"], r["on_time_label"],
            ])
        fname = f"执行偏差报表_{stamp}.xlsx"
    elif report_type == "dispatch":
        ov = aps.get_aps_overview(conn, factory=factory)
        active = ov["active_plan"]
        ws.title = "车间日派工单"
        _style_header(
            ws,
            ["产线", "工厂", "计划开工日", "计划完工日", "工单号", "SKU", "商品名称",
             f"计划产量({unit})", "净工时(h)", "换线/清洗(h)", "换线类型", "是否冻结", "交付交期", "班长签字确认"],
            f"{BRAND_NAME} · 车间派工单（来源：{ov['selected_plan_id']} · 准时率 {active['otd_pct']}% · {stamp}）",
        )
        sched_items = [it for it in active["items"] if it["status"] == "已排产"]
        sched_items.sort(key=lambda x: (_natural_line_key(x["line_code"]), x["start_date"], x["mo_id"]))
        for it in sched_items:
            lc = str(it["line_code"] or "")
            ln = str(it["line_name"] or lc)
            line_disp = ln if (lc and ln.startswith(lc)) else f"{lc} {ln}".strip()
            _safe_append(ws, [
                line_disp, it["factory_code"], it["start_date"], it["end_date"],
                it["mo_id"], it["sku_id"], it["sku_name"], it["plan_qty"], it["plan_hours"],
                it["setup_hours"], it.get("setup_type") or "无需换线", "冻结锁定" if it["is_frozen"] else "正常",
                it["due_date"], "",
            ])
        fname = f"车间派工单_{stamp}.xlsx"

    elif report_type == "picking":
        ov = aps.get_aps_overview(conn, factory=factory)
        active = ov["active_plan"]
        bom_graph = sop._load_bom_graph(conn)
        ws.title = "仓库领料单"
        _style_header(
            ws,
            ["计划开工日", "产线", "工单号", "成品SKU", "成品名称", f"计划产量({unit})",
             "领用物料编码", "物料名称", "应领数量", "单位", "齐套状态", "仓管发料签字"],
            f"{BRAND_NAME} · 仓库按工单领料清单（来源：{ov['selected_plan_id']} · {stamp}）",
        )
        sched_items = [it for it in active["items"] if it["status"] == "已排产"]
        sched_items.sort(key=lambda x: (x["start_date"], _natural_line_key(x["line_code"]), x["mo_id"]))
        for it in sched_items:
            leaves = sop._explode_bom_recursive(bom_graph, it["sku_id"], float(it["plan_qty"]))
            if not leaves:
                _safe_append(ws, [
                    it["start_date"], it["line_code"], it["mo_id"], it["sku_id"], it["sku_name"],
                    it["plan_qty"], "—", "无BOM配置", 0, "", it["kitting_status"], "",
                ])
            for lf in leaves:
                _safe_append(ws, [
                    it["start_date"], it["line_code"], it["mo_id"], it["sku_id"], it["sku_name"],
                    it["plan_qty"], lf["material_id"], lf["material_name"], round(lf["req_qty"], 2),
                    lf["unit"], it["kitting_status"], "",
                ])
        fname = f"仓库领料单_{stamp}.xlsx"

    elif report_type == "procurement":
        pr = sop.generate_procurement_requisitions(conn, version=version, factory=factory)
        ws.title = "采购紧急请购单"
        _style_header(
            ws,
            ["请购单号", "紧急程度", "物料编码", "物料名称", "类别", "供应商", "采购周期(天)",
             "现有库存", "在途数量", "计划周需求", "净缺口", "起订量(MOQ)", "建议采购量", "单位",
             "最晚下单日", "需到货日", "采购建议"],
            f"{BRAND_NAME} · 采购请购与催料清单（紧急 {pr['urgent_count']} 项 · {stamp}）",
        )
        for r in pr["items"]:
            _safe_append(ws, [
                r["req_id"], r["urgency"], r["material_id"], r["material_name"], r["material_type"],
                r["supplier"], r["lead_time_days"], r["on_hand"], r["in_transit"], r["plan_week_demand"],
                r["net_shortage"], r["moq"], r["suggested_order_qty"], r["unit"],
                r["latest_order_date"], r["need_by_date"], r["advice"],
            ])
        fname = f"采购请购单_{stamp}.xlsx"

    else:
        raise ValueError(f"不支持的导出报表类型：{report_type}（仅支持 forecast / sop / aps / execution / dispatch / picking / procurement）")

    safe_fname = re.sub(r'[\\/:*?"<>|]', "_", str(fname or "export.xlsx")).lstrip(".") or "export.xlsx"
    exports_root = settings.exports_dir.resolve()
    out_path = (exports_root / safe_fname).resolve()
    out_path.relative_to(exports_root)
    wb.save(out_path)
    # #108 清理过期导出文件（保留最近 50 份或 24h 内文件），防止磁盘膨胀
    try:
        files = sorted(exports_root.glob("*.xlsx"), key=lambda f: f.stat().st_mtime, reverse=True)
        cutoff = time.time() - 86400
        for old_f in files[50:]:
            if old_f != out_path and old_f.stat().st_mtime < cutoff:
                old_f.unlink(missing_ok=True)
    except OSError as exc:
        _LOG.debug("prune old exports skipped: %s", exc)
    return out_path, safe_fname
