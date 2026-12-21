"""v13.0 企业级 APS 硬约束与执行闭环引擎（P0 + P1 全量实现）。

涵盖 6 大核心工业模块：
1. P0-1: T0–T3 故障时间确认状态机 + 单机历史 MTTR/MWT 档案 + 备件库存联动
2. P0-2: WIP 在制报工实绩 + 故障自动拆单续做（In-Process Split）
3. P0-3: 重排稳定性指标（Schedule Stability %）+ 4 小时防抖锁（Stability Lock）
4. P1-1: 次要资源有限约束（模具 Mold & 技能工池 Operator Skill Pool）
5. P1-2: 多级 BOM 半成品先序硬约束（Precedence Pegging + Min/Max 工艺间隔）
6. P1-3: 冷库/暂存容积硬上限（Finite Storage Buffer）占用与溢出审计
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta
from typing import Any


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _safe_add_col(conn: Any, table: str, col: str, col_def: str) -> None:
    try:
        cols = [str(r["name"]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
        if col not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_def}")
    except Exception:
        pass


def ensure_v13_tables(conn: Any) -> None:
    """幂等建表与基础主数据/历史档案初始化（兼容 SQLite / PostgreSQL）。"""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS equipment_mttr_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            line_code TEXT NOT NULL,
            fault_category TEXT NOT NULL,
            fault_code TEXT NOT NULL DEFAULT '',
            fault_desc TEXT NOT NULL DEFAULT '',
            mwt_hours REAL NOT NULL DEFAULT 0.5,
            repair_hours REAL NOT NULL DEFAULT 2.5,
            total_downtime_hours REAL NOT NULL DEFAULT 3.0,
            spare_part_used TEXT NOT NULL DEFAULT '',
            spare_in_stock INTEGER NOT NULL DEFAULT 1,
            occurred_at TEXT NOT NULL DEFAULT '',
            resolved_at TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL DEFAULT '维修班组'
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS equipment_spare_parts (
            part_id TEXT PRIMARY KEY,
            part_name TEXT NOT NULL,
            line_code TEXT NOT NULL,
            fault_category TEXT NOT NULL,
            on_hand_qty INTEGER NOT NULL DEFAULT 2,
            lead_time_hours REAL NOT NULL DEFAULT 16.0
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS secondary_resources (
            res_id TEXT PRIMARY KEY,
            res_name TEXT NOT NULL,
            res_type TEXT NOT NULL,
            total_units INTEGER NOT NULL DEFAULT 1,
            factory_code TEXT NOT NULL DEFAULT 'DG',
            line_codes_json TEXT NOT NULL DEFAULT '[]',
            notes TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sku_secondary_requirements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sku_id TEXT NOT NULL,
            res_id TEXT NOT NULL,
            units_required INTEGER NOT NULL DEFAULT 1,
            phase TEXT NOT NULL DEFAULT 'all',
            UNIQUE(sku_id, res_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS bom_stage_precedence (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fg_sku_id TEXT NOT NULL,
            semi_sku_id TEXT NOT NULL,
            min_lag_hours REAL NOT NULL DEFAULT 2.0,
            max_lag_hours REAL NOT NULL DEFAULT 24.0,
            stage_note TEXT NOT NULL DEFAULT '',
            UNIQUE(fg_sku_id, semi_sku_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS storage_buffers (
            buffer_id TEXT PRIMARY KEY,
            buffer_name TEXT NOT NULL,
            factory_code TEXT NOT NULL DEFAULT 'DG',
            categories_json TEXT NOT NULL DEFAULT '[]',
            max_capacity_cases REAL NOT NULL DEFAULT 10000.0,
            current_used_cases REAL NOT NULL DEFAULT 4200.0,
            max_hold_hours REAL NOT NULL DEFAULT 72.0
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS aps_stability_locks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            factory_code TEXT NOT NULL DEFAULT 'all',
            line_code TEXT NOT NULL DEFAULT 'all',
            locked_until TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL DEFAULT '计划员',
            created_at TEXT NOT NULL
        )
        """
    )

    # 扩展 downtime_events 与 work_orders 字段
    _safe_add_col(conn, "downtime_events", "confirm_stage", "TEXT DEFAULT 'T0_REPORTED'")
    _safe_add_col(conn, "downtime_events", "fault_category", "TEXT DEFAULT '综合故障'")
    _safe_add_col(conn, "downtime_events", "spare_in_stock", "INTEGER DEFAULT 1")
    _safe_add_col(conn, "downtime_events", "estimated_mttr_p50", "REAL DEFAULT 0.0")
    _safe_add_col(conn, "downtime_events", "estimated_mttr_p80", "REAL DEFAULT 0.0")
    _safe_add_col(conn, "downtime_events", "actual_hours", "REAL DEFAULT 0.0")
    _safe_add_col(conn, "downtime_events", "last_confirmed_at", "TEXT DEFAULT ''")

    _safe_add_col(conn, "work_orders", "completed_qty", "REAL DEFAULT 0.0")
    _safe_add_col(conn, "work_orders", "wip_status", "TEXT DEFAULT '未开工'")
    _safe_add_col(conn, "work_orders", "parent_mo_id", "TEXT DEFAULT ''")

    # 1. Seed equipment_mttr_history
    mttr_cnt = int(conn.execute("SELECT COUNT(*) AS c FROM equipment_mttr_history").fetchone()["c"])
    if mttr_cnt == 0:
        seed_mttr = [
            ("L1", "机械故障", "F-L1-M01", "熬糖锅搅拌轴承卡滞", 0.5, 3.0, 3.5, "SP-BRG-01", 1, "2026-11-03 09:10", "2026-11-03 12:40"),
            ("L1", "传感器故障", "F-L1-S02", "光电计数探头漂移", 0.3, 1.2, 1.5, "SP-SEN-01", 1, "2026-11-12 14:00", "2026-11-12 15:30"),
            ("L1", "模具异常", "F-L1-D01", "浇注模口堵塞清理", 0.5, 2.5, 3.0, "SP-NOZ-01", 1, "2026-11-21 10:20", "2026-11-21 13:20"),
            ("L2", "机械故障", "F-L2-M01", "隧道炉网带跑偏张紧", 0.8, 4.2, 5.0, "SP-BLT-02", 1, "2026-11-05 08:30", "2026-11-05 13:30"),
            ("L2", "电气故障", "F-L2-E01", "温控变频器过流报障", 1.0, 5.5, 6.5, "SP-INV-02", 1, "2026-11-14 11:00", "2026-11-14 17:30"),
            ("L2", "模具异常", "F-L2-D02", "成型压模顶针断裂", 1.5, 6.5, 8.0, "SP-PIN-02", 0, "2026-11-26 09:00", "2026-11-26 17:00"),
            ("L3", "CIP泵故障", "F-L3-C01", "CIP回流泵机械密封渗漏", 0.6, 3.4, 4.0, "SP-SEAL-03", 1, "2026-11-08 07:45", "2026-11-08 11:45"),
            ("L3", "电气故障", "F-L3-E02", "灌装伺服驱动器报错", 0.8, 4.2, 5.0, "SP-SRV-03", 1, "2026-11-19 13:15", "2026-11-19 18:15"),
            ("L3", "传感器故障", "F-L3-S01", "液位雷达失灵校准", 0.4, 1.6, 2.0, "SP-LVL-03", 1, "2026-11-29 10:00", "2026-11-29 12:00"),
            ("L4", "机械故障", "F-L4-M01", "礼盒折页吸盘气缸漏气", 0.5, 2.5, 3.0, "SP-CYL-04", 1, "2026-11-02 08:20", "2026-11-02 11:20"),
            ("L4", "模具异常", "F-L4-D01", "礼盒精密成型模定位销磨损", 1.0, 5.0, 6.0, "SP-MLD-04", 1, "2026-11-11 09:30", "2026-11-11 15:30"),
            ("L4", "电气故障", "F-L4-E01", "贴标视觉检测主控板故障", 2.0, 8.0, 10.0, "SP-CAM-04", 0, "2026-11-23 08:00", "2026-11-23 18:00"),
            ("L4", "机械故障", "F-L4-M02", "封箱皮带断裂更换", 0.5, 3.5, 4.0, "SP-BLT-04", 1, "2026-12-01 13:00", "2026-12-01 17:00"),
            ("L5", "机械故障", "F-L5-M01", "多头秤料斗弹簧疲劳", 0.5, 2.0, 2.5, "SP-SPR-05", 1, "2026-11-10 10:00", "2026-11-10 12:30"),
            ("L5", "电气故障", "F-L5-E01", "立式包装机热封温控失常", 0.8, 3.7, 4.5, "SP-HTR-05", 1, "2026-11-25 14:10", "2026-11-25 18:40"),
            ("L6", "机械故障", "F-L6-M01", "螺杆计量给料卡死", 0.6, 2.9, 3.5, "SP-SCR-06", 1, "2026-11-15 09:00", "2026-11-15 12:30"),
            ("L6", "传感器故障", "F-L6-S01", "金属检测机误报标定", 0.4, 1.6, 2.0, "SP-MET-06", 1, "2026-11-28 15:00", "2026-11-28 17:00"),
        ]
        conn.executemany(
            """
            INSERT INTO equipment_mttr_history
            (line_code, fault_category, fault_code, fault_desc, mwt_hours, repair_hours, total_downtime_hours, spare_part_used, spare_in_stock, occurred_at, resolved_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)
            """,
            seed_mttr,
        )

    # 2. Seed equipment_spare_parts
    sp_cnt = int(conn.execute("SELECT COUNT(*) AS c FROM equipment_spare_parts").fetchone()["c"])
    if sp_cnt == 0:
        seed_sp = [
            ("SP-CYL-04", "礼盒线吸盘气缸总成", "L4", "机械故障", 3, 12.0),
            ("SP-MLD-04", "礼盒精密定位销组件", "L4", "模具异常", 2, 16.0),
            ("SP-CAM-04", "贴标视觉检测主控板", "L4", "电气故障", 0, 18.0),
            ("SP-BLT-02", "糕点隧道炉耐高温网带", "L2", "机械故障", 2, 14.0),
            ("SP-PIN-02", "糕点成型压模顶针套件", "L2", "模具异常", 0, 16.0),
            ("SP-SEAL-03", "CIP泵机械密封件", "L3", "CIP泵故障", 4, 8.0),
            ("SP-SRV-03", "灌装伺服驱动模块", "L3", "电气故障", 1, 20.0),
            ("SP-BRG-01", "熬糖搅拌耐温轴承", "L1", "机械故障", 3, 12.0),
            ("SP-HTR-05", "立式包装热封加热棒", "L5", "电气故障", 5, 6.0),
            ("SP-SCR-06", "螺杆计量耐磨衬套", "L6", "机械故障", 2, 12.0),
        ]
        conn.executemany(
            "INSERT OR IGNORE INTO equipment_spare_parts (part_id, part_name, line_code, fault_category, on_hand_qty, lead_time_hours) VALUES (?,?,?,?,?,?)",
            seed_sp,
        )

    # 3. Seed secondary_resources & sku_secondary_requirements
    sr_cnt = int(conn.execute("SELECT COUNT(*) AS c FROM secondary_resources").fetchone()["c"])
    if sr_cnt == 0:
        conn.executemany(
            "INSERT OR IGNORE INTO secondary_resources (res_id, res_name, res_type, total_units, factory_code, line_codes_json, notes) VALUES (?,?,?,?,?,?,?)",
            [
                ("MOLD-GIFT-01", "礼盒精密成型模 #1", "mold", 1, "DG", '["L4","L2"]', "礼盒与精品糕点共用唯一精密模具，严禁同时间槽冲突"),
                ("MOLD-PASTRY-01", "酥心/蛋卷成型压模 #1", "mold", 1, "DG", '["L2","L1"]', "高精密压模，单套有限资源"),
                ("SKILL-SENIOR-SETTER", "高级调机与换模技师池", "skill", 2, "DG", '["L1","L2","L3","L4","L5","L6"]', "全厂持证高级调机师共 2 名，同时最多支持 2 条线并行作业"),
                ("SKILL-CIP-CERT", "CIP 过敏原深洗认证技师", "skill", 1, "DG", '["L2","L3","L5"]', "唯一持证过敏原 CIP 验证员，严禁并行深洗冲突"),
            ],
        )
        conn.executemany(
            "INSERT OR IGNORE INTO sku_secondary_requirements (sku_id, res_id, units_required, phase) VALUES (?,?,?,?)",
            [
                ("SKU-1002", "MOLD-GIFT-01", 1, "all"),
                ("SKU-1018", "MOLD-GIFT-01", 1, "all"),
                ("SKU-1009", "MOLD-GIFT-01", 1, "all"),
                ("SKU-1004", "MOLD-PASTRY-01", 1, "all"),
                ("SKU-1007", "SKILL-CIP-CERT", 1, "setup"),
                ("SKU-1002", "SKILL-SENIOR-SETTER", 1, "all"),
                ("SKU-1007", "SKILL-SENIOR-SETTER", 1, "all"),
                ("SKU-1005", "SKILL-SENIOR-SETTER", 1, "all"),
            ],
        )

    # 4. Seed bom_stage_precedence (半成品 -> 成品先序硬约束 + Min/Max 工艺间隔)
    bp_cnt = int(conn.execute("SELECT COUNT(*) AS c FROM bom_stage_precedence").fetchone()["c"])
    if bp_cnt == 0:
        conn.executemany(
            "INSERT OR IGNORE INTO bom_stage_precedence (fg_sku_id, semi_sku_id, min_lag_hours, max_lag_hours, stage_note) VALUES (?,?,?,?,?)",
            [
                ("SKU-1002", "SKU-1004", 2.0, 48.0, "酥心糖礼盒需前道糖果内芯冷却定型 >=2h 且 <=48h 内装盒"),
                ("SKU-1018", "SKU-1005", 2.0, 36.0, "综合年货大礼包需前道零食内袋抽检放行 >=2h 且 <=36h 内组装"),
            ],
        )

    # 5. Seed storage_buffers (冷库与暂存区容积上限)
    sb_cnt = int(conn.execute("SELECT COUNT(*) AS c FROM storage_buffers").fetchone()["c"])
    if sb_cnt == 0:
        conn.executemany(
            "INSERT OR IGNORE INTO storage_buffers (buffer_id, buffer_name, factory_code, categories_json, max_capacity_cases, current_used_cases, max_hold_hours) VALUES (?,?,?,?,?,?,?)",
            [
                ("BUF-COLD-DG", "东莞恒温冷库（饮料/乳品）", "DG", '["饮料","乳品"]', 9500.0, 4600.0, 72.0),
                ("BUF-WIP-PACK", "礼盒与糕点待装暂存区", "DG", '["礼盒","糕点"]', 7500.0, 3200.0, 48.0),
                ("BUF-FS-COOL", "佛山零食与糖果成品仓", "FS", '["糖果","零食","冲调"]', 11000.0, 4100.0, 96.0),
            ],
        )


# ─────────────────────────────────────────────────────────────────────────────
# P0-1: 历史 MTTR/MWT 计算 + 备件联动 + T0-T3 故障确认状态机
# ─────────────────────────────────────────────────────────────────────────────

def _percentile(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 1)
    idx = (len(sorted_vals) - 1) * p
    lo = math.floor(idx)
    hi = math.ceil(idx)
    if lo == hi:
        return round(sorted_vals[lo], 1)
    return round(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (idx - lo), 1)


def get_mttr_recommendation(
    conn: Any,
    line_code: str,
    fault_category: str | None = None,
) -> dict[str, Any]:
    """基于单机历史非计划维修记录 + 备件现货状态，计算数据驱动的 P50/P80/缺备件三档 MTTR。"""
    ensure_v13_tables(conn)
    params: list[Any] = [line_code]
    sql = "SELECT * FROM equipment_mttr_history WHERE line_code = ?"
    if fault_category and fault_category not in ("", "综合故障"):
        rows = [dict(r) for r in conn.execute(sql + " AND fault_category = ?", [line_code, fault_category]).fetchall()]
    else:
        rows = []
    if not rows:
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    if not rows:
        rows = [dict(r) for r in conn.execute("SELECT * FROM equipment_mttr_history").fetchall()]

    totals = sorted(float(r["total_downtime_hours"]) for r in rows)
    mwts = [float(r["mwt_hours"]) for r in rows]
    repairs = [float(r["repair_hours"]) for r in rows]

    p50 = _percentile(totals, 0.50) if totals else 4.0
    p80 = _percentile(totals, 0.80) if totals else 8.0
    p90 = _percentile(totals, 0.90) if totals else 12.0
    avg_mwt = round(sum(mwts) / len(mwts), 2) if mwts else 0.5
    avg_rep = round(sum(repairs) / len(repairs), 2) if repairs else 3.5

    # 备件库检查
    sp_rows = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM equipment_spare_parts WHERE line_code = ?",
            (line_code,),
        ).fetchall()
    ]
    if fault_category and fault_category not in ("", "综合故障"):
        matched_sp = [s for s in sp_rows if s["fault_category"] == fault_category]
        if matched_sp:
            sp_rows = matched_sp
    out_of_stock = [s for s in sp_rows if int(s["on_hand_qty"]) <= 0]
    spare_in_stock = len(out_of_stock) == 0
    max_parts_wait_h = max((float(s["lead_time_hours"]) for s in out_of_stock), default=12.0)

    # 数据驱动的三档建议（严格取代硬编码 4/8/24）
    tier_fast = max(1.0, round(p50, 1))
    tier_base = max(tier_fast + 1.0, round(p80, 1))
    tier_parts = round(max(tier_base + 4.0, p80 + max_parts_wait_h), 1)
    recommended_default_h = tier_base if spare_in_stock else tier_parts

    return {
        "line_code": line_code,
        "fault_category": fault_category or "综合故障",
        "sample_count": len(rows),
        "p50_hours": p50,
        "p80_hours": p80,
        "p90_hours": p90,
        "avg_mwt_hours": avg_mwt,
        "avg_repair_hours": avg_rep,
        "spare_in_stock": spare_in_stock,
        "out_of_stock_parts": [
            {"part_id": s["part_id"], "part_name": s["part_name"], "lead_time_hours": float(s["lead_time_hours"])}
            for s in out_of_stock
        ],
        "recommended_default_hours": recommended_default_h,
        "tiers": [
            {
                "tier": "p50",
                "label": f"历史中位 P50 ({tier_fast}h)",
                "hours": tier_fast,
                "basis": f"基于 {line_code} 近 {len(rows)} 次非计划维修中位时长（含平均等待 {avg_mwt}h）",
            },
            {
                "tier": "p80",
                "label": f"历史保守 P80 ({tier_base}h)",
                "hours": tier_base,
                "basis": f"基于 {line_code} 80 分位修复时长，覆盖常规换件波动",
            },
            {
                "tier": "parts_wait",
                "label": f"缺备件调拨 ({tier_parts}h)",
                "hours": tier_parts,
                "basis": (
                    f"备件 {out_of_stock[0]['part_name']} 零库存，叠加调拨 {max_parts_wait_h}h"
                    if out_of_stock
                    else f"若拆机发现需外购备件，叠加调拨 {max_parts_wait_h}h"
                ),
            },
        ],
    }


def advance_downtime_stage(
    conn: Any,
    *,
    downtime_id: int,
    stage: str,
    fault_category: str | None = None,
    confirmed_hours: float | None = None,
    spare_in_stock: bool | None = None,
    actual_hours: float | None = None,
    mwt_hours: float | None = None,
    reason: str = "",
    actor: str = "维修班组",
) -> dict[str, Any]:
    """推进 T0_REPORTED -> T1_TRIAGED -> T2_PARTS_WAIT -> T3_RESOLVED 状态机，T3 完工自动反哺 MTTR 历史库。"""
    ensure_v13_tables(conn)
    row = conn.execute("SELECT * FROM downtime_events WHERE id = ?", (int(downtime_id),)).fetchone()
    if not row:
        raise ValueError(f"未找到停机事件 ID={downtime_id}")
    r = dict(row)
    valid_stages = {"T0_REPORTED", "T1_TRIAGED", "T2_PARTS_WAIT", "T3_RESOLVED"}
    st = stage.strip().upper()
    if st not in valid_stages:
        raise ValueError(f"无效故障确认阶段: {stage}，允许值: {sorted(valid_stages)}")

    line_code = str(r["line_code"])
    f_cat = fault_category or str(r.get("fault_category") or "机械故障")
    mttr = get_mttr_recommendation(conn, line_code, f_cat)
    new_impact = float(r.get("impact_h") or 4.0)
    new_status = str(r.get("status") or "active")
    now_s = _now_iso()
    sp_flag = int(spare_in_stock) if spare_in_stock is not None else int(mttr["spare_in_stock"])

    if st == "T1_TRIAGED":
        new_impact = float(confirmed_hours) if confirmed_hours is not None else float(mttr["p80_hours"])
        new_status = "active"
    elif st == "T2_PARTS_WAIT":
        wait_tier = mttr["tiers"][2]["hours"]
        new_impact = float(confirmed_hours) if confirmed_hours is not None else float(wait_tier)
        sp_flag = 0
        new_status = "extended"
    elif st == "T3_RESOLVED":
        act_h = float(actual_hours) if actual_hours is not None else float(confirmed_hours or new_impact)
        new_impact = max(0.5, act_h)
        new_status = "recovered"
        mwt_v = float(mwt_hours) if mwt_hours is not None else min(1.0, round(act_h * 0.15, 2))
        rep_v = max(0.2, round(act_h - mwt_v, 2))
        conn.execute(
            """
            INSERT INTO equipment_mttr_history
            (line_code, fault_category, fault_code, fault_desc, mwt_hours, repair_hours, total_downtime_hours, spare_part_used, spare_in_stock, occurred_at, resolved_at, actor)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                line_code,
                f_cat,
                f"LIVE-{downtime_id}",
                reason or str(r.get("reason") or "现场故障闭环回写"),
                mwt_v,
                rep_v,
                act_h,
                "",
                sp_flag,
                str(r.get("start_date") or now_s[:10]),
                now_s,
                actor,
            ),
        )

    conn.execute(
        """
        UPDATE downtime_events
        SET confirm_stage = ?, fault_category = ?, spare_in_stock = ?,
            estimated_mttr_p50 = ?, estimated_mttr_p80 = ?,
            impact_h = ?, status = ?, actual_hours = ?, last_confirmed_at = ?
        WHERE id = ?
        """,
        (
            st,
            f_cat,
            sp_flag,
            float(mttr["p50_hours"]),
            float(mttr["p80_hours"]),
            new_impact,
            new_status,
            float(actual_hours or (new_impact if st == "T3_RESOLVED" else 0.0)),
            now_s,
            int(downtime_id),
        ),
    )
    updated_mttr = get_mttr_recommendation(conn, line_code, f_cat)
    return {
        "downtime_id": int(downtime_id),
        "line_code": line_code,
        "confirm_stage": st,
        "fault_category": f_cat,
        "spare_in_stock": bool(sp_flag),
        "impact_h": new_impact,
        "status": new_status,
        "mttr_feedback_recorded": st == "T3_RESOLVED",
        "updated_mttr": updated_mttr,
    }


# ─────────────────────────────────────────────────────────────────────────────
# P0-2: WIP 在制报工与故障自动拆单续做
# ─────────────────────────────────────────────────────────────────────────────

def update_work_order_wip(
    conn: Any,
    *,
    mo_id: str,
    completed_qty: float,
    wip_status: str | None = None,
    actor: str = "MES报工",
) -> dict[str, Any]:
    ensure_v13_tables(conn)
    row = conn.execute("SELECT * FROM work_orders WHERE mo_id = ?", (mo_id,)).fetchone()
    if not row:
        raise ValueError(f"未找到生产工单 {mo_id}")
    r = dict(row)
    plan_qty = max(1.0, float(r.get("plan_qty") or 1.0))
    comp = max(0.0, min(plan_qty, float(completed_qty)))
    rem = round(max(0.0, plan_qty - comp), 1)
    st = wip_status or ("已完工" if rem <= 1e-6 else ("加工中" if comp > 0 else "未开工"))
    conn.execute(
        "UPDATE work_orders SET completed_qty = ?, wip_status = ? WHERE mo_id = ?",
        (comp, st, mo_id),
    )
    return {
        "mo_id": mo_id,
        "plan_qty": plan_qty,
        "completed_qty": comp,
        "remaining_qty": rem,
        "wip_status": st,
        "progress_pct": round(comp / plan_qty * 100.0, 1),
        "actor": actor,
    }


def split_wip_work_order(
    conn: Any,
    *,
    mo_id: str,
    completed_qty: float | None = None,
    actor: str = "计划员",
) -> dict[str, Any]:
    """将在制工单拆分为：已完成结案子单（{mo_id}-DONE）+ 仅含剩余未完量的重排主单。"""
    ensure_v13_tables(conn)
    row = conn.execute("SELECT * FROM work_orders WHERE mo_id = ?", (mo_id,)).fetchone()
    if not row:
        raise ValueError(f"未找到生产工单 {mo_id}")
    r = dict(row)
    plan_qty = max(1.0, float(r.get("plan_qty") or 1.0))
    plan_hours = max(0.5, float(r.get("plan_hours") or 1.0))
    comp = float(completed_qty) if completed_qty is not None else float(r.get("completed_qty") or 0.0)
    if comp <= 0 or comp >= plan_qty:
        raise ValueError(f"工单 {mo_id} 当前已完工量 {comp} 不在可拆单范围 (0, {plan_qty}) 内")

    rem_qty = round(plan_qty - comp, 1)
    comp_ratio = comp / plan_qty
    comp_hours = round(max(0.2, plan_hours * comp_ratio), 2)
    rem_hours = round(max(0.3, plan_hours - comp_hours), 2)
    done_mo_id = f"{mo_id}-DONE"

    # 更新原工单为剩余待重排工单（清除已完工量、按剩余量缩减工时，允许重排）
    conn.execute(
        """
        UPDATE work_orders
        SET plan_qty = ?, plan_hours = ?, completed_qty = 0.0, wip_status = '拆单续做', is_frozen = 0, parent_mo_id = ?
        WHERE mo_id = ?
        """,
        (rem_qty, rem_hours, done_mo_id, mo_id),
    )

    # 写入已完成结案记录（若不存在）
    exists = conn.execute("SELECT 1 FROM work_orders WHERE mo_id = ?", (done_mo_id,)).fetchone()
    if not exists:
        cols_info = [str(c["name"]) for c in conn.execute("PRAGMA table_info(work_orders)").fetchall()]
        new_row = dict(r)
        new_row["mo_id"] = done_mo_id
        new_row["plan_qty"] = comp
        new_row["plan_hours"] = comp_hours
        new_row["completed_qty"] = comp
        new_row["wip_status"] = "已拆单结案"
        new_row["status"] = "已完工"
        new_row["is_frozen"] = 1
        new_row["parent_mo_id"] = mo_id
        use_cols = [c for c in cols_info if c in new_row]
        placeholders = ",".join(["?"] * len(use_cols))
        conn.execute(
            f"INSERT INTO work_orders ({','.join(use_cols)}) VALUES ({placeholders})",
            [new_row[c] for c in use_cols],
        )

    return {
        "original_mo_id": mo_id,
        "closed_done_mo_id": done_mo_id,
        "completed_qty": comp,
        "completed_hours": comp_hours,
        "remaining_qty": rem_qty,
        "remaining_hours": rem_hours,
        "actor": actor,
        "summary": f"已将 {mo_id} 拆分为结案单 {done_mo_id}（已完 {comp:.0f}）+ 续做单 {mo_id}（剩余 {rem_qty:.0f}，{rem_hours}h）",
    }


# ─────────────────────────────────────────────────────────────────────────────
# P0-3: 重排稳定性指标 + 4 小时防抖锁
# ─────────────────────────────────────────────────────────────────────────────

def compute_schedule_stability(
    formal_items: list[dict[str, Any]],
    sandbox_items: list[dict[str, Any]],
    wo_diff: dict[str, Any],
) -> dict[str, Any]:
    total = max(1, len(formal_items))
    modified = wo_diff.get("modified") or []
    moved_ids = {str(m.get("mo_id")) for m in modified if m.get("before_start") != m.get("after_start") or m.get("before_line") != m.get("after_line")}
    line_switches = sum(1 for m in modified if m.get("before_line") != m.get("after_line"))

    formal_map = {str(it.get("mo_id")): it for it in formal_items}
    shift_hours: list[float] = []
    for sb in sandbox_items:
        mid = str(sb.get("mo_id"))
        fm = formal_map.get(mid)
        if not fm:
            continue
        s0 = fm.get("start_slot")
        s1 = sb.get("start_slot")
        if s0 is not None and s1 is not None:
            dh = abs(float(s1) - float(s0)) * 8.0
            if dh > 0.1:
                shift_hours.append(dh)

    stable_cnt = max(0, total - len(moved_ids))
    stability_pct = round(stable_cnt / total * 100.0, 1)
    avg_shift_h = round(sum(shift_hours) / len(shift_hours), 1) if shift_hours else 0.0
    if stability_pct >= 88.0:
        level = "稳定"
    elif stability_pct >= 72.0:
        level = "中度波动"
    else:
        level = "剧烈抖动"

    return {
        "total_orders": total,
        "stable_orders": stable_cnt,
        "moved_orders": len(moved_ids),
        "line_switch_count": line_switches,
        "schedule_stability_pct": stability_pct,
        "avg_shift_hours": avg_shift_h,
        "nervousness_level": level,
    }


def get_stability_lock_status(conn: Any, factory: str = "all") -> dict[str, Any]:
    ensure_v13_tables(conn)
    now_s = _now_iso()
    rows = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM aps_stability_locks WHERE locked_until > ? ORDER BY locked_until DESC",
            (now_s,),
        ).fetchall()
    ]
    if factory != "all":
        rows = [r for r in rows if r["factory_code"] in ("all", factory)]
    return {
        "active": len(rows) > 0,
        "active_locks": rows[:5],
        "recommended_cooldown_hours": 4.0,
    }


def acquire_stability_lock(
    conn: Any,
    *,
    factory: str = "all",
    line_code: str = "all",
    hours: float = 4.0,
    reason: str = "重排发布后防抖冷却锁",
    actor: str = "计划员",
) -> dict[str, Any]:
    ensure_v13_tables(conn)
    now_dt = datetime.now()
    until_s = (now_dt + timedelta(hours=max(0.5, float(hours)))).strftime("%Y-%m-%d %H:%M:%S")
    conn.execute(
        "INSERT INTO aps_stability_locks (factory_code, line_code, locked_until, reason, actor, created_at) VALUES (?,?,?,?,?,?)",
        (factory, line_code, until_s, reason, actor, now_dt.strftime("%Y-%m-%d %H:%M:%S")),
    )
    return {
        "factory_code": factory,
        "line_code": line_code,
        "locked_until": until_s,
        "cooldown_hours": hours,
        "reason": reason,
        "actor": actor,
    }


# ─────────────────────────────────────────────────────────────────────────────
# P1-1: 次要资源（模具/技能工）冲突审计与约束加载
# ─────────────────────────────────────────────────────────────────────────────

def load_secondary_resource_rules(conn: Any) -> tuple[dict[str, dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    ensure_v13_tables(conn)
    res_map: dict[str, dict[str, Any]] = {}
    for r in conn.execute("SELECT * FROM secondary_resources").fetchall():
        d = dict(r)
        res_map[str(d["res_id"])] = d
    sku_reqs: dict[str, list[dict[str, Any]]] = {}
    for r in conn.execute("SELECT * FROM sku_secondary_requirements").fetchall():
        d = dict(r)
        sku_reqs.setdefault(str(d["sku_id"]), []).append(d)
    return res_map, sku_reqs


def audit_secondary_resources(conn: Any, items: list[dict[str, Any]]) -> dict[str, Any]:
    """扫描所有已排工单在模具与技能工池上的并发抢占冲突。"""
    res_map, sku_reqs = load_secondary_resource_rules(conn)
    events_by_res: dict[str, list[tuple[float, float, int, dict[str, Any]]]] = {rid: [] for rid in res_map}

    for it in items:
        s0 = it.get("start_slot")
        s1 = it.get("end_slot")
        if s0 is None or s1 is None or float(s1) <= float(s0):
            continue
        reqs = sku_reqs.get(str(it.get("sku_id") or "")) or []
        for rq in reqs:
            rid = str(rq["res_id"])
            if rid in events_by_res:
                events_by_res[rid].append((float(s0), float(s1), int(rq["units_required"] or 1), it))

    conflicts: list[dict[str, Any]] = []
    utilization: list[dict[str, Any]] = []
    for rid, res in res_map.items():
        cap = max(1, int(res["total_units"] or 1))
        evs = sorted(events_by_res.get(rid) or [], key=lambda x: x[0])
        peak_used = 0
        # 扫描线检查并发峰值
        pts: list[tuple[float, int, str]] = []
        for s0, s1, dem, it in evs:
            pts.append((s0, dem, str(it.get("mo_id"))))
            pts.append((s1, -dem, str(it.get("mo_id"))))
        pts.sort(key=lambda x: (x[0], x[1]))
        cur = 0
        active_mos: list[str] = []
        reported_pairs: set[tuple[str, str]] = set()
        for t, delta, mid in pts:
            if delta > 0:
                cur += delta
                active_mos.append(mid)
                if cur > peak_used:
                    peak_used = cur
                if cur > cap and len(active_mos) >= 2:
                    pair = (min(active_mos[0], mid), max(active_mos[0], mid))
                    if pair not in reported_pairs:
                        reported_pairs.add(pair)
                        conflicts.append({
                            "res_id": rid,
                            "res_name": str(res["res_name"]),
                            "res_type": str(res["res_type"]),
                            "capacity": cap,
                            "peak_demand": cur,
                            "day_idx": int(math.floor(t)),
                            "conflicting_mos": list(active_mos),
                            "message": f"{res['res_name']}（上限 {cap}）在 D{int(math.floor(t))+1} 被 {', '.join(active_mos)} 并发抢占（需 {cur}）",
                        })
            else:
                cur = max(0, cur + delta)
                if mid in active_mos:
                    active_mos.remove(mid)

        utilization.append({
            "res_id": rid,
            "res_name": str(res["res_name"]),
            "res_type": str(res["res_type"]),
            "total_units": cap,
            "assigned_jobs": len(evs),
            "peak_concurrent": peak_used,
            "over_capacity": peak_used > cap,
        })

    return {
        "total_resources": len(res_map),
        "conflict_count": len(conflicts),
        "conflicts": conflicts,
        "resources": utilization,
    }


# ─────────────────────────────────────────────────────────────────────────────
# P1-2: 多级 BOM 半成品先序硬约束（Precedence Pegging + Min/Max 工艺间隔）
# ─────────────────────────────────────────────────────────────────────────────

def load_bom_precedence_rules(conn: Any) -> list[dict[str, Any]]:
    ensure_v13_tables(conn)
    return [dict(r) for r in conn.execute("SELECT * FROM bom_stage_precedence").fetchall()]


def audit_bom_stage_precedence(conn: Any, items: list[dict[str, Any]]) -> dict[str, Any]:
    """审计半成品完工 + min_lag <= 成品开工 <= 半成品完工 + max_lag。"""
    rules = load_bom_precedence_rules(conn)
    by_sku: dict[str, list[dict[str, Any]]] = {}
    for it in items:
        if it.get("start_slot") is not None and it.get("end_slot") is not None:
            by_sku.setdefault(str(it.get("sku_id") or ""), []).append(it)

    links: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []
    for rl in rules:
        fg_sku = str(rl["fg_sku_id"])
        semi_sku = str(rl["semi_sku_id"])
        min_lag = float(rl["min_lag_hours"])
        max_lag = float(rl["max_lag_hours"])
        semi_jobs = sorted(by_sku.get(semi_sku) or [], key=lambda x: float(x["end_slot"]))
        fg_jobs = sorted(by_sku.get(fg_sku) or [], key=lambda x: float(x["start_slot"]))
        if not semi_jobs or not fg_jobs:
            continue
        earliest_semi = semi_jobs[0]
        semi_end_h = float(earliest_semi["end_slot"]) * 8.0
        for fg in fg_jobs[:3]:
            fg_start_h = float(fg["start_slot"]) * 8.0
            actual_lag_h = round(fg_start_h - semi_end_h, 1)
            status = "ok"
            if actual_lag_h < min_lag - 0.1:
                status = "min_lag_violation"
            elif actual_lag_h > max_lag + 0.1:
                status = "max_lag_violation"
            rec = {
                "fg_mo_id": str(fg.get("mo_id")),
                "fg_sku_id": fg_sku,
                "semi_mo_id": str(earliest_semi.get("mo_id")),
                "semi_sku_id": semi_sku,
                "min_lag_hours": min_lag,
                "max_lag_hours": max_lag,
                "actual_lag_hours": actual_lag_h,
                "status": status,
                "stage_note": str(rl.get("stage_note") or ""),
            }
            links.append(rec)
            if status != "ok":
                violations.append(rec)

    return {
        "rule_count": len(rules),
        "checked_links": len(links),
        "violation_count": len(violations),
        "violations": violations,
        "links": links,
    }


# ─────────────────────────────────────────────────────────────────────────────
# P1-3: 冷库/暂存容积硬上限与每日占用审计
# ─────────────────────────────────────────────────────────────────────────────

def audit_storage_buffers(
    conn: Any,
    items: list[dict[str, Any]],
    start_date: str,
    horizon_days: int = 14,
) -> dict[str, Any]:
    ensure_v13_tables(conn)
    buffers = [dict(r) for r in conn.execute("SELECT * FROM storage_buffers").fetchall()]
    base_d = datetime.strptime(start_date[:10], "%Y-%m-%d").date()

    results: list[dict[str, Any]] = []
    overflow_count = 0
    for buf in buffers:
        cats = set(json.loads(buf.get("categories_json") or "[]"))
        cap = max(1.0, float(buf["max_capacity_cases"]))
        cur_used = float(buf["current_used_cases"])
        daily_in = [0.0] * horizon_days
        for it in items:
            cat = str(it.get("category") or "")
            if cats and cat not in cats:
                continue
            ed = it.get("end_day")
            if ed is None:
                continue
            d_idx = int(ed)
            if 0 <= d_idx < horizon_days:
                qty = float(it.get("plan_qty") or 0.0) - float(it.get("completed_qty") or 0.0)
                daily_in[d_idx] += max(0.0, qty)

        # 按日均发运消化 22% 模拟滚动库存占用
        occ = cur_used
        peak_occ = cur_used
        peak_day = base_d.isoformat()
        overflow_days: list[dict[str, Any]] = []
        for d in range(horizon_days):
            daily_out = occ * 0.22
            occ = max(0.0, occ + daily_in[d] - daily_out)
            if occ > peak_occ:
                peak_occ = occ
                peak_day = (base_d + timedelta(days=d)).isoformat()
            if occ > cap:
                overflow_days.append({
                    "date": (base_d + timedelta(days=d)).isoformat(),
                    "day_idx": d,
                    "occupied_cases": round(occ, 0),
                    "overflow_cases": round(occ - cap, 0),
                })
        if overflow_days:
            overflow_count += 1
        results.append({
            "buffer_id": str(buf["buffer_id"]),
            "buffer_name": str(buf["buffer_name"]),
            "factory_code": str(buf["factory_code"]),
            "categories": sorted(cats),
            "max_capacity_cases": cap,
            "current_used_cases": cur_used,
            "peak_occupied_cases": round(peak_occ, 0),
            "peak_utilization_pct": round(peak_occ / cap * 100.0, 1),
            "peak_day": peak_day,
            "overflow_days": overflow_days,
            "is_overflow": len(overflow_days) > 0,
        })

    return {
        "total_buffers": len(results),
        "overflow_buffer_count": overflow_count,
        "buffers": results,
    }


def get_enterprise_constraints_snapshot(
    conn: Any,
    *,
    active_plan: dict[str, Any],
    start_date: str,
    factory: str = "all",
) -> dict[str, Any]:
    """统一聚合 v13.0 六大企业硬约束与执行闭环状态，挂载至 APS 排程概览与独立 API。"""
    ensure_v13_tables(conn)
    items = list(active_plan.get("items") or [])
    sec_audit = audit_secondary_resources(conn, items)
    peg_audit = audit_bom_stage_precedence(conn, items)
    buf_audit = audit_storage_buffers(conn, items, start_date=start_date)
    lock_status = get_stability_lock_status(conn, factory=factory)

    # 汇总在制 WIP 工单
    wip_rows = [
        dict(r)
        for r in conn.execute(
            "SELECT mo_id, sku_id, line_code, plan_qty, completed_qty, wip_status FROM work_orders WHERE completed_qty > 0 OR wip_status IN ('加工中','拆单续做')"
        ).fetchall()
    ]
    # 汇总未闭环故障（T0-T2）
    open_dt = [
        dict(r)
        for r in conn.execute(
            "SELECT id, line_code, down_type, start_date, impact_h, status, confirm_stage, fault_category, spare_in_stock FROM downtime_events WHERE status != 'recovered' ORDER BY id DESC LIMIT 10"
        ).fetchall()
    ]

    return {
        "secondary_resources": sec_audit,
        "bom_stage_precedence": peg_audit,
        "storage_buffers": buf_audit,
        "stability_lock": lock_status,
        "wip_active_orders": wip_rows,
        "open_downtimes": open_dt,
    }
