"""R1-T01 未来外生变量消费能力注册表。

显式登记哪些插件在 predict() 中真正消费 ``future_exogenous``；促销请求只从这张
注册表内的模型候选中按既有四道闸择优。声明不是凭猜测：注册项在启用前必须用
「同一序列、两套不同未来外生计划、点预测必须不同」的运行时反证自检，声明与
实际不符即拒绝启用，杜绝促销再次空转。

承重墙边界：
- 只读引用 plugins/models 下的插件公开接口，不改插件、不改 core/、不改编排器。
- naive 仅作为编排器固定陪练保留，不登记为促销候选。
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone

from backend.app.plugins.models.base import (
    ModelPlugin,
    Observation,
    PredictSpec,
    Series,
    TrainSpec,
)

# 显式登记：实测只有 lightgbm 的 predict 把 future_exogenous 写进 exo_ 特征并重算点预测。
# naive / statsforecast 都声明 requires_exogenous=False 且 predict 忽略未来外生。
EXOGENOUS_CONSUMING_PLUGINS: tuple[str, ...] = ("lightgbm",)

# ForecastOrchestrator 内部固定用 naive 做陪练与组合基线，候选集必须保留该键。
ROUTING_BASELINE_MODEL = "naive"

_PROBE_HORIZONS = (1, 2, 4, 8)
_PROBE_BASE = datetime(2024, 1, 1, tzinfo=timezone.utc)
_PROBE_AS_OF = _PROBE_BASE + timedelta(days=40)
_PROBE_SERIES = Series(
    series_id="CAPABILITY-PROBE",
    observations=tuple(
        Observation(
            occurred_at=_PROBE_BASE + timedelta(days=index),
            value=100.0 + (12.0 if index % 2 == 0 else 0.0) + float(index % 3),
            known_at=_PROBE_BASE + timedelta(days=index + 1),
            exogenous={
                "discount": 0.8 if index % 2 == 0 else 1.0,
                "is_promo": 1.0 if index % 2 == 0 else 0.0,
            },
        )
        for index in range(40)
    ),
    level="base",
)
_PROBE_PLAN_A: tuple[dict[str, float], ...] = tuple(
    {"discount": 0.5, "is_promo": 1.0} for _ in _PROBE_HORIZONS
)
_PROBE_PLAN_B: tuple[dict[str, float], ...] = tuple(
    {"discount": 1.0, "is_promo": 0.0} for _ in _PROBE_HORIZONS
)
_VERIFY_CACHE: dict[str, bool] = {}


class ExogenousCapabilityError(ValueError):
    """登记的能力与实际行为不一致：拒绝把促销交给该插件。"""


def can_consume_exogenous(plugin_name: str) -> bool:
    """插件是否在册、具备消费未来外生变量的能力。"""
    return plugin_name in EXOGENOUS_CONSUMING_PLUGINS


def verify_exogenous_capability(plugin: ModelPlugin) -> bool:
    """运行时反证：同一序列两套外生计划，点预测必须不同（结果按插件类型缓存）。"""
    cache_key = type(plugin).__name__
    if cache_key in _VERIFY_CACHE:
        return _VERIFY_CACHE[cache_key]
    try:
        artifact = plugin.fit(TrainSpec(series=_PROBE_SERIES), {"as_of": _PROBE_AS_OF})
        first = plugin.predict(
            artifact,
            PredictSpec(
                horizons=_PROBE_HORIZONS,
                origin=_PROBE_AS_OF,
                future_exogenous=_PROBE_PLAN_A,
            ),
        )
        second = plugin.predict(
            artifact,
            PredictSpec(
                horizons=_PROBE_HORIZONS,
                origin=_PROBE_AS_OF,
                future_exogenous=_PROBE_PLAN_B,
            ),
        )
        first_point = next((p.point for p in first.points if p.point is not None), None)
        second_point = next((p.point for p in second.points if p.point is not None), None)
        verified = (
            first_point is not None
            and second_point is not None
            and not math.isclose(first_point, second_point, rel_tol=1e-9, abs_tol=1e-9)
        )
    except Exception:  # noqa: BLE001 -- 能力自检失败即视为不具备能力，fail-closed
        verified = False
    _VERIFY_CACHE[cache_key] = verified
    return verified


def select_capable_plugins(
    plugins: Mapping[str, ModelPlugin],
) -> dict[str, ModelPlugin]:
    """裁剪候选集：仅保留在册的促销候选 + 编排器必需的 naive 陪练。

    任一在册插件自检不通过即抛错，不静默降级到不消费外生的模型。
    """
    if ROUTING_BASELINE_MODEL not in plugins:
        raise ExogenousCapabilityError("促销编排必须保留 naive 陪练，候选集缺该键")
    selected = {
        name: plugin
        for name, plugin in plugins.items()
        if name == ROUTING_BASELINE_MODEL or can_consume_exogenous(name)
    }
    for name, plugin in selected.items():
        if can_consume_exogenous(name) and not verify_exogenous_capability(plugin):
            raise ExogenousCapabilityError(
                f"插件 {name} 声明可消费 future_exogenous，但运行时反证未通过，拒绝启用"
            )
    return selected


__all__ = [
    "EXOGENOUS_CONSUMING_PLUGINS",
    "ROUTING_BASELINE_MODEL",
    "ExogenousCapabilityError",
    "can_consume_exogenous",
    "select_capable_plugins",
    "verify_exogenous_capability",
]
