"""T02 引用的权威错误码常量（施工图纸-终版 §11.1.2 唯一错误码表）。

本模块只引用权威表中已存在的码，不自造等价码、不新增表外码。
`CleaningError` 供内核/服务层抛出，API 层据此映射 HTTP 422/409。
"""

from __future__ import annotations

# 施工图纸 §11.1.2（逐字引用，不改写拼写）
LEAK_GUARD_VIOLATION = "LEAK_GUARD_VIOLATION"
ACTUAL_BASIS_INCOMPLETE = "ACTUAL_BASIS_INCOMPLETE"
ACTUAL_ERROR_INTERVAL_MISSING = "ACTUAL_ERROR_INTERVAL_MISSING"
ACTUAL_POLLUTION_UNLABELED = "ACTUAL_POLLUTION_UNLABELED"
ACTUAL_RESTORE_RULE_UNFROZEN = "ACTUAL_RESTORE_RULE_UNFROZEN"
OBSERVED_VALUE_OVERWRITE_DENIED = "OBSERVED_VALUE_OVERWRITE_DENIED"
BATCH_NOT_FOUND = "BATCH_NOT_FOUND"
FORBIDDEN = "FORBIDDEN"
CONFLICT = "CONFLICT"
NOT_FOUND = "NOT_FOUND"


class CleaningError(ValueError):
    """携带权威错误码的清洗域拒绝异常。

    服务层与 API 层通过 `.code` 读取错误码，统一写入 `{code,data,message}` 响应体；
    内核层只负责抛出，不负责 HTTP 状态映射。
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def __repr__(self) -> str:
        """便于测试与日志定位的可读表示。"""
        return f"CleaningError(code={self.code!r}, message={self.message!r})"
