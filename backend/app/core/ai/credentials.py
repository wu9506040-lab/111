"""SDD-M2-AI-SPEC-§10.2.4 / §10.5.1：三凭据物理分离能力矩阵（纯 Python）。

生成 / 审核人 / 确认服务三种凭据在数据库角色层物理分离；
本模块把 §10.5.1 权限矩阵编码为可执行判定，供 T1/T2/T11 构造测试证伪。
不写 SQL、不依赖 FastAPI；越权在应用层先拒，DB 层再兜底。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Final

from backend.app.core.ai.red_lines import (
    AI_WRITE_DENIED,
    FORBIDDEN,
    LEAK_GUARD_VIOLATION,
    AIError,
    assert_no_red_line_write,
)


class CredentialKind(str, Enum):
    """凭据种类；取值与 §10.13.2 的 actor_role 一一对应。"""

    GENERATOR = "generator"
    REVIEWER = "reviewer"
    CONFIRMER = "confirmer"
    AUDITOR = "auditor"


class Operation(str, Enum):
    """§10.5.1 权限矩阵中的原子操作。"""

    INSERT_SUGGESTION = "insert_suggestion"
    SELECT_SUGGESTION = "select_suggestion"
    UPDATE_SUGGESTION_STATE = "update_suggestion_state"
    INSERT_SUGGESTION_EVENT = "insert_suggestion_event"
    INSERT_FEEDBACK = "insert_feedback"
    SELECT_FEEDBACK = "select_feedback"
    WRITE_BUSINESS_TABLE = "write_business_table"
    CALL_PROMOTE = "call_promote"
    RAW_TABLE_QUERY = "raw_table_query"
    CONFIRM_API = "confirm_api"
    REJECT_API = "reject_api"
    REVOKE_API = "revoke_api"


@dataclass(frozen=True)
class Credential:
    """凭据身份：角色名 / scope / 持有方类型。"""

    kind: CredentialKind
    db_role: str
    scope: str
    holder: str


GENERATOR: Final = Credential(
    CredentialKind.GENERATOR, "role_ai_generator", "ai:generate", "ai_service"
)
REVIEWER: Final = Credential(
    CredentialKind.REVIEWER, "role_ai_reviewer", "ai:review", "human"
)
CONFIRMER: Final = Credential(
    CredentialKind.CONFIRMER, "role_ai_confirmer", "ai:confirm", "service"
)
AUDITOR: Final = Credential(
    CredentialKind.AUDITOR, "role_ai_auditor", "ai:audit", "service"
)

CREDENTIALS: Final[dict[CredentialKind, Credential]] = {
    CredentialKind.GENERATOR: GENERATOR,
    CredentialKind.REVIEWER: REVIEWER,
    CredentialKind.CONFIRMER: CONFIRMER,
    CredentialKind.AUDITOR: AUDITOR,
}

# §10.5.1 权限矩阵逐行编码；不在白名单内的操作一律拒绝（fail-closed）。
CAPABILITIES: Final[dict[CredentialKind, frozenset[Operation]]] = {
    CredentialKind.GENERATOR: frozenset(
        {
            Operation.INSERT_SUGGESTION,
            Operation.SELECT_SUGGESTION,
            Operation.RAW_TABLE_QUERY,  # 仅经只读工具白名单 + as_of，裸查被网关拦截
        }
    ),
    CredentialKind.REVIEWER: frozenset(
        {
            Operation.SELECT_SUGGESTION,
            Operation.INSERT_FEEDBACK,
            Operation.SELECT_FEEDBACK,
            Operation.REJECT_API,
            Operation.RAW_TABLE_QUERY,
        }
    ),
    CredentialKind.CONFIRMER: frozenset(
        {
            Operation.SELECT_SUGGESTION,
            Operation.UPDATE_SUGGESTION_STATE,
            Operation.INSERT_SUGGESTION_EVENT,
            Operation.SELECT_FEEDBACK,
            Operation.WRITE_BUSINESS_TABLE,
            Operation.CONFIRM_API,
            Operation.REJECT_API,
            Operation.REVOKE_API,
            Operation.RAW_TABLE_QUERY,
        }
    ),
    CredentialKind.AUDITOR: frozenset(
        {Operation.SELECT_SUGGESTION, Operation.SELECT_FEEDBACK, Operation.RAW_TABLE_QUERY}
    ),
}


def credential_for(kind: CredentialKind) -> Credential:
    """按种类取凭据定义。"""
    return CREDENTIALS[kind]


def credential_for_scope(scope: str) -> Credential:
    """网关 scope → 凭据；未知 scope 一律 FORBIDDEN。"""
    for credential in CREDENTIALS.values():
        if credential.scope == scope:
            return credential
    raise AIError(FORBIDDEN, f"未知 scope {scope!r}，拒绝签发凭据")


def issue_credential(kind: CredentialKind, *, holder: str) -> Credential:
    """决策 85：确认凭据只签发给服务，不允许人员 / AI 直接持有。"""
    credential = CREDENTIALS[kind]
    if kind is CredentialKind.CONFIRMER and holder != "service":
        raise AIError(
            FORBIDDEN,
            "role_ai_confirmer 不允许直接签发给人员或 AI 服务（决策 85）",
        )
    if holder != credential.holder and not (kind is CredentialKind.AUDITOR and holder == "service"):
        raise AIError(FORBIDDEN, f"{kind.value} 凭据不得签发给 {holder!r}")
    return credential


# §10.8.1 只读工具白名单：白名单之外（promote / 写接口 / 裸表 / 联网）一律拒绝。
READ_ONLY_TOOLS: Final[frozenset[str]] = frozenset(
    {
        "get_event_asof",
        "get_quality_metrics",
        "get_residual_suspects",
        "get_explain_layers",
        "get_feature_catalog",
        "get_diagnosis_history",
        "search_documents",
        "get_feedback_context",
    }
)


def assert_read_tool_call(credential: Credential, tool: str, as_of: object) -> None:
    """T11：只读工具调用必须命中白名单且带 as_of，缺 as_of 即 LEAK_GUARD_VIOLATION。"""
    authorize(credential, Operation.RAW_TABLE_QUERY)
    if tool not in READ_ONLY_TOOLS:
        raise AIError(FORBIDDEN, f"工具 {tool!r} 不在只读白名单（§10.8.1）")
    if as_of is None or (isinstance(as_of, str) and not as_of.strip()):
        raise AIError(LEAK_GUARD_VIOLATION, "as_of 必填无默认值，缺参即拒（T11）")


def authorize(
    credential: Credential,
    operation: Operation,
    *,
    table: str | None = None,
    columns: Mapping[str, object] | None = None,
) -> None:
    """能力判定：越权按类型返回 AI_WRITE_DENIED / FORBIDDEN / LEAK_GUARD_VIOLATION。"""
    if operation is Operation.WRITE_BUSINESS_TABLE:
        assert_no_red_line_write(credential.kind.value, table or "", columns or {})
    if operation not in CAPABILITIES[credential.kind]:
        if operation in {Operation.WRITE_BUSINESS_TABLE, Operation.UPDATE_SUGGESTION_STATE}:
            code = AI_WRITE_DENIED
        elif operation is Operation.RAW_TABLE_QUERY:
            code = LEAK_GUARD_VIOLATION
        else:
            code = FORBIDDEN
        raise AIError(
            code,
            f"凭据 {credential.db_role} 无 {operation.value} 权限（§10.5.1）",
        )


def require_scope(credential: Credential, expected: str) -> None:
    """T2：AI token 调审核 / 确认接口一律 FORBIDDEN。"""
    if credential.scope != expected:
        raise AIError(
            FORBIDDEN,
            f"scope {credential.scope!r} 无权执行需要 {expected!r} 的审核动作（T2）",
        )


__all__ = [
    "AUDITOR",
    "CAPABILITIES",
    "CONFIRMER",
    "CREDENTIALS",
    "Credential",
    "CredentialKind",
    "GENERATOR",
    "Operation",
    "READ_ONLY_TOOLS",
    "REVIEWER",
    "assert_read_tool_call",
    "authorize",
    "credential_for",
    "credential_for_scope",
    "issue_credential",
    "require_scope",
]
