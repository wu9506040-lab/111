"""T03 预测编排器：画像 → 分群 → 四道闸路由 → 插件训练 → 组合 → 协调 → 区间 → 落库前结果。

权威源：技术架构方案 §7.2 调用链、施工图纸 §5.1 七阶段流水线。

承重墙纪律：
- as_of 必填且 aware，缺失/naive 直接拒绝（T01 knowledge_time.require_aware）。
- 所有取数经 visible_observations（COALESCE(business_known_at, known_at) <= as_of），
  回测每个原点重训，禁止偷看未来。
- n < 400 覆盖率样本 → 统计区间 fail-closed（coverage=None / 分位数全 None）；
  但 P0-9a 打回后 B 档另给真实模型输出的参考值，标 evidence_grade=人工假设，不冒充统计区间。
- 三态只有 通过 / 不通过 / 证据不足；模拟字段恒带 evidence_grade=模拟。
- 不写 SQL、不判断业务价值、不算 ROI（价值台账 M3）。
"""

from __future__ import annotations

import hashlib
import json
import threading
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, cast

import numpy as np

from backend.app.core.routing.cluster import assign_clusters
from backend.app.core.routing.combination import (
    IntervalResult,
    ReconciliationReport,
    calibrate_interval,
    combine_predictions,
    derive_weights,
    reconcile,
)
from backend.app.core.routing.profile import build_profile
from backend.app.core.routing.router import route
from backend.app.core.temporal.knowledge_time import (
    is_knowledge_visible,
    require_aware,
)
from backend.app.plugins.models.base import (
    DEFAULT_ORIGIN_COUNT,
    EVIDENCE_HYPOTHESIS,
    EVIDENCE_SIMULATED,
    MIN_EVIDENCE_SAMPLES,
    MIN_PROFILE_HISTORY,
    VERDICT_INSUFFICIENT,
    VERDICT_PASS,
    ArtifactRef,
    BacktestSpec,
    ModelCard,
    ModelPlugin,
    Observation,
    PredictSpec,
    PredictionFrame,
    ScoredPoint,
    Series,
    TrainSpec,
    visible_observations,
)
from backend.app.plugins.models.lightgbm_plugin import LightGBMPlugin
from backend.app.plugins.models.naive_plugin import NaivePlugin
from backend.app.plugins.models.statsforecast_plugin import StatsForecastPlugin


@dataclass(frozen=True)
class ForecastRequest:
    """编排器输入。tenant_id 由网关注入，绝不从请求体取。"""

    as_of: datetime
    horizons: tuple[int, ...]
    series: tuple[Series, ...]
    tenant_id: str = ""
    # 未来外生变量按 horizons 顺序逐期给出，只进预测不进回测（防偷看未来）。
    future_exogenous: tuple[Mapping[str, float], ...] = ()

    def __post_init__(self) -> None:
        require_aware(self.as_of, field="as_of")
        if not self.horizons:
            raise ValueError("horizons 必填且非空")


@dataclass(frozen=True)
class ForecastResult:
    """一次拿全：画像 / 分群 / 路由 / 点 / 区间 / 回测 / 协调 / SHAP 输入。"""

    run_id: str
    as_of: datetime
    horizons: tuple[int, ...]
    profiles: tuple[dict[str, object], ...]
    clusters: tuple[dict[str, object], ...]
    routes: tuple[dict[str, object], ...]
    points: tuple[dict[str, object], ...]
    intervals: tuple[dict[str, object], ...]
    reconciliation: ReconciliationReport
    backtests: dict[str, object]
    shap_inputs: tuple[dict[str, object], ...]
    degradation_events: tuple[dict[str, str], ...]
    verdict: str
    # 解释三冻结键：与预测同批次产生，供 detail 注入 ExplanationService.build()。
    model_version: str
    snapshot_id: str
    frozen_at: str
    evidence_grade: str = EVIDENCE_SIMULATED
    future_exogenous: tuple[Mapping[str, float], ...] = ()
    # 预测图同批字段：可见观测（已按 as_of 过滤）、B 档参考值、C 档后端判定。
    visible_observations: tuple[dict[str, object], ...] = ()
    references: tuple[dict[str, object], ...] = ()
    min_history_rejected: bool = False
    reject_reason: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "run_id": self.run_id,
            "as_of": self.as_of.isoformat(),
            "horizons": list(self.horizons),
            "model_version": self.model_version,
            "snapshot_id": self.snapshot_id,
            "frozen_at": self.frozen_at,
            "profiles": list(self.profiles),
            "clusters": list(self.clusters),
            "routes": list(self.routes),
            "points": list(self.points),
            "intervals": list(self.intervals),
            "reconciliation": self.reconciliation.as_dict(),
            "backtests": self.backtests,
            "shap_inputs": list(self.shap_inputs),
            "degradation_events": list(self.degradation_events),
            "verdict": self.verdict,
            "evidence_grade": self.evidence_grade,
            "future_exogenous": [dict(item) for item in self.future_exogenous],
            "visible_observations": [dict(item) for item in self.visible_observations],
            "references": [dict(item) for item in self.references],
            "min_history_rejected": self.min_history_rejected,
            "reject_reason": self.reject_reason,
        }


def _input_snapshot_id(request: ForecastRequest, as_of: datetime) -> str:
    """本批次输入快照标识——由输入内容确定性派生，不是伪造的模型版本。

    请求未携带显式 snapshot_id 时，用 as_of + 序列标识 + 输入观测内容做稳定摘要：
    同一批次重跑得到同一引用（golden 指纹可复现），不同批次得到不同引用。
    """
    payload = {
        "as_of": as_of.isoformat(),
        "horizons": list(request.horizons),
        "series": [
            {
                "series_id": series.series_id,
                "group_id": series.group_id,
                "level": series.level,
                "observations": [
                    {
                        "occurred_at": obs.occurred_at.isoformat(),
                        "value": obs.value,
                        "known_at": obs.known_at.isoformat() if obs.known_at else None,
                        "business_known_at": (
                            obs.business_known_at.isoformat() if obs.business_known_at else None
                        ),
                        "exogenous": dict(obs.exogenous),
                    }
                    for obs in series.observations
                ],
            }
            for series in request.series
        ],
    }
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    ).hexdigest()
    return f"snap-{digest[:12]}"


# 区间校准的根因修复：相邻日差分（values[i]-values[i-1]）不是预测误差，
# 口径错误且让对外区间宽到 ±40%（58.66/142.65）。改用密集滚动原点的
# 回测误差 prediction-actual。
# 每个 horizon 需至少 MIN_EVIDENCE_SAMPLES 条误差才能出数字位，故取 500 个原点；
# 小样本自然不足，由 calibrate_interval 保持 fail-closed，不绕过、不回退到差分。
_CALIBRATION_ORIGIN_COUNT = 500
# 同一 (series, plugin, origin, horizons) 的回测点预测跨 run 复用，避免重复训练。
_BACKTEST_POINT_CACHE: dict[
    tuple[str, str, str, str, tuple[int, ...]], tuple[tuple[int, float | None], ...]
] = {}
_BACKTEST_CACHE_LIMIT = 20_000
# 老板看板 /v1/board/overview 四并发共用本进程缓存；读-淘汰-写必须同一临界区，
# 否则两个线程会拿到同一个 FIFO victim，先 pop 者成功、后 pop 者 KeyError → 500。
_BACKTEST_CACHE_LOCK = threading.Lock()

# 预测图三档门槛（产品交互方案 §2「出图前置门槛 · 三档分流」、组件方案 §4）：
# A 正式 = 历史 ≥ 52 周且覆盖率样本 n ≥ 400；B 参考 = 满 1 个月但不足 A；
# C 拒绝 = 历史 < 1 个月。1 个月按 4 周量化，周口径与 build_profile 一致（ISO 周去重）。
MIN_HISTORY_WEEKS = 4
TIER_FORMAL = "A"
TIER_REFERENCE = "B"
TIER_REJECTED = "C"
# P0-9a：B 档升级条件与参考范围标注（产品体验问题与改造方案 §九 / 预测图-产品交互方案 §4.1）。
# 让客户知道参考值不是永远的：攒够门槛即自动升为正式区间。
REFERENCE_UPGRADE_CONDITION = (
    f"攒够 {MIN_PROFILE_HISTORY} 周历史 + {MIN_EVIDENCE_SAMPLES} 样本后升为正式区间"
)
_REFERENCE_RANGE_LABEL = "参考范围（非统计区间）"
# 三层扇形的内/中层分位点，与 P10/P90 共用同一批回测残差（np.quantile 线性插值）。
_EXTRA_QUANTILES: tuple[tuple[str, float], ...] = (
    ("p25", 0.25),
    ("p45", 0.45),
    ("p55", 0.55),
    ("p75", 0.75),
)


def _history_weeks(observations: Sequence[Observation]) -> int:
    """可见观测覆盖的 ISO 周数，与 build_profile 的 `weeks` 口径逐字一致。"""
    return len({obs.occurred_at.strftime("%G-W%V") for obs in observations})


def _history_tier(weeks: int, sample_size: int, intervals_pass: bool) -> str:
    """三档判定唯一实现：C 拒绝 > B 参考 > A 正式。前端只读后端标记，不重算。"""
    if weeks < MIN_HISTORY_WEEKS:
        return TIER_REJECTED
    if weeks >= MIN_PROFILE_HISTORY and sample_size >= MIN_EVIDENCE_SAMPLES and intervals_pass:
        return TIER_FORMAL
    return TIER_REFERENCE


def _reference_reason(weeks: int, sample_size: int) -> str:
    """B 档人话原因：缺什么、差多少，按实际值拼装，不写固定话术。"""
    history_clause = (
        f"历史仅 {weeks} 周，不足 {MIN_PROFILE_HISTORY} 周门槛"
        if weeks < MIN_PROFILE_HISTORY
        else f"历史 {weeks} 周已达 {MIN_PROFILE_HISTORY} 周门槛"
    )
    sample_clause = (
        f"覆盖率样本 n={sample_size} < {MIN_EVIDENCE_SAMPLES}，实测覆盖率不可判定"
        if sample_size < MIN_EVIDENCE_SAMPLES
        else f"覆盖率样本 n={sample_size} 已达 {MIN_EVIDENCE_SAMPLES} 下限，但证据仍不充分"
    )
    return f"{history_clause}；{sample_clause}。此数为参考，不作承诺。"


def _extra_quantile_values(
    point: float | None, residuals: Sequence[float], sample_size: int
) -> dict[str, float | None]:
    """P25/P45/P55/P75 = 点 + 同批回测残差分位数；证据不足时全部置 None。"""
    if point is None or sample_size < MIN_EVIDENCE_SAMPLES or not residuals:
        return {name: None for name, _ in _EXTRA_QUANTILES}
    array = np.asarray(residuals, dtype=float)
    return {
        name: float(point + float(np.quantile(array, level)))
        for name, level in _EXTRA_QUANTILES
    }


def _series_cache_key(series: Series) -> str:
    """按观测内容派生稳定键：同序列跨 run 命中缓存，不同序列绝不串味。"""
    payload = "|".join(
        f"{obs.occurred_at.isoformat()},{obs.value!r},"
        f"{obs.known_at.isoformat() if obs.known_at else ''},"
        f"{obs.business_known_at.isoformat() if obs.business_known_at else ''}"
        for obs in series.observations
    )
    return hashlib.sha256(f"{series.series_id}|{payload}".encode("utf-8")).hexdigest()[:16]


def _label_at(
    observations: Sequence[Observation], origin: datetime, horizon: int
) -> float | None:
    """原点后第 horizon 天的实际值，仅作回测评估标签，绝不进训练输入。"""
    target_day = origin.date() + timedelta(days=horizon)
    for obs in observations:
        if obs.occurred_at.date() == target_day:
            return obs.value
    return None


def _calibration_origins(
    series: Series,
    as_of: datetime,
    horizons: tuple[int, ...],
    count: int = _CALIBRATION_ORIGIN_COUNT,
) -> tuple[datetime, ...]:
    """密集滚动原点：原点 + max_h 仍落在可见窗口内，保证标签不越过 as_of（防泄漏）。"""
    times = sorted({obs.occurred_at for obs in visible_observations(series, as_of)})
    if not horizons or len(times) <= max(horizons) + 2:
        return ()
    max_h = max(horizons)
    last_day = times[-1].date()

    def candidates(warmup: int) -> tuple[datetime, ...]:
        return tuple(
            moment
            for index, moment in enumerate(times)
            if index >= warmup and moment.date() + timedelta(days=max_h) <= last_day
        )

    usable = candidates(MIN_PROFILE_HISTORY - 1)
    if len(usable) < MIN_EVIDENCE_SAMPLES:
        # 严格预热凑不够 400 条误差（如 420 观测）：放宽到模型最低可训练点数（2 点）。
        # 仍不足则保持空集，由 calibrate_interval fail-closed，绝不回退到差分。
        usable = candidates(1)
    if len(usable) <= count:
        return tuple(usable)
    step = len(usable) / count
    return tuple(usable[int(index * step)] for index in range(count))


class ForecastOrchestrator:
    """可替换插件注册表的编排器；真实数据接入只换 Series 来源，不改编排逻辑。"""

    def __init__(self, plugins: Mapping[str, ModelPlugin] | None = None) -> None:
        self._plugins: dict[str, ModelPlugin] = dict(plugins or {})
        if not self._plugins:
            self._plugins = {
                "naive": NaivePlugin(),
                "statsforecast": StatsForecastPlugin(),
                "lightgbm": LightGBMPlugin(),
            }

    @property
    def plugins(self) -> Mapping[str, ModelPlugin]:
        return self._plugins

    def run(self, request: ForecastRequest) -> ForecastResult:
        """执行一次预测编排；所有结果均为不可变数据，便于重跑对账。"""
        as_of = require_aware(request.as_of, field="as_of")
        cards: dict[str, ModelCard] = {
            name: plugin.describe() for name, plugin in self._plugins.items()
        }
        profiles = tuple(build_profile(series, as_of) for series in request.series)
        clusters = assign_clusters(profiles)
        origins = _rolling_origins(request.series, as_of)

        degradation: list[dict[str, str]] = []
        points: list[dict[str, object]] = []
        intervals: list[dict[str, object]] = []
        routes: list[dict[str, object]] = []
        shap_inputs: list[dict[str, object]] = []
        backtest_wapes: dict[str, float] = {}
        agg_wape_before: float | None = None
        base_wape_before = 0.0
        base_wape_after = 0.0
        # 首条序列实际选中的模型版本（与 shap_inputs[0] 同批次），不是硬凑的占位值。
        selected_model_version = ""
        # 预测图同批产物：可见观测、逐序列档位、B 档参考值。
        visible_rows: list[dict[str, object]] = []
        series_tiers: list[str] = []
        series_weeks: list[int] = []
        references: list[dict[str, object]] = []

        for series, profile, cluster in zip(request.series, profiles, clusters, strict=True):
            visible = visible_observations(series, as_of)
            weeks = _history_weeks(visible)
            series_weeks.append(weeks)
            # 与模型取数同一批：只含 knowledge_time <= as_of 的观测，前端据此画历史实线。
            visible_rows.extend(
                {
                    "series_id": series.series_id,
                    "occurred_at": obs.occurred_at.isoformat(),
                    "value": obs.value,
                    "known_at": obs.known_at.isoformat() if obs.known_at else None,
                    "business_known_at": (
                        obs.business_known_at.isoformat() if obs.business_known_at else None
                    ),
                }
                for obs in visible
            )
            exogenous_available = any(obs.exogenous for obs in visible)
            wapes = self._backtest_wapes(series, origins, request.horizons)
            for name, value in wapes.items():
                backtest_wapes.setdefault(name, value)
            decision = route(
                profile,
                cluster,
                cards,
                wapes,
                frequency="D",
                horizons=request.horizons,
                exogenous_available=exogenous_available,
            )
            routes.append(decision.as_dict())

            selected = decision.selected_model
            plugin = self._plugins[selected]
            train_spec = TrainSpec(series=series)
            try:
                artifact = plugin.fit(train_spec, {"as_of": as_of})
                frame = _safe_predict(
                    plugin,
                    artifact,
                    request.horizons,
                    as_of,
                    degradation,
                    train_spec,
                    {"as_of": as_of},
                    request.future_exogenous,
                )
            except Exception as exc:  # noqa: BLE001 -- 插件崩溃降级是承重墙（决策 43）
                degradation.append({"plugin": selected, "error": str(exc), "fallback": "naive"})
                selected = "naive"
                plugin = self._plugins["naive"]
                artifact = plugin.fit(train_spec, {"as_of": as_of})
                frame = plugin.predict(
                    artifact,
                    PredictSpec(
                        horizons=request.horizons,
                        origin=as_of,
                        future_exogenous=request.future_exogenous,
                    ),
                )

            if not selected_model_version:
                selected_model_version = artifact.model_version

            baseline = self._plugins["naive"]
            baseline_artifact = baseline.fit(train_spec, {"as_of": as_of})
            baseline_frame = baseline.predict(
                baseline_artifact,
                PredictSpec(
                    horizons=request.horizons,
                    origin=as_of,
                    future_exogenous=request.future_exogenous,
                ),
            )
            weights = derive_weights(wapes)
            # 真实模型输出先留存：B 档的 points[].point / reference_point /
            # reference_range 均取自这里，绝不另外合成数值；统计区间路径仍只读
            # 被置空后的 combined（fail-closed，不冒充统计证据）。
            combined_raw = combine_predictions((frame, baseline_frame), weights)
            combined = combined_raw
            if weeks < MIN_HISTORY_WEEKS:
                # C 档（历史 < 1 个月）：需求的硬门槛，拒绝出数、一点不画，保持原样。
                # P0-9a 打回：B 档（4 ≤ weeks < 52）不再因 profile.verdict=证据不足
                # 把真实模型输出置空——该输出要作为参考值透出到 points[]，
                # 统计区间仍由 calibrate_interval 独立 fail-closed。
                combined = tuple(
                    ScoredPoint(horizon=point.horizon, point=None) for point in combined_raw
                )
            # 区间校准只用回测误差（prediction - actual），并按 horizon 分组；
            # 绝不再用相邻日差分（天然偏大，是区间过宽的根因）。
            calibration_origins = _calibration_origins(series, as_of, request.horizons)
            combo_names = tuple(dict.fromkeys((selected, "naive")))
            # 校准是独立统计过程：用同类型插件的独立实例，避免校准用的 predict 调用
            # 混入主链路可观测记录（如 future_exogenous 审计 / 调用 spy）。
            calibration_plugins: dict[str, ModelPlugin] = {}
            for name in combo_names:
                original = self._plugins[name]
                try:
                    calibration_plugins[name] = type(original)()
                except Exception:  # noqa: BLE001 -- 无参构造失败时退回原实例
                    calibration_plugins[name] = original
            errors_by_h = self._collect_backtest_errors_by_h(
                series,
                visible,
                calibration_origins,
                request.horizons,
                combo_names,
                weights,
                plugins=calibration_plugins,
            )

            point_start = len(points)
            sample_sizes: list[int] = []
            intervals_pass = True
            for point in combined:
                residuals_h = errors_by_h.get(point.horizon, [])
                interval = calibrate_interval(
                    series_id=series.series_id,
                    horizon=point.horizon,
                    point=point.point,
                    residuals=residuals_h,
                    sample_size=len(residuals_h),
                )
                sample_sizes.append(len(residuals_h))
                intervals_pass = intervals_pass and interval.verdict == VERDICT_PASS
                interval_row = interval.as_dict()
                # P25/P45/P55/P75 与 P10/P90 同源：同一批回测残差的 np.quantile。
                extra = _extra_quantile_values(point.point, residuals_h, len(residuals_h))
                interval_row.update(extra)
                intervals.append(interval_row)
                # 对外统一暴露共形校准区间：插件自带的差分分位数不再冒充预测区间。
                points.append(
                    {
                        "series_id": series.series_id,
                        "horizon": point.horizon,
                        "point": point.point,
                        "p10": interval.p10,
                        "p50": interval.p50,
                        "p90": interval.p90,
                        **extra,
                    }
                )

            # 三档判定只在此处实现一次；前端只读 as_dict() 的标记，不反推周数。
            series_sample_size = min(sample_sizes) if sample_sizes else 0
            tier = _history_tier(weeks, series_sample_size, intervals_pass)
            series_tiers.append(tier)
            if tier == TIER_REJECTED:
                # C 档：点数字位保持 null，统计区间继续 fail-closed。
                for row in points[point_start:]:
                    row["point"] = None
            elif tier == TIER_REFERENCE:
                # P0-9a：B 档 point 不再置空。取自被置空前留存的真实组合点预测
                # （combined_raw），绝不另造数值；无任何模型输出时仍为 null，不合成。
                # P10/P90 等统计分位仍由 calibrate_interval 保持 null，不冒充统计区间。
                reason = _reference_reason(weeks, series_sample_size)
                raw_by_h = {raw.horizon: raw for raw in combined_raw}
                for row in points[point_start:]:
                    raw = raw_by_h.get(cast(int, row["horizon"]))
                    row["point"] = raw.point if raw is not None else None
                    row["evidence_grade"] = EVIDENCE_HYPOTHESIS
                    row["reason"] = reason
                    row["upgrade_condition"] = REFERENCE_UPGRADE_CONDITION
                # 参考范围取模型自带包络（raw.p10/raw.p90），明确标"非统计区间"。
                for raw in combined_raw:
                    low, high = raw.p10, raw.p90
                    references.append(
                        {
                            "series_id": series.series_id,
                            "horizon": raw.horizon,
                            "reference_point": raw.point,
                            "reference_range": [low, high]
                            if low is not None and high is not None
                            else None,
                            "range_label": _REFERENCE_RANGE_LABEL,
                            "reason": reason,
                            "evidence_grade": EVIDENCE_HYPOTHESIS,
                            "upgrade_condition": REFERENCE_UPGRADE_CONDITION,
                        }
                    )

            if frame.shap_input is not None:
                shap_inputs.append(
                    {
                        "series_id": series.series_id,
                        "plugin": frame.plugin_name,
                        "engine": frame.engine,
                        "feature_names": list(frame.shap_input.feature_names),
                        "sample_count": frame.shap_input.sample_count,
                    }
                )
            if frame.engine != "native":
                degradation.append(
                    {"plugin": frame.plugin_name, "error": "", "fallback": frame.engine}
                )
            if series.level == "agg":
                agg_wape_before = wapes.get(selected, 0.0)
            base_wape_before = wapes.get("naive", 0.0)
            base_wape_after = wapes.get(selected, base_wape_before)

        # 无聚合层序列时，用底层陪练 WAPE 作聚合层独立预测的诚实近似，禁止填 0 造假数。
        if agg_wape_before is None:
            agg_wape_before = base_wape_before
        reconciliation = reconcile(
            agg_wape_before=agg_wape_before,
            agg_wape_after=base_wape_after,
            base_wape_before=base_wape_before,
            base_wape_after=base_wape_after,
            method="bottom-up",
        )
        overall_verdict = VERDICT_INSUFFICIENT if any(
            profile.verdict == VERDICT_INSUFFICIENT for profile in profiles
        ) or any(
            interval["verdict"] == VERDICT_INSUFFICIENT for interval in intervals
        ) else VERDICT_PASS
        # 多序列取最差档：任一系列不足 1 个月即整体拒绝，任一为参考档即整体参考。
        if TIER_REJECTED in series_tiers:
            chart_tier = TIER_REJECTED
        elif TIER_REFERENCE in series_tiers:
            chart_tier = TIER_REFERENCE
        else:
            chart_tier = TIER_FORMAL
        min_history_rejected = chart_tier == TIER_REJECTED
        reject_reason = ""
        if min_history_rejected:
            shortest = min(series_weeks)
            reject_reason = (
                f"历史仅 {shortest} 周，不足 1 个月最低门槛（{MIN_HISTORY_WEEKS} 周），"
                "请补充历史数据后重试"
            )
        visible_rows.sort(key=lambda row: (str(row["occurred_at"]), str(row["series_id"])))
        return ForecastResult(
            run_id=uuid.uuid4().hex,
            as_of=as_of,
            horizons=request.horizons,
            profiles=tuple(profile.as_dict() for profile in profiles),
            clusters=tuple(cluster.as_dict() for cluster in clusters),
            routes=tuple(routes),
            points=tuple(points),
            intervals=tuple(intervals),
            reconciliation=reconciliation,
            backtests={
                "origins": [origin.isoformat() for origin in origins],
                "execution_semantics": "retrain",
                "wape_by_plugin": backtest_wapes,
                "origin_count": len(origins),
            },
            shap_inputs=tuple(shap_inputs),
            degradation_events=tuple(degradation),
            verdict=overall_verdict,
            model_version=selected_model_version,
            snapshot_id=_input_snapshot_id(request, as_of),
            frozen_at=as_of.isoformat(),
            future_exogenous=request.future_exogenous,
            visible_observations=tuple(visible_rows),
            # C 档连参考值都不给：即便其它序列产出过 references 也整体清空。
            references=() if min_history_rejected else tuple(references),
            min_history_rejected=min_history_rejected,
            reject_reason=reject_reason,
        )

    def run_backtest(self, request: ForecastRequest) -> dict[str, object]:
        """滚动原点回测：每原点重训，原点之后 known 的行只作评估标签。"""
        as_of = require_aware(request.as_of, field="as_of")
        origins = _rolling_origins(request.series, as_of)
        results: dict[str, object] = {}
        for name, plugin in self._plugins.items():
            per_origin: list[dict[str, object]] = []
            for series in request.series:
                for origin in origins:
                    train = visible_observations(series, origin)
                    _assert_no_future_leak(series, origin, train)
                    if len(train) < 52:
                        continue
                    artifact = plugin.fit(TrainSpec(series=series), {"as_of": origin})
                    frame = _safe_predict(
                        plugin,
                        artifact,
                        request.horizons,
                        origin,
                        [],
                        TrainSpec(series=series),
                        {"as_of": origin},
                    )
                    per_origin.append(
                        {
                            "series_id": series.series_id,
                            "origin": origin.isoformat(),
                            "engines": frame.engine,
                            "points": [
                                {
                                    "horizon": p.horizon,
                                    "point": p.point,
                                    "p10": p.p10,
                                    "p50": p.p50,
                                    "p90": p.p90,
                                }
                                for p in frame.points
                            ],
                        }
                    )
            results[name] = {
                "origin_count": len(origins),
                "per_origin": per_origin,
                "execution_semantics": "retrain",
            }
        return {
            "as_of": as_of.isoformat(),
            "results": results,
            "leak_check_passed": True,
            "verdict": VERDICT_PASS,
            "evidence_grade": EVIDENCE_SIMULATED,
        }

    def _backtest_wapes(
        self,
        series: Series,
        origins: tuple[datetime, ...],
        horizons: tuple[int, ...],
    ) -> dict[str, float]:
        if not origins:
            return {name: 0.0 for name in self._plugins}
        spec = BacktestSpec(
            artifact_ref=ArtifactRef(plugin_name="", model_version=""),
            origins=origins,
            horizons=horizons,
            execution_semantics="retrain",
        )
        wapes: dict[str, float] = {}
        for name, plugin in self._plugins.items():
            artifact = plugin.fit(TrainSpec(series=series), {"as_of": origins[-1]})
            artifact = ArtifactRef(
                plugin_name=artifact.plugin_name,
                model_version=artifact.model_version,
                payload=artifact.payload,
            )
            frame = plugin.backtest(
                ArtifactRef(
                    plugin_name=name,
                    model_version=artifact.model_version,
                    payload=artifact.payload,
                ),
                spec,
            )
            wapes[name] = frame.wape
        return wapes

    def _collect_backtest_errors_by_h(
        self,
        series: Series,
        visible: Sequence[Observation],
        origins: tuple[datetime, ...],
        horizons: tuple[int, ...],
        plugin_names: tuple[str, ...],
        weights: Mapping[str, float],
        plugins: Mapping[str, ModelPlugin] | None = None,
    ) -> dict[int, list[float]]:
        """按 horizon 收集组合预测的回测误差（prediction - actual），供共形区间校准。

        每个原点、每个参与组合的插件只 fit 一次（同一 (plugin, origin) 不重复训练）。
        fit 只消费 knowledge_time <= origin 的观测；predict 的评估标签取 origin+h
        当天的实际值，且 _calibration_origins 已保证 origin+h 落在 as_of 之前，
        杜绝未来数据进入校准。单原点失败只丢弃该原点样本，不阻断主预测。
        """
        errors_by_h: dict[int, list[float]] = {h: [] for h in horizons}
        series_key = _series_cache_key(series)
        effective_plugins = plugins if plugins is not None else self._plugins
        plugin_types = {
            name: type(effective_plugins[name]).__name__ for name in plugin_names
        }
        for origin in origins:
            contributions: dict[int, list[tuple[float, float]]] = {h: [] for h in horizons}
            for name in plugin_names:
                plugin = effective_plugins[name]
                cache_key = (
                    series_key,
                    name,
                    plugin_types[name],
                    origin.isoformat(),
                    horizons,
                )
                with _BACKTEST_CACHE_LOCK:
                    cached = _BACKTEST_POINT_CACHE.get(cache_key)
                if cached is None:
                    try:
                        artifact = plugin.fit(TrainSpec(series=series), {"as_of": origin})
                        frame = plugin.predict(
                            artifact, PredictSpec(horizons=horizons, origin=origin)
                        )
                    except Exception:  # noqa: BLE001 -- 单原点失败只丢该原点样本，不阻断主预测
                        continue
                    cached = tuple(
                        (point.horizon, point.point) for point in frame.points
                    )
                    # 只锁缓存操作；fit/predict 放锁外，四路并发不退化成串行。
                    with _BACKTEST_CACHE_LOCK:
                        if len(_BACKTEST_POINT_CACHE) >= _BACKTEST_CACHE_LIMIT:
                            _BACKTEST_POINT_CACHE.pop(next(iter(_BACKTEST_POINT_CACHE)))
                        _BACKTEST_POINT_CACHE[cache_key] = cached
                for point_horizon, value in cached:
                    if value is None or not np.isfinite(value):
                        continue
                    contributions.setdefault(point_horizon, []).append(
                        (weights.get(name, 0.0), value)
                    )
            for horizon in horizons:
                items = contributions.get(horizon, [])
                if not items:
                    continue
                total_weight = sum(weight for weight, _ in items)
                combined_point = (
                    sum(weight * value for weight, value in items) / total_weight
                    if total_weight > 0
                    else sum(value for _, value in items) / len(items)
                )
                actual = _label_at(visible, origin, horizon)
                if actual is None or not np.isfinite(actual):
                    continue
                error = combined_point - actual
                if np.isfinite(error):
                    errors_by_h[horizon].append(float(error))
        return errors_by_h


def _safe_predict(
    plugin: ModelPlugin,
    artifact: ArtifactRef,
    horizons: tuple[int, ...],
    as_of: datetime,
    degradation: list[dict[str, str]],
    train_spec: TrainSpec,
    config: Mapping[str, Any],
    future_exogenous: tuple[Mapping[str, float], ...] = (),
) -> PredictionFrame:
    """predict 崩溃时重新 fit Naive 并记告警（决策 43）。

    不能复用崩溃插件的 artifact：其 payload 结构未必含 Naive 所需训练数据。
    future_exogenous 只进预测，不进回测（回测调用点不传，保持默认空）。
    """
    try:
        return plugin.predict(
            artifact,
            PredictSpec(
                horizons=horizons,
                origin=as_of,
                future_exogenous=future_exogenous,
            ),
        )
    except Exception as exc:  # noqa: BLE001 -- 降级是承重墙，必须兜住所有插件异常
        degradation.append(
            {"plugin": plugin.describe().name, "error": str(exc), "fallback": "naive"}
        )
        fallback = NaivePlugin()
        fallback_artifact = fallback.fit(train_spec, config)
        return fallback.predict(
            fallback_artifact, PredictSpec(horizons=horizons, origin=as_of)
        )


def _rolling_origins(
    series: Sequence[Series], as_of: datetime, count: int = DEFAULT_ORIGIN_COUNT
) -> tuple[datetime, ...]:
    """从可见观测里等距取滚动原点；原点一定早于 as_of。"""
    all_times: set[datetime] = set()
    for item in series:
        for obs in visible_observations(item, as_of):
            all_times.add(obs.occurred_at)
    times = sorted(all_times)
    if len(times) < 2:
        return ()
    start = min(52, len(times) - 1)
    end = len(times) - 1
    if end <= start:
        return ()
    step = max(1, (end - start) // count)
    return tuple(times[index] for index in range(start, end, step))[:count]


def _assert_no_future_leak(
    series: Series, origin: datetime, train: tuple[Observation, ...]
) -> None:
    """防偷看未来硬断言：训练集中任何行的 knowledge_time 都不得晚于原点。"""
    for obs in train:
        if not is_knowledge_visible(
            business_known_at=obs.business_known_at,
            known_at=obs.known_at,
            as_of=origin,
        ):
            raise ValueError(
                f"防泄漏违规：{series.series_id} 的观测 knowledge_time "
                f"晚于原点 {origin.isoformat()}"
            )


def attach_enriched_source_fields(
    references: Sequence[dict[str, object]],
    enriched: Mapping[str, object],
) -> None:
    """B 档 references[] 字段透传：把 EnrichedReference 的来源字段并入每一行。

    只增字段、不改写 reference_point / reason / upgrade_condition 等既有真实模型输出；
    三档判定、阈值与升级条件都不在此处触碰。A / C 档没有 references，调用方不调用。
    """
    source_note = enriched.get("source_note")
    if not isinstance(source_note, dict):
        return
    fields: dict[str, object] = {
        "tier": enriched.get("tier", ""),
        "source_mark": enriched.get("source_mark", ""),
        "source_note": source_note,
        "convergence": enriched.get("convergence", {}),
        "source_grade": source_note.get("source_grade", ""),
        "watermark": enriched.get("watermark", ""),
        "own_reference": enriched.get("own_reference"),
        "fallback_reason": enriched.get("fallback_reason", ""),
    }
    for row in references:
        row.update(fields)


__all__ = [
    "ForecastOrchestrator",
    "ForecastRequest",
    "ForecastResult",
    "IntervalResult",
    "attach_enriched_source_fields",
]
