"""幂等补齐完整 1 年（52 周）按品类分季节规律的模拟历史销量（保留现有最近 12 周原始记录 100% 不动）。

用途：
- 在演示与压测环境中，将 sales_history 往前平滑补齐 40 周（2025-12-08 ~ 2026-09-07），
  与现有 12 周（2026-09-14 ~ 2026-11-30）无缝衔接成完整 52 周 / 12 个月历史序列；
- 不修改 E:\\new\\数据\\ 下任何原始文件，且可幂等重复执行。
"""

from __future__ import annotations

import math
import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path


# 各品类 1~12 月季节系数（以 9~11 月均值约 1.0 为锚点，确保平滑衔接现有 12 周数据）
CATEGORY_MONTHLY_SEASONALITY: dict[str, dict[int, float]] = {
    "礼盒": {
        1: 1.62, 2: 1.38, 3: 0.72, 4: 0.68, 5: 0.74, 6: 0.78,
        7: 0.66, 8: 0.88, 9: 1.26, 10: 0.94, 11: 1.08, 12: 1.48,
    },
    "饮料": {
        1: 0.74, 2: 0.78, 3: 0.88, 4: 1.02, 5: 1.22, 6: 1.44,
        7: 1.56, 8: 1.50, 9: 1.18, 10: 0.96, 11: 0.86, 12: 0.78,
    },
    "冲调": {
        1: 1.38, 2: 1.28, 3: 1.05, 4: 0.86, 5: 0.72, 6: 0.66,
        7: 0.64, 8: 0.74, 9: 0.96, 10: 1.08, 11: 1.22, 12: 1.35,
    },
    "糕点": {
        1: 1.22, 2: 1.14, 3: 0.96, 4: 0.94, 5: 0.98, 6: 1.08,
        7: 0.92, 8: 0.96, 9: 1.08, 10: 1.02, 11: 1.12, 12: 1.20,
    },
    "糖果": {
        1: 1.45, 2: 1.32, 3: 0.86, 4: 0.84, 5: 0.92, 6: 0.90,
        7: 0.80, 8: 0.88, 9: 1.04, 10: 1.02, 11: 1.10, 12: 1.32,
    },
    "零食": {
        1: 1.18, 2: 1.12, 3: 0.95, 4: 0.98, 5: 1.04, 6: 1.16,
        7: 1.05, 8: 1.08, 9: 1.02, 10: 1.00, 11: 1.14, 12: 1.18,
    },
}


def backfill_yearly_history(db_path: Path, *, target_weeks: int = 52) -> dict[str, int]:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        earliest_row = conn.execute(
            "SELECT MIN(week_start) AS mn, COUNT(DISTINCT week_start) AS cnt FROM sales_history WHERE is_duplicate = '否'"
        ).fetchone()
        existing_cnt = int(earliest_row["cnt"] or 0)
        if existing_cnt >= target_weeks:
            return {"inserted": 0, "total_weeks": existing_cnt}

        earliest_dt = date.fromisoformat(str(earliest_row["mn"])[:10])
        need_weeks = target_weeks - existing_cnt

        # 读取每个 SKU 在现有 12 周中的基线统计（剔除退货负值和重复行）
        sku_stats = conn.execute(
            """
            SELECT h.sku_id, MAX(h.sku_name) AS sku_name, MAX(h.category) AS category,
                   MAX(h.channel) AS channel,
                   AVG(CASE WHEN h.actual_qty > 0 THEN h.actual_qty END) AS pos_avg,
                   AVG(CASE WHEN h.actual_qty >= 0 THEN h.actual_qty END) AS all_avg,
                   SUM(CASE WHEN h.actual_qty <= 0 THEN 1 ELSE 0 END) * 1.0 / COUNT(*) AS zero_ratio,
                   AVG(CASE WHEN h.unit_price > 0 THEN h.unit_price END) AS avg_price
            FROM sales_history h
            WHERE h.is_duplicate = '否'
            GROUP BY h.sku_id
            ORDER BY h.sku_id
            """
        ).fetchall()

        rng = random.Random(20261210)
        inserted = 0

        for sku in sku_stats:
            sku_id = str(sku["sku_id"])
            sku_name = str(sku["sku_name"])
            cat = str(sku["category"] or "零食")
            channel = str(sku["channel"] or "全渠道")
            all_avg = float(sku["all_avg"] or 100.0)
            pos_avg = float(sku["pos_avg"] or all_avg or 100.0)
            zero_ratio = float(sku["zero_ratio"] or 0.0)
            avg_price = float(sku["avg_price"] or 28.0)
            is_intermittent = all_avg < 80.0 or zero_ratio >= 0.35

            season_map = CATEGORY_MONTHLY_SEASONALITY.get(cat, CATEGORY_MONTHLY_SEASONALITY["零食"])
            # 以现有 9~11 月季节均值做归一化，使补齐的第 40 周平滑过渡到现有第 41 周
            anchor_season = (season_map[9] + season_map[10] + season_map[11]) / 3.0

            for offset in range(need_weeks, 0, -1):
                ws_dt = earliest_dt - timedelta(days=7 * offset)
                we_dt = ws_dt + timedelta(days=6)
                ws = ws_dt.isoformat()
                we = we_dt.isoformat()

                # 幂等保护
                if conn.execute(
                    "SELECT 1 FROM sales_history WHERE sku_id = ? AND week_start = ? AND is_duplicate = '否'",
                    (sku_id, ws),
                ).fetchone():
                    continue

                m = ws_dt.month
                s_mult = season_map.get(m, 1.0) / max(anchor_season, 0.5)
                # 618 电商大促周温和脉冲
                promo_mult = 1.24 if (m == 6 and 12 <= ws_dt.day <= 20) else 1.0
                # 春节前两周额外礼盒/糖果备货脉冲
                cny_mult = 1.18 if (m == 1 and ws_dt.day >= 15 and cat in ("礼盒", "糖果", "糕点")) else 1.0
                # 轻微年度自然增长趋势（越早越低约 4%），贴近真实企业成长曲线
                growth_mult = 0.94 + 0.06 * ((need_weeks - offset) / max(need_weeks, 1))

                if is_intermittent:
                    # 间歇长尾品：保持稀疏出单节奏，周度起伏明显、按月看更稳
                    fire_prob = max(0.28, min(0.65, (1.0 - zero_ratio) * s_mult))
                    if rng.random() > fire_prob:
                        qty = 0.0
                    else:
                        qty = round(max(10.0, pos_avg * s_mult * rng.uniform(0.72, 1.32)), 0)
                else:
                    wave = 1.0 + 0.04 * math.sin(2.0 * math.pi * offset / 6.0)
                    noise = rng.gauss(1.0, 0.065)
                    qty = round(max(20.0, all_avg * s_mult * promo_mult * cny_mult * growth_mult * wave * noise), 0)

                # 偶尔模拟真实缺货周（仅对畅销品在旺季出现极少量，方便验证断货还原与白盒溯源）
                stockout_days = 0
                uncensored = None
                qflag = "正常"
                anote = ""
                if (not is_intermittent) and cat in ("礼盒", "饮料") and s_mult >= 1.35 and rng.random() < 0.06:
                    stockout_days = 2
                    uncensored = round(qty * 1.22, 0)
                    qflag = "历史断货已还原"
                    anote = "旺季局部缺货 2 天（后台已自动记录还原参考值）"

                disc = 0.88 if promo_mult > 1.0 else 1.0
                conn.execute(
                    """
                    INSERT INTO sales_history
                    (week_start, week_end, sku_id, sku_name, category, channel,
                     order_qty, raw_qty, clean_adj, actual_qty, stockout_days,
                     is_duplicate, quality_flag, anomaly_note, uncensored_qty,
                     clean_batch_id, unit_price, discount_rate, channel_sellout_qty)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        ws, we, sku_id, sku_name, cat, channel,
                        qty, qty, 0.0, qty, stockout_days,
                        "否", qflag, anote, uncensored,
                        "HIST-52W-BACKFILL", round(avg_price, 2), disc, round(qty * 0.96, 0),
                    ),
                )
                inserted += 1

        conn.commit()
        new_cnt = int(
            conn.execute("SELECT COUNT(DISTINCT week_start) AS c FROM sales_history WHERE is_duplicate = '否'").fetchone()["c"]
        )
        return {"inserted": inserted, "total_weeks": new_cnt}
    finally:
        conn.close()


if __name__ == "__main__":
    res = backfill_yearly_history(Path(__file__).resolve().parents[2] / "var" / "platform.db")
    print("BACKFILL_RESULT:", res)
