"""v14.2 WP-04 护栏行为测试。

覆盖三条红线：
a) 未来数据泄漏：Global-LGBM 滚动回测折内训练，验证折尾部销量 ×100 倍后，折内预测逐点差值必须为 0.0；
b) 清洗还原幂等：同一批含断货历史连续跑 2 次 run_demand_pipeline()，还原后需求总量差值 0.0，不膨胀；
c) KB-005 负值护栏：停用 KB-005 时 actual_qty/raw_qty 均不得被清零；启用后 raw_qty 必须保留原始负值。
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

import numpy as np

from backend.app.db.connection import db_session
from backend.app.services import cleaning, forecasting


def _week_axis(n: int, start: str = "2026-01-05") -> list[str]:
    d0 = date.fromisoformat(start)
    return [(d0 + timedelta(days=7 * i)).isoformat() for i in range(n)]


def test_global_lgbm_no_future_leakage_tail_x100(monkeypatch):
    """a) 折内训练：验证折尾部 ×100 后，回测入口 Global-LGBM 对验证折逐折预测值严格相等（差值 0.0）。"""
    n = 24
    wks = _week_axis(n)
    y = np.array([8.0, 10.0, 9.0, 12.0, 11.0, 13.0, 10.0, 12.0, 14.0, 13.0,
                  15.0, 12.0, 14.0, 16.0, 13.0, 15.0, 17.0, 14.0, 16.0, 18.0,
                  15.0, 17.0, 19.0, 16.0], dtype=float)
    sku_meta = {"SKU-WP04": {"category": "饮品", "main_channel": "商超"}}
    test_h = 3

    captured: list[np.ndarray] = []
    orig_predict = forecasting._predict_global_lgbm

    def _spy_predict(booster, tr_y, te_wks, cat_id, ch_id):
        pred = orig_predict(booster, tr_y, te_wks, cat_id, ch_id)
        captured.append(np.asarray(pred, dtype=float).copy())
        return pred

    monkeypatch.setattr(forecasting, "_predict_global_lgbm", _spy_predict)

    # 回测入口 A：原始全序列
    wape_a, mae_a, *_ = forecasting._rolling_cv_backtest(
        y, wks, "Global-LGBM", [],
        global_series={"SKU-WP04": (wks, y)},
        sku_meta=sku_meta,
        folds=3,
    )
    preds_a = list(captured)
    captured.clear()

    # 回测入口 B：仅把验证折尾部（最后 test_h 个点）乘以 100 倍
    y_b = y.copy()
    y_b[-test_h:] *= 100.0
    wape_b, mae_b, *_ = forecasting._rolling_cv_backtest(
        y_b, wks, "Global-LGBM", [],
        global_series={"SKU-WP04": (wks, y_b)},
        sku_meta=sku_meta,
        folds=3,
    )
    preds_b = list(captured)

    assert np.isfinite(wape_a) and np.isfinite(mae_a)
    assert np.isfinite(wape_b) and np.isfinite(mae_b)
    assert len(preds_a) >= 2 and len(preds_a) == len(preds_b), "回测应覆盖多个滚动折"
    for idx, (pa, pb) in enumerate(zip(preds_a, preds_b)):
        assert float(np.max(np.abs(pa - pb))) == 0.0, f"第 {idx + 1} 折验证折预测被未来数据污染：{pa} vs {pb}"
    # 预测不变但验证折真实值已放大，MAE 必然显著变化，确认测试确实改到了评估标签
    assert abs(mae_a - mae_b) > 1.0


def _restored_demand_total(conn: sqlite3.Connection) -> float:
    row = conn.execute(
        """
        SELECT SUM(COALESCE(uncensored_qty, actual_qty, 0)) AS t
        FROM sales_history
        WHERE is_duplicate = '否'
          AND COALESCE(actual_qty, uncensored_qty) IS NOT NULL
          AND actual_qty >= 0
        """
    ).fetchone()
    return round(float(row["t"] or 0.0), 2)


def test_pipeline_rerun_restored_demand_idempotent():
    """b) 连续两次 run_demand_pipeline，还原后需求总量不得膨胀（差值 0.0）。"""
    with db_session() as conn:
        forecasting.run_demand_pipeline(conn, trigger_by="WP04-幂等首轮", actor="测试")
        total1 = _restored_demand_total(conn)
        forecasting.run_demand_pipeline(conn, trigger_by="WP04-幂等次轮", actor="测试")
        total2 = _restored_demand_total(conn)

    assert abs(total1 - total2) <= 1e-6, f"二次运行还原需求膨胀：{total1} -> {total2}"


def test_kb005_negative_guardrail_preserves_raw_qty():
    """c) 停用 KB-005 不清零；启用后归零 actual_qty 但 raw_qty 保留原始负值。"""
    with db_session() as conn:
        sku_id = str(conn.execute("SELECT sku_id FROM skus LIMIT 1").fetchone()["sku_id"])
        # 选用种子历史范围（截至 2026-11-30）之外的周，避免与既有出库行撞键
        wk = "2027-01-04"
        wk_end = "2027-01-10"

        conn.execute(
            """
            INSERT INTO sales_history
                (week_start, week_end, sku_id, sku_name, category, channel,
                 order_qty, raw_qty, clean_adj, actual_qty, stockout_days,
                 is_duplicate, quality_flag, anomaly_note)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (wk, wk_end, sku_id, "WP04负值护栏样例", "饮品", "线上",
             -12.0, -12.0, 0.0, -12.0, 0, "否", "正常", "WP-04 护栏测试"),
        )
        row_id = int(conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"])
        conn.commit()

        # 记录 KB-005 原始状态，测试结束还原
        kb_row = conn.execute("SELECT status FROM knowledge_rules WHERE rule_id = 'KB-005'").fetchone()
        original_status = str(kb_row["status"]) if kb_row else "生效"
        if kb_row is None:
            conn.execute(
                """
                INSERT INTO knowledge_rules (rule_id, category, description, condition, action, source, status)
                VALUES ('KB-005', '清洗', 'WP-04 护栏测试规则', '', '负值退货清洗', '测试', '生效')
                """
            )
            conn.commit()

        try:
            # 场景 1：停用 KB-005，负值行原样隔离，actual/raw 均不得被清零
            conn.execute("UPDATE knowledge_rules SET status = '停用' WHERE rule_id = 'KB-005'")
            conn.commit()
            cleaning.run_cleaning_pipeline(conn, "B-WP04-C1", actor="测试")

            row1 = conn.execute(
                "SELECT actual_qty, raw_qty FROM sales_history WHERE id = ?",
                (row_id,),
            ).fetchone()
            assert float(row1["actual_qty"]) == -12.0, "KB-005 停用后 actual_qty 被误清零"
            assert float(row1["raw_qty"]) == -12.0, "KB-005 停用后 raw_qty 被误清零"

            # 场景 2：启用 KB-005，actual_qty 归零，raw_qty 必须保留原始负值留痕
            conn.execute("UPDATE knowledge_rules SET status = '生效' WHERE rule_id = 'KB-005'")
            conn.commit()
            cleaning.run_cleaning_pipeline(conn, "B-WP04-C2", actor="测试")

            row2 = conn.execute(
                "SELECT actual_qty, raw_qty FROM sales_history WHERE id = ?",
                (row_id,),
            ).fetchone()
            assert float(row2["actual_qty"]) == 0.0, "KB-005 启用后 actual_qty 未归零"
            assert float(row2["raw_qty"]) == -12.0, "raw_qty 未保留原始负值留痕"
        finally:
            conn.execute("UPDATE knowledge_rules SET status = ? WHERE rule_id = 'KB-005'", (original_status,))
            conn.execute("DELETE FROM sales_history WHERE id = ?", (row_id,))
            conn.commit()
