"""APS 产线产能、工作日历、停机窗口、SKU 节拍与安全库存平衡路由。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from backend.app.api.auth_guard import (
    trusted_actor_name,
    ROLE_ALL_OPERATORS,
    ROLE_APS_WRITE,
    require_roles,
)
from backend.app.api.deps import err, ok
from backend.app.api.routers._common import _ensure_plan_version_writable
from backend.app.db.connection import db_session
from backend.app.services import aps

router = APIRouter()


class ApsCreateLineReq(BaseModel):
    line_name: str
    factory_code: str = ""
    category: str = "通用"
    hours_per_day: float = Field(default=8.0, ge=4.0, le=24.0)
    workdays_per_wk: int = Field(default=6, ge=1, le=7)
    net_rate: float = Field(default=95.0, gt=0)
    changeover_min: float = Field(default=15.0, ge=0.0)
    actor: str = "排程主管"


class LineCapacityUpdateReq(BaseModel):
    daily_capacity_cases: float | None = Field(default=None, gt=0)
    net_rate: float | None = Field(default=None, gt=0)
    hours_per_day: float | None = Field(default=None, ge=4.0, le=20.0)
    factory: str = "all"
    actor: str = "排程员"


class DowntimeUpdateReq(BaseModel):
    start_date: str | None = None
    impact_h: float | None = Field(default=None, ge=1.0, le=16.0)
    factory: str = "all"
    actor: str = "排程员"


class SkuLineRateReq(BaseModel):
    sku_id: str
    line_code: str
    net_rate: float | None = Field(default=None, gt=0)
    eff_factor: float | None = Field(default=None, gt=0)
    factory: str = "all"
    actor: str = "排程员"


class DailyCalendarReq(BaseModel):
    plan_date: str
    shift_mode: str = "standard"
    base_hours: float | None = Field(default=None, ge=0.0, le=24.0)
    overtime_hours: float | None = Field(default=None, ge=0.0, le=12.0)
    is_off: bool = False
    notes: str = ""
    factory: str = "all"
    actor: str = "排程员"


class DowntimeCreateReq(BaseModel):
    line_code: str
    down_type: str = "计划检修"
    start_date: str
    impact_h: float = Field(default=4.0, ge=0.5, le=24.0)
    reason: str = ""
    event_category: str = ""
    source: str = ""
    degraded_speed_pct: int = Field(default=100, ge=40, le=100)
    factory: str = "all"
    actor: str = "排程员"


class DowntimeLifecycleReq(BaseModel):
    action: str  # early_recovery | extend_ettr | degrade_speed | convert_pdm_to_pm
    delta_hours: float = Field(default=2.0, ge=0.5, le=16.0)
    actual_hours: float | None = Field(default=None, ge=0.0, le=24.0)
    degraded_speed_pct: int = Field(default=70, ge=40, le=95)
    target_date: str | None = None
    impact_h: float | None = Field(default=None, ge=0.5, le=24.0)
    reason: str = ""
    factory: str = "all"
    actor: str = "排程员"


class LineCalendarPolicyReq(BaseModel):
    continuous_ops: bool = False
    rest_weekday: int = 6
    parallel_stations: int | None = None
    factory: str = "all"
    actor: str = "排程员"


class ParallelAddSkuReq(BaseModel):
    sku_id: str
    plan_date: str
    qty: float = 500.0
    station_slot: int = 2
    overlap_ratio: float = 0.35
    ss_borrow_qty: float = 0.0
    replenish_date: str = ""
    due_date: str = ""
    note: str = ""
    factory: str = "all"
    actor: str = "排程员"


class SsBalanceApplyReq(BaseModel):
    adjustments: list[dict[str, Any]]
    factory: str = "all"
    actor: str = "排程员"


class DailyCalendarBatchReq(BaseModel):
    plan_dates: list[str]
    shift_mode: str = "standard"
    base_hours: float | None = Field(default=None, ge=0.0, le=24.0)
    overtime_hours: float | None = Field(default=None, ge=0.0, le=12.0)
    is_off: bool = False
    notes: str = ""
    factory: str = "all"
    actor: str = "排程员"


@router.put("/aps/lines/{line_code}/capacity")
def aps_update_line_capacity(
    line_code: str,
    body: LineCapacityUpdateReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    from backend.app.services import aps_closed_loop

    try:
        with db_session() as conn:
            return ok(
                aps_closed_loop.update_line_capacity(
                    conn,
                    line_code=line_code,
                    daily_capacity_cases=body.daily_capacity_cases,
                    net_rate=body.net_rate,
                    hours_per_day=body.hours_per_day,
                    factory=body.factory,
                    actor=trusted_actor_name(_user),
                )
            )
    except ValueError as exc:
        return err("LINE_CAPACITY_ERROR", str(exc), 422)


@router.put("/aps/downtime/{downtime_id}")
def aps_update_downtime_window(
    downtime_id: int,
    body: DowntimeUpdateReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    from backend.app.services import aps_closed_loop

    try:
        with db_session() as conn:
            return ok(
                aps_closed_loop.update_downtime_window(
                    conn,
                    downtime_id=downtime_id,
                    start_date=body.start_date,
                    impact_h=body.impact_h,
                    factory=body.factory,
                    actor=trusted_actor_name(_user),
                )
            )
    except ValueError as exc:
        return err("DOWNTIME_UPDATE_ERROR", str(exc), 422)


@router.put("/aps/lines/{line_code}/calendar-policy")
def aps_update_line_calendar_policy(
    line_code: str,
    body: LineCalendarPolicyReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    from backend.app.services import aps_closed_loop

    try:
        with db_session() as conn:
            return ok(
                aps_closed_loop.update_line_calendar_policy(
                    conn,
                    line_code=line_code,
                    continuous_ops=body.continuous_ops,
                    rest_weekday=body.rest_weekday,
                    parallel_stations=body.parallel_stations,
                    factory=body.factory,
                    actor=trusted_actor_name(_user),
                )
            )
    except ValueError as exc:
        return err("LINE_CALENDAR_POLICY_ERROR", str(exc), 422)


@router.post("/aps/lines/{line_code}/parallel-add")
def aps_parallel_add_sku(
    line_code: str,
    body: ParallelAddSkuReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    from backend.app.services import aps_closed_loop

    try:
        with db_session() as conn:
            return ok(
                aps_closed_loop.parallel_add_sku_to_line(
                    conn,
                    line_code=line_code,
                    sku_id=body.sku_id,
                    plan_date=body.plan_date,
                    qty=body.qty,
                    station_slot=body.station_slot,
                    overlap_ratio=body.overlap_ratio,
                    ss_borrow_qty=body.ss_borrow_qty,
                    replenish_date=body.replenish_date,
                    due_date=body.due_date,
                    note=body.note,
                    factory=body.factory,
                    actor=trusted_actor_name(_user),
                )
            )
    except ValueError as exc:
        return err("PARALLEL_ADD_ERROR", str(exc), 422)


@router.get("/aps/safety-stock-balance")
def aps_get_safety_stock_balance(factory: str = Query(default="all")) -> Any:
    from backend.app.services import aps_closed_loop

    with db_session() as conn:
        return ok(aps_closed_loop.get_safety_stock_balance_board(conn, factory=factory))


@router.post("/aps/safety-stock-balance/apply")
def aps_apply_safety_stock_balance(
    body: SsBalanceApplyReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    from backend.app.services import aps_closed_loop

    try:
        with db_session() as conn:
            return ok(
                aps_closed_loop.apply_safety_stock_balance(
                    conn,
                    adjustments=body.adjustments,
                    factory=body.factory,
                    actor=trusted_actor_name(_user),
                )
            )
    except ValueError as exc:
        return err("SS_BALANCE_ERROR", str(exc), 422)


@router.put("/aps/sku-rates")
def aps_update_sku_rate(
    body: SkuLineRateReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    from backend.app.services import aps_closed_loop

    try:
        with db_session() as conn:
            return ok(
                aps_closed_loop.update_sku_line_rate(
                    conn,
                    sku_id=body.sku_id,
                    line_code=body.line_code,
                    net_rate=body.net_rate,
                    eff_factor=body.eff_factor,
                    factory=body.factory,
                    actor=trusted_actor_name(_user),
                )
            )
    except ValueError as exc:
        return err("SKU_RATE_ERROR", str(exc), 422)


@router.put("/aps/lines/{line_code}/daily-calendar")
def aps_update_daily_calendar(
    line_code: str,
    body: DailyCalendarReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    from backend.app.services import aps_closed_loop

    try:
        with db_session() as conn:
            return ok(
                aps_closed_loop.update_line_daily_calendar(
                    conn,
                    line_code=line_code,
                    plan_date=body.plan_date,
                    shift_mode=body.shift_mode,
                    base_hours=body.base_hours,
                    overtime_hours=body.overtime_hours,
                    is_off=body.is_off,
                    notes=body.notes,
                    factory=body.factory,
                    actor=trusted_actor_name(_user),
                )
            )
    except ValueError as exc:
        return err("DAILY_CALENDAR_ERROR", str(exc), 422)


@router.put("/aps/lines/{line_code}/daily-calendar-batch")
def aps_update_daily_calendar_batch(
    line_code: str,
    body: DailyCalendarBatchReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    from backend.app.services import aps_closed_loop

    try:
        with db_session() as conn:
            return ok(
                aps_closed_loop.update_line_daily_calendar_batch(
                    conn,
                    line_code=line_code,
                    plan_dates=body.plan_dates,
                    shift_mode=body.shift_mode,
                    base_hours=body.base_hours,
                    overtime_hours=body.overtime_hours,
                    is_off=body.is_off,
                    notes=body.notes,
                    factory=body.factory,
                    actor=trusted_actor_name(_user),
                )
            )
    except ValueError as exc:
        return err("DAILY_CALENDAR_BATCH_ERROR", str(exc), 422)


@router.post("/aps/downtime")
def aps_create_downtime(
    body: DowntimeCreateReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    from backend.app.services import aps_closed_loop

    try:
        with db_session() as conn:
            return ok(
                aps_closed_loop.create_downtime_event(
                    conn,
                    line_code=body.line_code,
                    down_type=body.down_type,
                    start_date=body.start_date,
                    impact_h=body.impact_h,
                    reason=body.reason,
                    event_category=body.event_category,
                    source=body.source,
                    degraded_speed_pct=body.degraded_speed_pct,
                    factory=body.factory,
                    actor=trusted_actor_name(_user),
                )
            )
    except ValueError as exc:
        return err("DOWNTIME_CREATE_ERROR", str(exc), 422)


@router.post("/aps/downtime/{downtime_id}/lifecycle")
def aps_downtime_lifecycle(
    downtime_id: int,
    body: DowntimeLifecycleReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    from backend.app.services import aps_closed_loop

    try:
        with db_session() as conn:
            return ok(
                aps_closed_loop.update_downtime_lifecycle(
                    conn,
                    downtime_id=downtime_id,
                    action=body.action,
                    delta_hours=body.delta_hours,
                    actual_hours=body.actual_hours,
                    degraded_speed_pct=body.degraded_speed_pct,
                    target_date=body.target_date,
                    impact_h=body.impact_h,
                    reason=body.reason,
                    factory=body.factory,
                    actor=trusted_actor_name(_user),
                )
            )
    except ValueError as exc:
        return err("DOWNTIME_LIFECYCLE_ERROR", str(exc), 422)


@router.delete("/aps/downtime/{downtime_id}")
def aps_delete_downtime(
    downtime_id: int,
    factory: str = Query(default="all"),
    actor: str = Query(default="排程员"),
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    from backend.app.services import aps_closed_loop

    try:
        with db_session() as conn:
            return ok(
                aps_closed_loop.delete_downtime_event(
                    conn,
                    downtime_id=downtime_id,
                    factory=factory,
                    actor=actor,
                )
            )
    except ValueError as exc:
        return err("DOWNTIME_DELETE_ERROR", str(exc), 422)


@router.post("/aps/lines")
def aps_create_production_line(
    body: ApsCreateLineReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "排程主管", "数据管理员")),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                aps.create_production_line(
                    conn,
                    line_name=body.line_name,
                    factory_code=body.factory_code,
                    category=body.category,
                    hours_per_day=body.hours_per_day,
                    workdays_per_wk=body.workdays_per_wk,
                    net_rate=body.net_rate,
                    changeover_min=body.changeover_min,
                    actor=trusted_actor_name(_user),
                )
            )
    except ValueError as exc:
        return err("APS_CREATE_LINE_ERROR", str(exc), 422)
