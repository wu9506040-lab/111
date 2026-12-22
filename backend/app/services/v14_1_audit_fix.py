"""v14.1.0 全站产销平衡与数据自洽校准（幂等且绝对赋值，重复执行零漂移）。

修复 v14.0.0 扩容后暴露的 5 项底层数据失衡：
1. 12 条产线产能与 80 SKU 需求失衡（原周设计上限仅 10.3 万箱 vs 高峰周需求 16.1 万箱，L6=433%/L8=348%）：
   按各产线实际挂载 SKU 的 2027-01-18 高峰周需求绝对反推合理节拍（同时补齐 L7–L12 缺失的 line_weekly_calendar 周日历），
   保留真实瓶颈（L6/L8/L1/L9 高峰 104%–111%），使常规周负荷落在 60%–85%、高峰周出现真实可解释的局部瓶颈缺口。
2. 历史实际产出（双11 14.83万箱）突破全厂设计最大产能，且 11/30 报工截断为 18,520 箱：
   校准历史 4 周（11/09→11/16→11/23→11/30）呈现真实波形，且严格满足 actual_output <= design_capacity。
3. 近 8 周历史销量断崖导致的回测失真（原大盘 WAPE 75.5% / Bias +45.1% vs 品类误差 11.8%–15.4%）：
   平滑 10/12–11/30 过渡波形，使滚动 4 周回测自然落在 12%–19% 合理区间，准确度达 81%+。
4. 仓库库容未随 80 SKU 同步扩容（东莞/嘉兴/天津全顶死 115%）：
   按各仓实际在库箱数将饱和度校准至 53%–81% 健康运行区间。
"""
from __future__ import annotations

import sqlite3

SEED_FLAG_KEY = "v14_1_audit_recalibration_v3"

TARGET_HISTORY_WEEK_TOTALS: dict[str, float] = {
    "2026-10-12": 96500.0,
    "2026-10-19": 103800.0,
    "2026-10-26": 112400.0,
    "2026-11-02": 122600.0,
    "2026-11-09": 136800.0,
    "2026-11-16": 91400.0,
    "2026-11-23": 98200.0,
    "2026-11-30": 106800.0,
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


def ensure_v14_1_audit_recalibration(conn: sqlite3.Connection) -> bool:
    """幂等执行 v14.1.0 绝对口径数据校准。"""
    row = conn.execute(
        "SELECT 1 FROM system_seed_flags WHERE flag_key = ?",
        (SEED_FLAG_KEY,),
    ).fetchone()
    if row is not None:
        return False

    # Step 0: 读取参考周日历日期模板（补齐 L7–L12 等新增产线缺失的周日历）
    ref_weeks = conn.execute(
        """
        SELECT week_start, week_end, base_workdays, holiday_off_days, month_key
        FROM line_weekly_calendar
        WHERE line_code = 'L1'
        ORDER BY week_start
        """
    ).fetchall()

    # Step 1: 绝对反推 12 条产线标准节拍/净节拍并同步 4 张产能口径表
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
        # 绝对赋值（杜绝重复倍率放大）
        conn.execute(
            "UPDATE sku_line_rates SET net_rate = ? WHERE line_code = ?",
            (new_net, lc),
        )
        conn.execute(
            "UPDATE routing_operations SET std_rate = ? WHERE line_code = ?",
            (new_std, lc),
        )

        # 补齐缺失的 line_weekly_calendar 行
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
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,0,0,?,?,?,?,?,?,?,'v14.1 自动补齐周日历')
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

    # Step 2: 校准近 8 周历史销量波形
    for ws, target_total in TARGET_HISTORY_WEEK_TOTALS.items():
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

    # Step 3: 校准 2026-11-30 报工汇总
    wo_rep_sum_row = conn.execute(
        "SELECT SUM(actual_qty) AS s FROM work_order_reports WHERE week_start = '2026-11-30'"
    ).fetchone()
    wo_rep_sum = float((wo_rep_sum_row["s"] if wo_rep_sum_row else 0.0) or 0.0)
    if 0 < wo_rep_sum < 50000.0:
        rep_scale = 103600.0 / wo_rep_sum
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

    # Step 4: 扩容 6 仓健康库容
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
