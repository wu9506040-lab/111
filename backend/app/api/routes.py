"""产销一体智能平台统一 REST API（/api/v1/*）薄聚合入口。

所有业务路由已按领域拆分至 backend/app/api/routers/*，本模块仅负责统一挂载
并向后兼容地导出 router 及常用路由辅助函数。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from backend.app.api.auth_guard import require_global_api_auth
from backend.app.api.routers import ALL_DOMAIN_ROUTERS
from backend.app.api.routers._common import (
    _call_with_supported_kwargs,
    _ensure_plan_version_writable,
    _validate_date_range,
    _validate_factory,
    _validate_warehouse,
)

router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_global_api_auth)])

for _sub_router in ALL_DOMAIN_ROUTERS:
    router.include_router(_sub_router)

__all__ = [
    "router",
    "_ensure_plan_version_writable",
    "_call_with_supported_kwargs",
    "_validate_date_range",
    "_validate_factory",
    "_validate_warehouse",
]
