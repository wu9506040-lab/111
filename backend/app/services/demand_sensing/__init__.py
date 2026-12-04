"""F-T03 滚动需求感知能力包（施工图纸-终版.md 第 16 章 / 技术架构方案.md §15.2）。

只导出只读契约；router 由主理人在 main.py 统一装配，本包不改任何既有文件。
"""

from backend.app.services.demand_sensing.calculator import (
    Adjustment,
    CurvePoint,
    DemandSignal,
    SensingComputation,
    adjust_forecast,
    filter_visible_signals,
)
from backend.app.services.demand_sensing.service import (
    DSENSE_ASOF_MISSING,
    DSENSE_FORECAST_RUN_NOT_FOUND,
    DSENSE_NO_DISTRIBUTION,
    EVIDENCE_INSUFFICIENT,
    CsvDemoRepository,
    DemandSignalRepository,
    SenseError,
    SenseLedger,
    SenseRecord,
    SENSE_LEDGER,
    get_comparison,
    get_status,
    run_sensing,
)

__all__ = [
    "Adjustment",
    "CsvDemoRepository",
    "CurvePoint",
    "DSENSE_ASOF_MISSING",
    "DSENSE_FORECAST_RUN_NOT_FOUND",
    "DSENSE_NO_DISTRIBUTION",
    "DemandSignal",
    "DemandSignalRepository",
    "EVIDENCE_INSUFFICIENT",
    "SENSE_LEDGER",
    "SenseError",
    "SenseLedger",
    "SenseRecord",
    "SensingComputation",
    "adjust_forecast",
    "filter_visible_signals",
    "get_comparison",
    "get_status",
    "run_sensing",
]
