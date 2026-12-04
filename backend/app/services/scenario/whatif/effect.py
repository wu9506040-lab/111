"""R1-T02 促销效果事实记录：活动结束后 append-only 追加一行 `scenario_run`。

权威源：《促销与新品-技术方案.md》§2.3 / §5 裁定 #4（落既有 scenario_run、
append-only、不写预测账、不新增表），《促销与新品-任务拆解.md》§R1-T02。

`scenario_run` 的进程内 represented by `ScenarioLedger`（service.py，字段与表意图
一一对应）。计划引用写入 note 的 `experiment_ref=` 前缀，落库时直接映射表的
`experiment_ref` 列；实际销量 / 预测值 / 差额以数值参数承载并标 `实证`，方向落
`impact_direction`。金额字段恒为 0，不新增任何生效路径。
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from backend.app.core.guards.evidence import EVIDENCE_REAL
from backend.app.core.temporal.knowledge_time import require_aware
from backend.app.services.scenario.whatif.calculator import Direction
from backend.app.services.scenario.whatif.service import (
    DISCLAIMER,
    SCENARIO_LEDGER,
    ScenarioLedger,
    ScenarioRecord,
)

_EXPERIMENT_PREFIX = "experiment_ref="


class PromoEffectError(ValueError):
    """事实记录缺字段或口径非法，禁止追加。"""


@dataclass(frozen=True)
class PromoEffectFact:
    """回读到的促销效果事实：计划引用 / 实际销量 / 预测值 / 差额 / 方向齐全。"""

    scenario_id: str
    tenant_id: str
    plan_ref: str
    base_run_ref: str
    horizon: int
    actual_sales: float
    predicted_value: float
    delta: float
    direction: Direction
    evidence_grade: str
    render_mode: str
    as_of: str

    def as_dict(self) -> dict[str, object]:
        return {
            "scenario_id": self.scenario_id,
            "tenant_id": self.tenant_id,
            "plan_ref": self.plan_ref,
            "base_run_ref": self.base_run_ref,
            "horizon": self.horizon,
            "actual_sales": self.actual_sales,
            "predicted_value": self.predicted_value,
            "delta": self.delta,
            "direction": self.direction,
            "evidence_grade": self.evidence_grade,
            "render_mode": self.render_mode,
            "as_of": self.as_of,
            "amount_field_count": 0,
        }


def _direction_for(delta: float) -> Direction:
    """差额方向按业务语义给定性方向，不算金额。"""
    if math.isclose(delta, 0.0, rel_tol=1e-12, abs_tol=1e-9):
        return "持平"
    return "上升" if delta > 0 else "下降"


def _parse_note(note: str) -> tuple[str, int]:
    """从 note 还原计划引用与期序；缺项即事实记录不完整。"""
    plan_ref = ""
    horizon = 0
    for part in note.split("; "):
        if part.startswith(_EXPERIMENT_PREFIX):
            plan_ref = part.removeprefix(_EXPERIMENT_PREFIX)
        elif part.startswith("activity_horizon="):
            try:
                horizon = int(part.removeprefix("activity_horizon="))
            except ValueError:
                horizon = 0
    return plan_ref, horizon


def _from_record(record: ScenarioRecord) -> PromoEffectFact | None:
    """只把促销效果行还原成事实；其他场景行不混入。"""
    if record.scenario_type != "促销":
        return None
    params: Mapping[str, float] = record.assumption_params
    required = ("actual_sales", "predicted_value", "delta")
    if any(name not in params for name in required):
        return None
    plan_ref, horizon = _parse_note(record.note)
    if not plan_ref or horizon < 1:
        return None
    return PromoEffectFact(
        scenario_id=record.scenario_id,
        tenant_id=record.tenant_id,
        plan_ref=plan_ref,
        base_run_ref=record.base_run_ref,
        horizon=horizon,
        actual_sales=params["actual_sales"],
        predicted_value=params["predicted_value"],
        delta=params["delta"],
        direction=record.impact_direction,
        evidence_grade=record.evidence_grade,
        render_mode=record.render_mode,
        as_of=record.as_of,
    )


def record_promo_effect(
    *,
    tenant_id: str,
    as_of: datetime,
    base_run_ref: str,
    plan_ref: str,
    horizon: int,
    actual_sales: float,
    predicted_value: float,
    ledger: ScenarioLedger | None = None,
) -> PromoEffectFact:
    """活动结束后追加事实行；缺任一字段即拒绝，不写预测账、不新建表。"""
    boundary = require_aware(as_of, field="as_of")
    if not tenant_id or not tenant_id.strip():
        raise PromoEffectError("tenant_id 必填")
    if not base_run_ref or not base_run_ref.strip():
        raise PromoEffectError("base_run_ref（促销计划引用的基线）必填")
    if not plan_ref or not plan_ref.strip():
        raise PromoEffectError("plan_ref（促销计划引用）必填，缺引用不落事实")
    if horizon < 1:
        raise PromoEffectError("horizon 必须 >= 1")
    for name, value in (("actual_sales", actual_sales), ("predicted_value", predicted_value)):
        if not isinstance(value, (int, float)) or not math.isfinite(float(value)):
            raise PromoEffectError(f"{name} 必须是有限数值")

    delta = float(actual_sales) - float(predicted_value)
    direction = _direction_for(delta)
    stamped = boundary.isoformat()
    params = {
        "actual_sales": float(actual_sales),
        "predicted_value": float(predicted_value),
        "delta": delta,
    }

    record = ScenarioRecord(
        scenario_id=str(uuid.uuid4()),
        tenant_id=tenant_id,
        version="促销效果事实",
        base_run_ref=base_run_ref,
        scenario_type="促销",
        assumption_params=params,
        param_evidence_grade={name: EVIDENCE_REAL for name in params},
        render_mode="full",  # 事实行参数全为实证；金额字段恒为 0 由 as_dict 保证
        impact_direction=direction,
        impact_range_low=None,
        impact_range_high=None,
        range_basis="不可计算",
        disclaimer=DISCLAIMER,
        baseline_curve=(),
        scenario_curve=None,
        simulation_flag=False,
        evidence_grade=EVIDENCE_REAL,
        note=(
            f"{_EXPERIMENT_PREFIX}{plan_ref}; activity_horizon={horizon}; "
            f"known_at={stamped}; occurred_at={stamped}"
        ),
        mechanism="促销效果事实记录（append-only，不写预测账）",
        as_of=stamped,
    )
    (ledger or SCENARIO_LEDGER).append(record)

    fact = _from_record(record)
    if fact is None:
        raise PromoEffectError("事实记录字段不完整，拒绝返回")
    return fact


def list_promo_effects(
    *,
    tenant_id: str,
    base_run_ref: str,
    as_of: datetime,
    ledger: ScenarioLedger | None = None,
) -> tuple[PromoEffectFact, ...]:
    """从 scenario_run 台账回读事实行；只返回促销效果，不混入预测账。"""
    boundary = require_aware(as_of, field="as_of")
    records = (ledger or SCENARIO_LEDGER).list(tenant_id, base_run_ref, boundary.isoformat())
    facts = (_from_record(record) for record in records)
    return tuple(fact for fact in facts if fact is not None)


__all__ = [
    "PromoEffectError",
    "PromoEffectFact",
    "list_promo_effects",
    "record_promo_effect",
]
