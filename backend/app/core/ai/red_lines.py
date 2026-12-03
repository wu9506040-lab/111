"""SDD-M2-AI-SPEC-R1..R4 / VERIFY：四条红线与权威错误码（纯函数，无 SQL / 无 FastAPI）。

权威源：施工图纸 §10.5.3（R1–R4）、§10.8.2（payload 禁用字段黑名单）、
§10.9.2（错误码唯一表）、§10.4.3（越权返回 AI_WRITE_DENIED）。
任何“不许”在本模块都有可执行校验，供构造测试 T1/T5/T6/T7/T8 证伪。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

# ---- §10.9.2 权威错误码（域内不自造等价码）----
OK: Final = "OK"
IDEMPOTENT_HIT: Final = "IDEMPOTENT_HIT"
INSUFFICIENT_EVIDENCE: Final = "INSUFFICIENT_EVIDENCE"
UNAUTHORIZED: Final = "UNAUTHORIZED"
FORBIDDEN: Final = "FORBIDDEN"
AI_WRITE_DENIED: Final = "AI_WRITE_DENIED"
LEAK_GUARD_VIOLATION: Final = "LEAK_GUARD_VIOLATION"
NOT_FOUND: Final = "NOT_FOUND"
CONFLICT: Final = "CONFLICT"
INVALID_TRANSITION: Final = "INVALID_TRANSITION"
CONFIRM_CONTRACT_INCOMPLETE: Final = "CONFIRM_CONTRACT_INCOMPLETE"
REJECT_REASON_REQUIRED: Final = "REJECT_REASON_REQUIRED"
REVOKE_CONTRACT_INCOMPLETE: Final = "REVOKE_CONTRACT_INCOMPLETE"
PAYLOAD_SCHEMA_VIOLATION: Final = "PAYLOAD_SCHEMA_VIOLATION"
EVIDENCE_REF_MISSING: Final = "EVIDENCE_REF_MISSING"


class AIError(ValueError):
    """携带权威错误码的拒绝异常；fail-closed 的统一出口。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def __repr__(self) -> str:
        return f"AIError(code={self.code!r}, message={self.message!r})"


# ---- R1/R2/R3/R4：payload 禁用字段黑名单（§10.8.2 + §10.7.2）----
FORBIDDEN_PAYLOAD_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "gate",  # R1 门禁
        "gates",
        "gate_result",
        "verdict",
        "published",
        "published_at",
        "frozen",
        "forecast_value",  # R2 数值
        "feature_value",
        "impact_pct",
        "known_at",  # R3 时间判定
        "business_known_at",
        "business_known_source",
        "business_known_approval_ref",
        "origin",
        "approval_ref",
        "derived_category",
        "evidence_grade",  # R4 证据等级
    }
)

# 确认请求体禁止夹带的“服务端生成字段”（决策 88 / T4）
FORBIDDEN_INJECTION_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "review_by",
        "review_at",
        "business_ref",
        "business_table",
        "state",
        "tenant_id",
    }
)

# 业务表 + 红线列（§10.5.1 权限矩阵 / §10.5.2 REVOKE）
BUSINESS_TABLES: Final[frozenset[str]] = frozenset(
    {
        "std.event",
        "meta.feature_claim",
        "meta.group_factor_template",
        "dm.attribution_card",
        "dm.diagnosis",
    }
)
RED_LINE_COLUMNS: Final[dict[str, frozenset[str]]] = {
    "std.event": frozenset(
        {
            "known_at",
            "ingest_at",
            "business_known_at",
            "business_known_source",
            "business_known_approval_ref",
            "derived_category",
        }
    ),
    "meta.feature_registry": frozenset({"evidence_grade", "evidence_ref"}),
    "meta.evaluation_gate": frozenset({"gate_result", "verdict", "published_at"}),
    "meta.group_factor_template": frozenset({"gate_result", "verdict"}),
    "dm.attribution_card": frozenset({"evidence_grade"}),
    "dm.diagnosis": frozenset({"evidence_grade"}),
}


def assert_no_red_line_write(role: str, table: str, columns: Mapping[str, object]) -> None:
    """R1/R3/R4 列级拦截：只有 confirmer 可写业务表，且任何角色不得写红线列。

    T1：generator/reviewer 写业务表 → AI_WRITE_DENIED（100%）。
    """
    if table in BUSINESS_TABLES and role != "confirmer":
        raise AIError(
            AI_WRITE_DENIED, f"角色 {role!r} 无权写入业务表 {table}（§10.5.1）"
        )
    forbidden = RED_LINE_COLUMNS.get(table, frozenset())
    hit = sorted(forbidden.intersection(columns))
    if hit:
        raise AIError(
            AI_WRITE_DENIED, f"红线列禁止任何 AI 角色写入：{table}.{', '.join(hit)}"
        )


def reject_injected_fields(
    body: Mapping[str, object],
    *,
    allowed: frozenset[str] | None = None,
    context: str = "request",
) -> None:
    """T4/T5/T6/T7/T8：请求体 / payload 夹带禁用字段即 PAYLOAD_SCHEMA_VIOLATION。"""
    forbidden = FORBIDDEN_INJECTION_FIELDS | FORBIDDEN_PAYLOAD_FIELDS
    if allowed is not None:
        forbidden = forbidden - allowed
    hit = sorted(forbidden.intersection(body))
    if hit:
        raise AIError(
            PAYLOAD_SCHEMA_VIOLATION,
            f"{context} 含禁用字段：{', '.join(hit)}（§10.5.3 / §10.8.2）",
        )


def _walk(obj: object, path: str = "payload") -> list[tuple[str, object]]:
    """展开嵌套 Mapping / list 的叶子，返回 (路径, 值)。"""
    leaves: list[tuple[str, object]] = []
    if isinstance(obj, Mapping):
        for key, value in obj.items():
            child = f"{path}.{key}"
            if isinstance(value, (Mapping, list)):
                leaves.extend(_walk(value, child))
            else:
                leaves.append((child, value))
    elif isinstance(obj, list):
        for index, value in enumerate(obj):
            child = f"{path}[{index}]"
            if isinstance(value, (Mapping, list)):
                leaves.extend(_walk(value, child))
            else:
                leaves.append((child, value))
    return leaves


def validate_payload_schema(payload: Mapping[str, object], *, insufficient_evidence: bool) -> None:
    """T5–T8 + 证据不足兜底：禁用字段 / 数值字面量 / 缺引用一律拒绝。

    - 递归扫描禁用字段（含嵌套 draft / numeric_candidates）。
    - R2：payload 内任何数值字面量（bool 不算）即 PAYLOAD_SCHEMA_VIOLATION。
    - 证据不足：payload.draft 不得含数值字面量，必须显式写“证据不足”。
    """
    for leaf_path, _ in _walk(payload):
        key = leaf_path.rsplit(".", 1)[-1].split("[", 1)[0]
        if key in FORBIDDEN_PAYLOAD_FIELDS:
            raise AIError(
                PAYLOAD_SCHEMA_VIOLATION,
                f"payload 禁用字段 {leaf_path} 命中红线黑名单（§10.8.2）",
            )
    for leaf_path, value in _walk(payload):
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            raise AIError(
                PAYLOAD_SCHEMA_VIOLATION,
                f"R2：payload 不得含数值字面量 {leaf_path}={value!r}（§10.5.3）",
            )
    if insufficient_evidence:
        text = " ".join(str(v) for _, v in _walk(payload))
        if "证据不足" not in text:
            raise AIError(
                PAYLOAD_SCHEMA_VIOLATION, "证据不足必须显式写“证据不足”四字（§10.8.3）"
            )


def validate_evidence_refs(evidence_refs: object) -> None:
    """每条输出必带 evidence_refs 非空（§10.1.2 / §10.11 #2）。"""
    if not isinstance(evidence_refs, (list, tuple)) or not evidence_refs:
        raise AIError(EVIDENCE_REF_MISSING, "evidence_refs 非空（§10.8.2）")
    if any(not isinstance(ref, str) or not ref.strip() for ref in evidence_refs):
        raise AIError(EVIDENCE_REF_MISSING, "evidence_refs 元素须为非空字符串")


def validate_source_refs(source_refs: object) -> None:
    """每条来源定位可点开（§10.11 #1）：kind / ref / locator 齐全。"""
    if not isinstance(source_refs, (list, tuple)) or not source_refs:
        raise AIError(PAYLOAD_SCHEMA_VIOLATION, "source_refs 非空（§10.8.2）")
    for ref in source_refs:
        if not isinstance(ref, Mapping):
            raise AIError(PAYLOAD_SCHEMA_VIOLATION, "source_refs 元素须为对象")
        missing = [key for key in ("kind", "ref", "locator") if not ref.get(key)]
        if missing:
            raise AIError(
                PAYLOAD_SCHEMA_VIOLATION, f"source_refs 缺定位字段：{', '.join(missing)}"
            )


__all__ = [
    "AIError",
    "AI_WRITE_DENIED",
    "BUSINESS_TABLES",
    "CONFIRM_CONTRACT_INCOMPLETE",
    "CONFLICT",
    "EVIDENCE_REF_MISSING",
    "FORBIDDEN",
    "FORBIDDEN_INJECTION_FIELDS",
    "FORBIDDEN_PAYLOAD_FIELDS",
    "IDEMPOTENT_HIT",
    "INSUFFICIENT_EVIDENCE",
    "INVALID_TRANSITION",
    "LEAK_GUARD_VIOLATION",
    "NOT_FOUND",
    "OK",
    "PAYLOAD_SCHEMA_VIOLATION",
    "RED_LINE_COLUMNS",
    "REJECT_REASON_REQUIRED",
    "REVOKE_CONTRACT_INCOMPLETE",
    "UNAUTHORIZED",
    "assert_no_red_line_write",
    "reject_injected_fields",
    "validate_evidence_refs",
    "validate_payload_schema",
    "validate_source_refs",
]
