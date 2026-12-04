"""F-T01 备货建议能力包（施工图纸-终版.md 第 16 章 / 技术架构方案.md §15.2）。

只导出只读契约；router 由主理人在 main.py 统一装配，本包不改任何既有文件。
"""

from backend.app.services.replenishment.calculator import (
    AdviceComputation,
    compute_advice,
    compute_advice_interval,
    compute_reorder_point,
    compute_safety_stock,
    normal_quantile,
)
from backend.app.services.replenishment.service import (
    EVIDENCE_INSUFFICIENT,
    REPL_ADVICE_NOT_CONFIRMED,
    REPL_AUTO_WRITE_REJECTED,
    REPL_POLICY_MISSING,
    REPL_SERVICE_LEVEL_INVALID,
    AdviceLedger,
    AdviceRecord,
    AdviceRepository,
    CsvDemoRepository,
    ReplenishmentError,
    build_advice,
    confirm_advice,
)

__all__ = [
    "AdviceComputation",
    "AdviceLedger",
    "AdviceRecord",
    "AdviceRepository",
    "CsvDemoRepository",
    "EVIDENCE_INSUFFICIENT",
    "REPL_ADVICE_NOT_CONFIRMED",
    "REPL_AUTO_WRITE_REJECTED",
    "REPL_POLICY_MISSING",
    "REPL_SERVICE_LEVEL_INVALID",
    "ReplenishmentError",
    "build_advice",
    "compute_advice",
    "compute_advice_interval",
    "compute_reorder_point",
    "compute_safety_stock",
    "confirm_advice",
    "normal_quantile",
]
