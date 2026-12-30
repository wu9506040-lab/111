"""Wave 6 半成品（SFG）、360° 商品画像与产线支持工艺子路由。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from backend.app.api.auth_guard import require_authenticated_in_production, require_roles
from backend.app.api.deps import err, ok
from backend.app.db.connection import db_session
from backend.app.services import sku_profile_sfg

router = APIRouter()

_MASTER_WRITE_ROLES = ("管理层", "数据管理员")


@router.get("/master-data/semi-finished", dependencies=[Depends(require_authenticated_in_production)])
def md_list_semi_finished() -> dict[str, Any]:
    with db_session() as conn:
        return ok({"items": sku_profile_sfg.list_semi_finished_goods(conn)})


@router.get("/master-data/skus/{sku_id}/profile", dependencies=[Depends(require_authenticated_in_production)])
def md_get_sku_profile(sku_id: str) -> Any:
    try:
        with db_session() as conn:
            return ok(sku_profile_sfg.get_sku_profile(conn, sku_id))
    except ValueError as exc:
        return err("NOT_FOUND", str(exc), 404)


@router.put("/master-data/skus/{sku_id}/profile")
def md_update_sku_profile(
    sku_id: str,
    body: dict[str, Any],
    user: dict[str, Any] = Depends(require_roles(*_MASTER_WRITE_ROLES)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                sku_profile_sfg.update_sku_profile(
                    conn,
                    sku_id,
                    body,
                    actor=str(user.get("display_name") or "工艺工程师"),
                )
            )
    except ValueError as exc:
        return err("INVALID_REFERENCE", str(exc), 422)


@router.put("/master-data/lines/{line_code}/processes")
def md_update_line_processes(
    line_code: str,
    body: dict[str, Any],
    user: dict[str, Any] = Depends(require_roles(*_MASTER_WRITE_ROLES)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                sku_profile_sfg.update_line_processes(
                    conn,
                    line_code,
                    body,
                    actor=str(user.get("display_name") or "工艺工程师"),
                )
            )
    except ValueError as exc:
        return err("INVALID_REFERENCE", str(exc), 422)
