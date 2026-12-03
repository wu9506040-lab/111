"""T03 四道闸路由内核：画像 → 分群 → 路由 → 组合。

纯函数为主，不依赖 FastAPI / 数据库驱动。所有取数口径复用 T01 knowledge_time。
"""

from backend.app.core.routing.cluster import ClusterAssignment, assign_clusters
from backend.app.core.routing.combination import (
    IncompleteReconciliationError,
    ReconciliationReport,
    calibrate_interval,
    combine_predictions,
    derive_weights,
    reconcile,
    validate_reconciliation,
)
from backend.app.core.routing.profile import DemandProfile, ProfileMetric, build_profile
from backend.app.core.routing.router import (
    ROUTING_RULE_VERSION,
    RejectedCandidate,
    RouteDecision,
    route,
)

__all__ = [
    "ROUTING_RULE_VERSION",
    "ClusterAssignment",
    "DemandProfile",
    "IncompleteReconciliationError",
    "ProfileMetric",
    "ReconciliationReport",
    "RejectedCandidate",
    "RouteDecision",
    "assign_clusters",
    "build_profile",
    "calibrate_interval",
    "combine_predictions",
    "derive_weights",
    "reconcile",
    "route",
    "validate_reconciliation",
]
