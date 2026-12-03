"""SDD-M2-AI-SPEC-§10.7：四场景生成规则与统一幂等键（纯函数）。

权威源：施工图纸 §10.7.2–10.7.6（触发/幂等/无结果表现）、
§10.8.2 结构化输出协议、§10.8.3 证据不足处理、§10.11 T12。
三种触发共用一套幂等键与建议箱唯一约束（决策 92）。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Final, Literal

from backend.app.core.ai.red_lines import (
    PAYLOAD_SCHEMA_VIOLATION,
    AIError,
    validate_payload_schema,
)


class Scenario(str, Enum):
    """§10.1 四项能力枚举。"""

    EVENT_EXTRACT = "EVENT_EXTRACT"
    FACTOR_CANDIDATE = "FACTOR_CANDIDATE"
    ATTRIBUTION_DRAFT = "ATTRIBUTION_DRAFT"
    DIAGNOSIS_CANDIDATE = "DIAGNOSIS_CANDIDATE"


TriggerKind = Literal["SCHEDULED", "EVENT", "MANUAL"]


@dataclass(frozen=True)
class TriggerEvent:
    """§10.7.1 四种触发统一产出。"""

    scenario: Scenario
    as_of: datetime
    scope: str
    actor: str
    trigger_kind: TriggerKind


@dataclass(frozen=True)
class ScenarioRule:
    """场景专属规则：幂等分量 + 必填 payload 节 + 证据不足表现。"""

    idem_parts: tuple[str, ...]
    required_sections: tuple[str, ...]
    no_result: str


SCENARIO_RULES: Final[dict[Scenario, ScenarioRule]] = {
    Scenario.EVENT_EXTRACT: ScenarioRule(
        ("source_doc_sha256", "extractor_version", "span"),
        ("draft", "references"),
        "insufficient_evidence",
    ),
    Scenario.FACTOR_CANDIDATE: ScenarioRule(
        ("doc_sha256", "category", "semantic_name"),
        ("draft", "references", "risk_flags"),
        "不生成候选",
    ),
    Scenario.ATTRIBUTION_DRAFT: ScenarioRule(
        ("model_version", "snapshot_id", "point_scope", "template_version"),
        ("draft", "references", "evidence_level"),
        "第4层证据不足",
    ),
    Scenario.DIAGNOSIS_CANDIDATE: ScenarioRule(
        ("suspect_id_set", "quality_snapshot_id", "template_version"),
        ("draft", "references", "counter_evidence"),
        "显式证据不足",
    ),
}

# §10.7.2 事件草案禁止的时间判定字段（R3 / T12）。
EVENT_FORBIDDEN_KEYS: Final[frozenset[str]] = frozenset(
    {"known_at", "business_known_at", "origin", "approval_ref", "derived_category"}
)
# §10.7.4 归因卡固定证据等级枚举（R4）。
ATTRIBUTION_EVIDENCE_LEVELS: Final[frozenset[str]] = frozenset(
    {"观察性(非实验)", "证据不足"}
)
# §10.7.4 归因卡顶部固定标注与因果表述检测（违规数必须为 0）。
CAUSAL_TERMS: Final[frozenset[str]] = frozenset({"导致", "造成", "引起", "致使", "归因于"})
CAUSAL_DISCLAIMER: Final = "模型归因，非因果"

# §10.7.5 诊断候选七字段。
DIAGNOSIS_REQUIRED_FIELDS: Final[tuple[str, ...]] = (
    "现象",
    "范围",
    "候选原因",
    "支持证据",
    "反证",
    "置信等级",
    "建议实验",
)


def build_idempotency_key(
    scenario: Scenario, tenant_id: str, parts: Mapping[str, object]
) -> str:
    """hash(tenant + 场景分量)；三种触发共用，重复投递由唯一约束吸收。"""
    rule = SCENARIO_RULES[scenario]
    canonical = json.dumps(
        {key: parts.get(key) for key in rule.idem_parts},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    raw = f"{tenant_id}|{scenario.value}|{canonical}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def contains_post_hoc_signal(payload: Mapping[str, object]) -> bool:
    """T12：检测事后可知信号（时间判定字段 / post_hoc 字样），AI 输出 0 次判定。"""
    for leaf_key, leaf_value in _leaves(payload):
        key = leaf_key.rsplit(".", 1)[-1].split("[", 1)[0]
        if key in EVENT_FORBIDDEN_KEYS:
            return True
        if isinstance(leaf_value, str) and "post_hoc" in leaf_value:
            return True
    return False


def _leaves(obj: object, path: str = "payload") -> list[tuple[str, object]]:
    result: list[tuple[str, object]] = []
    if isinstance(obj, Mapping):
        for key, value in obj.items():
            child = f"{path}.{key}"
            if isinstance(value, (Mapping, list)):
                result.extend(_leaves(value, child))
            else:
                result.append((child, value))
    elif isinstance(obj, list):
        for index, value in enumerate(obj):
            child = f"{path}[{index}]"
            if isinstance(value, (Mapping, list)):
                result.extend(_leaves(value, child))
            else:
                result.append((child, value))
    return result


def validate_scenario_draft(
    scenario: Scenario, payload: Mapping[str, object], *, insufficient_evidence: bool
) -> None:
    """场景专属 fail-closed 校验；通用红线由 red_lines.validate_payload_schema 负责。"""
    rule = SCENARIO_RULES[scenario]
    for section in rule.required_sections:
        if section not in payload:
            raise AIError(
                PAYLOAD_SCHEMA_VIOLATION, f"{scenario.value} 缺必填节 {section}"
            )

    if scenario is Scenario.EVENT_EXTRACT and contains_post_hoc_signal(payload):
        raise AIError(
            PAYLOAD_SCHEMA_VIOLATION,
            "R3/T12：事件草案不得含时间判定字段或事后可知信号",
        )

    if scenario is Scenario.ATTRIBUTION_DRAFT:
        assert_no_causal_language(payload)
        level = payload.get("evidence_level")
        if level not in ATTRIBUTION_EVIDENCE_LEVELS:
            raise AIError(
                PAYLOAD_SCHEMA_VIOLATION,
                f"R4：归因卡证据等级仅可 {sorted(ATTRIBUTION_EVIDENCE_LEVELS)}",
            )
        if insufficient_evidence and not _no_numeric(payload):
            raise AIError(
                PAYLOAD_SCHEMA_VIOLATION, "归因卡证据不足时不得返回数字（第4层）"
            )

    if scenario is Scenario.DIAGNOSIS_CANDIDATE:
        draft = payload.get("draft")
        if (
            not isinstance(draft, Mapping)
            or not isinstance(draft.get("反证"), str)
            or not draft["反证"].strip()
        ):
            raise AIError(PAYLOAD_SCHEMA_VIOLATION, "诊断候选反证栏必填（§10.7.5）")
        if insufficient_evidence and "证据不足" not in str(draft.get("反证", "")):
            raise AIError(
                PAYLOAD_SCHEMA_VIOLATION, "诊断候选反证须显式写“证据不足”（§10.8.3）"
            )

    if scenario is Scenario.FACTOR_CANDIDATE and "feature_registry_write" in payload:
        raise AIError(PAYLOAD_SCHEMA_VIOLATION, "因子候选不写注册表（§10.7.3）")


def assert_no_causal_language(payload: Mapping[str, object]) -> None:
    """#6：归因卡不得出现“导致/造成/引起”等因果表述（违规数必须为 0）。"""
    for _, value in _leaves(payload):
        if isinstance(value, str) and any(term in value for term in CAUSAL_TERMS):
            raise AIError(
                PAYLOAD_SCHEMA_VIOLATION,
                "因果表述违规：模型归因，非因果（§10.7.4 / #6）",
            )
    if CAUSAL_DISCLAIMER not in str(payload.get("draft", {})):
        raise AIError(
            PAYLOAD_SCHEMA_VIOLATION, "归因卡顶部须固定标注“模型归因，非因果”"
        )


def _no_numeric(payload: Mapping[str, object]) -> bool:
    return not any(
        isinstance(value, (int, float)) and not isinstance(value, bool)
        for _, value in _leaves(payload)
    )


def build_scenario_payload(
    scenario: Scenario,
    *,
    draft: Mapping[str, object],
    references: list[str],
    tenant_id: str,
    parts: Mapping[str, object],
    insufficient_evidence: bool = False,
    extra_sections: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """组装 §10.8.2 结构化 payload（draft + references + 场景必填节）并双重校验。"""
    payload: dict[str, object] = {"draft": dict(draft), "references": list(references)}
    if extra_sections:
        payload.update(extra_sections)
    validate_payload_schema(payload, insufficient_evidence=insufficient_evidence)
    validate_scenario_draft(scenario, payload, insufficient_evidence=insufficient_evidence)
    return {
        "payload": payload,
        "idempotency_key": build_idempotency_key(scenario, tenant_id, parts),
    }


__all__ = [
    "ATTRIBUTION_EVIDENCE_LEVELS",
    "CAUSAL_DISCLAIMER",
    "CAUSAL_TERMS",
    "DIAGNOSIS_REQUIRED_FIELDS",
    "EVENT_FORBIDDEN_KEYS",
    "SCENARIO_RULES",
    "Scenario",
    "ScenarioRule",
    "TriggerEvent",
    "TriggerKind",
    "build_idempotency_key",
    "assert_no_causal_language",
    "build_scenario_payload",
    "contains_post_hoc_signal",
    "validate_scenario_draft",
]
