"""Wave P3 平台可扩展性路由：统一约束插件中心、三层配置继承溯源、条件规则、租户 UDF 属性与双模滚动客户预测。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from backend.app.api.auth_guard import (
    require_authenticated_in_production,
    require_roles,
    trusted_actor_name,
)
from backend.app.api.deps import err, ok
from backend.app.db.connection import db_read_session, db_session
from backend.app.services import platform_config_engine, udf_schema

router = APIRouter()
_ADMIN_WRITE_ROLES = ("管理层", "数据管理员")


class ScopedRuleReq(BaseModel):
    rule_key: str
    scope: dict[str, Any] = Field(default_factory=dict)
    value: Any = None
    priority: int = 10
    is_enabled: bool = True
    description: str = ""


class ScopedEvalReq(BaseModel):
    rule_key: str
    context: dict[str, Any] = Field(default_factory=dict)
    fallback_value: Any = None


class UdfDefReq(BaseModel):
    entity_type: str = "sku"
    attr_key: str
    attr_label: str
    data_type: str = "text"
    enum_options: list[str] = Field(default_factory=list)
    is_changeover_dim: bool = False
    show_in_table: bool = True
    default_val: str = ""


class UdfValuesReq(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)


class AttrChangeoverRuleReq(BaseModel):
    attr_key: str
    from_val: str
    to_val: str
    changeover_min: float = Field(ge=0, default=15.0)
    requires_clean: bool = False
    notes: str = ""


class RollingForecastImportReq(BaseModel):
    rows: list[dict[str, Any]] = Field(default_factory=list)


# ── Unified Constraints & 3-Layer Effective Config ───────────────────────────


@router.get("/platform/constraints", dependencies=[Depends(require_authenticated_in_production)])
def list_constraints_api() -> dict[str, Any]:
    with db_read_session() as conn:
        return ok(platform_config_engine.list_unified_constraint_plugins(conn))


@router.get("/platform/effective-config", dependencies=[Depends(require_authenticated_in_production)])
def get_effective_config_api() -> dict[str, Any]:
    with db_read_session() as conn:
        return ok(platform_config_engine.resolve_effective_config(conn))


@router.get("/platform/effective-config/diff", dependencies=[Depends(require_authenticated_in_production)])
def get_effective_config_diff_api(target_pack_id: str = Query(...)) -> Any:
    try:
        with db_read_session() as conn:
            return ok(platform_config_engine.preview_pack_switch_diff(conn, target_pack_id))
    except ValueError as exc:
        return err("INVALID_PACK", str(exc), 422)


# ── Scoped Conditional Policy Rules ──────────────────────────────────────────


@router.get("/platform/scoped-rules", dependencies=[Depends(require_authenticated_in_production)])
def list_scoped_rules_api(rule_key: str | None = Query(default=None)) -> dict[str, Any]:
    with db_read_session() as conn:
        return ok({"items": platform_config_engine.list_scoped_rules(conn, rule_key=rule_key)})


@router.post("/platform/scoped-rules")
def create_scoped_rule_api(body: ScopedRuleReq, user: dict[str, Any] = Depends(require_roles(*_ADMIN_WRITE_ROLES))) -> Any:
    try:
        with db_session() as conn:
            return ok(platform_config_engine.upsert_scoped_rule(conn, body.model_dump(), actor=trusted_actor_name(user)))
    except ValueError as exc:
        return err("INVALID_RULE", str(exc), 422)


@router.delete("/platform/scoped-rules/{rule_id}")
def delete_scoped_rule_api(rule_id: int, user: dict[str, Any] = Depends(require_roles(*_ADMIN_WRITE_ROLES))) -> Any:
    try:
        with db_session() as conn:
            return ok(platform_config_engine.delete_scoped_rule(conn, rule_id, actor=trusted_actor_name(user)))
    except ValueError as exc:
        return err("NOT_FOUND", str(exc), 422)


@router.post("/platform/scoped-rules/evaluate")
def evaluate_scoped_rule_api(body: ScopedEvalReq, user: dict[str, Any] = Depends(require_roles(*_ADMIN_WRITE_ROLES))) -> dict[str, Any]:
    with db_read_session() as conn:
        return ok(platform_config_engine.resolve_scoped_policy_value(conn, body.rule_key, body.context, body.fallback_value))


# ── Tenant UDF Schema & Attribute-Driven Changeover Matrix ───────────────────


@router.get("/platform/udf/definitions", dependencies=[Depends(require_authenticated_in_production)])
def list_udf_defs_api(entity_type: str | None = Query(default=None)) -> dict[str, Any]:
    with db_read_session() as conn:
        return ok({"items": udf_schema.list_udf_definitions(conn, entity_type=entity_type)})


@router.post("/platform/udf/definitions")
def upsert_udf_def_api(body: UdfDefReq, user: dict[str, Any] = Depends(require_roles(*_ADMIN_WRITE_ROLES))) -> Any:
    try:
        with db_session() as conn:
            return ok(udf_schema.upsert_udf_definition(conn, body.model_dump(), actor=trusted_actor_name(user)))
    except ValueError as exc:
        return err("INVALID_UDF", str(exc), 422)


@router.delete("/platform/udf/definitions/{entity_type}/{attr_key}")
def delete_udf_def_api(entity_type: str, attr_key: str, user: dict[str, Any] = Depends(require_roles(*_ADMIN_WRITE_ROLES))) -> Any:
    try:
        with db_session() as conn:
            return ok(udf_schema.delete_udf_definition(conn, entity_type, attr_key, actor=trusted_actor_name(user)))
    except ValueError as exc:
        return err("NOT_FOUND", str(exc), 422)


@router.get("/platform/udf/values/{entity_type}", dependencies=[Depends(require_authenticated_in_production)])
def get_udf_values_api(entity_type: str, entity_id: str | None = Query(default=None)) -> dict[str, Any]:
    with db_read_session() as conn:
        return ok({"entity_type": entity_type, "values": udf_schema.get_entity_udf_values(conn, entity_type, entity_id=entity_id)})


@router.put("/platform/udf/values/{entity_type}/{entity_id}")
def set_udf_values_api(entity_type: str, entity_id: str, body: UdfValuesReq, user: dict[str, Any] = Depends(require_roles(*_ADMIN_WRITE_ROLES))) -> Any:
    try:
        with db_session() as conn:
            return ok({"entity_type": entity_type, "entity_id": entity_id, "values": udf_schema.set_entity_udf_values(conn, entity_type, entity_id, body.values, actor=trusted_actor_name(user))})
    except ValueError as exc:
        return err("INVALID_UDF_VALUE", str(exc), 422)


@router.get("/platform/udf/changeover-rules", dependencies=[Depends(require_authenticated_in_production)])
def list_attr_chg_rules_api(attr_key: str | None = Query(default=None)) -> dict[str, Any]:
    with db_read_session() as conn:
        return ok({"items": udf_schema.list_attr_changeover_rules(conn, attr_key=attr_key)})


@router.post("/platform/udf/changeover-rules")
def upsert_attr_chg_rule_api(body: AttrChangeoverRuleReq, user: dict[str, Any] = Depends(require_roles(*_ADMIN_WRITE_ROLES))) -> Any:
    try:
        with db_session() as conn:
            return ok(udf_schema.upsert_attr_changeover_rule(conn, body.model_dump(), actor=trusted_actor_name(user)))
    except ValueError as exc:
        return err("INVALID_RULE", str(exc), 422)


@router.delete("/platform/udf/changeover-rules/{rule_id}")
def delete_attr_chg_rule_api(rule_id: int, user: dict[str, Any] = Depends(require_roles(*_ADMIN_WRITE_ROLES))) -> Any:
    try:
        with db_session() as conn:
            return ok(udf_schema.delete_attr_changeover_rule(conn, rule_id, actor=trusted_actor_name(user)))
    except ValueError as exc:
        return err("NOT_FOUND", str(exc), 422)


@router.get("/platform/udf/changeover-preview", dependencies=[Depends(require_authenticated_in_production)])
def preview_attr_chg_api(from_sku_id: str = Query(...), to_sku_id: str = Query(...)) -> dict[str, Any]:
    with db_read_session() as conn:
        return ok(udf_schema.compute_attribute_changeover(conn, from_sku_id, to_sku_id))


# ── P1-5 Dual-Mode Demand: Rolling Customer Forecast ─────────────────────────


@router.get("/platform/demand/rolling-forecast", dependencies=[Depends(require_authenticated_in_production)])
def get_rolling_forecast_api(customer: str | None = Query(default=None)) -> dict[str, Any]:
    with db_read_session() as conn:
        return ok(platform_config_engine.compute_debiased_rolling_demand(conn, customer=customer))


@router.post("/platform/demand/rolling-forecast")
def import_rolling_forecast_api(body: RollingForecastImportReq, user: dict[str, Any] = Depends(require_roles(*_ADMIN_WRITE_ROLES))) -> Any:
    try:
        with db_session() as conn:
            return ok(platform_config_engine.import_rolling_customer_forecasts(conn, body.rows, actor=trusted_actor_name(user)))
    except ValueError as exc:
        return err("INVALID_FORECAST", str(exc), 422)
