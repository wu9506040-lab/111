"""老板总览 T1：全公司 SKU 批量预测汇总（增量方案 §三 / §五 T1）。

口径纪律：
- 总量点 = Σ各 SKU 的 P50；A 档取 p50、B 档取参考值 point（另标 reference_count）、
  C 档无有效点不贡献数字但进风险清单。档位只读编排器已写入的标记，聚合层不判档。
- 区间不采用 ΣP10 / ΣP90：按各 SKU 同 horizon 的回测波动做方和根合成，
  文案明确标注「非各商品区间直接相加」。
- 单位固定为件，响应体无任何金额字段；单 SKU 缺证据只记风险，不中断整批。
- 进程内 FIFO 缓存，键含 tenant / as_of 日 / SKU 清单版本 / horizons / 数据快照标识。
"""

from __future__ import annotations

import csv
import hashlib
import math
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

from backend.app.plugins.models.base import EVIDENCE_HYPOTHESIS, Series
from backend.app.plugins.models.naive_plugin import NaivePlugin
from backend.app.services.forecast_orchestrator import (
    ForecastOrchestrator,
    ForecastRequest,
    ForecastResult,
)
from backend.app.services.replenishment.service import (
    DEFAULT_EXTENDED_CSV,
    CsvDemoRepository,
)
from backend.app.services.scenario.whatif.service import SeriesRepository

DEFAULT_HORIZONS: tuple[int, ...] = (1, 2, 4, 8)
DEFAULT_LOCATION = "LOC-274"
CACHE_LIMIT = 32
UNIT = "件"
CALIBER_TEXT = "以销售记录为代理的需求量，单位：件"
BAND_NOTE = "区间由各商品的历史波动合成，非各商品区间直接相加"
NO_BASIS = "无可比基准"
GRADE_A = "A"
GRADE_B = "B"
GRADE_C = "C"
STOCKOUT_RATIO = 1.2
OVERSTOCK_RATIO = 1.2
# 每批一条序列：编排器的滚动原点取自批次内并集，混批会让短历史 SKU 在
# 全局末位原点上 fit 失败（无可见观测）。单 SKU 分批 + 受控并发规避该问题。
DEFAULT_BATCH_SIZE = 1
DEFAULT_WORKERS = 4


class SkuCatalog(Protocol):
    """SKU 清单与序列来源；真实数据接入后替换实现，接口不变。"""

    def sku_ids(self, as_of: datetime) -> tuple[str, ...]: ...

    def get_series(self, sku_id: str, as_of: datetime) -> Series | None: ...


class ForecastRunner(Protocol):
    def run(self, request: ForecastRequest) -> ForecastResult: ...


class InventoryProvider(Protocol):
    def on_hand(self, sku_id: str, as_of: datetime) -> float | None: ...


@dataclass(frozen=True)
class SkuContribution:
    """单个 SKU 对全公司汇总的贡献；point 为 None 表示不贡献数字。"""

    sku_id: str
    grade: str
    points: dict[int, float | None]
    amplitudes: dict[int, float | None]
    on_hand: float | None


class CsvSeriesCatalog:
    """从扩展版 CSV 枚举 SKU，沿用 SeriesRepository 的按日聚合与 known_at 截断。"""

    def __init__(self, csv_path: Path = DEFAULT_EXTENDED_CSV, max_days: int = 420) -> None:
        self._csv_path = csv_path
        self._repository = SeriesRepository(max_days=max_days)

    def sku_ids(self, as_of: datetime) -> tuple[str, ...]:
        del as_of
        ids: set[str] = set()
        if not self._csv_path.is_file():
            return ()
        with self._csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                sku = str(row.get("product_id") or "").strip()
                if sku:
                    ids.add(sku)
        return tuple(sorted(ids))

    def get_series(self, sku_id: str, as_of: datetime) -> Series | None:
        return self._repository.get_series(sku_id, as_of)


class CsvInventoryProvider:
    """库存水位直接复用备货建议模块的 CSV 仓储，不新造字段。"""

    def __init__(self, csv_path: Path = DEFAULT_EXTENDED_CSV) -> None:
        self._repository = CsvDemoRepository(csv_path)

    def on_hand(self, sku_id: str, as_of: datetime) -> float | None:
        snapshot = self._repository.get_inventory(sku_id, DEFAULT_LOCATION, as_of)
        return snapshot.on_hand_qty if snapshot is not None else None


class OverviewCache:
    """进程内 FIFO 缓存：命中不重复编排，超容量淘汰最早条目。"""

    def __init__(self, limit: int = CACHE_LIMIT) -> None:
        self._limit = limit
        self._entries: dict[tuple[object, ...], dict[str, object]] = {}

    def get(self, key: tuple[object, ...]) -> dict[str, object] | None:
        return self._entries.get(key)

    def put(self, key: tuple[object, ...], value: dict[str, object]) -> None:
        if key in self._entries:
            del self._entries[key]
        elif len(self._entries) >= self._limit:
            self._entries.pop(next(iter(self._entries)))
        self._entries[key] = value

    def __len__(self) -> int:
        return len(self._entries)


def _snapshot_id(csv_path: Path) -> str:
    """数据快照标识：扩展版 CSV 的大小与修改时间，更新数据自然换键。"""
    if not csv_path.is_file():
        return "missing"
    stat = csv_path.stat()
    payload = f"{csv_path}|{stat.st_size}|{stat.st_mtime_ns}"
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


def _merge_results(
    parts: Sequence[ForecastResult], as_of: datetime, horizons: tuple[int, ...]
) -> ForecastResult:
    """把受控并发分批的编排结果按行合并；档位、点、区间仍是各批真实产物。"""
    first = parts[0]
    wapes: dict[str, float] = {}
    origins: list[str] = []
    for part in parts:
        backtests = part.backtests
        raw_wapes = backtests.get("wape_by_plugin")
        if isinstance(raw_wapes, dict):
            for name, value in raw_wapes.items():
                if isinstance(value, (int, float)):
                    wapes[str(name)] = float(value)
        raw_origins = backtests.get("origins")
        if isinstance(raw_origins, list):
            origins.extend(str(origin) for origin in raw_origins)
    return ForecastResult(
        run_id=first.run_id,
        as_of=as_of,
        horizons=horizons,
        profiles=tuple(row for part in parts for row in part.profiles),
        clusters=tuple(row for part in parts for row in part.clusters),
        routes=tuple(row for part in parts for row in part.routes),
        points=tuple(row for part in parts for row in part.points),
        intervals=tuple(row for part in parts for row in part.intervals),
        reconciliation=first.reconciliation,
        backtests={
            "origins": origins,
            "execution_semantics": "retrain",
            "wape_by_plugin": wapes,
            "origin_count": len(origins),
        },
        shap_inputs=tuple(row for part in parts for row in part.shap_inputs),
        degradation_events=tuple(row for part in parts for row in part.degradation_events),
        verdict=first.verdict,
        model_version=first.model_version,
        snapshot_id=first.snapshot_id,
        frozen_at=first.frozen_at,
        evidence_grade=first.evidence_grade,
        future_exogenous=first.future_exogenous,
        visible_observations=tuple(row for part in parts for row in part.visible_observations),
        references=tuple(row for part in parts for row in part.references),
        min_history_rejected=any(part.min_history_rejected for part in parts),
        reject_reason=next((part.reject_reason for part in parts if part.reject_reason), ""),
    )


def default_runner() -> ForecastOrchestrator:
    """演示规模下的编排器候选集：只启用 naive，使全量 101 SKU 可在单次请求内完成。

    naive 仍是编排器真实插件（fit / predict / 回测 / 区间校准全部走原路径），
    A/B/C 三档判定与区间 fail-closed 完全由现有编排器决定，聚合层不介入。
    """
    return ForecastOrchestrator(plugins={"naive": NaivePlugin()})


class BoardOverviewService:
    """全公司汇总服务：编排一次、逐点汇总、合成区间、判定风险、缓存结果。"""

    def __init__(
        self,
        *,
        catalog: SkuCatalog | None = None,
        runner: ForecastRunner | None = None,
        inventory: InventoryProvider | None = None,
        cache: OverviewCache | None = None,
        horizons: tuple[int, ...] = DEFAULT_HORIZONS,
        csv_path: Path = DEFAULT_EXTENDED_CSV,
        batch_size: int = DEFAULT_BATCH_SIZE,
        workers: int = DEFAULT_WORKERS,
    ) -> None:
        self._catalog = catalog if catalog is not None else CsvSeriesCatalog(csv_path)
        self._runner = runner if runner is not None else default_runner()
        self._inventory = (
            inventory if inventory is not None else CsvInventoryProvider(csv_path)
        )
        self._cache = cache if cache is not None else OverviewCache()
        self._horizons = horizons
        self._snapshot_id = _snapshot_id(csv_path)
        self._batch_size = max(1, batch_size)
        self._workers = max(1, workers)

    def build_overview(
        self, *, tenant_id: str, as_of: datetime
    ) -> dict[str, object] | None:
        """构建全公司总览；无 SKU 或无有效预测点时返回 None（空态）。"""
        skus = self._catalog.sku_ids(as_of)
        if not skus:
            return None
        key = self._cache_key(tenant_id, as_of, skus)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        series = tuple(
            item
            for sku in skus
            if (item := self._catalog.get_series(sku, as_of)) is not None
        )
        if not series:
            return None
        result = self._run_batched(series, as_of)
        data = self._assemble(result, skus, as_of)
        if data is None:
            return None
        self._cache.put(key, data)
        return data

    def _run_batched(
        self, series: tuple[Series, ...], as_of: datetime
    ) -> ForecastResult:
        """序列数量大时受控并发分批，避免单次请求过长（方案 §3.2 第 3 步）。"""
        if len(series) <= self._batch_size:
            return self._runner.run(
                ForecastRequest(as_of=as_of, horizons=self._horizons, series=series)
            )

        def run_batch(batch: tuple[Series, ...]) -> ForecastResult:
            return self._runner.run(
                ForecastRequest(as_of=as_of, horizons=self._horizons, series=batch)
            )

        batches = tuple(
            series[index : index + self._batch_size]
            for index in range(0, len(series), self._batch_size)
        )
        with ThreadPoolExecutor(max_workers=self._workers) as pool:
            parts = tuple(pool.map(run_batch, batches))
        return _merge_results(parts, as_of, self._horizons)

    def _cache_key(
        self, tenant_id: str, as_of: datetime, skus: Sequence[str]
    ) -> tuple[object, ...]:
        day = as_of.astimezone(timezone.utc).date().isoformat()
        digest = hashlib.sha1(",".join(skus).encode("utf-8")).hexdigest()[:12]
        sku_version = f"{len(skus)}-{digest}"
        return (tenant_id, day, sku_version, self._horizons, self._snapshot_id)

    @staticmethod
    def _grade_of(rows: Mapping[int, Mapping[str, object]]) -> str:
        """只读编排器写入的档位标记：B 档参考值 / A 档统计 p50 / C 档无点。"""
        if not rows:
            return GRADE_C
        values = list(rows.values())
        if any(row.get("evidence_grade") == EVIDENCE_HYPOTHESIS for row in values):
            return GRADE_B
        if any(isinstance(row.get("p50"), (int, float)) for row in values):
            return GRADE_A
        return GRADE_C

    @staticmethod
    def _amplitude_of(
        interval: Mapping[str, object] | None,
        reference: Mapping[str, object] | None,
    ) -> float | None:
        """取同 horizon 回测区间半宽作波动量；证据不足（区间为空）时返回 None。"""
        if interval is not None:
            low, high = interval.get("p10"), interval.get("p90")
            if (
                isinstance(low, (int, float))
                and isinstance(high, (int, float))
                and high >= low
            ):
                return float(high - low) / 2.0
        if reference is not None:
            band = reference.get("reference_range")
            if isinstance(band, (list, tuple)) and len(band) == 2:
                low, high = band[0], band[1]
                if (
                    isinstance(low, (int, float))
                    and isinstance(high, (int, float))
                    and high >= low
                ):
                    return float(high - low) / 2.0
        return None

    @staticmethod
    def _number(value: object) -> float | None:
        return float(value) if isinstance(value, (int, float)) else None

    @classmethod
    def _risk(
        cls, sku_id: str, reason: str, severity: str, as_of: datetime
    ) -> dict[str, object]:
        day = as_of.astimezone(timezone.utc).date().isoformat()
        return {
            "sku_id": sku_id,
            "reason": reason,
            "severity": severity,
            "link": f"/forecast?sku={sku_id}&as_of={day}",
        }

    def _assemble(
        self, result: ForecastResult, skus: Sequence[str], as_of: datetime
    ) -> dict[str, object] | None:
        points: dict[str, dict[int, Mapping[str, object]]] = {}
        for row in result.points:
            sku = str(row.get("series_id") or "")
            horizon = row.get("horizon")
            if sku and isinstance(horizon, int):
                points.setdefault(sku, {})[horizon] = row
        intervals: dict[tuple[str, int], Mapping[str, object]] = {}
        for row in result.intervals:
            sku = str(row.get("series_id") or "")
            horizon = row.get("horizon")
            if sku and isinstance(horizon, int):
                intervals[(sku, horizon)] = row
        references: dict[tuple[str, int], Mapping[str, object]] = {}
        for row in result.references:
            sku = str(row.get("series_id") or "")
            horizon = row.get("horizon")
            if sku and isinstance(horizon, int):
                references[(sku, horizon)] = row

        by_day: dict[str, float] = {}
        for row in result.visible_observations:
            day = str(row.get("occurred_at") or "")[:10]
            value = self._number(row.get("value"))
            if day and value is not None:
                by_day[day] = by_day.get(day, 0.0) + value

        contributions: list[SkuContribution] = []
        grade_counts = {GRADE_A: 0, GRADE_B: 0, GRADE_C: 0}
        for sku in skus:
            rows = points.get(sku, {})
            grade = self._grade_of(rows)
            grade_counts[grade] += 1
            values: dict[int, float | None] = {}
            amplitudes: dict[int, float | None] = {}
            for horizon in self._horizons:
                point_row = rows.get(horizon)
                if point_row is None or grade == GRADE_C:
                    values[horizon] = None
                    amplitudes[horizon] = None
                    continue
                field = "point" if grade == GRADE_B else "p50"
                values[horizon] = self._number(point_row.get(field))
                amplitudes[horizon] = self._amplitude_of(
                    intervals.get((sku, horizon)), references.get((sku, horizon))
                )
            contributions.append(
                SkuContribution(
                    sku_id=sku,
                    grade=grade,
                    points=values,
                    amplitudes=amplitudes,
                    on_hand=self._inventory.on_hand(sku, as_of),
                )
            )

        totals: dict[int, float] = {}
        bands: dict[int, list[float]] = {}
        for horizon in self._horizons:
            paired = [
                (item.points[horizon], item.amplitudes[horizon])
                for item in contributions
                if item.points[horizon] is not None
            ]
            if not paired:
                continue
            point_values = [value for value, _ in paired if value is not None]
            total = sum(point_values)
            # 各 SKU 误差非完全正相关：方和根合成，不做 ΣP10/ΣP90 直接相加。
            amps = [amp for _, amp in paired if amp is not None]
            half = math.sqrt(sum(amp * amp for amp in amps)) if amps else 0.0
            totals[horizon] = total
            bands[horizon] = [total - half, total + half]
        if not totals:
            return None
        primary = self._horizons[0]

        risks: list[dict[str, object]] = []
        for item in contributions:
            if item.grade == GRADE_C:
                risks.append(
                    self._risk(
                        item.sku_id,
                        "证据不足待升级：历史不足，暂不出数，请到部门页补历史后重试",
                        "高",
                        as_of,
                    )
                )
                continue
            if item.grade == GRADE_B:
                risks.append(
                    self._risk(
                        item.sku_id,
                        "证据不足待升级：当前是参考值、不是统计区间，攒够样本后自动升级",
                        "中",
                        as_of,
                    )
                )
            demand = item.points.get(primary)
            on_hand = item.on_hand
            if demand is None or on_hand is None:
                continue
            if demand > on_hand * STOCKOUT_RATIO:
                risks.append(
                    self._risk(
                        item.sku_id,
                        f"断货风险：预计需求 {demand:.2f} 高于现有库存 {on_hand:.2f}",
                        "高",
                        as_of,
                    )
                )
            elif on_hand > demand * OVERSTOCK_RATIO:
                risks.append(
                    self._risk(
                        item.sku_id,
                        f"积压风险：现有库存 {on_hand:.2f} 明显高于预计需求 {demand:.2f}",
                        "中",
                        as_of,
                    )
                )

        covered = sum(
            1 for item in contributions if any(v is not None for v in item.points.values())
        )
        reference_count = sum(
            1
            for item in contributions
            if item.grade == GRADE_B and any(v is not None for v in item.points.values())
        )
        forecast_rows = [
            {
                "horizon": horizon,
                "mid": totals[horizon],
                "low": bands[horizon][0],
                "high": bands[horizon][1],
            }
            for horizon in self._horizons
            if horizon in totals
        ]
        return {
            "total": {
                "value": totals[primary],
                "unit": UNIT,
                "band": bands[primary],
                "as_of_label": as_of.astimezone(timezone.utc).date().isoformat(),
                "caliber_text": CALIBER_TEXT,
                "band_note": BAND_NOTE,
            },
            "sparkline": [
                {"horizon": horizon, "value": totals[horizon]}
                for horizon in self._horizons
                if horizon in totals
            ],
            "trend": {
                "history": [
                    {"at": day, "value": by_day[day]} for day in sorted(by_day)
                ],
                "forecast": forecast_rows,
            },
            "risks": risks,
            "deviation": {
                "vs_last": {
                    "direction": NO_BASIS,
                    "magnitude": None,
                    "reason": "暂无可比的上一期全公司预测基准",
                },
                "vs_plan": {
                    "direction": NO_BASIS,
                    "magnitude": None,
                    "reason": "暂无可比的计划基准",
                },
            },
            "meta": {
                "sku_count": len(skus),
                "coverage": covered / len(skus),
                "grade_counts": grade_counts,
                "reference_count": reference_count,
            },
            "evidence_grade": "模拟",
            "sku_details": [
                {
                    "sku_id": item.sku_id,
                    "grade": item.grade,
                    "horizons": [
                        {"horizon": horizon, "value": item.points[horizon]}
                        for horizon in self._horizons
                    ],
                }
                for item in contributions
            ],
        }


__all__ = [
    "BAND_NOTE",
    "CALIBER_TEXT",
    "CACHE_LIMIT",
    "DEFAULT_HORIZONS",
    "GRADE_A",
    "GRADE_B",
    "GRADE_C",
    "OverviewCache",
    "BoardOverviewService",
    "default_runner",
]
