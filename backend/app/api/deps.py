"""统一 API 响应信封、异常处理与文件上传安全守卫（体积限流 + 扩展名/魔数校验）。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastapi.responses import JSONResponse

ALLOWED_UPLOAD_EXTS = frozenset({
    ".xlsx", ".xls", ".csv", ".txt", ".md", ".json", ".docx", ".pdf", ".png", ".jpg", ".jpeg", ".webp",
})

_MAGIC_SIGNATURES: dict[str, tuple[bytes, ...]] = {
    ".pdf": (b"%PDF",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".xlsx": (b"PK\x03\x04",),
    ".docx": (b"PK\x03\x04",),
}


def ok(data: Any, message: str = "") -> dict[str, Any]:
    return {"code": "OK", "data": data, "message": message}


def err(code: str, message: str, status_code: int = 400) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"code": code, "data": None, "message": message})


class UploadTooLargeError(ValueError):
    """上传文件超出体积上限（路由层返回 HTTP 413）。"""


async def read_upload_bytes_limited(
    file: Any,
    *,
    max_mb: int | None = None,
    allowed_exts: frozenset[str] | None = None,
    chunk_size: int = 1024 * 1024,
) -> bytes:
    """分块流式读取上传文件，超过 max_mb 立即中止，避免全量读入内存导致 OOM。"""
    limit_mb = max_mb if max_mb is not None else int(os.environ.get("PLATFORM_MAX_UPLOAD_MB", "20"))
    limit_bytes = max(1, limit_mb) * 1024 * 1024
    buf = bytearray()
    while True:
        chunk = await file.read(chunk_size)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > limit_bytes:
            raise UploadTooLargeError(
                f"上传文件超出体积上限（最大允许 {limit_mb} MB），已中止读取"
            )
    content = bytes(buf)
    validate_upload_bytes(getattr(file, "filename", None), content, max_mb=limit_mb, allowed_exts=allowed_exts)
    return content


def validate_upload_bytes(
    filename: str | None,
    content: bytes,
    *,
    max_mb: int | None = None,
    allowed_exts: frozenset[str] | None = None,
) -> None:
    """生产级上传文件防崩护栏：硬限制体积上限 + 扩展名白名单 + 关键二进制文件头魔数校验。"""
    limit_mb = max_mb if max_mb is not None else int(os.environ.get("PLATFORM_MAX_UPLOAD_MB", "20"))
    limit_bytes = max(1, limit_mb) * 1024 * 1024
    if not content:
        raise ValueError("上传文件内容为空")
    if len(content) > limit_bytes:
        raise UploadTooLargeError(
            f"上传文件超出体积上限（最大允许 {limit_mb} MB，当前 {len(content) / (1024 * 1024):.1f} MB）"
        )

    ext = Path(filename or "").suffix.lower()
    exts = allowed_exts or ALLOWED_UPLOAD_EXTS
    if not ext or ext not in exts:
        raise ValueError(f"不支持或缺少文件扩展名：{ext or '(空)'}（允许：{', '.join(sorted(exts))}）")

    sigs = _MAGIC_SIGNATURES.get(ext)
    if sigs and len(content) >= 4 and not any(content.startswith(s) for s in sigs):
        raise ValueError(f"文件内容头与扩展名 {ext} 不匹配，疑似伪造或损坏文件，已拦截")
    if ext == ".xls" and not content.startswith(b"\xd0\xcf\x11\xe0"):
        raise ValueError("文件内容头与扩展名 .xls (OLE2) 不匹配，已拦截")
    if ext == ".webp" and not (len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP"):
        raise ValueError("文件内容头与扩展名 .webp 不匹配，已拦截")
