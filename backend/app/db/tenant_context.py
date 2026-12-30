"""多租户上下文隔离与安全路由工具（PG16 Schema-per-Tenant / SQLite Per-Tenant DB）。"""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from pathlib import Path

TENANT_SLUG_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
RESERVED_TENANT_SLUGS = frozenset({
    "default",
    "public",
    "pg_catalog",
    "information_schema",
    "system",
    "admin",
    "root",
})

_CURRENT_TENANT: ContextVar[str | None] = ContextVar("smart_mfg_tenant", default=None)


def validate_tenant_slug(slug: str) -> str:
    """严格校验租户标识，仅允许小写字母开头的字母/数字/下划线（2-32 位），拦截 SQL 注入与路径穿越。"""
    clean = (slug or "").strip()
    if not clean:
        raise ValueError("租户标识不能为空")
    if clean in RESERVED_TENANT_SLUGS:
        raise ValueError(f"租户标识「{clean}」为系统保留字，请更换")
    if not TENANT_SLUG_RE.match(clean):
        raise ValueError(
            f"非法租户标识「{slug}」：仅允许小写字母开头，由小写字母、数字、下划线组成（2-32 位）"
        )
    return clean


def get_current_tenant() -> str | None:
    """返回当前请求/上下文绑定的非默认租户标识；默认主租户返回 None。"""
    return _CURRENT_TENANT.get()


def set_current_tenant(slug: str | None) -> Token[str | None]:
    """设置当前上下文租户标识并返回可恢复的 Token。"""
    if slug is None or not str(slug).strip() or str(slug).strip().lower() == "default":
        return _CURRENT_TENANT.set(None)
    return _CURRENT_TENANT.set(validate_tenant_slug(str(slug)))


def reset_current_tenant(token: Token[str | None]) -> None:
    """恢复上下文租户标识。"""
    _CURRENT_TENANT.reset(token)


@contextmanager
def tenant_scope(slug: str | None) -> Iterator[str | None]:
    """在作用域内切换当前数据库连接路由至指定租户。"""
    if slug is None or not str(slug).strip() or str(slug).strip().lower() == "default":
        tok = _CURRENT_TENANT.set(None)
        try:
            yield None
        finally:
            _CURRENT_TENANT.reset(tok)
        return
    clean = validate_tenant_slug(str(slug))
    tok = _CURRENT_TENANT.set(clean)
    try:
        yield clean
    finally:
        _CURRENT_TENANT.reset(tok)


def pg_tenant_schema_name(slug: str) -> str:
    """生成 PostgreSQL Schema-per-Tenant 安全模式名。"""
    return f"tenant_{validate_tenant_slug(slug)}"


def resolve_tenant_sqlite_path(base_db_path: Path | str, slug: str) -> Path:
    """解析 SQLite 租户隔离数据库文件路径，强制校验位于 base_dir/tenants/ 目录内。"""
    clean = validate_tenant_slug(slug)
    tenants_dir = (Path(base_db_path).resolve().parent / "tenants").resolve()
    target = (tenants_dir / f"{clean}.db").resolve()
    if target.parent != tenants_dir:
        raise ValueError(f"安全拦截：非法租户库路径「{slug}」")
    return target
