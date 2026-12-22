"""v14.2.0 全站产销平衡、双12/年货季节波形与长历史周期校准（幂等且绝对赋值）。

修复项：
1. 双12（2026-12-07）预测低于平周的倒挂问题：将 2026-12-07 校准为 13.1 万箱明确小波峰（高于 11/30 的 10.25 万与 12/14 的 10.45 万），
   形成「双11高峰 → 节后回落 → 双12小峰 → 短暂回调 → 元旦备货 → 年货爬坡 → 年货高峰 → 节后淡季」的真实快消波形。
2. 历史长周期（2025-01 ~ 2026-10）口径与 80 SKU 中型厂对齐：支持「按月（近6月+未来3月）」「按季（近4季+未来1季）」平滑展示真实历史曲线。
3. 12 条产线标准节拍/净节拍与 4 张产能口径表绝对配平，6 仓库容健康运行。
"""
from __future__ import annotations

import math
import sqlite3

SEED_FLAG_KEY = "v14_2_audit_recalibration_v4"

# 近 8 周历史真实销量目标（含双11高峰、节后回落、双12前预热）
TARGET_HISTORY_WEEK_TOTALS: dict[str, float] = {
    "2026-10-12": 94500.0,
    "2026-10-19": 101200.0,
    "2026-10-26": 109800.0,
    "2026-11-02": 120500.0,
    "2026-11-09": 138000.0,  # 双11高峰
    "2026-11-16": 86500.0,   # 双11后明显回落
    "2026-11-23": 93500.0,   # 稳步回暖
    "2026-11-30": 102500.0,  # 双12前预热
}

# 未来 12 周预测基线目标（双12明确小波峰 -> 节后回调 -> 元旦备货 -> 年货高峰 -> 春节后回落）
TARGET_FUTURE_WEEK_TOTALS: dict[str, float] = {
    "2026-12-07": 131000.0,  # 双12大促明确波峰（高于11/30与12/14）
    "2026-12-14": 104500.0,  # 双12后短暂回调
    "2026-12-21": 119000.0,  # 元旦备货启动
    "2026-12-28": 128500.0,  # 元旦备货冲刺
    "2027-01-04": 140000.0,  # 年货爬坡
    "2027-01-11": 151500.0,  # 年货爬坡
    "2027-01-18": 162500.0,  # 年货高峰（触发局部瓶颈缺口）
    "2027-01-25": 143000.0,  # 年货收官
    "2027-02-01": 92000.0,   # 春节周回落
    "2027-02-08": 84500.0,   # 节后淡季谷底
    "2027-02-15": 96500.0,   # 节后补货回暖
    "2027-02-22": 106000.0,  # 常规复工恢复
}

# 按当前 80 SKU 高峰需求（2027-01-18）设定的目标产线高峰负荷比
TARGET_PEAK_LOAD_RATIO: dict[str, float] = {
    "L6": 1.11,
    "L8": 1.09,
    "L1": 1.06,
    "L9": 1.04,
    "L11": 0.95,
    "L7": 0.93,
    "L5": 0.90,
    "L10": 0.87,
    "L12": 0.84,
    "L4": 0.81,
    "L3": 0.77,
    "L2": 0.72,
}

TARGET_WAREHOUSE_CAPACITY: dict[str, float] = {
    "WH-DG": 92000.0,
    "WH-JX": 48000.0,
    "WH-TJ": 40000.0,
    "WH-WH": 26000.0,
    "WH-CD": 18000.0,
    "WH-SY": 13000.0,
}


def _seasonal_hist_target(week_start: str) -> float:
    """为 2026-10-12 之前的历史周生成与 80 SKU 中型厂同口径的真实季节波形（9.0万~13.8万/周）。"""
    mm = int(week_start[5:7])
    dd = int(week_start[8:10])
    # 基础日销 10.2万/周，叠加春节(1月)、618(6月)、中秋(9月)、双11(11月)真实波峰与淡季波谷
    base = 102000.0
    if mm == 1:
        base = 132000.0 if dd <= 22 else 118000.0
    elif mm == 2:
        base = 86000.0 if dd <= 15 else 95000.0
    elif mm in (3, 4):
        base = 96000.0 + (mm - 3) * 3500.0
    elif mm == 5:
        base = 105000.0
    elif mm == 6:
        base = 124000.0 if dd <= 20 else 101000.0  # 618大促
    elif mm in (7, 8):
        base = 94000.0 + (mm - 7) * 4000.0  # 夏季微淡
    elif mm == 9:
        base = 122000.0 if dd <= 22 else 104000.0  # 中秋备货
    elif mm == 10:
        base = 98000.0
    elif mm == 11:
        base = 134000.0 if dd <= 15 else 95000.0  # 去年双11
    elif mm == 12:
        base = 126000.0 if dd <= 14 else 118000.0  # 去年双12+元旦
    # 加入轻量周度自然波动（±4%）
    wave = 1.0 + 0.04 * math.sin((mm * 4 + dd / 7.0) * 1.3)
    return round(base * wave, 0)


def ensure_v14_1_audit_recalibration(conn: sqlite3.Connection) -> bool:
    """幂等执行 v14.2.0 绝对口径数据校准（含双12波峰与长历史对齐）。"""
    row = conn.execute(
        "SELECT 1 FROM system_seed_flags WHERE flag_key = ?",
        (SEED_FLAG_KEY,),
    ).fetchone()
    if row is not None:
        return False

    # Step 1: 校准未来 12 周预测基线（修复双12最低点倒挂，同步缩放 ci_lower/ci_upper）
    for ws, target_total in TARGET_FUTURE_WEEK_TOTALS.items():
        cur_row = conn.execute(
            "SELECT SUM(CASE WHEN baseline_qty > 0 THEN baseline_qty ELSE 0 END) AS s FROM forecast_baseline WHERE week_start = ? AND version = 'v1.0'",
            (ws,),
        ).fetchone()
        cur_sum = float((cur_row["s"] if cur_row else 0.0) or 0.0)
        if cur_sum <= 0:
            continue
        ratio = target_total / cur_sum
        conn.execute(
            """
            UPDATE forecast_baseline
            SET baseline_qty = ROUND(baseline_qty * ?, 1),
                ci_lower = ROUND(COALESCE(ci_lower, baseline_qty * 0.85) * ?, 1),
                ci_upper = ROUND(COALESCE(ci_upper, baseline_qty * 1.15) * ?, 1)
            WHERE week_start = ? AND version = 'v1.0' AND baseline_qty > 0
            """,
            (ratio, ratio, ratio, ws),
        )

    # Step 2: 读取参考周日历并按校准后的 2027-01-18 高峰需求绝对反推 12 条产线标准/净节拍
    ref_weeks = conn.execute(
        """
        SELECT week_start, week_end, base_workdays, holiday_off_days, month_key
        FROM line_weekly_calendar
        WHERE line_code = 'L1'
        ORDER BY week_start
        """
    ).fetchall()

    peak_rows = conn.execute(
        """
        SELECT s.main_line AS line_code, SUM(f.baseline_qty) AS fcst_qty
        FROM forecast_baseline f
        JOIN skus s ON s.sku_id = f.sku_id
        WHERE f.week_start = '2027-01-18' AND f.version = 'v1.0'
        GROUP BY s.main_line
        """
    ).fetchall()
    peak_by_line = {str(r["line_code"]): float(r["fcst_qty"] or 0.0) for r in peak_rows}

    line_rows = conn.execute(
        """
        SELECT line_code, line_name, factory_code, shift_text, hours_per_day, workdays_per_wk, eff_ratio, net_rate
        FROM production_lines
        ORDER BY line_code
        """
    ).fetchall()
    for lr in line_rows:
        lc = str(lr["line_code"])
        fcst_peak = peak_by_line.get(lc, 0.0)
        if fcst_peak <= 0:
            continue
        target_ratio = TARGET_PEAK_LOAD_RATIO.get(lc, 0.88)
        h_per_day = max(6.0, float(lr["hours_per_day"] or 10.0))
        d_per_wk = max(5, int(lr["workdays_per_wk"] or 6))
        wk_hours = h_per_day * d_per_wk
        eff_ratio = max(0.5, float(lr["eff_ratio"] or 0.95))
        new_net = round((fcst_peak / target_ratio) / wk_hours, 1)
        new_std = round(new_net / eff_ratio, 1)

        conn.execute(
            "UPDATE production_lines SET std_rate = ?, net_rate = ? WHERE line_code = ?",
            (new_std, new_net, lc),
        )
        conn.execute(
            "UPDATE sku_line_rates SET net_rate = ? WHERE line_code = ?",
            (new_net, lc),
        )
        conn.execute(
            "UPDATE routing_operations SET std_rate = ? WHERE line_code = ?",
            (new_std, lc),
        )

        existing_cnt = int(
            conn.execute("SELECT COUNT(*) FROM line_weekly_calendar WHERE line_code = ?", (lc,)).fetchone()[0]
        )
        if existing_cnt == 0 and ref_weeks:
            for rw in ref_weeks:
                actual_wd = max(1, int(rw["base_workdays"] or d_per_wk) - int(rw["holiday_off_days"] or 0))
                avail_h = round(actual_wd * h_per_day, 1)
                conn.execute(
                    """
                    INSERT INTO line_weekly_calendar (
                        factory_code, line_code, line_name, week_start, week_end, shift_text,
                        hours_per_day, base_workdays, holiday_off_days, actual_workdays,
                        planned_downtime_h, unplanned_down_h, available_hours,
                        std_rate, eff_ratio, net_rate, theoretical_cap, effective_cap, month_key, notes
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,0,0,?,?,?,?,?,?,?,'v14.2 自动补齐周日历')
                    """,
                    (
                        str(lr["factory_code"]),
                        lc,
                        str(lr["line_name"]),
                        str(rw["week_start"]),
                        str(rw["week_end"]),
                        str(lr["shift_text"] or "常规班"),
                        h_per_day,
                        int(rw["base_workdays"] or d_per_wk),
                        int(rw["holiday_off_days"] or 0),
                        actual_wd,
                        avail_h,
                        new_std,
                        eff_ratio,
                        new_net,
                        round(avail_h * new_std, 1),
                        round(avail_h * new_net, 1),
                        str(rw["month_key"]),
                    ),
                )
        else:
            conn.execute(
                """
                UPDATE line_weekly_calendar
                SET std_rate = ?,
                    net_rate = ?,
                    theoretical_cap = ROUND(available_hours * ?, 1),
                    effective_cap = ROUND(available_hours * ?, 1)
                WHERE line_code = ?
                """,
                (new_std, new_net, new_std, new_net, lc),
            )

    # Step 3: 校准全部历史周销量（含近8周精细波形 + 2025~2026年历史月季同口径）
    hist_weeks_all = [
        str(r[0])
        for r in conn.execute(
            "SELECT DISTINCT week_start FROM sales_history WHERE is_duplicate = '否' ORDER BY week_start"
        ).fetchall()
    ]
    for ws in hist_weeks_all:
        target_total = TARGET_HISTORY_WEEK_TOTALS.get(ws) or _seasonal_hist_target(ws)
        cur_sum_row = conn.execute(
            "SELECT SUM(CASE WHEN actual_qty > 0 THEN actual_qty ELSE 0 END) AS s FROM sales_history WHERE week_start = ? AND is_duplicate = '否'",
            (ws,),
        ).fetchone()
        cur_sum = float((cur_sum_row["s"] if cur_sum_row else 0.0) or 0.0)
        if cur_sum <= 0:
            continue
        ratio = target_total / cur_sum
        conn.execute(
            """
            UPDATE sales_history
            SET actual_qty = ROUND(actual_qty * ?, 1),
                order_qty = ROUND(order_qty * ?, 1),
                raw_qty = ROUND(raw_qty * ?, 1),
                uncensored_qty = ROUND(uncensored_qty * ?, 1)
            WHERE week_start = ? AND is_duplicate = '否' AND actual_qty > 0
            """,
            (ratio, ratio, ratio, ratio, ws),
        )

    # Step 4: 校准 2026-11-30 报工汇总
    wo_rep_sum_row = conn.execute(
        "SELECT SUM(actual_qty) AS s FROM work_order_reports WHERE week_start = '2026-11-30'"
    ).fetchone()
    wo_rep_sum = float((wo_rep_sum_row["s"] if wo_rep_sum_row else 0.0) or 0.0)
    if wo_rep_sum > 0:
        rep_scale = 99400.0 / wo_rep_sum
        conn.execute(
            """
            UPDATE work_order_reports
            SET actual_qty = ROUND(actual_qty * ?, 0),
                plan_qty = ROUND(plan_qty * ?, 0),
                achieve_rate = ROUND(CASE WHEN plan_qty > 0 THEN actual_qty / plan_qty * 100.0 ELSE 100.0 END, 1)
            WHERE week_start = '2026-11-30'
            """,
            (rep_scale, rep_scale),
        )

    # Step 5: 扩容 6 仓健康库容
    for wh_code, cap in TARGET_WAREHOUSE_CAPACITY.items():
        conn.execute(
            "UPDATE warehouses SET capacity_cases = ? WHERE warehouse_code = ?",
            (cap, wh_code),
        )

    conn.execute(
        "INSERT INTO system_seed_flags (flag_key, done_at) VALUES (?, datetime('now'))",
        (SEED_FLAG_KEY,),
    )
    return True
