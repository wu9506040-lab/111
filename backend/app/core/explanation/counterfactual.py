"""SDD-T04-SPEC-E4 / VERIFY-08：第 4 层反事实标注。

权威源：施工图纸 §6.6 决策 55（无条件返回"证据不足 / 情景假设"，不给数字）、
§6.8（无识别条件禁止输出单一数字）、技术架构方案 §4.6（反事实不给数字）。

有明确识别条件（对照实验或书面识别假设）时只给情景区间 + 证据等级，
不给点估计；无条件时 `interval=None`、界面不预留数字位。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from backend.app.core.explanation.causal_language import INSUFFICIENT_TEXT
from backend.app.core.guards.evidence import EvidenceGrade, EVIDENCE_HYPOTHESIS

CounterfactualLevel = Literal["反事实", "证据不足"]


@dataclass(frozen=True)
class Counterfactual:
    """一条反事实卡片；`has_numeric` 为 False 时前端禁止渲染任何数字位。"""

    scenario: str
    answer: str
    evidence_level: CounterfactualLevel
    evidence_grade: EvidenceGrade | Literal["证据不足"]
    interval: tuple[float, float] | None
    has_numeric: bool
    note: str

    def as_dict(self) -> dict[str, object]:
        """转成 API 友好的纯数据；区间为 None 时不输出数字位。"""
        return {
            "scenario": self.scenario,
            "answer": self.answer,
            "evidence_level": self.evidence_level,
            "evidence_grade": self.evidence_grade,
            "interval": list(self.interval) if self.interval is not None else None,
            "has_numeric": self.has_numeric,
            "note": self.note,
        }


def build_counterfactual(
    scenario: str,
    *,
    identified: bool = False,
    interval: tuple[float, float] | None = None,
    evidence_grade: EvidenceGrade = EVIDENCE_HYPOTHESIS,
) -> Counterfactual:
    """构造第 4 层：无识别条件则硬性"证据不足"，忽略任何传入区间。"""
    if not identified or interval is None:
        return Counterfactual(
            scenario=scenario,
            answer=INSUFFICIENT_TEXT,
            evidence_level="证据不足",
            evidence_grade="证据不足",
            interval=None,
            has_numeric=False,
            note="无条件估计；禁止把假设包装成数字（决策 55）",
        )
    low, high = float(interval[0]), float(interval[1])
    if low > high:
        raise ValueError("反事实情景区间上下界倒置")
    return Counterfactual(
        scenario=scenario,
        answer="仅在明确识别条件下成立的情景区间，不是点估计、不是预测、不是因果",
        evidence_level="反事实",
        evidence_grade=evidence_grade,
        interval=(low, high),
        has_numeric=True,
        note="情景区间不是净损益数字，不进入 ROI / 排名（W6）",
    )


__all__ = ["Counterfactual", "CounterfactualLevel", "build_counterfactual"]
