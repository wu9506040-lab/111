"""T03 模型插件扩展点：ModelPlugin 四接口 + 共享不可变数据结构。

权威源：施工图纸-终版 §5.5（四接口与声明字段 / 决策 42）、技术架构方案 §6.4、
架构与编码约定 §3.2（三态与证据等级用全局常量，域内不自造）。

承重墙约定：
- 三态只有 通过 / 不通过 / 证据不足；证据等级只有 实证 / 品类默认 / 人工假设。
- 演示数据的模拟字段对外必须带 evidence_grade="模拟"。
- n < 400 时区间不出数字位（MIN_EVIDENCE_SAMPLES），由编排器统一强制。
- 本模块只声明接口与数据结构，不含模型实现，不依赖 FastAPI 或数据库驱动。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol, runtime_checkable

from backend.app.core.temporal.knowledge_time import is_knowledge_visible

# 全局三态（架构与编码约定 §首段）
VERDICT_PASS = "通过"
VERDICT_FAIL = "不通过"
VERDICT_INSUFFICIENT = "证据不足"

# 全局证据等级
EVIDENCE_REAL = "实证"
EVIDENCE_CATEGORY_DEFAULT = "品类默认"
EVIDENCE_HYPOTHESIS = "人工假设"
EVIDENCE_SIMULATED = "模拟"

# 承重墙：共形区间样本量下限。低于此值 verdict=证据不足，coverage=None，分位数全 None。
MIN_EVIDENCE_SAMPLES = 400
# 画像短历史降级阈值（周）：低于此值输出"证据不足 / 降级"，禁止硬给数字（决策 37）。
MIN_PROFILE_HISTORY = 52
# 回测滚动原点数（施工图纸 §6.2）。
DEFAULT_ORIGIN_COUNT = 12
# 支持期限（施工图纸 §6.1 / §6.2）。
DEFAULT_HORIZONS = (1, 2, 4, 8)


@dataclass(frozen=True)
class ResourceSpec:
    """插件资源声明（决策 42：声明自己支持什么、不支持什么）。"""

    min_cpu_vcpu: int = 1
    min_memory_mb: int = 512
    max_latency_ms: int = 2000


def visible_observations(series: Series, as_of: datetime) -> tuple[Observation, ...]:
    """唯一取数口径：只返回 knowledge_time <= as_of 的观测。

    直接复用 T01 的 is_knowledge_visible（COALESCE(business_known_at, known_at)），
    插件回测与编排器截断共用此函数，杜绝各自实现口径导致偷看未来。
    """
    return tuple(
        obs
        for obs in series.observations
        if is_knowledge_visible(
            business_known_at=obs.business_known_at,
            known_at=obs.known_at,
            as_of=as_of,
        )
    )


@dataclass(frozen=True)
class Observation:
    """一条带双时间语义的观测。

    knowledge_time(row) = COALESCE(business_known_at, known_at)（T01 knowledge_time.py）。
    occurred_at 只表示业务发生日，绝不当知识边界。
    """

    occurred_at: datetime
    value: float
    known_at: datetime | None = None
    business_known_at: datetime | None = None
    exogenous: Mapping[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class Series:
    """单一序列；level=base 为底层 SKU，level=agg 为聚合层。"""

    series_id: str
    observations: tuple[Observation, ...]
    group_id: str = ""
    level: str = "base"


@dataclass(frozen=True)
class TrainSpec:
    """fit 输入：一条序列 + 频率 + 可覆盖配置。"""

    series: Series
    frequency: str = "D"
    config: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PredictSpec:
    """predict 输入：期限 + 预测原点 + 未来外生变量（按 horizon 顺序）。"""

    horizons: tuple[int, ...]
    origin: datetime
    future_exogenous: tuple[Mapping[str, float], ...] = ()


@dataclass(frozen=True)
class ArtifactRef:
    """fit 产出的不可变工件引用。payload 只允许纯数据，避免跨阶段共享内存。"""

    plugin_name: str
    model_version: str
    payload: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ScoredPoint:
    """单期限预测点。分位数为 None 表示证据不足，前端不得渲染数字位。"""

    horizon: int
    point: float | None
    p10: float | None = None
    p50: float | None = None
    p90: float | None = None


@dataclass(frozen=True)
class ShapInput:
    """只准备 SHAP 输入（T04 做解释本身）：特征名 + 对齐的特征矩阵。"""

    feature_names: tuple[str, ...]
    matrix: tuple[tuple[float, ...], ...]

    @property
    def sample_count(self) -> int:
        return len(self.matrix)


@dataclass(frozen=True)
class PredictionFrame:
    """predict 输出。engine 诚实标注 native / fallback_numpy / fallback_naive。"""

    plugin_name: str
    model_version: str
    series_id: str
    points: tuple[ScoredPoint, ...]
    shap_input: ShapInput | None = None
    engine: str = "native"


@dataclass(frozen=True)
class BacktestSpec:
    """backtest 输入。execution_semantics 必须显式标注 retrain / truncated。"""

    artifact_ref: ArtifactRef
    origins: tuple[datetime, ...]
    horizons: tuple[int, ...]
    min_train_points: int = MIN_PROFILE_HISTORY
    embargo_points: int = 1
    execution_semantics: str = "retrain"


@dataclass(frozen=True)
class BacktestFrame:
    """backtest 输出：WAPE 与逐原点误差。"""

    plugin_name: str
    wape: float
    per_origin: tuple[tuple[datetime, float], ...]
    execution_semantics: str
    sample_count: int


@dataclass(frozen=True)
class ModelCard:
    """describe 输出：能力声明。"""

    name: str
    supports_incremental: bool
    supported_frequencies: tuple[str, ...]
    supported_horizons: tuple[int, ...]
    requires_exogenous: bool
    resource_requirements: ResourceSpec
    concurrency_limit: int
    determinism_guarantee: bool
    failure_policy: str
    engine: str = "native"


@runtime_checkable
class ModelPlugin(Protocol):
    """施工图纸 §5.5 四接口 + 必备声明字段。

    插件崩溃时由 worker 降级到 Naive 并告警（决策 43），故 failure_policy 必填。
    """

    supports_incremental: bool
    supported_frequencies: list[str]
    supported_horizons: list[int]
    requires_exogenous: bool
    resource_requirements: ResourceSpec
    concurrency_limit: int
    determinism_guarantee: bool
    failure_policy: str

    def fit(self, train_spec: TrainSpec, config: Mapping[str, Any]) -> ArtifactRef: ...

    def predict(self, artifact_ref: ArtifactRef, predict_spec: PredictSpec) -> PredictionFrame: ...

    def backtest(self, artifact_ref: ArtifactRef, backtest_spec: BacktestSpec) -> BacktestFrame: ...

    def describe(self) -> ModelCard: ...


__all__ = [
    "DEFAULT_HORIZONS",
    "DEFAULT_ORIGIN_COUNT",
    "EVIDENCE_CATEGORY_DEFAULT",
    "EVIDENCE_HYPOTHESIS",
    "EVIDENCE_REAL",
    "EVIDENCE_SIMULATED",
    "MIN_EVIDENCE_SAMPLES",
    "MIN_PROFILE_HISTORY",
    "VERDICT_FAIL",
    "VERDICT_INSUFFICIENT",
    "VERDICT_PASS",
    "ArtifactRef",
    "BacktestFrame",
    "BacktestSpec",
    "ModelCard",
    "ModelPlugin",
    "Observation",
    "PredictSpec",
    "PredictionFrame",
    "ResourceSpec",
    "ScoredPoint",
    "Series",
    "ShapInput",
    "TrainSpec",
    "visible_observations",
]
