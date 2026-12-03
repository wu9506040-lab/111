"""SDD-M2-SPEC-E3 / 施工图纸 §9.4 + §3.2.3：事件 business_known_at 审批闸。

不新造审批状态机、角色、引用字段或错误码：状态 `PENDING/APPROVED/REJECTED`、
错误码 `BIZ_KNOWN_TRIO_INCOMPLETE` / `BIZ_KNOWN_ORDER_VIOLATION` /
`KNOWN_AT_APPROVAL_MISSING` / `APPROVAL_NOT_GRANTED` 均逐字取 §9.6.4 唯一表。

决策 19：引用生成权只属于【批准】动作，录入人不得自带 APPROVED 引用。
ApprovalRegistry 是当前临时数据阶段的进程内审批台账；接口与状态机按终态定，
未来替换为正式审批服务时上层契约不变。审计只增不删，不含事实值。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from backend.app.core.temporal.knowledge_time import require_aware

BIZ_KNOWN_TRIO_INCOMPLETE = "BIZ_KNOWN_TRIO_INCOMPLETE"
BIZ_KNOWN_ORDER_VIOLATION = "BIZ_KNOWN_ORDER_VIOLATION"
KNOWN_AT_APPROVAL_MISSING = "KNOWN_AT_APPROVAL_MISSING"
APPROVAL_NOT_GRANTED = "APPROVAL_NOT_GRANTED"
APPROVAL_NOT_FOUND = "APPROVAL_NOT_FOUND"
REJECT_REASON_REQUIRED = "REJECT_REASON_REQUIRED"

PENDING = "PENDING"
APPROVED = "APPROVED"
REJECTED = "REJECTED"


class EventApprovalError(ValueError):
    """携带 §9.6.4 权威错误码的审批拒绝异常。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Declaration:
    """声明待审批回执；引用状态必为 PENDING，批准动作才生成可绑定引用。"""

    declaration_id: str
    approval_ref: str
    event_id: str
    business_known_at: str
    business_known_source: str
    status: str = PENDING

    def as_dict(self) -> dict[str, object]:
        return {
            "declaration_id": self.declaration_id,
            "approval_ref": self.approval_ref,
            "event_id": self.event_id,
            "business_known_at": self.business_known_at,
            "business_known_source": self.business_known_source,
            "status": self.status,
        }


def validate_trio(
    business_known_at: object | None,
    business_known_source: object | None,
    business_known_approval_ref: object | None,
) -> None:
    """三字段同生共死：全空或全非空，半填即拒（§9.8 #3）。"""
    present = tuple(value is not None for value in (
        business_known_at, business_known_source, business_known_approval_ref
    ))
    if any(present) and not all(present):
        raise EventApprovalError(
            BIZ_KNOWN_TRIO_INCOMPLETE,
            "business_known_at / source / approval_ref 必须同生共死",
        )


def validate_order(business_known_at: datetime | None, known_at: datetime) -> None:
    """business_known_at <= known_at；顺序倒置即拒（§9.8 #4）。"""
    require_aware(known_at, field="known_at")
    if business_known_at is not None:
        require_aware(business_known_at, field="business_known_at")
        if business_known_at > known_at:
            raise EventApprovalError(
                BIZ_KNOWN_ORDER_VIOLATION,
                "business_known_at 不得晚于 known_at（§3.2.3 ck_biz_known_order）",
            )


def validate_approval_ref(
    approval_ref: str | None,
    status: str | None,
) -> None:
    """携带声明必须有引用；引用必须指向 APPROVED 记录（§9.8 #1/#2）。"""
    if approval_ref is None or not approval_ref.strip():
        raise EventApprovalError(
            KNOWN_AT_APPROVAL_MISSING,
            "business_known_at 声明必须携带审批引用",
        )
    if status != APPROVED:
        raise EventApprovalError(
            APPROVAL_NOT_GRANTED,
            f"审批引用 {approval_ref} 状态非 APPROVED（当前 {status or 'NOT_FOUND'}）",
        )


def validate_declaration(
    *,
    known_at: datetime,
    business_known_at: datetime | None,
    business_known_source: str | None,
    business_known_approval_ref: str | None,
    approval_status: str | None,
) -> None:
    """录入闸一次拿全：三字段完整性 + 时序 + 引用状态。"""
    validate_trio(business_known_at, business_known_source, business_known_approval_ref)
    validate_order(business_known_at, known_at)
    if business_known_at is not None:
        validate_approval_ref(business_known_approval_ref, approval_status)


class ApprovalRegistry:
    """进程内审批台账：declare → decide；审计 append-only；引用仅【批准】时可绑定。

    事件域与销量域共用同一套状态机与引用格式；驳回后事件仍可录入，可知时间取
    known_at，类别为事后确认事件（§9.4 时序约束 3）。
    """

    def __init__(self) -> None:
        self._status: dict[str, str] = {}
        self._declarations: dict[str, Declaration] = {}
        self._audit: list[dict[str, object]] = []

    def declare(
        self,
        *,
        event_id: str,
        business_known_at: datetime,
        business_known_source: str,
    ) -> Declaration:
        require_aware(business_known_at, field="business_known_at")
        if not business_known_source.strip():
            raise EventApprovalError(
                "BIZ_KNOWN_SOURCE_MISSING", "business_known_source 来源说明必填"
            )
        declaration_id = uuid.uuid4().hex[:12].upper()
        approval_ref = f"APV-{uuid.uuid4().hex[:12].upper()}"
        declaration = Declaration(
            declaration_id=declaration_id,
            approval_ref=approval_ref,
            event_id=event_id,
            business_known_at=business_known_at.isoformat(),
            business_known_source=business_known_source,
        )
        self._declarations[approval_ref] = declaration
        self._status[approval_ref] = PENDING
        self._audit.append({
            "approval_ref": approval_ref,
            "action": "DECLARE",
            "event_id": event_id,
            "at": datetime.now(timezone.utc).isoformat(),
        })
        return declaration

    def decide(
        self,
        approval_ref: str,
        decision: str,
        *,
        reason: str | None = None,
    ) -> None:
        """批准/驳回；驳回必须给理由；APPROVED 引用才可用于放宽知识边界。"""
        if approval_ref not in self._status:
            raise EventApprovalError(
                APPROVAL_NOT_FOUND, f"审批引用 {approval_ref} 不存在"
            )
        if decision not in (APPROVED, REJECTED):
            raise EventApprovalError(
                APPROVAL_NOT_GRANTED, f"不支持的审批结论 {decision}"
            )
        if decision == REJECTED and (reason is None or not reason.strip()):
            raise EventApprovalError(
                REJECT_REASON_REQUIRED, "驳回必须填写理由"
            )
        self._status[approval_ref] = decision
        self._audit.append({
            "approval_ref": approval_ref,
            "action": "DECIDE",
            "decision": decision,
            "reason": reason,
            "at": datetime.now(timezone.utc).isoformat(),
        })

    def status(self, approval_ref: str) -> str | None:
        """引用状态；未知引用返回 None，调用方按 APPROVAL_NOT_GRANTED 处理。"""
        return self._status.get(approval_ref)

    def declaration(self, approval_ref: str) -> Declaration | None:
        return self._declarations.get(approval_ref)

    def audit(self, approval_ref: str) -> tuple[dict[str, object], ...]:
        """append-only 审计记录，不含事实值；返回副本防外部修改。"""
        return tuple(
            dict(item) for item in self._audit if item["approval_ref"] == approval_ref
        )


__all__ = [
    "APPROVAL_NOT_FOUND",
    "APPROVAL_NOT_GRANTED",
    "APPROVED",
    "BIZ_KNOWN_ORDER_VIOLATION",
    "BIZ_KNOWN_TRIO_INCOMPLETE",
    "KNOWN_AT_APPROVAL_MISSING",
    "PENDING",
    "REJECT_REASON_REQUIRED",
    "REJECTED",
    "ApprovalRegistry",
    "Declaration",
    "EventApprovalError",
    "validate_approval_ref",
    "validate_declaration",
    "validate_order",
    "validate_trio",
]
