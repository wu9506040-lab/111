"""F-T04 价值看板编排层（施工图纸-终版.md §16.2.6 / §16.4 §16.6 / 实施方案 §F-T04）。

边界：
- value_metric 表尚未建成（011 迁移明确不建），本轮不落库：按 scope×as_of 从扩展版 CSV
  只读计算，进程内组成对照，不做任何写入；真实落库后替换 repository，接口不变。
- tenant_id 由网关注入；as_of 必填无默认、必须 aware，只消费 known_at <= as_of 的记录。
- Before/After 成对：缺一则该指标两列同时为空、delta 空、verdict=证据不足，前端不渲染。
- 三口径同屏（§7.4）：严格 / 还原 / 全量一次给全，缺任一栏整指标不渲染。
- 证据等级恒三档；本演示取「人工假设」，simulation_flag=true 独立承载水印。
- 按 F24 展示门禁：响应体不落任何金额类字段，只给指标与相对变化百分比。
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Protocol

from backend.app.core.profiling.actual_basis import build_triple
from backend.app.core.profiling.models import RuleVersions
from backend.app.core.temporal.knowledge_time import require_aware
from backend.app.services.value_proof.calculator import (
    MIN_HISTORY_DAYS,
    METRIC_TYPES,
    DailyRecord,
    MetricPair,
    MetricValues,
    aggregate,
    demand_boxes_by_sku,
    make_pair,
    to_pairs,
)

# §16.5 权威错误码：200 业务终态码，表示指标不渲染，不评价统计正确性。
VALUE_PAIR_INCOMPLETE = "VALUE_PAIR_INCOMPLETE"

_PROJECT_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_EXTENDED_CSV = _PROJECT_ROOT / "poC数据" / "PoC演示数据-业务闭环扩展版.csv"
_DEFAULT_SCOPE = "LOC-274"
_RESTORE_ERROR_RATE = 0.15
_DISCLAIMER = "演示数据 · 非真实客户结果；只展示指标变化"


class ValueProofError(Exception):
    """携带权威错误码的价值看板域拒绝异常。"""

    def __init__(self, code: str, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


@dataclass(frozen=True)
class VisibleData:
    """一次可见数据快照：记录 + 口径标注所需计数。"""

    records: tuple[DailyRecord, ...]
    observed_days: int
    pure_days: int
    pollution_codes: tuple[str, ...]


class ValueDataRepository(Protocol):
    """价值指标只读契约；真实数据接入后替换实现，接口不变（F-T09）。"""

    def get_visible_data(
        self, *, scope: str, as_of: datetime
    ) -> VisibleData: ...


class CsvDemoRepository:
    """演示数据仓库：只读 40 列扩展版 CSV，按双时间过滤，绝不编造缺失字段。"""

    def __init__(self, csv_path: Path | None = None) -> None:
        self._csv_path = csv_path or DEFAULT_EXTENDED_CSV
        self._cache: tuple[dict[str, str | None], ...] | None = None

    def _load(self) -> tuple[dict[str, str | None], ...]:
        if self._cache is not None:
            return self._cache
        rows: list[dict[str, str | None]] = []
        if self._csv_path.is_file():
            with self._csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
                reader = csv.DictReader(handle)
                required = {
                    "product_id", "store_id", "occurred_at", "known_at", "sale_amount",
                    "on_hand_qty", "lead_time_days", "service_level_target",
                    "stockout_days", "is_stockout", "is_promo", "holiday_flag",
                }
                if required.issubset(set(reader.fieldnames or ())):
                    rows = [dict(row) for row in reader]
        self._cache = tuple(rows)
        return self._cache

    @staticmethod
    def _optional_float(row: dict[str, str | None], field: str) -> float | None:
        raw = str(row.get(field) or "").strip()
        if not raw:
            return None
        try:
            value = float(raw)
        except ValueError:
            return None
        return value if value == value and abs(value) != float("inf") else None

    @staticmethod
    def _optional_int(row: dict[str, str | None], field: str) -> int | None:
        value = CsvDemoRepository._optional_float(row, field)
        return int(value) if value is not None else None

    @staticmethod
    def _flag(row: dict[str, str | None], field: str) -> int:
        value = CsvDemoRepository._optional_float(row, field)
        return 1 if value is not None and value > 0 else 0

    def get_visible_data(self, *, scope: str, as_of: datetime) -> VisibleData:
        """按 scope（LOC-274）取双时间可见记录；缺失字段保留 None，交计算器判证据不足。"""
        boundary = as_of.astimezone(timezone.utc)
        records: list[DailyRecord] = []
        days: set[date] = set()
        pure_days_set: set[date] = set()
        pollution: set[str] = set()
        for row in self._load():
            store = str(row.get("store_id") or "")
            if not store or f"LOC-{int(float(store))}" != scope:
                continue
            try:
                occurred = date.fromisoformat(str(row.get("occurred_at") or "")[:10])
                known = date.fromisoformat(str(row.get("known_at") or "")[:10])
            except ValueError:
                continue
            if occurred > boundary.date() or known > boundary.date():
                continue
            flag_stockout = self._flag(row, "is_stockout")
            flag_promo = self._flag(row, "is_promo")
            flag_holiday = self._flag(row, "holiday_flag")
            if flag_stockout:
                pollution.add("缺货日")
            if flag_promo:
                pollution.add("促销日")
            if flag_holiday:
                pollution.add("节假日")
            record = DailyRecord(
                sku_id=str(row.get("product_id") or ""),
                occurred_date=occurred,
                sale_amount=self._optional_float(row, "sale_amount"),
                on_hand_qty=self._optional_float(row, "on_hand_qty"),
                stockout_days=self._optional_int(row, "stockout_days"),
                lead_time_days=self._optional_int(row, "lead_time_days"),
                service_level_target=self._optional_float(row, "service_level_target"),
                is_stockout=flag_stockout,
                is_promo=flag_promo,
                holiday_flag=flag_holiday,
            )
            records.append(record)
            days.add(occurred)
            if record.is_pure:
                pure_days_set.add(occurred)
        return VisibleData(
            records=tuple(records),
            observed_days=len(days),
            pure_days=len(pure_days_set),
            pollution_codes=tuple(sorted(pollution)),
        )


def _wrap(code: str, data: object, message: str) -> dict[str, object]:
    return {"code": code, "data": data, "message": message}


def _metric_dict(pair: MetricPair, *, triple: object) -> dict[str, object]:
    return {
        "metric_type": pair.metric_type,
        "unit": pair.unit,
        "before_value": pair.before_value,
        "after_value": pair.after_value,
        "delta_value": pair.delta_value,
        "change_pct": pair.change_pct,
        "verdict": pair.verdict,
        "reason": pair.reason,
        "actual_basis": triple,
    }


def _insufficient_metric(metric_type: str, reason: str) -> dict[str, object]:
    unit = {"库存周转天数": "天", "现货满足率": "%", "缺货率": "%"}[metric_type]
    return {
        "metric_type": metric_type,
        "unit": unit,
        "before_value": None,
        "after_value": None,
        "delta_value": None,
        "change_pct": None,
        "verdict": "证据不足",
        "reason": reason,
        "actual_basis": None,
    }


def _build_triple(
    *,
    metric_type: str,
    values: MetricValues,
    snapshot: VisibleData,
) -> object | None:
    """三口径同屏：严格取纯净日、还原给敏感性区间、全量带污染标注；缺一栏返回 None。"""
    if snapshot.observed_days <= 0 or snapshot.pure_days < MIN_HISTORY_DAYS:
        return None
    full_demand, _ = demand_boxes_by_sku(snapshot.records)
    strict_demand, strict_days = demand_boxes_by_sku(snapshot.records, pure_only=True)
    if full_demand <= 0 or strict_demand <= 0 or strict_days <= 0:
        return None
    # 同一批在手水位，只换分母口径：严格口径用纯净日销量。
    before_on_hand_total = values.turnover_before * full_demand
    strict_turnover = before_on_hand_total / strict_demand
    strict_value = {
        "库存周转天数": strict_turnover,
        "现货满足率": 100.0,  # 纯净日按定义无缺货
        "缺货率": 0.0,
    }[metric_type]
    full_value = {
        "库存周转天数": values.turnover_before,
        "现货满足率": values.fill_before,
        "缺货率": values.stockout_before,
    }[metric_type]
    coverage = snapshot.pure_days / snapshot.observed_days
    pollution_rate = 1.0 - coverage
    try:
        triple = build_triple(
            strict_value=strict_value,
            strict_coverage_rate=coverage,
            strict_n_points=snapshot.pure_days,
            restored_value=full_value,
            restored_interval=(
                full_value * (1.0 - _RESTORE_ERROR_RATE),
                full_value * (1.0 + _RESTORE_ERROR_RATE),
            ),
            restored_rule_version="restore-v1",
            restored_n_points=snapshot.observed_days,
            full_value=full_value,
            full_pollution_rate=pollution_rate,
            full_pollution_codes=list(snapshot.pollution_codes),
            full_n_points=snapshot.observed_days,
            rule_versions=RuleVersions(
                restore="restore-v1", comparability="compare-v1",
                cleaning="clean-v1", mapping="map-v1",
            ),
        )
    except ValueError:
        return None
    return triple.model_dump()


def get_value_metrics(
    repository: ValueDataRepository,
    *,
    tenant_id: str,
    as_of: datetime,
    scope: str = _DEFAULT_SCOPE,
) -> dict[str, object]:
    """按 scope×as_of 计算三类指标；成对缺一 / 三口径缺栏均不渲染该指标。"""
    del tenant_id  # tenant_id 由网关注入；本轮只读计算，不写库。
    boundary = require_aware(as_of, field="as_of")
    snapshot = repository.get_visible_data(scope=scope, as_of=boundary)
    values = aggregate(snapshot.records)

    metrics: list[dict[str, object]] = []
    all_renderable = values is not None
    # 聚合失败也要为三个指标各落一条「证据不足」，不能因空列表误判为全通过。
    pairs = (
        to_pairs(values)
        if values is not None
        else tuple(make_pair(metric_type, None, None) for metric_type in METRIC_TYPES)
    )
    for metric_type, pair in zip(METRIC_TYPES, pairs, strict=True):
        triple = (
            _build_triple(
                metric_type=metric_type,
                values=values,
                snapshot=snapshot,
            )
            if values is not None
            else None
        )
        if not all_renderable or triple is None or pair.verdict != "通过":
            reason = (
                pair.reason
                if pair.verdict != "通过"
                else "Before/After 缺一或三口径不齐全：不渲染该指标，不造差值"
            )
            metrics.append(_insufficient_metric(metric_type, reason))
        else:
            metrics.append(_metric_dict(pair, triple=triple))

    code = "OK" if all(item["verdict"] == "通过" for item in metrics) else VALUE_PAIR_INCOMPLETE
    data = {
        "as_of": boundary.astimezone(timezone.utc).isoformat(),
        "scope": scope,
        "simulation_flag": True,
        "evidence_grade": "人工假设",
        "verdict": "通过" if code == "OK" else "证据不足",
        "metrics": metrics,
        "sku_count": len({record.sku_id for record in snapshot.records}),
        "observed_days": snapshot.observed_days,
        "disclaimer": _DISCLAIMER,
    }
    return _wrap(code, data, "")


__all__ = [
    "DEFAULT_EXTENDED_CSV",
    "VALUE_PAIR_INCOMPLETE",
    "CsvDemoRepository",
    "ValueDataRepository",
    "ValueProofError",
    "VisibleData",
    "get_value_metrics",
]
