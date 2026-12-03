"""F11 四道闸模型路由（施工图纸 §5.3 决策 38/39/40）。

四道闸顺序固定：硬约束 → 画像匹配 → 回测证据 → 业务约束。
- 输出 selected + 每个未选模型的 gate / reason（界面显示"为什么选它、另外几个为什么没选"）。
- 规则版本化，随机抽 SKU 可 100% 复算。
- Naive 永远作为陪练候选（决策 40）；禁止用测试集挑模型（决策 39）。
- 画像证据不足时直接降级，不硬选复杂模型（决策 37）。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from backend.app.core.routing.cluster import ClusterAssignment
from backend.app.core.routing.profile import DemandProfile
from backend.app.plugins.models.base import (
    DEFAULT_HORIZONS,
    EVIDENCE_SIMULATED,
    VERDICT_INSUFFICIENT,
    VERDICT_PASS,
    ModelCard,
)

ROUTING_RULE_VERSION = "routing_rules_v1"
_BASELINE_MODEL = "naive"
_ALLOWED_BY_CLUSTER: dict[str, tuple[str, ...]] = {
    "insufficient": ("naive",),
    "intermittent": ("naive", "statsforecast", "lightgbm"),
    "trending": ("statsforecast", "lightgbm", "naive"),
    "exogenous_rich": ("lightgbm", "statsforecast", "naive"),
    "stable": ("statsforecast", "lightgbm", "naive"),
}


@dataclass(frozen=True)
class RejectedCandidate:
    """一个未入选模型及淘汰闸位 / 理由。"""

    model: str
    gate: str
    reason: str

    def as_dict(self) -> dict[str, str]:
        return {"model": self.model, "gate": self.gate, "reason": self.reason}


@dataclass(frozen=True)
class RouteDecision:
    """可复算的路由结论。"""

    series_id: str
    cluster_id: str
    selected_model: str
    selected_reason: str
    baseline_model: str
    rejected: tuple[RejectedCandidate, ...]
    rule_version: str
    verdict: str
    evidence_grade: str = EVIDENCE_SIMULATED

    def as_dict(self) -> dict[str, object]:
        return {
            "series_id": self.series_id,
            "cluster_id": self.cluster_id,
            "selected_model": self.selected_model,
            "selected_reason": self.selected_reason,
            "baseline_model": self.baseline_model,
            "rejected": [item.as_dict() for item in self.rejected],
            "rule_version": self.rule_version,
            "verdict": self.verdict,
            "evidence_grade": self.evidence_grade,
        }


def _candidate_order(cluster_id: str) -> tuple[str, ...]:
    allowed = _ALLOWED_BY_CLUSTER.get(cluster_id, ("naive",))
    # Naive 永远在候选集中（决策 40），即使画像不匹配也作为陪练参与。
    if _BASELINE_MODEL not in allowed:
        allowed = (*allowed, _BASELINE_MODEL)
    return allowed


def route(
    profile: DemandProfile,
    cluster: ClusterAssignment,
    cards: Mapping[str, ModelCard],
    backtest_wapes: Mapping[str, float],
    *,
    frequency: str = "D",
    horizons: tuple[int, ...] = DEFAULT_HORIZONS,
    exogenous_available: bool = False,
    resource_budget_mb: int = 1024,
) -> RouteDecision:
    """按四道闸给出 selected 与全部 rejected 理由。"""
    candidates = _candidate_order(cluster.cluster_id)
    allowed = set(_ALLOWED_BY_CLUSTER.get(cluster.cluster_id, ("naive",)))
    naive_wape = backtest_wapes.get(_BASELINE_MODEL, 0.0)
    rejected: list[RejectedCandidate] = []
    passed: list[tuple[str, str]] = []

    for name in candidates:
        card = cards.get(name)
        if card is None:
            rejected.append(RejectedCandidate(name, "gate1", "插件未注册 / describe 缺失"))
            continue

        # 闸 1：硬约束过滤（频率、期限、外生变量要求）。
        if frequency not in card.supported_frequencies:
            rejected.append(
                RejectedCandidate(name, "gate1", f"不支持频率 {frequency}，硬约束淘汰")
            )
            continue
        if any(h not in card.supported_horizons for h in horizons):
            rejected.append(
                RejectedCandidate(name, "gate1", f"不支持期限 {list(horizons)}，硬约束淘汰")
            )
            continue
        if card.requires_exogenous and not exogenous_available:
            rejected.append(
                RejectedCandidate(name, "gate1", "需要外生变量但当前序列无外生，硬约束淘汰")
            )
            continue

        # 闸 2：画像 / 分群匹配。Naive 作为陪练豁免。
        if name not in allowed and name != _BASELINE_MODEL:
            rejected.append(
                RejectedCandidate(name, "gate2", f"分群 {cluster.cluster_id} 不推荐该模型族")
            )
            continue
        if profile.verdict == VERDICT_INSUFFICIENT and name != _BASELINE_MODEL:
            rejected.append(
                RejectedCandidate(name, "gate2", "画像证据不足，降级到陪练，不出数字")
            )
            continue

        # 闸 3：回测证据（必须不劣于 Naive 陪练，禁止测试集挑模型）。
        wape = backtest_wapes.get(name)
        if name != _BASELINE_MODEL and wape is not None and wape > naive_wape * 1.05:
            rejected.append(
                RejectedCandidate(
                    name,
                    "gate3",
                    f"回测 WAPE {wape:.4f} 劣于 Naive {naive_wape:.4f}，未打败陪练",
                )
            )
            continue

        # 闸 4：业务约束（资源预算 / 延迟 / 许可证 / 可维护性）。
        if card.resource_requirements.min_memory_mb > resource_budget_mb:
            rejected.append(
                RejectedCandidate(name, "gate4", "超过资源预算，业务约束淘汰")
            )
            continue

        reason = (
            "唯一通过的陪练基线，画像证据不足时强制降级"
            if profile.verdict == VERDICT_INSUFFICIENT
            else f"通过四道闸；分群 {cluster.cluster_id} 匹配，回测不劣于 Naive 陪练"
        )
        passed.append((name, reason))

    if not passed:
        # 全部候选被淘汰也必须有结果：降级到永远在线的 Naive（决策 43 同精神）。
        return RouteDecision(
            series_id=profile.series_id,
            cluster_id=cluster.cluster_id,
            selected_model=_BASELINE_MODEL,
            selected_reason="全部候选未通过四道闸，降级到 Naive 陪练",
            baseline_model=_BASELINE_MODEL,
            rejected=tuple(rejected),
            rule_version=ROUTING_RULE_VERSION,
            verdict=VERDICT_PASS,
        )

    selected, selected_reason = passed[0]
    for name, _ in passed[1:]:
        rejected.append(
            RejectedCandidate(name, "priority", "通过四道闸但同批候选中优先级低于已选模型")
        )
    return RouteDecision(
        series_id=profile.series_id,
        cluster_id=cluster.cluster_id,
        selected_model=selected,
        selected_reason=selected_reason,
        baseline_model=_BASELINE_MODEL,
        rejected=tuple(rejected),
        rule_version=ROUTING_RULE_VERSION,
        verdict=profile.verdict if profile.verdict == VERDICT_INSUFFICIENT else VERDICT_PASS,
    )
