"""F-T01 备货建议编排层（施工图纸-终版.md §16.2–§16.5 / 技术架构方案.md §15.3）。

边界：
- 只算建议、只写建议台账；不调用 promote()、不写排产 / 下单 / 定价表，无 auto_execute。
- tenant_id 由网关注入，请求体不接受；as_of 必填无默认、必须 aware。
- 证据等级恒三档；模拟水印独立承载；字段缺失返回「证据不足」，不编建议数字。
- 建议与确认分属两次追加：确认生成新行（state=已确认 + confirmation_ref），旧行不可覆盖。
"""

from __future__ import annotations

import csv
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from statistics import fmean, stdev
from typing import Protocol

from backend.app.core.contracts.requests import LEAK_GUARD_VIOLATION
from backend.app.services.replenishment.calculator import AdviceComputation, compute_advice

# §16.5 权威错误码（不自造等价码）。
REPL_POLICY_MISSING = "REPL_POLICY_MISSING"
REPL_SERVICE_LEVEL_INVALID = "REPL_SERVICE_LEVEL_INVALID"
REPL_ADVICE_NOT_CONFIRMED = "REPL_ADVICE_NOT_CONFIRMED"
REPL_AUTO_WRITE_REJECTED = "REPL_AUTO_WRITE_REJECTED"
CONFIRMATION_MISSING = "CONFIRMATION_MISSING"
NOT_FOUND = "NOT_FOUND"
# §6.7.4 三态结论中的「证据不足」业务终态码：只表示按合规形态返回，不评价统计正确性。
EVIDENCE_INSUFFICIENT = "EVIDENCE_INSUFFICIENT"

_PROJECT_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_EXTENDED_CSV = _PROJECT_ROOT / "poC数据" / "PoC演示数据-业务闭环扩展版.csv"
_DEFAULT_LOCATION = "LOC-274"
_FORECAST_WINDOW_DAYS = 28
_MIN_HISTORY_DAYS = 7
_AUTO_WRITE_FIELDS = frozenset(
    {"auto_execute", "auto_write", "auto_write_back", "write_to_production",
     "create_order", "create_production", "update_price"}
)


class ReplenishmentError(Exception):
    """携带权威错误码的建议域拒绝异常。"""

    def __init__(self, code: str, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def http_status_for(code: str) -> int:
    """错误码 → HTTP 状态码（§16.5）。"""
    if code in (REPL_ADVICE_NOT_CONFIRMED, REPL_AUTO_WRITE_REJECTED):
        return 409
    if code == NOT_FOUND:
        return 404
    return 422


@dataclass(frozen=True)
class Policy:
    """补货策略：对应 replenishment_policy 一行。"""

    policy_id: uuid.UUID
    sku_id: str
    location_id: str
    lead_time_days: int
    service_level_target: float
    policy_version: int
    evidence_grade: str
    simulation_flag: bool
    known_at: datetime


@dataclass(frozen=True)
class InventorySnapshot:
    """库存水位：对应 inventory_snapshot 一行。"""

    sku_id: str
    location_id: str
    on_hand_qty: float
    unit: str
    stockout_days: int
    backlog_qty: float
    evidence_grade: str
    simulation_flag: bool
    known_at: datetime


@dataclass(frozen=True)
class ForecastWindow:
    """提前期窗口预测：run_ref 指向预测批次，只含点需求与日需求标准差。"""

    run_ref: uuid.UUID
    sku_id: str
    location_id: str
    demand_lead_window: float
    demand_std_daily: float
    actual_basis: str
    observed_days: int
    known_at: datetime


@dataclass(frozen=True)
class AdviceRecord:
    """备货建议行：字段与 replenishment_advice 表一一对应。"""

    advice_id: str
    tenant_id: str
    run_ref: str
    policy_ref: str
    sku_id: str
    location_id: str
    suggested_qty_low: float
    suggested_qty_high: float
    service_level: float
    actual_basis: str
    evidence_grade: str
    simulation_flag: bool
    state: str
    confirmation_ref: str | None
    as_of: datetime
    known_at: datetime
    occurred_at: datetime
    supersedes: str | None = None

    def as_dict(self) -> dict[str, object]:
        """转 JSON 安全字典（时间转 ISO 8601）。"""
        return {
            "advice_id": self.advice_id,
            "tenant_id": self.tenant_id,
            "run_ref": self.run_ref,
            "policy_ref": self.policy_ref,
            "sku_id": self.sku_id,
            "location_id": self.location_id,
            "suggested_qty_low": self.suggested_qty_low,
            "suggested_qty_high": self.suggested_qty_high,
            "service_level": self.service_level,
            "actual_basis": self.actual_basis,
            "evidence_grade": self.evidence_grade,
            "simulation_flag": self.simulation_flag,
            "state": self.state,
            "confirmation_ref": self.confirmation_ref,
            "as_of": self.as_of.isoformat(),
            "known_at": self.known_at.isoformat(),
            "occurred_at": self.occurred_at.isoformat(),
            "supersedes": self.supersedes,
        }


class AdviceRepository(Protocol):
    """建议所需三类输入的只读契约；真实数据接入后替换实现，接口不变（F-T09）。"""

    def get_policy(self, sku_id: str, location_id: str, as_of: datetime) -> Policy | None: ...

    def get_inventory(
        self, sku_id: str, location_id: str, as_of: datetime
    ) -> InventorySnapshot | None: ...

    def get_forecast(
        self,
        sku_id: str,
        location_id: str,
        as_of: datetime,
        lead_time_days: int,
    ) -> ForecastWindow | None: ...


class CsvDemoRepository:
    """演示数据仓库：只读 40 列扩展 CSV，按 as_of 过滤，绝不编造缺失字段。"""

    def __init__(self, csv_path: Path | None = None) -> None:
        self._csv_path = csv_path or DEFAULT_EXTENDED_CSV
        self._data: dict[tuple[str, str], list[dict[str, str | None]]] | None = None

    def _load(self) -> dict[tuple[str, str], list[dict[str, str | None]]]:
        if self._data is not None:
            return self._data
        grouped: dict[tuple[str, str], list[dict[str, str | None]]] = {}
        if self._csv_path.is_file():
            with self._csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
                reader = csv.DictReader(handle)
                required = {
                    "product_id", "store_id", "occurred_at", "known_at", "sale_amount",
                    "on_hand_qty", "lead_time_days", "service_level_target",
                    "stockout_days", "backlog_qty", "replenishment_grade",
                }
                if required.issubset(set(reader.fieldnames or ())):
                    for row in reader:
                        store = str(row.get("store_id") or "")
                        if not store:
                            continue
                        key = (str(row.get("product_id") or ""), f"LOC-{int(float(store))}")
                        grouped.setdefault(key, []).append(row)
        self._data = grouped
        return grouped

    @staticmethod
    def _visible(
        rows: list[dict[str, str | None]], as_of: datetime
    ) -> list[dict[str, str | None]]:
        """强制 occurred_at <= as_of 且 known_at <= as_of，不偷看未来。"""
        boundary = as_of.astimezone(timezone.utc)
        visible: list[dict[str, str | None]] = []
        for row in rows:
            try:
                occurred = datetime.fromisoformat(str(row.get("occurred_at") or ""))
                known = datetime.fromisoformat(str(row.get("known_at") or ""))
            except ValueError:
                continue
            if occurred.tzinfo is None:
                occurred = occurred.replace(tzinfo=timezone.utc)
            if known.tzinfo is None:
                known = known.replace(tzinfo=timezone.utc)
            if occurred <= boundary and known <= boundary:
                visible.append(row)
        return visible

    def _rows(
        self, sku_id: str, location_id: str, as_of: datetime
    ) -> list[dict[str, str | None]]:
        return self._visible(self._load().get((sku_id, location_id), []), as_of)

    @staticmethod
    def _watermarked(row: dict[str, str | None]) -> bool:
        return str(row.get("replenishment_grade") or "") == "模拟"

    def get_policy(self, sku_id: str, location_id: str, as_of: datetime) -> Policy | None:
        rows = self._rows(sku_id, location_id, as_of)
        if not rows or not self._watermarked(rows[-1]):
            return None
        row = rows[-1]
        try:
            lead = int(float(str(row.get("lead_time_days"))))
            service = float(str(row.get("service_level_target")))
            known = datetime.fromisoformat(str(row.get("known_at"))).replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            return None
        return Policy(
            policy_id=uuid.uuid5(uuid.NAMESPACE_URL, f"repl-policy|{sku_id}|{location_id}|1"),
            sku_id=sku_id,
            location_id=location_id,
            lead_time_days=lead,
            service_level_target=service,
            policy_version=1,
            evidence_grade="人工假设",  # §16.6：模拟策略目标按人工假设，不进净损益结论
            simulation_flag=True,
            known_at=known,
        )

    def get_inventory(
        self, sku_id: str, location_id: str, as_of: datetime
    ) -> InventorySnapshot | None:
        rows = self._rows(sku_id, location_id, as_of)
        if not rows or not self._watermarked(rows[-1]):
            return None
        row = rows[-1]
        try:
            on_hand = float(str(row.get("on_hand_qty")))
            stockout = int(float(str(row.get("stockout_days"))))
            backlog = float(str(row.get("backlog_qty")))
            known = datetime.fromisoformat(str(row.get("known_at"))).replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            return None
        return InventorySnapshot(
            sku_id=sku_id,
            location_id=location_id,
            on_hand_qty=on_hand,
            unit="箱",
            stockout_days=stockout,
            backlog_qty=backlog,
            evidence_grade="人工假设",
            simulation_flag=True,
            known_at=known,
        )

    def get_forecast(
        self,
        sku_id: str,
        location_id: str,
        as_of: datetime,
        lead_time_days: int,
    ) -> ForecastWindow | None:
        rows = self._rows(sku_id, location_id, as_of)
        daily: dict[str, float] = {}
        for row in rows:
            day = str(row.get("occurred_at") or "")[:10]
            try:
                daily[day] = daily.get(day, 0.0) + float(str(row.get("sale_amount") or "0"))
            except ValueError:
                continue
        if len(daily) < _MIN_HISTORY_DAYS:
            return None  # 样本不足 → 证据不足，不编预测
        values = [daily[day] for day in sorted(daily)[-_FORECAST_WINDOW_DAYS:]]
        mean = fmean(values)
        std = stdev(values) if len(values) > 1 else 0.0
        boundary = as_of.astimezone(timezone.utc).date().isoformat()
        return ForecastWindow(
            run_ref=uuid.uuid5(
                uuid.NAMESPACE_URL, f"repl-forecast|{sku_id}|{location_id}|{boundary}"
            ),
            sku_id=sku_id,
            location_id=location_id,
            demand_lead_window=mean * lead_time_days,
            demand_std_daily=std,
            actual_basis="全量",  # 演示底座为原始销量口径，三口径标注随行落库
            observed_days=len(values),
            known_at=as_of.astimezone(timezone.utc),
        )


class AdviceLedger:
    """进程内 append-only 建议台账；真实落库后由 PG 表替换，接口不变。"""

    def __init__(self) -> None:
        self._records: tuple[AdviceRecord, ...] = ()

    def append(self, record: AdviceRecord) -> None:
        """只追加，不改动既有行；确认走 append 新版本。"""
        self._records = (*self._records, record)

    def list(self) -> list[AdviceRecord]:
        return list(self._records)

    def get(self, advice_id: str) -> AdviceRecord | None:
        for record in self._records:
            if record.advice_id == advice_id:
                return record
        return None


ADVICE_LEDGER = AdviceLedger()


def _assert_no_auto_write(auto_write_fields: object) -> None:
    if isinstance(auto_write_fields, (set, frozenset, list, tuple)):
        hit = sorted(str(item) for item in auto_write_fields if str(item) in _AUTO_WRITE_FIELDS)
        if hit:
            raise ReplenishmentError(
                REPL_AUTO_WRITE_REJECTED,
                f"拒绝自动写回字段 {hit}：行动出口只出建议 + 人工确认（红线 8）",
                status=409,
            )


def _insufficient(missing: list[str]) -> dict[str, object]:
    """字段缺失：返回三态结论「证据不足」，不带任何建议数字。"""
    return {
        "code": EVIDENCE_INSUFFICIENT,
        "data": {
            "verdict": "证据不足",
            "missing_fields": missing,
            "advice": None,
            "suggested_qty_low": None,
            "suggested_qty_high": None,
        },
        "message": "缺少必要证据字段，不生成建议数字：" + "、".join(missing),
    }


def build_advice(
    repository: AdviceRepository,
    *,
    tenant_id: str,
    sku_id: str,
    as_of: datetime,
    location_id: str = _DEFAULT_LOCATION,
    ledger: AdviceLedger | None = None,
    auto_write_fields: object = None,
) -> dict[str, object]:
    """由策略 + 水位 + 预测算建议；任何字段缺失都诚实返回「证据不足」。"""
    _assert_no_auto_write(auto_write_fields)
    policy = repository.get_policy(sku_id, location_id, as_of)
    if policy is None:
        raise ReplenishmentError(REPL_POLICY_MISSING, "未找到有效补货策略引用")
    if not 0.0 < policy.service_level_target < 1.0 or policy.lead_time_days < 0:
        raise ReplenishmentError(
            REPL_SERVICE_LEVEL_INVALID,
            "服务水平须严格落在 (0,1) 且提前期 >= 0",
        )

    inventory = repository.get_inventory(sku_id, location_id, as_of)
    forecast = repository.get_forecast(sku_id, location_id, as_of, policy.lead_time_days)
    missing: list[str] = []
    if inventory is None:
        missing.extend(["on_hand_qty", "stockout_days", "backlog_qty", "unit"])
    elif inventory.unit != "箱":
        missing.append("on_hand_qty(unit=箱)")
    if forecast is None:
        missing.extend(["forecast_demand_lead_window", "demand_std_daily"])
    if missing:
        return _insufficient(missing)

    # 两个分支已排除 None；单独绑定供严格类型检查与审计回放。
    assert inventory is not None and forecast is not None
    computation: AdviceComputation = compute_advice(
        service_level_target=policy.service_level_target,
        demand_std_daily=forecast.demand_std_daily,
        lead_time_days=policy.lead_time_days,
        forecast_demand_lead_window=forecast.demand_lead_window,
        on_hand_qty=inventory.on_hand_qty,
    )
    known_at = max(policy.known_at, inventory.known_at, forecast.known_at)
    record = AdviceRecord(
        advice_id=str(uuid.uuid4()),
        tenant_id=tenant_id,
        run_ref=str(forecast.run_ref),
        policy_ref=str(policy.policy_id),
        sku_id=sku_id,
        location_id=location_id,
        suggested_qty_low=computation.suggested_qty_low,
        suggested_qty_high=computation.suggested_qty_high,
        service_level=policy.service_level_target,
        actual_basis=forecast.actual_basis,
        evidence_grade=policy.evidence_grade,
        simulation_flag=policy.simulation_flag or inventory.simulation_flag,
        state="待确认",
        confirmation_ref=None,
        as_of=as_of.astimezone(timezone.utc),
        known_at=known_at,
        occurred_at=as_of.astimezone(timezone.utc),
    )
    (ledger or ADVICE_LEDGER).append(record)
    return {
        "code": "OK",
        "data": {
            "verdict": "通过",
            **record.as_dict(),
            "unit": inventory.unit,
            "lead_time_days": policy.lead_time_days,
            "z_value": computation.z,
            "safety_stock_qty": computation.safety_stock_qty,
            "reorder_point_qty": computation.reorder_point_qty,
            "on_hand_qty": inventory.on_hand_qty,
            "forecast_demand_lead_window": forecast.demand_lead_window,
            "demand_std_daily": forecast.demand_std_daily,
            "observed_days": forecast.observed_days,
            "stockout_days": inventory.stockout_days,
            "backlog_qty": inventory.backlog_qty,
        },
        "message": "",
    }


def confirm_advice(
    advice_id: str,
    *,
    decision: str,
    confirmation_ref: str | None,
    reason_code: str,
    as_of: datetime,
    ledger: AdviceLedger | None = None,
) -> dict[str, object]:
    """人工确认：只追加新状态行，不修改原建议行，不产生任何下游执行指令。"""
    active = ledger or ADVICE_LEDGER
    current = active.get(advice_id)
    if current is None:
        raise ReplenishmentError(NOT_FOUND, f"建议行不存在：{advice_id}")
    if decision not in ("确认", "暂不确认"):
        raise ReplenishmentError(REPL_ADVICE_NOT_CONFIRMED, "decision 仅允许 确认 / 暂不确认")
    if decision == "确认" and (not confirmation_ref or not confirmation_ref.strip()):
        raise ReplenishmentError(CONFIRMATION_MISSING, "已确认必须携带非空 confirmation_ref")

    boundary = as_of.astimezone(timezone.utc)
    if boundary < current.as_of:
        raise ReplenishmentError(LEAK_GUARD_VIOLATION, "确认时点不得早于建议 as_of")
    confirmed = replace(
        current,
        advice_id=str(uuid.uuid4()),
        state="已确认" if decision == "确认" else "待确认",
        confirmation_ref=confirmation_ref.strip() if confirmation_ref else None,
        as_of=boundary,
        occurred_at=boundary,
        supersedes=current.advice_id,
    )
    active.append(confirmed)
    return {
        "code": "OK",
        "data": {**confirmed.as_dict(), "reason_code": reason_code},
        "message": "确认只改建议状态与引用，不产生排产 / 下单 / 定价指令",
    }
