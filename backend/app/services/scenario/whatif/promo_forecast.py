"""R1-T01 促销感知预测包装层：让促销触达默认路径。

请求不带促销计划时，行为与既有 ForecastOrchestrator.run() 逐字一致；请求带促销
计划时，用能力注册表裁剪出的候选集合（可消费 future_exogenous 的插件 + 编排器
必需的 naive 陪练）调用同一编排器，产出共用同一 as_of / 序列 / horizons 的
「无促销基线」与「含促销点」两套真实模型输出。

承重墙边界：
- 不改 core/、不改 forecast_orchestrator.py，四道闸 route() 只读调用。
- 基线与含促销两次调用都不携带回测外生：编排器内部所有回测调用点固定空外生，
  本层只保留真实产物，不向回测注入未来促销。
- 选中不具备外生消费能力的模型、或两次调用选中的模型不一致，一律 fail-closed，
  不把「促销空转」的结果当成成功返回。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace

from backend.app.services.forecast_orchestrator import (
    ForecastOrchestrator,
    ForecastRequest,
    ForecastResult,
)
from backend.app.services.scenario.whatif.capability import (
    EXOGENOUS_CONSUMING_PLUGINS,
    can_consume_exogenous,
    select_capable_plugins,
)


class PromoRoutingError(RuntimeError):
    """促销路由未满足硬约束：不消费外生、或基线与方案不同模型。"""


def build_promo_plan_at(
    discount: float,
    periods: int,
    activity_index: int = 3,
) -> tuple[Mapping[str, float], ...]:
    """构造按 horizons 顺序逐期给出的促销计划，活动落在指定期序（0-based）。

    未活动期恢复原价 discount=1.0 / is_promo=0.0，与历史外生字段语义一致。
    第 4 期促销即 activity_index=3（horizons=(1,2,4,8) 时对应 horizon=8）。
    """
    if not 0.0 < discount < 1.0:
        raise ValueError("discount 必须落在 (0,1)")
    if periods < 1:
        raise ValueError("periods 必须 >= 1")
    if not 0 <= activity_index < periods:
        raise ValueError("activity_index 必须落在 [0, periods)")
    return tuple(
        {"discount": discount, "is_promo": 1.0}
        if index == activity_index
        else {"discount": 1.0, "is_promo": 0.0}
        for index in range(periods)
    )


def _curve(result: ForecastResult) -> tuple[dict[str, object], ...]:
    """点预测曲线：只取 horizon 与 point，缺省保留 None，不补数。"""
    return tuple({"horizon": row["horizon"], "point": row["point"]} for row in result.points)


def _selected_model(result: ForecastResult) -> str:
    return str(result.routes[0]["selected_model"]) if result.routes else ""


@dataclass(frozen=True)
class PromoForecastResult:
    """无促销基线 + 含促销点，两者共用同一 as_of / 序列 / horizons。"""

    baseline: ForecastResult
    promo: ForecastResult | None
    selected_model: str
    capable_models: tuple[str, ...]
    promo_applied: bool

    @property
    def baseline_curve(self) -> tuple[dict[str, object], ...]:
        return _curve(self.baseline)

    @property
    def promo_curve(self) -> tuple[dict[str, object], ...] | None:
        return _curve(self.promo) if self.promo is not None else None

    @property
    def baseline_backtests(self) -> dict[str, object]:
        return self.baseline.backtests

    @property
    def promo_backtests(self) -> dict[str, object] | None:
        return self.promo.backtests if self.promo is not None else None

    def as_dict(self) -> dict[str, object]:
        """HTTP 数据段：曲线 + 真实选中模型 + 回测证据，不含任何金额字段。"""
        intervals = self.promo.intervals if self.promo is not None else self.baseline.intervals
        return {
            "as_of": self.baseline.as_of.isoformat(),
            "horizons": list(self.baseline.horizons),
            "selected_model": self.selected_model,
            "capable_models": list(self.capable_models),
            "promo_applied": self.promo_applied,
            "baseline_run_id": self.baseline.run_id,
            "promo_run_id": self.promo.run_id if self.promo is not None else None,
            "baseline_curve": list(self.baseline_curve),
            "promo_curve": list(self.promo_curve) if self.promo_curve is not None else None,
            "backtests": self.promo_backtests
            if self.promo is not None
            else self.baseline_backtests,
            "interval_coverage": [
                {
                    "horizon": row["horizon"],
                    "coverage": row.get("coverage"),
                    "verdict": row.get("verdict"),
                }
                for row in intervals
            ],
        }


def forecast_with_promo(
    request: ForecastRequest,
    orchestrator: ForecastOrchestrator | None = None,
) -> PromoForecastResult:
    """促销感知预测入口；无促销计划时原样委托既有编排器。"""
    active = orchestrator or ForecastOrchestrator()
    if not request.future_exogenous:
        result = active.run(request)
        return PromoForecastResult(
            baseline=result,
            promo=None,
            selected_model=_selected_model(result),
            capable_models=EXOGENOUS_CONSUMING_PLUGINS,
            promo_applied=False,
        )

    capable = select_capable_plugins(active.plugins)
    capable_orchestrator = ForecastOrchestrator(plugins=capable)
    # 同一 as_of / 同一序列 / 同一 horizons；唯一差异是 future_exogenous。
    baseline = capable_orchestrator.run(replace(request, future_exogenous=()))
    promo = capable_orchestrator.run(request)

    baseline_model = _selected_model(baseline)
    promo_model = _selected_model(promo)
    if not can_consume_exogenous(promo_model):
        raise PromoRoutingError(
            f"带促销计划却选中 {promo_model!r}，不具备 future_exogenous 消费能力"
        )
    if baseline_model != promo_model:
        raise PromoRoutingError(
            f"基线与含促销必须同模型比较，实际为 {baseline_model!r} / {promo_model!r}"
        )
    return PromoForecastResult(
        baseline=baseline,
        promo=promo,
        selected_model=promo_model,
        capable_models=tuple(name for name in capable if can_consume_exogenous(name)),
        promo_applied=True,
    )


__all__ = [
    "PromoForecastResult",
    "PromoRoutingError",
    "build_promo_plan_at",
    "forecast_with_promo",
]
