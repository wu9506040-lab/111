"""S-PIPE-T01：八步流水线权威错误码全表 + HTTP 映射（不可人工绕过）。

权威源：施工图纸-终版.md §15.5（全表 23 项，可人工绕过列恒为「不可」）、
8步流水线-设计.md §4、SDD规格-8步流水线.md A21/A33/A36；
``GATE_FAILED:<gate>`` 模板与实例取 §11.1.2 / §13.1；``LEAK_GUARD_VIOLATION``
直接 import 自 ``core/contracts/requests.py``，域内不自造等价码。

纪律：
- 本表是流水线唯一错误码来源；后续模块只引用本表常量，不新造同义码。
- ``GATE_FAILED:*`` 由 ``gate_failed()`` 按权威模板实例化，gate 名取自
  ``core/guards/promote.py`` 的八门禁与 C1–C4 实装，不臆造门禁名。
- 未知码 fail-closed 到 422，不静默放行。
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Final, Mapping

from backend.app.core.contracts.requests import LEAK_GUARD_VIOLATION
from backend.app.core.guards.promote import INSUFFICIENT_SAMPLE_GATE

# 成功码：与施工图纸 §11.1「所有 API 响应统一 {code: OK}」一致。
OK: Final = "OK"

# ── §15.5 权威错误码（逐字引用，禁止等价改写）───────────────────────────────────
PIPE_NO_TIMESTAMP: Final = "PIPE_NO_TIMESTAMP"
PIPE_KNOWN_AT_ASSERT: Final = "PIPE_KNOWN_AT_ASSERT"
PIPE_PROBE_INSUFFICIENT: Final = "PIPE_PROBE_INSUFFICIENT"
PIPE_CALIBER_CONFLICT: Final = "PIPE_CALIBER_CONFLICT"
KNOWN_AT_STRATEGY_INVALID: Final = "KNOWN_AT_STRATEGY_INVALID"
KNOWN_AT_APPROVAL_MISSING: Final = "KNOWN_AT_APPROVAL_MISSING"
PIPE_REFERENCE_BEFORE_CONFIRM: Final = "PIPE_REFERENCE_BEFORE_CONFIRM"
FEATURE_ADMISSION_INCOMPLETE: Final = "FEATURE_ADMISSION_INCOMPLETE"
FEATURE_PLUGIN_MISMATCH: Final = "FEATURE_PLUGIN_MISMATCH"
PIPE_GATE_NOT_PASSED: Final = "PIPE_GATE_NOT_PASSED"
PIPE_PSEUDO_CORRELATION_ELIMINATED: Final = "PIPE_PSEUDO_CORRELATION_ELIMINATED"
PIPE_EVIDENCE_INSUFFICIENT: Final = "PIPE_EVIDENCE_INSUFFICIENT"
PIPE_DEMOTE_CONDITIONS_UNMET: Final = "PIPE_DEMOTE_CONDITIONS_UNMET"
PIPE_HISTORY_INSUFFICIENT: Final = "PIPE_HISTORY_INSUFFICIENT"
PIPE_CALIBER_PENDING: Final = "PIPE_CALIBER_PENDING"
PIPE_MANUAL_MODELING_REQUIRED: Final = "PIPE_MANUAL_MODELING_REQUIRED"
PIPE_TRACE_NOT_FOUND: Final = "PIPE_TRACE_NOT_FOUND"
PIPE_ADMISSION_REJECTED: Final = "PIPE_ADMISSION_REJECTED"
PIPE_ADMISSION_OBSERVE: Final = "PIPE_ADMISSION_OBSERVE"
PIPE_ADMISSION_LIMITED: Final = "PIPE_ADMISSION_LIMITED"
PIPE_ADMISSION_UPGRADE_UNMET: Final = "PIPE_ADMISSION_UPGRADE_UNMET"

# 业务终态码（HTTP 200）：随状态卡返回，查到去向 ≠ 动作被拒。
BUSINESS_TERMINAL_CODES: Final[frozenset[str]] = frozenset(
    {
        PIPE_PSEUDO_CORRELATION_ELIMINATED,
        PIPE_DEMOTE_CONDITIONS_UNMET,
        PIPE_CALIBER_PENDING,
        PIPE_MANUAL_MODELING_REQUIRED,
        PIPE_ADMISSION_REJECTED,
        PIPE_ADMISSION_OBSERVE,
        PIPE_ADMISSION_LIMITED,
        PIPE_ADMISSION_UPGRADE_UNMET,
    }
)

# ── GATE_FAILED:* 权威模板与实装门禁名 ──────────────────────────────────────────
GATE_FAILED_PREFIX: Final = "GATE_FAILED:"
# 取自 core/guards/promote.py 的 C1–C4 与 G1–G8 实装，不臆造门禁名。
KNOWN_GATES: Final[frozenset[str]] = frozenset(
    {
        "C1_PREREGISTRATION",
        "C2_MULTIPLE_COMPARISON",
        "INSUFFICIENT_SAMPLE",
        "C3_EFFECT",
        "C4_ACTUAL_BASIS",
        "G1_LEAK",
        "G2_EFFECT",
        "G3_BIAS",
        "G4_SEGMENT",
        "G5_STABILITY",
        "G6_COST",
        "G7_DOCS",
        "G8_APPROVAL",
    }
)

# ── code → HTTP 唯一映射（§15.5 表逐行转录；GATE_FAILED:* 一律 422）───────────────
_CODE_HTTP: Final[Mapping[str, int]] = MappingProxyType(
    {
        PIPE_NO_TIMESTAMP: 422,
        PIPE_KNOWN_AT_ASSERT: 422,
        PIPE_PROBE_INSUFFICIENT: 422,
        PIPE_CALIBER_CONFLICT: 422,
        KNOWN_AT_STRATEGY_INVALID: 422,
        KNOWN_AT_APPROVAL_MISSING: 422,
        PIPE_REFERENCE_BEFORE_CONFIRM: 409,
        FEATURE_ADMISSION_INCOMPLETE: 422,
        FEATURE_PLUGIN_MISMATCH: 422,
        PIPE_GATE_NOT_PASSED: 409,
        PIPE_PSEUDO_CORRELATION_ELIMINATED: 200,
        PIPE_EVIDENCE_INSUFFICIENT: 422,
        PIPE_DEMOTE_CONDITIONS_UNMET: 200,
        PIPE_HISTORY_INSUFFICIENT: 422,
        LEAK_GUARD_VIOLATION: 422,
        PIPE_CALIBER_PENDING: 200,
        PIPE_MANUAL_MODELING_REQUIRED: 200,
        PIPE_TRACE_NOT_FOUND: 404,
        PIPE_ADMISSION_REJECTED: 200,
        PIPE_ADMISSION_OBSERVE: 200,
        PIPE_ADMISSION_LIMITED: 200,
        PIPE_ADMISSION_UPGRADE_UNMET: 200,
        INSUFFICIENT_SAMPLE_GATE: 422,
        OK: 200,
    }
)

# §15.5 全表「可人工绕过」列恒为「不可」：空白集合即物理表达。
_BYPASSABLE_CODES: Final[frozenset[str]] = frozenset()


def http_status_for(code: str) -> int:
    """权威错误码 → HTTP 状态；``GATE_FAILED:*`` 走模板 422，未知码 fail-closed 到 422。"""
    if code.startswith(GATE_FAILED_PREFIX):
        return 422
    return _CODE_HTTP.get(code, 422)


def is_bypassable(code: str) -> bool:
    """恒为 False：§15.5 全表不可人工绕过，无豁免入口。"""
    return code in _BYPASSABLE_CODES


def gate_failed(gate: str) -> str:
    """按 §11.1.2 权威模板生成 ``GATE_FAILED:<gate>``，不新造等价码。"""
    if not gate or ":" in gate:
        raise ValueError(f"gate 名非法（不得为空或含冒号）：{gate!r}")
    return f"{GATE_FAILED_PREFIX}{gate}"


class PipelineError(ValueError):
    """携带权威错误码与 HTTP 状态的流水线拒绝异常。

    供 T02–T08 统一抛出；``shared/response.py`` 按 ``code`` 映射响应体与状态码，
    不在 HTTP 层二次造码。
    """

    def __init__(self, code: str, message: str, *, http_status: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status_for(code) if http_status is None else http_status

    def as_dict(self) -> dict[str, object]:
        """只返回码 / 状态 / 文本，不携带业务数值。"""
        return {"code": self.code, "http_status": self.http_status, "message": self.message}


__all__ = [
    "OK",
    "LEAK_GUARD_VIOLATION",
    "INSUFFICIENT_SAMPLE_GATE",
    "PIPE_NO_TIMESTAMP",
    "PIPE_KNOWN_AT_ASSERT",
    "PIPE_PROBE_INSUFFICIENT",
    "PIPE_CALIBER_CONFLICT",
    "KNOWN_AT_STRATEGY_INVALID",
    "KNOWN_AT_APPROVAL_MISSING",
    "PIPE_REFERENCE_BEFORE_CONFIRM",
    "FEATURE_ADMISSION_INCOMPLETE",
    "FEATURE_PLUGIN_MISMATCH",
    "PIPE_GATE_NOT_PASSED",
    "PIPE_PSEUDO_CORRELATION_ELIMINATED",
    "PIPE_EVIDENCE_INSUFFICIENT",
    "PIPE_DEMOTE_CONDITIONS_UNMET",
    "PIPE_HISTORY_INSUFFICIENT",
    "PIPE_CALIBER_PENDING",
    "PIPE_MANUAL_MODELING_REQUIRED",
    "PIPE_TRACE_NOT_FOUND",
    "PIPE_ADMISSION_REJECTED",
    "PIPE_ADMISSION_OBSERVE",
    "PIPE_ADMISSION_LIMITED",
    "PIPE_ADMISSION_UPGRADE_UNMET",
    "BUSINESS_TERMINAL_CODES",
    "GATE_FAILED_PREFIX",
    "KNOWN_GATES",
    "http_status_for",
    "is_bypassable",
    "gate_failed",
    "PipelineError",
]
