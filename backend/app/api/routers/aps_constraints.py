"""APS 企业级硬约束、MTTR、WIP 报工、QMS 隔离与替代 BOM 路由。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import BaseModel

from backend.app.api.auth_guard import (
    trusted_actor_name,
    ROLE_APS_WRITE,
    require_roles,
)
from backend.app.api.deps import err, ok
from backend.app.api.routers._common import _ensure_plan_version_writable
from backend.app.db.connection import db_session

router = APIRouter()

class ApplyAltBomReq(BaseModel):
    mo_id: str
    primary_material_id: str
    alt_material_id: str = ""
    actor: str = "计划员"


@router.post("/aps/alt-bom/apply")
def api_apply_alt_bom_unlock(
    req: ApplyAltBomReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> dict[str, Any]:
    from backend.app.services import alt_bom as alt_bom_svc

    with db_session() as conn:
        try:
            _ensure_plan_version_writable(conn, "aps")
            res = alt_bom_svc.apply_alt_bom_unlock(
                conn,
                mo_id=req.mo_id,
                primary_material_id=req.primary_material_id,
                alt_material_id=req.alt_material_id,
                actor=trusted_actor_name(_user),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ok(res)


@router.get("/aps/bom-explode")
def api_v127_bom_explode(
    sku_id: str = Query(default="SKU-1001"),
    order_qty: float = Query(default=500.0, gt=0),
) -> dict[str, Any]:
    from backend.app.services import alt_bom as alt_bom_svc
    with db_session() as conn:
        return ok(alt_bom_svc.explode_multilevel_bom(conn, sku_id=sku_id, order_qty=order_qty))


@router.get("/aps/alt-bom/options")
def api_v127_alt_bom_options(factory: str = Query(default="all")) -> dict[str, Any]:
    from backend.app.services import alt_bom as alt_bom_svc
    with db_session() as conn:
        return ok(alt_bom_svc.evaluate_alt_bom_options(conn, factory=factory))


@router.post("/aps/alt-bom/unlock")
def api_v127_alt_bom_unlock(
    payload: dict[str, Any],
    user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    from backend.app.services import alt_bom as alt_bom_svc
    try:
        with db_session() as conn:
            _ensure_plan_version_writable(conn, "aps")
            return ok(
                alt_bom_svc.apply_alt_bom_unlock(
                    conn,
                    mo_id=str(payload.get("mo_id") or ""),
                    primary_material_id=str(payload.get("primary_material_id") or ""),
                    alt_material_id=str(payload.get("alt_material_id") or ""),
                    actor=str(user.get("display_name") or "APS计划员"),
                )
            )
    except ValueError as exc:
        return err("ALT_BOM_UNLOCK_ERROR", str(exc), 422)


@router.get("/aps/enterprise-constraints")
def api_v13_enterprise_constraints(
    factory: str = Query(default="all"),
) -> Any:
    from backend.app.services import aps as aps_svc
    from backend.app.services import aps_enterprise_constraints as ec_svc

    with db_session() as conn:
        ec_svc.ensure_v13_tables(conn)
        ov = aps_svc.get_aps_overview(conn, factory=factory)
        active_plan = ov.get("active_plan") or {}
        start_date = str(ov.get("start_date") or "2026-12-07")
        snapshot = active_plan.get("enterprise_constraints") or ec_svc.get_enterprise_constraints_snapshot(
            conn,
            active_plan=active_plan,
            start_date=start_date,
            factory=factory,
        )
        dt_rows = conn.execute(
            """
            SELECT id, line_code, down_type, start_date, impact_h, reason, status,
                   COALESCE(confirm_stage, 'T0_REPORTED') AS confirm_stage,
                   COALESCE(fault_category, '') AS fault_category,
                   COALESCE(spare_in_stock, 1) AS spare_in_stock,
                   COALESCE(estimated_mttr_p50, 0) AS estimated_mttr_p50,
                   COALESCE(estimated_mttr_p80, 0) AS estimated_mttr_p80,
                   COALESCE(actual_hours, 0) AS actual_hours,
                   COALESCE(last_confirmed_at, '') AS last_confirmed_at
            FROM downtime_events
            ORDER BY id DESC LIMIT 30
            """
        ).fetchall()
        downtimes = [dict(r) for r in dt_rows]

        wo_rows = conn.execute(
            """
            SELECT mo_id, sku_id, sku_name, line_code, plan_qty, plan_hours,
                   COALESCE(completed_qty, 0) AS completed_qty,
                   COALESCE(wip_status, 'PLANNED') AS wip_status,
                   due_date
            FROM work_orders
            ORDER BY CASE WHEN COALESCE(completed_qty, 0) > 0 THEN 0 ELSE 1 END, due_date ASC
            LIMIT 30
            """
        ).fetchall()
        work_orders = [dict(r) for r in wo_rows]

        mttr_profiles = {
            lc: ec_svc.get_mttr_recommendation(conn, line_code=lc)
            for lc in ("L1", "L2", "L3", "L4", "L5", "L6")
        }
        return ok({
            "factory": factory,
            "snapshot": snapshot,
            "downtimes": downtimes,
            "work_orders": work_orders,
            "mttr_profiles": mttr_profiles,
        })


@router.get("/aps/mttr-profile/{line_code}")
def api_v13_mttr_profile(
    line_code: str,
    fault_category: str | None = Query(default=None),
) -> Any:
    from backend.app.services import aps_enterprise_constraints as ec_svc

    with db_session() as conn:
        ec_svc.ensure_v13_tables(conn)
        return ok(ec_svc.get_mttr_recommendation(conn, line_code=line_code.upper(), fault_category=fault_category))


@router.post("/aps/downtimes/{downtime_id}/stage")
def api_v13_downtime_stage(
    downtime_id: int,
    body: dict[str, Any] = Body(...),
    user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    from backend.app.services import aps_enterprise_constraints as ec_svc

    try:
        with db_session() as conn:
            res = ec_svc.advance_downtime_stage(
                conn,
                downtime_id=downtime_id,
                stage=str(body.get("stage") or body.get("target_stage") or "T1_TRIAGED"),
                fault_category=str(body["fault_category"]) if body.get("fault_category") else None,
                confirmed_hours=float(body["confirmed_hours"]) if body.get("confirmed_hours") is not None else (
                    float(body["confirmed_eta_h"]) if body.get("confirmed_eta_h") is not None else None
                ),
                spare_in_stock=bool(body["spare_in_stock"]) if body.get("spare_in_stock") is not None else None,
                actual_hours=float(body["actual_hours"]) if body.get("actual_hours") is not None else (
                    float(body["actual_repair_h"]) if body.get("actual_repair_h") is not None else None
                ),
                mwt_hours=float(body["mwt_hours"]) if body.get("mwt_hours") is not None else None,
                reason=str(body.get("reason") or body.get("note") or ""),
                actor=str(user.get("display_name") or "设备班长"),
            )
            from backend.app.db.cache import bump_write_version; bump_write_version(conn)
            return ok(res)
    except ValueError as exc:
        return err("DOWNTIME_STAGE_ERROR", str(exc), 400)


@router.post("/aps/work-orders/{mo_id}/wip-progress")
def api_v13_work_order_wip(
    mo_id: str,
    body: dict[str, Any] = Body(...),
    user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    from backend.app.services import aps_enterprise_constraints as ec_svc

    try:
        with db_session() as conn:
            res = ec_svc.update_work_order_wip(
                conn,
                mo_id=mo_id,
                completed_qty=float(body.get("completed_qty") or 0.0),
                wip_status=str(body["wip_status"]) if body.get("wip_status") else None,
                actor=str(user.get("display_name") or "车间班长"),
            )
            from backend.app.db.cache import bump_write_version; bump_write_version(conn)
            return ok(res)
    except ValueError as exc:
        return err("WIP_UPDATE_ERROR", str(exc), 400)


@router.post("/aps/work-orders/{mo_id}/split-wip")
def api_v13_work_order_split_wip(
    mo_id: str,
    body: dict[str, Any] = Body(default={}),
    user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    from backend.app.services import aps_enterprise_constraints as ec_svc

    try:
        with db_session() as conn:
            res = ec_svc.split_wip_work_order(
                conn,
                mo_id=mo_id,
                completed_qty=float(body["completed_qty"]) if body.get("completed_qty") is not None else None,
                actor=str(user.get("display_name") or "计划员"),
            )
            from backend.app.db.cache import bump_write_version; bump_write_version(conn)
            return ok(res)
    except ValueError as exc:
        return err("WIP_SPLIT_ERROR", str(exc), 400)


@router.post("/aps/stability-lock")
def api_v13_stability_lock(
    body: dict[str, Any] = Body(default={}),
    user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    from backend.app.services import aps_enterprise_constraints as ec_svc

    with db_session() as conn:
        res = ec_svc.acquire_stability_lock(
            conn,
            factory=str(body.get("factory") or "all"),
            line_code=str(body.get("line_code") or "all"),
            hours=float(body.get("hours") or body.get("cooldown_hours") or 4.0),
            reason=str(body.get("reason") or body.get("trigger_reason") or "APS 重排防抖冷却锁"),
            actor=str(user.get("display_name") or "计划员"),
        )
        from backend.app.db.cache import bump_write_version; bump_write_version(conn)
        return ok(res)


@router.post("/aps/qms/holds")
def api_v131_qms_holds(
    body: dict[str, Any] = Body(...),
    user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    from backend.app.services import aps_enterprise_constraints as ec_svc

    try:
        with db_session() as conn:
            res = ec_svc.create_or_update_qms_hold(
                conn,
                action=str(body.get("action") or "create"),
                hold_id=str(body["hold_id"]) if body.get("hold_id") else None,
                batch_no=str(body.get("batch_no") or ""),
                item_code=str(body.get("item_code") or ""),
                item_type=str(body.get("item_type") or "material"),
                item_name=str(body.get("item_name") or ""),
                quarantine_qty=float(body.get("quarantine_qty") or 0.0),
                unit=str(body.get("unit") or "kg"),
                reason=str(body.get("reason") or ""),
                mo_id=str(body.get("mo_id") or ""),
                actor=str(user.get("display_name") or "QMS质检员"),
            )
            from backend.app.db.cache import bump_write_version; bump_write_version(conn)
            return ok(res)
    except ValueError as exc:
        return err("QMS_HOLD_ERROR", str(exc), 400)


@router.post("/aps/work-orders/{mo_id}/report-scrap")
def api_v131_report_scrap(
    mo_id: str,
    body: dict[str, Any] = Body(...),
    user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    from backend.app.services import aps_enterprise_constraints as ec_svc

    try:
        with db_session() as conn:
            res = ec_svc.report_work_order_scrap(
                conn,
                mo_id=mo_id,
                scrap_qty=float(body.get("scrap_qty") or 0.0),
                reason=str(body.get("reason") or "制程质检不合格报废"),
                auto_replenish=bool(body.get("auto_replenish", True)),
                actor=str(user.get("display_name") or "车间质检"),
            )
            from backend.app.db.cache import bump_write_version; bump_write_version(conn)
            return ok(res)
    except ValueError as exc:
        return err("SCRAP_REPORT_ERROR", str(exc), 400)


@router.post("/aps/bom-precedence/{rule_id}/transfer-batch")
def api_v131_bom_transfer_batch(
    rule_id: int,
    body: dict[str, Any] = Body(...),
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    from backend.app.services import aps_enterprise_constraints as ec_svc

    try:
        with db_session() as conn:
            res = ec_svc.update_bom_transfer_batch(
                conn,
                rule_id=rule_id,
                transfer_batch_ratio=float(body.get("transfer_batch_ratio") or 0.0),
            )
            from backend.app.db.cache import bump_write_version; bump_write_version(conn)
            return ok(res)
    except ValueError as exc:
        return err("TRANSFER_BATCH_ERROR", str(exc), 400)


@router.post("/aps/subcontract/orders")
def api_v131_subcontract_dispatch(
    body: dict[str, Any] = Body(...),
    user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    from backend.app.services import aps_enterprise_constraints as ec_svc

    try:
        with db_session() as conn:
            res = ec_svc.dispatch_subcontract_order(
                conn,
                vendor_code=str(body.get("vendor_code") or "SUB-DG-PACK"),
                sku_id=str(body.get("sku_id") or "SKU-1002"),
                sku_name=str(body.get("sku_name") or ""),
                qty=float(body.get("qty") or 0.0),
                dispatch_date=str(body.get("dispatch_date") or "2026-12-09"),
                dispatch_hour=int(body.get("dispatch_hour") if body.get("dispatch_hour") is not None else 14),
                source_mo_id=str(body.get("source_mo_id") or ""),
                notes=str(body.get("notes") or ""),
                actor=str(user.get("display_name") or "计划员"),
            )
            from backend.app.db.cache import bump_write_version; bump_write_version(conn)
            return ok(res)
    except ValueError as exc:
        return err("SUBCONTRACT_ERROR", str(exc), 400)
