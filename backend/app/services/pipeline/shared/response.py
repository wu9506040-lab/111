"""S-PIPE-T01：``{code, data, message}`` 响应包络与异常映射。

权威源：施工图纸 §11.1（所有 API 响应统一三字段包络，code=OK 表成功）、
8步流水线-设计.md §5.1、backend/app/main.py ``wrap_response``（风格一致，
本模块只新增不改动 main.py）。

HTTP 层只从 ``shared/errors`` 的权威表取码与状态，不造等价码；业务终态码
（如 PIPE_CALIBER_PENDING）随状态卡以 HTTP 200 返回，与「动作被拒」区分。
"""

from __future__ import annotations

from fastapi.responses import JSONResponse

from backend.app.services.pipeline.shared.errors import (
    OK,
    PipelineError,
    http_status_for,
)

# 与 main.py pick_violation_code 的兜底一致，不新增错误码。
_FALLBACK_CODE = "VALIDATION_ERROR"


def wrap_response(code: str, data: object, message: str) -> dict[str, object]:
    """固定三字段响应体；字段顺序与 main.py 保持一致。"""
    return {"code": code, "data": data, "message": message}


def ok(data: object, message: str = "") -> dict[str, object]:
    """成功响应：code 恒为 OK。"""
    return wrap_response(OK, data, message)


def fail(code: str, message: str = "", data: object | None = None) -> dict[str, object]:
    """失败响应体（不含 HTTP 状态，供 plain dict 路由使用）。"""
    return wrap_response(code, data, message)


def error_response(
    code: str,
    message: str = "",
    data: object | None = None,
) -> JSONResponse:
    """按权威码映射 HTTP 状态的失败响应。"""
    return JSONResponse(
        status_code=http_status_for(code),
        content=wrap_response(code, data, message),
    )


def exception_response(exc: Exception) -> JSONResponse:
    """异常 → 包络响应：优先取 ``exc.code``，否则按既有兜底码处理。"""
    raw_code = getattr(exc, "code", None)
    code = raw_code if isinstance(raw_code, str) and raw_code else _FALLBACK_CODE
    raw_message = getattr(exc, "message", None)
    message = raw_message if isinstance(raw_message, str) and raw_message else str(exc)
    return error_response(code, message)


def pipeline_error_response(exc: PipelineError) -> JSONResponse:
    """显式类型化入口：使用异常自带的权威 http_status，避免二次映射漂移。"""
    return JSONResponse(
        status_code=exc.http_status,
        content=wrap_response(exc.code, None, exc.message),
    )


__all__ = [
    "wrap_response",
    "ok",
    "fail",
    "error_response",
    "exception_response",
    "pipeline_error_response",
]
