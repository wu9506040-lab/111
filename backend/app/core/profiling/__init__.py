"""T02 清洗探针包：12 步 DAG / 缺货还原 / 促销剥离 / 语义映射 / 三口径聚合。

纯内核层：不依赖 FastAPI、不依赖数据库驱动，同一输入重复调用结果一致。
所有错误码引用施工图纸-终版 §11.1.2 唯一表，域内不自造等价码。
"""

from __future__ import annotations

from backend.app.core.profiling.actual_basis import (
    assert_triple_complete,
    build_triple,
)
from backend.app.core.profiling.cleaning_dag import (
    CLEANING_STEPS,
    STEP_SEQUENCE,
    assert_step_order,
    run_cleaning_dag,
)
from backend.app.core.profiling.error_codes import CleaningError
from backend.app.core.profiling.promotion import strip_promotion
from backend.app.core.profiling.restoration import restore_stockout
from backend.app.core.profiling.semantics import (
    build_lineage,
    confirm_mapping,
    suggest_mappings,
)

__all__ = [
    "CLEANING_STEPS",
    "STEP_SEQUENCE",
    "CleaningError",
    "assert_step_order",
    "assert_triple_complete",
    "build_lineage",
    "build_triple",
    "confirm_mapping",
    "restore_stockout",
    "run_cleaning_dag",
    "strip_promotion",
    "suggest_mappings",
]
