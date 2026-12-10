"""C3: 计划失真体检官 — 全链路根因自动拆账（插单 vs 节拍漂移 vs 物料缺料 vs 预测偏差）+ 一键修复。"""

from __future__ import annotations

import sqlite3
from typing import Any

from backend.app.db.cache import cached_read
from backend.app.db.connection import now_iso
from backend.app.services import execution, forecasting, sop


def audit_plan_distortion(conn: sqlite3.Connection, *, factory: str = "all") -> dict[str, Any]:
    """用真实中台数据算清上周期计划达成率下滑与延期的 4 大根因占比，并为每条根因挂载一键修复动作。"""
    return cached_read(
        conn,
        "root_cause_audit",
        (factory or "all",),
        lambda: _compute_plan_distortion(conn, factory=factory),
    )


def _compute_plan_distortion(conn: sqlite3.Connection, *, factory: str = "all") -> dict[str, Any]:
    exec_ov = execution.get_execution_overview(conn, factory=factory)
    cals = execution.compute_mes_rate_calibrations(conn, factory=factory)
    mat_ov = sop.get_materials_and_kitting(conn, factory=factory)
    fva = forecasting.compute_fva_attribution(conn, factory=factory)

    # 1. 产线节拍漂移与设备工艺损失
    drifted = [c for c in cals if c["needs_calibration"]]
    equip_hours = sum(
        float(c["lost_hours"] or 0.0)
        for c in (exec_ov.get("causes") or [])
        if str(c.get("category")) in ("设备", "工艺")
    )
    score_mes = max(2.0, equip_hours + len(drifted) * 4.5)

    # 2. 物料缺料/晚到损失
    mat_hours = sum(
        float(c["lost_hours"] or 0.0)
        for c in (exec_ov.get("causes") or [])
        if str(c.get("category")) == "物料"
    )
    short_wos = [w for w in (mat_ov.get("work_order_kitting") or []) if w["kitting_status"] != "齐套"]
    score_mat = max(1.5, mat_hours + len(short_wos) * 3.0)

    # 3. 急单插单与冻结期扰动
    urg_cnt = int(conn.execute("SELECT COUNT(*) c FROM urgent_orders").fetchone()["c"])
    other_hours = sum(
        float(c["lost_hours"] or 0.0)
        for c in (exec_ov.get("causes") or [])
        if str(c.get("category")) not in ("设备", "工艺", "物料")
    )
    score_urg = max(1.0, urg_cnt * 3.5 + other_hours * 0.5)

    # 4. 预测偏差与断货低估
    fva_sum = fva.get("summary") or {}
    wape_val = float(fva_sum.get("with_events_wape") or fva_sum.get("adjusted_wape") or 12.0)
    score_fc = max(1.0, max(0.0, wape_val - 6.0) * 0.6)

    total = max(1e-6, score_mes + score_mat + score_urg + score_fc)
    worst_cal = max(drifted, key=lambda x: abs(x["drift_pct"]), default=None)

    buckets: list[dict[str, Any]] = [
        {
            "bucket_id": "CAUSE-MES-RATE",
            "name": "产线实测节拍漂移与设备工艺损耗",
            "owner_dept": "生产部 / 设备科",
            "share_pct": round(score_mes / total * 100.0, 1),
            "evidence": (
                f"设备/工艺损失 {equip_hours:.1f}h，检测到 {len(drifted)} 条产线实测节拍偏离主数据"
                + (f"（最严重：{worst_cal['line_code']} 偏离 {worst_cal['drift_pct']:+.1f}%）" if worst_cal else "")
            ),
            "fix_label": f"一键校准 {worst_cal['line_code']} 节拍至 {worst_cal['suggested_net_rate']} 件/h" if worst_cal else "查看车间报工归因",
            "fix_action": (
                {
                    "method": "POST",
                    "endpoint": "/execution/calibrate-rate",
                    "payload": {"line_code": worst_cal["line_code"], "new_net_rate": worst_cal["suggested_net_rate"], "actor": "体检官一键修复"},
                }
                if worst_cal
                else None
            ),
            "target_route": "/execution",
        },
        {
            "bucket_id": "CAUSE-MATERIAL",
            "name": "物料缺料与供应商晚到卡线",
            "owner_dept": "采购部 / 物控",
            "share_pct": round(score_mat / total * 100.0, 1),
            "evidence": f"物料异常损失 {mat_hours:.1f}h，当前存在 {len(short_wos)} 张缺料/部分齐套工单影响排产。",
            "fix_label": "一键导出紧急采购催料单",
            "fix_action": {"method": "GET", "endpoint": "/ops/exports/procurement", "download": True},
            "target_route": "/sop",
        },
        {
            "bucket_id": "CAUSE-URGENT",
            "name": "销售临时急单插单与冻结期扰动",
            "owner_dept": "销售部 / PMC",
            "share_pct": round(score_urg / total * 100.0, 1),
            "evidence": f"累计记录 {urg_cnt} 次急单插单扰动，挤占原产线节拍并增加额外换线工时。",
            "fix_label": "前往 APS 开启冻结锁与跨线分流",
            "fix_action": {
                "method": "POST",
                "endpoint": "/aps/orchestration/run",
                "payload": {"playbook_id": "PB-SPRINT", "user_intent": "严守冻结期并开启跨线分流缓解插单冲击", "factory": factory},
            },
            "target_route": "/aps",
        },
        {
            "bucket_id": "CAUSE-FORECAST",
            "name": "需求预测误差与断货压低基线",
            "owner_dept": "计划部",
            "share_pct": round(score_fc / total * 100.0, 1),
            "evidence": f"当前调整后 WAPE 为 {wape_val:.1f}%，存在部分 SKU 历史断货未还原或大促弹性偏差。",
            "fix_label": "一键发起 AI 断货还原+弹性预测重算",
            "fix_action": {
                "method": "POST",
                "endpoint": "/demand/orchestration/run",
                "payload": {"playbook_id": "DPB-PEAK-PROMO", "user_intent": "开启断货需求还原与价格促销弹性修正", "factory": factory},
            },
            "target_route": "/demand",
        },
    ]
    buckets.sort(key=lambda x: x["share_pct"], reverse=True)
    # 保证百分比之和精确为 100.0%
    diff = round(100.0 - sum(b["share_pct"] for b in buckets), 1)
    if buckets:
        buckets[0]["share_pct"] = round(buckets[0]["share_pct"] + diff, 1)

    top = buckets[0]
    ach_pct = float(exec_ov["kpis"].get("plan_achieve_pct") or 0.0)
    return {
        "audited_at": now_iso(),
        "factory": factory,
        "achievement_rate": ach_pct,
        "headline": f"当前计划达成率 {ach_pct}%，头号失真根因是「{top['name']}」（占 {top['share_pct']}%，归属 {top['owner_dept']}）。",
        "buckets": buckets,
        "chart_spec": {
            "type": "bar",
            "title": "全链路计划失真根因拆账占比（%）",
            "xKey": "cause",
            "unit": "%",
            "series": [{"key": "share_pct", "name": "根因占比(%)", "color": "#2563eb"}],
            "data": [{"cause": b["name"][:8], "share_pct": b["share_pct"]} for b in buckets],
        },
        "whitebox_evidence": [
            f"{b['name']}：{b['share_pct']}%（{b['evidence']}）" for b in buckets
        ],
    }
