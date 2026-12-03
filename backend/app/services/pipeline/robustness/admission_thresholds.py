"""S-PIPE-T05 / A31：§8.15.1 五维准入阈值（覆盖 / 增量 / 方向 / 稳定 / 显著）。

权威源：8步流水线-设计.md §8.15.1 五维阈值表、SDD规格-8步流水线.md A31、
8步流水线-任务拆解.md §4 T05。

纪律：
- 五维逐维独立留痕；每维有默认值、可配范围、判定方法与不足时处置；
- 阈值默认值随协议冻结快照，可配范围由配置中心下发，冻结后改动生成新协议版本；
- 任一维不足只按该维处置落观察 / 限子群，不因单维不足直接拒绝；
- 命中硬拦清单时跳过五维判定，由 ``admission_service`` 直接落拒绝。
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Final, Mapping

from backend.app.services.pipeline.shared.state_machine import (
    VERDICT_FAIL,
    VERDICT_INSUFFICIENT,
    VERDICT_PASS,
)

DIM_COVERAGE: Final = "覆盖率"
DIM_INCREMENT: Final = "增量"
DIM_DIRECTION: Final = "方向"
DIM_STABILITY: Final = "稳定"
DIM_SIGNIFICANCE: Final = "显著"
ADMISSION_DIMENSIONS: Final[tuple[str, ...]] = (
    DIM_COVERAGE,
    DIM_INCREMENT,
    DIM_DIRECTION,
    DIM_STABILITY,
    DIM_SIGNIFICANCE,
)

DISPOSITION_OBSERVE: Final = "观察"
DISPOSITION_LIMITED: Final = "限子群"
DEFAULT_FAMILY_ALPHA: Final = 0.05


@dataclass(frozen=True)
class ThresholdSpec:
    """单维阈值规格：默认值 / 可配范围 / 比较方式 / 不足时处置。"""

    name: str
    default: float
    min_value: float
    max_value: float
    comparator: str
    disposition: str
    evidence_note: str


THRESHOLD_SPECS: Final[Mapping[str, ThresholdSpec]] = MappingProxyType(
    {
        DIM_COVERAGE: ThresholdSpec(
            DIM_COVERAGE,
            0.60,
            0.60,
            0.90,
            "ge",
            DISPOSITION_LIMITED,
            "探查报告 coverage + 群模板群内一致性留痕",
        ),
        DIM_INCREMENT: ThresholdSpec(
            DIM_INCREMENT,
            1.0,
            0.5,
            3.0,
            "ge",
            DISPOSITION_OBSERVE,
            "回测效应量 + 留出集 CI",
        ),
        DIM_DIRECTION: ThresholdSpec(
            DIM_DIRECTION,
            0.0,
            0.0,
            0.5,
            "gt",
            DISPOSITION_OBSERVE,
            "12 原点效应符号 + lag_k 留痕",
        ),
        DIM_STABILITY: ThresholdSpec(
            DIM_STABILITY,
            0.60,
            0.60,
            0.80,
            "ge",
            DISPOSITION_LIMITED,
            "pipeline_robustness_result 三道 verdict",
        ),
        DIM_SIGNIFICANCE: ThresholdSpec(
            DIM_SIGNIFICANCE,
            0.0,
            0.0,
            0.5,
            "gt",
            DISPOSITION_OBSERVE,
            "backtest_service α_family + 配对 bootstrap CI",
        ),
    }
)


@dataclass(frozen=True)
class DimensionInput:
    """单维实测输入：``sign_consistent`` 仅方向维使用。"""

    name: str
    measured: float | None
    evidence_ref: str
    sign_consistent: bool | None = None


@dataclass(frozen=True)
class DimensionVerdict:
    """单维结论：三态 + 生效阈值 / 默认值 / 处置 / 证据引用，逐维独立留痕。"""

    name: str
    verdict: str
    passed: bool
    determinable: bool
    threshold: float
    default: float
    disposition: str | None
    evidence_ref: str
    evidence_note: str

    def as_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "verdict": self.verdict,
            "passed": self.passed,
            "determinable": self.determinable,
            "threshold": self.threshold,
            "default": self.default,
            "disposition": self.disposition,
            "evidence_ref": self.evidence_ref,
            "evidence_note": self.evidence_note,
        }


def effective_threshold(name: str, config: Mapping[str, float] | None = None) -> float:
    """取生效阈值；未知维度或越出可配范围即拒绝，不静默采用默认值。"""
    spec = THRESHOLD_SPECS.get(name)
    if spec is None:
        raise ValueError(f"未知准入维度：{name!r}")
    value = spec.default if config is None else config.get(name, spec.default)
    if not spec.min_value <= value <= spec.max_value:
        raise ValueError(
            f"维度 {name} 阈值 {value} 越出可配范围 [{spec.min_value}, {spec.max_value}]"
        )
    return value


def alpha_family(n_comparisons: int, family_alpha: float = DEFAULT_FAMILY_ALPHA) -> float:
    """§8.15.1 显著维：α_family = 0.05 / n_comparisons（family-wise α 可配 [0.01,0.10]）。"""
    if n_comparisons <= 0:
        raise ValueError("n_comparisons 必须为正整数")
    if not 0.01 <= family_alpha <= 0.10:
        raise ValueError(f"family-wise α {family_alpha} 越出可配范围 [0.01, 0.10]")
    return family_alpha / n_comparisons


def evaluate_dimension(
    inp: DimensionInput, config: Mapping[str, float] | None = None
) -> DimensionVerdict:
    """单维判据：不可判定→证据不足；达标→通过；边界按比较符判定；不足→不通过。"""
    spec = THRESHOLD_SPECS[inp.name]
    threshold = effective_threshold(inp.name, config)
    missing_sign = inp.name == DIM_DIRECTION and inp.sign_consistent is None

    if inp.measured is None or missing_sign:
        return DimensionVerdict(
            name=inp.name,
            verdict=VERDICT_INSUFFICIENT,
            passed=False,
            determinable=False,
            threshold=threshold,
            default=spec.default,
            disposition=spec.disposition,
            evidence_ref=inp.evidence_ref,
            evidence_note=spec.evidence_note,
        )

    measured = float(inp.measured)
    passed = (
        measured >= threshold if spec.comparator == "ge" else measured > threshold
    )
    if inp.name == DIM_DIRECTION and inp.sign_consistent is not True:
        passed = False
    verdict = VERDICT_PASS if passed else VERDICT_FAIL
    return DimensionVerdict(
        name=inp.name,
        verdict=verdict,
        passed=passed,
        determinable=True,
        threshold=threshold,
        default=spec.default,
        disposition=None if passed else spec.disposition,
        evidence_ref=inp.evidence_ref,
        evidence_note=spec.evidence_note,
    )


def evaluate_all_dimensions(
    inputs: tuple[DimensionInput, ...], config: Mapping[str, float] | None = None
) -> tuple[DimensionVerdict, ...]:
    """五维逐维独立判定；顺序与 ADMISSION_DIMENSIONS 一致，缺维按不可判定留痕。"""
    by_name = {item.name: item for item in inputs}
    result: list[DimensionVerdict] = []
    for name in ADMISSION_DIMENSIONS:
        item = by_name.get(name)
        if item is None:
            item = DimensionInput(name=name, measured=None, evidence_ref="")
        result.append(evaluate_dimension(item, config))
    return tuple(result)


def all_passed(dimensions: tuple[DimensionVerdict, ...]) -> bool:
    """五维全达标：缺任一维或任一维未通过均不算达标。"""
    return len(dimensions) == len(ADMISSION_DIMENSIONS) and all(
        item.passed for item in dimensions
    )


__all__ = [
    "DIM_COVERAGE",
    "DIM_INCREMENT",
    "DIM_DIRECTION",
    "DIM_STABILITY",
    "DIM_SIGNIFICANCE",
    "ADMISSION_DIMENSIONS",
    "DISPOSITION_OBSERVE",
    "DISPOSITION_LIMITED",
    "DEFAULT_FAMILY_ALPHA",
    "ThresholdSpec",
    "THRESHOLD_SPECS",
    "DimensionInput",
    "DimensionVerdict",
    "effective_threshold",
    "alpha_family",
    "evaluate_dimension",
    "evaluate_all_dimensions",
    "all_passed",
]
