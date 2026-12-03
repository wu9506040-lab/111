"""S-PIPE-T06 / A22 + A30：证据化推送卡（第 7 步客户第 2 次点击前）。

权威源：8步流水线-设计.md §2 接口 10、§3.1、SDD规格-8步流水线.md A22/A23/A30、
需求评估-8步流水线-产品视角.md §1.2「一句话推送的措辞评估」与 §4.2。

措辞纪律：
- 只说「系统认为」，因果词（导致 / 造成）经 T03 ``assert_no_causal_language``
  物理拦截；三态结论仍是观察性证据，证据等级封顶「品类默认」；
- ``-X.X%`` 是样本外 WAPE 改善，不是金额、不承诺省钱；
- 三道稳健性摘要 + 证据等级齐全，让「同意」有依据；
- 提问只请客户补业务语义，不让客户替统计结论背书；
- 界面与返回值明示责任边界（A30）。

推送区准入：只有 T05 四态准入结果 ``启用`` 的因子可建卡；观察 / 限子群 / 拒绝
一律不进推送区、不占客户决策位。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Final

from backend.app.core.guards.evidence import (
    EVIDENCE_HYPOTHESIS,
    VALID_GRADES,
    validate_evidence_grade,
)
from backend.app.services.pipeline.impact.impact_service import assert_no_causal_language
from backend.app.services.pipeline.shared.errors import (
    PIPE_GATE_NOT_PASSED,
    PIPE_KNOWN_AT_ASSERT,
    PipelineError,
)
from backend.app.services.pipeline.shared.known_at_assert import assert_known_at_batch
from backend.app.services.pipeline.shared.state_machine import (
    ADMISSION_ENABLED,
    FOUR_ADMISSIONS,
    LIFE_PENDING,
)

# 业务语义提问：请客户补系统看不到的信息，不是让客户为统计结论背书。
BUSINESS_SEMANTIC_QUESTION: Final[str] = (
    "这个因子在业务上是真实需求驱动，还是人为压货/一次性活动？若属后者请点暂不启用。"
)

# 责任边界（A30）：同意仅作启用决策，前置验证已由系统完成。
RESPONSIBILITY_BOUNDARY: Final[str] = (
    "责任边界：系统已完成入场券 12 项、12 原点回测与三道稳健性检验；"
    "您的同意仅作启用决策，不为统计正确性背书。"
)

WAPE_DISCLAIMER: Final[str] = (
    "其中 -X.X% 为样本外 WAPE 改善，不是金额、不承诺省钱。"
)

HYPOTHESIS_NOTICE: Final[str] = "人工假设 / 模拟因子：不建议启用，默认不可直接同意。"

GATE_NAMES: Final[tuple[str, str, str]] = ("分时段", "分群", "留出集")

_PUSH_CARDS: list[dict[str, object]] = []


@dataclass(frozen=True)
class Prerequisites:
    """A30 三项前置验证：客户点同意前系统必须已全部完成（服务端事实）。"""

    admission_ticket_12: bool
    backtest_12_origins: bool
    robustness_three_gates: bool

    def all_met(self) -> bool:
        return (
            self.admission_ticket_12
            and self.backtest_12_origins
            and self.robustness_three_gates
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "入场券12项": self.admission_ticket_12,
            "12原点回测": self.backtest_12_origins,
            "三道稳健性": self.robustness_three_gates,
        }


@dataclass(frozen=True)
class RobustnessSummary:
    """第 6 步三道稳健性摘要（只留三态结论，不带效应量业务数值）。"""

    time: str
    group: str
    holdout: str

    def as_text(self) -> str:
        parts = (self.time, self.group, self.holdout)
        return "三道稳健性检验：" + " / ".join(
            f"{name}{verdict}" for name, verdict in zip(GATE_NAMES, parts, strict=True)
        )

    def as_dict(self) -> dict[str, object]:
        return {"分时段": self.time, "分群": self.group, "留出集": self.holdout}


@dataclass(frozen=True)
class PushCardInput:
    """建卡输入：四态准入 + 五项证据要素 + 三时间字段，全部由服务端聚合。"""

    tenant_id: str
    feature_id: str
    version: str
    factor_name: str
    group_name: str
    as_of: datetime
    known_at: datetime
    occurred_at: datetime
    wape_improvement_pct: float
    evidence_grade: str
    robustness: RobustnessSummary
    admission_state: str
    evidence_ref: str | None = None
    simulated: bool = False
    lifecycle_state: str = LIFE_PENDING
    prerequisites: Prerequisites | None = None


@dataclass(frozen=True)
class PushCard:
    """证据化推送卡：一句话话术 + 四项证据要素 + 两个决策要素。"""

    tenant_id: str
    feature_id: str
    version: str
    factor_name: str
    group_name: str
    as_of: datetime
    narrative: str
    wape_improvement_pct: float
    evidence_grade: str
    evidence_ref: str | None
    robustness: RobustnessSummary
    admission_state: str
    lifecycle_state: str
    recommended: bool
    can_directly_agree: bool
    business_semantic_question: str
    responsibility_boundary: str
    prerequisites: Prerequisites

    def as_dict(self) -> dict[str, object]:
        return {
            "tenant_id": self.tenant_id,
            "feature_id": self.feature_id,
            "version": self.version,
            "factor_name": self.factor_name,
            "group_name": self.group_name,
            "as_of": self.as_of.isoformat(),
            "narrative": self.narrative,
            "wape_improvement_pct": self.wape_improvement_pct,
            "wape_text": f"-{self.wape_improvement_pct:.1f}%",
            "evidence_grade": self.evidence_grade,
            "evidence_ref": self.evidence_ref,
            "robustness": self.robustness.as_dict(),
            "admission_state": self.admission_state,
            "lifecycle_state": self.lifecycle_state,
            "recommended": self.recommended,
            "can_directly_agree": self.can_directly_agree,
            "business_semantic_question": self.business_semantic_question,
            "responsibility_boundary": self.responsibility_boundary,
            "wape_disclaimer": WAPE_DISCLAIMER,
            "prerequisites": self.prerequisites.as_dict(),
        }


def eligible_for_push(admission_state: str) -> bool:
    """只有 T05 四态准入 ``启用`` 进推送区；其余三态零推送、零决策位。"""
    return admission_state == ADMISSION_ENABLED


def build_push_card(inp: PushCardInput) -> PushCard:
    """构造一张证据化推送卡；任一证据要素缺失或措辞违规即整卡拒绝。"""
    if inp.admission_state not in FOUR_ADMISSIONS:
        raise PipelineError(PIPE_GATE_NOT_PASSED, f"非法四态准入值 {inp.admission_state!r}")
    if not eligible_for_push(inp.admission_state):
        raise PipelineError(
            PIPE_GATE_NOT_PASSED,
            f"四态准入={inp.admission_state}，不进推送区（观察/限子群/拒绝不占决策位）",
        )
    if inp.lifecycle_state != LIFE_PENDING:
        raise PipelineError(
            PIPE_GATE_NOT_PASSED,
            f"生命周期状态 {inp.lifecycle_state!r} 不是「待确认」，不得进推送区",
        )
    if not inp.factor_name.strip() or not inp.group_name.strip():
        raise PipelineError(PIPE_GATE_NOT_PASSED, "因子名与群名为必填，不为空")
    if inp.wape_improvement_pct <= 0:
        raise PipelineError(
            PIPE_GATE_NOT_PASSED, "样本外 WAPE 改善必须为正数，以 -X.X% 表达改善"
        )
    for field, value in (
        ("as_of", inp.as_of),
        ("known_at", inp.known_at),
        ("occurred_at", inp.occurred_at),
    ):
        if not isinstance(value, datetime) or value.tzinfo is None:
            raise PipelineError(PIPE_KNOWN_AT_ASSERT, f"{field} 必填且为 aware datetime")
    assert_known_at_batch(
        (
            {
                "ref": inp.feature_id,
                "known_at": inp.known_at,
                "occurred_at": inp.occurred_at,
            },
        ),
        as_of=inp.as_of,
        origin=inp.as_of,
    )

    validate_evidence_grade(inp.evidence_grade, inp.evidence_ref)
    if any(
        not isinstance(verdict, str) or not verdict.strip()
        for verdict in (inp.robustness.time, inp.robustness.group, inp.robustness.holdout)
    ):
        raise PipelineError(PIPE_GATE_NOT_PASSED, "三道稳健性摘要缺一，不建推送卡")

    three_gate_text = inp.robustness.as_text()
    narrative = (
        f"系统认为「{inp.factor_name}」对「{inp.group_name}」有帮助，"
        f"回测 -{inp.wape_improvement_pct:.1f}%（样本外·WAPE），"
        f"证据等级 {inp.evidence_grade}，{three_gate_text}。"
        + BUSINESS_SEMANTIC_QUESTION
    )
    # 因果词物理拦截（复用 T03 唯一实现）；话术与全部证据文本都过闸。
    assert_no_causal_language(
        narrative,
        inp.factor_name,
        inp.group_name,
        three_gate_text,
        inp.evidence_grade,
    )

    not_recommended = inp.simulated or inp.evidence_grade == EVIDENCE_HYPOTHESIS
    if not_recommended:
        narrative += HYPOTHESIS_NOTICE

    return PushCard(
        tenant_id=inp.tenant_id,
        feature_id=inp.feature_id,
        version=inp.version,
        factor_name=inp.factor_name,
        group_name=inp.group_name,
        as_of=inp.as_of,
        narrative=narrative,
        wape_improvement_pct=inp.wape_improvement_pct,
        evidence_grade=inp.evidence_grade,
        evidence_ref=inp.evidence_ref,
        robustness=inp.robustness,
        admission_state=inp.admission_state,
        lifecycle_state=inp.lifecycle_state,
        recommended=not not_recommended,
        can_directly_agree=not not_recommended,
        business_semantic_question=BUSINESS_SEMANTIC_QUESTION,
        responsibility_boundary=RESPONSIBILITY_BOUNDARY,
        prerequisites=inp.prerequisites or Prerequisites(False, False, False),
    )


def register_push_card(card: PushCard) -> str:
    """推送区登记：append-only，只登记 ``启用`` 卡；返回定位键。"""
    if not eligible_for_push(card.admission_state):
        raise PipelineError(PIPE_GATE_NOT_PASSED, "非启用准入态不得登记进推送区")
    key = f"{card.tenant_id}|{card.feature_id}|{card.version}"
    _PUSH_CARDS.append({**card.as_dict(), "_key": key, "_card": card})
    return key


def get_push_card(tenant_id: str, feature_id: str, version: str) -> PushCard | None:
    """查推送区：服务端权威来源，客户不能自带四态结论来确认。"""
    key = f"{tenant_id}|{feature_id}|{version}"
    for row in reversed(_PUSH_CARDS):
        if row["_key"] == key:
            card = row["_card"]
            return card if isinstance(card, PushCard) else None
    return None


def get_push_cards(tenant_id: str | None = None) -> tuple[dict[str, object], ...]:
    """推送区只读快照（系统生成、逐条待确认）：不弹窗、不自动替客户同意。"""
    return tuple(
        {key: value for key, value in row.items() if not key.startswith("_")}
        for row in _PUSH_CARDS
        if tenant_id is None or row["tenant_id"] == tenant_id
    )


def clear_push_cards() -> None:
    """仅供测试隔离；生产代码不得调用（推送区登记只追加）。"""
    _PUSH_CARDS.clear()


__all__ = [
    "BUSINESS_SEMANTIC_QUESTION",
    "RESPONSIBILITY_BOUNDARY",
    "WAPE_DISCLAIMER",
    "HYPOTHESIS_NOTICE",
    "GATE_NAMES",
    "VALID_GRADES",
    "Prerequisites",
    "RobustnessSummary",
    "PushCardInput",
    "PushCard",
    "eligible_for_push",
    "build_push_card",
    "register_push_card",
    "get_push_card",
    "get_push_cards",
    "clear_push_cards",
]
