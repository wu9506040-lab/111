"""F04 促销增量剔除：含促销实际值 → 剥离后基线（施工图纸 §3.3 第 10 步）。

有对照组时 lift 才可标"实证"并带 evidence_ref；无对照组时只做敏感性分析，
明确标"情景假设，不可证伪"，不进验收分母（§3.3.2）。
"""

from __future__ import annotations

from backend.app.core.profiling.error_codes import (
    ACTUAL_POLLUTION_UNLABELED,
    CleaningError,
)
from backend.app.core.profiling.models import EvidenceGrade, PromoStripResult

PROMO_STRIP_RULE_VERSION = "1.0.0"


def strip_promotion(
    observed_value: float,
    *,
    discount: float,
    has_control_group: bool,
    control_group_baseline: float | None = None,
    evidence_ref: str | None = None,
    rule_version: str = PROMO_STRIP_RULE_VERSION,
) -> PromoStripResult:
    """剥离促销冲高部分，返回基线与带证据等级的 lift。

    Args:
        observed_value: 含促销的观测销售值。
        discount: 折扣率，1.0 表示未打折；只有 discount < 1 才应调用本函数。
        has_control_group: 是否存在同类促销的对照组。
        control_group_baseline: 有对照组时为同期未促销基线值。
        evidence_ref: 实证引用，标"实证"时必填。
        rule_version: 剥离规则版本。

    Raises:
        CleaningError: 折扣非法、对照组基线缺失或实证引用缺失时拒绝。
    """
    if not 0.0 < discount <= 1.0:
        raise CleaningError(
            ACTUAL_POLLUTION_UNLABELED,
            "discount 必须在 (0, 1] 内；非法折扣无法反推促销 lift",
        )
    if observed_value < 0:
        raise CleaningError(
            ACTUAL_POLLUTION_UNLABELED,
            "促销剥离不接受负值观测，负值应先在第 4 步按退货拆分",
        )

    if has_control_group:
        if control_group_baseline is None or control_group_baseline <= 0:
            raise CleaningError(
                ACTUAL_POLLUTION_UNLABELED,
                "有对照组时必须提供正的 control_group_baseline",
            )
        if not evidence_ref:
            raise CleaningError(
                ACTUAL_POLLUTION_UNLABELED,
                "对照实测 lift 标实证必须带 evidence_ref，禁止无引用实证",
            )
        lift = (observed_value - control_group_baseline) / control_group_baseline
        baseline = control_group_baseline
        grade: EvidenceGrade = "实证"
        note = "有对照组实测销售差作 lift 真值；证据等级=实证（带 evidence_ref）"
    else:
        # 无对照组：用折扣反推的假设 lift，只做敏感性分析
        lift = max(0.0, 1.0 / discount - 1.0)
        baseline = observed_value / (1.0 + lift) if lift > 0 else observed_value
        grade = "品类默认"
        note = "情景假设，不可证伪；无对照组，仅做敏感性分析，不进验收分母"

    return PromoStripResult(
        observed_value=observed_value,
        baseline_value=round(baseline, 6),
        lift=round(lift, 6),
        lift_evidence_grade=grade,
        evidence_ref=evidence_ref,
        evidence_note=note,
        has_control_group=has_control_group,
        rule_version=rule_version,
    )
