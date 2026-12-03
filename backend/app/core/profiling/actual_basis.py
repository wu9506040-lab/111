"""W9 三口径同屏聚合与 fail-closed 校验（施工图纸 §7.4 / 决策 65）。

严格 / 还原 / 全量三栏一次拿全，缺一栏整卡不渲染；后端返回 422，
错误码取 §11.1.2 权威表，不自造。
"""

from __future__ import annotations

from backend.app.core.profiling.error_codes import (
    ACTUAL_BASIS_INCOMPLETE,
    ACTUAL_ERROR_INTERVAL_MISSING,
    ACTUAL_POLLUTION_UNLABELED,
    CleaningError,
)
from backend.app.core.profiling.models import (
    ActualBasisResult,
    ActualBasisTriple,
    RuleVersions,
    Verdict,
)


def assert_triple_complete(triple: ActualBasisTriple | None) -> None:
    """三栏齐全 + 还原区间 + 全量污染标注，缺一即拒绝（fail-closed）。"""
    if triple is None:
        raise CleaningError(ACTUAL_BASIS_INCOMPLETE, "三口径未构造，拒绝输出单栏")
    for name in ("strict", "restored", "full"):
        if getattr(triple, name) is None:
            raise CleaningError(ACTUAL_BASIS_INCOMPLETE, f"三口径缺栏：{name}")
    if triple.strict.coverage_rate is None:
        raise CleaningError(ACTUAL_BASIS_INCOMPLETE, "严格口径缺覆盖率标注")
    if triple.restored.error_interval is None:
        raise CleaningError(ACTUAL_ERROR_INTERVAL_MISSING, "还原口径缺误差区间")
    if triple.full.pollution_rate is None:
        raise CleaningError(ACTUAL_POLLUTION_UNLABELED, "全量口径缺污染标注")


def build_triple(
    *,
    strict_value: float | None,
    strict_coverage_rate: float | None,
    strict_n_points: int,
    restored_value: float | None,
    restored_interval: tuple[float, float] | None,
    restored_rule_version: str,
    restored_n_points: int,
    full_value: float | None,
    full_pollution_rate: float | None,
    full_pollution_codes: list[str],
    full_n_points: int,
    rule_versions: RuleVersions,
    strict_verdict: Verdict | None = None,
    restored_verdict: Verdict | None = None,
    full_verdict: Verdict | None = None,
) -> ActualBasisTriple:
    """一次构造三口径结果；缺任一栏的输入直接抛权威错误码。"""
    if (
        strict_value is None
        or strict_coverage_rate is None
        or restored_value is None
        or restored_interval is None
        or full_value is None
        or full_pollution_rate is None
    ):
        raise CleaningError(
            ACTUAL_BASIS_INCOMPLETE,
            "三口径缺栏（strict/restored/full 的值、覆盖率、区间或污染标注）；只报一套不予渲染",
        )

    strict = ActualBasisResult(
        value=strict_value,
        verdict=strict_verdict
        or ("通过" if strict_coverage_rate >= 0.8 else "证据不足"),
        n_points=strict_n_points,
        coverage_rate=strict_coverage_rate,
        note="纯净实测日；覆盖率 <80% 标注代表性不足",
    )
    restored = ActualBasisResult(
        value=restored_value,
        verdict=restored_verdict or "通过",
        n_points=restored_n_points,
        error_interval=restored_interval,
        rule_version=restored_rule_version,
        note="还原口径只给敏感性区间，永不标实证；不可单独作为上线证据",
    )
    full = ActualBasisResult(
        value=full_value,
        verdict=full_verdict or ("证据不足" if full_pollution_codes else "通过"),
        n_points=full_n_points,
        pollution_rate=full_pollution_rate,
        pollution_codes=list(full_pollution_codes),
        note="原始观测含污染，标注污染项与污染率；不得直接当真实需求",
    )
    triple = ActualBasisTriple(
        strict=strict,
        restored=restored,
        full=full,
        actual_rule_versions=rule_versions,
    )
    assert_triple_complete(triple)
    return triple
