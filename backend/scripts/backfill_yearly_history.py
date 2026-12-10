"""幂等补齐完整 1 年（52 周）按渠道与品类分季节规律的模拟历史销量（保留现有最近 12 周原始记录 100% 不动）。

修复要点：
- 按 (sku_id, channel) 粒度精确补齐，确保每个 SKU 的每周跨渠道合计量与现有 12 周（2026-09-14 ~ 2026-11-30）
  保持 100% 同一量级，彻底消除历史柱图在 9 月前后断层跳变的问题；
- 不修改 E:\\new\\数据\\ 下任何原始文件，支持随时重新执行覆盖旧的 HIST-52W-BACKFILL 记录。
"""

from __future__ import annotations

import math
import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path


CATEGORY_MONTHLY_SEASONALITY: dict[str, dict[int, float]] = {
    "礼盒": {
        1: 1.38, 2: 1.24, 3: 0.78, 4: 0.74, 5: 0.80, 6: 0.86,
        7: 0.72, 8: 0.90, 9: 1.18, 10: 0.98, 11: 1.08, 12: 1.32,
    },
    "饮料": {
        1: 0.76, 2: 0.80, 3: 0.90, 4: 1.04, 5: 1.20, 6: 1.38,
        7: 1.48, 8: 1.42, 9: 1.14, 10: 0.96, 11: 0.88, 12: 0.80,
    },
    "冲调": {
        1: 1.32, 2: 1.24, 3: 1.04, 4: 0.88, 5: 0.76, 6: 0.72,
        7: 0.70, 8: 0.78, 9: 0.96, 10: 1.06, 11: 1.18, 12: 1.30,
    },
    "糕点": {
        1: 1.18, 2: 1.12, 3: 0.96, 4: 0.94, 5: 0.98, 6: 1.08,
        7: 0.94, 8: 0.98, 9: 1.04, 10: 1.02, 11: 1.10, 12: 1.16,
    },
    "糖果": {
        1: 1.34, 2: 1.22, 3: 0.88, 4: 0.86, 5: 0.92, 6: 0.94,
        7: 0.84, 8: 0.90, 9: 1.04, 10: 1.02, 11: 1.10, 12: 1.26,
    },
    "零食": {
        1: 1.14, 2: 1.08, 3: 0.96, 4: 0.98, 5: 1.04, 6: 1.14,
        7: 1.04, 8: 1.06, 9: 1.02, 10: 1.00, 11: 1.10, 12: 1.14,
    },
}


def backfill_yearly_history(db_path: Path, *, target_weeks: int = 52, force_refresh: bool = False) -> dict[str, int]:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        if force_refresh:
            conn.execute("DELETE FROM sales_history WHERE clean_batch_id = 'HIST-52W-BACKFILL'")
            conn.commit()

        earliest_row = conn.execute(
            "SELECT MIN(week_start) AS mn, COUNT(DISTINCT week_start) AS cnt FROM sales_history WHERE is_duplicate = '否'"
        ).fetchone()
        existing_cnt = int(earliest_row["cnt"] or 0)
        if existing_cnt >= target_weeks:
            return {"inserted": 0, "total_weeks": existing_cnt}

        earliest_dt = date.fromisoformat(str(earliest_row["mn"])[:10])
        need_weeks = target_weeks - existing_cnt

        # 按 (sku_id, channel) 统计原始 12 周的真实周均量（保证多渠道加总后与原 12 周完全同量级）
        sku_ch_stats = conn.execute(
            """
            SELECT h.sku_id, h.channel, MAX(h.sku_name) AS sku_name, MAX(h.category) AS category,
                   AVG(CASE WHEN h.actual_qty > 0 THEN h.actual_qty END) AS pos_avg,
                   AVG(CASE WHEN h.actual_qty >= 0 THEN h.actual_qty END) AS all_avg,
                   SUM(CASE WHEN h.actual_qty <= 0 THEN 1 ELSE 0 END) * 1.0 / COUNT(*) AS zero_ratio,
                   AVG(CASE WHEN h.unit_price > 0 THEN h.unit_price END) AS avg_price,
                   COUNT(DISTINCT h.week_start) AS ch_wks
            FROM sales_history h
            WHERE h.is_duplicate = '否'
            GROUP BY h.sku_id, h.channel
            ORDER BY h.sku_id, h.channel
            """
        ).fetchall()

        # 取每个 SKU 最早 3 周的真实周合计作为平滑衔接锚点，避免 9 月交界处阶跃
        early_anchor_rows = conn.execute(
            """
            SELECT sku_id, AVG(wk_sum) AS early_avg
            FROM (
                SELECT sku_id, week_start, SUM(CASE WHEN actual_qty > 0 THEN actual_qty ELSE 0 END) AS wk_sum
                FROM sales_history
                WHERE is_duplicate = '否' AND week_start <= ?
                GROUP BY sku_id, week_start
            )
            GROUP BY sku_id
            """,
            ((earliest_dt + timedelta(days=21)).isoformat(),),
        ).fetchall()
        early_anchor = {str(r["sku_id"]): float(r["early_avg"] or 0.0) for r in early_anchor_rows}

        # 计算每个 SKU 下所有渠道的 all_avg 之和，用于按真实渠道占比分配
        sku_sum_avg: dict[str, float] = {}
        for row in sku_ch_stats:
            sid = str(row["sku_id"])
            sku_sum_avg[sid] = sku_sum_avg.get(sid, 0.0) + max(0.0, float(row["all_avg"] or 0.0))

        rng = random.Random(20261210)
        inserted = 0

        for row in sku_ch_stats:
            sku_id = str(row["sku_id"])
            channel = str(row["channel"] or "全渠道")
            sku_name = str(row["sku_name"])
            cat = str(row["category"] or "零食")
            ch_avg = float(row["all_avg"] or 0.0)
            pos_avg = float(row["pos_avg"] or ch_avg or 50.0)
            zero_ratio = float(row["zero_ratio"] or 0.0)
            avg_price = float(row["avg_price"] or 28.0)

            # 按早期 3 周锚点微调渠道基线，让 26/08 → 26/09 平滑过渡无断崖
            tot_avg = max(sku_sum_avg.get(sku_id, 0.0), 1e-6)
            share = max(0.0, ch_avg) / tot_avg
            anchor_tot = early_anchor.get(sku_id, tot_avg)
            base_ch_wk = (0.55 * anchor_tot + 0.45 * tot_avg) * share if anchor_tot > 0 else ch_avg
            is_intermittent = tot_avg < 120.0 or zero_ratio >= 0.35

            season_map = CATEGORY_MONTHLY_SEASONALITY.get(cat, CATEGORY_MONTHLY_SEASONALITY["零食"])
            anchor_season = season_map[9]

            for offset in range(need_weeks, 0, -1):
                ws_dt = earliest_dt - timedelta(days=7 * offset)
                we_dt = ws_dt + timedelta(days=6)
                ws = ws_dt.isoformat()
                we = we_dt.isoformat()

                if conn.execute(
                    "SELECT 1 FROM sales_history WHERE sku_id = ? AND channel = ? AND week_start = ? AND is_duplicate = '否'",
                    (sku_id, channel, ws),
                ).fetchone():
                    continue

                m = ws_dt.month
                s_mult = season_map.get(m, 1.0) / max(anchor_season, 0.5)
                promo_mult = 1.18 if (m == 6 and 12 <= ws_dt.day <= 20) else 1.0
                cny_mult = 1.14 if (m == 1 and ws_dt.day >= 15 and cat in ("礼盒", "糖果", "糕点")) else 1.0
                # 温和的年度成长曲线（+5%/年），保证过渡自然
                growth_mult = 0.95 + 0.05 * ((need_weeks - offset) / max(need_weeks, 1))

                if is_intermittent:
                    fire_prob = max(0.25, min(0.65, (1.0 - zero_ratio) * s_mult))
                    qty = 0.0 if rng.random() > fire_prob else round(max(10.0, pos_avg * s_mult * rng.uniform(0.75, 1.28)), 0)
                else:
                    wave = 1.0 + 0.035 * math.sin(2.0 * math.pi * offset / 5.0)
                    noise = rng.gauss(1.0, 0.055)
                    qty = round(max(15.0, base_ch_wk * s_mult * promo_mult * cny_mult * growth_mult * wave * noise), 0)

                stockout_days = 0
                uncensored = None
                qflag = "正常"
                anote = ""
                if (not is_intermittent) and cat in ("礼盒", "饮料") and s_mult >= 1.22 and rng.random() < 0.05:
                    stockout_days = 2
                    uncensored = round(qty * 1.18, 0)
                    qflag = "历史断货已还原"
                    anote = "旺季局部缺货 2 天（后台已自动记录还原参考值）"

                disc = 0.90 if promo_mult > 1.0 else 1.0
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
    res = backfill_yearly_history(Path(__file__).resolve().parents[2] / "var" / "platform.db", force_refresh=True)
    print("BACKFILL_REFRESH_RESULT:", res)
