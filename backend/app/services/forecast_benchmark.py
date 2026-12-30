"""Real out-of-sample rolling backtest benchmark: Active Model vs Naive 4-Week Moving Average."""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from typing import Any

import numpy as np

from backend.app.services.forecasting_models import (
    _forecast_with_model,
    _predict_naive,
)


def compute_out_of_sample_benchmark(
    conn: sqlite3.Connection,
    *,
    factory: str | None = None,
    holdout_weeks: int = 4,
    min_history_weeks: int = 8,
) -> dict[str, Any]:
    """基于 sales_history 对活跃 SKU 执行真实留出回测（绝不虚构精度数字）。"""
    fac = (factory or "all").strip() or "all"
    rows = conn.execute(
        """
        SELECT h.sku_id, h.week_start,
               SUM(CASE WHEN h.actual_qty IS NOT NULL AND h.actual_qty > 0 THEN h.actual_qty ELSE 0 END) AS qty
        FROM sales_history h
        JOIN skus s ON s.sku_id = h.sku_id
        WHERE h.is_duplicate = '否'
          AND s.status != '停产'
          AND (? = 'all' OR s.factory_code = ?)
        GROUP BY h.sku_id, h.week_start
        ORDER BY h.sku_id, h.week_start
        """,
        (fac, fac),
    ).fetchall()

    series_by_sku: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        q = float(r["qty"] or 0.0)
        if q > 0:
            series_by_sku[str(r["sku_id"])].append(q)

    sel_map = {
        str(r["sku_id"]): str(r["selected_model"] or "Holt-Winters")
        for r in conn.execute("SELECT sku_id, selected_model FROM sku_model_selection").fetchall()
    }

    total_actual = 0.0
    total_model_err = 0.0
    total_naive_err = 0.0
    sku_count = 0

    for sid, vals in series_by_sku.items():
        if len(vals) < max(min_history_weeks, holdout_weeks + 4):
            continue
        arr = np.asarray(vals, dtype=float)
        train = arr[:-holdout_weeks]
        test = arr[-holdout_weeks:]
        if float(np.sum(np.abs(test))) < 1e-6:
            continue
        model_name = sel_map.get(sid, "Holt-Winters")
        if model_name in ("", "—", "-", "None", "停产置零"):
            model_name = "Holt-Winters"
        try:
            pred_model = _forecast_with_model(train, model_name, holdout_weeks, [])
        except Exception:
            pred_model = _forecast_with_model(train, "Holt-Winters", holdout_weeks, [])
        pred_naive = _predict_naive(train, holdout_weeks)

        total_actual += float(np.sum(np.abs(test)))
        total_model_err += float(np.sum(np.abs(test - pred_model)))
        total_naive_err += float(np.sum(np.abs(test - pred_naive)))
        sku_count += 1

    if sku_count == 0 or total_actual < 1e-6:
        return {
            "has_backtest": False,
            "model_wape_pct": None,
            "naive_wape_pct": None,
            "improvement_pp": None,
            "sku_count": 0,
            "holdout_weeks": holdout_weeks,
            "method_label": f"近{holdout_weeks}周滚动留出回测（历史样本不足）",
        }

    model_wape = round((total_model_err / total_actual) * 100.0, 1)
    naive_wape = round((total_naive_err / total_actual) * 100.0, 1)
    return {
        "has_backtest": True,
        "model_wape_pct": model_wape,
        "naive_wape_pct": naive_wape,
        "improvement_pp": round(naive_wape - model_wape, 1),
        "sku_count": sku_count,
        "holdout_weeks": holdout_weeks,
        "method_label": f"近{holdout_weeks}周滚动留出回测（AI 模型 vs 4周移动平均基线）",
    }
