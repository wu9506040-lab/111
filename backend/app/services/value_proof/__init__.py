"""F-T04 价值看板能力包（功能价值闭环-实施方案.md §F-T04 / 施工图纸-终版.md §16.2.6）。

三类指标 Before-After：库存周转天数 / 现货满足率 / 缺货率。
Before/After 成对，缺一不渲染、不造差值；只给指标变化，不出金额类结论。
router 由主理人在 main.py 统一装配，本包不改任何既有文件。
"""

from backend.app.services.value_proof.calculator import (
    DailyRecord,
    MetricPair,
    MetricValues,
    aggregate,
    make_pair,
)
from backend.app.services.value_proof.service import (
    VALUE_PAIR_INCOMPLETE,
    CsvDemoRepository,
    ValueDataRepository,
    ValueProofError,
    get_value_metrics,
)

__all__ = [
    "VALUE_PAIR_INCOMPLETE",
    "CsvDemoRepository",
    "DailyRecord",
    "MetricPair",
    "MetricValues",
    "ValueDataRepository",
    "ValueProofError",
    "aggregate",
    "get_value_metrics",
    "make_pair",
]
