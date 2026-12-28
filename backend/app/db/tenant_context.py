"""多租户隔离上下文底座（P1 #096）：基于 ContextVar 透传当前请求租户 ID。"""

from __future__ import annotations

import contextvars
import re

_TENANT_VAR: contextvars.ContextVar[str] = contextvars.ContextVar("platform_tenant_id", default="default")
_SAFE_TENANT_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")


def sanitize_tenant_id(raw: str | None) -> str:
    val = (raw or "").strip()
    if val and _SAFE_TENANT_RE.match(val):
        return val
    return "default"


def get_current_tenant_id() -> str:
    return _TENANT_VAR.get()


def set_current_tenant_id(tenant_id: str | None) -> contextvars.Token[str]:
    return _TENANT_VAR.set(sanitize_tenant_id(tenant_id))
