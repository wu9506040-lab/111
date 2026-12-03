"""SDD-T04-SPEC-E3 / VERIFY-09：第 3 层事件归因卡（四类事件）。

权威源：施工图纸 §6.6（观察性 / 非实验）、决策 28（模型归因，非因果）、
§9 事件可知性（归因卡携带可知时间）、§6.11（证据等级三档复用）。

事件与销量共变 ≠ 事件导致销量；缺对照组时卡片固定标"观察性（非实验）"。
事件可知时间按 T01 `knowledge_time = COALESCE(business_known_at, known_at)`
计算，晚于 as_of 的事件不进入卡片（防偷看未来）。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from backend.app.core.explanation.causal_language import (
    CAUSAL_DISCLAIMER,
    OBSERVATIONAL_DISCLAIMER,
    assert_no_causal_language,
)
from backend.app.core.guards.evidence import (
    EVIDENCE_CATEGORY_DEFAULT,
    EvidenceGrade,
    validate_evidence_grade,
)
from backend.app.core.temporal.knowledge_time import (
    is_knowledge_visible,
    knowledge_time,
)

EVENT_TYPES: tuple[str, ...] = ("促销", "节假日", "活动", "缺货")


@dataclass(frozen=True)
class EventCard:
    """事件归因卡：业务叙事 + 时间线 + 主因/次因 + 证据等级 + 免责声明。"""

    event_type: str
    timeline: tuple[dict[str, object], ...]
    primary: str
    secondary: tuple[str, ...]
    evidence_level: str
    evidence_grade: EvidenceGrade
    disclaimer: str
    known_times: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        """转成 API 友好纯数据；固定携带观察性免责声明。"""
        return {
            "event_type": self.event_type,
            "timeline": list(self.timeline),
            "primary": self.primary,
            "secondary": list(self.secondary),
            "evidence_level": self.evidence_level,
            "evidence_grade": self.evidence_grade,
            "disclaimer": self.disclaimer,
            "known_times": list(self.known_times),
            "is_observational": True,
        }


def _parse_time(value: object, field: str) -> datetime | None:
    """解析 aware datetime；事件时间缺失即视为不可知，卡片剔除该事件。"""
    if value is None:
        return None
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    elif isinstance(value, datetime):
        parsed = value
    else:
        raise ValueError(f"{field} 必须是 ISO 8601 字符串或 datetime")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field} 必须是 aware datetime")
    return parsed


def build_event_cards(
    events: Sequence[Mapping[str, object]],
    as_of: datetime,
    *,
    evidence_grade: EvidenceGrade = EVIDENCE_CATEGORY_DEFAULT,
) -> tuple[EventCard, ...]:
    """按四类事件聚合归因卡，固定标"观察性（非实验），模型归因，非因果"。

    带实证引用且引用非空时才把证据等级升到 `实证`，否则维持品类默认；
    无论何等级都不得把归因升级为因果结论。
    """
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of 必须是 aware datetime")
    buckets: dict[str, list[dict[str, object]]] = {name: [] for name in EVENT_TYPES}
    known_times: dict[str, list[str]] = {name: [] for name in EVENT_TYPES}

    for event in events:
        event_type = event.get("event_type")
        if not isinstance(event_type, str) or event_type not in EVENT_TYPES:
            continue
        known_at = _parse_time(event.get("known_at"), "known_at")
        business_known_at = _parse_time(event.get("business_known_at"), "business_known_at")
        occurred_at = _parse_time(event.get("occurred_at"), "occurred_at")
        if not is_knowledge_visible(
            business_known_at=business_known_at, known_at=known_at, as_of=as_of
        ):
            continue
        boundary = knowledge_time(business_known_at, known_at)
        if boundary is None:
            continue
        narrative = str(event.get("narrative", ""))
        assert_no_causal_language((narrative,))
        raw_ref = event.get("evidence_ref")
        ref = raw_ref if isinstance(raw_ref, (str, Mapping)) else None
        validate_evidence_grade(evidence_grade, ref)
        buckets[event_type].append(
            {
                "occurred_at": occurred_at.isoformat() if occurred_at else None,
                "known_time": boundary.isoformat(),
                "narrative": narrative,
            }
        )
        known_times[event_type].append(boundary.isoformat())

    cards: list[EventCard] = []
    for event_type in EVENT_TYPES:
        timeline = buckets[event_type]
        if not timeline:
            continue
        grade = evidence_grade
        primary = str(timeline[0]["narrative"]) or f"{event_type}事件与时间线共变"
        cards.append(
            EventCard(
                event_type=event_type,
                timeline=tuple(timeline),
                primary=primary,
                secondary=tuple(
                    str(item["narrative"]) for item in timeline[1:3] if item["narrative"]
                ),
                evidence_level=OBSERVATIONAL_DISCLAIMER,
                evidence_grade=grade,
                disclaimer=CAUSAL_DISCLAIMER,
                known_times=tuple(known_times[event_type]),
            )
        )
    return tuple(cards)


__all__ = ["EVENT_TYPES", "EventCard", "build_event_cards"]
