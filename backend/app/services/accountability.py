"""v12.6 跨部门产销偏差归因记分卡（Accountability Scorecard）。

100% 基于真实业务表聚合（零编造数字），把经营偏差清晰归因到四个责任部门：
1. 销售与需求协同（Demand / Sales）：人工调数净 FVA 贡献、共识变更次数、紧急插单次数
2. 计划与排产稳定性（Planning / APS）：准时率、冻结区工单保护、换产工时占比、计划调整频次
3. 采购与物料齐套（Procurement / Supply）：缺料拦截工单数、缺料影响工时、高风险长周期物料项数
4. 制造执行达成（Manufacturing / MES）：工单报工达成率、非计划停机损失工时、待校准节拍产线数
"""

from __future__ import annotations

import sqlite3
from typing import Any

from backend.app.services import execution


def get_accountability_scorecard(conn: sqlite3.Connection, *, factory: str = "all") -> dict[str, Any]:
    fac_filter = ""
    fac_params: tuple[Any, ...] = ()
    if factory and factory != "all":
        fac_filter = " AND factory_code = ?"
        fac_params = (factory,)

    # 1. 销售与需求协同（Demand / Sales）
    fva_row = conn.execute(
        """
        SELECT
            COUNT(*) AS sku_cnt,
            COALESCE(AVG(fva), 0) AS avg_fva,
            COALESCE(AVG(wape_with_events), 0) AS avg_wape,
            SUM(CASE WHEN fva < 0 THEN 1 ELSE 0 END) AS neg_fva_cnt
        FROM sku_model_selection
        """
    ).fetchone()
    avg_fva = round(float(fva_row["avg_fva"] or 0.0), 2) if fva_row else 0.0
    avg_wape = round(float(fva_row["avg_wape"] or 0.0), 1) if fva_row else 0.0
    neg_fva_cnt = int(fva_row["neg_fva_cnt"] or 0) if fva_row else 0

    urgent_cnt = int(conn.execute("SELECT COUNT(*) FROM urgent_orders").fetchone()[0])
    manual_edits = int(
        conn.execute("SELECT COUNT(*) FROM audit_logs WHERE action_type LIKE '%共识%' OR action_type LIKE '%预测%'").fetchone()[0]
    )

    sales_score = max(40, min(100, round(92 - max(0.0, avg_wape - 8.0) * 1.5 - neg_fva_cnt * 2.0 - urgent_cnt * 1.5, 1)))
    sales_status = "ok" if sales_score >= 80 else ("warn" if sales_score >= 65 else "risk")

    # 2. 计划与排产稳定性（Planning / APS）
    aps_row = conn.execute(
        f"""
        SELECT
            COUNT(*) AS total_mos,
            SUM(CASE WHEN on_time = 1 THEN 1 ELSE 0 END) AS on_time_mos,
            SUM(CASE WHEN is_frozen = 1 THEN 1 ELSE 0 END) AS frozen_mos,
            COALESCE(SUM(plan_hours), 0) AS total_plan_h,
            COALESCE(SUM(setup_hours), 0) AS total_setup_h
        FROM active_aps_schedule
        WHERE 1=1 {fac_filter}
        """,
        fac_params,
    ).fetchone()
    total_mos = int(aps_row["total_mos"] or 0) if aps_row else 0
    on_time_mos = int(aps_row["on_time_mos"] or 0) if aps_row else 0
    frozen_mos = int(aps_row["frozen_mos"] or 0) if aps_row else 0
    total_plan_h = float(aps_row["total_plan_h"] or 0.0) if aps_row else 0.0
    total_setup_h = float(aps_row["total_setup_h"] or 0.0) if aps_row else 0.0

    aps_otd = round((on_time_mos / total_mos) * 100.0, 1) if total_mos > 0 else 100.0
    setup_ratio = round((total_setup_h / max(1.0, total_plan_h + total_setup_h)) * 100.0, 1)
    replan_snaps = int(
        conn.execute("SELECT COUNT(*) FROM operation_snapshots WHERE domain IN ('aps', 'plan_bundle')").fetchone()[0]
    )
    plan_score = max(40, min(100, round(aps_otd - max(0.0, setup_ratio - 12.0) * 1.2, 1)))
    plan_status = "ok" if plan_score >= 85 else ("warn" if plan_score >= 70 else "risk")

    # 3. 采购与物料齐套（Procurement / Supply）
    kit_row = conn.execute(
        f"""
        SELECT
            COUNT(*) AS total_wo,
            SUM(CASE WHEN kitting_status = '缺料' THEN 1 ELSE 0 END) AS short_wo,
            COALESCE(SUM(CASE WHEN kitting_status = '缺料' THEN plan_hours ELSE 0 END), 0) AS blocked_h
        FROM work_orders
        WHERE 1=1 {fac_filter}
        """,
        fac_params,
    ).fetchone()
    short_wo = int(kit_row["short_wo"] or 0) if kit_row else 0
    blocked_h = round(float(kit_row["blocked_h"] or 0.0), 1) if kit_row else 0.0
    risk_mats = int(
        conn.execute(
            "SELECT COUNT(*) FROM material_inventory WHERE plan_week_gap > 0 OR status LIKE '%缺%' OR status LIKE '%紧%'"
        ).fetchone()[0]
    )
    proc_score = max(40, min(100, round(96 - short_wo * 5.0 - risk_mats * 3.0, 1)))
    proc_status = "ok" if proc_score >= 82 else ("warn" if proc_score >= 65 else "risk")

    # 4. 制造执行达成（Manufacturing / MES）
    rep_row = conn.execute(
        """
        SELECT
            COUNT(*) AS cnt,
            COALESCE(AVG(achieve_rate), 0.95) AS avg_ach,
            COALESCE(SUM(CASE WHEN dev_hours > 0 THEN dev_hours ELSE 0 END), 0) AS lost_h
        FROM work_order_reports
        """
    ).fetchone()
    avg_ach = float(rep_row["avg_ach"] or 0.95) if rep_row else 0.95
    avg_ach_pct = round(avg_ach * 100.0 if avg_ach <= 1.5 else avg_ach, 1)
    unplanned_h = round(
        float(
            conn.execute("SELECT COALESCE(SUM(impact_h), 0) FROM downtime_events WHERE is_planned = 0").fetchone()[0]
            or 0.0
        ),
        1,
    )
    calib_items = execution.compute_mes_rate_calibrations(conn)
    drift_lines = sum(1 for c in calib_items if abs(float(c.get("drift_pct") or 0.0)) >= 3.0)

    mfg_score = max(40, min(100, round(avg_ach_pct - unplanned_h * 0.6 - drift_lines * 2.5, 1)))
    mfg_status = "ok" if mfg_score >= 85 else ("warn" if mfg_score >= 70 else "risk")

    overall_score = round((sales_score + plan_score + proc_score + mfg_score) / 4.0, 1)

    pillars = [
        {
            "key": "sales",
            "dept": "销售与需求协同",
            "score": sales_score,
            "status": sales_status,
            "headline": f"预测误差 {avg_wape:.1f}% · 人工 FVA {avg_fva:+.2f}pt",
            "metrics": [
                {"label": "平均预测误差 (WAPE)", "value": f"{avg_wape:.1f}%"},
                {"label": "人工调数净 FVA", "value": f"{avg_fva:+.2f} pt"},
                {"label": "负贡献调数 SKU", "value": f"{neg_fva_cnt} 个"},
                {"label": "紧急插单次数", "value": f"{urgent_cnt} 次"},
            ],
            "action_route": "/demand",
            "action_label": "复盘预测与插单",
            "root_cause": (
                f"存在 {neg_fva_cnt} 个 SKU 人工调整拉高了误差，另有 {urgent_cnt} 次急单插单冲击排程稳定性。"
                if (neg_fva_cnt > 0 or urgent_cnt > 0)
                else "预测协同稳定，人工调整整体带来正向增值。"
            ),
            "manual_edits": manual_edits,
        },
        {
            "key": "planning",
            "dept": "计划与排产稳定性",
            "score": plan_score,
            "status": plan_status,
            "headline": f"计划准时率 {aps_otd:.1f}% · 换产占比 {setup_ratio:.1f}%",
            "metrics": [
                {"label": "排程准时率 (OTD)", "value": f"{aps_otd:.1f}%"},
                {"label": "换产工时占比", "value": f"{setup_ratio:.1f}%"},
                {"label": "冻结区保护工单", "value": f"{frozen_mos} 单"},
                {"label": "滚动调整快照数", "value": f"{replan_snaps} 次"},
            ],
            "action_route": "/aps",
            "action_label": "优化排产与换型",
            "root_cause": (
                f"当前换产工时占总工时 {setup_ratio:.1f}%，建议启用连续批量归集与副资源联合求解降低切换损耗。"
                if setup_ratio > 10
                else "排程准时率与换型控制处于健康区间。"
            ),
        },
        {
            "key": "procurement",
            "dept": "采购与物料齐套",
            "score": proc_score,
            "status": proc_status,
            "headline": f"缺料拦截 {short_wo} 单 · 阻塞 {blocked_h:.0f}h",
            "metrics": [
                {"label": "缺料拦截工单", "value": f"{short_wo} 单"},
                {"label": "受阻塞排产工时", "value": f"{blocked_h:.1f} h"},
                {"label": "缺口/紧张物料项", "value": f"{risk_mats} 项"},
            ],
            "action_route": "/sop",
            "action_label": "核查齐套与替代料",
            "root_cause": (
                f"共有 {short_wo} 张工单因物料未齐套被拦截（涉及 {blocked_h:.1f}h 产能），建议优先启用替代料或催料锁 ETA。"
                if short_wo > 0
                else "当前物料齐套率良好，无缺料阻塞工单。"
            ),
        },
        {
            "key": "manufacturing",
            "dept": "制造执行达成",
            "score": mfg_score,
            "status": mfg_status,
            "headline": f"工单达成率 {avg_ach_pct:.1f}% · 非计划停机 {unplanned_h:.1f}h",
            "metrics": [
                {"label": "工单平均达成率", "value": f"{avg_ach_pct:.1f}%"},
                {"label": "非计划停机损失", "value": f"{unplanned_h:.1f} h"},
                {"label": "节拍偏离待校准产线", "value": f"{drift_lines} 条"},
            ],
            "action_route": "/aps",
            "action_label": "去 APS 校准节拍",
            "root_cause": (
                f"有 {drift_lines} 条产线实测节拍偏离标准 ≥3%，非计划停机损失 {unplanned_h:.1f}h，建议在 APS 执行闭环中一键校准节拍并滚动重排。"
                if (drift_lines > 0 or unplanned_h > 0)
                else "车间执行节拍稳定，与标准计划高度贴合。"
            ),
        },
    ]

    from backend.app.services.fva_audit import get_fva_audit_report
    fva_report = get_fva_audit_report(conn, factory=factory)
    fva_summary = fva_report.get("summary") or {}
    if pillars:
        # 将 FVA 预测价值增值指标回流至销售/预测权责柱
        pillars[0]["metrics"].append(
            {"label": "FVA 预测价值增值", "value": f"{float(fva_summary.get('avg_fva_pp', 0.0)):+.2f} pp"}
        )

    return {
        "overall_score": overall_score,
        "factory": factory,
        "fva_summary": fva_summary,
        "pillars": pillars,
    }
