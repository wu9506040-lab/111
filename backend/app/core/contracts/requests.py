"""SDD-T01-SPEC-A6 / SDD-T01-SPEC-A7 / S-T01-T03：W2 请求契约（fail-closed）。

权威源：
- SDD规格-T01.md A6 / A7；
- T01技术方案与任务拆解.md 第一部分 §2 接口契约、第三部分 A6 / A7；
- 架构与编码约定.md §3.2（Pydantic v2 强校验、extra=forbid、tenant_id 仅 DI、禁 naive）；
- 施工图纸-终版.md §3.2.1 / §3.2.2（决策 18：所有取数必须携带 as_of）。

本模块只定义契约模型、权威错误码与错误码提取函数；
FastAPI 异常处理器与 {code,data,message} 响应包装属 S-T01-T05，不在本任务范围。
"""

from __future__ import annotations

from datetime import datetime

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

# 缺 as_of / naive as_of：防泄漏违规（SDD规格-T01 A7 唯一指定错误码）。
LEAK_GUARD_VIOLATION = "LEAK_GUARD_VIOLATION"
# 额外字段 / tenant_id 请求体传值：沿用 Pydantic v2 原生参数错误码，域内不自造等价码。
EXTRA_FIELD_FORBIDDEN = "extra_forbidden"
# 仅依赖注入提供的字段，请求体出现即拒绝。
_DI_ONLY_FIELDS = frozenset({"tenant_id"})


class ContractViolation(ValueError):
    """携带权威错误码的请求拒绝异常。

    T05 的 RequestValidationError 异常处理器经 violation_codes() 读取 code，
    把错误码写进统一响应体，不在域内另造错误码体系。
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class AsOfQueryRequest(BaseModel):
    """强制 as_of 的查询请求基类（W2 强校验）。

    - extra="forbid"：携带任何额外字段（含 tenant_id、类别字段）即 422（A6）。
    - as_of 必填无默认值：缺失即 422 + LEAK_GUARD_VIOLATION，不回填（A7）。
    - horizons 非空：空列表即 422。
    - tenant_id 只从依赖注入取，请求体出现即拒绝。
    - as_of 必须是 aware datetime，禁止 naive。
    """

    model_config = ConfigDict(extra="forbid", strict=True, validate_assignment=True)

    as_of: datetime = Field(..., description="知识边界时点，必填无默认值（aware UTC）")
    horizons: list[int] = Field(..., min_length=1, description="预测跨度列表，非空")

    @model_validator(mode="before")
    @classmethod
    def _reject_unsafe_body(cls, data: object) -> object:
        """在字段校验前拦截缺 as_of 与仅 DI 字段，保证 fail-closed。"""
        if not isinstance(data, dict):
            return data
        if "as_of" not in data:
            raise ContractViolation(
                LEAK_GUARD_VIOLATION,
                "as_of 必填无默认值：缺失视为防泄漏违规（施工图纸 §3.2.2 决策 18）",
            )
        di_only = _DI_ONLY_FIELDS.intersection(data)
        if di_only:
            raise ContractViolation(
                EXTRA_FIELD_FORBIDDEN,
                f"字段 {sorted(di_only)} 仅由依赖注入提供，不接受请求体传值",
            )
        return data

    @field_validator("as_of")
    @classmethod
    def _as_of_must_be_aware(cls, value: datetime) -> datetime:
        """as_of 必须 aware；naive datetime 一律拒绝（架构与编码约定 §3.2）。"""
        if value.tzinfo is None or value.utcoffset() is None:
            raise ContractViolation(
                LEAK_GUARD_VIOLATION,
                "as_of 必须是 aware datetime，禁止 naive datetime",
            )
        return value


def violation_codes(exc: ValidationError) -> list[str]:
    """从 Pydantic ValidationError 提取权威错误码，供 S-T01-T05 异常处理器使用。

    - 缺 as_of / naive as_of → LEAK_GUARD_VIOLATION；
    - extra=forbid / tenant_id → Pydantic 原生参数错误码 extra_forbidden（域内不自造）。
    """
    codes: list[str] = []
    for error in exc.errors():
        ctx = error.get("ctx")
        if isinstance(ctx, dict):
            raw = ctx.get("error")
            if isinstance(raw, ContractViolation):
                codes.append(raw.code)
                continue
        code = error.get("type")
        codes.append(code if isinstance(code, str) else "VALIDATION_ERROR")
    return codes
