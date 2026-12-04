"""R1-T02 促销结果结构：uplift = 含促销点 − 无促销基线点，逐期限、只出点差。

权威源：《促销与新品-技术方案.md》§2.1（PromoCompareResult / UpliftPoint 字段、
`amount_field_count` 恒为 0）、《促销与新品-任务拆解.md》§R1-T02、
《促销与新品-增量PRD.md》§2.5 判据 #3/#4/#5/#6/#9。

结构内不存在 P10/P50/P90 字段、不存任何金额字段；`plain_text` 与 `disclaimer`
均经措辞门禁校验后才允许构造成功，供后端与前端共用同一组规则。

不重算模型：本模块只消费 R1-T01 `forecast_with_promo()` 的两套真实点预测，
不写死促销系数、不在包装层合成新数。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import cast

from backend.app.services.business_shared.annotation import (
    DISCLAIMER,
    AssumptionRef,
    PromoAssumption,
    assert_allowed_wording,
    build_references,
    grade_for_origin,
    render_mode_for_assumptions,
    require_five_elements,
    wording_gate_rules,
)
from backend.app.services.scenario.whatif.promo_forecast import PromoForecastResult


@dataclass(frozen=True)
class UpliftPoint:
    """单期限点差：uplift = promo_point − baseline_point，任一点缺省则不出数。"""

    horizon: int
    baseline_point: float | None
    promo_point: float | None
    uplift: float | None
    evidence_grade: str

    def as_dict(self) -> dict[str, object]:
        return {
            "horizon": self.horizon,
            "baseline_point": self.baseline_point,
            "promo_point": self.promo_point,
            "uplift": self.uplift,
            "evidence_grade": self.evidence_grade,
        }


@dataclass(frozen=True)
class PromoCompareResult:
    """基线与含促销共用一份 `base_run_ref`，多方案可横向比较。"""

    base_run_ref: str
    uplift_points: tuple[UpliftPoint, ...]
    assumptions: tuple[PromoAssumption, ...]
    references: tuple[AssumptionRef, ...]
    render_mode: str
    disclaimer: str
    plain_text: str
    amount_field_count: int = 0

    def as_dict(self) -> dict[str, object]:
        """HTTP 数据段：无任何统计分位字段、无金额字段，附门禁规则供前端复用。"""
        return {
            "base_run_ref": self.base_run_ref,
            "uplift_points": [point.as_dict() for point in self.uplift_points],
            "assumptions": [
                {
                    "discount": item.discount,
                    "activity_weeks": list(item.activity_weeks),
                    "activity_iso_weeks": list(item.activity_iso_weeks),
                    "activity_type": item.activity_type,
                    "evidence_grade": item.evidence_grade,
                    "source_ref": item.source_ref,
                }
                for item in self.assumptions
            ],
            "references": [ref.as_dict() for ref in self.references],
            "render_mode": self.render_mode,
            "disclaimer": self.disclaimer,
            "plain_text": self.plain_text,
            "wording_gate": wording_gate_rules(),
            "amount_field_count": self.amount_field_count,
        }


def iso_week_for_horizon(as_of: datetime, horizon: int) -> str:
    """相对期序 → ISO 周双写，避免跨周次口径漂移。"""
    iso = (as_of + timedelta(days=horizon)).isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def build_promo_assumption(
    *,
    discount: float,
    activity_weeks: tuple[int, ...],
    as_of: datetime,
    activity_type: str,
    origin_type: str = "客户录入",
    source_ref: str = "",
) -> PromoAssumption:
    """构造并校验五要素；来源缺省为客户录入（人工假设），不凭空给实证引用。"""
    assumption = PromoAssumption(
        discount=discount,
        activity_weeks=activity_weeks,
        activity_iso_weeks=tuple(iso_week_for_horizon(as_of, week) for week in activity_weeks),
        activity_type=activity_type,
        evidence_grade=grade_for_origin(origin_type),
        source_ref=source_ref,
        origin_type=origin_type,
    )
    require_five_elements(assumption)
    return assumption


def build_no_promo_plan(periods: int) -> tuple[dict[str, float], ...]:
    """折扣恢复 1.0 的非空计划：保持与促销方案同模型口径比较，回到基线附近。"""
    if periods < 1:
        raise ValueError("periods 必须 >= 1")
    return tuple({"discount": 1.0, "is_promo": 0.0} for _ in range(periods))


def _plain_text(points: tuple[UpliftPoint, ...]) -> str:
    """一句话白话文案：只说方向与点差，绝不带统计区间或概率措辞。"""
    active = [point.uplift for point in points if point.uplift is not None]
    if not active:
        return "当前方案未产生促销点差；" + DISCLAIMER
    peak = max(active, key=abs)
    if peak > 0:
        lead = f"这次活动预计比不促销多卖 {peak:.2f}（单位）"
    elif peak < 0:
        lead = f"这次活动预计比不促销少卖 {abs(peak):.2f}（单位）"
    else:
        lead = "这次活动与不促销的点预测持平"
    return lead + "；" + DISCLAIMER


def build_promo_compare_result(
    forecast: PromoForecastResult,
    assumptions: tuple[PromoAssumption, ...],
    references: tuple[AssumptionRef, ...] | None = None,
) -> PromoCompareResult:
    """从同一模型的基线与含促销点逐期限相减，附假设、引用与门禁文案。"""
    for item in assumptions:
        require_five_elements(item)
    refs = references if references is not None else build_references(assumptions)

    affected = {week for item in assumptions for week in item.activity_weeks}
    grade_by_week: dict[int, str] = {}
    for item in assumptions:
        for week in item.activity_weeks:
            grade_by_week[week] = item.evidence_grade

    promo_points = {
        int(cast("int", row["horizon"])): row["point"] for row in forecast.promo_curve or ()
    }
    points: list[UpliftPoint] = []
    for row in forecast.baseline_curve:
        horizon = int(cast("int", row["horizon"]))
        baseline_raw = row["point"]
        baseline = float(baseline_raw) if isinstance(baseline_raw, (int, float)) else None
        promo_raw = promo_points.get(horizon)
        promo = float(promo_raw) if isinstance(promo_raw, (int, float)) else None
        delta = promo - baseline if baseline is not None and promo is not None else None
        points.append(
            UpliftPoint(
                horizon=horizon,
                baseline_point=baseline,
                promo_point=promo,
                uplift=delta,
                evidence_grade=grade_by_week.get(horizon, "") if horizon in affected else "",
            )
        )

    plain_text = _plain_text(tuple(points))
    disclaimer = DISCLAIMER
    assert_allowed_wording(plain_text, "plain_text")
    assert_allowed_wording(disclaimer, "disclaimer")
    for ref in refs:
        assert_allowed_wording(ref.note, "references.note")

    return PromoCompareResult(
        base_run_ref=forecast.baseline.run_id,
        uplift_points=tuple(points),
        assumptions=assumptions,
        references=refs,
        render_mode=render_mode_for_assumptions(assumptions),
        disclaimer=disclaimer,
        plain_text=plain_text,
        amount_field_count=0,
    )


__all__ = [
    "PromoCompareResult",
    "UpliftPoint",
    "build_no_promo_plan",
    "build_promo_assumption",
    "build_promo_compare_result",
    "iso_week_for_horizon",
]
