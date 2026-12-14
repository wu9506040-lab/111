"""基于角色的细粒度权限守卫（RBAC）：校验 X-Platform-Token 与岗位白名单，越权返回 403 并记审计。"""

from __future__ import annotations

from typing import Any, Callable

from fastapi import Header, HTTPException

from backend.app.db import security
from backend.app.db.connection import append_audit, db_session

# 4 大岗位页面访问范围与能力说明（/governance 为双层治理中心，替代原 /config、/ops 两个入口）
ROLE_ALLOWED_ROUTES: dict[str, list[str]] = {
    "管理层": ["/", "/ops", "/demand", "/sop", "/aps", "/execution", "/config", "/governance"],
    "需求计划员": ["/", "/ops", "/demand", "/sop", "/config", "/governance"],
    "排程主管": ["/", "/ops", "/sop", "/aps", "/execution", "/governance"],
    "数据管理员": ["/", "/ops", "/config", "/demand", "/governance"],
}

# 统一业务域写操作角色矩阵（杜绝裸奔接口与散落硬编码角色名）
ROLE_ADMIN: tuple[str, ...] = ("管理层",)
ROLE_DEMAND_WRITE: tuple[str, ...] = ("管理层", "需求计划员")
ROLE_SOP_WRITE: tuple[str, ...] = ("管理层", "需求计划员", "排程主管")
ROLE_APS_WRITE: tuple[str, ...] = ("管理层", "排程主管")
ROLE_EXEC_WRITE: tuple[str, ...] = ("管理层", "排程主管")
ROLE_DATA_WRITE: tuple[str, ...] = ("管理层", "数据管理员")
ROLE_DATA_OR_DEMAND: tuple[str, ...] = ("管理层", "数据管理员", "需求计划员")
ROLE_ALL_OPERATORS: tuple[str, ...] = ("管理层", "需求计划员", "排程主管", "数据管理员")


def resolve_request_user(
    x_platform_token: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    """解析请求头中的签名会话令牌（兼容 X-Platform-Token 与 Authorization: Bearer）；生产模式强制校验。"""
    from backend.app.config import get_settings

    raw_token = (x_platform_token or "").strip()
    if not raw_token and authorization and authorization.lower().startswith("bearer "):
        raw_token = authorization[7:].strip()

    if not raw_token:
        if get_settings().platform_env == "production":
            raise HTTPException(status_code=401, detail="生产模式要求携带有效的 X-Platform-Token 登录凭证")
        return {
            "user_id": "U-ADMIN",
            "username": "admin",
            "display_name": "张厂长（全局管理）",
            "role": "管理层",
            "allowed_routes": ROLE_ALLOWED_ROUTES["管理层"],
            "authenticated": False,
        }
    verified = security.verify_session_token(raw_token)
    if not verified:
        raise HTTPException(status_code=401, detail="会话令牌无效或已过期，请重新切换角色或登录")
    role = verified["role"]
    return {
        **verified,
        "allowed_routes": ROLE_ALLOWED_ROUTES.get(role, ["/"]),
        "authenticated": True,
    }


def require_roles(*allowed_roles: str) -> Callable[..., dict[str, Any]]:
    """FastAPI 依赖工厂：校验当前会话角色是否在允许列表中，越权时返回 403 并写入审计日志。"""
    allowed_set = set(allowed_roles)

    def _checker(
        x_platform_token: str | None = Header(default=None),
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        user = resolve_request_user(x_platform_token=x_platform_token, authorization=authorization)
        if user["role"] not in allowed_set:
            try:
                with db_session() as conn:
                    append_audit(
                        conn,
                        actor=f"{user['username']}({user['role']})",
                        action_type="RBAC越权拦截",
                        target_obj=",".join(sorted(allowed_set)),
                        before_val=user["role"],
                        after_val="403 FORBIDDEN",
                        approval_status="已拦截",
                        notes=f"当前角色「{user['role']}」无权执行此高危操作",
                    )
            except Exception:
                pass
            raise HTTPException(
                status_code=403,
                detail=f"权限不足：当前身份为「{user['role']}」，此操作仅限「{' / '.join(allowed_roles)}」执行",
            )
        return user

    return _checker
