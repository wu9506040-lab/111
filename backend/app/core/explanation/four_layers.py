"""SDD-T04-SPEC-E1..E4：四层白盒解释聚合（一次返回 layers[4] + frozen_at）。

权威源：施工图纸 §6.6（四层结构 / 决策 54 同批次冻结 / 决策 55 反事实不给数字）、
技术架构方案 §12.3（解释随 forecast detail 一次返回，不另起请求入口）。

第 1 层是硬恒等式：residual 由 point 反解，identity_error 恒为 0；
第 2 层引擎名由 shap_contrib 诚实标注；第 3 层固定观察性免责声明；
第 4 层无识别条件时无任何数字位。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from backend.app.core.explanation.causal_language import assert_no_causal_language
from backend.app.core.explanation.counterfactual import Counterfactual
from backend.app.core.explanation.event_attribution import build_event_cards
from backend.app.core.explanation.shap_contrib import feature_contributions


@dataclass(frozen=True)
class ExplanationLayer:
    """单层解释；content 只放纯数据，evidence_level 取 §4.6 枚举。"""

    layer: int
    name: str
    content: dict[str, object]
    evidence_level: str
    disclaimer: str

    def as_dict(self) -> dict[str, object]:
        """转成 API 友好纯数据。"""
        return {
            "layer": self.layer,
            "name": self.name,
            "content": self.content,
            "evidence_level": self.evidence_level,
            "disclaimer": self.disclaimer,
        }


@dataclass(frozen=True)
class ExplanationLayers:
    """一次拿全的解释包；frozen_at 与模型版本 / 快照绑定。"""

    run_id: str
    as_of: str
    model_version: str
    snapshot_id: str
    layers: tuple[ExplanationLayer, ...]
    evidence_level: str
    frozen_at: str
    engine: str
    causal_violations: int

    def as_dict(self) -> dict[str, object]:
        """随预测 detail 聚合返回：layers[4] + evidence_level + frozen_at。"""
        return {
            "run_id": self.run_id,
            "as_of": self.as_of,
            "model_version": self.model_version,
            "snapshot_id": self.snapshot_id,
            "layers": [layer.as_dict() for layer in self.layers],
            "evidence_level": self.evidence_level,
            "frozen_at": self.frozen_at,
            "engine": self.engine,
            "causal_violations": self.causal_violations,
        }


def _layer1(
    point: float | None, components: Mapping[str, float | None]
) -> ExplanationLayer:
    base = components.get("baseline")
    trend = components.get("trend")
    seasonality = components.get("seasonality")
    event_lift = components.get("event_lift")
    if (
        point is None
        or base is None
        or trend is None
        or seasonality is None
        or event_lift is None
    ):
        content: dict[str, object] = {
            "baseline": base,
            "trend": trend,
            "seasonality": seasonality,
            "event_lift": event_lift,
            "residual": None,
            "identity_error": None,
            "note": "证据不足 / 降级：不输出分量与恒等式数字",
        }
        return ExplanationLayer(1, "算术分解", content, "证据不足", "恒等式不适用")
    known_sum = base + trend + seasonality + event_lift
    residual = point - known_sum
    identity_error = point - (known_sum + residual)
    return ExplanationLayer(
        1,
        "算术分解",
        {
            "baseline": base,
            "trend": trend,
            "seasonality": seasonality,
            "event_lift": event_lift,
            "residual": residual,
            "identity_error": identity_error,
        },
        "恒等式",
        "100% 可信纯加法恒等式",
    )


def build_four_layers(
    *,
    run_id: str,
    as_of: datetime,
    model_version: str,
    snapshot_id: str,
    point: float | None,
    components: Mapping[str, float | None],
    feature_names: Sequence[str],
    matrix: Sequence[Sequence[float]],
    events: Sequence[Mapping[str, object]],
    counterfactual: Counterfactual,
    frozen_at: str,
    model: object | None = None,
) -> ExplanationLayers:
    """按 E1→E4 构造解释包；与本批次预测共享 run_id / model_version / snapshot_id。"""
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of 必须是 aware datetime")

    layer1 = _layer1(point, components)
    attribution = feature_contributions(feature_names, matrix, model=model)
    layer2 = ExplanationLayer(
        2,
        "模型归因",
        {
            **attribution.as_dict(),
            "top_features": [item.feature for item in attribution.contributions[:5]],
        },
        "模型归因",
        "模型归因，非因果",
    )
    cards = build_event_cards(events, as_of)
    layer3 = ExplanationLayer(
        3,
        "事件归因卡",
        {"cards": [card.as_dict() for card in cards], "count": len(cards)},
        "观察性（非实验）",
        "观察性（非实验），模型归因，非因果",
    )
    layer4 = ExplanationLayer(
        4,
        "反事实",
        counterfactual.as_dict(),
        counterfactual.evidence_level,
        "情景假设，不给点估计，不是预测，不是因果",
    )

    texts = [
        str(card.primary) for card in cards
    ] + [str(card.disclaimer) for card in cards]
    texts.extend(str(item["narrative"]) for card in cards for item in card.timeline)
    texts.append(counterfactual.answer)
    assert_no_causal_language(texts)

    overall = (
        "证据不足"
        if point is None or counterfactual.evidence_level == "证据不足"
        else "模型归因"
    )
    return ExplanationLayers(
        run_id=run_id,
        as_of=as_of.isoformat(),
        model_version=model_version,
        snapshot_id=snapshot_id,
        layers=(layer1, layer2, layer3, layer4),
        evidence_level=overall,
        frozen_at=frozen_at,
        engine=attribution.engine,
        causal_violations=0,
    )


__all__ = ["ExplanationLayer", "ExplanationLayers", "build_four_layers"]
