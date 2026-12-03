"""SDD-T04-SPEC-W8 / VERIFY-07/08/09：回测评估服务（评估协议冻结 + 显著性 + 误差诊断）。

权威源：施工图纸 §6.1（10 项评估协议创建即冻结）、§6.2（12 滚动原点）、
§6.3（指标五要素）、§6.4/§6.5（效应量 + 配对 bootstrap CI + 多重比较）、
§6.7.2（n<400 强制证据不足）、§6.9（误差诊断五分类）、技术架构方案 §4.9（W8）。

本服务不写 SQL、不算 ROI、不出净损益排名；只输出可复算的评估结论。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from backend.app.core.explanation.error_diagnosis import Diagnosis, diagnose_errors
from backend.app.core.guards.promote import (
    INSUFFICIENT_SAMPLE_GATE,
    MIN_SAMPLE_N,
    PromoteError,
)
from backend.app.core.temporal.knowledge_time import require_aware
from backend.app.core.guards.evidence import EVIDENCE_SIMULATED

EvaluationVerdict = Literal["通过", "不通过", "证据不足"]

VERDICT_PASS: EvaluationVerdict = "通过"
VERDICT_FAIL: EvaluationVerdict = "不通过"
VERDICT_INSUFFICIENT: EvaluationVerdict = "证据不足"
DEFAULT_ORIGIN_COUNT = 12
METRIC_ELEMENTS: tuple[str, ...] = (
    "sample_size",
    "zero_rate",
    "time_window",
    "aggregation",
    "algorithm_version",
)

class ProtocolError(ValueError):
    """评估协议未冻结 / 协议不一致；错误码取权威表。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class EvaluationProtocol:
    """§6.1 十项必备要素；缺一不可冻结，冻结后内容不变。"""

    origin_rule: str
    horizons: tuple[int, ...]
    train_visibility: str
    known_at_filter: str
    window_strategy: str
    target_basis: str
    missing_policy: str
    metric_weights: str
    ci_method: str
    release_gate: str
    origin_count: int = DEFAULT_ORIGIN_COUNT

    def as_dict(self) -> dict[str, object]:
        """按固定字段顺序输出，作为哈希规范化输入。"""
        return {
            "origin_rule": self.origin_rule,
            "horizons": list(self.horizons),
            "train_visibility": self.train_visibility,
            "known_at_filter": self.known_at_filter,
            "window_strategy": self.window_strategy,
            "target_basis": self.target_basis,
            "missing_policy": self.missing_policy,
            "metric_weights": self.metric_weights,
            "ci_method": self.ci_method,
            "release_gate": self.release_gate,
            "origin_count": self.origin_count,
        }

    def is_complete(self) -> bool:
        """十项非空、期限非空、原点数为 12（§6.2 冻结值）。"""
        values = self.as_dict()
        return (
            all(bool(str(value)) for key, value in values.items() if key != "horizons")
            and bool(self.horizons)
            and self.origin_count == DEFAULT_ORIGIN_COUNT
        )

    def freeze(self) -> FrozenProtocol:
        """创建即冻结：规范化 JSON 的 SHA-256 即协议身份，任何修改都会改变它。"""
        if not self.is_complete():
            raise ProtocolError("FORBIDDEN", "评估协议 10 项未齐全或原点数不是 12，拒绝冻结")
        canonical = json.dumps(self.as_dict(), sort_keys=True, ensure_ascii=False)
        return FrozenProtocol(
            protocol_id=hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16],
            digest=hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
            canonical=canonical,
            frozen=True,
        )


@dataclass(frozen=True)
class FrozenProtocol:
    """冻结协议快照：append-only，任何重跑必须提供同一 canonical。"""

    protocol_id: str
    digest: str
    canonical: str
    frozen: bool = True

    def assert_same(self, observed: Mapping[str, object]) -> None:
        """重跑时核对协议快照；不一致即拦截（决策 48 / 决策 50）。"""
        canonical = json.dumps(dict(observed), sort_keys=True, ensure_ascii=False)
        if canonical != self.canonical:
            raise ProtocolError(
                "FORBIDDEN",
                "评估协议与冻结快照不一致：修改须生成新版本并重跑（决策 48）",
            )


@dataclass(frozen=True)
class EvaluationResult:
    """评估结果：三态 + 效应量 + CI + α_family + 指标五要素 + 误差诊断。"""

    as_of: str
    protocol_id: str
    origin_count: int
    verdict: EvaluationVerdict
    coverage: float | None
    effect_size_pp: float | None
    ci: tuple[float, float] | None
    alpha_family: float
    significance_note: str
    metrics: tuple[dict[str, object], ...]
    diagnoses: tuple[Diagnosis, ...]
    evidence_grade: str = EVIDENCE_SIMULATED

    def as_dict(self) -> dict[str, object]:
        """一次拿全的评估结论；不含 ROI / 净损益字段。"""
        return {
            "as_of": self.as_of,
            "protocol_id": self.protocol_id,
            "origin_count": self.origin_count,
            "verdict": self.verdict,
            "coverage": self.coverage,
            "effect_size_pp": self.effect_size_pp,
            "ci": list(self.ci) if self.ci is not None else None,
            "alpha_family": self.alpha_family,
            "significance_note": self.significance_note,
            "metrics": list(self.metrics),
            "diagnoses": [item.as_dict() for item in self.diagnoses],
            "evidence_grade": self.evidence_grade,
        }


class BacktestService:
    """滚动回测评估编排器：协议冻结 → 样本门槛 → 显著性 → 误差诊断。"""

    def evaluate(
        self,
        protocol: FrozenProtocol,
        backtest: Mapping[str, object],
        *,
        as_of: datetime,
        sample_n: int,
        n_comparisons: int,
        coverage: float | None,
        effect_size_pp: float | None,
        ci: tuple[float, float] | None,
        metrics: Sequence[Mapping[str, object]] = (),
        error_signals: Mapping[str, float | bool] | None = None,
    ) -> EvaluationResult:
        """按冻结协议判三态；CI 跨 0 写"无显著证据"，不报下降了多少。"""
        as_of = require_aware(as_of, field="as_of")
        if not protocol.frozen:
            raise ProtocolError("FORBIDDEN", "评估协议未冻结，禁止评估")
        if n_comparisons <= 0:
            raise ProtocolError(
                "FORBIDDEN", "n_comparisons 必须记录，α_family = 0.05/n"
            )
        raw_origins = backtest.get("origin_count")
        origin_count = (
            raw_origins
            if isinstance(raw_origins, int) and not isinstance(raw_origins, bool)
            else 0
        )
        protocol.assert_same(
            {
                **{
                    key: value
                    for key, value in json.loads(protocol.canonical).items()
                    if key != "origin_count"
                },
                "origin_count": origin_count,
            }
        )
        alpha_family = 0.05 / n_comparisons
        checked_metrics = tuple(self._check_metric(item) for item in metrics)

        if sample_n < MIN_SAMPLE_N:
            raise PromoteError(
                INSUFFICIENT_SAMPLE_GATE,
                f"样本 {sample_n} < {MIN_SAMPLE_N}：coverage=None，判证据不足",
                ("INSUFFICIENT_SAMPLE",),
            )

        if effect_size_pp is None or ci is None or ci[0] <= 0:
            verdict: EvaluationVerdict = VERDICT_INSUFFICIENT
            significance_note = "无显著证据（CI 跨 0 或效应量缺失）"
        else:
            verdict = VERDICT_PASS if effect_size_pp >= 1.0 else VERDICT_FAIL
            significance_note = "配对 bootstrap 95% CI 下界 > 0，效应量达阈值"

        diagnoses = diagnose_errors(
            error_signals or {}, sample_n=sample_n, scope="回测总体"
        )
        return EvaluationResult(
            as_of=as_of.isoformat(),
            protocol_id=protocol.protocol_id,
            origin_count=origin_count,
            verdict=verdict,
            coverage=coverage,
            effect_size_pp=effect_size_pp,
            ci=ci,
            alpha_family=alpha_family,
            significance_note=significance_note,
            metrics=checked_metrics,
            diagnoses=diagnoses,
        )

    @staticmethod
    def _check_metric(metric: Mapping[str, object]) -> dict[str, object]:
        """指标五要素缺一不显示（§6.3），缺一即拒绝输出。"""
        missing = [name for name in METRIC_ELEMENTS if name not in metric]
        if missing:
            raise ProtocolError(
                "FORBIDDEN", f"指标缺五要素：{', '.join(missing)}，禁止显示"
            )
        return dict(metric)


__all__ = [
    "DEFAULT_ORIGIN_COUNT",
    "METRIC_ELEMENTS",
    "MIN_SAMPLE_N",
    "BacktestService",
    "EvaluationProtocol",
    "EvaluationResult",
    "FrozenProtocol",
    "ProtocolError",
]
