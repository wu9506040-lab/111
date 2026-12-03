"""T04 白盒解释内核：四层分解 / 特征贡献 / 事件归因 / 反事实 / 误差诊断。

权威源：施工图纸 §6.6（四层白盒解释）、§6.9（误差诊断五分类）、
技术架构方案 §4.6（W5）；所有输出遵守"模型归因，非因果"与反事实不给单点数字。
"""

from backend.app.core.explanation.counterfactual import Counterfactual, build_counterfactual
from backend.app.core.explanation.error_diagnosis import Diagnosis, diagnose_errors
from backend.app.core.explanation.event_attribution import EventCard, build_event_cards
from backend.app.core.explanation.four_layers import ExplanationLayers, build_four_layers
from backend.app.core.explanation.shap_contrib import (
    AttributionResult,
    Contribution,
    feature_contributions,
)

__all__ = [
    "AttributionResult",
    "Contribution",
    "Counterfactual",
    "Diagnosis",
    "EventCard",
    "ExplanationLayers",
    "build_counterfactual",
    "build_event_cards",
    "build_four_layers",
    "diagnose_errors",
    "feature_contributions",
]
