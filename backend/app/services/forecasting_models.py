"""需求预测纯算力模型库与滚动回测核（无状态只读模块，零 DB 写入）。

由 forecasting.py 抽离（Wave 26），包含：
- 多模型算法族（Naive / Holt-Winters / Prophet-style / SARIMA-style / Croston-SBA / LightGBM / Global LightGBM / Analogous）
- SBC 象限分类、非对称残差尺度、滚动交叉验证（Rolling CV）与融合回测
- 历史缺货周次需求自动还原（_impute_stockout_series）与版本解析（_resolve_version）
"""

from __future__ import annotations

import logging
import math
import os
import sqlite3
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

import lightgbm as lgb
import numpy as np

from backend.app.services import seasonal_calendar

_LOG = logging.getLogger(__name__)

# ============================================================================
# 一、真实多模型算法族（无未来泄漏，周度聚合统一口径）
# ============================================================================

def _wape(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    denom = float(np.sum(np.abs(y_true)))
    if denom < 1e-6:
        return 0.0
    return float(np.sum(np.abs(y_true - y_pred)) / denom) * 100.0

def _mae(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    if len(y_true) == 0:
        return 0.0
    return float(np.mean(np.abs(y_true - y_pred)))

def _predict_naive(y: np.ndarray, horizon: int) -> np.ndarray:
    if len(y) == 0:
        return np.zeros(horizon)
    season = min(4, len(y))
    tail = y[-season:]
    return np.array([max(0.0, float(tail[i % season])) for i in range(horizon)], dtype=float)

def _predict_holt_winters(
    y: np.ndarray,
    horizon: int,
    alpha: float = 0.34,
    beta: float = 0.08,
    phi: float = 0.88,
    gamma: float = 0.25,
) -> np.ndarray:
    """带 52 周季节项的阻尼趋势 Holt-Winters（短序列自动退化为双指数阻尼平滑）。"""
    n = len(y)
    if n == 0:
        return np.zeros(horizon)
    if n == 1:
        return np.full(horizon, max(0.0, float(y[0])))

    if n >= 52:
        season_len = 52
        # 初始化 52 周季节因子（3 周温和滤波防单周异常干扰，同时保留真实节庆波峰）
        first_yr = np.maximum(1.0, y[:season_len].astype(float))
        yr_mean = float(np.mean(first_yr)) or 1.0
        raw_s = first_yr / yr_mean
        season = np.ones(season_len, dtype=float)
        for i in range(season_len):
            season[i] = float(
                np.clip(
                    0.2 * raw_s[(i - 1) % season_len] + 0.6 * raw_s[i] + 0.2 * raw_s[(i + 1) % season_len],
                    0.50,
                    2.20,
                )
            )
        season = season / (float(np.mean(season)) or 1.0)
        level = yr_mean
        if n >= 64:
            trend = (float(np.mean(y[season_len : min(n, season_len + 12)])) - float(np.mean(y[:12]))) / season_len
        else:
            trend = 0.0
        for idx in range(season_len, n):
            s_idx = idx % season_len
            s_prev = max(0.35, float(season[s_idx]))
            val = max(0.0, float(y[idx]))
            prev_level = level
            level = alpha * (val / s_prev) + (1.0 - alpha) * (level + phi * trend)
            trend = beta * (level - prev_level) + (1.0 - beta) * phi * trend
            if level > 1e-6:
                season[s_idx] = float(np.clip(gamma * (val / level) + (1.0 - gamma) * s_prev, 0.45, 2.40))
        preds = []
        damp_sum = 0.0
        for h in range(1, horizon + 1):
            damp_sum += phi ** h
            s_val = float(season[(n + h - 1) % season_len])
            preds.append(max(0.0, (level + damp_sum * trend) * s_val))
        return np.asarray(preds, dtype=float)

    level = float(y[0])
    trend = float(y[1] - y[0]) * 0.5
    for val in y[1:]:
        prev_level = level
        level = alpha * float(val) + (1.0 - alpha) * (level + phi * trend)
        trend = beta * (level - prev_level) + (1.0 - beta) * phi * trend
    preds = []
    damp_sum = 0.0
    for h in range(1, horizon + 1):
        damp_sum += phi ** h
        preds.append(max(0.0, level + damp_sum * trend))
    return np.asarray(preds, dtype=float)

def _predict_prophet_style(
    y: np.ndarray,
    horizon: int,
    *,
    hist_dates: list[date] | None = None,
    future_dates: list[date] | None = None,
) -> np.ndarray:
    """Prophet 风格：日历锁定 3 阶傅里叶年季节 + 农历春节/中秋/大促/月末核 + 阻尼趋势。"""
    n = len(y)
    if n < 3:
        return _predict_naive(y, horizon)

    if hist_dates and future_dates and len(hist_dates) == n and len(future_dates) == horizon and n >= 24:
        ref = hist_dates[0]
        t_end = (hist_dates[-1] - ref).days / 365.25
        X = seasonal_calendar.build_seasonal_design_matrix(hist_dates, ref_date=ref, harmonics=3, include_festivals=True)
        Xf = seasonal_calendar.build_seasonal_design_matrix(
            future_dates,
            ref_date=ref,
            harmonics=3,
            include_festivals=True,
            damped_trend_from=t_end,
        )
        _base_reg = [0.0, 0.50, 0.22, 0.22, 0.35, 0.35, 0.55, 0.55, 0.35, 0.40, 0.35, 0.45, 0.45, 0.45, 0.35]
        if X.shape[1] > len(_base_reg):
            _base_reg = _base_reg + [0.45] * (X.shape[1] - len(_base_reg))
        reg = np.diag(_base_reg[: X.shape[1]])
        weights = np.ones(n, dtype=float)
        coef = np.zeros(X.shape[1], dtype=float)
        for _ in range(3):
            Xw = X * weights[:, None]
            try:
                coef = np.linalg.solve(X.T @ Xw + reg, Xw.T @ y)
            except np.linalg.LinAlgError:
                coef = np.linalg.lstsq(X.T @ Xw + reg, Xw.T @ y, rcond=None)[0]
            resid = y - X @ coef
            mad = float(np.median(np.abs(resid - np.median(resid)))) or 1.0
            scale = 1.4826 * mad
            # 温和 Huber 降权（阈值 2.4σ，最低权重 0.35），杜绝把真实节庆尖峰压平
            weights = np.where(
                np.abs(resid) <= 2.4 * scale,
                1.0,
                np.maximum(0.35, (2.4 * scale) / np.maximum(np.abs(resid), 1e-6)),
            )
        fit = np.maximum(0.0, X @ coef)
        raw_pred = np.maximum(0.0, Xf @ coef)
        # 温和近期水平锚定，保留全部季节起伏比例
        if n >= 8:
            recent_fit = float(np.mean(fit[-4:]))
            recent_act = float(np.mean(y[-4:]))
            if recent_fit > 1e-6 and recent_act > 0:
                ratio = float(np.clip(recent_act / recent_fit, 0.88, 1.18))
                raw_pred = raw_pred * (0.65 + 0.35 * ratio)
        return np.maximum(0.0, raw_pred)

    t = np.arange(n, dtype=float)
    tf = np.arange(n, n + horizon, dtype=float)
    if n >= 40:
        period = 52.0
        X = np.column_stack([
            np.ones(n),
            t / period,
            np.sin(2.0 * np.pi * t / period),
            np.cos(2.0 * np.pi * t / period),
            np.sin(4.0 * np.pi * t / period),
            np.cos(4.0 * np.pi * t / period),
            np.sin(6.0 * np.pi * t / period),
            np.cos(6.0 * np.pi * t / period),
        ])
        reg = np.diag([0.0, 0.4, 0.15, 0.15, 0.25, 0.25, 0.4, 0.4])
        coef = np.linalg.solve(X.T @ X + reg, X.T @ y)
        t_last = (n - 1) / period
        tf_damp = t_last + 0.55 * (tf / period - t_last)
        Xf = np.column_stack([
            np.ones(horizon),
            tf_damp,
            np.sin(2.0 * np.pi * tf / period),
            np.cos(2.0 * np.pi * tf / period),
            np.sin(4.0 * np.pi * tf / period),
            np.cos(4.0 * np.pi * tf / period),
            np.sin(6.0 * np.pi * tf / period),
            np.cos(6.0 * np.pi * tf / period),
        ])
        return np.maximum(0.0, Xf @ coef)

    period = 12.0
    X = np.column_stack([
        np.ones(n),
        t / period,
        np.sin(2.0 * np.pi * t / period),
        np.cos(2.0 * np.pi * t / period),
    ])
    reg = np.diag([0.0, 0.25, 0.2, 0.2])
    coef = np.linalg.solve(X.T @ X + reg, X.T @ y)
    Xf = np.column_stack([
        np.ones(horizon),
        tf / period,
        np.sin(2.0 * np.pi * tf / period),
        np.cos(2.0 * np.pi * tf / period),
    ])
    return np.maximum(0.0, Xf @ coef)

def _predict_sarima_style(y: np.ndarray, horizon: int) -> np.ndarray:
    """SARIMA 风格：52 周季节分解锚定 + 去季节残差 AR(2) 自回归。"""
    n = len(y)
    if n < 4:
        return _predict_holt_winters(y, horizon)
    if n >= 56:
        season_len = 52
        # 按年周期位置提取季节均值轮廓
        overall_mu = float(np.mean(y)) or 1.0
        s_buckets: list[list[float]] = [[] for _ in range(season_len)]
        for idx, v in enumerate(y):
            s_buckets[idx % season_len].append(float(v))
        raw_s = np.array([float(np.mean(b)) / overall_mu if b else 1.0 for b in s_buckets], dtype=float)
        season = np.array(
            [
                float(np.clip(0.2 * raw_s[(i - 1) % season_len] + 0.6 * raw_s[i] + 0.2 * raw_s[(i + 1) % season_len], 0.45, 2.30))
                for i in range(season_len)
            ],
            dtype=float,
        )
        season = season / (float(np.mean(season)) or 1.0)
        deseas = np.array([float(y[i]) / max(0.35, float(season[i % season_len])) for i in range(n)], dtype=float)
        mu = float(np.mean(deseas[-min(n, 26) :]))
        yc = deseas - mu
        X = np.column_stack([yc[1:-1], yc[:-2]])
        target = yc[2:]
        reg = np.eye(2) * 0.8
        phi = np.linalg.solve(X.T @ X + reg, X.T @ target)
        buf = list(yc)
        preds = []
        for h in range(horizon):
            nxt = float(phi[0] * buf[-1] + phi[1] * buf[-2])
            nxt = float(np.clip(nxt, -abs(mu) * 0.6, abs(mu) * 0.6))
            buf.append(nxt)
            s_val = float(season[(n + h) % season_len])
            preds.append(max(0.0, (mu + nxt) * s_val))
        return np.asarray(preds, dtype=float)

    mu = float(np.mean(y))
    yc = y - mu
    X = np.column_stack([yc[1:-1], yc[:-2]])
    target = yc[2:]
    reg = np.eye(2) * 0.5
    phi = np.linalg.solve(X.T @ X + reg, X.T @ target)
    buf = list(yc)
    preds = []
    for _ in range(horizon):
        nxt = float(phi[0] * buf[-1] + phi[1] * buf[-2])
        # 限制发散
        nxt = float(np.clip(nxt, -abs(mu) * 0.8, abs(mu) * 0.8))
        buf.append(nxt)
        preds.append(max(0.0, mu + nxt))
    return np.asarray(preds, dtype=float)

def _predict_croston_sba(y: np.ndarray, horizon: int, alpha: float = 0.3) -> np.ndarray:
    """Croston-SBA 间歇需求模型：分别平滑非零需求量与需求间隔。"""
    nonzero_idx = [i for i, v in enumerate(y) if v > 0]
    if not nonzero_idx:
        return np.zeros(horizon)
    z = float(y[nonzero_idx[0]])
    p = max(1.0, float(nonzero_idx[0] + 1))
    last_i = nonzero_idx[0]
    for idx in nonzero_idx[1:]:
        interval = float(idx - last_i)
        z = alpha * float(y[idx]) + (1.0 - alpha) * z
        p = alpha * interval + (1.0 - alpha) * p
        last_i = idx
    # Syntetos-Boylan 近似校正
    rate = (1.0 - alpha / 2.0) * (z / max(p, 1.0))
    # 间歇需求保持稀疏节奏展示（每 round(p) 周出量）
    step = max(2, int(round(p)))
    out = np.zeros(horizon, dtype=float)
    for h in range(horizon):
        if (h + 1) % step == 0:
            out[h] = round(max(0.0, rate * step), 1)
    return out

def _predict_lgbm(
    y: np.ndarray,
    horizon: int,
    *,
    robust: bool = False,
    hist_dates: list[date] | None = None,
    future_dates: list[date] | None = None,
) -> np.ndarray:
    """真实 LightGBM 递归多步预测（融合 52 周滞后 + 农历节令核 + 月末节律特征，支持标准与抗噪 L1 变体）。"""
    n = len(y)
    if n < 6:
        return _predict_holt_winters(y, horizon)

    all_dates: list[date] | None = None
    if hist_dates and future_dates and len(hist_dates) == n and len(future_dates) == horizon:
        all_dates = list(hist_dates) + list(future_dates)

    # 工业级季节残差 Boosting：长序列 + 完整日历日期时，先提取日历锁定季节骨架，再用 LightGBM 学习残差非线性修正
    # 彻底解决树模型多步递归外推坍缩为水平线及无法响应农历漂移的问题
    if all_dates is not None and n >= 52:
        ref = hist_dates[0]
        t_end = (hist_dates[-1] - ref).days / 365.25
        X_cal = seasonal_calendar.build_seasonal_design_matrix(hist_dates, ref_date=ref, harmonics=3, include_festivals=True)
        Xf_cal = seasonal_calendar.build_seasonal_design_matrix(
            future_dates, ref_date=ref, harmonics=3, include_festivals=True, damped_trend_from=t_end
        )
        _base_reg_cal = [0.0, 0.50, 0.22, 0.22, 0.35, 0.35, 0.55, 0.55, 0.35, 0.40, 0.35, 0.45, 0.45, 0.45, 0.35]
        if X_cal.shape[1] > len(_base_reg_cal):
            _base_reg_cal = _base_reg_cal + [0.45] * (X_cal.shape[1] - len(_base_reg_cal))
        reg_cal = np.diag(_base_reg_cal[: X_cal.shape[1]])
        try:
            cal_coef = np.linalg.solve(X_cal.T @ X_cal + reg_cal, X_cal.T @ y)
        except np.linalg.LinAlgError:
            cal_coef = np.linalg.lstsq(X_cal.T @ X_cal + reg_cal, X_cal.T @ y, rcond=None)[0]
        skel_hist = np.maximum(1.0, X_cal @ cal_coef)
        skel_fut = np.maximum(0.0, Xf_cal @ cal_coef)
        resid_y = y - skel_hist

        def _rfeat(series: list[float], idx: int) -> list[float]:
            r1 = series[idx - 1]
            r2 = series[idx - 2] if idx >= 2 else r1
            r3 = series[idx - 3] if idx >= 3 else r2
            rr4 = float(np.mean(series[max(0, idx - 4) : idx]))
            r52 = series[idx - 52] if idx >= 52 else 0.0
            dt = all_dates[idx]
            theta = 2.0 * math.pi * ((dt + timedelta(days=3)).timetuple().tm_yday - 1) / 365.25
            return [
                r1, r2, r3, rr4, r52,
                math.sin(theta), math.cos(theta),
                seasonal_calendar.cny_prep_signal(dt),
                seasonal_calendar.mid_autumn_prep_signal(dt),
                seasonal_calendar.month_end_push_signal(dt),
            ]

        Xr = np.asarray([_rfeat(list(resid_y), i) for i in range(2, n)], dtype=float)
        yr = np.asarray([float(resid_y[i]) for i in range(2, n)], dtype=float)
        r_params: dict[str, Any] = {
            "objective": "regression_l1" if robust else "regression",
            "learning_rate": 0.06,
            "num_leaves": 7,
            "min_data_in_leaf": 4,
            "min_data_in_bin": 1,
            "lambda_l2": 3.0 if robust else 1.5,
            "verbosity": -1,
            "seed": 42 if not robust else 108,
            "deterministic": True,
            "num_threads": 1,
        }
        try:
            rds = lgb.Dataset(Xr, label=yr)
            rmodel = lgb.train(r_params, rds, num_boost_round=32)
            rbuf = [float(v) for v in resid_y]
            out_preds = []
            for h_i in range(horizon):
                rf = np.asarray([_rfeat(rbuf, len(rbuf))], dtype=float)
                rp = float(rmodel.predict(rf)[0]) * (0.88 ** h_i)
                cap_r = max(1.0, float(skel_fut[h_i])) * 0.22
                rp = float(np.clip(rp, -cap_r, cap_r))
                rbuf.append(rp)
                out_preds.append(max(0.0, float(skel_fut[h_i]) + rp))
            return np.asarray(out_preds, dtype=float)
        except Exception as _exc:
            _LOG.warning('LightGBM residual model fallback to skeleton: %s', _exc)
            return np.maximum(0.0, skel_fut)

    def _feat(series: list[float], idx: int) -> list[float]:
        lag1 = series[idx - 1]
        lag2 = series[idx - 2] if idx >= 2 else lag1
        lag3 = series[idx - 3] if idx >= 3 else lag2
        roll4 = float(np.mean(series[max(0, idx - 4) : idx]))
        roll12 = float(np.mean(series[max(0, idx - 12) : idx]))
        lag52 = series[idx - 52] if idx >= 52 else roll4
        lag51 = series[idx - 51] if idx >= 51 else lag52
        lag53 = series[idx - 53] if idx >= 53 else lag52
        slope = lag1 - lag2
        if all_dates and idx < len(all_dates):
            dt = all_dates[idx]
            theta = 2.0 * math.pi * ((dt + timedelta(days=3)).timetuple().tm_yday - 1) / 365.25
            phase_s1, phase_c1 = math.sin(theta), math.cos(theta)
            phase_s2, phase_c2 = math.sin(2.0 * theta), math.cos(2.0 * theta)
            base_f = [lag1, lag2, lag3, roll4, roll12, lag52, lag51, lag53, slope, phase_s1, phase_c1, phase_s2, phase_c2]
            if os.environ.get("PLATFORM_DISABLE_CN_RETAIL_SIGNALS", "").strip() == "1": return base_f
            cny_p = seasonal_calendar.cny_prep_signal(dt)
            cny_d = seasonal_calendar.cny_post_dip_signal(dt)
            ma_p = seasonal_calendar.mid_autumn_prep_signal(dt)
            d11 = seasonal_calendar.double11_signal(dt)
            d12 = seasonal_calendar.double12_newyear_signal(dt)
            me = seasonal_calendar.month_end_push_signal(dt)
            return [*base_f, cny_p, cny_d, ma_p, d11, d12, me]
        period = 52.0 if n >= 40 else 12.0
        phase_s1 = math.sin(2.0 * math.pi * idx / period)
        phase_c1 = math.cos(2.0 * math.pi * idx / period)
        phase_s2 = math.sin(4.0 * math.pi * idx / period)
        phase_c2 = math.cos(4.0 * math.pi * idx / period)
        return [lag1, lag2, lag3, roll4, roll12, lag52, lag51, lag53, slope, phase_s1, phase_c1, phase_s2, phase_c2]

    X_rows = [_feat(list(y), i) for i in range(2, n)]
    y_rows = [float(y[i]) for i in range(2, n)]
    X_arr = np.asarray(X_rows, dtype=float)
    y_arr = np.asarray(y_rows, dtype=float)

    params: dict[str, Any] = {
        "objective": "regression_l1" if robust else "regression",
        "learning_rate": 0.08,
        "num_leaves": 10 if n >= 40 else 5,
        "min_data_in_leaf": 3 if n >= 40 else 2,
        "min_data_in_bin": 1,
        "lambda_l2": 1.6 if robust else 0.4,
        "verbosity": -1,
        "seed": 42 if not robust else 108,
        "deterministic": True,
        "num_threads": 1,
    }
    try:
        ds = lgb.Dataset(X_arr, label=y_arr)
        model = lgb.train(params, ds, num_boost_round=42 if n >= 40 else 25)
    except Exception as _exc:
        _LOG.warning('LightGBM train fallback to Holt-Winters: %s', _exc)
        return _predict_holt_winters(y, horizon)

    buf = [float(v) for v in y]
    preds = []
    for _ in range(horizon):
        f = np.asarray([_feat(buf, len(buf))], dtype=float)
        p = max(0.0, float(model.predict(f)[0]))
        buf.append(p)
        preds.append(p)
    return np.asarray(preds, dtype=float)

# 可配置的行业旺季日历窗口（默认提供通用节庆/年末旺季窗，支持按企业或行业覆写）
DEFAULT_PEAK_CALENDAR: dict[str, tuple[tuple[int, int, int], ...]] = {
    "primary_peak": ((1, 1, 31), (2, 1, 15), (12, 20, 31)),
    "secondary_peak": ((11, 1, 18),),
}

def _in_peak_windows(d: date, windows: tuple[tuple[int, int, int], ...]) -> float:
    for m, d_start, d_end in windows:
        if d.month == m and d_start <= d.day <= d_end:
            return 1.0
    return 0.0

def _calendar_features(
    week_str: str,
    peak_calendar: dict[str, tuple[tuple[int, int, int], ...]] | None = None,
) -> list[float]:
    """提取真实日历与可配置旺季周期特征（月周期正余弦、年周序、主旺季窗、次旺季窗）。"""
    try:
        d = date.fromisoformat(week_str[:10])
    except ValueError:
        return [0.0, 1.0, 0.5, 0.0, 0.0]
    cal = peak_calendar or DEFAULT_PEAK_CALENDAR
    woy = d.isocalendar().week
    m = d.month
    m_sin = math.sin(2.0 * math.pi * m / 12.0)
    m_cos = math.cos(2.0 * math.pi * m / 12.0)
    is_primary_peak = _in_peak_windows(d, cal.get("primary_peak", ()))
    is_secondary_peak = _in_peak_windows(d, cal.get("secondary_peak", ()))
    return [m_sin, m_cos, woy / 52.0, is_primary_peak, is_secondary_peak]

def _predict_lgbm_multivariate(
    y: np.ndarray,
    hist_weeks: list[str],
    future_weeks: list[str],
    exog_hist: np.ndarray | None = None,
    exog_future: np.ndarray | None = None,
    *,
    robust: bool = False,
) -> np.ndarray:
    """多变量 LightGBM：融合滞后销量 + 农历/大促日历特征 + 白名单外生因子。"""
    horizon = len(future_weeks)
    n = len(y)
    if n < 6:
        return _predict_holt_winters(y, horizon)

    has_exog = exog_hist is not None and exog_future is not None and exog_hist.shape[0] == n and exog_hist.shape[1] > 0

    def _row(series: list[float], idx: int, wk: str, ex_vec: list[float] | None) -> list[float]:
        lag1 = series[idx - 1]
        lag2 = series[idx - 2] if idx >= 2 else lag1
        lag3 = series[idx - 3] if idx >= 3 else lag2
        roll4 = float(np.mean(series[max(0, idx - 4) : idx]))
        lag52 = series[idx - 52] if idx >= 52 else roll4
        slope = lag1 - lag2
        base = [lag1, lag2, lag3, roll4, lag52, slope] + _calendar_features(wk)
        if ex_vec:
            base.extend(ex_vec)
        return base

    X_rows = [
        _row(list(y), i, hist_weeks[i], list(exog_hist[i]) if has_exog else None)
        for i in range(2, n)
    ]
    y_rows = [float(y[i]) for i in range(2, n)]

    params: dict[str, Any] = {
        "objective": "regression_l1" if robust else "regression",
        "learning_rate": 0.07,
        "num_leaves": 6,
        "min_data_in_leaf": 2,
        "min_data_in_bin": 1,
        "lambda_l2": 2.0 if robust else 0.8,
        "verbosity": -1,
        "seed": 42 if not robust else 108,
        "deterministic": True,
        "num_threads": 1,
    }
    try:
        model = lgb.train(params, lgb.Dataset(np.asarray(X_rows, dtype=float), label=np.asarray(y_rows, dtype=float)), num_boost_round=30)
    except Exception:
        return _predict_holt_winters(y, horizon)

    buf = [float(v) for v in y]
    preds = []
    for h in range(horizon):
        ex_v = list(exog_future[h]) if (has_exog and exog_future is not None and h < exog_future.shape[0]) else None
        feat = np.asarray([_row(buf, len(buf), future_weeks[h], ex_v)], dtype=float)
        p = max(0.0, float(model.predict(feat)[0]))
        buf.append(p)
        preds.append(p)
    return np.asarray(preds, dtype=float)

def _train_global_lgbm(
    sku_series: dict[str, tuple[list[str], np.ndarray]],
    sku_meta: dict[str, dict[str, str]],
    *,
    max_len: int | None = None,
    cutoff_week: str | None = None,
) -> tuple[lgb.Booster | None, dict[str, int], dict[str, int]]:
    """跨 SKU 全局 LightGBM 模型：在归一化尺度上共享全品类季节性与滞后模式，大幅缓解单 SKU 短样本过拟合。

    cutoff_week / max_len 用于滚动回测折内训练：优先按日历周严格截断 wk < cutoff_week，
    确保不同历史长度 SKU 在同一折内绝不混入折外未来实绩，彻底杜绝未来泄漏。
    """
    cat_vocab: dict[str, int] = {}
    ch_vocab: dict[str, int] = {}
    X_all: list[list[float]] = []
    y_all: list[float] = []

    for sid, (wks, arr) in sku_series.items():
        if cutoff_week:
            keep = [idx for idx, w in enumerate(wks) if str(w) < cutoff_week]
            wks = [wks[idx] for idx in keep]
            arr = arr[keep] if len(keep) else np.asarray([], dtype=float)
        elif max_len is not None:
            wks = wks[:max_len]
            arr = arr[:max_len]
        if len(arr) < 5:
            continue
        mu = float(np.mean(arr))
        if mu <= 1e-6:
            continue
        meta = sku_meta.get(sid, {})
        cat = str(meta.get("category") or "其他")
        ch = str(meta.get("main_channel") or "通用")
        cat_id = cat_vocab.setdefault(cat, len(cat_vocab))
        ch_id = ch_vocab.setdefault(ch, len(ch_vocab))
        norm = arr / mu
        for i in range(2, len(norm)):
            lag1 = float(norm[i - 1])
            lag2 = float(norm[i - 2])
            roll4 = float(np.mean(norm[max(0, i - 4) : i]))
            slope = lag1 - lag2
            X_all.append([lag1, lag2, roll4, slope, float(cat_id), float(ch_id)] + _calendar_features(wks[i]))
            y_all.append(float(norm[i]))

    if len(X_all) < 16:
        return None, cat_vocab, ch_vocab

    params: dict[str, Any] = {
        "objective": "regression_l1",
        "learning_rate": 0.06,
        "num_leaves": 10,
        "min_data_in_leaf": 3,
        "lambda_l2": 1.5,
        "verbosity": -1,
        "seed": 2026,
        "deterministic": True,
        "num_threads": 1,
    }
    try:
        booster = lgb.train(
            params,
            lgb.Dataset(np.asarray(X_all, dtype=float), label=np.asarray(y_all, dtype=float)),
            num_boost_round=40,
        )
        return booster, cat_vocab, ch_vocab
    except Exception:
        return None, cat_vocab, ch_vocab

def _predict_global_lgbm(
    booster: lgb.Booster | None,
    y: np.ndarray,
    future_weeks: list[str],
    cat_id: int,
    ch_id: int,
) -> np.ndarray:
    horizon = len(future_weeks)
    if booster is None or len(y) < 3:
        return _predict_holt_winters(y, horizon)
    mu = float(np.mean(y))
    if mu <= 1e-6:
        return np.zeros(horizon, dtype=float)
    buf = [float(v / mu) for v in y]
    preds = []
    for h in range(horizon):
        lag1 = buf[-1]
        lag2 = buf[-2] if len(buf) >= 2 else lag1
        roll4 = float(np.mean(buf[-4:]))
        slope = lag1 - lag2
        feat = np.asarray([[lag1, lag2, roll4, slope, float(cat_id), float(ch_id)] + _calendar_features(future_weeks[h])], dtype=float)
        p_norm = float(np.clip(booster.predict(feat)[0], 0.05, 3.0))
        buf.append(p_norm)
        preds.append(max(0.0, p_norm * mu))
    return np.asarray(preds, dtype=float)

def _classify_sbc_quadrant(y: np.ndarray) -> str:
    """Syntetos-Boylan-Croston 需求形态四象限分类（用于画像驱动模型路由）。"""
    n = len(y)
    if n < 10:
        return "新品冷启动"
    nz = [float(v) for v in y if v > 0]
    if len(nz) == 0 or (len(nz) / n) <= 0.5:
        return "间歇需求"
    adi = n / max(len(nz), 1)
    cv2 = (float(np.std(nz)) / max(float(np.mean(nz)), 1e-6)) ** 2
    if adi >= 1.32 and cv2 >= 0.49:
        return "块状波动"
    if cv2 >= 0.35:
        return "季节/促销爆发"
    return "平稳常规"

def _asymmetric_residual_scales(t_arr: np.ndarray, p_arr: np.ndarray) -> tuple[float, float, float]:
    """根据滚动回测残差（实际 - 预测）计算整体标准差与非对称下行/上行半离散度 (std, sigma_down, sigma_up)。
    小样本时向整体标准差收缩以保稳健，大样本右偏/大促尖峰商品自动放宽 P90 上行而不误压低 P10。
    """
    resid = t_arr - p_arr
    overall = float(np.std(resid))
    if len(resid) == 0 or overall <= 1e-6:
        return round(overall, 2), round(overall, 2), round(overall, 2)
    pos = resid[resid > 0.0]
    neg = -resid[resid < 0.0]
    up_rms = float(np.sqrt(np.mean(pos * pos))) if len(pos) > 0 else overall
    down_rms = float(np.sqrt(np.mean(neg * neg))) if len(neg) > 0 else overall
    alpha = min(0.65, len(resid) / 12.0)
    sigma_up = (1.0 - alpha) * overall + alpha * up_rms
    sigma_down = (1.0 - alpha) * overall + alpha * down_rms
    # 限幅在整体标准差的 [0.6x, 1.8x]，防止极端离群值导致过宽或坍塌
    sigma_up = min(overall * 1.8, max(overall * 0.6, sigma_up))
    sigma_down = min(overall * 1.8, max(overall * 0.6, sigma_down))
    return round(overall, 2), round(sigma_down, 2), round(sigma_up, 2)

def _rolling_cv_backtest(
    y: np.ndarray,
    hist_weeks: list[str],
    model_name: str,
    peer_curves: list[np.ndarray],
    *,
    global_bundle: tuple[lgb.Booster | None, int, int] | None = None,
    global_series: dict[str, tuple[list[str], np.ndarray]] | None = None,
    sku_meta: dict[str, dict[str, str]] | None = None,
    cat_id: int = 0,
    ch_id: int = 0,
    cat_name: str = "",
    ch_name: str = "",
    fold_booster_cache: dict[str, tuple[lgb.Booster | None, dict[str, int], dict[str, int]]] | None = None,
    exog_hist: np.ndarray | None = None,
    folds: int = 3,
    predict_global_lgbm_fn: Any = None,
) -> tuple[float, float, float, float, float, float]:
    """多窗口滚动时间序列交叉验证（严格无未来泄漏），返回 (WAPE%, MAE, Bias%, 残差标准差, 下行半尺度, 上行半尺度)。

    Global-LGBM 折内训练：按折内验证起始周 cutoff_wk 严格截断所有 SKU 历史（wk < cutoff_wk），
    并通过跨 SKU 共享 fold_booster_cache 按 cutoff_wk 复用折内 booster，兼顾零未来泄漏与 O(folds) 高性能。
    """
    n = len(y)
    if n < 6:
        w, m = _backtest_model(y, model_name, peer_curves)
        fb = round(float(np.std(y)) * 0.25, 2) if n > 1 else 0.0
        return w, m, 0.0, fb, fb, fb

    test_h = min(3, max(1, n // 4))
    max_origins = min(folds, max(1, n - test_h - 4))
    all_true: list[float] = []
    all_pred: list[float] = []
    local_cache = fold_booster_cache if fold_booster_cache is not None else {}

    for offset in range(max_origins):
        end_idx = n - offset
        split_idx = end_idx - test_h
        if split_idx < 4:
            continue
        tr_y = y[:split_idx]
        te_y = y[split_idx:end_idx]
        tr_wks = hist_weeks[:split_idx]
        te_wks = hist_weeks[split_idx:end_idx]

        if model_name == "Global-LGBM":
            if global_series is not None:
                cutoff_wk = str(te_wks[0]) if te_wks else ""
                ckey = f"wk:{cutoff_wk}" if cutoff_wk else f"idx:{split_idx}"
                if ckey not in local_cache:
                    local_cache[ckey] = _train_global_lgbm(
                        global_series,
                        sku_meta or {},
                        max_len=None if cutoff_wk else split_idx,
                        cutoff_week=cutoff_wk or None,
                    )
                fold_booster, fold_cat_vocab, fold_ch_vocab = local_cache[ckey]
                eff_cat_id = fold_cat_vocab.get(cat_name, cat_id) if cat_name else cat_id
                eff_ch_id = fold_ch_vocab.get(ch_name, ch_id) if ch_name else ch_id
                pred = (predict_global_lgbm_fn or _predict_global_lgbm)(fold_booster, tr_y, te_wks, eff_cat_id, eff_ch_id)
            elif global_bundle is not None:
                pred = (predict_global_lgbm_fn or _predict_global_lgbm)(global_bundle[0], tr_y, te_wks, global_bundle[1], global_bundle[2])
            else:
                pred = _forecast_with_model(tr_y, "Holt-Winters", len(te_y), peer_curves)
        elif model_name == "MultiVar-LGBM":
            ex_tr = exog_hist[:split_idx] if exog_hist is not None else None
            ex_te = exog_hist[split_idx:end_idx] if exog_hist is not None else None
            pred = _predict_lgbm_multivariate(tr_y, tr_wks, te_wks, ex_tr, ex_te, robust=False)
        else:
            pred = _forecast_with_model(tr_y, model_name, len(te_y), peer_curves)

        all_true.extend([float(v) for v in te_y])
        all_pred.extend([float(v) for v in pred])

    if not all_true:
        w, m = _backtest_model(y, model_name, peer_curves)
        fb = round(float(np.std(y)) * 0.25, 2) if n > 1 else 0.0
        return w, m, 0.0, fb, fb, fb

    t_arr = np.asarray(all_true, dtype=float)
    p_arr = np.asarray(all_pred, dtype=float)
    denom = float(np.sum(np.abs(t_arr)))
    bias = round(float(np.sum(p_arr - t_arr) / denom) * 100.0, 1) if denom > 1e-6 else 0.0
    resid_std, sigma_down, sigma_up = _asymmetric_residual_scales(t_arr, p_arr)
    return round(_wape(t_arr, p_arr), 1), round(_mae(t_arr, p_arr), 1), bias, resid_std, sigma_down, sigma_up

def _rolling_cv_ensemble_backtest(
    y: np.ndarray,
    hist_weeks: list[str],
    m1: str,
    m2: str,
    a1: float,
    a2: float,
    peer_curves: list[np.ndarray],
    *,
    global_bundle: tuple[lgb.Booster | None, int, int] | None = None,
    global_series: dict[str, tuple[list[str], np.ndarray]] | None = None,
    sku_meta: dict[str, dict[str, str]] | None = None,
    cat_id: int = 0,
    ch_id: int = 0,
    cat_name: str = "",
    ch_name: str = "",
    fold_booster_cache: dict[str, tuple[lgb.Booster | None, dict[str, int], dict[str, int]]] | None = None,
    exog_hist: np.ndarray | None = None,
    folds: int = 3,
) -> tuple[float, float, float, float, float, float]:
    """真实多窗滚动交叉验证评估 Top-2 集成权重 (a1*m1 + a2*m2)，零拍脑袋系数缩放。"""
    n = len(y)
    if n < 6:
        return _rolling_cv_backtest(
            y, hist_weeks, m1, peer_curves, global_bundle=global_bundle,
            global_series=global_series, sku_meta=sku_meta, cat_id=cat_id, ch_id=ch_id,
            cat_name=cat_name, ch_name=ch_name, fold_booster_cache=fold_booster_cache,
            exog_hist=exog_hist, folds=folds,
        )

    test_h = min(3, max(1, n // 4))
    max_origins = min(folds, max(1, n - test_h - 4))
    all_true: list[float] = []
    all_pred: list[float] = []
    local_cache = fold_booster_cache if fold_booster_cache is not None else {}

    def _fold_booster(split_idx: int, te_wks: list[str]) -> tuple[lgb.Booster | None, int, int]:
        if global_series is not None:
            cutoff_wk = str(te_wks[0]) if te_wks else ""
            ckey = f"wk:{cutoff_wk}" if cutoff_wk else f"idx:{split_idx}"
            if ckey not in local_cache:
                local_cache[ckey] = _train_global_lgbm(
                    global_series,
                    sku_meta or {},
                    max_len=None if cutoff_wk else split_idx,
                    cutoff_week=cutoff_wk or None,
                )
            booster, f_cat_vocab, f_ch_vocab = local_cache[ckey]
            eff_cat = f_cat_vocab.get(cat_name, cat_id) if cat_name else cat_id
            eff_ch = f_ch_vocab.get(ch_name, ch_id) if ch_name else ch_id
            return booster, eff_cat, eff_ch
        if global_bundle is not None:
            return global_bundle[0], global_bundle[1], global_bundle[2]
        return None, cat_id, ch_id

    def _run_one(mname: str, tr_y: np.ndarray, tr_wks: list[str], te_wks: list[str], split_idx: int, end_idx: int) -> np.ndarray:
        if mname == "Global-LGBM":
            booster, eff_cat, eff_ch = _fold_booster(split_idx, te_wks)
            if booster is not None:
                return _predict_global_lgbm(booster, tr_y, te_wks, eff_cat, eff_ch)
            return _forecast_with_model(tr_y, "Holt-Winters", len(te_wks), peer_curves)
        if mname == "MultiVar-LGBM":
            ex_tr = exog_hist[:split_idx] if exog_hist is not None else None
            ex_te = exog_hist[split_idx:end_idx] if exog_hist is not None else None
            return _predict_lgbm_multivariate(tr_y, tr_wks, te_wks, ex_tr, ex_te, robust=False)
        return _forecast_with_model(tr_y, mname, len(te_wks), peer_curves)

    for offset in range(max_origins):
        end_idx = n - offset
        split_idx = end_idx - test_h
        if split_idx < 4:
            continue
        tr_y = y[:split_idx]
        te_y = y[split_idx:end_idx]
        tr_wks = hist_weeks[:split_idx]
        te_wks = hist_weeks[split_idx:end_idx]
        p1 = _run_one(m1, tr_y, tr_wks, te_wks, split_idx, end_idx)
        p2 = _run_one(m2, tr_y, tr_wks, te_wks, split_idx, end_idx)
        pred = a1 * p1 + a2 * p2
        all_true.extend([float(v) for v in te_y])
        all_pred.extend([float(v) for v in pred])

    if not all_true:
        return _rolling_cv_backtest(y, hist_weeks, m1, peer_curves, global_bundle=global_bundle, exog_hist=exog_hist, folds=folds)

    t_arr = np.asarray(all_true, dtype=float)
    p_arr = np.asarray(all_pred, dtype=float)
    denom = float(np.sum(np.abs(t_arr)))
    bias = round(float(np.sum(p_arr - t_arr) / denom) * 100.0, 1) if denom > 1e-6 else 0.0
    resid_std, sigma_down, sigma_up = _asymmetric_residual_scales(t_arr, p_arr)
    return round(_wape(t_arr, p_arr), 1), round(_mae(t_arr, p_arr), 1), bias, resid_std, sigma_down, sigma_up

def _measure_realized_event_metrics(
    conn: sqlite3.Connection,
    sku_id: str,
) -> tuple[float | None, float | None, float | None]:
    """仅基于已发生历史出库实绩（forecast_baseline ∩ sales_history ∩ 已采纳事件）计算真实事后含事件 WAPE / FVA / Bias。
    若未来预测周尚未产生真实实绩，诚实返回 (None, None, None)，严禁估算或捏造 FVA。
    """
    ver = _resolve_version(conn, None)
    rows = conn.execute(
        """
        SELECT fb.week_start, fb.baseline_qty,
               SUM(sh.actual_qty) AS actual_qty,
               COALESCE((
                   SELECT SUM(ewi.delta_qty)
                   FROM event_weekly_impacts ewi
                   WHERE ewi.sku_id = fb.sku_id AND ewi.week_start = fb.week_start AND ewi.status = '已采纳'
               ), 0.0) AS ev_delta
        FROM forecast_baseline fb
        JOIN sales_history sh
          ON sh.sku_id = fb.sku_id AND sh.week_start = fb.week_start
         AND sh.is_duplicate = '否' AND sh.actual_qty IS NOT NULL AND sh.actual_qty >= 0
        WHERE fb.sku_id = ? AND fb.version = ?
        GROUP BY fb.version, fb.sku_id, fb.week_start, fb.baseline_qty
        """,
        (sku_id, ver),
    ).fetchall()
    if not rows:
        return None, None, None
    has_event_overlap = any(abs(float(r["ev_delta"] or 0.0)) > 1e-6 for r in rows)
    if not has_event_overlap:
        return None, None, None
    actuals = np.asarray([float(r["actual_qty"] or 0.0) for r in rows], dtype=float)
    denom = float(np.sum(np.abs(actuals)))
    if denom < 1e-6:
        return None, None, None
    base_preds = np.asarray([float(r["baseline_qty"] or 0.0) for r in rows], dtype=float)
    ev_preds = np.asarray([max(0.0, float(r["baseline_qty"] or 0.0) + float(r["ev_delta"] or 0.0)) for r in rows], dtype=float)
    w_base = round(_wape(actuals, base_preds), 1)
    w_ev = round(_wape(actuals, ev_preds), 1)
    fva = round(w_base - w_ev, 1)
    bias_ev = round(float(np.sum(ev_preds - actuals) / denom) * 100.0, 1)
    return w_ev, fva, bias_ev

def _predict_analogous(y_short: np.ndarray, peer_curves: list[np.ndarray], horizon: int) -> np.ndarray:
    """新品冷启动类比品法：从同品类成熟 SKU 借季节曲线并按近几周均值比例缩放。"""
    if not peer_curves:
        return _predict_holt_winters(y_short, horizon)
    valid_peers = [c for c in peer_curves if len(c) >= 6 and np.mean(c) > 0]
    if not valid_peers:
        return _predict_holt_winters(y_short, horizon)
    # 归一化同品类参考曲线
    norm_curves = [c / float(np.mean(c)) for c in valid_peers]
    min_len = min(len(c) for c in norm_curves)
    avg_shape = np.mean([c[-min_len:] for c in norm_curves], axis=0)
    scale = float(np.mean(y_short[-min(4, len(y_short)) :])) if len(y_short) > 0 else float(np.mean(valid_peers[0]))
    preds = []
    for h in range(horizon):
        shape_factor = float(avg_shape[h % len(avg_shape)])
        preds.append(max(0.0, scale * shape_factor))
    return np.asarray(preds, dtype=float)

def _backtest_model(
    y: np.ndarray,
    model_name: str,
    peer_curves: list[np.ndarray],
    *,
    hist_dates: list[date] | None = None,
) -> tuple[float, float]:
    """严格防未来泄漏跨季滚动回测：长序列采用 2 折（近期 4 周 + 前季旺季 4 周），兼顾近期趋势与跨季泛化。"""
    n = len(y)
    if n < 5:
        return 18.0, float(np.std(y)) if n > 1 else 0.0
    # 间歇需求（Croston）按 12 周累计补货窗口评估，避免 4 周单周零值导致分母趋近 0、WAPE 虚高
    if model_name == "Croston" and n >= 24:
        test_h = min(12, max(6, n // 4))
    else:
        test_h = min(4 if n >= 24 else 3, max(1, n // 4))

    def _eval_fold(end_idx: int) -> tuple[np.ndarray, np.ndarray]:
        split_idx = end_idx - test_h
        train = y[:split_idx]
        test = y[split_idx:end_idx]
        tr_dates = hist_dates[:split_idx] if (hist_dates and len(hist_dates) == n) else None
        te_dates = hist_dates[split_idx:end_idx] if (hist_dates and len(hist_dates) == n) else None

        if model_name == "LightGBM":
            pred = _predict_lgbm(train, test_h, robust=False, hist_dates=tr_dates, future_dates=te_dates)
        elif model_name in ("LightGBM-Robust", "XGBoost"):
            pred = _predict_lgbm(train, test_h, robust=True, hist_dates=tr_dates, future_dates=te_dates)
        elif model_name == "Prophet":
            pred = _predict_prophet_style(train, test_h, hist_dates=tr_dates, future_dates=te_dates)
        elif model_name == "SARIMA":
            pred = _predict_sarima_style(train, test_h)
        elif model_name == "Holt-Winters":
            pred = _predict_holt_winters(train, test_h)
        elif model_name == "Croston":
            pred = _predict_croston_sba(train, test_h)
        elif model_name == "类比品":
            pred = _predict_analogous(train, peer_curves, test_h)
        else:
            pred = _predict_naive(train, test_h)
        return test, pred

    folds = [n]
    if n >= 64 and model_name not in ("Croston", "类比品"):
        folds.append(n - 10)  # 覆盖 10 周前中秋旺季窗口，防止只看平淡月错选模型

    all_t: list[float] = []
    all_p: list[float] = []
    for end_i in folds:
        if end_i - test_h < 4:
            continue
        t_f, p_f = _eval_fold(end_i)
        all_t.extend(t_f.tolist())
        all_p.extend(p_f.tolist())
    t_arr = np.asarray(all_t, dtype=float)
    p_arr = np.asarray(all_p, dtype=float)
    if model_name == "Croston" and len(t_arr) >= 6:
        tot_t = float(np.sum(np.abs(t_arr)))
        tot_p = float(np.sum(p_arr))
        cum_wape = (abs(tot_t - tot_p) / tot_t * 100.0) if tot_t > 1e-6 else 0.0
        return round(min(cum_wape, 99.9), 1), round(_mae(t_arr, p_arr), 1)
    return round(_wape(t_arr, p_arr), 1), round(_mae(t_arr, p_arr), 1)

def _forecast_with_model(
    y: np.ndarray,
    model_name: str,
    horizon: int,
    peer_curves: list[np.ndarray],
    *,
    hist_dates: list[date] | None = None,
    future_dates: list[date] | None = None,
) -> np.ndarray:
    if model_name == "LightGBM":
        pred = _predict_lgbm(y, horizon, robust=False, hist_dates=hist_dates, future_dates=future_dates)
    elif model_name in ("LightGBM-Robust", "XGBoost"):
        pred = _predict_lgbm(y, horizon, robust=True, hist_dates=hist_dates, future_dates=future_dates)
    elif model_name == "Prophet":
        pred = _predict_prophet_style(y, horizon, hist_dates=hist_dates, future_dates=future_dates)
    elif model_name == "SARIMA":
        pred = _predict_sarima_style(y, horizon)
    elif model_name == "Holt-Winters":
        pred = _predict_holt_winters(y, horizon)
    elif model_name == "Croston":
        pred = _predict_croston_sba(y, horizon)
    elif model_name == "类比品":
        pred = _predict_analogous(y, peer_curves, horizon)
    else:
        pred = _predict_naive(y, horizon)
    # 防树模型递归坍缩：多步输出近乎常数且历史存在明显季节波动时，改用日历锁定季节分解形状
    if model_name in ("LightGBM", "LightGBM-Robust", "XGBoost") and len(y) >= 24:
        mean_pred = float(np.mean(pred)) if len(pred) else 0.0
        if mean_pred > 0 and float(np.std(pred)) / mean_pred < 0.025:
            seasonal = _predict_prophet_style(y, horizon, hist_dates=hist_dates, future_dates=future_dates)
            if float(np.std(seasonal)) > 1e-6:
                pred = seasonal
    return pred


def _impute_stockout_series(
    raw_pts: list[tuple[str, float, int]],
) -> tuple[list[tuple[str, float]], int]:
    """P1-2 历史缺货需求自动还原：对 stockout_days > 0 的周次按相邻非缺货周均值+按天补齐上限还原真实需求，避免模型把缺货低谷误学为低需求。"""
    if not raw_pts:
        return [], 0
    non_so_vals = [q for _, q, sd in raw_pts if sd <= 0 and q > 0]
    fallback_mean = float(np.mean(non_so_vals)) if non_so_vals else 0.0
    imputed: list[tuple[str, float]] = []
    imputed_cnt = 0
    n = len(raw_pts)
    for idx, (wk, qty, sd) in enumerate(raw_pts):
        val = float(qty)
        if sd > 0 and sd < 7 and val > 0:
            # 局部相邻非缺货周参考均值（前后各 2 周）
            neigh = [
                raw_pts[j][1]
                for j in range(max(0, idx - 2), min(n, idx + 3))
                if j != idx and raw_pts[j][2] <= 0 and raw_pts[j][1] > 0
            ]
            local_ref = float(np.mean(neigh)) if neigh else fallback_mean
            scaled = val * (7.0 / max(1.0, 7.0 - float(sd)))
            # 保守还原：不超过相邻非缺货均值的 1.35 倍，且至少不低于原销量
            restored = max(val, min(scaled, local_ref * 1.35 if local_ref > 0 else scaled))
            if restored > val + 0.5:
                imputed_cnt += 1
            val = round(restored, 2)
        elif sd >= 7:
            neigh = [
                raw_pts[j][1]
                for j in range(max(0, idx - 2), min(n, idx + 3))
                if j != idx and raw_pts[j][2] <= 0 and raw_pts[j][1] > 0
            ]
            local_ref = float(np.mean(neigh)) if neigh else fallback_mean
            if local_ref > val + 0.5:
                val = round(local_ref, 2)
                imputed_cnt += 1
        imputed.append((wk, val))
    return imputed, imputed_cnt

def _resolve_version(conn: sqlite3.Connection, version: str | None) -> str:
    if version:
        exists = conn.execute(
            "SELECT 1 FROM forecast_baseline WHERE version = ? LIMIT 1", (version,)
        ).fetchone()
        if exists:
            return version
    row = conn.execute("SELECT active_version FROM enterprise_config WHERE id = 1").fetchone()
    if row:
        active = str(row["active_version"])
        exists = conn.execute(
            "SELECT 1 FROM forecast_baseline WHERE version = ? LIMIT 1", (active,)
        ).fetchone()
        if exists:
            return active
    return "v1.0"
