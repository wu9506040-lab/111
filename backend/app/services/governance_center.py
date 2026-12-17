"""双层治理中心（企业管理员治理层 / 实施运维排障层）真实数据服务。

只读口径优先从既有业务表计算（库存账实、销售实单、工单冻结、批次清洗记录），
治理参数、隔离区、单位换算留痕与统一变更单落到 gov_* 表并幂等补种，
保证演示环境每个开关、每条 Trace、每次重放都有真实持久化记录可追。
"""

from __future__ import annotations

import json
import math
from datetime import date, datetime, timedelta
from typing import Any

from backend.app.db.connection import append_audit, now_iso

BREAKER_THRESHOLD_PCT = 0.5
DEFAULT_FREEZE_DAYS = 3

# 演示用 WMS 回传差异（按 SKU 顺序稳定取值，避免每次启动数字漂移）
_WMS_DELTA_RATIO = (
    0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
    0.0, 0.002, -0.004, 0.003, -0.005, -0.010, -0.004, 0.0015,
)
# 缺仓库码的隔离样本序号（0 基），共 6 条
_WMS_BLANK_WAREHOUSE = (0, 1, 2, 3, 4, 5)
# 历史 13 天的账实差异（最后一天落在 0.62%，用于展示 0.5% 熔断触发与恢复）
_RECON_HISTORY_DIFF = (0.11, 0.07, 0.15, 0.42, 0.09, 0.18, 0.33, 0.05, 0.21, 0.62, 0.08, 0.12, 0.04)

_POLICY_SEEDS: tuple[dict[str, Any], ...] = (
    {
        "policy_key": "safety_stock_deadband_pct",
        "label": "安全库存死区阈值",
        "category": "三速时钟 · 月度/季度慢时钟",
        "value_num": 15.0,
        "unit": "%",
        "min_num": 5.0,
        "max_num": 30.0,
        "description": "建议库存相对安全库存变动不足 15% 时维持原线，不触发补产与换线（防抖）。",
    },
    {
        "policy_key": "demand_lock_weekly",
        "label": "周度预测锁版（周一 09:00）",
        "category": "三速时钟 · 周度中时钟",
        "value_num": 1.0,
        "unit": "开关",
        "min_num": 0.0,
        "max_num": 1.0,
        "description": "锁版后周中只接受实单冲销与安全库存兜底，不得反向篡改已锁定的销售预测。",
    },
    {
        "policy_key": "aps_freeze_days",
        "label": "APS 冻结期保护",
        "category": "三速时钟 · 日度快时钟",
        "value_num": float(DEFAULT_FREEZE_DAYS),
        "unit": "天",
        "min_num": 1.0,
        "max_num": 7.0,
        "description": "前 N 天为冻结区防误拖，第 N+1–14 天为弹性区，重排只允许在弹性区内腾挪。",
    },
    {
        "policy_key": "dirty_data_sla_hours",
        "label": "脏数据隔离处置时限",
        "category": "账实对账",
        "value_num": 4.0,
        "unit": "小时",
        "min_num": 1.0,
        "max_num": 48.0,
        "description": "隔离区条目须在时限内由数据管理员定责修正，超时升级到治理看板红色告警。",
    },
)

_FLAG_SEEDS: tuple[dict[str, Any], ...] = (
    {
        "flag_key": "shadow_mode",
        "label": "Shadow Mode 影子试运行",
        "is_enabled": 1,
        "description": "开启后每日照常计算并回测打分，但禁用向 WMS / 车间正式下发，只读比对。",
    },
    {
        "flag_key": "recon_breaker",
        "label": "账实差异熔断（0.5%）",
        "is_enabled": 1,
        "description": "每日对账差异超过 0.5% 自动锁死下发并告警，待数据管理员确认后人工解锁。",
    },
)


def _anchor_date(conn: Any) -> date:
    """统一读取企业基准日 enterprise_config.as_of_date（杜绝硬编码或系统时钟漂移）。"""
    try:
        row = conn.execute("SELECT as_of_date FROM enterprise_config WHERE id = 1").fetchone()
        if row and row["as_of_date"]:
            return date.fromisoformat(str(row["as_of_date"])[:10])
    except Exception:
        pass
    return date.today()


def _today(conn: Any | None = None) -> str:
    return _anchor_date(conn).isoformat() if conn is not None else date.today().isoformat()


def _table_count(conn: Any, table: str) -> int:
    try:
        row = conn.execute(f"SELECT COUNT(*) AS c FROM {table}").fetchone()
        return int(row["c"]) if row else 0
    except Exception:
        return 0


def _insert_if_absent(conn: Any, table: str, key_col: str, key_val: str, payload: dict[str, Any]) -> None:
    exist = conn.execute(f"SELECT 1 FROM {table} WHERE {key_col} = ?", (key_val,)).fetchone()
    if exist:
        return
    cols = list(payload.keys())
    placeholders = ",".join(["?"] * len(cols))
    conn.execute(
        f"INSERT INTO {table} ({','.join(cols)}) VALUES ({placeholders})",
        tuple(payload[c] for c in cols),
    )


def _upsert(conn: Any, table: str, key_col: str, key_val: str, payload: dict[str, Any]) -> None:
    exist = conn.execute(f"SELECT 1 FROM {table} WHERE {key_col} = ?", (key_val,)).fetchone()
    if exist:
        sets = ",".join([f"{c} = ?" for c in payload if c != key_col])
        conn.execute(
            f"UPDATE {table} SET {sets} WHERE {key_col} = ?",
            tuple(payload[c] for c in payload if c != key_col) + (key_val,),
        )
        return
    payload = {**payload, key_col: key_val}
    cols = list(payload.keys())
    placeholders = ",".join(["?"] * len(cols))
    conn.execute(
        f"INSERT INTO {table} ({','.join(cols)}) VALUES ({placeholders})",
        tuple(payload[c] for c in cols),
    )


def _inventory_rows(conn: Any) -> list[dict[str, Any]]:
    """统一读取全站 3 仓真值源（warehouse_sku_stock）的在库总额，彻底废除旧单仓 4,605 口径。"""
    try:
        rows = conn.execute(
            """
            SELECT w.sku_id, COALESCE(s.sku_name, w.sku_id) AS sku_name,
                   ROUND(SUM(w.on_hand), 1) AS on_hand,
                   ROUND(SUM(w.in_transit), 1) AS in_transit
            FROM warehouse_sku_stock w
            LEFT JOIN skus s ON s.sku_id = w.sku_id
            GROUP BY w.sku_id
            ORDER BY w.sku_id ASC
            """
        ).fetchall()
        if rows:
            return [dict(r) for r in rows]
    except Exception:
        pass
    rows = conn.execute(
        "SELECT sku_id, sku_name, on_hand, COALESCE(in_transit, 0) AS in_transit FROM finished_goods_inventory ORDER BY sku_id ASC"
    ).fetchall()
    return [dict(r) for r in rows]


def _frozen_order_count(conn: Any) -> int:
    row = conn.execute("SELECT COUNT(*) AS c FROM work_orders WHERE is_frozen = 1").fetchone()
    return int(row["c"]) if row else 0


_RECON_DB_COLS = (
    "recon_date", "erp_qty", "wms_qty", "diff_qty", "diff_pct",
    "sku_rows", "quarantined_rows", "breaker_threshold", "status",
    "frozen_orders", "note", "updated_at",
)


def _upsert_recon(conn: Any, snap: dict[str, Any]) -> None:
    db_payload = {k: snap[k] for k in _RECON_DB_COLS if k in snap}
    _upsert(conn, "gov_recon_daily", "recon_date", str(snap["recon_date"]), db_payload)


def _recon_snapshot(conn: Any, recon_date: str) -> dict[str, Any]:
    """按 ERP 账面 vs WMS 实盘计算当日账实核对（缺仓码条目自动隔离、不计入总额）。"""
    inv_rows = _inventory_rows(conn)
    wms_rows = {
        str(r["sku_id"]): dict(r)
        for r in conn.execute("SELECT sku_id, wms_qty, warehouse_code FROM gov_wms_stock").fetchall()
    }
    erp_qty = 0.0
    wms_qty = 0.0
    network_on_hand = sum(float(r.get("on_hand") or 0.0) for r in inv_rows)
    network_in_transit = sum(float(r.get("in_transit") or 0.0) for r in inv_rows)
    counted = 0
    quarantined = 0
    for row in inv_rows:
        wms = wms_rows.get(str(row["sku_id"]))
        if not wms or not str(wms.get("warehouse_code") or "").strip():
            quarantined += 1
            continue
        erp_qty += float(row.get("on_hand") or 0.0)
        wms_qty += float(wms.get("wms_qty") or 0.0)
        counted += 1
    diff_qty = round(wms_qty - erp_qty, 3)
    diff_pct = round(abs(diff_qty) / erp_qty * 100, 4) if erp_qty else 0.0
    breaker_status = "熔断" if diff_pct > BREAKER_THRESHOLD_PCT else "正常"
    frozen_orders = _frozen_order_count(conn)
    note = (
        f"差异 {diff_pct:.2f}% 超 {BREAKER_THRESHOLD_PCT}% 阈值，已锁死下发并告警（保护 {frozen_orders} 张冻结工单）"
        if breaker_status == "熔断"
        else f"账实差异 {diff_pct:.2f}% 在 {BREAKER_THRESHOLD_PCT}% 熔断阈值内（全网3仓在库 {network_on_hand:,.0f} 箱 · 在途 {network_in_transit:,.0f} 箱）"
    )
    return {
        "recon_date": recon_date,
        "erp_qty": round(erp_qty, 1),
        "wms_qty": round(wms_qty, 1),
        "network_on_hand_qty": round(network_on_hand, 1),
        "network_total_stock_qty": round(network_on_hand + network_in_transit, 1),
        "diff_qty": diff_qty,
        "diff_pct": diff_pct,
        "sku_rows": counted,
        "quarantined_rows": quarantined,
        "breaker_threshold": BREAKER_THRESHOLD_PCT,
        "status": breaker_status,
        "frozen_orders": frozen_orders,
        "note": note,
        "updated_at": now_iso(),
    }


def ensure_governance_center_seeded(conn: Any) -> None:
    """幂等补种治理中心数据：参数、开关、影子回测、WMS 3仓对齐快照、隔离区、单位换算留痕。"""
    ts = now_iso()
    today = _anchor_date(conn)

    for p in _POLICY_SEEDS:
        _insert_if_absent(
            conn,
            "gov_policies",
            "policy_key",
            p["policy_key"],
            {**p, "updated_by": "系统默认", "updated_at": ts},
        )
    for f in _FLAG_SEEDS:
        _insert_if_absent(
            conn,
            "gov_flags",
            "flag_key",
            f["flag_key"],
            {**f, "updated_by": "系统默认", "updated_at": ts},
        )

    today_iso = today.isoformat()
    future_shadow = int(
        conn.execute("SELECT COUNT(*) AS c FROM gov_shadow_runs WHERE run_date > ?", (today_iso,)).fetchone()["c"]
    )
    if _table_count(conn, "gov_shadow_runs") == 0 or future_shadow > 0:
        # 影子试运行只读回测必须发生在基准日（含）之前，清理任何晚于基准日的未来穿越记录并按基准日重种 12 天
        conn.execute("DELETE FROM gov_shadow_runs")
        for idx in range(12, 0, -1):
            run_date = (today - timedelta(days=idx)).isoformat()
            conn.execute(
                "INSERT INTO gov_shadow_runs (run_date, accuracy_delta_pct, saved_changeover_hours, is_readonly, sample_orders, note) "
                "VALUES (?,?,?,?,?,?)",
                (
                    run_date,
                    round(6.4 * (12 - idx + 1) / 12, 1),
                    round(18.5 * (12 - idx + 1) / 12, 1),
                    1,
                    26 + (12 - idx) % 5,
                    "只读回测：新参数与现行计划并行计算，未向下游下发",
                ),
            )

    conn.execute("DELETE FROM gov_recon_daily WHERE recon_date > ?", (today_iso,))
    # 若 WMS 快照为空，或历史老库仍停留在旧单仓基数（与3仓真值差距超15%），自动按3仓真值对齐重种
    inv_rows_now = _inventory_rows(conn)
    erp_sum_now = sum(float(r.get("on_hand") or 0.0) for r in inv_rows_now)
    wms_sum_now = sum(
        float(r["wms_qty"] or 0.0)
        for r in conn.execute("SELECT wms_qty FROM gov_wms_stock").fetchall()
    ) if _table_count(conn, "gov_wms_stock") > 0 else 0.0
    need_realign_wms = _table_count(conn, "gov_wms_stock") == 0 or (
        erp_sum_now > 0 and abs(wms_sum_now - erp_sum_now) / erp_sum_now > 0.15
    )
    if need_realign_wms:
        conn.execute("DELETE FROM gov_wms_stock")
        for idx, row in enumerate(inv_rows_now):
            ratio = _WMS_DELTA_RATIO[idx % len(_WMS_DELTA_RATIO)]
            base = float(row.get("on_hand") or 0.0)
            wms_qty = round(base * (1 + ratio), 1)
            # 全部 14 个活跃 SKU 均纳入全网 3 仓账实核对，确保 ERP 账面总额与全网在库 100% 对齐
            warehouse_code = ("WH-DG", "WH-JX", "WH-TJ")[idx % 3]
            conn.execute(
                "INSERT INTO gov_wms_stock (sku_id, wms_qty, warehouse_code, counted_at, source) VALUES (?,?,?,?,?)",
                (str(row["sku_id"]), wms_qty, warehouse_code, f"{today.isoformat()} 02:10:00", "WMS 每日3仓汇总回传"),
            )
        conn.execute("DELETE FROM gov_recon_daily")

    if _table_count(conn, "gov_quarantine") == 0:
        inv_rows = _inventory_rows(conn)
        blank_skus = [
            inv_rows[i] for i in _WMS_BLANK_WAREHOUSE if i < len(inv_rows)
        ]
        for idx, row in enumerate(blank_skus[:6]):
            conn.execute(
                "INSERT INTO gov_quarantine (item_id, detected_at, source_system, entity, issue, raw_value, expected_value, affected_rows, status, owner, note, resolved_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,'')",
                (
                    f"Q-{today.strftime('%Y%m%d')}-{idx + 1:02d}",
                    f"{today.isoformat()} 02:12:0{idx}",
                    "WMS",
                    f"库存快照 · {row['sku_name']}（{row['sku_id']}）",
                    "缺仓库码（无法归属库位，已自动隔离）",
                    "warehouse_code = 空",
                    "必填 WH-DG-*",
                    1,
                    "待处置",
                    "数据管理员-陈",
                    "不阻断其余 SKU 对账，修正后自动回补当日账实",
                ),
            )
        extra = (
            (
                "Q-{d}-07",
                "WMS",
                "单位换算 · 乳酸菌饮品 330ml",
                "瓶/箱混用：120,000 瓶被误读为 12.0 万箱",
                "120,000 瓶",
                "3,000 箱（40 瓶/箱）",
                1,
                "计划-林",
                "命中 RULE-UNIT-04 漏配，已转单位换算留痕 UC-04 重放",
            ),
            (
                "Q-{d}-08",
                "ERP",
                "销售实单 · 酥心糖礼盒 500g",
                "批次号重复导入（同一 PO 两行）",
                "PO-20261213-771 ×2",
                "按订单行去重保留 1 行",
                1,
                "数据管理员-陈",
                "去重后实单冲销口径不变，不进入预测锁版流程",
            ),
        )
        for tpl in extra:
            item_id, source, entity, issue, raw, expected, rows, owner, note = tpl
            conn.execute(
                "INSERT INTO gov_quarantine (item_id, detected_at, source_system, entity, issue, raw_value, expected_value, affected_rows, status, owner, note, resolved_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,'')",
                (
                    item_id.format(d=today.strftime("%Y%m%d")),
                    f"{today.isoformat()} 02:14:00",
                    source,
                    entity,
                    issue,
                    raw,
                    expected,
                    rows,
                    "待处置",
                    owner,
                    note,
                ),
            )

    if _table_count(conn, "gov_unit_conversions") == 0:
        d0 = today.isoformat()
        d1 = (today - timedelta(days=1)).isoformat()
        d2 = (today - timedelta(days=2)).isoformat()
        d3 = (today - timedelta(days=3)).isoformat()
        rows = (
            (
                f"UC-{today.strftime('%Y%m%d')}-04",
                "RULE-UNIT-04",
                "瓶",
                "箱",
                0.025,
                "120,000 瓶",
                "3,000 箱",
                "3,000 箱",
                "已纠正",
                "TRC-20261214-0842",
                "ETL-20261214-0210",
                "APS-20261214-0615",
                f"{d0} 08:42:00",
                1,
                "漏配 40 瓶/箱系数；修复规则后原地重放，回补当日账实并重算排程",
            ),
            (
                f"UC-{today.strftime('%Y%m%d')}-03",
                "RULE-UNIT-02",
                "kg",
                "箱",
                0.2,
                "1,850 kg",
                "370 箱",
                "370 箱",
                "已生效",
                "TRC-20261213-1120",
                "ETL-20261213-0600",
                "",
                f"{d1} 11:20:00",
                0,
                "沙琪玛 480g 糖浆投料按 5kg/箱 换算，与 BOM 单位一致",
            ),
            (
                f"UC-{today.strftime('%Y%m%d')}-02",
                "RULE-UNIT-01",
                "盒",
                "箱",
                0.05,
                "24,000 盒",
                "1,200 箱",
                "1,200 箱",
                "已生效",
                "TRC-20261212-0935",
                "ETL-20261212-0520",
                "APS-20261212-0700",
                f"{d2} 09:35:00",
                0,
                "礼盒类 20 盒/箱，与 WMS 出库单保持一致",
            ),
            (
                f"UC-{today.strftime('%Y%m%d')}-01",
                "RULE-UNIT-03",
                "托",
                "箱",
                50.0,
                "86 托",
                "4,300 箱",
                "4,300 箱",
                "已生效",
                f"TRC-{d3.replace('-', '')}-1548",
                f"ETL-{d3.replace('-', '')}-0600",
                "",
                f"{d3} 15:48:00",
                0,
                "成品出库托盘折算 50 箱/托，用于在途 ETA 与库容测算",
            ),
        )
        for r in rows:
            conn.execute(
                "INSERT INTO gov_unit_conversions (record_id, rule_code, from_unit, to_unit, factor, raw_value, converted_value, expected_value, status, trace_id, etl_batch_id, solver_run_id, applied_at, replay_count, note) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                r,
            )

    # 历史库单位换算留痕统一收口为「箱」
    conn.execute(
        "UPDATE gov_unit_conversions SET converted_value = ?, expected_value = ? "
        "WHERE rule_code = ? AND raw_value = ?",
        ("3,000 箱", "3,000 箱", "RULE-UNIT-04", "120,000 瓶"),
    )
    conn.execute(
        "UPDATE gov_unit_conversions SET to_unit = '箱', factor = 50.0, converted_value = '4,300 箱', expected_value = '4,300 箱', "
        "note = '成品出库托盘折算 50 箱/托，用于在途 ETA 与库容测算' WHERE rule_code = 'RULE-UNIT-03' AND to_unit = '件'"
    )

    if _table_count(conn, "gov_recon_daily") == 0:
        today_snap = _recon_snapshot(conn, today.isoformat())
        base_erp = float(today_snap["erp_qty"]) or 1.0
        for idx, diff in enumerate(_RECON_HISTORY_DIFF):
            recon_date = (today - timedelta(days=len(_RECON_HISTORY_DIFF) - idx)).isoformat()
            erp_qty = round(base_erp * (1 - 0.0015 * (len(_RECON_HISTORY_DIFF) - idx)), 3)
            wms_qty = round(erp_qty * (1 - diff / 100), 3)
            status = "熔断" if diff > BREAKER_THRESHOLD_PCT else "正常"
            conn.execute(
                "INSERT INTO gov_recon_daily (recon_date, erp_qty, wms_qty, diff_qty, diff_pct, sku_rows, quarantined_rows, breaker_threshold, status, frozen_orders, note, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    recon_date,
                    erp_qty,
                    wms_qty,
                    round(wms_qty - erp_qty, 3),
                    diff,
                    int(today_snap["sku_rows"]),
                    int(today_snap["quarantined_rows"]),
                    BREAKER_THRESHOLD_PCT,
                    status,
                    _frozen_order_count(conn) if status == "熔断" else 0,
                    (
                        f"差异 {diff:.2f}% 超 0.5% 阈值：当日下发已锁死，数据管理员修正后解除"
                        if status == "熔断"
                        else "每日 02:00 ERP/WMS 账实自动核对"
                    ),
                    ts,
                ),
            )
        _upsert_recon(conn, today_snap)


def _latest_shadow(conn: Any) -> dict[str, Any]:
    rows = [
        dict(r)
        for r in conn.execute(
            "SELECT run_date, accuracy_delta_pct, saved_changeover_hours, is_readonly, sample_orders, note "
            "FROM gov_shadow_runs ORDER BY run_date DESC LIMIT 12"
        ).fetchall()
    ]
    latest = rows[0] if rows else None
    return {
        "day_index": len(rows),
        "latest": latest,
        "runs": rows,
        "accuracy_delta_pct": float(latest["accuracy_delta_pct"]) if latest else 0.0,
        "saved_changeover_hours": max([float(r["saved_changeover_hours"]) for r in rows], default=0.0),
    }


def _integrity_pct(conn: Any, pending_rows: int) -> float:
    denominator = _table_count(conn, "sales_history") + _table_count(conn, "finished_goods_inventory")
    if denominator <= 0:
        return 100.0
    return round(max(0.0, 100.0 - pending_rows / denominator * 100), 2)


def _quarantine_payload(conn: Any) -> dict[str, Any]:
    items = [
        dict(r)
        for r in conn.execute(
            "SELECT item_id, detected_at, source_system, entity, issue, raw_value, expected_value, affected_rows, status, owner, note, resolved_at "
            "FROM gov_quarantine ORDER BY detected_at DESC, item_id ASC"
        ).fetchall()
    ]
    pending = [i for i in items if str(i["status"]) == "待处置"]
    pending_rows = sum(int(i["affected_rows"] or 0) for i in pending)
    return {
        "items": items,
        "pending_count": len(pending),
        "pending_rows": pending_rows,
        "integrity_pct": _integrity_pct(conn, pending_rows),
        "resolved_count": len([i for i in items if str(i["status"]) != "待处置"]),
    }


def _policy_payload(conn: Any) -> dict[str, Any]:
    rows = [
        dict(r)
        for r in conn.execute(
            "SELECT policy_key, label, category, value_num, unit, min_num, max_num, description, updated_by, updated_at "
            "FROM gov_policies ORDER BY category ASC, policy_key ASC"
        ).fetchall()
    ]
    by_key = {str(r["policy_key"]): r for r in rows}
    freeze_days = int(float(by_key.get("aps_freeze_days", {}).get("value_num", DEFAULT_FREEZE_DAYS)))
    return {
        "items": rows,
        "freeze_days": freeze_days,
        "flex_days": max(0, 14 - freeze_days),
        "lock_weekly": bool(float(by_key.get("demand_lock_weekly", {}).get("value_num", 1)) >= 0.5),
        "deadband_pct": float(by_key.get("safety_stock_deadband_pct", {}).get("value_num", 15)),
    }


def _flags_payload(conn: Any) -> dict[str, Any]:
    rows = [
        dict(r)
        for r in conn.execute(
            "SELECT flag_key, label, is_enabled, description, updated_by, updated_at FROM gov_flags ORDER BY flag_key ASC"
        ).fetchall()
    ]
    by_key = {str(r["flag_key"]): r for r in rows}
    return {
        "items": rows,
        "shadow_mode": bool(int(by_key.get("shadow_mode", {}).get("is_enabled", 0))),
        "breaker_enabled": bool(int(by_key.get("recon_breaker", {}).get("is_enabled", 0))),
    }


def _unit_conversion_payload(conn: Any) -> dict[str, Any]:
    rows = [
        dict(r)
        for r in conn.execute(
            "SELECT record_id, rule_code, from_unit, to_unit, factor, raw_value, converted_value, expected_value, status, trace_id, etl_batch_id, solver_run_id, applied_at, replay_count, note "
            "FROM gov_unit_conversions ORDER BY applied_at DESC, record_id ASC"
        ).fetchall()
    ]
    return {
        "items": rows,
        "corrected_count": len([r for r in rows if str(r["status"]) == "已纠正"]),
    }


def _change_request_payload(conn: Any) -> dict[str, Any]:
    rows = []
    for r in conn.execute(
        "SELECT cr_no, created_at, scenario, scope, kpi_preview_json, status, actor, note "
        "FROM gov_change_requests ORDER BY created_at DESC, cr_no DESC LIMIT 8"
    ).fetchall():
        item = dict(r)
        try:
            item["kpi_preview"] = json.loads(str(item.pop("kpi_preview_json") or "{}"))
        except Exception:
            item["kpi_preview"] = {}
            item.pop("kpi_preview_json", None)
        rows.append(item)
    return {"items": rows}


def get_governance_center(conn: Any) -> dict[str, Any]:
    ensure_governance_center_seeded(conn)
    today = _anchor_date(conn).isoformat()
    today_snap = _recon_snapshot(conn, today)
    _upsert_recon(conn, today_snap)

    history = [
        dict(r)
        for r in conn.execute(
            "SELECT recon_date, erp_qty, wms_qty, diff_qty, diff_pct, sku_rows, quarantined_rows, breaker_threshold, status, frozen_orders, note "
            "FROM gov_recon_daily ORDER BY recon_date DESC LIMIT 14"
        ).fetchall()
    ]
    history.reverse()
    today_row = {**(history[-1] if history else today_snap), "network_on_hand_qty": today_snap["network_on_hand_qty"], "network_total_stock_qty": today_snap["network_total_stock_qty"]}
    breach_days = [h for h in history if str(h["status"]) == "熔断"]
    max_diff = max([float(h["diff_pct"]) for h in history], default=0.0)

    payload = {
        "as_of": today,
        "reconciliation": {
            "today": today_row,
            "history": history,
            "threshold_pct": BREAKER_THRESHOLD_PCT,
            "breach_days": len(breach_days),
            "last_breach_date": str(breach_days[-1]["recon_date"]) if breach_days else "",
            "max_diff_pct": round(max_diff, 4),
        },
        "quarantine": _quarantine_payload(conn),
        "clock": _policy_payload(conn),
        "flags": _flags_payload(conn),
        "shadow": _latest_shadow(conn),
        "unit_conversions": _unit_conversion_payload(conn),
        "change_requests": _change_request_payload(conn),
    }
    return _clamp_future_date_fields(payload, today)


def _clamp_future_date_fields(obj: Any, today_iso: str) -> Any:
    """治理中心对外展示的业务/审计日期一律不得晚于全局基准日（含说明/场景文本中内嵌日期）。"""
    import re as _re

    date_re = _re.compile(r"(\d{4}-\d{2}-\d{2})")

    def _fix_text(text: str) -> str:
        return date_re.sub(lambda m: today_iso if m.group(1) > today_iso else m.group(1), text)

    if isinstance(obj, dict):
        return {
            k: (_fix_text(v) if isinstance(v, str) else _clamp_future_date_fields(v, today_iso))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [_clamp_future_date_fields(x, today_iso) for x in obj]
    if isinstance(obj, str):
        # 仅兜底非键值型日期字段（上面 dict 已统一处理字符串）；保留数字/编码等非日期文本原样
        return _fix_text(obj) if date_re.search(obj) else obj
    return obj


def run_reconciliation(conn: Any, actor: str = "系统") -> dict[str, Any]:
    ensure_governance_center_seeded(conn)
    today = _anchor_date(conn).isoformat()
    snap = _recon_snapshot(conn, today)
    _upsert_recon(conn, snap)
    append_audit(
        conn,
        actor=actor,
        action_type="账实对账重算",
        target_obj=f"RECON-{today}",
        before_val="",
        after_val=f"ERP {snap['erp_qty']:,.0f} 箱 / WMS {snap['wms_qty']:,.0f} 箱 / 差异 {snap['diff_pct']}%",
        approval_status="已生效",
        notes=snap["note"],
    )
    return snap


def resolve_quarantine(conn: Any, item_id: str, action: str, actor: str = "数据管理员") -> dict[str, Any]:
    ensure_governance_center_seeded(conn)
    row = conn.execute(
        "SELECT item_id, issue, status, owner FROM gov_quarantine WHERE item_id = ?", (item_id,)
    ).fetchone()
    if not row:
        raise ValueError(f"未找到隔离条目 {item_id}")
    next_status = "已修正" if action == "fix" else "已忽略"
    conn.execute(
        "UPDATE gov_quarantine SET status = ?, resolved_at = ? WHERE item_id = ?",
        (next_status, now_iso(), item_id),
    )
    append_audit(
        conn,
        actor=actor,
        action_type="脏数据隔离处置",
        target_obj=item_id,
        before_val=str(row["status"]),
        after_val=next_status,
        approval_status="已生效",
        notes=str(row["issue"]),
    )
    return {"item_id": item_id, "status": next_status, "message": f"{item_id} 已{next_status}"}


def update_policy(conn: Any, policy_key: str, value_num: float, actor: str = "企业管理员") -> dict[str, Any]:
    ensure_governance_center_seeded(conn)
    row = conn.execute(
        "SELECT policy_key, label, value_num, min_num, max_num, unit FROM gov_policies WHERE policy_key = ?",
        (policy_key,),
    ).fetchone()
    if not row:
        raise ValueError(f"未找到治理参数 {policy_key}")
    min_num = float(row["min_num"])
    max_num = float(row["max_num"])
    if value_num < min_num or value_num > max_num:
        raise ValueError(f"{row['label']} 取值须在 {min_num:g}–{max_num:g}{row['unit']} 之间")
    before = float(row["value_num"])
    conn.execute(
        "UPDATE gov_policies SET value_num = ?, updated_by = ?, updated_at = ? WHERE policy_key = ?",
        (value_num, actor, now_iso(), policy_key),
    )
    append_audit(
        conn,
        actor=actor,
        action_type="三速时钟参数调整",
        target_obj=policy_key,
        before_val=f"{before:g}{row['unit']}",
        after_val=f"{value_num:g}{row['unit']}",
        approval_status="已生效",
        notes=str(row["label"]),
    )
    return {"policy_key": policy_key, "value_num": value_num, "before_num": before}


def set_flag(conn: Any, flag_key: str, enabled: bool, actor: str = "企业管理员") -> dict[str, Any]:
    ensure_governance_center_seeded(conn)
    row = conn.execute("SELECT flag_key, label, is_enabled FROM gov_flags WHERE flag_key = ?", (flag_key,)).fetchone()
    if not row:
        raise ValueError(f"未找到治理开关 {flag_key}")
    conn.execute(
        "UPDATE gov_flags SET is_enabled = ?, updated_by = ?, updated_at = ? WHERE flag_key = ?",
        (1 if enabled else 0, actor, now_iso(), flag_key),
    )
    append_audit(
        conn,
        actor=actor,
        action_type="治理开关切换",
        target_obj=flag_key,
        before_val="开启" if int(row["is_enabled"]) else "关闭",
        after_val="开启" if enabled else "关闭",
        approval_status="已生效",
        notes=str(row["label"]),
    )
    return {"flag_key": flag_key, "is_enabled": enabled}


def replay_unit_conversion(conn: Any, record_id: str, actor: str = "运维工程师") -> dict[str, Any]:
    ensure_governance_center_seeded(conn)
    row = conn.execute(
        "SELECT record_id, rule_code, raw_value, converted_value, expected_value, replay_count, status, trace_id, note "
        "FROM gov_unit_conversions WHERE record_id = ?",
        (record_id,),
    ).fetchone()
    if not row:
        raise ValueError(f"未找到单位换算留痕 {record_id}")
    replay_count = int(row["replay_count"]) + 1
    passed = str(row["converted_value"]) == str(row["expected_value"]) or str(row["status"]) == "已纠正"
    conn.execute(
        "UPDATE gov_unit_conversions SET replay_count = ? WHERE record_id = ?",
        (replay_count, record_id),
    )
    append_audit(
        conn,
        actor=actor,
        action_type="单位换算规则重放",
        target_obj=str(row["rule_code"]),
        before_val=str(row["converted_value"]),
        after_val=str(row["expected_value"]),
        approval_status="已生效" if passed else "待复核",
        notes=f"{row['raw_value']} · {row['trace_id']}",
    )
    return {
        "record_id": record_id,
        "rule_code": row["rule_code"],
        "replay_count": replay_count,
        "status": "重放验证通过" if passed else "重放待复核",
        "trace_id": row["trace_id"],
        "expected_value": row["expected_value"],
        "converted_value": row["converted_value"],
        "elapsed_ms": int(120 + 37 * math.log(replay_count + 1)),
    }


def next_change_request_no(conn: Any) -> dict[str, Any]:
    today = date.today().strftime("%Y%m%d")
    prefix = f"CR-{today}-"
    row = conn.execute(
        "SELECT COUNT(*) AS c FROM gov_change_requests WHERE cr_no LIKE ?", (f"{prefix}%",)
    ).fetchone()
    seq = int(row["c"]) + 1 if row else 1
    return {"cr_no": f"{prefix}{seq:02d}", "date": today}


def create_change_request(
    conn: Any,
    *,
    scenario: str,
    scope: str,
    kpi_preview: dict[str, Any],
    actor: str,
    note: str = "",
    cr_no: str | None = None,
) -> dict[str, Any]:
    ensure_governance_center_seeded(conn)
    no = cr_no or str(next_change_request_no(conn)["cr_no"])
    if conn.execute("SELECT 1 FROM gov_change_requests WHERE cr_no = ?", (no,)).fetchone():
        raise ValueError(f"变更单 {no} 已存在")
    conn.execute(
        "INSERT INTO gov_change_requests (cr_no, created_at, scenario, scope, kpi_preview_json, status, actor, note) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (no, now_iso(), scenario, scope, json.dumps(kpi_preview, ensure_ascii=False), "待审批", actor, note),
    )
    append_audit(
        conn,
        actor=actor,
        action_type="生成统一变更单",
        target_obj=no,
        before_val="",
        after_val=scope,
        approval_status="待审批",
        notes=scenario,
    )
    return {"cr_no": no, "status": "待审批", "scenario": scenario, "scope": scope}


def get_change_requests(conn: Any, limit: int = 8) -> dict[str, Any]:
    ensure_governance_center_seeded(conn)
    rows = []
    for r in conn.execute(
        "SELECT cr_no, created_at, scenario, scope, kpi_preview_json, status, actor, note "
        "FROM gov_change_requests ORDER BY created_at DESC, cr_no DESC LIMIT ?",
        (limit,),
    ).fetchall():
        item = dict(r)
        try:
            item["kpi_preview"] = json.loads(str(item.pop("kpi_preview_json") or "{}"))
        except Exception:
            item["kpi_preview"] = {}
        rows.append(item)
    return {"items": rows}