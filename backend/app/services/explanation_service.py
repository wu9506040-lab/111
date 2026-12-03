"""SDD-T04-SPEC-E1..E4：解释服务——与预测同批次构造四层解释（不独立导航 / 不另起请求）。

权威源：施工图纸 §6.6 决策 54（解释与预测同批次事务写入，绑 model_version+snapshot_id）、
技术架构方案 §12.3（四层解释随 forecast detail 一次返回）、架构与编码约定 §3.3。

边界：本服务只编排内核纯函数；持久化通过注入的 `persist` 回调由调用方放进
同一数据库事务，本模块不写 SQL、不算 ROI、不出净损益排名。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from backend.app.core.explanation.counterfactual import Counterfactual, build_counterfactual
from backend.app.core.explanation.error_diagnosis import Diagnosis, diagnose_errors
from backend.app.core.explanation.four_layers import build_four_layers
from backend.app.core.guards.evidence import EVIDENCE_SIMULATED
from backend.app.core.temporal.knowledge_time import require_aware
from backend.app.plugins.models.base import ShapInput

PersistHook = Callable[[dict[str, object]], None]


@dataclass(frozen=True)
class ExplanationBundle:
    """一次拿全的解释包：四层 + 证据等级 + frozen_at + 同批次外键。"""

    run_id: str
    model_version: str
    snapshot_id: str
    as_of: str
    explanation: dict[str, object]
    evidence_level: str
    engine: str
    frozen_at: str
    evidence_grade: str = EVIDENCE_SIMULATED

    def as_dict(self) -> dict[str, object]:
        """供 forecast detail 聚合：调用方直接塞进 data.explanation。"""
        return {
            "run_id": self.run_id,
            "model_version": self.model_version,
            "snapshot_id": self.snapshot_id,
            "as_of": self.as_of,
            "explanation": self.explanation,
            "evidence_level": self.evidence_level,
            "engine": self.engine,
            "frozen_at": self.frozen_at,
            "evidence_grade": self.evidence_grade,
        }


def _parse_as_of(value: object) -> datetime:
    """detail 里的 as_of 是 ISO 字符串；必须 aware，缺 / naive 一律拒绝。"""
    if isinstance(value, datetime):
        return require_aware(value, field="as_of")
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return require_aware(parsed, field="as_of")
    raise ValueError("as_of 必填且必须为 aware datetime（不得为空或缺省）")


def _point_of(forecast: Mapping[str, object]) -> float | None:
    """从编排结果取首个预测点；证据不足时 point=None，恒等式不硬填数字。"""
    points = forecast.get("points")
    if not isinstance(points, Sequence) or not points:
        return None
    first = points[0]
    if not isinstance(first, Mapping):
        return None
    raw = first.get("point")
    return float(raw) if isinstance(raw, (int, float)) and not isinstance(raw, bool) else None


def _items_of(forecast: Mapping[str, object], key: str) -> Sequence[Mapping[str, object]]:
    """从 forecast detail 中安全取出映射列表；结构不符视为空而不是崩溃。"""
    value = forecast.get(key)
    if not isinstance(value, Sequence):
        return ()
    return tuple(item for item in value if isinstance(item, Mapping))


class ExplanationService:
    """解释编排器：build 为纯构造；build_and_persist 才允许落库。"""

    def __init__(self, persist: PersistHook | None = None) -> None:
        self._persist = persist

    def build(
        self,
        forecast: Mapping[str, object],
        *,
        model_version: str,
        snapshot_id: str,
        frozen_at: str,
        components: Mapping[str, float | None] | None = None,
        shap_input: ShapInput | None = None,
        model: object | None = None,
        counterfactual: Counterfactual | None = None,
    ) -> ExplanationBundle:
        """用同一 forecast_run 构造四层解释；frozen_at 由调用方事务时钟提供。"""
        if not model_version or not snapshot_id:
            raise ValueError("model_version / snapshot_id 必填：禁止冻结到未运行的模型")
        if not frozen_at:
            raise ValueError("frozen_at 必填：解释必须与预测同批次冻结")

        as_of = _parse_as_of(forecast.get("as_of"))
        run_id = str(forecast.get("run_id", ""))
        if not run_id:
            raise ValueError("run_id 必填：解释区绑定同一 forecast_run")

        names: Sequence[str] = ()
        matrix: Sequence[Sequence[float]] = ()
        if shap_input is not None:
            names = shap_input.feature_names
            matrix = shap_input.matrix
        else:
            inputs = _items_of(forecast, "shap_inputs")
            if inputs:
                raw_names = inputs[0].get("feature_names")
                raw_matrix = inputs[0].get("matrix")
                if isinstance(raw_names, Sequence) and not isinstance(raw_names, str):
                    names = tuple(str(name) for name in raw_names)
                if isinstance(raw_matrix, Sequence):
                    matrix = tuple(
                        tuple(float(v) for v in row)
                        for row in raw_matrix
                        if isinstance(row, Sequence)
                    )

        cf = counterfactual or build_counterfactual(
            "如果关键事件未发生本来会是多少", identified=False
        )
        layers = build_four_layers(
            run_id=run_id,
            as_of=as_of,
            model_version=model_version,
            snapshot_id=snapshot_id,
            point=_point_of(forecast),
            components=components or {},
            feature_names=names,
            matrix=matrix,
            events=_items_of(forecast, "events"),
            counterfactual=cf,
            frozen_at=frozen_at,
            model=model,
        )
        data = layers.as_dict()
        return ExplanationBundle(
            run_id=run_id,
            model_version=model_version,
            snapshot_id=snapshot_id,
            as_of=as_of.isoformat(),
            explanation=data,
            evidence_level=str(data["evidence_level"]),
            engine=str(data["engine"]),
            frozen_at=frozen_at,
        )

    def build_and_persist(self, bundle: ExplanationBundle) -> ExplanationBundle:
        """与预测同批次事务写入：调用方负责把本调用包在事务里。"""
        if self._persist is None:
            raise RuntimeError("未注入 persist 回调，禁止静默跳过解释落库")
        self._persist(bundle.as_dict())
        return bundle

    @staticmethod
    def diagnose(
        signals: Mapping[str, float | bool], *, sample_n: int, scope: str = "全体"
    ) -> tuple[Diagnosis, ...]:
        """F20 误差诊断五分类复用内核；样本不足强制证据不足。"""
        return diagnose_errors(signals, sample_n=sample_n, scope=scope)


__all__ = ["ExplanationBundle", "ExplanationService"]
