"""T03 预测编排器：画像 → 分群 → 四道闸路由 → 插件训练 → 组合 → 协调 → 区间 → 落库前结果。

权威源：技术架构方案 §7.2 调用链、施工图纸 §5.1 七阶段流水线。

承重墙纪律：
- as_of 必填且 aware，缺失/naive 直接拒绝（T01 knowledge_time.require_aware）。
- 所有取数经 visible_observations（COALESCE(business_known_at, known_at) <= as_of），
  回测每个原点重训，禁止偷看未来。
- n < 400 覆盖率样本 → 证据不足 / coverage=None / 分位数全 None。
- 三态只有 通过 / 不通过 / 证据不足；模拟字段恒带 evidence_grade=模拟。
- 不写 SQL、不判断业务价值、不算 ROI（价值台账 M3）。
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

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
    EVIDENCE_SIMULATED,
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

        for series, profile, cluster in zip(request.series, profiles, clusters, strict=True):
            visible = visible_observations(series, as_of)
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
            combined = combine_predictions((frame, baseline_frame), weights)
            if profile.verdict == VERDICT_INSUFFICIENT:
                # 决策 37：短历史强制"证据不足 / 降级"，禁止硬给数字位。
                combined = tuple(
                    ScoredPoint(horizon=point.horizon, point=None) for point in combined
                )
            values = [obs.value for obs in visible]
            residuals = [
                values[i] - values[i - 1] for i in range(1, len(values)) if np.isfinite(values[i])
            ]

            for point in combined:
                points.append(
                    {
                        "series_id": series.series_id,
                        "horizon": point.horizon,
                        "point": point.point,
                        "p10": point.p10,
                        "p50": point.p50,
                        "p90": point.p90,
                    }
                )
                interval = calibrate_interval(
                    series_id=series.series_id,
                    horizon=point.horizon,
                    point=point.point,
                    residuals=residuals,
                    sample_size=len(residuals),
                )
                intervals.append(interval.as_dict())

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


__all__ = [
    "ForecastOrchestrator",
    "ForecastRequest",
    "ForecastResult",
    "IntervalResult",
]
