"""数据清洗引擎：受规则知识库 (KB-001~KB-007) 驱动的确定性 7 类清洗规则。"""

from __future__ import annotations

import math
import sqlite3
from collections import defaultdict
from typing import Any

import numpy as np

from backend.app.db.connection import append_audit, now_iso
from backend.app.db.repositories import demand_forecast_repo


def _active_rules(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT rule_id FROM knowledge_rules WHERE status IN ('生效', '已调整')"
    ).fetchall()
    return {str(r["rule_id"]) for r in rows}


def restored_demand_qty(actual_qty: Any, stockout_days: Any, fallback_median: float = 0.0) -> float:
    """确定性缺货需求还原公式：1~6 天按可售比例放大（封顶 1.85x）；整周断货（so>=7 或 val==0 且 so>0）用历史中位值还原 (#017)。"""
    if actual_qty is None:
        return round(max(0.0, float(fallback_median or 0.0)), 1)
    try:
        val = max(0.0, float(actual_qty))
        so = max(0, min(7, int(float(stockout_days or 0))))
    except (TypeError, ValueError):
        return 0.0
    if so <= 0:
        return round(val, 1)
    if so >= 7 or val <= 0.0:
        base_med = max(0.0, float(fallback_median or 0.0))
        return round(base_med if base_med > 0.0 else val, 1)
    return round(val * min(1.85, 1.0 / max(0.25, 1.0 - so / 7.0)), 1)


def backfill_uncensored_qty(conn: sqlite3.Connection, *, only_ids: list[int] | None = None) -> int:
    """把缺货还原后的标准需求值持久化回写 sales_history.uncensored_qty，保证下游预测/审计可直接追溯。"""
    if only_ids:
        placeholders = ",".join(["?"] * len(only_ids))
        rows = conn.execute(
            f"SELECT id, sku_id, actual_qty, stockout_days FROM sales_history WHERE id IN ({placeholders})",
            tuple(int(x) for x in only_ids),
        ).fetchall()
    else:
        rows = conn.execute("SELECT id, sku_id, actual_qty, stockout_days FROM sales_history").fetchall()
    changed = 0
    from backend.app.db.adapter import get_table_columns
    med_rows = conn.execute(
        "SELECT sku_id, actual_qty FROM sales_history WHERE COALESCE(stockout_days, 0) = 0 AND actual_qty > 0 ORDER BY sku_id, actual_qty"
    ).fetchall() if "sku_id" in get_table_columns(conn, "sales_history") else []
    _by_sku: dict[str, list[float]] = {}
    for mr in med_rows:
        _by_sku.setdefault(str(mr["sku_id"]), []).append(float(mr["actual_qty"]))
    _sku_med: dict[str, float] = {k: v[len(v) // 2] for k, v in _by_sku.items() if v}
    for r in rows:
        _fb = _sku_med.get(str(r["sku_id"]), 0.0) if "sku_id" in r.keys() else 0.0
        restored = restored_demand_qty(r["actual_qty"], r["stockout_days"], fallback_median=_fb)
        cur = conn.execute("SELECT uncensored_qty FROM sales_history WHERE id = ?", (int(r["id"]),)).fetchone()
        if cur is None or cur["uncensored_qty"] is None or abs(float(cur["uncensored_qty"] or 0.0) - restored) > 1e-6:
            demand_forecast_repo.update_sales_history_by_id(
                conn, int(r["id"]), {"uncensored_qty": restored}
            )
            changed += 1
    return changed


def run_cleaning_pipeline(
    conn: sqlite3.Connection,
    batch_id: str,
    *,
    actor: str = "系统",
) -> dict[str, Any]:
    """按知识库生效规则扫描 sales_history，执行去重、断货标记、3σ平滑、缺失/负值/单位检查并写清洗日志。"""
    active = _active_rules(conn)
    # 转 dict：标重去重后可同步更新内存 r["is_duplicate"]，避免重复行污染 3σ 平滑样本
    rows = [dict(r) for r in conn.execute("SELECT * FROM sales_history ORDER BY week_start, sku_id, channel, id").fetchall()]
    ts = now_iso()

    stats = {
        "total_rows": len(rows),
        "duplicates": 0,
        "stockout_zero": 0,
        "outliers_smoothed": 0,
        "missing_marked": 0,
        "negative_flagged": 0,
        "unit_converted": 0,
    }
    new_logs: list[tuple[Any, ...]] = []

    # 1) 重复单据去重（KB-001）
    seen_keys: set[tuple[str, str, str, float | None]] = set()
    if "KB-001" in active:
        for r in rows:
            key = (str(r["week_start"]), str(r["sku_id"]), str(r["channel"]), r["raw_qty"])
            if r["is_duplicate"] == "是" or (r["raw_qty"] is not None and key in seen_keys):
                stats["duplicates"] += 1
                if r["is_duplicate"] != "是":
                    demand_forecast_repo.update_sales_history_by_id(
                        conn, int(r["id"]), {"is_duplicate": "是", "quality_flag": "重复单据"}
                    )
                    r["is_duplicate"] = "是"
                    new_logs.append((
                        batch_id, "去重", f"{r['sku_id']} / {r['week_start']}", "KB-001 重复单据去重",
                        1, str(r["raw_qty"]), "0", "0", "已处理", ts, "自动检测重复行",
                    ))
            else:
                seen_keys.add(key)

    # 2) 按 SKU 计算正常历史均值与标准差（排除重复、空值、断货零值与负值），供 3σ 平滑（KB-004）
    sku_vals: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        if r["is_duplicate"] == "是" or r["raw_qty"] is None:
            continue
        val = float(r["raw_qty"])
        if val > 0 and int(r["stockout_days"] or 0) < 5:
            sku_vals[str(r["sku_id"])].append(val)

    sku_bounds: dict[str, tuple[float, float]] = {}
    for sku_id, vals in sku_vals.items():
        if len(vals) >= 4:
            arr = np.asarray(vals, dtype=float)
            mean = float(np.mean(arr))
            std = float(np.std(arr, ddof=1))
            if std > 1e-6:
                sku_bounds[sku_id] = (mean, mean + 3.0 * std)

    for r in rows:
        if r["is_duplicate"] == "是":
            continue
        rid = int(r["id"])
        sku_id = str(r["sku_id"])
        raw = r["raw_qty"]
        stockout_days = int(r["stockout_days"] or 0)

        # KB-003 缺失值不插补
        if raw is None:
            stats["missing_marked"] += 1
            if "KB-003" in active and r["quality_flag"] == "正常":
                demand_forecast_repo.update_sales_history_by_id(
                    conn, int(rid), {"quality_flag": "缺失", "actual_qty": None}
                )
            continue

        val = float(raw)
        # KB-005 负值销量清洗：仅在 KB-005 生效时归零 actual_qty；raw_qty 必须保留原始负值留痕，绝不覆写为 0
        if val < 0:
            stats["negative_flagged"] += 1
            # KB-005 停用：负值行原样隔离，不得改写 actual_qty / raw_qty
            if "KB-005" not in active:
                continue
            note = str(r["anomaly_note"] or "").strip()
            trail = f"KB-005 负值归零清洗：原始 actual_qty={val:g} 箱已归零并退出训练口径（raw_qty 保留原始负值留痕）"
            if "负值归零清洗" not in note:
                note = (note + "；" + trail) if note else trail
            demand_forecast_repo.zero_out_negative_sales_row(
                conn, int(rid), clean_adj=round(0.0 - val, 2), anomaly_note=note
            )
            new_logs.append((
                batch_id, "负值归零清洗", f"{sku_id} / {r['week_start']}", "KB-005 负值销量处理",
                1, str(val), "0", "0", "已清洗", ts, "退货大于销售，负值归零且不参与训练，原值留痕",
            ))
            continue

        # KB-002 断货零销量标记
        if stockout_days >= 5 and val == 0:
            stats["stockout_zero"] += 1
            if "KB-002" in active and r["quality_flag"] == "正常":
                demand_forecast_repo.update_sales_history_by_id(
                    conn, int(rid), {"quality_flag": "断货零销量"}
                )
            continue

        # KB-004 3σ 异常尖峰平滑（保留原始值，写入 clean_adj）
        if "KB-004" in active and sku_id in sku_bounds and float(r["clean_adj"] or 0) == 0:
            _mean, upper = sku_bounds[sku_id]
            if val > upper and math.isfinite(upper):
                smoothed = round(upper, 1)
                adj = round(smoothed - val, 1)
                demand_forecast_repo.update_sales_history_by_id(
                    conn, int(rid), {"clean_adj": adj, "actual_qty": smoothed, "quality_flag": "异常尖峰已平滑"}
                )
                stats["outliers_smoothed"] += 1
                new_logs.append((
                    batch_id, "异常值", f"{sku_id} / {r['week_start']}", "KB-004 3σ 尖峰平滑",
                    1, str(val), str(smoothed), str(adj), "已处理", ts, "按上限平滑并保留原始值",
                ))

        if "单位" in str(r["anomaly_note"] or "") or "箱" in str(r["anomaly_note"] or ""):
            stats["unit_converted"] += 1

    for log_row in new_logs:
        demand_forecast_repo.insert_cleaning_log_row(conn, log_row)

    # 缺货还原需求落库：所有历史行持久化 uncensored_qty，供预测基线与白盒审计直接追溯
    uncensored_written = backfill_uncensored_qty(conn)
    stats["uncensored_written"] = uncensored_written

    append_audit(
        conn,
        actor=actor,
        action_type="数据清洗",
        target_obj=f"批次 {batch_id}",
        before_val=f"总计 {stats['total_rows']} 行",
        after_val=f"去重 {stats['duplicates']} / 断货 {stats['stockout_zero']} / 平滑 {stats['outliers_smoothed']} / 负值 {stats['negative_flagged']} / 缺货还原落库 {uncensored_written}",
        approval_status="已生效",
        notes=f"应用 {len(active)} 条知识库规则",
    )
    return {"batch_id": batch_id, "stats": stats, "new_log_count": len(new_logs), "uncensored_written": uncensored_written}
