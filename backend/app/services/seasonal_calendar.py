"""中国食品快消制造企业日历与农历节令核（2024–2028 真实春节/中秋/商超月末节奏）。

统一服务于三大环节，确保数据底盘、多模型预测与图表节令锚点单一口径：
1. 104 周食品厂真实季节性历史波形构建（中秋爬坡、双11/双12、年货节梯度爬坡、春节休市低谷、月末冲量/月初回落、夏饮冬烘反季互补）；
2. 多模型时序预测的连续时间轴与日历锁定相位特征（修复训练/预测相位错位与趋势断崖）；
3. 经营总览与销售预测图表的时间轴业务节令锚点与农历同比错位提示。
"""

from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Any

import numpy as np


# 2024–2028 真实农历春节（正月初一）与中秋节（八月十五）公历日期
CNY_DATES: dict[int, date] = {
    2024: date(2024, 2, 10),
    2025: date(2025, 1, 29),
    2026: date(2026, 2, 17),
    2027: date(2027, 2, 6),
    2028: date(2028, 1, 26),
}

MID_AUTUMN_DATES: dict[int, date] = {
    2024: date(2024, 9, 17),
    2025: date(2025, 10, 6),
    2026: date(2026, 9, 25),
    2027: date(2027, 9, 15),
    2028: date(2028, 10, 3),
}

DRAGON_BOAT_DATES: dict[int, date] = {
    2024: date(2024, 6, 10),
    2025: date(2025, 5, 31),
    2026: date(2026, 6, 19),
    2027: date(2027, 6, 9),
    2028: date(2028, 5, 28),
}


def _nearest_festival_delta(d: date, table: dict[int, date]) -> int:
    """返回 d 到最近一年节日的有符号天数差（>0 表示节前剩余天数，<0 表示节后已过天数）。"""
    best_delta = 999
    for yr in (d.year - 1, d.year, d.year + 1):
        fd = table.get(yr)
        if fd is None:
            continue
        delta = (fd - d).days
        if abs(delta) < abs(best_delta):
            best_delta = delta
    return best_delta


def _gauss(x: float, center: float, sigma: float) -> float:
    return math.exp(-0.5 * ((x - center) / max(sigma, 1e-6)) ** 2)


def _week_mid(d: date) -> date:
    """用周四（周起始+3天）代表该自然周的中心日期，对齐商超/经销商动销与备货日历。"""
    return d + timedelta(days=3)


def cny_prep_signal(d: date) -> float:
    """年货节出厂备货梯度爬坡核（工厂端在春节前 40 天开始爬坡，节前 14~22 天达峰，节前 5 天起收尾）。"""
    mid = _week_mid(d)
    days_to = _nearest_festival_delta(mid, CNY_DATES)
    if days_to < 3 or days_to > 52:
        return 0.0
    # 主峰落在节前 17 天，拖尾向前覆盖至节前 45 天形成清晰 4 周梯度爬坡
    return float(max(0.0, 0.82 * _gauss(days_to, 17.0, 9.5) + 0.35 * _gauss(days_to, 30.0, 10.0)))


def cny_post_dip_signal(d: date) -> float:
    """春节假期停产休市与节后消费消化低谷核（节前 2 天至节后 18 天）。"""
    mid = _week_mid(d)
    days_to = _nearest_festival_delta(mid, CNY_DATES)
    if days_to > 5 or days_to < -24:
        return 0.0
    return float(_gauss(days_to, -6.0, 7.5))


def mid_autumn_prep_signal(d: date) -> float:
    """中秋礼盒/糕点出厂备货旺季核（节前 35 天启动，节前 14~20 天达到出货高峰）。"""
    mid = _week_mid(d)
    days_to = _nearest_festival_delta(mid, MID_AUTUMN_DATES)
    if days_to < 2 or days_to > 42:
        return 0.0
    return float(_gauss(days_to, 16.0, 8.5))


def double11_signal(d: date) -> float:
    """双11 电商大促脉冲（10 月下旬预售备货至 11 月中旬发货高峰）。"""
    mid = _week_mid(d)
    d11 = date(mid.year, 11, 11)
    days_to = (d11 - mid).days
    if abs(days_to) > 20:
        return 0.0
    return float(_gauss(days_to, 3.0, 6.5))


def double12_newyear_signal(d: date) -> float:
    """双12 + 元旦双旦备货爬坡核（12 月上中旬双12 脉冲 + 12 月下旬元旦备货）。"""
    mid = _week_mid(d)
    d12 = date(mid.year, 12, 12)
    ny = date(mid.year + 1, 1, 1) if mid.month >= 11 else date(mid.year, 1, 1)
    s12 = _gauss((d12 - mid).days, 2.0, 5.5) if abs((d12 - mid).days) <= 16 else 0.0
    sny = _gauss((ny - mid).days, 8.0, 6.0) if abs((ny - mid).days) <= 18 else 0.0
    return float(max(s12, 0.72 * sny))


def promo_618_signal(d: date) -> float:
    """618 电商大促与端午重叠备货脉冲。"""
    mid = _week_mid(d)
    d618 = date(mid.year, 6, 18)
    days_to = (d618 - mid).days
    if abs(days_to) > 18:
        return 0.0
    return float(_gauss(days_to, 4.0, 6.0))


def national_day_signal(d: date) -> float:
    """国庆黄金周节前备货脉冲（9 月下旬）。"""
    mid = _week_mid(d)
    nd = date(mid.year, 10, 1)
    days_to = (nd - mid).days
    if days_to < -4 or days_to > 20:
        return 0.0
    return float(_gauss(days_to, 8.0, 5.5))


def month_end_push_signal(d: date) -> float:
    """经销商/KA 商超月末冲量（+1）与月初去库回落（-0.65）的月内经营节律。"""
    mid = _week_mid(d)
    day = mid.day
    if day >= 23:
        return 0.85 + 0.15 * min(1.0, (day - 23) / 6.0)
    if day <= 7:
        return -0.65
    if day <= 14:
        return -0.10
    return 0.20


def summer_heat_signal(d: date) -> float:
    """夏季高温消费周期（7 月下旬最热为 +1，1 月下旬最冷为 -1）。"""
    mid = _week_mid(d)
    yday = mid.timetuple().tm_yday
    # 7 月 25 日约第 206 天达到 +1
    return float(math.cos(2.0 * math.pi * (yday - 206.0) / 365.25))




def weather_exog_signals(d: date) -> tuple[float, float, float]:
    """华南食品产区周度气候外生特征（训练期与预测期共用同一套特征管道，消除事后硬乘双重计算）：
    返回 (temp_norm 归一化气温[-1,1], heat_wave_index 高温冷饮拉动[0,1], cold_snap_index 降温热饮/礼盒拉动[0,1])。
    """
    yday = _week_mid(d).timetuple().tm_yday
    # 华南（东莞/佛山）气温峰值约在 7 月下旬 (yday≈205)，谷值在 1 月下旬 (yday≈22)
    phase = 2.0 * math.pi * (yday - 205) / 365.25
    temp_c = 22.8 + 7.2 * math.cos(phase)
    temp_norm = max(-1.0, min(1.0, (temp_c - 22.8) / 8.0))
    heat_idx = max(0.0, min(1.0, (temp_c - 26.5) / 5.0))
    cold_idx = max(0.0, min(1.0, (18.5 - temp_c) / 6.0))
    return temp_norm, heat_idx, cold_idx


def build_seasonal_design_matrix(
    week_dates: list[date],
    ref_date: date | None = None,
    *,
    harmonics: int = 3,
    include_festivals: bool = True,
    include_weather: bool = True,
    damped_trend_from: float | None = None,
) -> np.ndarray:
    """日历锁定相位 + 连续时间轴的季节分解设计矩阵（训练与预测共用 ref_date，彻底消灭相位与趋势断崖）。"""
    if not week_dates:
        return np.zeros((0, 1), dtype=float)
    base_ref = ref_date or week_dates[0]
    t_years = np.array([(d - base_ref).days / 365.25 for d in week_dates], dtype=float)
    if damped_trend_from is not None:
        # 预测阶段对超出训练末端的趋势做温和阻尼，防止长期外推发散，同时在衔接点严格连续
        excess = np.maximum(0.0, t_years - damped_trend_from)
        t_eff = np.where(t_years > damped_trend_from, damped_trend_from + 0.55 * excess, t_years)
    else:
        t_eff = t_years

    # 用真实公历年进度（tm_yday / 365.25）而非样本下标，确保留出回测与任意窗口相位完全锁定
    theta = np.array([2.0 * math.pi * (_week_mid(d).timetuple().tm_yday - 1) / 365.25 for d in week_dates], dtype=float)
    cols: list[np.ndarray] = [np.ones(len(week_dates), dtype=float), t_eff]
    for k in range(1, harmonics + 1):
        cols.append(np.sin(k * theta))
        cols.append(np.cos(k * theta))

    if include_festivals:
        cols.extend(
            [
                np.array([cny_prep_signal(d) for d in week_dates], dtype=float),
                np.array([cny_post_dip_signal(d) for d in week_dates], dtype=float),
                np.array([mid_autumn_prep_signal(d) for d in week_dates], dtype=float),
                np.array([double11_signal(d) for d in week_dates], dtype=float),
                np.array([double12_newyear_signal(d) for d in week_dates], dtype=float),
                np.array([promo_618_signal(d) for d in week_dates], dtype=float),
                np.array([month_end_push_signal(d) for d in week_dates], dtype=float),
            ]
        )
    if include_weather:
        wx_triples = [weather_exog_signals(d) for d in week_dates]
        cols.extend(
            [
                np.array([w[0] for w in wx_triples], dtype=float),
                np.array([w[1] for w in wx_triples], dtype=float),
                np.array([w[2] for w in wx_triples], dtype=float),
            ]
        )
    return np.column_stack(cols)


def get_week_season_anchor(week_start: str) -> dict[str, Any] | None:
    """为任意自然周返回业务节令锚点（用于经营总览与销售预测图表时间轴标注与 Tooltip 因果解释）。"""
    try:
        d = date.fromisoformat(str(week_start)[:10])
    except ValueError:
        return None
    mid = _week_mid(d)
    days_cny = _nearest_festival_delta(mid, CNY_DATES)
    days_ma = _nearest_festival_delta(mid, MID_AUTUMN_DATES)

    # 1) 农历春节周期（优先级最高）
    if -4 <= days_cny <= 4:
        return {"tag": "春节休市", "short": "春节", "tone": "trough", "reason": "农历春节假期工厂停线休市，渠道消化节前备货"}
    if 5 <= days_cny <= 13:
        return {"tag": "年货节收官", "short": "年货收官", "tone": "peak", "reason": "春节前最后一批经销商补单与快递停发前赶货"}
    if 14 <= days_cny <= 22:
        return {"tag": "年货节高峰", "short": "年货高峰", "tone": "peak", "reason": "春节前 2~3 周礼盒/糖果/糕点集中出厂备货高峰"}
    if 23 <= days_cny <= 30:
        return {"tag": "年货节爬坡", "short": "年货爬坡", "tone": "peak", "reason": "KA 商超与区域经销商启动春节年货节梯度备货"}
    if -14 <= days_cny <= -5:
        return {"tag": "节后低谷", "short": "节后低谷", "tone": "trough", "reason": "春节后商超与终端去库存期，出货节奏回落"}

    # 2) 中秋周期
    if 10 <= days_ma <= 22:
        return {"tag": "中秋备货高峰", "short": "中秋备货", "tone": "peak", "reason": "中秋节前 2~3 周月饼/蛋黄酥/礼盒集中压货出厂"}
    if 2 <= days_ma <= 9:
        return {"tag": "中秋尾单补货", "short": "中秋尾单", "tone": "peak", "reason": "中秋节前最后一周商超与电商加急补货"}

    # 3) 公历电商与节假日节点
    if mid.month == 11 and 4 <= mid.day <= 14:
        return {"tag": "双11大促", "short": "双11", "tone": "peak", "reason": "双11 平台大促与直播加档集中发货"}
    if mid.month == 12 and 8 <= mid.day <= 16:
        return {"tag": "双12备货", "short": "双12", "tone": "peak", "reason": "双12 电商大促叠加年终礼盒预热备货"}
    if (mid.month == 12 and mid.day >= 22) or (mid.month == 1 and mid.day <= 2):
        return {"tag": "双旦备货", "short": "元旦备货", "tone": "peak", "reason": "圣诞/元旦商超堆头备货与年底经销商冲量"}
    if mid.month == 6 and 9 <= mid.day <= 20:
        return {"tag": "618大促", "short": "618", "tone": "peak", "reason": "618 电商年中大促与夏季冷饮旺季启动"}
    if mid.month == 9 and mid.day >= 25:
        return {"tag": "国庆黄金周", "short": "国庆", "tone": "peak", "reason": "国庆旅游零食与冷饮通道补货"}
    if mid.month == 7 and 20 <= mid.day <= 31:
        return {"tag": "暑期高温旺季", "short": "暑期高峰", "tone": "peak", "reason": "三伏高温拉动饮料与休闲零食高频动销"}
    return None


def get_yoy_shift_note(week_start: str) -> str:
    """若当周处于农历春节/中秋窗口且今年与去年农历公历差 >= 7 天，返回清晰同比错位说明。"""
    try:
        d = date.fromisoformat(str(week_start)[:10])
    except ValueError:
        return ""
    mid = _week_mid(d)
    # 检查春节错位
    for yr in (mid.year, mid.year + 1):
        cur_cny = CNY_DATES.get(yr)
        prev_cny = CNY_DATES.get(yr - 1)
        if cur_cny and prev_cny:
            days_cur = (cur_cny - mid).days
            if -14 <= days_cur <= 38:
                shift = (prev_cny.replace(year=yr) - cur_cny).days
                if abs(shift) >= 7:
                    direction = f"提前 {shift} 天" if shift > 0 else f"推迟 {abs(shift)} 天"
                    return f"{yr} 年春节({cur_cny.month}/{cur_cny.day})较上年({prev_cny.month}/{prev_cny.day}){direction}，公历同周存在农历错位"
    # 检查中秋错位
    cur_ma = MID_AUTUMN_DATES.get(mid.year)
    prev_ma = MID_AUTUMN_DATES.get(mid.year - 1)
    if cur_ma and prev_ma:
        days_cur = (cur_ma - mid).days
        if -7 <= days_cur <= 32:
            shift = (prev_ma.replace(year=mid.year) - cur_ma).days
            if abs(shift) >= 7:
                direction = f"提前 {shift} 天" if shift > 0 else f"推迟 {abs(shift)} 天"
                return f"{mid.year} 年中秋({cur_ma.month}/{cur_ma.day})较上年({prev_ma.month}/{prev_ma.day}){direction}"
    return ""


def realistic_sku_weekly_multiplier(
    d: date,
    *,
    category: str,
    archetype: str = "standard",
    channel: str = "",
) -> float:
    """真实食品厂分品类、分需求形态的周度自然需求乘数（均值约 1.0，涵盖节令爬坡/反季互补/月末冲量）。"""
    cny_p = cny_prep_signal(d)
    cny_d = cny_post_dip_signal(d)
    ma_p = mid_autumn_prep_signal(d)
    d11 = double11_signal(d)
    d12 = double12_newyear_signal(d)
    p618 = promo_618_signal(d)
    nd = national_day_signal(d)
    me = month_end_push_signal(d)
    heat = summer_heat_signal(d)  # +1 in late Jul, -1 in late Jan

    # 渠道对月末冲量与电商大促的敏感系数
    ch_me = 1.35 if channel in ("经销商", "商超") else (0.75 if channel == "便利店" else 0.65)
    ch_ec = 1.45 if channel == "电商" else 0.72

    if archetype == "mooncake_gift":
        # 极致中秋月饼礼盒：中秋前 4 周爆发 3.2x，春节少量礼盒 1.25x，其余淡季平稳
        mult = 0.72 + 2.35 * ma_p + 0.45 * cny_p - 0.22 * cny_d + 0.14 * d11 * ch_ec + 0.05 * me * ch_me
    elif archetype == "cny_gift":
        # 强年货节礼盒：春节前 4 周梯度爬坡至 1.85x，中秋 1.40x，双11/双12 1.28x，节后回落至 0.68x
        mult = 0.86 + 0.92 * cny_p - 0.28 * cny_d + 0.52 * ma_p + 0.26 * d11 * ch_ec + 0.24 * d12 + 0.14 * p618 * ch_ec + 0.06 * me * ch_me
    elif archetype == "winter_warm":
        # 冬季暖饮/冲调：秋冬显著走强 (+28%)，盛夏显著回落 (-26%)，年货节额外加温
        mult = 1.00 - 0.27 * heat + 0.34 * cny_p - 0.18 * cny_d + 0.18 * ma_p + 0.16 * d12 + 0.14 * d11 * ch_ec + 0.07 * me * ch_me
    elif archetype == "summer_drink":
        # 夏季冷饮：6~8 月高温爆发 (+42%)，618/国庆带动，冬季回落 (-24%)
        mult = 0.98 + 0.38 * heat + 0.20 * p618 * ch_ec + 0.16 * nd + 0.08 * cny_p - 0.14 * cny_d + 0.06 * me * ch_me
    elif archetype == "pastry_festive":
        # 节令糕点（蛋黄酥/凤梨酥/沙琪玛）：中秋+年货双峰 + 商超月末冲量明显
        mult = 0.92 + 0.48 * cny_p - 0.22 * cny_d + 0.44 * ma_p + 0.22 * d11 * ch_ec + 0.18 * d12 + 0.14 * p618 * ch_ec + 0.08 * me * ch_me
    elif archetype == "candy_festive":
        # 喜糖/糖果：春节年货 + 中秋国庆婚庆季双峰 + 冬季偏旺
        mult = 0.92 - 0.10 * heat + 0.52 * cny_p - 0.24 * cny_d + 0.32 * ma_p + 0.22 * nd + 0.18 * d11 * ch_ec + 0.16 * d12 + 0.07 * me * ch_me
    elif archetype == "evergreen":
        # 常青爆品（肉松小贝/薄荷糖/牛肉粒/每日坚果）：全年月末冲量/月初回落清晰（±8~11%）+ 大促/年货温和抬升
        mult = 0.96 + 0.24 * cny_p - 0.14 * cny_d + 0.18 * ma_p + 0.22 * d11 * ch_ec + 0.15 * d12 + 0.16 * p618 * ch_ec + 0.09 * me * ch_me
    elif category == "礼盒":
        mult = 0.88 + 0.72 * cny_p - 0.25 * cny_d + 0.56 * ma_p + 0.24 * d11 * ch_ec + 0.22 * d12 + 0.12 * p618 * ch_ec + 0.06 * me * ch_me
    elif category == "糕点":
        mult = 0.94 + 0.38 * cny_p - 0.20 * cny_d + 0.34 * ma_p + 0.20 * d11 * ch_ec + 0.17 * d12 + 0.14 * p618 * ch_ec + 0.08 * me * ch_me
    elif category == "糖果":
        mult = 0.93 - 0.08 * heat + 0.46 * cny_p - 0.22 * cny_d + 0.28 * ma_p + 0.18 * nd + 0.18 * d11 * ch_ec + 0.15 * d12 + 0.07 * me * ch_me
    elif category == "饮料":
        mult = 0.99 + 0.30 * heat + 0.18 * p618 * ch_ec + 0.14 * nd + 0.08 * cny_p - 0.14 * cny_d + 0.06 * me * ch_me
    elif category == "冲调":
        mult = 1.00 - 0.24 * heat + 0.30 * cny_p - 0.16 * cny_d + 0.16 * ma_p + 0.15 * d12 + 0.14 * d11 * ch_ec + 0.07 * me * ch_me
    else:
        # 零食等
        mult = 0.95 + 0.28 * cny_p - 0.16 * cny_d + 0.22 * ma_p + 0.22 * d11 * ch_ec + 0.16 * d12 + 0.16 * p618 * ch_ec + 0.08 * me * ch_me

    return max(0.35, float(mult))
