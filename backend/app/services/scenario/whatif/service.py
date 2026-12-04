"""F-T05 What-if 编排层（实施方案 §F-T05 / 施工图纸-终版.md §16.2.5 / §16.4.3 / §16.5）。

边界：
- tenant_id 由网关注入；as_of 必填且 aware，缺失 / naive 一律 LEAK_GUARD_VIOLATION。
- 基线曲线来自真实 ForecastOrchestrator.run()（演示 CSV 只读），假设曲线由
  future_exogenous（促销）或确定性规则（延迟 / 天气）作用在同一批基线上产生。
- R11：任一关键参数为「人工假设」→ render_mode=ab_guidance，且无论何种模式都
  不落任何金额 / 净损益 / ROI 字段，不渲染排名；响应体只给方向与区间。
- 无实证分布 → range_basis=不可计算，区间两列为空；无数值参数 → 假设曲线不出，
  只给业务语义定性方向，不硬算数字。
- scenario_run 表尚未建（本轮不改 migration）：进程内 append-only 台账代替落库，
  真实落库后替换 ledger / repository，接口不变。
"""

from __future__ import annotations

import csv
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol, TypedDict, cast

from backend.app.core.contracts.requests import LEAK_GUARD_VIOLATION
from backend.app.core.guards.evidence import (
    CRITICAL_PARAMS,
    EVIDENCE_HYPOTHESIS,
    EVIDENCE_REAL,
    EvidenceError,
    render_mode_for_params,
    validate_evidence_grade,
)
from backend.app.core.temporal.knowledge_time import require_aware
from backend.app.plugins.models.base import Observation, Series
from backend.app.plugins.models.lightgbm_plugin import LightGBMPlugin
from backend.app.plugins.models.naive_plugin import NaivePlugin
from backend.app.services.forecast_orchestrator import (
    ForecastOrchestrator,
    ForecastRequest,
)
from backend.app.services.scenario.whatif.calculator import (
    DIRECTIONS,
    SCENARIO_TYPES,
    CurvePoint,
    Direction,
    RangeBasis,
    ScenarioAssumption,
    ScenarioType,
    apply_delay_rule,
    apply_weather_rule,
    build_promo_future_exogenous,
    compute_impact_range,
    direction_from_curves,
    semantic_direction,
    validate_params,
)

# §16.5 权威错误码（不自造等价码）。
SCEN_ARTIFICIAL_RANKING_REJECTED = "SCEN_ARTIFICIAL_RANKING_REJECTED"
SCEN_DISCLAIMER_MISSING = "SCEN_DISCLAIMER_MISSING"
SCEN_NO_DISTRIBUTION = "SCEN_NO_DISTRIBUTION"
DISCLAIMER = "这是情景假设，不是预测，不是因果"
# 只用插件公开声明支持的期限：三个插件的 supported_horizons 均为 (1,2,4,8)。
# 含 3 时四道闸 gate1 会把全部候选淘汰并降级到 naive，促销无法触达真实模型。
DEFAULT_HORIZONS: tuple[int, ...] = (1, 2, 4, 8)
_DEFAULT_SKU = "ALL-PRODUCTS"
_EXO_FIELDS: tuple[str, ...] = (
    "discount",
    "is_promo",
    "is_stockout",
    "holiday_flag",
    "activity_flag",
    "precpt",
    "avg_temperature",
    "avg_humidity",
    "avg_wind_level",
)
_PARAM_TO_CRITICAL: dict[str, str] = {
    "discount": "lift",
    "delay_days": "carryover",
    "temp_drop_c": "baseline_uplift",
}
_PROJECT_ROOT = Path(__file__).resolve().parents[5]
_DEFAULT_CSV = _PROJECT_ROOT / "poC数据" / "PoC演示数据-真实底座加模拟补丁.csv"
_FALLBACK_CSV = _PROJECT_ROOT / "poC数据" / "PoC演示数据-业务闭环扩展版.csv"

class ForecastRunner(Protocol):
    """真实预测编排器或测试替身；只依赖 run()，不依赖具体插件实现。"""

    def run(self, request: ForecastRequest) -> object: ...


class _Bucket(TypedDict):
    """CSV 按 (sku, 日) 聚合的中间桶。"""

    value: float
    known: datetime | None
    exo: dict[str, list[float]]


# 强制只用 naive + lightgbm：默认路由可能选中不消费 future_exogenous 的 statsforecast，
# 促销假设必须交给真正消费 exo_ 特征的链路；理由随响应 note 一起给用户，不隐藏。
_DEFAULT_RUNNER = ForecastOrchestrator(
    plugins={"naive": NaivePlugin(), "lightgbm": LightGBMPlugin()}
)


class ScenarioError(Exception):
    """携带权威错误码的场景域拒绝异常。"""

    def __init__(self, code: str, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def http_status_for(code: str) -> int:
    """错误码 → HTTP 状态（§16.5）。200 业务终态码只在响应体 code 中表达。"""
    if code in (SCEN_NO_DISTRIBUTION, "OK"):
        return 200
    return 422


@dataclass(frozen=True)
class ScenarioRecord:
    """一次场景运行的完整产物；字段与 scenario_run 表意图一一对应，不存金额。"""

    scenario_id: str
    tenant_id: str
    version: str
    base_run_ref: str
    scenario_type: ScenarioType
    assumption_params: dict[str, float]
    param_evidence_grade: dict[str, str]
    render_mode: str
    impact_direction: Direction
    impact_range_low: float | None
    impact_range_high: float | None
    range_basis: RangeBasis
    disclaimer: str
    baseline_curve: tuple[CurvePoint, ...]
    scenario_curve: tuple[CurvePoint, ...] | None
    simulation_flag: bool
    evidence_grade: str
    note: str
    mechanism: str
    as_of: str

    def as_dict(self, *, full: bool) -> dict[str, object]:
        data: dict[str, object] = {
            "scenario_id": self.scenario_id,
            "tenant_id": self.tenant_id,
            "version": self.version,
            "base_run_ref": self.base_run_ref,
            "scenario_type": self.scenario_type,
            "assumption_params": dict(self.assumption_params),
            "param_evidence_grade": dict(self.param_evidence_grade),
            "render_mode": self.render_mode,
            "impact_direction": self.impact_direction,
            "impact_range_low": self.impact_range_low,
            "impact_range_high": self.impact_range_high,
            "range_basis": self.range_basis,
            "disclaimer": self.disclaimer,
            "simulation_flag": self.simulation_flag,
            "evidence_grade": self.evidence_grade,
            "note": self.note,
            "mechanism": self.mechanism,
            "as_of": self.as_of,
            "amount_field_count": 0,
            "ranking_rendered": False,
        }
        if full:
            data["baseline_curve"] = [
                {"horizon": point.horizon, "point": point.point, "label": point.label}
                for point in self.baseline_curve
            ]
            data["scenario_curve"] = (
                [
                    {"horizon": point.horizon, "point": point.point, "label": point.label}
                    for point in self.scenario_curve
                ]
                if self.scenario_curve is not None
                else None
            )
        return data


class SeriesRepository:
    """演示 CSV 只读仓储：按日聚合，已知时点按保守最晚 known_at 截断。"""

    def __init__(self, csv_path: Path | None = None, max_days: int = 420) -> None:
        self._csv_path = csv_path or (_DEFAULT_CSV if _DEFAULT_CSV.is_file() else _FALLBACK_CSV)
        self._max_days = max_days
        self._cache: tuple[Series, ...] | None = None

    def _load(self) -> tuple[Series, ...]:
        if self._cache is not None:
            return self._cache
        grouped: dict[tuple[str, str], _Bucket] = {}
        if self._csv_path.is_file():
            with self._csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
                for row in csv.DictReader(handle):
                    sku = str(row.get("product_id") or "")
                    day = str(row.get("occurred_at") or "")[:10]
                    if not sku or not day:
                        continue
                    try:
                        value = float(str(row.get("sale_amount") or ""))
                    except ValueError:
                        continue
                    key = (sku, day)
                    bucket = grouped.setdefault(
                        key,
                        {"value": 0.0, "known": None, "exo": {name: [] for name in _EXO_FIELDS}},
                    )
                    bucket["value"] += value
                    try:
                        known = datetime.fromisoformat(
                            str(row.get("known_at") or "")[:10]
                        ).replace(tzinfo=timezone.utc)
                    except ValueError:
                        known = None
                    if known is not None:
                        current = bucket["known"]
                        if current is None or known > current:
                            bucket["known"] = known
                    exo = bucket["exo"]
                    for name in _EXO_FIELDS:
                        try:
                            exo[name].append(float(str(row.get(name) or "")))
                        except ValueError:
                            continue
        series: dict[str, list[Observation]] = {}
        for (sku, day), bucket in sorted(grouped.items()):
            known = bucket["known"]
            if known is None:
                continue  # 无可知时点的观测不可见，不补默认时间。
            exo = bucket["exo"]
            series.setdefault(sku, []).append(
                Observation(
                    occurred_at=datetime.fromisoformat(day).replace(tzinfo=timezone.utc),
                    value=bucket["value"],
                    known_at=known,
                    exogenous={
                        name: sum(values) / len(values)
                        for name, values in exo.items()
                        if values
                    },
                )
            )
        all_observations = tuple(
            obs for rows in series.values() for obs in rows
        )
        result: list[Series] = [
            Series(series_id=sku, observations=tuple(rows), level="base")
            for sku, rows in sorted(series.items())
        ]
        if all_observations:
            result.append(
                Series(
                    series_id=_DEFAULT_SKU,
                    observations=all_observations,
                    level="agg",
                )
            )
        self._cache = tuple(result)
        return self._cache

    def get_series(self, sku: str, as_of: datetime) -> Series | None:
        """同一 sku 只取已知时点 <= as_of 的观测；无可见数据返回 None，不造曲线。"""
        boundary = as_of.astimezone(timezone.utc)
        for item in self._load():
            if item.series_id != sku:
                continue
            visible = tuple(
                obs
                for obs in item.observations
                if obs.known_at is not None and obs.known_at <= boundary
            )
            if not visible:
                return None
            # 最近 N 天真实可见历史：全量 770 天跑两轮完整编排会超时，
            # 限定窗口后仍由真实模型从真实观测算出基线，不合成数字。
            window = visible[-self._max_days :]
            return Series(item.series_id, window, item.group_id, item.level)
        return None


class ScenarioLedger:
    """进程内 append-only 场景台账；按租户 + SKU + as_of + version 幂等。"""

    def __init__(self) -> None:
        self._records: tuple[ScenarioRecord, ...] = ()

    def find(
        self, tenant_id: str, sku: str, as_of: str, version: str
    ) -> ScenarioRecord | None:
        for record in reversed(self._records):
            if (
                record.tenant_id == tenant_id
                and record.base_run_ref == sku
                and record.as_of == as_of
                and record.version == version
            ):
                return record
        return None

    def append(self, record: ScenarioRecord) -> None:
        self._records = (*self._records[-49:], record)

    def list(
        self, tenant_id: str, sku: str, as_of: str
    ) -> tuple[ScenarioRecord, ...]:
        return tuple(
            record
            for record in self._records
            if record.tenant_id == tenant_id
            and record.base_run_ref == sku
            and record.as_of == as_of
        )

    def get(self, scenario_id: str) -> ScenarioRecord | None:
        for record in self._records:
            if record.scenario_id == scenario_id:
                return record
        return None


SCENARIO_LEDGER = ScenarioLedger()
_REPOSITORY = SeriesRepository()
_RUN_CACHE: dict[tuple[int, str, str, tuple[int, ...], tuple[str, ...]], object] = {}


def _run_forecast(
    runner: ForecastRunner,
    series: Series,
    as_of: datetime,
    horizons: tuple[int, ...],
    future_exogenous: tuple[Mapping[str, float], ...],
) -> object:
    """同批次同计划复用一次真实编排结果；不同计划绝不混用。"""
    key = (
        id(runner),
        series.series_id,
        as_of.isoformat(),
        horizons,
        tuple(
            ",".join(f"{name}={value}" for name, value in sorted(plan.items()))
            for plan in future_exogenous
        ),
    )
    if key not in _RUN_CACHE:
        if len(_RUN_CACHE) > 16:
            _RUN_CACHE.clear()
        _RUN_CACHE[key] = runner.run(
            ForecastRequest(
                as_of=as_of,
                horizons=horizons,
                series=(series,),
                future_exogenous=future_exogenous,
            )
        )
    return _RUN_CACHE[key]


def _curve_of(result: object) -> tuple[CurvePoint, ...]:
    """从真实预测结果取点；点缺省保留 None，不补 0、不补假数。"""
    points = getattr(result, "points", ())
    curve: list[CurvePoint] = []
    for row in cast("Sequence[Mapping[str, object]]", points):
        raw = row.get("point")
        value = float(raw) if isinstance(raw, (int, float)) else None
        horizon = row.get("horizon")
        curve.append(
            CurvePoint(
                horizon=int(horizon) if isinstance(horizon, int) else len(curve) + 1,
                point=value,
                label="基线",
            )
        )
    return tuple(curve)


def _normalize_grades(
    param_grades: Mapping[str, str], param_refs: Mapping[str, str | None]
) -> dict[str, str]:
    """场景参数等级映射到 §11.8 关键参数；未给出的关键参数按人工假设 fail-closed。"""
    normalized: dict[str, str] = {}
    for name, grade in param_grades.items():
        try:
            validate_evidence_grade(grade, param_refs.get(name))
        except EvidenceError as exc:
            raise ScenarioError(exc.code, exc.message) from exc
        normalized[_PARAM_TO_CRITICAL.get(name, name)] = grade
    for name in CRITICAL_PARAMS:
        normalized.setdefault(name, EVIDENCE_HYPOTHESIS)
    return normalized


def _wrap(code: str, data: object, message: str) -> dict[str, object]:
    return {"code": code, "data": data, "message": message}


def evaluate_whatif(
    *,
    tenant_id: str,
    as_of: datetime,
    scenario_type: str,
    sku: str = _DEFAULT_SKU,
    version: str = "",
    params: Mapping[str, float] | None = None,
    param_grades: Mapping[str, str] | None = None,
    param_refs: Mapping[str, str | None] | None = None,
    distribution: Sequence[float] | None = None,
    direction_hint: str = "",
    ranking_requested: bool = False,
    runner: ForecastRunner | None = None,
    repository: SeriesRepository | None = None,
    ledger: ScenarioLedger | None = None,
    horizons: tuple[int, ...] = DEFAULT_HORIZONS,
) -> dict[str, object]:
    """产出基线 + 假设曲线、影响方向、区间；任何金额位都不进入响应体。"""
    boundary = require_aware(as_of, field="as_of")
    if ranking_requested:
        raise ScenarioError(
            SCEN_ARTIFICIAL_RANKING_REJECTED,
            "场景评估不渲染净损益 / ROI 金额排名（R11 + F24 门禁）",
        )
    if scenario_type not in SCENARIO_TYPES:
        raise ScenarioError(LEAK_GUARD_VIOLATION, f"未知场景类型：{scenario_type}")
    if direction_hint and direction_hint not in DIRECTIONS:
        raise ScenarioError(LEAK_GUARD_VIOLATION, f"未知影响方向提示：{direction_hint}")

    active_ledger = ledger or SCENARIO_LEDGER
    label = version or f"{scenario_type}-{boundary.date().isoformat()}"
    existing = active_ledger.find(tenant_id, sku, boundary.isoformat(), label)
    if existing is not None:
        return _wrap("OK", existing.as_dict(full=True), "同版本重复评估，幂等返回既有运行")

    numeric = dict(params or {})
    try:
        validate_params(scenario_type, numeric)
    except ValueError as exc:
        raise ScenarioError(LEAK_GUARD_VIOLATION, str(exc)) from exc
    grades = _normalize_grades(param_grades or {}, param_refs or {})
    mode = render_mode_for_params(grades)

    assumption = ScenarioAssumption(
        scenario_type=scenario_type,
        params=numeric,
        distribution=tuple(distribution or ()),
    )
    active_runner = runner or _DEFAULT_RUNNER
    active_repo = repository or _REPOSITORY
    series = active_repo.get_series(sku, boundary)
    baseline: tuple[CurvePoint, ...] = ()
    scenario_curve: tuple[CurvePoint, ...] | None = None
    mechanism = ""
    note = ""
    if series is None:
        note = f"未找到 {sku} 在 as_of 之前可见的历史序列：基线不出数，假设曲线不出"
    else:
        history_note = f"基线窗口：{len(series.observations)} 天真实可见历史"
        note = f"{note}；{history_note}" if note else history_note
        baseline = _curve_of(_run_forecast(active_runner, series, boundary, horizons, ()))
        if not baseline:
            note = "真实预测没有可用数字位：基线不出数，假设曲线不出"
        elif assumption.has_numeric_params:
            if scenario_type == "促销":
                plan = build_promo_future_exogenous(
                    float(numeric["discount"]), len(baseline)
                )
                scenario_result = _run_forecast(
                    active_runner, series, boundary, horizons, plan
                )
                scenario_curve = _curve_of(scenario_result)
                scenario_curve = tuple(
                    CurvePoint(point.horizon, point.point, "假设") for point in scenario_curve
                )
                mechanism = (
                    "促销折扣经 future_exogenous 传给 LightGBM exo_discount / exo_is_promo "
                    "特征后真实重算；首期促销、后续恢复原价"
                )
                note = "假设曲线来自模型真实输出；方向由基线与假设总量比较得出"
            elif scenario_type == "延迟":
                scenario_curve = apply_delay_rule(baseline, int(numeric["delay_days"]))
                mechanism = (
                    f"到货延迟 {int(numeric['delay_days'])} 天 → 有效满足曲线确定性平移："
                    "延迟期内无到货满足量，之后取基线 h-N 期点；"
                    "有限窗口内有效满足总量下降，缺口按规则标注"
                )
                note = "这是确定性平移规则，不是模型重训结果"
            else:
                scenario_curve = apply_weather_rule(baseline, float(numeric["temp_drop_c"]))
                mechanism = (
                    "天气 ΔT 确定性需求系数 multiplier = 1 + 0.02·ΔT（上限 ±0.5），"
                    "逐期乘在基线上"
                )
                note = "这是业务语义规则，不是因果结论"
        else:
            mechanism = "无数值参数：不构造假设曲线，只按业务语义给定性方向"
            note = "无参数场景只给影响方向，不硬算数字"

    if scenario_curve is not None:
        direction = direction_from_curves(baseline, scenario_curve)
    else:
        direction = semantic_direction(scenario_type, direction_hint)

    low: float | None = None
    high: float | None = None
    basis: RangeBasis = "不可计算"
    range_note = ""
    if assumption.distribution:
        if mode == "full":
            low, high, basis, range_note = compute_impact_range(assumption.distribution)
        else:
            range_note = "关键参数为人工假设：即使给出分布也不给区间（R11）"
    else:
        range_note = "未提供实证分布：区间不可计算，不给数"
    known_at = boundary.astimezone(timezone.utc)
    record = ScenarioRecord(
        scenario_id=str(uuid.uuid4()),
        tenant_id=tenant_id,
        version=label,
        base_run_ref=sku,
        scenario_type=scenario_type,
        assumption_params=numeric,
        param_evidence_grade=grades,
        render_mode=mode,
        impact_direction=direction,
        impact_range_low=low,
        impact_range_high=high,
        range_basis=basis,
        disclaimer=DISCLAIMER,
        baseline_curve=baseline,
        scenario_curve=scenario_curve,
        simulation_flag=True,
        evidence_grade=(
            EVIDENCE_REAL if mode == "full" and basis == "实证分布" else EVIDENCE_HYPOTHESIS
        ),
        note="；".join(part for part in (note, mechanism, range_note) if part),
        mechanism=mechanism,
        as_of=known_at.isoformat(),
    )
    active_ledger.append(record)
    code = "OK" if basis == "实证分布" else SCEN_NO_DISTRIBUTION
    return _wrap(code, record.as_dict(full=True), "")


def list_scenarios(
    *, tenant_id: str, as_of: datetime, sku: str = _DEFAULT_SKU,
    ledger: ScenarioLedger | None = None,
) -> dict[str, object]:
    """版本选择用：列出同租户 + SKU + as_of 的既有场景版本摘要。"""
    boundary = require_aware(as_of, field="as_of")
    active = ledger or SCENARIO_LEDGER
    rows = active.list(tenant_id, sku, boundary.isoformat())
    return _wrap(
        "OK",
        {
            "versions": [row.as_dict(full=False) for row in rows],
            "total": len(rows),
            "as_of": boundary.isoformat(),
            "sku": sku,
        },
        "",
    )


def get_scenario(
    *, scenario_id: str, ledger: ScenarioLedger | None = None
) -> dict[str, object]:
    """按 scenario_id 取完整曲线；不存在返回 NOT_FOUND，不返回假场景。"""
    active = ledger or SCENARIO_LEDGER
    record = active.get(scenario_id)
    if record is None:
        raise ScenarioError("NOT_FOUND", f"场景不存在：{scenario_id}", 404)
    return _wrap("OK", record.as_dict(full=True), "")


__all__ = [
    "DEFAULT_HORIZONS",
    "DISCLAIMER",
    "SCENARIO_LEDGER",
    "SCEN_ARTIFICIAL_RANKING_REJECTED",
    "SCEN_DISCLAIMER_MISSING",
    "SCEN_NO_DISTRIBUTION",
    "ScenarioError",
    "ScenarioLedger",
    "ScenarioRecord",
    "SeriesRepository",
    "evaluate_whatif",
    "get_scenario",
    "http_status_for",
    "list_scenarios",
]
