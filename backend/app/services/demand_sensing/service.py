"""F-T03 需求感知编排层（施工图纸-终版.md §16.2.4 / §16.4.2 / §16.5）。

边界（与 F-T01 replenishment 同风格）：
- 修正只生成新 sense_run，不改写原 forecast_run、不重训模型、不触碰冻结协议；
  protocol_ref 只存引用，同批次冻结由 before_curve 逐字继承原预测数字保证。
- tenant_id 由网关注入；as_of 必填且 aware，缺失/naive 一律 LEAK_GUARD_VIOLATION。
- 只用 known_at <= as_of 的早期销售观测；未来才可知的观测过滤并在响应里计数。
- 无新观测 / 修正符号翻转 → state=证据不足，after_curve=null，明说原因，不出单值。
- status / comparison 只读台账，不写库；真实落库后替换 repository/ledger，接口不变。
"""

from __future__ import annotations

import csv
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Protocol

from backend.app.core.contracts.requests import LEAK_GUARD_VIOLATION
from backend.app.core.temporal.knowledge_time import require_aware
from backend.app.services.demand_sensing.calculator import (
    Adjustment,
    CurvePoint,
    DemandSignal,
    SensingComputation,
    adjust_forecast,
)

# §16.5 权威错误码（不自造等价码）。
DSENSE_ASOF_MISSING = "DSENSE_ASOF_MISSING"
DSENSE_FORECAST_RUN_NOT_FOUND = "DSENSE_FORECAST_RUN_NOT_FOUND"
DSENSE_NO_DISTRIBUTION = "DSENSE_NO_DISTRIBUTION"
# §6.7.4 三态结论中的「证据不足」业务终态码。
EVIDENCE_INSUFFICIENT = "EVIDENCE_INSUFFICIENT"

_PROJECT_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_EXTENDED_CSV = _PROJECT_ROOT / "poC数据" / "PoC演示数据-业务闭环扩展版.csv"
_DEFAULT_LOCATION = "LOC-274"
_GRADE_DEFAULT = "品类默认"  # 演示数据非实证也非人工假设；simulation_flag 独立承载水印


class SenseError(Exception):
    """携带权威错误码的需求感知域拒绝异常。"""

    def __init__(self, code: str, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def http_status_for(code: str) -> int:
    """错误码 → HTTP 状态码（§16.5）。"""
    if code == DSENSE_FORECAST_RUN_NOT_FOUND:
        return 404
    if code == LEAK_GUARD_VIOLATION:
        return 422
    return 422


@dataclass(frozen=True)
class SenseRecord:
    """需求感知运行行：字段与 demand_sensing_run 表一一对应。"""

    sense_run_id: str
    tenant_id: str
    forecast_run_ref: str
    origin_date: date
    signal_source: str
    before_curve: tuple[CurvePoint, ...]
    after_curve: tuple[CurvePoint, ...] | None
    impact_direction: str
    distribution_ref: str | None
    protocol_ref: str
    evidence_grade: str
    simulation_flag: bool
    state: str
    as_of: datetime
    known_at: datetime
    occurred_at: datetime
    adjustment_magnitude: float | None
    used_observation_count: int
    filtered_future_count: int
    verdict: str
    reason: str
    adjustments: tuple[Adjustment, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "sense_run_id": self.sense_run_id,
            "tenant_id": self.tenant_id,
            "forecast_run_ref": self.forecast_run_ref,
            "origin_date": self.origin_date.isoformat(),
            "signal_source": self.signal_source,
            "before_curve": [
                {"horizon": point.horizon, "point": point.point}
                for point in self.before_curve
            ],
            "after_curve": (
                [
                    {"horizon": point.horizon, "point": point.point}
                    for point in self.after_curve
                ]
                if self.after_curve is not None
                else None
            ),
            "adjustments": [
                {
                    "horizon": item.horizon,
                    "before": item.before,
                    "after": item.after,
                    "delta": item.delta,
                }
                for item in self.adjustments
            ],
            "adjustment_magnitude": self.adjustment_magnitude,
            "used_observation_count": self.used_observation_count,
            "filtered_future_count": self.filtered_future_count,
            "impact_direction": self.impact_direction,
            "distribution_ref": self.distribution_ref,
            "protocol_ref": self.protocol_ref,
            "evidence_grade": self.evidence_grade,
            "simulation_flag": self.simulation_flag,
            "state": self.state,
            "verdict": self.verdict,
            "reason": self.reason,
            "as_of": self.as_of.isoformat(),
            "known_at": self.known_at.isoformat(),
            "occurred_at": self.occurred_at.isoformat(),
            "last_updated_at": self.occurred_at.isoformat(),
        }


class DemandSignalRepository(Protocol):
    """早期销售观测只读契约；真实数据接入后替换实现，接口不变（F-T09）。"""

    def get_early_signals(
        self,
        sku_id: str,
        *,
        location_id: str,
        origin_date: date,
        as_of: datetime,
    ) -> tuple[DemandSignal, ...]: ...


class CsvDemoRepository:
    """演示数据仓库：只读扩展版 CSV 的销量，按双时间过滤，绝不编造缺失观测。"""

    def __init__(self, csv_path: Path | None = None) -> None:
        self._csv_path = csv_path or DEFAULT_EXTENDED_CSV
        self._cache: tuple[tuple[str, str, date, float, date], ...] | None = None

    def _load(self) -> tuple[tuple[str, str, date, float, date], ...]:
        if self._cache is not None:
            return self._cache
        rows: list[tuple[str, str, date, float, date]] = []
        if self._csv_path.is_file():
            with self._csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
                for row in csv.DictReader(handle):
                    store = str(row.get("store_id") or "")
                    if not store:
                        continue
                    try:
                        occurred = date.fromisoformat(str(row.get("occurred_at") or "")[:10])
                        known = date.fromisoformat(str(row.get("known_at") or "")[:10])
                        value = float(str(row.get("sale_amount") or "0"))
                        location = f"LOC-{int(float(store))}"
                    except ValueError:
                        continue
                    rows.append(
                        (str(row.get("product_id") or ""), location, occurred, value, known)
                    )
        self._cache = tuple(rows)
        return self._cache

    def get_early_signals(
        self,
        sku_id: str,
        *,
        location_id: str,
        origin_date: date,
        as_of: datetime,
    ) -> tuple[DemandSignal, ...]:
        """按 (sku, location) 取早期销售日聚合；known_at 晚于修正时点的不返回。"""
        boundary = as_of.astimezone(timezone.utc).date()
        daily: dict[date, float] = {}
        known_by_day: dict[date, date] = {}
        for row_sku, row_location, occurred, value, known in self._load():
            if row_sku != sku_id or row_location != location_id:
                continue
            if occurred <= origin_date or occurred > boundary or known > boundary:
                continue
            daily[occurred] = daily.get(occurred, 0.0) + value
            known_by_day[occurred] = max(known_by_day.get(occurred, known), known)
        return tuple(
            DemandSignal(
                occurred_at=datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc),
                value=value,
                known_at=datetime.combine(
                    known_by_day[day], datetime.min.time(), tzinfo=timezone.utc
                ),
            )
            for day, value in sorted(daily.items())
        )


class SenseLedger:
    """进程内 append-only 感知台账；按 (tenant, 基批次, 起点日) 幂等。"""

    def __init__(self) -> None:
        self._records: tuple[SenseRecord, ...] = ()

    def append(self, record: SenseRecord) -> None:
        self._records = (*self._records, record)

    def find(
        self, tenant_id: str, forecast_run_ref: str, origin_date: date
    ) -> SenseRecord | None:
        for record in reversed(self._records):
            if (
                record.tenant_id == tenant_id
                and record.forecast_run_ref == forecast_run_ref
                and record.origin_date == origin_date
            ):
                return record
        return None

    def get(self, sense_run_id: str) -> SenseRecord | None:
        for record in self._records:
            if record.sense_run_id == sense_run_id:
                return record
        return None

    def latest(self, forecast_run_ref: str | None = None) -> SenseRecord | None:
        candidates = [
            record
            for record in self._records
            if forecast_run_ref is None or record.forecast_run_ref == forecast_run_ref
        ]
        return candidates[-1] if candidates else None


SENSE_LEDGER = SenseLedger()


def _wrap(code: str, data: object, message: str) -> dict[str, object]:
    return {"code": code, "data": data, "message": message}


def _insufficient(
    *,
    record_basis: dict[str, object],
    before_curve: tuple[CurvePoint, ...],
    computation: SensingComputation,
    reason: str,
) -> dict[str, object]:
    """证据不足：after 整条不出，只留原因与可见性计数，不造数值。"""
    return _wrap(
        EVIDENCE_INSUFFICIENT,
        {
            **record_basis,
            "before_curve": [
                {"horizon": point.horizon, "point": point.point} for point in before_curve
            ],
            "after_curve": None,
            "adjustments": [],
            "adjustment_magnitude": None,
            "used_observation_count": computation.used_observation_count,
            "filtered_future_count": computation.filtered_future_count,
            "verdict": "证据不足",
            "state": "证据不足",
            "reason": reason,
        },
        reason,
    )


def run_sensing(
    repository: DemandSignalRepository,
    *,
    tenant_id: str,
    forecast_run_ref: str,
    origin_date: date,
    as_of: datetime,
    sku_id: str,
    signal_source: str,
    before_curve: tuple[CurvePoint, ...],
    provided_signals: tuple[DemandSignal, ...] = (),
    protocol_ref: str = "",
    location_id: str = _DEFAULT_LOCATION,
    ledger: SenseLedger | None = None,
) -> dict[str, object]:
    """按 origin_date 幂等修正；无新观测或符号翻转时诚实返回证据不足。"""
    boundary = require_aware(as_of, field="as_of")
    if not before_curve:
        raise SenseError(
            DSENSE_FORECAST_RUN_NOT_FOUND, "未找到有效基批次预测曲线，无法做修正"
        )
    active = ledger or SENSE_LEDGER
    existing = active.find(tenant_id, forecast_run_ref, origin_date)
    if existing is not None:
        return _wrap("OK", existing.as_dict(), "同批次同日重复触发，幂等返回既有运行")

    signals = provided_signals or repository.get_early_signals(
        sku_id, location_id=location_id, origin_date=origin_date, as_of=boundary
    )
    computation = adjust_forecast(
        before_curve,
        origin_date=origin_date,
        signals=signals,
        as_of=boundary,
    )
    record_basis: dict[str, object] = {
        "forecast_run_ref": forecast_run_ref,
        "origin_date": origin_date.isoformat(),
        "signal_source": signal_source,
        "as_of": boundary.astimezone(timezone.utc).isoformat(),
        "tenant_id": tenant_id,
    }
    if not computation.has_new_observations:
        reason = (
            f"今日无新观测：{signal_source} 在 {origin_date.isoformat()} 之后到 "
            f"{boundary.astimezone(timezone.utc).date().isoformat()} 之间没有"
            f"已知（known_at <= as_of）的销售数据；"
            f"过滤未来观测 {computation.filtered_future_count} 条，不生成修正后曲线。"
        )
        return _insufficient(
            record_basis=record_basis,
            before_curve=before_curve,
            computation=computation,
            reason=reason,
        )
    if computation.sign_flip or computation.after_curve() is None:
        return _insufficient(
            record_basis=record_basis,
            before_curve=before_curve,
            computation=computation,
            reason=(
                "三口径符号翻转：修正会使预测方向反转，"
                "按施工图纸 §16.2.4 判证据不足，不给修正后单值。"
            ),
        )

    known_at = boundary.astimezone(timezone.utc)
    record = SenseRecord(
        sense_run_id=str(uuid.uuid4()),
        tenant_id=tenant_id,
        forecast_run_ref=forecast_run_ref,
        origin_date=origin_date,
        signal_source=signal_source,
        before_curve=before_curve,
        after_curve=computation.after_curve(),
        # 无实证分布 → 按 §16.2.4 CHECK 只能标「不可判定」，不臆造方向结论。
        impact_direction="不可判定",
        distribution_ref=None,
        protocol_ref=protocol_ref or f"frozen:{forecast_run_ref}:{origin_date.isoformat()}",
        evidence_grade=_GRADE_DEFAULT,
        simulation_flag=True,
        state="已发布",
        as_of=known_at,
        known_at=known_at,
        occurred_at=known_at,
        adjustment_magnitude=computation.adjustment_magnitude,
        used_observation_count=computation.used_observation_count,
        filtered_future_count=computation.filtered_future_count,
        verdict="通过",
        reason="",
        adjustments=computation.adjustments,
    )
    active.append(record)
    return _wrap(
        "OK",
        {**record.as_dict(), "verdict": "通过", "message": ""},
        "",
    )


def get_status(
    *,
    forecast_run_ref: str | None = None,
    ledger: SenseLedger | None = None,
) -> dict[str, object]:
    """查询「每日更新」状态：最近一次修正时间、依据观测数、证据不足原因。"""
    active = ledger or SENSE_LEDGER
    latest = active.latest(forecast_run_ref)
    if latest is None:
        return _wrap(
            "OK",
            {
                "has_run": False,
                "state": "待运行",
                "last_updated_at": None,
                "origin_date": None,
                "used_observation_count": 0,
                "reason": "尚未运行过需求感知修正",
            },
            "",
        )
    return _wrap(
        "OK",
        {
            "has_run": True,
            "sense_run_id": latest.sense_run_id,
            "forecast_run_ref": latest.forecast_run_ref,
            "state": latest.state,
            "verdict": latest.verdict,
            "last_updated_at": latest.occurred_at.isoformat(),
            "origin_date": latest.origin_date.isoformat(),
            "used_observation_count": latest.used_observation_count,
            "reason": latest.reason,
        },
        "",
    )


def get_comparison(
    *, sense_run_id: str, ledger: SenseLedger | None = None
) -> dict[str, object]:
    """按 sense_run_id 取修正前后对比曲线；证据不足时 after 为 null。"""
    active = ledger or SENSE_LEDGER
    record = active.get(sense_run_id)
    if record is None:
        raise SenseError(DSENSE_FORECAST_RUN_NOT_FOUND, f"感知运行不存在：{sense_run_id}")
    return _wrap("OK", record.as_dict(), "")


__all__ = [
    "DSENSE_ASOF_MISSING",
    "DSENSE_FORECAST_RUN_NOT_FOUND",
    "DSENSE_NO_DISTRIBUTION",
    "EVIDENCE_INSUFFICIENT",
    "CsvDemoRepository",
    "DemandSignalRepository",
    "SenseError",
    "SenseLedger",
    "SenseRecord",
    "SENSE_LEDGER",
    "get_comparison",
    "get_status",
    "http_status_for",
    "run_sensing",
]
