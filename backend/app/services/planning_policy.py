"""统一共享计划策略中心 V4.0（明确分层：L1 通用制造计划内核 + L2 食品快消行业配置包 + 行业开箱模板）。

架构分层：
- **L1 通用制造计划内核（行业无关）**：
  1. 三段时界与展望期（需求时界 DTF / 计划时界 PTF / 排程冻结期 / 展望期）
  2. 需求冲销与安全水位（实单冲销模式 / 安全库存天数 / 物流前置期 / 防抖死区）
  3. 批量成型与分层投放（L4L/FOQ/POQ / MOQ / 整锅倍数 / 工艺损耗 / 投放窗）
  4. 多线选线策略权重（最快交付 / 最低换产 / 最低成本 / 负载均衡 + 多工位并发开关）
  5. 资源班次与齐套宽限（标准单班工时 / 隐式加班开关 / 加班费率 / 替代料与 ETA 门禁 / 宽限期）
- **L2 食品快消行业配置包（可替换行业插槽）**：
  6. 食品效期与 FEFO 策略（商超剩余保质期允收红线 / FEFO 先进先出 / 跨仓调拨优先）
  7. 口味过敏原 CIP 矩阵与多工序质检静置（多工序串联开关 / 质检冷却静置缓冲 / 过敏原 CIP 深洗 / 同品类快换）

改一处，自动联动同步至 gov_policies / aps_constraints / changeover_matrix / sku_routings / system_kv，
并清空排程缓存，全链路负荷测算与排产工时即时生效。
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from backend.app.db.cache import bump_write_version
from backend.app.db.connection import append_audit, now_iso

DEFAULT_POLICY: dict[str, Any] = {
    "template_code": "fmcg_standard",
    "template_name": "食品快消标准模板（默认）",
    # --- L0 企业工作流与交互治理 ---
    "aps_edit_mode": "protected_with_override",  # strict_sandbox | protected_with_override | direct_edit
    "sandbox_auto_navigate_aps": True,
    "default_regenerate_mode": "keep_locked",  # keep_locked | clear_manual | sync_demand_full
    "enable_ss_borrow_pool": True,
    "warehouse_mode": "auto",  # auto | multi_drp | single
    "primary_unit": "箱",  # 箱 | 件 | 托 | 套 | 瓶
    # --- L1 通用制造计划内核 ---
    "demand_time_fence_days": 7,
    "planning_time_fence_days": 21,
    "freeze_mode": "hybrid",  # fixed_days | order_status | hybrid
    "freeze_days": 3,
    "allow_freeze_gap_insert": False,
    "aps_horizon_days": 14,
    "consumption_mode": "max_consume",  # max_consume | order_only_dtf
    "default_safety_stock_days": 7.0,
    "default_transit_lead_days": 2,
    "safety_stock_deadband_pct": 15.0,
    "lot_sizing_rule": "FOQ",  # L4L | FOQ | POQ
    "lot_multiple_cases": 50,
    "moq_cases": 200,
    "process_scrap_pct": 2.0,
    "wo_release_fence_days": 7,
    "line_selection_strategy": "fastest_delivery",  # fastest_delivery | lowest_changeover | lowest_cost | load_balance
    "line_weight_delivery": 0.45,
    "line_weight_changeover": 0.25,
    "line_weight_cost": 0.15,
    "line_weight_balance": 0.15,
    "parallel_stations_enabled": True,
    "default_shift_hours": 8.0,
    "allow_implicit_baseline_overtime": False,
    "overtime_cost_per_hour": 1240.0,
    "enable_alternate_substitution": True,
    "eta_driven_earliest_start": True,
    "schedule_grace_days": 1,
    "urgent_order_priority_reservation": True,
    # --- L2 行业特性可插拔配置包 ---
    "enable_shelf_life_control": True,
    "shelf_life_acceptance_ratio": 0.333,
    "channel_shelf_life_ka_pct": 67,
    "channel_shelf_life_ecom_pct": 50,
    "channel_shelf_life_clearance_pct": 33,
    "fefo_enabled": True,
    "prefer_drp_transfer": True,
    "changeover_mode": "allergen_cip",  # allergen_cip | color_scent_clean | mold_tooling | none
    "hold_stage_label": "冷却/质检静置",
    "multi_stage_enabled": True,
    "qc_hold_hours_default": 1.5,
    "allergen_cip_minutes": 45,
    "standard_changeover_minutes": 15,
    # --- V8 核心主闭环企业可配置项（预测规则 / 库存策略 / 质检放行） ---
    "order_consume_window_days": 7,
    "promo_cannibalization_pct": 0.0,
    "cold_start_enabled": True,
    "cold_start_analog_source": "same_category",
    "cold_start_min_weeks": 8,
    "dynamic_safety_stock_enabled": False,
    "safety_stock_service_level_pct": 95.0,
    "safety_stock_lead_time_cv_pct": 20.0,
    "peak_prebuild_weeks": 2,
    "peak_prebuild_uplift_pct": 15.0,
    "fg_qa_hold_hours": 4.0,
    "raw_qa_hold_hours": 2.0,
}

INDUSTRY_TEMPLATES: dict[str, dict[str, Any]] = {
    "fmcg_standard": {
        "template_code": "fmcg_standard",
        "template_name": "食品快消标准模板（默认）",
        "description": "面向常规糖果/糕点/饮料/礼盒 MTS 工厂：D1–D3 硬冻结、1/3 商超允收与 FEFO、1.5h 质检静置、45m 过敏原 CIP、最快交付优先。",
        "highlights": ["D1–D3 冻结", "1/3 允收 + FEFO", "1.5h 质检静置", "基线 ¥0 加班"],
        "values": dict(DEFAULT_POLICY),
    },
    "peak_festival_sprint": {
        "template_code": "peak_festival_sprint",
        "template_name": "年货旺季保供冲刺模板",
        "description": "面向双11/年货节高峰：拉高安全库存至 10 天、缩短冻结至 2 天、负载均衡多线选线 + 100箱大批量降换线、全面启用替代料。",
        "highlights": ["D1–D2 冻结", "安全库存 10 天", "负载均衡选线", "100箱整锅"],
        "values": {
            **DEFAULT_POLICY,
            "template_code": "peak_festival_sprint",
            "template_name": "年货旺季保供冲刺模板",
            "freeze_days": 2,
            "default_safety_stock_days": 10.0,
            "lot_multiple_cases": 100,
            "moq_cases": 300,
            "wo_release_fence_days": 10,
            "line_selection_strategy": "load_balance",
            "line_weight_delivery": 0.35,
            "line_weight_changeover": 0.15,
            "line_weight_cost": 0.10,
            "line_weight_balance": 0.40,
            "qc_hold_hours_default": 1.0,
            "prefer_drp_transfer": True,
            "enable_alternate_substitution": True,
        },
    },
    "short_shelf_life_fresh": {
        "template_code": "short_shelf_life_fresh",
        "template_name": "短保鲜度优先模板",
        "description": "面向短保乳饮/现烤糕点：严控 50% 保质期商超允收线、FEFO 强制出库、2h 微生物静置质检、60m CIP 深洗、L4L 小批快转。",
        "highlights": ["50% 效期红线", "2.0h 质检静置", "60m CIP 深洗", "L4L 逐批快转"],
        "values": {
            **DEFAULT_POLICY,
            "template_code": "short_shelf_life_fresh",
            "template_name": "短保鲜度优先模板",
            "freeze_mode": "fixed_days",
            "freeze_days": 2,
            "allow_freeze_gap_insert": False,
            "default_safety_stock_days": 4.0,
            "shelf_life_acceptance_ratio": 0.5,
            "lot_sizing_rule": "L4L",
            "lot_multiple_cases": 20,
            "moq_cases": 100,
            "wo_release_fence_days": 5,
            "line_selection_strategy": "lowest_changeover",
            "qc_hold_hours_default": 2.0,
            "allergen_cip_minutes": 60,
            "aps_edit_mode": "strict_sandbox",
            "channel_shelf_life_ka_pct": 75,
            "channel_shelf_life_ecom_pct": 60,
            "channel_shelf_life_clearance_pct": 50,
        },
    },
    "cosmetics_chemical_pack": {
        "template_code": "cosmetics_chemical_pack",
        "template_name": "日化美妆 / 化工灌装模板",
        "description": "面向洗护/美妆/精细化工灌装厂：色号与香型清罐换产（35m）、陈化静置 2h、24个月长效期 33% 预警、沙箱为主+允许临时直改。",
        "highlights": ["色号香型清罐 35m", "陈化静置 2.0h", "33% 效期预警", "沙箱+直改"],
        "values": {
            **DEFAULT_POLICY,
            "template_code": "cosmetics_chemical_pack",
            "template_name": "日化美妆 / 化工灌装模板",
            "aps_edit_mode": "protected_with_override",
            "enable_shelf_life_control": True,
            "shelf_life_acceptance_ratio": 0.333,
            "channel_shelf_life_ka_pct": 60,
            "channel_shelf_life_ecom_pct": 45,
            "channel_shelf_life_clearance_pct": 33,
            "changeover_mode": "color_scent_clean",
            "hold_stage_label": "陈化静置/理化检验",
            "qc_hold_hours_default": 2.0,
            "allergen_cip_minutes": 35,
            "standard_changeover_minutes": 15,
            "primary_unit": "箱",
        },
    },
    "discrete_general_mfg": {
        "template_code": "discrete_general_mfg",
        "template_name": "通用离散 / 包材 / 小家电模板",
        "description": "面向无保质期离散制造厂：自动关闭效期临期与过敏原 CIP，切为换模调机（25m）与库龄呆滞监控，支持敏捷直改排程。",
        "highlights": ["关闭效期切库龄", "换模调机 25m", "敏捷直改排程", "通用件/箱"],
        "values": {
            **DEFAULT_POLICY,
            "template_code": "discrete_general_mfg",
            "template_name": "通用离散 / 包材 / 小家电模板",
            "aps_edit_mode": "direct_edit",
            "freeze_mode": "order_status",
            "freeze_days": 1,
            "allow_freeze_gap_insert": True,
            "enable_shelf_life_control": False,
            "fefo_enabled": False,
            "changeover_mode": "mold_tooling",
            "hold_stage_label": "老化测试/首件检验",
            "multi_stage_enabled": False,
            "qc_hold_hours_default": 0.0,
            "allergen_cip_minutes": 25,
            "standard_changeover_minutes": 10,
            "primary_unit": "箱",
        },
    },
}

POLICY_GROUPS: list[dict[str, Any]] = [
    {
        "group_key": "time_fences",
        "layer": "L1",
        "layer_label": "L1 通用制造内核",
        "title": "三段时界与排程展望期",
        "subtitle": "控制近期实单主导期、中期冲销窗与车间硬冻结区",
        "fields": [
            {"key": "demand_time_fence_days", "label": "需求时界（实单主导）", "type": "int", "unit": "天", "min": 1, "max": 14},
            {"key": "planning_time_fence_days", "label": "计划时界（实单冲销预测）", "type": "int", "unit": "天", "min": 7, "max": 42},
            {
                "key": "freeze_mode",
                "label": "车间冻结策略模式",
                "type": "select",
                "options": [
                    {"value": "hybrid", "label": "混合冻结（按天窗口 + 已领料/锁单保护，推荐）"},
                    {"value": "fixed_days", "label": "按固定日历天数硬冻结（D1–DN）"},
                    {"value": "order_status", "label": "按工单执行状态冻结（仅锁已下达/开工单）"},
                ],
            },
            {"key": "freeze_days", "label": "车间冻结窗口（D1–DN）", "type": "int", "unit": "天", "min": 0, "max": 7},
            {"key": "allow_freeze_gap_insert", "label": "允许冻结期空闲产能槽插单", "type": "bool"},
            {"key": "aps_horizon_days", "label": "有限产能排程展望期", "type": "int", "unit": "天", "min": 7, "max": 28},
        ],
    },
    {
        "group_key": "demand_inventory",
        "layer": "L1",
        "layer_label": "L1 通用制造内核",
        "title": "需求冲销与安全水位",
        "subtitle": "驱动销售预测实单冲销、安全库存天数与防抖死区",
        "fields": [
            {
                "key": "consumption_mode",
                "label": "实单冲销策略",
                "type": "select",
                "options": [
                    {"value": "max_consume", "label": "取实单与预测较大值（防重算）"},
                    {"value": "order_only_dtf", "label": "需求时界内纯实单，之后冲减预测"},
                ],
            },
            {"key": "default_safety_stock_days", "label": "默认安全库存覆盖", "type": "float", "unit": "天", "min": 0, "max": 30},
            {"key": "default_transit_lead_days", "label": "默认物流运输前置期", "type": "int", "unit": "天", "min": 0, "max": 14},
            {"key": "safety_stock_deadband_pct", "label": "安全库存防抖死区", "type": "float", "unit": "%", "min": 5, "max": 30},
        ],
    },
    {
        "group_key": "lot_sizing",
        "layer": "L1",
        "layer_label": "L1 通用制造内核",
        "title": "批量成型与工单分层投放",
        "subtitle": "净需求经 MOQ / 整锅倍数 / 工艺损耗放大后区分正式工单与计划订单",
        "fields": [
            {
                "key": "lot_sizing_rule",
                "label": "订货批量规则",
                "type": "select",
                "options": [
                    {"value": "FOQ", "label": "整锅/整罐倍数向上取整"},
                    {"value": "L4L", "label": "逐批按净需求精准下达"},
                    {"value": "POQ", "label": "两周期合并减少换线"},
                ],
            },
            {"key": "moq_cases", "label": "最小起产量 (MOQ)", "type": "int", "unit": "箱", "min": 50, "max": 2000},
            {"key": "lot_multiple_cases", "label": "整锅/整托倍数 (MPQ)", "type": "int", "unit": "箱", "min": 10, "max": 500},
            {"key": "process_scrap_pct", "label": "工艺损耗率", "type": "float", "unit": "%", "min": 0, "max": 15},
            {"key": "wo_release_fence_days", "label": "正式工单投放窗口", "type": "int", "unit": "天", "min": 3, "max": 14},
        ],
    },
    {
        "group_key": "line_selection",
        "layer": "L1",
        "layer_label": "L1 通用制造内核",
        "title": "多线选线策略与资源班制",
        "subtitle": "配置多线自动路由偏好、多工位并发、单班工时与显式加班口径",
        "fields": [
            {
                "key": "line_selection_strategy",
                "label": "多线自动选线策略",
                "type": "select",
                "options": [
                    {"value": "fastest_delivery", "label": "最快交付优先（交期权重最高）"},
                    {"value": "lowest_changeover", "label": "最低换产/清洗优先（同品连产）"},
                    {"value": "lowest_cost", "label": "最低制造/加班成本优先"},
                    {"value": "load_balance", "label": "多产线负载均衡优先"},
                ],
            },
            {"key": "parallel_stations_enabled", "label": "启用多工位并发产能（支持同线多包装工位）", "type": "bool"},
            {"key": "default_shift_hours", "label": "标准单班工时", "type": "float", "unit": "小时/天", "min": 6, "max": 16},
            {"key": "allow_implicit_baseline_overtime", "label": "允许基线隐式自动加班（关闭则严守正班 ¥0）", "type": "bool"},
            {"key": "overtime_cost_per_hour", "label": "加班人工与能耗单价", "type": "float", "unit": "元/h", "min": 200, "max": 5000},
        ],
    },
    {
        "group_key": "fmcg_expiry_fefo",
        "layer": "L2",
        "layer_label": "L2 食品快消配置包",
        "title": "效期允收、FEFO 与齐套门禁",
        "subtitle": "食品保质期商超允收红线、先进先出、替代料与 ETA 开工约束",
        "fields": [
            {"key": "shelf_life_acceptance_ratio", "label": "商超剩余保质期允收红线", "type": "percent_ratio", "unit": "%", "min": 15, "max": 60},
            {"key": "fefo_enabled", "label": "强制 FEFO（近效期优先发货/消耗）", "type": "bool"},
            {"key": "prefer_drp_transfer", "label": "补产前优先评估跨仓调拨 (DRP)", "type": "bool"},
            {"key": "enable_alternate_substitution", "label": "允许已审批替代料自动顶替", "type": "bool"},
            {"key": "eta_driven_earliest_start", "label": "按原料/包材 ETA 驱动最早开工日", "type": "bool"},
        ],
    },
    {
        "group_key": "fmcg_cip_qc_routing",
        "layer": "L2",
        "layer_label": "L2 食品快消配置包",
        "title": "多工序串联、质检静置与过敏原 CIP",
        "subtitle": "食品前道加工→冷却/质检静置缓冲→后道包装串联及口味过敏原清洗",
        "fields": [
            {"key": "multi_stage_enabled", "label": "启用多工序串联排程（前道 + 质检静置 + 包装）", "type": "bool"},
            {"key": "qc_hold_hours_default", "label": "默认质检/冷却静置缓冲", "type": "float", "unit": "小时", "min": 0, "max": 8},
            {"key": "allergen_cip_minutes", "label": "过敏原 CIP 深度清洗时长", "type": "int", "unit": "分钟", "min": 15, "max": 180},
            {"key": "standard_changeover_minutes", "label": "同品类常规换线时长", "type": "int", "unit": "分钟", "min": 5, "max": 90},
            {"key": "schedule_grace_days", "label": "交期波动防噪音宽限期", "type": "int", "unit": "天", "min": 0, "max": 5},
        ],
    },
]

_KEY_ALIASES: dict[str, str] = {
    "demand_fence_days": "demand_time_fence_days",
    "planning_fence_days": "planning_time_fence_days",
    "consumption_window_days": "planning_time_fence_days",
    "horizon_days": "aps_horizon_days",
    "safety_stock_days": "default_safety_stock_days",
    "transit_lead_days": "default_transit_lead_days",
    "release_window_days": "wo_release_fence_days",
    "drp_transfer_priority": "prefer_drp_transfer",
    "same_family_setup_min": "standard_changeover_minutes",
    "grace_late_days": "schedule_grace_days",
}


def ensure_planning_policy_seeded(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS planning_policies (
            id INTEGER PRIMARY KEY,
            template_code TEXT NOT NULL DEFAULT 'fmcg_standard',
            policy_json TEXT NOT NULL DEFAULT '{}',
            updated_by TEXT NOT NULL DEFAULT '系统默认',
            updated_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    row = conn.execute("SELECT id FROM planning_policies WHERE id = 1").fetchone()
    if row is None:
        conn.execute(
            "INSERT INTO planning_policies (id, template_code, policy_json, updated_by, updated_at) VALUES (1, ?, ?, ?, ?)",
            ("fmcg_standard", json.dumps(DEFAULT_POLICY, ensure_ascii=False), "系统默认", now_iso()),
        )


def _sync_downstream_tables(conn: sqlite3.Connection, policy: dict[str, Any], actor: str) -> None:
    """将 L1/L2 策略改动实时同步至 gov_policies / aps_constraints / changeover_matrix / sku_routings / system_kv。"""
    ts = now_iso()
    for pkey, val in (
        ("aps_freeze_days", float(policy["freeze_days"])),
        ("safety_stock_deadband_pct", float(policy["safety_stock_deadband_pct"])),
    ):
        conn.execute(
            "UPDATE gov_policies SET value_num = ?, updated_by = ?, updated_at = ? WHERE policy_key = ?",
            (val, actor, ts, pkey),
        )
    for k, v in (
        ("demand:safety_stock_days", str(policy["default_safety_stock_days"])),
        ("demand:transit_lead_days", str(policy["default_transit_lead_days"])),
    ):
        conn.execute(
            "INSERT INTO system_kv (k, val, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(k) DO UPDATE SET val = excluded.val, updated_at = excluded.updated_at",
            (k, v, ts[:10]),
        )
    conn.execute(
        "UPDATE changeover_matrix SET duration_min = ? WHERE scenario LIKE '%同品类%'",
        (float(policy["standard_changeover_minutes"]),),
    )
    conn.execute(
        "UPDATE aps_constraints SET value_num = ? WHERE item_name LIKE '%加班成本%'",
        (float(policy["overtime_cost_per_hour"]),),
    )
    try:
        op_row = conn.execute(
            "SELECT params_json FROM aps_orchestration_operators WHERE op_id = 'op_allergen_cip'"
        ).fetchone()
        if op_row:
            params = json.loads(str(op_row["params_json"] or "{}"))
            params["cip_duration_min"] = int(policy["allergen_cip_minutes"])
            conn.execute(
                "UPDATE aps_orchestration_operators SET params_json = ? WHERE op_id = 'op_allergen_cip'",
                (json.dumps(params, ensure_ascii=False),),
            )
    except Exception:
        pass
    try:
        conn.execute(
            "UPDATE sku_routings SET qc_hold_hours = ? WHERE stage_no = 1",
            (float(policy["qc_hold_hours_default"]),),
        )
    except Exception:
        pass
    conn.execute("DELETE FROM active_aps_meta")
    conn.execute("DELETE FROM active_aps_schedule")
    bump_write_version(conn)


def get_shared_policy(conn: sqlite3.Connection) -> dict[str, Any]:
    """读取当前 L1/L2 分层统一计划策略（含前端字段兼容映射）。"""
    ensure_planning_policy_seeded(conn)
    row = conn.execute("SELECT template_code, policy_json, updated_by, updated_at FROM planning_policies WHERE id = 1").fetchone()
    merged = dict(DEFAULT_POLICY)
    if row and row["policy_json"]:
        try:
            stored = json.loads(str(row["policy_json"]))
            if isinstance(stored, dict):
                merged.update(stored)
        except Exception:
            pass
    try:
        for gr in conn.execute(
            "SELECT policy_key, value_num FROM gov_policies WHERE policy_key IN ('aps_freeze_days', 'safety_stock_deadband_pct')"
        ).fetchall():
            if str(gr["policy_key"]) == "aps_freeze_days" and gr["value_num"] is not None:
                merged["freeze_days"] = max(0, min(7, int(round(float(gr["value_num"])))))
            elif str(gr["policy_key"]) == "safety_stock_deadband_pct" and gr["value_num"] is not None:
                merged["safety_stock_deadband_pct"] = round(float(gr["value_num"]), 1)
    except Exception:
        pass

    # 补充前端直接使用的便捷派生别名（保持双向一致）
    merged["demand_fence_days"] = merged["demand_time_fence_days"]
    merged["planning_fence_days"] = merged["planning_time_fence_days"]
    merged["consumption_window_days"] = merged["planning_time_fence_days"]
    merged["horizon_days"] = merged["aps_horizon_days"]
    merged["safety_stock_days"] = merged["default_safety_stock_days"]
    merged["transit_lead_days"] = merged["default_transit_lead_days"]
    merged["process_scrap_rate"] = round(float(merged["process_scrap_pct"]) / 100.0, 4)
    merged["release_window_days"] = merged["wo_release_fence_days"]
    merged["cip_allergen_hours"] = round(float(merged["allergen_cip_minutes"]) / 60.0, 2)
    merged["same_family_setup_min"] = merged["standard_changeover_minutes"]
    merged["drp_transfer_priority"] = bool(merged["prefer_drp_transfer"])

    templates_out = [
        {
            "code": t["template_code"],
            "name": t["template_name"],
            "template_code": t["template_code"],
            "template_name": t["template_name"],
            "description": t["description"],
            "highlights": t.get("highlights") or [],
        }
        for t in INDUSTRY_TEMPLATES.values()
    ]
    return {
        "active_template": str(row["template_code"]) if row else "fmcg_standard",
        "policy": merged,
        "updated_by": str(row["updated_by"]) if row else "系统默认",
        "updated_at": str(row["updated_at"]) if row else "",
        "groups": POLICY_GROUPS,
        "l0_workflow_groups": [g for g in POLICY_GROUPS if g["layer"] == "L0"],
        "l1_kernel_groups": [g for g in POLICY_GROUPS if g["layer"] == "L1"],
        "l2_fmcg_groups": [g for g in POLICY_GROUPS if g["layer"] == "L2"],
        "templates": templates_out,
    }


def _coerce_policy_patch(current: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    next_p = dict(current)
    # 先归一化别名键
    norm_patch: dict[str, Any] = {}
    for k, v in (patch or {}).items():
        if v is None:
            continue
        if k == "process_scrap_rate":
            fv = float(v)
            norm_patch["process_scrap_pct"] = round(fv * 100.0 if fv <= 0.5 else fv, 2)
        elif k == "cip_allergen_hours":
            norm_patch["allergen_cip_minutes"] = int(round(float(v) * 60.0))
        else:
            norm_patch[_KEY_ALIASES.get(k, k)] = v

    int_bounds = {
        "demand_time_fence_days": (1, 14),
        "planning_time_fence_days": (7, 42),
        "freeze_days": (0, 7),
        "aps_horizon_days": (7, 30),
        "default_transit_lead_days": (0, 14),
        "lot_multiple_cases": (1, 1000),
        "moq_cases": (10, 5000),
        "wo_release_fence_days": (1, 14),
        "schedule_grace_days": (0, 5),
        "allergen_cip_minutes": (10, 240),
        "standard_changeover_minutes": (5, 120),
        "channel_shelf_life_ka_pct": (30, 90),
        "channel_shelf_life_ecom_pct": (20, 80),
        "channel_shelf_life_clearance_pct": (10, 70),
        "order_consume_window_days": (1, 28),
        "cold_start_min_weeks": (4, 26),
        "peak_prebuild_weeks": (0, 16),
    }
    float_bounds = {
        "default_safety_stock_days": (0.0, 60.0),
        "safety_stock_deadband_pct": (5.0, 30.0),
        "process_scrap_pct": (0.0, 20.0),
        "default_shift_hours": (4.0, 20.0),
        "overtime_cost_per_hour": (200.0, 5000.0),
        "qc_hold_hours_default": (0.0, 12.0),
        "line_weight_delivery": (0.0, 1.0),
        "line_weight_changeover": (0.0, 1.0),
        "line_weight_cost": (0.0, 1.0),
        "line_weight_balance": (0.0, 1.0),
        "promo_cannibalization_pct": (0.0, 80.0),
        "safety_stock_service_level_pct": (50.0, 99.9),
        "safety_stock_lead_time_cv_pct": (0.0, 100.0),
        "peak_prebuild_uplift_pct": (0.0, 100.0),
        "fg_qa_hold_hours": (0.0, 72.0),
        "raw_qa_hold_hours": (0.0, 72.0),
    }
    bool_keys = {
        "prefer_drp_transfer",
        "enable_alternate_substitution",
        "eta_driven_earliest_start",
        "urgent_order_priority_reservation",
        "allow_implicit_baseline_overtime",
        "fefo_enabled",
        "multi_stage_enabled",
        "parallel_stations_enabled",
        "sandbox_auto_navigate_aps",
        "enable_ss_borrow_pool",
        "enable_shelf_life_control",
        "allow_freeze_gap_insert",
        "cold_start_enabled",
        "dynamic_safety_stock_enabled",
    }

    for k, v in norm_patch.items():
        if k in int_bounds:
            lo, hi = int_bounds[k]
            next_p[k] = max(lo, min(hi, int(round(float(v)))))
        elif k in float_bounds:
            lo, hi = float_bounds[k]
            next_p[k] = round(max(lo, min(hi, float(v))), 2)
        elif k == "shelf_life_acceptance_ratio":
            val = float(v)
            if val > 1.0:
                val = val / 100.0
            next_p[k] = round(max(0.1, min(0.8, val)), 3)
        elif k in bool_keys:
            next_p[k] = bool(v)
        elif k == "consumption_mode" and str(v) in ("max_consume", "order_only_dtf"):
            next_p[k] = str(v)
        elif k == "lot_sizing_rule" and str(v) in ("L4L", "FOQ", "POQ"):
            next_p[k] = str(v)
        elif k == "line_selection_strategy" and str(v) in ("fastest_delivery", "lowest_changeover", "lowest_cost", "load_balance"):
            next_p[k] = str(v)
            presets = {
                "fastest_delivery": (0.50, 0.20, 0.15, 0.15),
                "lowest_changeover": (0.20, 0.55, 0.15, 0.10),
                "lowest_cost": (0.20, 0.20, 0.45, 0.15),
                "load_balance": (0.25, 0.15, 0.15, 0.45),
            }
            wd, wc, wcost, wb = presets[str(v)]
            next_p["line_weight_delivery"] = wd
            next_p["line_weight_changeover"] = wc
            next_p["line_weight_cost"] = wcost
            next_p["line_weight_balance"] = wb
        elif k == "aps_edit_mode" and str(v) in ("strict_sandbox", "protected_with_override", "direct_edit"):
            next_p[k] = str(v)
        elif k == "freeze_mode" and str(v) in ("fixed_days", "order_status", "hybrid"):
            next_p[k] = str(v)
        elif k == "default_regenerate_mode" and str(v) in ("keep_locked", "clear_manual", "sync_demand_full"):
            next_p[k] = str(v)
        elif k == "warehouse_mode" and str(v) in ("auto", "multi_drp", "single"):
            next_p[k] = str(v)
        elif k == "changeover_mode" and str(v) in ("allergen_cip", "color_scent_clean", "mold_tooling", "none"):
            next_p[k] = str(v)
        elif k == "primary_unit" and str(v).strip() in ("箱", "件", "托", "套", "瓶", "kg"):
            next_p[k] = str(v).strip()
        elif k == "hold_stage_label" and str(v).strip():
            next_p[k] = str(v).strip()[:24]
        elif k == "cold_start_analog_source":
            val_s = str(v).strip()
            next_p[k] = val_s[:64] if val_s else "same_category"
        elif k in ("template_code", "template_name"):
            next_p[k] = str(v)

    if next_p["planning_time_fence_days"] < next_p["demand_time_fence_days"]:
        next_p["planning_time_fence_days"] = next_p["demand_time_fence_days"] + 7
    return next_p


def update_shared_policy(
    conn: sqlite3.Connection,
    *,
    patch: dict[str, Any],
    actor: str = "企业管理员",
) -> dict[str, Any]:
    """保存统一共享计划策略，写入审计日志并全链路即时联动。"""
    cur_wrap = get_shared_policy(conn)
    before = cur_wrap["policy"]
    updated = _coerce_policy_patch(before, patch)
    canonical_keys = list(DEFAULT_POLICY.keys())
    changed_keys = [k for k in canonical_keys if before.get(k) != updated.get(k)]
    if changed_keys and "template_code" not in patch:
        updated["template_code"] = "custom"
        updated["template_name"] = "企业自定义策略"

    ts = now_iso()
    store_obj = {k: updated[k] for k in canonical_keys if k in updated}
    conn.execute(
        "UPDATE planning_policies SET template_code = ?, policy_json = ?, updated_by = ?, updated_at = ? WHERE id = 1",
        (str(updated.get("template_code") or "custom"), json.dumps(store_obj, ensure_ascii=False), actor, ts),
    )
    _sync_downstream_tables(conn, updated, actor)
    if changed_keys:
        diff_txt = "；".join(f"{k}: {before.get(k)} → {updated.get(k)}" for k in changed_keys[:6])
        append_audit(
            conn,
            actor=actor,
            action_type="更新L1/L2统一计划策略",
            target_obj="planning_policies",
            before_val=str(before.get("template_name") or ""),
            after_val=diff_txt,
            approval_status="已生效",
            notes="L1通用内核与L2食品快消配置包联动同步需求净算、工单成型与多工序APS排产",
        )
    return get_shared_policy(conn)


def apply_industry_template(
    conn: sqlite3.Connection,
    *,
    template_code: str,
    actor: str = "企业管理员",
) -> dict[str, Any]:
    tpl = INDUSTRY_TEMPLATES.get(template_code.strip())
    if tpl is None:
        raise ValueError(f"未找到行业策略模板：{template_code}")
    return update_shared_policy(conn, patch=dict(tpl["values"]), actor=actor)
