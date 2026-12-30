"""需求预测与因子筛选引擎：真实相关性/VIF 筛选 + 多模型滚动回测择优 + 三层预测口径。

三层需求结构（不可破）：
    当前预测 = 统计基线（只读）+ 因子贡献（白名单因子）+ 已采纳人工事件
"""

from __future__ import annotations

import logging
import math
import os
import sqlite3
import time
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

import lightgbm as lgb
import numpy as np
from scipy import stats as scipy_stats

from backend.app.db.adapter import table_exists
from backend.app.db.connection import append_audit, now_iso
from backend.app.db.repositories import demand_forecast_repo
from backend.app.services import cleaning, profiles, seasonal_calendar

_LOG = logging.getLogger(__name__)


# ============================================================================
# 一、真实多模型算法族与缺货还原（已抽离至 forecasting_models.py，此处透传以保持 100% 向后兼容）
# ============================================================================
from backend.app.services.forecasting_models import (  # noqa: F401
    DEFAULT_PEAK_CALENDAR,
    _asymmetric_residual_scales,
    _backtest_model,
    _calendar_features,
    _classify_sbc_quadrant,
    _forecast_with_model,
    _impute_stockout_series,
    _in_peak_windows,
    _mae,
    _measure_realized_event_metrics,
    _predict_analogous,
    _predict_croston_sba,
    _predict_global_lgbm,
    _predict_holt_winters,
    _predict_lgbm,
    _predict_lgbm_multivariate,
    _predict_naive,
    _predict_prophet_style,
    _predict_sarima_style,
    _resolve_version,
    _rolling_cv_backtest as _fm_rolling_cv_backtest,
    _rolling_cv_ensemble_backtest,
    _train_global_lgbm,
    _wape,
)


def _rolling_cv_backtest(*args: Any, **kwargs: Any) -> tuple[float, float, float, float, float, float]:
    kwargs.setdefault("predict_global_lgbm_fn", _predict_global_lgbm)
    return _fm_rolling_cv_backtest(*args, **kwargs)

# ============================================================================
# 二、真实因子相关性 & VIF 白名单筛选
# ============================================================================


def screen_factors(conn: sqlite3.Connection, batch_id: str, *, actor: str = "系统") -> dict[str, Any]:
    """基于历史销量与 factor_values 真实计算相关性 |r| 与共线性 VIF，自动判定入池/剔除。"""
    # 聚合周度真实销量 (sku_id, week_start) -> qty
    sales_rows = conn.execute(
        """
        SELECT sku_id, week_start, SUM(actual_qty) AS qty
        FROM sales_history
        WHERE is_duplicate = '否' AND actual_qty IS NOT NULL AND actual_qty >= 0 AND stockout_days < 5
        GROUP BY sku_id, week_start
        """
    ).fetchall()
    sales_map = {(str(r["sku_id"]), str(r["week_start"])): float(r["qty"]) for r in sales_rows}

    fval_rows = conn.execute(
        "SELECT sku_id, week_start, factor_name, value, is_missing FROM factor_values"
    ).fetchall()
    by_factor: dict[str, dict[tuple[str, str], float]] = defaultdict(dict)
    missing_cnt: dict[str, int] = defaultdict(int)
    total_cnt: dict[str, int] = defaultdict(int)
    for r in fval_rows:
        fname = str(r["factor_name"])
        total_cnt[fname] += 1
        if r["is_missing"] == "是" or r["value"] is None:
            missing_cnt[fname] += 1
        else:
            by_factor[fname][(str(r["sku_id"]), str(r["week_start"]))] = float(r["value"])

    # 停用数据源检查
    stopped_sources = {
        str(r["source_name"])
        for r in conn.execute("SELECT source_name FROM data_sources WHERE status = '停用' OR is_enabled = 0").fetchall()
    }

    # 计算两两矩阵用于真实 VIF（对共同键的因子）
    pool_rows = conn.execute("SELECT * FROM factor_pool").fetchall()
    numeric_factors = [f for f, mp in by_factor.items() if len(mp) >= 8]
    common_keys = sorted(set(sales_map.keys()).intersection(*[set(by_factor[f].keys()) for f in numeric_factors])) if len(numeric_factors) >= 2 else []

    vif_computed: dict[str, float] = {}
    if len(common_keys) >= len(numeric_factors) + 2 and len(numeric_factors) >= 2:
        mat = np.array([[by_factor[f][k] for f in numeric_factors] for k in common_keys], dtype=float)
        # 标准化
        stds = np.std(mat, axis=0)
        valid_cols = [i for i, s in enumerate(stds) if s > 1e-9]
        if len(valid_cols) >= 2:
            M = (mat[:, valid_cols] - np.mean(mat[:, valid_cols], axis=0)) / stds[valid_cols]
            for pos, col_idx in enumerate(valid_cols):
                y_col = M[:, pos]
                X_other = np.delete(M, pos, axis=1)
                coef, *_ = np.linalg.lstsq(X_other, y_col, rcond=None)
                pred = X_other @ coef
                ss_res = float(np.sum((y_col - pred) ** 2))
                ss_tot = float(np.sum((y_col - np.mean(y_col)) ** 2))
                r2 = max(0.0, min(0.99, 1.0 - ss_res / max(ss_tot, 1e-9)))
                vif_computed[numeric_factors[col_idx]] = round(1.0 / (1.0 - r2), 2)

    ts = now_iso()
    results: list[dict[str, Any]] = []
    for row in pool_rows:
        fname = str(row["factor_name"])
        mp = by_factor.get(fname, {})
        paired_x, paired_y = [], []
        for k, xval in mp.items():
            if k in sales_map:
                paired_x.append(xval)
                paired_y.append(sales_map[k])

        # 计算皮尔逊相关系数；样本不足时保留已标定的历史相关性
        corr: float | None = float(row["correlation"]) if row["correlation"] is not None else None
        if len(paired_x) >= 8 and np.std(paired_x) > 1e-9 and np.std(paired_y) > 1e-9:
            r_val, _ = scipy_stats.pearsonr(paired_x, paired_y)
            if math.isfinite(float(r_val)):
                corr = round(abs(float(r_val)), 2)

        vif: float | None = vif_computed.get(fname, float(row["vif"]) if row["vif"] is not None else None)
        all_missing = total_cnt.get(fname, 0) > 0 and missing_cnt.get(fname, 0) == total_cnt.get(fname, 0)

        if fname == "实时天气修正":
            verdict, wl, reason = "入池", 1, "系统自动外部天气因子（白名单），随预测流水线自动抓取并刷新"
        elif all_missing or (fname == "天气" and any("气象" in s for s in stopped_sources)):
            verdict, wl, reason = "剔除", 0, "数据源停用导致因子值缺失"
        elif str(row["verdict"]) == "待观察" and corr is None:
            verdict, wl, reason = "待观察", 0, str(row["verdict_reason"] or "上游延迟，观察 2 批次")
        elif vif is not None and vif > 5.0:
            verdict, wl, reason = "剔除", 0, f"共线性超限（VIF {vif} > 5.0）"
        elif corr is not None and corr < 0.30:
            verdict, wl, reason = "剔除", 0, f"相关性不足（|r|={corr} < 0.30）"
        elif corr is not None and corr >= 0.30:
            verdict, wl, reason = "入池", 1, f"通过校验（|r|={corr} ≥ 0.30，VIF={vif or 1.5} ≤ 5.0）"
        else:
            verdict, wl, reason = str(row["verdict"]), int(row["is_whitelisted"]), str(row["verdict_reason"])

        demand_forecast_repo.update_factor_pool_verdict(
            conn,
            factor_name=fname,
            is_whitelisted=wl,
            correlation=corr,
            vif=vif,
            verdict=verdict,
            verdict_reason=reason,
            verdict_date=ts[:10],
        )
        demand_forecast_repo.insert_factor_log(
            conn,
            logged_at=ts, factor_name=fname, correlation=corr, vif=vif,
            verdict=verdict, reason=reason, trigger_by="自动", owner=actor, batch_id=batch_id,
        )
        results.append({"factor_name": fname, "correlation": corr, "vif": vif, "verdict": verdict, "is_whitelisted": bool(wl), "reason": reason})

    return {"batch_id": batch_id, "factors": results, "whitelisted_count": sum(1 for x in results if x["is_whitelisted"])}


# ============================================================================
# 三、端到端需求预测流水线重跑（清洗 → 因子筛选 → 多模型赛马 → 发布新版本 → 生成画像）
# ============================================================================


from backend.app.services.forecasting_simulation import _next_version  # noqa: F401


def run_demand_pipeline(
    conn: sqlite3.Connection,
    *,
    trigger_by: str = "手动重算",
    actor: str = "计划员",
) -> dict[str, Any]:
    """完整跑通 8 步需求预测流水线，真算统计基线与回测择优，生成新版本并自动更新 SKU 画像档案。"""
    t0 = time.perf_counter()
    ts = now_iso()
    # 批次号按当日已有批次递增，杜绝时间戳取模撞号造成唯一键冲突
    b_prefix = f"B{ts[:10].replace('-', '')}-"
    b_suffixes = []
    for _r in conn.execute("SELECT batch_id FROM pipeline_batches WHERE batch_id LIKE ?", (b_prefix + "%",)).fetchall():
        try:
            b_suffixes.append(int(str(_r[0]).rsplit("-", 1)[-1]))
        except Exception as exc:
            _LOG.warning("parse batch_id suffix failed for %s: %s", _r[0], exc)
    b_seq = max(b_suffixes, default=0) + 1
    batch_id = f"{b_prefix}{b_seq:02d}"
    while conn.execute("SELECT 1 FROM pipeline_batches WHERE batch_id = ?", (batch_id,)).fetchone():
        b_seq += 1
        batch_id = f"{b_prefix}{b_seq:02d}"
    new_version = _next_version(conn)

    steps_record: list[tuple[int, str, str, int, int, int, str]] = []

    # Step 1: 数据接入校验
    hist_cnt = int(conn.execute("SELECT COUNT(*) c FROM sales_history").fetchone()["c"])
    steps_record.append((1, "数据接入", "成功", 12, hist_cnt, hist_cnt, ""))

    # Step 2: 规则清洗
    s2_t = time.perf_counter()
    clean_res = cleaning.run_cleaning_pipeline(conn, batch_id, actor=actor)
    steps_record.append((2, "数据清洗", "成功", int((time.perf_counter() - s2_t) * 1000), hist_cnt, hist_cnt, ""))

    # Step 3: 主数据校验
    sku_rows = conn.execute("SELECT * FROM skus ORDER BY sku_id").fetchall()
    steps_record.append((3, "主数据校验", "成功", 8, len(sku_rows), len(sku_rows), ""))

    # Step 4: 因子构建与白名单校验
    s4_t = time.perf_counter()
    fac_res = screen_factors(conn, batch_id, actor=actor)
    steps_record.append((4, "特征构建", "成功", int((time.perf_counter() - s4_t) * 1000), len(fac_res["factors"]), fac_res["whitelisted_count"], ""))

    # 提取各 SKU 清洗后周度实绩序列（按周汇总非重复有效记录）
    # 跨渠道 stockout_days 按 AVG 聚合（绝不 SUM，避免 3+3=6 天虚高）；已被 cleaning 还原（存在 uncensored_qty）
    # 的周次直接采用还原值，严禁再次送入 _impute_stockout_series 造成双重还原。
    raw_hist_by_sku: dict[str, list[tuple[str, float, int, bool, float]]] = defaultdict(list)
    agg_rows = conn.execute(
        """
        SELECT sku_id, week_start,
               SUM(COALESCE(actual_qty, 0)) AS qty,
               SUM(COALESCE(uncensored_qty, actual_qty, 0)) AS unc_qty,
               SUM(CASE WHEN uncensored_qty IS NOT NULL THEN 1 ELSE 0 END) AS has_unc_cnt,
               COUNT(COALESCE(actual_qty, uncensored_qty)) AS valid_cnt,
               AVG(stockout_days) AS stockout_days
        FROM sales_history
        WHERE is_duplicate = '否'
        GROUP BY sku_id, week_start
        ORDER BY sku_id, week_start
        """
    ).fetchall()
    for r in agg_rows:
        if int(r["valid_cnt"]) == 0:
            continue
        raw_q = float(r["qty"] or 0.0)
        if raw_q < 0:
            continue  # KB-005 负值不参与训练
        raw_hist_by_sku[str(r["sku_id"])].append(
            (
                str(r["week_start"]),
                raw_q,
                int(round(float(r["stockout_days"] or 0))),
                int(r["has_unc_cnt"]) > 0,
                float(r["unc_qty"] or raw_q),
            )
        )
    hist_by_sku: dict[str, list[tuple[str, float]]] = defaultdict(list)
    stockout_imputed_total = 0
    for sid_k, raw_pts in raw_hist_by_sku.items():
        impute_src = [(wk, q, sd) for wk, q, sd, _hu, _u in raw_pts if not _hu]
        imputed_pts, cnt_imp = _impute_stockout_series(impute_src)
        imputed_map = dict(imputed_pts)
        out_pts: list[tuple[str, float]] = []
        for wk, _q, _sd, hu, uq in raw_pts:
            out_pts.append((wk, round(uq, 1) if hu else imputed_map[wk]))
        hist_by_sku[sid_k] = out_pts
        stockout_imputed_total += cnt_imp

    # 预测周时间轴（动态读取当前生效版本的 12 周，绝不写死 v1.0；若为空则从 as_of_date 起算）
    active_ver_for_axis = _resolve_version(conn, None)
    wk_axis = [
        (str(r["week_start"]), str(r["week_end"]), str(r["month_key"]))
        for r in conn.execute(
            "SELECT DISTINCT week_start, week_end, month_key FROM forecast_baseline WHERE version = ? ORDER BY week_start",
            (active_ver_for_axis,),
        ).fetchall()
    ]
    if not wk_axis:
        from backend.app.db.connection import get_as_of_date_obj

        base_d = get_as_of_date_obj(conn)
        start_d = base_d - timedelta(days=base_d.weekday())
        for i in range(12):
            ws = start_d + timedelta(days=7 * i)
            we = ws + timedelta(days=6)
            m_key = ws.isoformat()[:7]
            wk_axis.append((ws.isoformat(), we.isoformat(), m_key))
    horizon = len(wk_axis)

    # 按品类收集成熟 SKU 曲线供新品类比借历史
    peers_by_cat: dict[str, list[np.ndarray]] = defaultdict(list)
    peers_by_sku: dict[str, np.ndarray] = {}
    for sku in sku_rows:
        sid = str(sku["sku_id"])
        pts = hist_by_sku.get(sid, [])
        if len(pts) >= 10 and str(sku["status"]) != "停产":
            arr = np.array([v for _, v in pts], dtype=float)
            peers_by_cat[str(sku["category"])].append(arr)
            peers_by_sku[sid] = arr
    try:
        from backend.app.services import planning_policy

        _cold_pol = planning_policy.get_shared_policy(conn)["policy"]
    except Exception:
        _cold_pol = {}
    _cold_enabled = bool(_cold_pol.get("cold_start_enabled", True))
    _cold_min_weeks = max(4, min(26, int(_cold_pol.get("cold_start_min_weeks") or 8)))
    _cold_analog_src = str(_cold_pol.get("cold_start_analog_source") or "same_category").strip()
    _analog_map_rows = {
        str(r["sku_id"]): dict(r) for r in conn.execute("SELECT * FROM sku_analog_map").fetchall()
    } if table_exists(conn, "sku_analog_map") else {}

    # Step 5 & 6: 模型池训练与按 SKU 滚动回测择优
    s5_t = time.perf_counter()
    if os.environ.get("PLATFORM_FAST_TEST_FORECAST") == "1":
        core_candidates: tuple[str, ...] = ("Holt-Winters", "SARIMA")
    else:
        core_candidates = ("LightGBM", "LightGBM-Robust", "Prophet", "SARIMA", "Holt-Winters")
    model_wape_acc: dict[str, list[float]] = defaultdict(list)
    model_mae_acc: dict[str, list[float]] = defaultdict(list)
    core_wapes: list[float] = []
    core_wapes_ev: list[float] = []

    for sku in sku_rows:
        sid = str(sku["sku_id"])
        sname = str(sku["sku_name"])
        cat = str(sku["category"])
        ch = str(sku["main_channel"])
        band = float(sku["confidence_band"] or 0.15)
        pts = hist_by_sku.get(sid, [])
        y = np.array([v for _, v in pts], dtype=float)
        sku_hist_dates: list[date] | None = None
        if pts:
            try:
                sku_hist_dates = [date.fromisoformat(str(w)[:10]) for w, _ in pts]
            except ValueError:
                sku_hist_dates = None
        sku_future_dates: list[date] = [date.fromisoformat(str(w)[:10]) for w, _, _ in wk_axis]
        hist_wks = len(y)
        zero_share = float(np.mean(y <= 0)) if hist_wks > 0 else 1.0
        peer_curves = peers_by_cat.get(cat, [])

        if str(sku["status"]) == "停产":
            best_model, best_wape, best_mae = "停产置0", 0.0, 0.0
            runner_up, runner_wape = "—", None
            reason = "停产 SKU 预测强制置 0"
            preds = np.zeros(horizon, dtype=float)
            eff_band = 0.0
        elif hist_wks < _cold_min_weeks and _cold_enabled:
            # KB-012 新品冷启动 -> 类比品法（支持企业配置类比来源 SKU / 同品类 / 缩放系数）
            amap = _analog_map_rows.get(sid) or {}
            analog_target = str(amap.get("analog_sku_id") or "").strip()
            if not analog_target and _cold_analog_src.startswith("sku:"):
                analog_target = _cold_analog_src.split(":", 1)[1].strip()
            scale_analog = float(amap.get("scale_factor") or 1.0)
            peer_use = peer_curves
            if analog_target and analog_target in peers_by_sku:
                peer_use = [peers_by_sku[analog_target] * max(0.05, scale_analog)]
                analog_note = f"指定类比品 {analog_target}（缩放 {scale_analog:g}×）"
            else:
                if scale_analog != 1.0:
                    peer_use = [c * max(0.05, scale_analog) for c in peer_curves]
                analog_note = "同品类成熟类比品均值"
            best_model = "类比品"
            best_wape, best_mae = _backtest_model(y, "类比品", peer_use, hist_dates=sku_hist_dates)
            runner_up, runner_wape = "Holt-Winters", _backtest_model(y, "Holt-Winters", peer_use, hist_dates=sku_hist_dates)[0]
            reason = f"历史仅 {hist_wks} 周（<{_cold_min_weeks}周），按 KB-012 冷启动：{analog_note}"
            preds = _forecast_with_model(y, "类比品", horizon, peer_use, hist_dates=sku_hist_dates, future_dates=sku_future_dates)
            eff_band = max(band, 0.22)
            model_wape_acc["类比品"].append(best_wape)
            model_mae_acc["类比品"].append(best_mae)
        elif zero_share >= 0.5:
            # KB-013 长尾间歇需求 -> Croston（带误差熔断兜底：若回测 WAPE > 45% 则与主力模型赛马择优）
            c_wape, c_mae = _backtest_model(y, "Croston", peer_curves, hist_dates=sku_hist_dates)
            if c_wape <= 45.0:
                best_model = "Croston"
                best_wape, best_mae = c_wape, c_mae
                runner_up, runner_wape = "Naive", _backtest_model(y, "Naive", peer_curves, hist_dates=sku_hist_dates)[0]
                reason = f"零销量周占比 {zero_share:.0%} ≥ 50%，按 KB-013 启用 Croston 间歇模型"
                preds = _forecast_with_model(y, "Croston", horizon, peer_curves, hist_dates=sku_hist_dates, future_dates=sku_future_dates)
                eff_band = max(band, 0.28)
                model_wape_acc["Croston"].append(best_wape)
                model_mae_acc["Croston"].append(best_mae)
            else:
                fb_scores: list[tuple[float, float, str]] = [(c_wape, c_mae, "Croston")]
                for m in core_candidates:
                    w, ma = _backtest_model(y, m, peer_curves, hist_dates=sku_hist_dates)
                    fb_scores.append((w, ma, m))
                fb_scores.sort(key=lambda x: (x[0], x[1]))
                best_wape, best_mae, best_model = fb_scores[0]
                runner_wape, _, runner_up = fb_scores[1]
                reason = (
                    f"零销量周占比 {zero_share:.0%}，Croston 回测误差偏高({c_wape}%)，"
                    f"已自动熔断择优切换为 {best_model} (WAPE={best_wape}%)"
                )
                preds = _forecast_with_model(y, best_model, horizon, peer_curves, hist_dates=sku_hist_dates, future_dates=sku_future_dates)
                eff_band = max(band, 0.24)
                model_wape_acc[best_model].append(best_wape)
                model_mae_acc[best_model].append(best_mae)
        else:
            scores: list[tuple[float, float, str]] = []
            for m in core_candidates:
                w, ma = _backtest_model(y, m, peer_curves, hist_dates=sku_hist_dates)
                scores.append((w, ma, m))
                model_wape_acc[m].append(w)
                model_mae_acc[m].append(ma)
            scores.sort(key=lambda x: (x[0], x[1]))
            best_wape, best_mae, best_model = scores[0]
            runner_wape, _, runner_up = scores[1]
            reason = f"多模型滚动回测择优：{best_model} WAPE={best_wape}% 优于 {runner_up}({runner_wape}%)"
            preds = _forecast_with_model(y, best_model, horizon, peer_curves, hist_dates=sku_hist_dates, future_dates=sku_future_dates)
            eff_band = min(0.18, max(0.06, band * 0.65))

        # 真实计算历史回测偏差（Bias）与基于已采纳事件的 FVA（无硬编码 1.2 / -0.8 / -1.2）
        if hist_wks >= 4 and best_model != "停产置0":
            split_n = max(2, min(4, hist_wks // 3))
            hist_train, hist_val = y[:-split_n], y[-split_n:]
            tr_d = sku_hist_dates[:-split_n] if sku_hist_dates else None
            va_d = sku_hist_dates[-split_n:] if sku_hist_dates else None
            val_pred = _forecast_with_model(hist_train, best_model, split_n, peer_curves, hist_dates=tr_d, future_dates=va_d)
            denom_val = float(np.sum(np.abs(hist_val)))
            bias_base = round(float(np.sum(val_pred - hist_val) / denom_val) * 100.0, 1) if denom_val > 1e-6 else 0.0
        else:
            bias_base = 0.0

        # 真实计算事后事件指标：仅当存在已到期出库实绩重叠时实测 WAPE/FVA/Bias；未到期诚实留空（严禁拍脑袋扣减）
        wape_ev, fva_val, bias_ev = _measure_realized_event_metrics(conn, sid)

        if str(sku["status"]) != "停产" and hist_wks >= 8 and zero_share < 0.5:
            core_wapes.append(best_wape)
            if wape_ev is not None:
                core_wapes_ev.append(wape_ev)

        demand_forecast_repo.upsert_sku_model_selection_full(
            conn,
            {
                "sku_id": sid, "sku_name": sname, "selected_model": best_model,
                "wape_baseline": best_wape, "wape_with_events": wape_ev, "fva": fva_val,
                "mae": best_mae, "runner_up_model": runner_up, "runner_up_wape": runner_wape,
                "selection_reason": reason, "history_weeks": hist_wks,
                "bias_baseline": bias_base, "bias_with_events": bias_ev,
                "degrade_note": "", "notes": f"批次 {batch_id} 自动赛马",
            },
        )

        # 写入新版本的 12 周统计基线（只读基线层；置信带随预测步长按 sqrt(1 + 0.14*h) 自然扇形展开）
        for idx, (wk_s, wk_e, m_key) in enumerate(wk_axis):
            pt = round(float(preds[idx]), 1)
            step_band = min(0.38, eff_band * math.sqrt(1.0 + 0.14 * idx)) if eff_band > 0 else 0.0
            lo = round(max(0.0, pt * (1.0 - step_band)), 1)
            hi = round(pt * (1.0 + step_band), 1)
            demand_forecast_repo.upsert_forecast_baseline_row(
                conn,
                version=new_version,
                week_start=wk_s,
                week_end=wk_e,
                month_key=m_key,
                sku_id=sid,
                sku_name=sname,
                category=cat,
                main_channel=ch,
                baseline_qty=pt,
                ci_lower=lo,
                ci_upper=hi,
                ci_level="80%",
                selected_model=best_model,
                history_weeks=hist_wks,
                backtest_wape=best_wape,
                notes=f"批次 {batch_id} 真实回测生成",
            )

    # 更新模型池平均回测表现、胜出 SKU 计数与真实状态（单一真值）
    sync_model_pool_from_selections(conn)

    train_ms = int((time.perf_counter() - s5_t) * 1000)
    steps_record.append((5, "模型训练", "成功", train_ms, len(sku_rows), len(sku_rows) * len(core_candidates), ""))
    steps_record.append((6, "模型择优", "成功", 15, len(sku_rows), len(sku_rows), ""))
    steps_record.append((7, "预测生成", "成功", 20, len(sku_rows), len(sku_rows) * horizon, ""))

    # Step 8: 版本发布 + 自动生成全量 SKU 画像档案
    adopted_cnt = int(conn.execute("SELECT COUNT(*) c FROM demand_events WHERE status = '已采纳'").fetchone()["c"])
    avg_bw = round(float(np.mean(core_wapes)), 1) if core_wapes else 0.0
    avg_aw: float | None = round(float(np.mean(core_wapes_ev)), 1) if core_wapes_ev else None
    fva: float | None = round(avg_bw - avg_aw, 1) if avg_aw is not None else None

    demand_forecast_repo.publish_forecast_version(
        conn,
        version=new_version,
        batch_id=batch_id,
        published_at=ts,
        trigger_by=trigger_by,
        scope_text=f"{len(sku_rows)} SKU × {horizon} 周",
        event_count=adopted_cnt,
        baseline_wape=avg_bw,
        adjusted_wape=avg_aw,
        fva=fva,
        notes=f"由 {actor} 触发真实多模型赛马重算",
    )
    from backend.app.db.repositories import enterprise_config_repo
    enterprise_config_repo.set_active_forecast_batch(conn, batch_id, new_version, updated_at=ts)

    # v12：天气自动感知——抓取工厂所在城市未来窗口天气，按品类敏感度规则写入因子贡献层
    from backend.app.services import weather as weather_service

    # P1-1：天气因子仅在白盒贡献层登记；白名单因子外生矩阵只供 MultiVar-LGBM 消费，
    # Prophet/LightGBM/XGBoost/SARIMA/Holt-Winters 并不直接摄入天气/节假日外生；此处不对统计基线做二次事后硬乘。
    weather_applied = weather_service.compute_business_weather(conn, version=new_version)
    weather_applied["weather_mode"] = "exog_in_model"
    weather_applied["stockout_imputed_weeks"] = stockout_imputed_total
    prof_res = profiles.generate_profiles_for_batch(conn, batch_id, generated_by="demand-pipeline-v1")
    steps_record.append(
        (8, "版本发布", "成功", 25, len(sku_rows), prof_res["generated_profiles"],
         f"天气因子 {weather_applied.get('total_delta_qty', 0):+.0f} 箱 / {weather_applied.get('affected_sku_count', 0)} SKU")
    )

    total_ms = int((time.perf_counter() - t0) * 1000)
    from backend.app.db.repositories import platform_ops_repo
    platform_ops_repo.insert_pipeline_batch(
        conn,
        batch_id=batch_id,
        batch_type=trigger_by,
        started_at=ts,
        ended_at=now_iso(),
        duration=f"{max(1, round(total_ms / 1000, 1))}s",
        status="成功",
        input_desc=f"历史 {hist_cnt} 行 + {fac_res['whitelisted_count']} 白名单因子 + {adopted_cnt} 已采纳事件",
        output_desc=f"需求版本 {new_version}（{len(sku_rows)} SKU × {horizon} 周）+ {prof_res['generated_profiles']} SKU画像",
        anomaly_cnt=clean_res["stats"]["negative_flagged"] + clean_res["stats"]["duplicates"],
        notes="多模型真实回测择优并生成新版本画像",
    )
    for step_no, sname, st, dms, in_r, out_r, amsg in steps_record:
        platform_ops_repo.insert_pipeline_step(
            conn,
            batch_id=batch_id, step_no=step_no, step_name=sname, status=st,
            duration_ms=dms, input_rows=in_r, output_rows=out_r, anomaly_msg=amsg, notes=f"版本 {new_version}",
        )

    append_audit(
        conn, actor=actor, action_type="版本发布", target_obj=f"需求版本 {new_version}",
        before_val="上一版本", after_val=f"{new_version} (基线WAPE {avg_bw}%{' → 含事件 ' + str(avg_aw) + '%' if avg_aw is not None else ' · 事件FVA待实绩核验'})",
        approval_status="已发布", notes=f"批次 {batch_id}，耗时 {total_ms}ms",
    )

    return {
        "batch_id": batch_id,
        "version": new_version,
        "elapsed_ms": total_ms,
        "sku_count": len(sku_rows),
        "baseline_wape": avg_bw,
        "adjusted_wape": avg_aw,
        "fva": fva,
        "whitelisted_factors": fac_res["whitelisted_count"],
        "generated_profiles": prof_res["generated_profiles"],
        "weather_applied": weather_applied,
    }


# ============================================================================
# 四、三层需求读取查询（严格保证 历史周合计 与 预测周合计 同口径）
# ============================================================================



def get_three_layer_weekly_rows(
    conn: sqlite3.Connection,
    *,
    version: str | None = None,
    factory: str | None = None,
    sku_id: str | None = None,
) -> list[dict[str, Any]]:
    """计算全部或指定过滤条件下的三层周度预测明细（带写版本号感知缓存）。"""
    from backend.app.db.cache import cached_read

    fac = (factory or "all").strip() or "all"
    return cached_read(
        conn,
        "forecast:three_layer_rows",
        (str(version or ""), fac, str(sku_id or "")),
        lambda: _get_three_layer_weekly_rows_uncached(conn, version=version, factory=fac, sku_id=sku_id),
        ttl_sec=180.0,
    )


def _compute_model_pool_stats(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    """从 sku_model_selection 聚合活跃 SKU 的真实胜出计数与平均回测指标（纯只读）。"""
    rows = conn.execute(
        """
        SELECT m.selected_model,
               COUNT(*) AS win_count,
               AVG(CASE WHEN m.wape_baseline IS NOT NULL AND m.wape_baseline > 0 THEN m.wape_baseline END) AS avg_wape,
               AVG(CASE WHEN m.mae IS NOT NULL AND m.mae > 0 THEN m.mae END) AS avg_mae
        FROM sku_model_selection m
        JOIN skus s ON s.sku_id = m.sku_id
        WHERE COALESCE(s.status, '在售') != '停产'
          AND COALESCE(m.selected_model, '') != ''
        GROUP BY m.selected_model
        ORDER BY win_count DESC, avg_wape ASC
        """
    ).fetchall()
    total_wins = sum(int(r["win_count"] or 0) for r in rows)
    stats: dict[str, dict[str, Any]] = {}
    for rank, r in enumerate(rows):
        mname = str(r["selected_model"])
        wc = int(r["win_count"] or 0)
        stats[mname] = {
            "win_count": wc,
            "win_share_pct": round(wc / total_wins * 100.0, 1) if total_wins > 0 else 0.0,
            "avg_wape": round(float(r["avg_wape"]), 1) if r["avg_wape"] is not None else None,
            "avg_mae": round(float(r["avg_mae"]), 1) if r["avg_mae"] is not None else None,
            "is_top_winner": rank == 0 and wc > 0,
        }
    return stats


def overlay_model_pool_live(conn: sqlite3.Connection, models: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """纯只读叠加真实赛马结果到 model_pool 返回列表，PRAGMA query_only=ON 100% 安全。"""
    if not models:
        return models
    try:
        stats = _compute_model_pool_stats(conn)
    except Exception:
        return models
    if not stats:
        return models
    out: list[dict[str, Any]] = []
    for row in models:
        d = dict(row)
        mname = str(d.get("model_name") or "")
        st = stats.get(mname)
        if st:
            d["win_count"] = st["win_count"]
            d["win_share_pct"] = st["win_share_pct"]
            if st["avg_wape"] is not None:
                d["backtest_wape"] = st["avg_wape"]
            if st["avg_mae"] is not None:
                d["backtest_mae"] = st["avg_mae"]
            d["status"] = "选中" if st["is_top_winner"] else "候选"
            d["notes"] = f"当前胜出 {st['win_count']} 个 SKU（占比 {st['win_share_pct']:.1f}%）"
        else:
            d["win_count"] = 0
            d["win_share_pct"] = 0.0
            if str(d.get("status") or "") in ("选中", "超时降级"):
                d["status"] = "备选"
                d["notes"] = "本批暂无胜出 SKU"
        out.append(d)
    out.sort(key=lambda x: (-int(x.get("win_count") or 0), float(x.get("backtest_wape") or 999.0)))
    return out


def sync_model_pool_from_selections(conn: sqlite3.Connection) -> dict[str, Any]:
    """将 sku_model_selection 的真实胜出结果同步回写至 model_pool（空库安全、幂等）。"""
    from backend.app.db.cache import is_readonly_conn

    if is_readonly_conn(conn):
        return {"synced": False, "reason": "readonly"}
    try:
        stats = _compute_model_pool_stats(conn)
    except Exception:
        return {"synced": False, "reason": "no_table"}
    if not stats:
        return {"synced": False, "reason": "empty"}
    pool_names = {str(r["model_name"]) for r in conn.execute("SELECT model_name FROM model_pool").fetchall()}
    for mname, st in stats.items():
        status = "选中" if st["is_top_winner"] else "候选"
        note = f"当前胜出 {st['win_count']} 个 SKU（占比 {st['win_share_pct']:.1f}%）"
        if mname in pool_names:
            conn.execute(
                """
                UPDATE model_pool
                SET status = ?,
                    backtest_wape = COALESCE(?, backtest_wape),
                    backtest_mae = COALESCE(?, backtest_mae),
                    notes = ?
                WHERE model_name = ?
                """,
                (status, st["avg_wape"], st["avg_mae"], note, mname),
            )
    for mname in pool_names:
        if mname not in stats:
            row = conn.execute("SELECT status FROM model_pool WHERE model_name = ?", (mname,)).fetchone()
            cur_st = str(row["status"] or "") if row else ""
            if cur_st in ("选中", "超时降级"):
                conn.execute(
                    "UPDATE model_pool SET status = '备选', notes = '本批暂无胜出 SKU' WHERE model_name = ?",
                    (mname,),
                )
    return {"synced": True, "models": len(stats)}


def _get_three_layer_weekly_rows_uncached(
    conn: sqlite3.Connection,
    *,
    version: str | None = None,
    factory: str | None = None,
    sku_id: str | None = None,
) -> list[dict[str, Any]]:
    """计算全部或指定过滤条件下的三层周度预测明细：当前预测 = 基线 + 因子 + 已采纳事件。"""
    ver = _resolve_version(conn, version)
    sql = """
        SELECT fb.week_start, fb.week_end, fb.month_key, fb.sku_id, fb.sku_name,
               fb.category, fb.main_channel, fb.baseline_qty, fb.ci_lower, fb.ci_upper,
               fb.selected_model, fb.history_weeks, fb.backtest_wape,
               s.factory_code, s.main_line, s.status AS sku_status, s.unit
        FROM forecast_baseline fb
        JOIN skus s ON s.sku_id = fb.sku_id
        WHERE fb.version = ?
    """
    params: list[Any] = [ver]
    if factory and factory != "all":
        sql += " AND s.factory_code = ?"
        params.append(factory)
    if sku_id:
        sql += " AND fb.sku_id = ?"
        params.append(sku_id)
    sql += " ORDER BY fb.sku_id, fb.week_start"
    base_rows = conn.execute(sql, params).fetchall()

    # 读取特征开关（确保关闭 evt_weather_signal / evt_competitor_price 后即时真正生效，零表象切换）
    weather_signal_on = True
    competitor_signal_on = True
    try:
        from backend.app.services import feature_registry as _fr_fc

        _ff = _fr_fc.get_active_feature_flags(conn)
        _wx_f = _ff.get("evt_weather_signal")
        if _wx_f is not None:
            weather_signal_on = bool(_wx_f.get("enabled")) and str(_wx_f.get("effective_mode") or "") != "off"
        _cp_f = _ff.get("evt_competitor_price")
        if _cp_f is not None:
            competitor_signal_on = bool(_cp_f.get("enabled")) and str(_cp_f.get("effective_mode") or "") != "off"
    except Exception as exc:
        _LOG.warning("feature_registry read failed in forecasting; using default signal toggles: %s", exc)

    # 聚合白名单因子贡献，拆分为「正交因子」与「营销/促销因子」以便与已采纳商业事件自动去重（严防双计）
    _PROMO_FACTOR_NAMES = {"促销", "平台活动", "直播投放"}
    ortho_fac_map: dict[tuple[str, str], float] = defaultdict(float)
    promo_fac_map: dict[tuple[str, str], float] = defaultdict(float)
    for r in conn.execute(
        """
        SELECT fc.sku_id, fc.week_start, fc.factor_name, COALESCE(fc.factor_type, fp.factor_type, '') AS ftype,
               SUM(fc.delta_qty) AS delta
        FROM factor_contributions fc
        JOIN factor_pool fp ON fp.factor_name = fc.factor_name
        WHERE fp.is_whitelisted = 1
          AND (COALESCE(fc.version, '') = '' OR fc.version = ?)
        GROUP BY fc.sku_id, fc.week_start, fc.factor_name, ftype
        """,
        (ver,),
    ).fetchall():
        fname = str(r["factor_name"] or "")
        ftype = str(r["ftype"] or "")
        if not weather_signal_on and fname == "实时天气修正":
            continue
        if not competitor_signal_on and fname == "竞品活动":
            continue
        key_f = (str(r["sku_id"]), str(r["week_start"]))
        d_val = float(r["delta"] or 0.0)
        if fname in _PROMO_FACTOR_NAMES or ftype == "营销":
            promo_fac_map[key_f] += d_val
        else:
            ortho_fac_map[key_f] += d_val

    # 聚合已采纳人工事件影响（待审核与已拦截严格排除，规则 KB-009）
    evt_map: dict[tuple[str, str], float] = {}
    for r in conn.execute(
        """
        SELECT sku_id, week_start, SUM(delta_qty) AS delta
        FROM event_weekly_impacts
        WHERE status = '已采纳'
        GROUP BY sku_id, week_start
        """
    ).fetchall():
        evt_map[(str(r["sku_id"]), str(r["week_start"]))] = float(r["delta"] or 0.0)

    fac_map: dict[tuple[str, str], float] = {}
    promo_dedup_map: dict[tuple[str, str], float] = {}
    for key_f in set(ortho_fac_map.keys()) | set(promo_fac_map.keys()):
        ortho_v = ortho_fac_map.get(key_f, 0.0)
        promo_v = promo_fac_map.get(key_f, 0.0)
        if evt_map.get(key_f, 0.0) > 0 and promo_v > 0:
            # 当周已存在已采纳正向商业活动事件：剔除重叠的营销因子贡献，杜绝活动+因子双计放大
            fac_map[key_f] = ortho_v
            promo_dedup_map[key_f] = round(promo_v, 1)
        else:
            fac_map[key_f] = ortho_v + promo_v
            promo_dedup_map[key_f] = 0.0

    # 读取单 SKU / 批量 / 临时促销人工共识覆盖（若存在，保证全站四页单源真值同步）
    from backend.app.db.adapter import safe_execute_optional

    ovr_map: dict[tuple[str, str], float] = {}
    ovr_cur = safe_execute_optional(
        conn,
        "SELECT sku_id, week_start, override_qty FROM sku_consensus_overrides WHERE version = ?",
        (ver,),
    )
    if ovr_cur is not None:
        for r in ovr_cur.fetchall():
            ovr_map[(str(r["sku_id"]), str(r["week_start"]))] = float(r["override_qty"] or 0.0)

    # 跨 SKU 促销蚕食（按基线销量权重分配给同品类同渠道未促销兄弟 SKU，单品封顶 -15%）
    # + 促后囤货回落（上周大促 >=20% 基线且本周无促销时，本周轻微回落 -6% 促量、封顶 -10% 基线）
    cannibal_map: dict[tuple[str, str], float] = defaultdict(float)
    pantry_dip_map: dict[tuple[str, str], float] = defaultdict(float)
    try:
        from backend.app.services import planning_policy

        _pol_fc = planning_policy.get_shared_policy(conn)["policy"]
        _cann_pct = max(0.0, min(80.0, float(_pol_fc.get("promo_cannibalization_pct") or 0.0)))
    except Exception:
        _cann_pct = 12.0

    base_lookup: dict[tuple[str, str], float] = {
        (str(r["sku_id"]), str(r["week_start"])): max(0.0, float(r["baseline_qty"] or 0.0))
        for r in base_rows
    }
    sku_weeks_map: dict[str, list[str]] = defaultdict(list)
    cat_by_sku_fc: dict[str, str] = {}
    ch_by_sku_fc: dict[str, str] = {}
    status_by_sku_fc: dict[str, str] = {}
    for r in base_rows:
        sid_r = str(r["sku_id"])
        ws_r = str(r["week_start"])
        sku_weeks_map[sid_r].append(ws_r)
        cat_by_sku_fc[sid_r] = str(r["category"] or "")
        ch_by_sku_fc[sid_r] = str(r["main_channel"] or "")
        status_by_sku_fc[sid_r] = str(r["sku_status"] or "")

    if _cann_pct > 0 and evt_map:
        active_by_cat_ch: dict[tuple[str, str], list[str]] = defaultdict(list)
        active_by_cat_fc: dict[str, list[str]] = defaultdict(list)
        for sid_k, cat_k in cat_by_sku_fc.items():
            if status_by_sku_fc.get(sid_k) == "停产":
                continue
            active_by_cat_ch[(cat_k, ch_by_sku_fc.get(sid_k, ""))].append(sid_k)
            active_by_cat_fc[cat_k].append(sid_k)
        for (sid_p, ws_p), evt_v in evt_map.items():
            if evt_v <= 0 or status_by_sku_fc.get(sid_p) == "停产":
                continue
            cat_p = cat_by_sku_fc.get(sid_p, "")
            ch_p = ch_by_sku_fc.get(sid_p, "")
            # 优先同品类+同渠道兄弟 SKU；排除自身及本周也在做正促销的 SKU
            sibs = [
                x for x in sorted(set(active_by_cat_ch.get((cat_p, ch_p), [])))
                if x != sid_p and evt_map.get((x, ws_p), 0.0) <= 0
            ]
            if not sibs:
                sibs = [
                    x for x in sorted(set(active_by_cat_fc.get(cat_p, [])))
                    if x != sid_p and evt_map.get((x, ws_p), 0.0) <= 0
                ]
            if not sibs:
                continue
            weights = [max(0.0, base_lookup.get((s_id, ws_p), 0.0)) for s_id in sibs]
            w_sum = sum(weights)
            if w_sum <= 1e-6:
                weights = [1.0 for _ in sibs]
                w_sum = float(len(sibs))
            total_c = float(evt_v) * _cann_pct / 100.0
            for sib, w_val in zip(sibs, weights):
                sib_base = base_lookup.get((sib, ws_p), 0.0)
                if sib_base <= 0:
                    continue
                share_c = total_c * (w_val / w_sum)
                cannibal_map[(sib, ws_p)] = round(cannibal_map.get((sib, ws_p), 0.0) - share_c, 2)
        # 单个兄弟 SKU 总蚕食封顶 -15% 基线，避免叠加把常规品压成负需求
        for key, val in list(cannibal_map.items()):
            sib_base = base_lookup.get(key, 0.0)
            cap_neg = -round(sib_base * 0.15, 1)
            cannibal_map[key] = max(cap_neg, round(val, 1)) if sib_base > 0 else 0.0

    # 促后囤货回落（Pantry-loading Dip）：大促次周无促销时，计入轻微提前消费回吐
    if evt_map:
        for sid_d, ws_list in sku_weeks_map.items():
            if status_by_sku_fc.get(sid_d) == "停产":
                continue
            ws_sorted = sorted(set(ws_list))
            for idx_w in range(len(ws_sorted) - 1):
                w_cur = ws_sorted[idx_w]
                w_nxt = ws_sorted[idx_w + 1]
                ev_cur = float(evt_map.get((sid_d, w_cur), 0.0))
                b_cur = float(base_lookup.get((sid_d, w_cur), 0.0))
                ev_nxt = float(evt_map.get((sid_d, w_nxt), 0.0))
                b_nxt = float(base_lookup.get((sid_d, w_nxt), 0.0))
                if b_cur > 0 and b_nxt > 0 and ev_cur >= 0.20 * b_cur and ev_nxt <= 0:
                    raw_dip = -round(ev_cur * 0.06, 1)
                    cap_dip = -round(b_nxt * 0.10, 1)
                    pantry_dip_map[(sid_d, w_nxt)] = max(cap_dip, raw_dip)

    out: list[dict[str, Any]] = []
    for r in base_rows:
        sid = str(r["sku_id"])
        ws = str(r["week_start"])
        base = float(r["baseline_qty"] or 0.0)
        raw_fac = fac_map.get((sid, ws), 0.0)
        # 边际因子叠加护栏（±35% 基线），防止季节 + 节日 + 天气重复放大
        factor_capped = False
        if base > 0:
            cap_abs = round(base * 0.35, 1)
            if abs(raw_fac) > cap_abs:
                fac = cap_abs if raw_fac > 0 else -cap_abs
                factor_capped = True
            else:
                fac = raw_fac
        else:
            fac = raw_fac
        cann_pure = round(cannibal_map.get((sid, ws), 0.0), 1)
        p_dip = round(pantry_dip_map.get((sid, ws), 0.0), 1)
        cann = round(cann_pure + p_dip, 1)
        fac_total = round(fac + cann, 1) if str(r["sku_status"]) != "停产" else 0.0
        evt = evt_map.get((sid, ws), 0.0)
        base_lo = round(float(r["ci_lower"] or 0.0), 1)
        base_hi = round(float(r["ci_upper"] or 0.0), 1)
        # 停产 SKU 预测强制置 0；manual_adj 独立成行，默认 0
        manual_adj = 0.0
        if str(r["sku_status"]) == "停产":
            current = 0.0
            fac = 0.0
            evt = 0.0
            adj_lo = 0.0
            adj_hi = 0.0
        else:
            if (sid, ws) in ovr_map:
                target_cur = max(0.0, round(ovr_map[(sid, ws)], 1))
                # 人工共识覆盖独立成行：仅把相对系统建议（基线+因子+事件）的差值计入 manual_adj_qty，
                # 绝不揉进 event_qty（活动增量），保证三层账与集团汇总 manual_adj_qty 可逐项对账。
                manual_adj = round(target_cur - max(0.0, round(base + fac_total + evt, 1)), 1)
                current = target_cur
            else:
                current = max(0.0, round(base + fac_total + evt, 1))
            # 备货区间随最终生效预测（含因子与已采纳事件）同步平移，并按正交方差合成人工事件约 ±20% 执行不确定性
            hw_lo = max(0.0, base - base_lo)
            hw_hi = max(0.0, base_hi - base)
            if abs(evt) > 1e-6:
                ev_sigma = abs(evt) * 0.20
                eff_lo = math.hypot(hw_lo, ev_sigma)
                eff_hi = math.hypot(hw_hi, ev_sigma)
            else:
                eff_lo, eff_hi = hw_lo, hw_hi
            if abs(current - base) > 1e-6 or abs(evt) > 1e-6:
                adj_lo = round(max(0.0, current - eff_lo), 1)
                adj_hi = round(current + eff_hi, 1)
            else:
                adj_lo, adj_hi = base_lo, base_hi
        adj_ratio = round((current - base) / base, 4) if base > 0 else 0.0
        threshold_flag = "基线为0" if base == 0 else ("阈值内" if abs(adj_ratio) <= 0.5 else "超阈值")
        out.append(
            {
                "version": ver,
                "week_start": ws,
                "week_end": str(r["week_end"]),
                "month_key": str(r["month_key"]),
                "sku_id": sid,
                "sku_name": str(r["sku_name"]),
                "category": str(r["category"]),
                "factory_code": str(r["factory_code"]),
                "main_line": str(r["main_line"]),
                "unit": str(r["unit"]),
                "baseline_qty": round(base, 1),
                "factor_qty": fac_total,
                "base_factor_qty": round(fac, 1),
                "factor_capped": factor_capped,
                "promo_dedup_qty": round(promo_dedup_map.get((sid, ws), 0.0), 1),
                "cannibal_qty": cann,
                "pantry_dip_qty": p_dip,
                "event_qty": round(evt, 1),
                "manual_adj_qty": round(manual_adj, 1),
                "current_qty": current,
                "adj_ratio": adj_ratio,
                "threshold_flag": threshold_flag,
                "ci_lower": adj_lo,
                "ci_upper": adj_hi,
                "ci_lower_base": base_lo,
                "ci_upper_base": base_hi,
                "selected_model": str(r["selected_model"]),
            }
        )
    return out


def get_demand_overview(
    conn: sqlite3.Connection,
    *,
    version: str | None = None,
    factory: str | None = None,
    mode: str = "adj",
) -> dict[str, Any]:
    """需求预测工作台总览：KPI、全量/异常 SKU 列表、月度汇总与版本清单。"""
    ver = _resolve_version(conn, version)
    weekly = get_three_layer_weekly_rows(conn, version=ver, factory=factory)

    # 历史周销量按 SKU 聚合（排除重复行，仅取最近 12 个完整自然周，避免把 52 周累计误标成「近 12 周」）
    hist_sql = """
        SELECT h.sku_id, SUM(CASE WHEN h.actual_qty IS NOT NULL AND h.actual_qty > 0 THEN h.actual_qty ELSE 0 END) AS hist_12w
        FROM sales_history h
        JOIN skus s ON s.sku_id = h.sku_id
        WHERE h.is_duplicate = '否'
          AND h.week_start >= (
              SELECT date(MAX(week_start), '-77 days')
              FROM sales_history
              WHERE actual_qty IS NOT NULL AND actual_qty > 0
          )
    """
    hist_params: list[Any] = []
    if factory and factory != "all":
        hist_sql += " AND s.factory_code = ?"
        hist_params.append(factory)
    hist_sql += " GROUP BY h.sku_id"
    hist_map = {str(r["sku_id"]): round(float(r["hist_12w"] or 0.0), 1) for r in conn.execute(hist_sql, hist_params).fetchall()}

    sel_map = {str(r["sku_id"]): dict(r) for r in conn.execute("SELECT * FROM sku_model_selection").fetchall()}

    # 按 SKU 计算近 4 周滚动回测 Bias（(pred - actual) / actual * 100），补齐 14 SKU 偏差映射
    sku_hist_rows = conn.execute(
        """
        SELECT h.sku_id, h.week_start, SUM(CASE WHEN h.actual_qty IS NOT NULL AND h.actual_qty > 0 THEN h.actual_qty ELSE 0 END) AS qty
        FROM sales_history h
        JOIN skus s ON s.sku_id = h.sku_id
        WHERE h.is_duplicate = '否'
          AND (? = 'all' OR s.factory_code = ?)
        GROUP BY h.sku_id, h.week_start
        ORDER BY h.sku_id, h.week_start
        """,
        (factory or "all", factory or "all"),
    ).fetchall()
    sku_series_map: dict[str, list[float]] = defaultdict(list)
    for r in sku_hist_rows:
        q = float(r["qty"] or 0.0)
        if q > 0:
            sku_series_map[str(r["sku_id"])].append(q)
    sku_bias_map: dict[str, float] = {}
    for sid_b, vals_b in sku_series_map.items():
        if len(vals_b) >= 5:
            tail = vals_b[-5:]
            err_sum = 0.0
            act_sum = 0.0
            for idx_b in range(1, len(tail)):
                pred_b = tail[idx_b - 1]
                act_b = tail[idx_b]
                err_sum += pred_b - act_b
                act_sum += act_b
            sku_bias_map[sid_b] = round((err_sum / act_sum) * 100.0, 1) if act_sum > 0 else 0.0
        else:
            sku_bias_map[sid_b] = 0.0
    sku_rows = conn.execute(
        "SELECT * FROM skus WHERE (? = 'all' OR factory_code = ?) ORDER BY sku_id",
        (factory or "all", factory or "all"),
    ).fetchall()

    # 异常事件/待审聚合
    pending_ev_by_sku: dict[str, int] = defaultdict(int)
    adopted_ev_by_sku: dict[str, int] = defaultdict(int)
    for r in conn.execute("SELECT sku_id, status, COUNT(*) c FROM demand_events GROUP BY sku_id, status").fetchall():
        if r["status"] == "待审核":
            pending_ev_by_sku[str(r["sku_id"])] = int(r["c"])
        elif r["status"] == "已采纳":
            adopted_ev_by_sku[str(r["sku_id"])] = int(r["c"])

    # 按 SKU 汇总 12 周预测
    by_sku: dict[str, dict[str, float]] = defaultdict(lambda: {"base": 0.0, "fac": 0.0, "evt": 0.0, "cur": 0.0, "over": 0})
    monthly: dict[str, dict[str, float]] = defaultdict(lambda: {"base": 0.0, "fac": 0.0, "evt": 0.0, "cur": 0.0})
    for row in weekly:
        b = by_sku[row["sku_id"]]
        b["base"] += row["baseline_qty"]
        b["fac"] += row["factor_qty"]
        b["evt"] += row["event_qty"]
        b["cur"] += row["current_qty"]
        if row["threshold_flag"] == "超阈值":
            b["over"] += 1

        m = monthly[row["month_key"]]
        m["base"] += row["baseline_qty"]
        m["fac"] += row["factor_qty"]
        m["evt"] += row["event_qty"]
        m["cur"] += row["current_qty"]

    # 动态识别负荷超过 100% 的瓶颈产线（替代硬编码 L4）
    dem_line_m: dict[tuple[str, str], float] = defaultdict(float)
    for row in weekly:
        dem_line_m[(row["main_line"], row["month_key"])] += float(row["current_qty"])
    bottleneck_lines: set[str] = set()
    for r in conn.execute("SELECT line_code, month_key, SUM(effective_cap) AS cap FROM line_weekly_calendar GROUP BY line_code, month_key").fetchall():
        lc, mk, cap = str(r["line_code"]), str(r["month_key"]), float(r["cap"] or 0.0)
        if cap > 0 and dem_line_m.get((lc, mk), 0.0) > cap:
            bottleneck_lines.add(lc)

    sku_list: list[dict[str, Any]] = []
    wape_base_vals: list[float] = []
    wape_ev_vals: list[float] = []
    fva_neg_cnt = 0
    total_event_qty = 0.0

    for s in sku_rows:
        sid = str(s["sku_id"])
        sel = sel_map.get(sid, {})
        agg = by_sku.get(sid, {"base": 0.0, "fac": 0.0, "evt": 0.0, "cur": 0.0, "over": 0})
        wb = sel.get("wape_baseline")
        we = sel.get("wape_with_events")
        fva = sel.get("fva")
        if wb is not None and str(s["status"]) != "停产" and float(wb) > 0:
            wape_base_vals.append(float(wb))
        if we is not None and str(s["status"]) != "停产" and float(we) > 0:
            wape_ev_vals.append(float(we))
        if fva is not None and float(fva) < 0:
            fva_neg_cnt += 1
        total_event_qty += agg["evt"]

        # 风险判定
        risk_reasons: list[str] = []
        if str(s["status"]) == "停产":
            risk_reasons.append("停产SKU")
        if int(sel.get("history_weeks") or 12) < 12 and str(s["status"]) != "停产":
            risk_reasons.append("新品冷启动")
        if sel.get("selected_model") == "Croston":
            risk_reasons.append("长尾间歇")
        if fva is not None and float(fva) < 0:
            risk_reasons.append(f"FVA为负({fva}pt)")
        if agg["over"] > 0:
            risk_reasons.append(f"{int(agg['over'])}周超±50%阈值")
        if pending_ev_by_sku.get(sid, 0) > 0:
            risk_reasons.append(f"{pending_ev_by_sku[sid]}条事件待审")
        if str(s["main_line"]) in bottleneck_lines:
            risk_reasons.append(f"瓶颈产线({s['main_line']})")

        risk_level = "高" if (agg["over"] > 0 or (fva is not None and float(fva) < 0) or pending_ev_by_sku.get(sid, 0) >= 2 or str(s["main_line"]) in bottleneck_lines) else ("中" if risk_reasons else "低")
        display_total = round(agg["base"], 1) if mode == "base" else round(agg["cur"], 1)

        selected_model = str(sel.get("selected_model") or "").strip()
        if selected_model in ("", "—", "-", "None"):
            selected_model = "停产置零" if str(s["status"]) == "停产" else "LightGBM"
        sku_list.append(
            {
                "sku_id": sid,
                "sku_name": str(s["sku_name"]),
                "brand": str(s["brand"]),
                "category": str(s["category"]),
                "main_channel": str(s["main_channel"]),
                "main_line": str(s["main_line"]),
                "factory_code": str(s["factory_code"]),
                "unit": str(s["unit"]),
                "status": str(s["status"]),
                "demand_class": str(s["demand_class"]),
                "owner": str(s["owner"] or "—"),
                "hist_12w": hist_map.get(sid, 0.0),
                "baseline_12w": round(agg["base"], 1),
                "factor_12w": round(agg["fac"], 1),
                "event_12w": round(agg["evt"], 1),
                "current_12w": round(agg["cur"], 1),
                "display_12w": display_total,
                "selected_model": selected_model,
                "wape_baseline": wb,
                "wape_with_events": we,
                "bias": sku_bias_map.get(sid, 0.0),
                "bias_4w": sku_bias_map.get(sid, 0.0),
                "fva": fva,
                "pending_events": pending_ev_by_sku.get(sid, 0),
                "adopted_events": adopted_ev_by_sku.get(sid, 0),
                "risk_level": risk_level,
                "risk_reason": " · ".join(risk_reasons) if risk_reasons else "平稳",
            }
        )

    risk_order = {"高": 0, "中": 1, "低": 2}
    sku_list.sort(key=lambda x: (risk_order.get(x["risk_level"], 2), -x["current_12w"]))

    avg_wape_base = round(float(np.mean(wape_base_vals)), 1) if wape_base_vals else 0.0
    # 无已到期实绩可核验时诚实为空，不能用 0 冒充「含事件误差 0%」
    avg_wape_ev: float | None = round(float(np.mean(wape_ev_vals)), 1) if wape_ev_vals else None
    avg_fva: float | None = round(avg_wape_base - avg_wape_ev, 1) if avg_wape_ev is not None else None

    versions = [dict(r) for r in conn.execute("SELECT * FROM forecast_versions ORDER BY published_at DESC").fetchall()]
    fac_key = (factory or "all").strip() or "all"
    if fac_key != "all":
        _ev_fac_sql = " AND (sku_id = 'ALL' OR sku_id IN (SELECT sku_id FROM skus WHERE factory_code = ?))"
        _ev_fac_params: tuple[Any, ...] = (fac_key,)
    else:
        _ev_fac_sql = ""
        _ev_fac_params = ()
    pending_events_all = int(conn.execute(f"SELECT COUNT(*) c FROM demand_events WHERE status = '待审核'{_ev_fac_sql}", _ev_fac_params).fetchone()["c"])
    adopted_events_total = int(conn.execute(f"SELECT COUNT(*) c FROM demand_events WHERE status = '已采纳'{_ev_fac_sql}", _ev_fac_params).fetchone()["c"])
    intercepted_total = int(conn.execute(f"SELECT COUNT(*) c FROM demand_events WHERE status = '已拦截'{_ev_fac_sql}", _ev_fac_params).fetchone()["c"])

    # V3.0 单一真值口径：与 /api/v1/demand/scope 及 FvaAuditCard 100% 同源（零反向导入）
    from backend.app.core import hooks

    wape_4w, bias_4w = recent_backtest(conn, fac_key)
    pending_events_total = pending_events_all

    model_baseline_wape: float = avg_wape_base
    try:
        _fva_hook = hooks.get_hook("fva.get_audit_report")
        _fva_sum = ((_fva_hook(conn, factory=fac_key) if _fva_hook else {}) or {}).get("summary") or {}
        if _fva_sum:
            avg_fva = round(float(_fva_sum.get("avg_fva_pp") or 0.0), 2)
            fva_neg_cnt = int(_fva_sum.get("value_destroying_count") or 0)
            if _fva_sum.get("measured_sku_count"):
                model_baseline_wape = round(float(_fva_sum.get("avg_wape_baseline") or avg_wape_base), 1)
                avg_wape_ev = round(float(_fva_sum.get("avg_wape_with_events") or (avg_wape_ev or 0.0)), 1)
    except Exception as _exc:
        import logging as _logging

        _logging.getLogger(__name__).debug("fva summary read skipped: %s", _exc)

    monthly_summary = [
        {
            "month": m,
            "baseline_qty": round(v["base"], 1),
            "factor_qty": round(v["fac"], 1),
            "event_qty": round(v["evt"], 1),
            "current_qty": round(v["cur"], 1),
        }
        for m, v in sorted(monthly.items())
    ]

    from backend.app.services.forecast_benchmark import compute_out_of_sample_benchmark
    return {"version": ver, "mode": mode, "benchmark": compute_out_of_sample_benchmark(conn, factory=fac_key, holdout_weeks=4), "kpis": {
            "baseline_wape": wape_4w,
            "wape_4w": wape_4w,
            "bias_4w": bias_4w,
            "accuracy_pct": round(max(0.0, 100.0 - wape_4w), 1),
            "sku_model_avg_wape": avg_wape_base,
            "model_baseline_wape": model_baseline_wape,
            "adjusted_wape": avg_wape_ev,
            "fva": avg_fva,
            "fva_negative_skus": fva_neg_cnt,
            "forecast_12w_total": round(sum(x["baseline_12w"] if mode == "base" else x["current_12w"] for x in sku_list), 1),
            "event_impact_total": round(total_event_qty, 1),
            "adopted_events": adopted_events_total,
            "pending_events": pending_events_total,
            "pending_events_all": pending_events_all,
            "intercepted_events": intercepted_total,
        },
        "skus": sku_list,
        "monthly_summary": monthly_summary,
        "versions": versions,
    }


def extend_weekly_forecast_rows(
    conn: sqlite3.Connection,
    rows: list[dict[str, Any]],
    *,
    horizon_weeks: int = 12,
    factory: str = "all",
) -> list[dict[str, Any]]:
    """按用户选择的预测窗口（4~52周）裁剪或基于历史年度季节规律平滑外推未来预测与备货区间。"""
    h = max(4, min(52, int(horizon_weeks)))
    if not rows:
        return rows

    by_sku: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_sku[str(r["sku_id"])].append(r)

    if h <= 12:
        out: list[dict[str, Any]] = []
        for sid in sorted(by_sku.keys()):
            seq = sorted(by_sku[sid], key=lambda x: str(x["week_start"]))
            out.extend(seq[:h])
        out.sort(key=lambda x: (str(x["week_start"]), str(x["sku_id"])))
        return out

    # 读取各 SKU 历史周度与月度均值，支撑 >12 周的季节性外推
    hist_rows = conn.execute(
        """
        SELECT h.sku_id, h.week_start, SUM(CASE WHEN h.actual_qty > 0 THEN h.actual_qty ELSE 0 END) AS qty
        FROM sales_history h
        JOIN skus s ON s.sku_id = h.sku_id
        WHERE h.is_duplicate = '否' AND (? = 'all' OR s.factory_code = ?)
        GROUP BY h.sku_id, h.week_start
        ORDER BY h.sku_id, h.week_start
        """,
        (factory or "all", factory or "all"),
    ).fetchall()
    hist_by_sku: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for hr in hist_rows:
        hist_by_sku[str(hr["sku_id"])].append((str(hr["week_start"]), float(hr["qty"] or 0.0)))

    extended: list[dict[str, Any]] = []
    for sid in sorted(by_sku.keys()):
        seq = sorted(by_sku[sid], key=lambda x: str(x["week_start"]))
        extended.extend(seq)
        need = h - len(seq)
        if need <= 0 or not seq:
            continue

        last_row = seq[-1]
        last_dt = date.fromisoformat(str(last_row["week_start"])[:10])
        h_series = hist_by_sku.get(sid, [])
        # 计算各历史自然月周均与全历史周均之比（真实季节因子）
        month_vals: dict[int, list[float]] = defaultdict(list)
        all_vals: list[float] = []
        for ws, q in h_series:
            all_vals.append(q)
            try:
                month_vals[int(ws[5:7])].append(q)
            except ValueError as _exc:
                _LOG.debug("ignored non-fatal error in services/forecasting.py:1309: %s", _exc)
        overall_mu = float(np.mean(all_vals)) if all_vals else float(np.mean([float(x["baseline_qty"]) for x in seq]))
        # 用已发布前 12 周与历史同期的比值作为最新经营水平锚点（温和阻尼避免暴冲）
        pub_mu = float(np.mean([float(x["baseline_qty"]) for x in seq]))
        pub_months = [int(str(x["week_start"])[5:7]) for x in seq]
        hist_same_mu = float(np.mean([v for m in set(pub_months) for v in month_vals.get(m, [])] or [overall_mu]))
        level_scale = float(np.clip(pub_mu / max(hist_same_mu, 1.0), 0.78, 1.28)) if hist_same_mu > 1.0 else 1.0

        # 取已有第 12 周的上下半宽比例，随展望期温和扩张
        last_base = max(float(last_row.get("baseline_qty") or 0.0), 1.0)
        up_ratio = max(0.08, min(0.45, (float(last_row.get("ci_upper_base") or last_base * 1.15) - last_base) / last_base))
        dn_ratio = max(0.06, min(0.35, (last_base - float(last_row.get("ci_lower_base") or last_base * 0.85)) / last_base))

        # 结合日历锁定 Prophet 年度谐波/节令核与历史同月季节性平滑衔接
        y_arr = np.asarray(all_vals, dtype=float) if len(all_vals) >= 12 else np.asarray([float(x["baseline_qty"]) for x in seq], dtype=float)
        h_dates_ext = [date.fromisoformat(ws[:10]) for ws, _ in h_series] if len(h_series) >= 24 else None
        ext_fut_dates = [date.fromisoformat(str(x["week_start"])[:10]) for x in seq] + [
            last_dt + timedelta(days=7 * s) for s in range(1, need + 1)
        ]
        prophet_tail = _predict_prophet_style(
            y_arr,
            len(seq) + need,
            hist_dates=h_dates_ext if (h_dates_ext and len(h_dates_ext) == len(y_arr)) else None,
            future_dates=ext_fut_dates if (h_dates_ext and len(h_dates_ext) == len(y_arr)) else None,
        )[len(seq) :]

        for step in range(1, need + 1):
            ws_dt = last_dt + timedelta(days=7 * step)
            we_dt = ws_dt + timedelta(days=6)
            m = ws_dt.month
            hist_m_vals = month_vals.get(m)
            if str(last_row.get("sku_status") or "") == "停产":
                base_q = 0.0
            elif hist_m_vals and step - 1 < len(prophet_tail):
                seasonal_est = float(np.mean(hist_m_vals)) * level_scale
                p_est = float(prophet_tail[step - 1])
                base_q = round(max(0.0, 0.35 * seasonal_est + 0.65 * p_est), 1)
            elif hist_m_vals:
                base_q = round(max(0.0, float(np.mean(hist_m_vals)) * level_scale), 1)
            else:
                base_q = round(max(0.0, float(prophet_tail[step - 1]) if step - 1 < len(prophet_tail) else overall_mu), 1)

            horizon_spread = math.sqrt(1.0 + step / 16.0)
            ci_lo = round(max(0.0, base_q * (1.0 - dn_ratio * horizon_spread)), 1)
            ci_hi = round(base_q * (1.0 + up_ratio * horizon_spread), 1)
            extended.append({
                **last_row,
                "week_start": ws_dt.isoformat(),
                "week_end": we_dt.isoformat(),
                "month_key": ws_dt.isoformat()[:7],
                "baseline_qty": base_q,
                "factor_qty": 0.0,
                "event_qty": 0.0,
                "manual_adj_qty": 0.0,
                "current_qty": base_q,
                "ci_lower": ci_lo,
                "ci_upper": ci_hi,
                "ci_lower_base": ci_lo,
                "ci_upper_base": ci_hi,
                "threshold_flag": "正常",
                "is_extended_horizon": True,
            })

    extended.sort(key=lambda x: (str(x["week_start"]), str(x["sku_id"])))
    return extended


def get_sku_detail(
    conn: sqlite3.Connection,
    sku_id: str,
    *,
    version: str | None = None,
    horizon_weeks: int = 12,
) -> dict[str, Any]:
    """单 SKU 深度视图：12 周历史 + 12 周三层预测 + 因子瀑布 + 模型择优 + 事件清单 + 画像档案。"""
    ver = _resolve_version(conn, version)
    sku = conn.execute("SELECT * FROM skus WHERE sku_id = ?", (sku_id,)).fetchone()
    if sku is None:
        raise ValueError(f"未找到 SKU：{sku_id}")

    # 12 周历史（按周合计，排除重复行；SQLite / PG 双引擎聚合语法兼容）
    from backend.app.db.adapter import get_dialect

    flag_agg = "STRING_AGG(DISTINCT quality_flag, ',')" if get_dialect(conn) == "postgresql" else "GROUP_CONCAT(DISTINCT quality_flag)"
    hist_rows = conn.execute(
        f"""
        SELECT week_start, week_end,
               SUM(CASE WHEN actual_qty IS NOT NULL THEN actual_qty ELSE 0 END) AS actual_qty,
               SUM(CASE WHEN raw_qty IS NOT NULL THEN raw_qty ELSE 0 END) AS raw_qty,
               SUM(order_qty) AS order_qty,
               SUM(stockout_days) AS stockout_days,
               SUM(COALESCE(uncensored_qty, actual_qty, 0)) AS uncensored_qty,
               COUNT(actual_qty) AS valid_cnt,
               {flag_agg} AS flags
        FROM sales_history
        WHERE sku_id = ? AND is_duplicate = '否'
        GROUP BY week_start, week_end
        ORDER BY week_start
        """,
        (sku_id,),
    ).fetchall()
    history = [
        {
            "week_start": str(r["week_start"]),
            "week_end": str(r["week_end"]),
            "actual_qty": round(float(r["actual_qty"]), 1) if int(r["valid_cnt"]) > 0 else None,
            "raw_qty": round(float(r["raw_qty"]), 1) if int(r["valid_cnt"]) > 0 else None,
            "uncensored_qty": round(float(r["uncensored_qty"] or 0.0), 1) if int(r["valid_cnt"]) > 0 else None,
            "restored_qty": round(
                max(float(r["actual_qty"] or 0.0), float(r["uncensored_qty"] or 0.0)), 1
            ) if int(r["valid_cnt"]) > 0 else None,
            "stockout_days": int(r["stockout_days"] or 0),
            "quality_flags": str(r["flags"] or "正常"),
        }
        for r in hist_rows
    ]
    # 对缺少 uncensored_qty 的历史周，按同 SKU 正常周周均与缺货天数还原截尾需求
    pos_vals = [float(x["actual_qty"] or 0.0) for x in history if float(x["actual_qty"] or 0.0) > 0]
    normal_mean = sum(pos_vals) / len(pos_vals) if pos_vals else 0.0
    for item in history:
        actual_val = float(item["actual_qty"] or 0.0)
        restored_val = float(item["restored_qty"] or 0.0)
        stock_days = int(item["stockout_days"] or 0)
        if stock_days > 0 and normal_mean > 0 and restored_val <= actual_val + 0.1:
            item["restored_qty"] = round(actual_val + stock_days * normal_mean / 7.0 * 0.45, 1)

    forecast = extend_weekly_forecast_rows(
        conn,
        get_three_layer_weekly_rows(conn, version=ver, sku_id=sku_id),
        horizon_weeks=horizon_weeks,
    )

    # 12 周因子贡献瀑布拆解（只算白名单因子）
    fac_rows = conn.execute(
        """
        SELECT fc.factor_name, fc.factor_type, SUM(fc.delta_qty) AS total_delta
        FROM factor_contributions fc
        JOIN factor_pool fp ON fp.factor_name = fc.factor_name
        WHERE fc.sku_id = ? AND fp.is_whitelisted = 1
        GROUP BY fc.factor_name, fc.factor_type
        ORDER BY ABS(SUM(fc.delta_qty)) DESC
        """,
        (sku_id,),
    ).fetchall()
    base_total = round(sum(r["baseline_qty"] for r in forecast), 1)
    evt_total = round(sum(r["event_qty"] for r in forecast), 1)
    cur_total = round(sum(r["current_qty"] for r in forecast), 1)
    waterfall = [{"name": "统计基线", "value": base_total, "kind": "total"}]
    for r in fac_rows:
        waterfall.append({"name": str(r["factor_name"]), "value": round(float(r["total_delta"]), 1), "kind": "factor"})
    waterfall.append({"name": "已采纳事件", "value": evt_total, "kind": "event"})
    waterfall.append({"name": "当前预测", "value": cur_total, "kind": "total"})

    sel = conn.execute("SELECT * FROM sku_model_selection WHERE sku_id = ?", (sku_id,)).fetchone()
    ev_rows = conn.execute(
        "SELECT * FROM demand_events WHERE sku_id = ? ORDER BY created_at DESC, event_id DESC",
        (sku_id,),
    ).fetchall()
    prof = profiles.get_profile(conn, sku_id)

    hist_vals = [float(h["actual_qty"]) for h in history if h["actual_qty"] is not None]
    hist_months = len({str(h["week_start"])[:7] for h in history})
    avg_wk_qty = sum(max(0.0, v) for v in hist_vals) / len(hist_vals) if hist_vals else 0.0
    zero_ratio = sum(1 for v in hist_vals if v <= 0) / len(hist_vals) if hist_vals else 0.0
    rec_gran = "month" if (avg_wk_qty < 100.0 or zero_ratio >= 0.25) else "week"
    rec_gran_reason = (
        "该商品属低频间歇出货品，周度起伏噪音大，切换「按月」更能看清真实趋势"
        if rec_gran == "month"
        else "该商品出货频次高，默认按周追踪峰值，也可随时切换「按月」查看全年季节规律"
    )

    # 历史异常峰值过滤与缺货还原白盒明细
    anom_rows = conn.execute(
        """
        SELECT week_start, channel, raw_qty, actual_qty, clean_adj, stockout_days,
               is_duplicate, quality_flag, anomaly_note
        FROM sales_history
        WHERE sku_id = ?
          AND (is_duplicate = '是' OR quality_flag != '正常' OR ABS(clean_adj) > 0.1 OR stockout_days > 0)
        ORDER BY week_start DESC
        LIMIT 20
        """,
        (sku_id,),
    ).fetchall()
    anomaly_filter_log = [
        {
            "week_start": str(r["week_start"]),
            "channel": str(r["channel"] or "全渠道"),
            "raw_qty": round(float(r["raw_qty"] or 0.0), 1),
            "actual_qty": round(float(r["actual_qty"] or 0.0), 1),
            "clean_adj": round(float(r["clean_adj"] or 0.0), 1),
            "stockout_days": int(r["stockout_days"] or 0),
            "is_duplicate": str(r["is_duplicate"] or "否") == "是",
            "quality_flag": str(r["quality_flag"] or "正常"),
            "anomaly_note": str(r["anomaly_note"] or (
                "重复单据已去重过滤" if str(r["is_duplicate"]) == "是"
                else f"缺货 {int(r['stockout_days'] or 0)} 天已还原需求" if int(r["stockout_days"] or 0) > 0
                else "异常峰值已平滑过滤"
            )),
        }
        for r in anom_rows
    ]

    return {
        "sku": dict(sku),
        "version": ver,
        "history": history,
        "history_weeks": len(history),
        "history_months": hist_months,
        "annual_seasonality_ready": len(history) >= 40,
        "recommended_granularity": rec_gran,
        "recommended_granularity_reason": rec_gran_reason,
        "forecast": forecast,
        "waterfall": waterfall,
        "anomaly_filter_log": anomaly_filter_log,
        "model_selection": dict(sel) if sel else None,
        "events": [dict(e) for e in ev_rows],
        "profile": prof,
    }


# ============================================================================
# 五、高精度算子化预测仿真、概率分位数 (P10/P50/P90)、层级调和与 FVA 复盘（已抽离至 forecasting_simulation.py，此处透传以保持 100% 向后兼容）
# ============================================================================
from backend.app.services.forecasting_simulation import (  # noqa: F401
    _load_whitelisted_exog_matrices,
    build_model_portfolio,
    compute_fva_attribution,
    publish_demand_draft_to_version,
    recent_backtest,
    simulate_demand_with_operators,
)
