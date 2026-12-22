"""产销一体智能平台统一 REST API（/api/v1/*）。"""

from __future__ import annotations

import inspect
import os
from typing import Any

from fastapi import Body, APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from backend.app.agent import ledger, llm_client, orchestrator
from backend.app.api.auth_guard import (
    ROLE_ADMIN,
    ROLE_ALL_OPERATORS,
    ROLE_APS_WRITE,
    ROLE_DATA_OR_DEMAND,
    ROLE_DATA_WRITE,
    ROLE_DEMAND_WRITE,
    ROLE_EXEC_WRITE,
    ROLE_SOP_WRITE,
    require_authenticated,
    require_roles,
    resolve_request_user,
)
from backend.app.api.deps import UploadTooLargeError, err, ok, read_upload_bytes_limited, validate_upload_bytes
from backend.app.config import get_settings
from backend.app.db.connection import append_audit, db_session
from backend.app.services import (
    aps,
    aps_orchestrator,
    autonomy_and_docs,
    cleaning_orchestrator,
    cockpit,
    config_center,
    consensus,
    core_loop,
    demand_orchestrator,
    events,
    execution,
    exporter,
    factor_studio,
    forecasting,
    governance,
    governance_center as governance_center_service,
    graph,
    importer,
    industry_intel,
    ingestion,
    proactive,
    profiles,
    sop,
    weather,
)

router = APIRouter(prefix="/api/v1")


def _ensure_plan_version_writable(conn: Any, domain: str) -> None:
    """冻结计划版本写入口拦截：目标域当前生效版本为 frozen 时抛 PlanVersionLockedError（路由层映射 422/423）。
    注：mps 与 aps 共享 work_orders 表，写 aps/mps 时同步检查两域冻结态，防止冻结 MPS 后仍从 APS 改单。
    """
    from backend.app.services import plan_versions as pv_svc

    pv_svc.ensure_plan_versions_table(conn)
    dom = (domain or "").lower().strip()
    if dom in ("aps", "mps"):
        pv_svc.ensure_version_writable(conn, domain="aps")
        pv_svc.ensure_version_writable(conn, domain="mps")
    else:
        pv_svc.ensure_version_writable(conn, domain=dom)


def _call_with_supported_kwargs(fn: Any, *args: Any, **kwargs: Any) -> Any:
    """按目标函数签名安全透传关键字参数，兼容并行演进的 service 签名。"""
    sig = inspect.signature(fn)
    params = sig.parameters
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return fn(*args, **kwargs)
    filtered = {k: v for k, v in kwargs.items() if k in params}
    return fn(*args, **filtered)


# ============================================================================
# Request Schemas
# ============================================================================


class EventDraftReq(BaseModel):
    sku_id: str
    reason: str
    start_week: str | None = None
    weeks: int = Field(default=4, ge=1, le=12)
    version: str | None = None


class EventSubmitReq(BaseModel):
    sku_id: str
    event_type: str = "促销"
    reason: str = ""
    weekly_deltas: list[dict[str, Any]]
    owner: str = "计划员"
    source: str = "AI建议"
    auto_adopt: bool = False
    ai_advice_id: str = ""


class EventDecisionReq(BaseModel):
    decision: str
    actor: str = "计划主管"
    notes: str = ""


class PipelineRunReq(BaseModel):
    trigger_by: str = "手动重算"
    actor: str = "计划员"


class ConsensusCellReq(BaseModel):
    version: str = ""
    week_start: str
    consensus_qty: float = Field(ge=0)
    sku_id: str = "ALL"
    note: str = ""
    reason_code: str = ""
    reason_text: str = ""
    confirm_freeze: bool = False
    confirm_threshold: bool = False
    dry_run: bool = False
    actor: str = "需求计划员"


class ConsensusPreviewReq(BaseModel):
    version: str = ""
    week_start: str
    consensus_qty: float = Field(ge=0)
    sku_id: str = "ALL"


class ConsensusRevertReq(BaseModel):
    log_id: str
    actor: str = "需求计划员"


class DemandBulkAdjustReq(BaseModel):
    version: str | None = None
    factory: str = "all"
    scope_type: str = "all"
    scope_value: str = ""
    sku_ids: list[str] | None = None
    weeks: list[str] | None = None
    pct: float = Field(..., ge=-50.0, le=100.0)
    note: str = ""
    actor: str = "需求计划员"


class DemandPromoReq(BaseModel):
    version: str | None = None
    factory: str = "all"
    sku_ids: list[str]
    weeks: list[str] | None = None
    lift_pct: float = Field(default=20.0, ge=-50.0, le=200.0)
    extra_qty_per_sku: float = Field(default=0.0, ge=0.0)
    discount_rate: float = Field(default=0.92, ge=0.5, le=1.0)
    promo_cost_yuan: float = Field(default=15000.0, ge=0.0)
    promo_name: str = "临时大促活动"
    actor: str = "需求计划员"


class ConsensusSplitReq(BaseModel):
    version: str = ""
    week_start: str
    actor: str = "需求计划员"


class ConsensusPublishReq(BaseModel):
    version: str = ""
    weeks: list[str] = Field(default_factory=list)
    actor: str = "需求计划员"


class ScenarioSelectReq(BaseModel):
    scenario_name: str
    actor: str = "计划员"


class AdviceAdoptReq(BaseModel):
    actor: str = "计划员"


class ApsPlanSelectReq(BaseModel):
    plan_id: str
    actor: str = "排程员"


class WorkOrderMoveReq(BaseModel):
    new_line_code: str | None = None
    new_due_date: str | None = None
    new_priority: str | None = None
    actor: str = "排程员"


class UrgentSimReq(BaseModel):
    sku_id: str
    qty: float
    due_date: str


class UrgentCommitReq(BaseModel):
    sku_id: str
    qty: float
    due_date: str
    option_id: str = "W1"
    actor: str = "排程员"


class ApsOperatorUpdateReq(BaseModel):
    is_enabled: bool | None = None
    seq_order: int | None = None
    params: dict[str, Any] | None = None
    actor: str = "计划主管"


class ApsPlaybookSaveReq(BaseModel):
    name: str
    description: str = ""
    operator_overrides: dict[str, Any] | None = None
    actor: str = "计划主管"


class ApsOrchestrateRunReq(BaseModel):
    playbook_id: str | None = None
    user_intent: str = ""
    factory: str = "all"
    horizon_days: int = Field(default=7, ge=3, le=90)
    start_date: str | None = None
    actor: str = "排程员"


class ApsCreateLineReq(BaseModel):
    line_name: str
    factory_code: str = ""
    category: str = "通用"
    hours_per_day: float = Field(default=8.0, ge=4.0, le=24.0)
    workdays_per_wk: int = Field(default=6, ge=1, le=7)
    net_rate: float = Field(default=95.0, gt=0)
    changeover_min: float = Field(default=15.0, ge=0.0)
    actor: str = "排程主管"


class ApsCreateWorkOrderReq(BaseModel):
    is_new_sku: bool = False
    sku_id: str = ""
    new_sku_name: str = ""
    category: str = ""
    line_code: str = ""
    copy_from_sku_id: str = ""
    qty: float = Field(..., gt=0)
    due_date: str
    priority: str = "高"
    actor: str = "排程主管"


class ApsBatchMoveReq(BaseModel):
    mo_ids: list[str]
    new_line_code: str | None = None
    new_due_date: str | None = None
    new_priority: str | None = None
    actor: str = "排程主管"


class ApsDraftReviewReq(BaseModel):
    decision: str
    feedback_text: str = ""
    save_as_kb_rule: bool = True
    reorchestrate: bool = False
    actor: str = "排程主管"


class ExecutionFeedbackReq(BaseModel):
    cause_code: str
    actor: str = "生产主管"


class WorkOrderReportReq(BaseModel):
    mo_id: str
    actual_qty: float = Field(..., ge=0)
    actual_hours: float = Field(..., ge=0)
    dev_cause: str = "正常"
    actor: str = "车间班长"


class MesRateCalibrateReq(BaseModel):
    line_code: str
    new_net_rate: float | None = None
    actor: str = "生产主管"


class ExperienceRouteReq(BaseModel):
    experience_text: str
    actor: str = "计划主管"


class AutonomyPolicyReq(BaseModel):
    autonomy_mode: str | None = None
    auto_clean_low_risk: bool | None = None
    max_demand_total_delta_pct: float | None = None
    max_aps_ot_cost_increase: float | None = None
    auto_adopt_clean_factors: bool | None = None
    actor: str = "管理员"


class ClarificationAnswerReq(BaseModel):
    answer_value: str = ""
    ignore: bool = False
    actor: str = "计划主管"


class AutoPlanScheduleReq(BaseModel):
    is_enabled: bool | None = None
    cadence: str | None = None
    run_weekday: int | None = None
    run_time: str | None = None
    interval_hours: int | None = None
    factory: str | None = None
    actor: str = "计划主管"


class AutoPlanRunReq(BaseModel):
    factory: str = "all"
    trigger_source: str = "手动一键"
    actor: str = "计划主管"


class RuleDocTextReq(BaseModel):
    filename: str = "企业规则制度.md"
    raw_text: str
    auto_apply: bool = False
    actor: str = "计划主管"


class CleaningOpUpdateReq(BaseModel):
    is_enabled: bool | None = None
    params: dict[str, Any] | None = None
    actor: str = "数据管理员"


class CleaningDiagnoseReq(BaseModel):
    playbook_id: str | None = None
    user_intent: str = ""
    auto_execute: bool = False
    actor: str = "数据管理员"


class CleaningApplyReq(BaseModel):
    decision: str = "approve"
    feedback_text: str = ""
    actor: str = "数据管理员"


class FactorDefUpsertReq(BaseModel):
    factor_name: str
    factor_type: str = "自定义"
    source_mode: str = "auto_derived"
    future_availability: str = "known_future"
    applicable_categories: list[str] | None = None
    lag_weeks: int = 0
    corr_threshold: float = 0.28
    vif_threshold: float = 5.0
    formula_spec: dict[str, Any] | None = None
    description: str = ""
    is_enabled: bool = True
    owner: str = "计划员"


class FactorScreenReq(BaseModel):
    recompute_contributions: bool = True
    actor: str = "计划员"


class TemplateApplyReq(BaseModel):
    template_name: str
    actor: str = "管理员"


class ConstraintUpdateReq(BaseModel):
    item_name: str
    value_num: float | None = None
    is_enabled: bool | None = None
    actor: str = "计划员"


class ChangeoverUpdateReq(BaseModel):
    scenario: str
    duration_min: float
    actor: str = "工艺工程师"


class FactorAddReq(BaseModel):
    factor_name: str
    factor_type: str = "外部"
    owner: str = "计划员"


class ProfileUpdateReq(BaseModel):
    review_status: str | None = None
    ai_summary: str | None = None
    manual_notes: str | None = None
    risk_explanation: str | None = None
    tags: list[str] | None = None
    actor: str = "计划员"
    reason: str = ""


class ReviewActReq(BaseModel):
    action: str
    conclusion: str = ""
    write_kb_rule: bool = True
    actor: str = "计划主管"


class RuleToggleReq(BaseModel):
    status: str
    actor: str = "计划主管"


class ApsLearnRuleReq(BaseModel):
    rule_type: str
    from_line_code: str = ""
    to_line_code: str = ""
    sku_id: str = ""
    sku_name: str = ""
    line_code: str = ""
    buffer_hours: float = 2.0
    note_text: str = ""
    actor: str = "排程主管"


class ApsToggleRuleReq(BaseModel):
    enabled: bool
    actor: str = "排程主管"


class AgentChatReq(BaseModel):
    question: str = Field(..., min_length=1, max_length=1000)
    context: dict[str, Any] = Field(default_factory=dict)
    history: list[dict[str, str]] = Field(default_factory=list)


class MpsCommitReq(BaseModel):
    selected_skus: list[str] | None = None
    version: str | None = None
    factory: str = "all"
    horizon_weeks: int = Field(default=1, ge=1, le=4)
    actor: str = "计划员"


class LlmConfigSaveReq(BaseModel):
    provider_preset: str = "deepseek"
    base_url: str = ""
    api_key: str | None = None
    model: str = ""
    temperature: float = Field(default=0.1, ge=0.0, le=1.5)
    enabled: bool = True
    actor: str = "管理员"


class LlmTestReq(BaseModel):
    provider_preset: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    model: str | None = None


class IngestionCommitReq(BaseModel):
    job_id: str
    target_table: str | None = None
    column_mapping: dict[str, str] | None = None
    granularity: str | None = None
    unit_multiplier: float = 1.0
    skip_anomalies: bool = True
    save_recipe: bool = True
    recipe_name: str = ""
    actor: str = "计划员"


class ScenarioDraftReq(BaseModel):
    scenario_type: str = "cold_start"
    prompt_hint: str = ""
    weeks: int = Field(default=4, ge=1, le=8)
    version: str | None = None


# ============================================================================
# 0. 全局上下文元信息
# ============================================================================


@router.get("/meta/context")
def meta_context() -> dict[str, Any]:
    with db_session() as conn:
        ent = conn.execute("SELECT * FROM enterprise_config WHERE id = 1").fetchone()
        factories = [dict(r) for r in conn.execute("SELECT factory_code, factory_name FROM factories ORDER BY factory_code").fetchall()]
        versions = [dict(r) for r in conn.execute("SELECT version, batch_id, status, published_at FROM forecast_versions ORDER BY published_at DESC").fetchall()]
        pending_reviews = int(conn.execute("SELECT COUNT(*) c FROM review_todos WHERE status='待审核'").fetchone()["c"])
        pending_events = int(conn.execute("SELECT COUNT(*) c FROM demand_events WHERE status='待审核'").fetchone()["c"])
        unseen_profiles = int(
            conn.execute(
                """
                SELECT COUNT(*) c FROM sku_profiles p
                JOIN (SELECT profile_id, MAX(profile_version) mv FROM sku_profiles GROUP BY profile_id) l
                ON l.profile_id = p.profile_id AND l.mv = p.profile_version
                WHERE p.review_status = 'unseen'
                """
            ).fetchone()["c"]
        )
        llm_cfg = llm_client.get_effective_llm_config(conn)
        from backend.app.services import planning_policy as _pp_meta
        _mp = _pp_meta.get_shared_policy(conn)["policy"]
        return ok({
            "enterprise": dict(ent) if ent else {},
            "factories": factories,
            "versions": versions,
            "badges": {
                "pending_reviews": pending_reviews,
                "pending_events": pending_events,
                "unseen_profiles": unseen_profiles,
            },
            "policy_ui": {
                "aps_edit_mode": str(_mp.get("aps_edit_mode") or "protected_with_override"),
                "freeze_mode": str(_mp.get("freeze_mode") or "hybrid"),
                "allow_freeze_gap_insert": bool(_mp.get("allow_freeze_gap_insert", False)),
                "sandbox_auto_navigate_aps": bool(_mp.get("sandbox_auto_navigate_aps", True)),
                "default_regenerate_mode": str(_mp.get("default_regenerate_mode") or "keep_locked"),
                "enable_ss_borrow_pool": bool(_mp.get("enable_ss_borrow_pool", True)),
                "enable_shelf_life_control": bool(_mp.get("enable_shelf_life_control", True)),
                "changeover_mode": str(_mp.get("changeover_mode") or "allergen_cip"),
                "hold_stage_label": str(_mp.get("hold_stage_label") or "冷却/质检静置"),
                "primary_unit": str(_mp.get("primary_unit") or "箱"),
                "warehouse_mode": str(_mp.get("warehouse_mode") or "auto"),
                "template_code": str(_mp.get("template_code") or "fmcg_standard"),
                "template_name": str(_mp.get("template_name") or "食品快消标准模板（默认）"),
            },
            "llm_configured": llm_cfg.configured,
            "llm_model": llm_cfg.model if llm_cfg.configured else "local-tool-planner-v1",
        })


# ============================================================================
# 1. 决策层 · 驾驶舱
# ============================================================================



def _validate_date_range(start_date: str | None, end_date: str | None) -> Any | None:
    """严格校验起止日期格式与先后顺序，防止非法或倒挂日期静默返回 200。"""
    from datetime import date as _date

    s_dt = None
    e_dt = None
    if start_date is not None and str(start_date).strip() != "":
        try:
            s_dt = _date.fromisoformat(str(start_date).strip()[:10])
        except ValueError:
            return err("INVALID_DATE_FORMAT", f"开始日期格式无效：{start_date}（应为 YYYY-MM-DD）", 422)
    if end_date is not None and str(end_date).strip() != "":
        try:
            e_dt = _date.fromisoformat(str(end_date).strip()[:10])
        except ValueError:
            return err("INVALID_DATE_FORMAT", f"结束日期格式无效：{end_date}（应为 YYYY-MM-DD）", 422)
    if s_dt is not None and e_dt is not None and s_dt > e_dt:
        return err("INVALID_DATE_RANGE", f"日期区间倒挂：开始日期 {s_dt.isoformat()} 晚于结束日期 {e_dt.isoformat()}", 422)
    return None


def _validate_factory(conn: Any, factory: str | None) -> Any | None:
    """校验工厂编码是否存在（all/空值除外），防止不存在工厂静默返回全 0 数据。"""
    f = (factory or "").strip()
    if not f or f.lower() == "all":
        return None
    row = conn.execute(
        "SELECT 1 FROM factories WHERE factory_code = ? OR factory_name = ? LIMIT 1",
        (f, f),
    ).fetchone()
    if row is None:
        return err("INVALID_FACTORY", f"未找到工厂编码：{f}", 422)
    return None


def _validate_warehouse(conn: Any, warehouse: str | None) -> Any | None:
    """校验仓库编码是否存在（all/空值除外），防止不存在仓库被静默忽略。"""
    w = (warehouse or "").strip()
    if not w or w.lower() == "all":
        return None
    row = conn.execute(
        "SELECT 1 FROM warehouses WHERE warehouse_code = ? OR warehouse_name = ? LIMIT 1",
        (w, w),
    ).fetchone()
    if row is None:
        return err("INVALID_WAREHOUSE", f"未找到仓库编码：{w}", 422)
    return None


@router.get("/cockpit/overview")
def cockpit_overview(
    version: str | None = Query(default=None),
    factory: str = Query(default="all"),
    category: str = Query(default="all"),
    mode: str = Query(default="adj"),
    horizon_weeks: int = Query(default=12, ge=4, le=64),
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
) -> Any:
    if (bad := _validate_date_range(start_date, end_date)) is not None:
        return bad
    with db_session() as conn:
        if (bad_f := _validate_factory(conn, factory)) is not None:
            return bad_f
        res = cockpit.get_cockpit_overview(
            conn,
            version=version,
            factory=factory,
            category=category,
            mode=mode,
            horizon_weeks=horizon_weeks,
            start_date=start_date,
            end_date=end_date,
        )
        return ok(cockpit.clip_cockpit_range(res, start_date, end_date))


@router.get("/cockpit/proactive-packs")
def cockpit_proactive_packs(factory: str = Query(default="all")) -> dict[str, Any]:
    with db_session() as conn:
        return ok(proactive.scan_proactive_decision_packs(conn, factory=factory))


@router.get("/ops/roi-dashboard")
def ops_roi_dashboard(factory: str = Query(default="all")) -> dict[str, Any]:
    with db_session() as conn:
        return ok(proactive.get_ai_value_roi_dashboard(conn, factory=factory))


@router.post("/ops/experience/route")
def ops_experience_route(
    body: ExperienceRouteReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(proactive.route_unified_experience(conn, experience_text=body.experience_text, actor=body.actor))
    except ValueError as exc:
        return err("EXPERIENCE_ROUTE_ERROR", str(exc), 422)


# ============================================================================
# 2. 计划层 · 需求预测与事件
# ============================================================================


@router.get("/demand/scope")
def demand_scope(
    version: str | None = Query(default=None),
    factory: str = Query(default="all"),
    horizon_weeks: int = Query(default=8, ge=2, le=52),
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
) -> Any:
    if (bad := _validate_date_range(start_date, end_date)) is not None:
        return bad
    with db_session() as conn:
        if (bad_f := _validate_factory(conn, factory)) is not None:
            return bad_f
        return ok(
            consensus.get_scope(
                conn,
                version=version,
                factory=factory,
                horizon_weeks=horizon_weeks,
                start_date=start_date,
                end_date=end_date,
            )
        )


class ForecastConfigReq(BaseModel):
    sku_id: str = ""
    forced_model: str = "auto"
    enable_stockout_restore: bool = True
    enable_outlier_3sigma: bool = True
    pullforward_ratio: float = 0.15
    ci_level: int = 90
    reason: str = ""
    factory: str = "all"
    actor: str = "需求计划员"


@router.get("/demand/forecast-config")
def demand_get_forecast_config(
    factory: str = Query(default="all"),
    sku_id: str = Query(default=""),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(consensus.get_forecast_config(conn, factory=factory, sku_id=sku_id))


@router.put("/demand/forecast-config")
def demand_update_forecast_config(
    body: ForecastConfigReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DEMAND_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            _ensure_plan_version_writable(conn, "demand")
            return ok(
                consensus.update_forecast_config(
                    conn,
                    sku_id=body.sku_id,
                    forced_model=body.forced_model,
                    enable_stockout_restore=body.enable_stockout_restore,
                    enable_outlier_3sigma=body.enable_outlier_3sigma,
                    pullforward_ratio=body.pullforward_ratio,
                    ci_level=body.ci_level,
                    reason=body.reason,
                    factory=body.factory,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("FORECAST_CONFIG_ERROR", str(exc), 400)


@router.get("/demand/consensus")
def demand_consensus(
    version: str | None = Query(default=None),
    factory: str = Query(default="all"),
    horizon_weeks: int = Query(default=8, ge=2, le=52),
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
) -> Any:
    if (bad := _validate_date_range(start_date, end_date)) is not None:
        return bad
    with db_session() as conn:
        if (bad_f := _validate_factory(conn, factory)) is not None:
            return bad_f
        return ok(
            consensus.get_consensus_board(
                conn,
                version=version,
                factory=factory,
                horizon_weeks=horizon_weeks,
                start_date=start_date,
                end_date=end_date,
            )
        )


@router.put("/demand/consensus")
def demand_consensus_update(
    body: ConsensusCellReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DEMAND_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            if not body.dry_run:
                _ensure_plan_version_writable(conn, "demand")
            return ok(
                consensus.upsert_consensus(
                    conn,
                    version=body.version,
                    week_start=body.week_start,
                    consensus_qty=body.consensus_qty,
                    actor=body.actor,
                    sku_id=body.sku_id,
                    note=body.note,
                    reason_code=body.reason_code,
                    reason_text=body.reason_text,
                    confirm_freeze=body.confirm_freeze,
                    confirm_threshold=body.confirm_threshold,
                    dry_run=body.dry_run,
                )
            )
    except ValueError as exc:
        return err("CONSENSUS_UPDATE_ERROR", str(exc), 422)


@router.post("/demand/consensus/preview")
def demand_consensus_preview(
    body: ConsensusPreviewReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DEMAND_WRITE)),
) -> Any:
    """草稿试算（不落库）：返回人工调整拆解与冻结/越界护栏提示。"""
    try:
        with db_session() as conn:
            return ok(
                consensus.preview_consensus_cell(
                    conn,
                    version=body.version,
                    week_start=body.week_start,
                    consensus_qty=body.consensus_qty,
                    sku_id=body.sku_id,
                )
            )
    except ValueError as exc:
        return err("CONSENSUS_PREVIEW_ERROR", str(exc), 422)


@router.get("/demand/consensus/history")
def demand_consensus_history(
    version: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(consensus.list_consensus_history(conn, version=version, limit=limit))


@router.post("/demand/consensus/revert")
def demand_consensus_revert(
    body: ConsensusRevertReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DEMAND_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            _ensure_plan_version_writable(conn, "demand")
            return ok(consensus.revert_consensus_change(conn, log_id=body.log_id, actor=body.actor))
    except ValueError as exc:
        return err("CONSENSUS_REVERT_ERROR", str(exc), 422)


@router.post("/demand/bulk-adjust")
def demand_bulk_adjust(
    body: DemandBulkAdjustReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DEMAND_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            _ensure_plan_version_writable(conn, "demand")
            return ok(
                consensus.bulk_adjust_demand(
                    conn,
                    version=body.version,
                    factory=body.factory,
                    scope_type=body.scope_type,
                    scope_value=body.scope_value,
                    sku_ids=body.sku_ids,
                    weeks=body.weeks,
                    pct=body.pct,
                    actor=body.actor,
                    note=body.note,
                )
            )
    except ValueError as exc:
        return err("DEMAND_BULK_ADJUST_ERROR", str(exc), 422)


@router.post("/demand/promo-simulate")
def demand_promo_simulate(
    body: DemandPromoReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DEMAND_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                consensus.simulate_promo_batch(
                    conn,
                    version=body.version,
                    factory=body.factory,
                    sku_ids=body.sku_ids,
                    weeks=body.weeks,
                    lift_pct=body.lift_pct,
                    extra_qty_per_sku=body.extra_qty_per_sku,
                    discount_rate=body.discount_rate,
                    promo_cost_yuan=body.promo_cost_yuan,
                )
            )
    except ValueError as exc:
        return err("DEMAND_PROMO_SIM_ERROR", str(exc), 422)


@router.post("/demand/promo-apply")
def demand_promo_apply(
    body: DemandPromoReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DEMAND_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            _ensure_plan_version_writable(conn, "demand")
            return ok(
                consensus.apply_promo_batch(
                    conn,
                    version=body.version,
                    factory=body.factory,
                    sku_ids=body.sku_ids,
                    weeks=body.weeks,
                    lift_pct=body.lift_pct,
                    extra_qty_per_sku=body.extra_qty_per_sku,
                    discount_rate=body.discount_rate,
                    promo_cost_yuan=body.promo_cost_yuan,
                    promo_name=body.promo_name,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("DEMAND_PROMO_APPLY_ERROR", str(exc), 422)


@router.post("/demand/consensus/split")
def demand_consensus_split(
    body: ConsensusSplitReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DEMAND_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            _ensure_plan_version_writable(conn, "demand")
            return ok(
                consensus.split_consensus(
                    conn,
                    version=body.version,
                    week_start=body.week_start,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("CONSENSUS_SPLIT_ERROR", str(exc), 422)


@router.post("/demand/consensus/publish")
def demand_consensus_publish(
    body: ConsensusPublishReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DEMAND_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            _ensure_plan_version_writable(conn, "demand")
            _ensure_plan_version_writable(conn, "mps")
            return ok(
                consensus.publish_to_mps(
                    conn,
                    version=body.version,
                    weeks=body.weeks,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("CONSENSUS_PUBLISH_ERROR", str(exc), 422)


class GenerateWorkOrdersReq(BaseModel):
    version: str | None = None
    factory: str = "all"
    safety_stock_days: float | None = None
    transit_lead_days: int | None = None
    sku_safety_overrides: dict[str, float] | None = None
    actor: str = "需求计划员"


@router.get("/demand/net-requirements")
def demand_net_requirements(
    version: str | None = Query(default=None),
    factory: str = Query(default="all"),
    safety_stock_days: float | None = Query(default=None, ge=0, le=60),
    transit_lead_days: int | None = Query(default=None, ge=0, le=14),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(
            consensus.compute_net_requirements(
                conn,
                version=version,
                factory=factory,
                safety_stock_days=safety_stock_days,
                transit_lead_days=transit_lead_days,
            )
        )


@router.post("/demand/generate-work-orders")
def demand_generate_work_orders(
    body: GenerateWorkOrdersReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DEMAND_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                consensus.generate_work_orders_from_demand(
                    conn,
                    version=body.version,
                    factory=body.factory,
                    safety_stock_days=body.safety_stock_days,
                    transit_lead_days=body.transit_lead_days,
                    sku_safety_overrides=body.sku_safety_overrides,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("GENERATE_WO_ERROR", str(exc), 422)


@router.get("/demand/overview")
def demand_overview(
    version: str | None = Query(default=None),
    factory: str = Query(default="all"),
    mode: str = Query(default="adj"),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(forecasting.get_demand_overview(conn, version=version, factory=factory, mode=mode))


@router.get("/demand/skus/{sku_id}")
def demand_sku_detail(
    sku_id: str,
    version: str | None = Query(default=None),
    horizon_weeks: int = Query(default=12, ge=4, le=52),
) -> Any:
    try:
        with db_session() as conn:
            return ok(forecasting.get_sku_detail(conn, sku_id, version=version, horizon_weeks=horizon_weeks))
    except ValueError as exc:
        return err("SKU_NOT_FOUND", str(exc), 404)


@router.post("/demand/pipeline/run")
def demand_pipeline_run(
    body: PipelineRunReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DEMAND_WRITE)),
) -> dict[str, Any]:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    with db_session() as conn:
        result = forecasting.run_demand_pipeline(conn, trigger_by=body.trigger_by, actor=body.actor)
        now_cst = datetime.now(ZoneInfo("Asia/Shanghai"))
        stamp = now_cst.strftime("%Y-%m-%d %H:%M:%S")
        ver = str(result.get("version") or "v1.0")
        result["version_name"] = f"FC-{now_cst.strftime('%Y%m%d')}-{ver}-即时预测"
        result["computed_at"] = stamp
        return ok(result)


@router.get("/demand/events")
def demand_events_list(
    sku_id: str | None = Query(default=None),
    status: str | None = Query(default=None),
    side: str = Query(default="demand"),
) -> dict[str, Any]:
    with db_session() as conn:
        if side == "all":
            return ok(events.list_events(conn, sku_id=sku_id, status=status))
        return ok(consensus.list_demand_events(conn, sku_id=sku_id, status=status))


@router.post("/demand/events/draft")
def demand_event_draft(
    body: EventDraftReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DEMAND_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                events.draft_event_impact(
                    conn,
                    sku_id=body.sku_id,
                    reason=body.reason,
                    start_week=body.start_week,
                    weeks=body.weeks,
                    version=body.version,
                )
            )
    except ValueError as exc:
        return err("EVENT_DRAFT_ERROR", str(exc), 422)


@router.post("/demand/events")
def demand_event_submit(
    body: EventSubmitReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DEMAND_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            _ensure_plan_version_writable(conn, "demand")
            return ok(
                events.submit_event(
                    conn,
                    sku_id=body.sku_id,
                    event_type=body.event_type,
                    reason=body.reason,
                    weekly_deltas=body.weekly_deltas,
                    owner=body.owner,
                    source=body.source,
                    auto_adopt=body.auto_adopt,
                    ai_advice_id=body.ai_advice_id,
                )
            )
    except ValueError as exc:
        return err("EVENT_SUBMIT_ERROR", str(exc), 422)


class EventUpdateReq(BaseModel):
    event_type: str = ""
    reason: str = ""
    weekly_deltas: list[dict[str, Any]] | None = None
    actor: str = "需求计划员"
    auto_adopt: bool = True


class EventCancelReq(BaseModel):
    actor: str = "需求计划员"
    reason: str = ""


@router.put("/demand/events/{event_id}")
def demand_event_update(
    event_id: str,
    body: EventUpdateReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DEMAND_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            _ensure_plan_version_writable(conn, "demand")
            return ok(
                events.update_event(
                    conn,
                    event_id=event_id,
                    event_type=body.event_type,
                    reason=body.reason,
                    weekly_deltas=body.weekly_deltas,
                    actor=body.actor,
                    auto_adopt=body.auto_adopt,
                )
            )
    except ValueError as exc:
        return err("EVENT_UPDATE_ERROR", str(exc), 422)


@router.delete("/demand/events/{event_id}")
def demand_event_cancel(
    event_id: str,
    actor: str = Query(default="需求计划员"),
    reason: str = Query(default=""),
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DEMAND_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            _ensure_plan_version_writable(conn, "demand")
            return ok(events.cancel_event(conn, event_id=event_id, actor=actor, reason=reason))
    except ValueError as exc:
        return err("EVENT_CANCEL_ERROR", str(exc), 422)


@router.post("/demand/events/{event_id}/decision")
def demand_event_decision(
    event_id: str,
    body: EventDecisionReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DEMAND_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            _ensure_plan_version_writable(conn, "demand")
            return ok(
                events.decide_event(
                    conn,
                    event_id=event_id,
                    decision=body.decision,
                    actor=body.actor,
                    notes=body.notes,
                )
            )
    except ValueError as exc:
        return err("EVENT_DECISION_ERROR", str(exc), 422)


@router.get("/demand/orchestration/studio")
def demand_orchestration_studio(factory: str = Query(default="all")) -> dict[str, Any]:
    with db_session() as conn:
        return ok(demand_orchestrator.get_demand_studio(conn, factory=factory))


@router.put("/demand/orchestration/operators/{op_id}")
def demand_orchestration_update_operator(
    op_id: str,
    body: ApsOperatorUpdateReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DEMAND_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                demand_orchestrator.update_demand_operator(
                    conn,
                    op_id=op_id,
                    is_enabled=body.is_enabled,
                    seq_order=body.seq_order,
                    params=body.params,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("DEMAND_OPERATOR_ERROR", str(exc), 422)


@router.post("/demand/orchestration/playbooks")
def demand_orchestration_save_playbook(
    body: ApsPlaybookSaveReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DEMAND_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                demand_orchestrator.save_demand_playbook(
                    conn,
                    name=body.name,
                    description=body.description,
                    operator_overrides=body.operator_overrides,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("DEMAND_PLAYBOOK_ERROR", str(exc), 422)


@router.post("/demand/orchestration/run")
def demand_orchestration_run(
    body: ApsOrchestrateRunReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DEMAND_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                demand_orchestrator.run_ai_demand_orchestration(
                    conn,
                    playbook_id=body.playbook_id,
                    user_intent=body.user_intent,
                    factory=body.factory,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("DEMAND_ORCHESTRATE_ERROR", str(exc), 422)


@router.post("/demand/orchestration/drafts/{draft_id}/review")
def demand_orchestration_review_draft(
    draft_id: str,
    body: ApsDraftReviewReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "需求计划员")),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                demand_orchestrator.review_demand_draft(
                    conn,
                    draft_id=draft_id,
                    decision=body.decision,
                    feedback_text=body.feedback_text,
                    save_as_kb_rule=body.save_as_kb_rule,
                    reorchestrate=body.reorchestrate,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("DEMAND_DRAFT_REVIEW_ERROR", str(exc), 422)


# ============================================================================
# 3. 计划层 · S&OP 产销协同与物料齐套
# ============================================================================


@router.get("/sop/overview")
def sop_overview(
    version: str | None = Query(default=None),
    factory: str = Query(default="all"),
    focus_month: str | None = Query(default=None),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(sop.get_sop_overview(conn, version=version, factory=factory, focus_month=focus_month))


@router.get("/sop/materials")
def sop_materials(
    version: str | None = Query(default=None),
    factory: str = Query(default="all"),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(sop.get_materials_and_kitting(conn, version=version, factory=factory))


class AlternateToggleReq(BaseModel):
    enabled: bool
    actor: str = "计划员"


@router.get("/sop/health")
def sop_health_v3(
    version: str | None = Query(default=None),
    factory: str = Query(default="all"),
    warehouse: str = Query(default="all"),
    category: str = Query(default="all"),
    single_warehouse: bool = Query(default=False),
    horizon_weeks: int = Query(default=8, ge=2, le=52),
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
) -> Any:
    if (bad := _validate_date_range(start_date, end_date)) is not None:
        return bad
    with db_session() as conn:
        if (bad_f := _validate_factory(conn, factory)) is not None:
            return bad_f
        if (bad_w := _validate_warehouse(conn, warehouse)) is not None:
            return bad_w
        return ok(
            _call_with_supported_kwargs(
                sop.get_inventory_health_v3,
                conn,
                version=version,
                factory=factory,
                warehouse=warehouse,
                category=category,
                single_warehouse=single_warehouse,
                horizon_weeks=horizon_weeks,
                start_date=start_date,
                end_date=end_date,
            )
        )


@router.get("/sop/materials-v3")
def sop_materials_v3(
    version: str | None = Query(default=None),
    factory: str = Query(default="all"),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(sop.get_materials_v3(conn, version=version, factory=factory))


class SafetyStockUpdateReq(BaseModel):
    sku_id: str
    warehouse_code: str
    safety_stock_qty: float | None = None
    target_days: float | None = None
    reason: str = ""
    factory: str = "all"
    actor: str = "库存计划员"
    effective_from: str = ""
    effective_to: str = ""
    auto_generate_wo: bool = False


class SafetyStockBulkReq(BaseModel):
    scope_type: str = "sku"
    scope_value: str = ""
    target_days: float | None = None
    safety_stock_qty: float | None = None
    delta_pct: float | None = None
    effective_from: str = ""
    effective_to: str = ""
    reason: str = ""
    factory: str = "all"
    actor: str = "库存计划员"


class DrpApproveReq(BaseModel):
    proposal_ids: list[str]
    factory: str = "all"
    actor: str = "库存计划员"
    note: str = ""


class MaterialSafetyOverrideReq(BaseModel):
    material_id: str
    relax_safety_pct: float = 0.0
    new_eta_date: str = ""
    reason: str = ""
    factory: str = "all"
    actor: str = "物控专员"


@router.put("/sop/safety-stock")
def sop_update_safety_stock(
    body: SafetyStockUpdateReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_SOP_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                sop.update_warehouse_safety_stock(
                    conn,
                    sku_id=body.sku_id,
                    warehouse_code=body.warehouse_code,
                    safety_stock_qty=body.safety_stock_qty,
                    target_days=body.target_days,
                    reason=body.reason,
                    factory=body.factory,
                    actor=body.actor,
                    effective_from=body.effective_from,
                    effective_to=body.effective_to,
                    auto_generate_wo=body.auto_generate_wo,
                )
            )
    except ValueError as exc:
        return err("SAFETY_STOCK_UPDATE_ERROR", str(exc), 400)


@router.post("/sop/safety-stock/bulk")
def sop_bulk_update_safety_stock(
    body: SafetyStockBulkReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_SOP_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                sop.bulk_update_safety_stock(
                    conn,
                    scope_type=body.scope_type,
                    scope_value=body.scope_value,
                    target_days=body.target_days,
                    safety_stock_qty=body.safety_stock_qty,
                    delta_pct=body.delta_pct,
                    effective_from=body.effective_from,
                    effective_to=body.effective_to,
                    reason=body.reason,
                    factory=body.factory,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("SAFETY_STOCK_BULK_ERROR", str(exc), 400)


@router.get("/sop/drp/plan")
def sop_drp_plan(factory: str = Query(default="all")) -> dict[str, Any]:
    with db_session() as conn:
        return ok(sop.get_drp_plan(conn, factory=factory))


@router.post("/sop/drp/approve")
def sop_drp_approve(
    body: DrpApproveReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_SOP_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                sop.approve_drp_proposals(
                    conn,
                    proposal_ids=body.proposal_ids,
                    actor=body.actor,
                    factory=body.factory,
                    note=body.note,
                )
            )
    except ValueError as exc:
        return err("DRP_APPROVE_ERROR", str(exc), 400)


@router.post("/sop/materials/safety-override")
def sop_override_material_safety(
    body: MaterialSafetyOverrideReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_SOP_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                sop.override_material_safety_or_eta(
                    conn,
                    material_id=body.material_id,
                    relax_safety_pct=body.relax_safety_pct,
                    new_eta_date=body.new_eta_date,
                    reason=body.reason,
                    factory=body.factory,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("MATERIAL_OVERRIDE_ERROR", str(exc), 400)


@router.post("/sop/alternates/{material_id}/toggle")
def sop_toggle_alternate(
    material_id: str,
    body: AlternateToggleReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_SOP_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(sop.toggle_material_alternate(conn, material_id, enabled=body.enabled, actor=body.actor))
    except ValueError as exc:
        return err("ALTERNATE_NOT_FOUND", str(exc), 404)


@router.post("/sop/scenarios/select")
def sop_select_scenario(
    body: ScenarioSelectReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_SOP_WRITE)),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(sop.select_sop_scenario(conn, body.scenario_name, actor=body.actor))


@router.post("/sop/advices/{advice_id}/adopt")
def sop_adopt_advice(
    advice_id: str,
    body: AdviceAdoptReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_SOP_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(sop.adopt_sop_advice(conn, advice_id, actor=body.actor))
    except ValueError as exc:
        return err("SOP_ADVICE_NOT_FOUND", str(exc), 404)


@router.get("/sop/mps/preview")
def sop_mps_preview(
    version: str | None = Query(default=None),
    factory: str = Query(default="all"),
    horizon_weeks: int = Query(default=1, ge=1, le=4),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(sop.preview_mps_work_orders(conn, version=version, factory=factory, horizon_weeks=horizon_weeks))


@router.post("/sop/mps/commit")
def sop_mps_commit(
    body: MpsCommitReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_SOP_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                sop.commit_mps_work_orders(
                    conn,
                    selected_skus=body.selected_skus,
                    version=body.version,
                    factory=body.factory,
                    horizon_weeks=body.horizon_weeks,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("MPS_COMMIT_ERROR", str(exc), 422)


# ============================================================================
# 4. 计划层 · APS 智能排产与插单
# ============================================================================


@router.get("/aps/overview")
def aps_overview(
    factory: str = Query(default="all"),
    plan_id: str | None = Query(default=None),
    allow_overtime: bool | None = Query(default=None),
    optimize_changeover: bool | None = Query(default=None),
    enforce_freeze: bool | None = Query(default=None),
    horizon_days: int = Query(default=14, ge=3, le=60),
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
) -> dict[str, Any]:
    with db_session() as conn:
        eff_plan_id = plan_id
        eff_ot = allow_overtime
        if horizon_days >= 14:
            aps.ensure_aps_v3_seeded(conn)
            if eff_plan_id is None:
                ent_row = conn.execute("SELECT active_aps_plan FROM enterprise_config WHERE id = 1").fetchone()
                eff_plan_id = str(ent_row["active_aps_plan"]).strip() if (ent_row and ent_row["active_aps_plan"]) else "方案C"
        return ok(
            _call_with_supported_kwargs(
                aps.get_aps_overview,
                conn,
                factory=factory,
                plan_id=eff_plan_id,
                allow_overtime=eff_ot,
                optimize_changeover=optimize_changeover,
                enforce_freeze=enforce_freeze,
                horizon_days=horizon_days,
                start_date=start_date,
                end_date=end_date,
            )
        )


class ApsActionReq(BaseModel):
    factory: str = "all"
    horizon_days: int = 14
    mode: str = "keep_locked"
    actor: str = "排程员"


class ApsApplyRecommendationReq(BaseModel):
    rec_id: str
    factory: str = "all"
    actor: str = "排程主管"
    horizon_days: int = 14


@router.post("/aps/recommendations/apply")
def aps_apply_recommendation(
    body: ApsApplyRecommendationReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                aps.apply_aps_recommendation(
                    conn,
                    rec_id=body.rec_id,
                    factory=body.factory,
                    actor=body.actor,
                    horizon_days=body.horizon_days,
                )
            )
    except ValueError as exc:
        return err("APS_RECOMMENDATION_APPLY_ERROR", str(exc), 422)


@router.get("/aps/regenerate-preview")
def aps_regenerate_preview(
    factory: str = Query(default="all"),
    horizon_days: int = Query(default=14, ge=3, le=90),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(aps.get_regenerate_preview(conn, factory=factory, horizon_days=horizon_days))


@router.post("/aps/recompute")
def aps_recompute_v3(
    body: ApsActionReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "排程主管")),
) -> Any:
    try:
        with db_session() as conn:
            _ensure_plan_version_writable(conn, "aps")
            return ok(
                aps.recompute_aps_v3(
                    conn,
                    factory=body.factory,
                    horizon_days=body.horizon_days,
                    mode=body.mode,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("APS_RECOMPUTE_ERROR", str(exc), 422)


@router.post("/aps/optimize-sequence")
def aps_optimize_sequence_v3(
    body: ApsActionReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "排程主管")),
) -> Any:
    try:
        with db_session() as conn:
            _ensure_plan_version_writable(conn, "aps")
            return ok(
                aps.optimize_changeover_sequence(
                    conn,
                    factory=body.factory,
                    horizon_days=body.horizon_days,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("APS_OPTIMIZE_ERROR", str(exc), 422)


@router.post("/aps/sync-mes")
def aps_sync_mes_v3(
    body: ApsActionReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "排程主管")),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(
            aps.sync_aps_to_mes(
                conn,
                factory=body.factory,
                actor=body.actor,
            )
        )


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


class WoInterventionReq(BaseModel):
    action: str
    new_eta_date: str = ""
    donor_mo_id: str = ""
    material_id: str = ""
    split_qty: float = 0.0
    overtime_hours: int = 0
    reason: str = ""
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
                    actor=body.actor,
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
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("DOWNTIME_UPDATE_ERROR", str(exc), 422)


@router.post("/aps/work-orders/{mo_id}/intervene")
def aps_intervene_work_order(
    mo_id: str,
    body: WoInterventionReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    from backend.app.services import aps_closed_loop

    try:
        with db_session() as conn:
            _ensure_plan_version_writable(conn, "aps")
            return ok(
                aps_closed_loop.apply_wo_intervention(
                    conn,
                    mo_id=mo_id,
                    action=body.action,
                    new_eta_date=body.new_eta_date,
                    donor_mo_id=body.donor_mo_id,
                    material_id=body.material_id,
                    split_qty=body.split_qty,
                    overtime_hours=body.overtime_hours,
                    reason=body.reason,
                    factory=body.factory,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("WO_INTERVENE_ERROR", str(exc), 422)


@router.get("/aps/dispatch-sheet")
def aps_dispatch_sheet(
    factory: str = Query(default="all"),
    target_date: str = Query(default="all"),
    line_code: str = Query(default="all"),
) -> dict[str, Any]:
    from backend.app.services import aps_closed_loop

    with db_session() as conn:
        return ok(
            aps_closed_loop.get_dispatch_sheet(
                conn,
                factory=factory,
                target_date=target_date,
                line_code=line_code,
            )
        )


@router.get("/aps/dispatch-sheet/export")
def aps_dispatch_sheet_export(
    factory: str = Query(default="all"),
    target_date: str = Query(default="all"),
    line_code: str = Query(default="all"),
) -> Any:
    from urllib.parse import quote
    from fastapi.responses import Response
    from backend.app.services import aps_closed_loop

    with db_session() as conn:
        xlsx_bytes, filename = aps_closed_loop.export_dispatch_sheet_xlsx(
            conn,
            factory=factory,
            target_date=target_date,
            line_code=line_code,
        )
    encoded = quote(filename)
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded}"},
    )


class DragMoveWoReq(BaseModel):
    target_line_code: str
    target_start_date: str
    target_due_date: str | None = None
    target_start_hour: float | None = Field(default=None, ge=0.0, le=16.0)
    factory: str = "all"
    actor: str = "排程员"


class WoQtyLockReq(BaseModel):
    new_qty: float | None = Field(default=None, gt=0)
    is_locked: bool | None = None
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


class ManagedWoCreateReq(BaseModel):
    sku_id: str
    line_code: str = ""
    qty: float = Field(..., gt=0)
    due_date: str
    priority: str = "高"
    is_urgent_insert: bool = False
    pinned_start_date: str = ""
    factory: str = "all"
    actor: str = "排程员"


class WoSplitReq(BaseModel):
    split_qty: float = Field(..., gt=0)
    target_line_code: str = ""
    target_due_date: str = ""
    factory: str = "all"
    actor: str = "排程员"


class WoMergeReq(BaseModel):
    mo_ids: list[str]
    target_due_date: str = ""
    factory: str = "all"
    actor: str = "排程员"


class ShortageAllocReq(BaseModel):
    sku_id: str
    allocations: list[dict[str, Any]]
    factory: str = "all"
    actor: str = "排程员"


class ApsUndoReq(BaseModel):
    snapshot_id: str | None = None
    factory: str = "all"
    actor: str = "排程员"


class SandboxStartReq(BaseModel):
    factory: str = "all"
    actor: str = "计划员"


class SandboxEventReq(BaseModel):
    event_text: str = ""
    params: dict[str, Any] | None = None
    factory: str = "all"
    actor: str = "计划员"


class SandboxSelectCandidateReq(BaseModel):
    candidate_id: str
    actor: str = "计划员"


class SandboxOpReq(BaseModel):
    op_type: str
    payload: dict[str, Any] = Field(default_factory=dict)
    actor: str = "计划员"


class SandboxCommitReq(BaseModel):
    actor: str = "计划员"
    note: str = ""


class BasketPreviewReq(BaseModel):
    raw_input: str = ""
    factory: str = "all"


class BasketItemAddReq(BaseModel):
    raw_input: str = ""
    source_type: str = "manual"
    source_ref: dict[str, Any] | None = None
    preset: dict[str, Any] | None = None
    intel_id: str = ""
    location: str = ""
    start_date: str = ""
    end_date: str = ""
    actor: str = "计划员"


class BasketImportReq(BaseModel):
    items: list[dict[str, Any]] = Field(default_factory=list)
    actor: str = "计划员"


class BasketItemUpdateReq(BaseModel):
    raw_input: str | None = None
    enabled: bool | None = None
    params_patch: dict[str, Any] | None = None


class BasketEvaluateReq(BaseModel):
    actor: str | None = None


class UnfreezeWoReq(BaseModel):
    reason: str
    factory: str = "all"
    horizon_days: int = Field(default=14, ge=3, le=60)
    actor: str = ""


@router.post("/aps/orders/{mo_id}/unfreeze")
def aps_unfreeze_wo(
    mo_id: str,
    body: UnfreezeWoReq,
    user: dict[str, Any] = Depends(require_roles("管理层", "排程主管")),
) -> Any:
    from backend.app.services import aps_closed_loop

    try:
        with db_session() as conn:
            _ensure_plan_version_writable(conn, "aps")
            eff_actor = (body.actor or "").strip() or str(user.get("display_name") or "排程主管")
            return ok(
                aps_closed_loop.unfreeze_work_order(
                    conn,
                    mo_id=mo_id,
                    reason=body.reason,
                    factory=body.factory,
                    horizon_days=body.horizon_days,
                    actor=eff_actor,
                )
            )
    except ValueError as exc:
        return err("WO_UNFREEZE_REJECTED", str(exc), 422)


@router.post("/aps/work-orders/{mo_id}/drag-move")
def aps_drag_move_wo(
    mo_id: str,
    body: DragMoveWoReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    from backend.app.services import aps_closed_loop

    try:
        with db_session() as conn:
            _ensure_plan_version_writable(conn, "aps")
            return ok(
                aps_closed_loop.drag_move_work_order(
                    conn,
                    mo_id=mo_id,
                    target_line_code=body.target_line_code,
                    target_start_date=body.target_start_date,
                    target_due_date=body.target_due_date,
                    target_start_hour=body.target_start_hour,
                    factory=body.factory,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("WO_DRAG_MOVE_REJECTED", str(exc), 422)


@router.put("/aps/work-orders/{mo_id}/qty-lock")
def aps_update_wo_qty_lock(
    mo_id: str,
    body: WoQtyLockReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    from backend.app.services import aps_closed_loop

    try:
        with db_session() as conn:
            _ensure_plan_version_writable(conn, "aps")
            return ok(
                aps_closed_loop.update_work_order_qty_or_lock(
                    conn,
                    mo_id=mo_id,
                    new_qty=body.new_qty,
                    is_locked=body.is_locked,
                    factory=body.factory,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("WO_QTY_LOCK_ERROR", str(exc), 422)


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


class WoOverlapReq(BaseModel):
    overlap_ratio: float | None = None
    station_slot: int | None = None
    manual_override_note: str | None = None
    factory: str = "all"
    actor: str = "排程员"


class SsBalanceApplyReq(BaseModel):
    adjustments: list[dict[str, Any]]
    factory: str = "all"
    actor: str = "排程员"


class PartialDeliveryReq(BaseModel):
    first_batch_qty: float
    backorder_due_date: str
    reason: str = ""
    factory: str = "all"
    actor: str = "排程员"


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
                    actor=body.actor,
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
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("PARALLEL_ADD_ERROR", str(exc), 422)


@router.put("/aps/work-orders/{mo_id}/overlap")
def aps_update_wo_overlap(
    mo_id: str,
    body: WoOverlapReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    from backend.app.services import aps_closed_loop

    try:
        with db_session() as conn:
            _ensure_plan_version_writable(conn, "aps")
            return ok(
                aps_closed_loop.update_wo_overlap_and_station(
                    conn,
                    mo_id=mo_id,
                    overlap_ratio=body.overlap_ratio,
                    station_slot=body.station_slot,
                    manual_override_note=body.manual_override_note,
                    factory=body.factory,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("WO_OVERLAP_ERROR", str(exc), 422)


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
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("SS_BALANCE_ERROR", str(exc), 422)


@router.post("/aps/work-orders/{mo_id}/partial-delivery")
def aps_partial_delivery(
    mo_id: str,
    body: PartialDeliveryReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    from backend.app.services import aps_closed_loop

    try:
        with db_session() as conn:
            _ensure_plan_version_writable(conn, "aps")
            return ok(
                aps_closed_loop.apply_partial_delivery(
                    conn,
                    mo_id=mo_id,
                    first_batch_qty=body.first_batch_qty,
                    backorder_due_date=body.backorder_due_date,
                    reason=body.reason,
                    factory=body.factory,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("PARTIAL_DELIVERY_ERROR", str(exc), 422)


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
                    actor=body.actor,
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
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("DAILY_CALENDAR_ERROR", str(exc), 422)


class DailyCalendarBatchReq(BaseModel):
    plan_dates: list[str]
    shift_mode: str = "standard"
    base_hours: float | None = Field(default=None, ge=0.0, le=24.0)
    overtime_hours: float | None = Field(default=None, ge=0.0, le=12.0)
    is_off: bool = False
    notes: str = ""
    factory: str = "all"
    actor: str = "排程员"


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
                    actor=body.actor,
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
                    actor=body.actor,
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
                    actor=body.actor,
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


@router.post("/aps/work-orders/manage")
def aps_create_managed_wo(
    body: ManagedWoCreateReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    from backend.app.services import aps_closed_loop

    try:
        with db_session() as conn:
            _ensure_plan_version_writable(conn, "aps")
            return ok(
                aps_closed_loop.create_work_order_managed(
                    conn,
                    sku_id=body.sku_id,
                    line_code=body.line_code,
                    qty=body.qty,
                    due_date=body.due_date,
                    priority=body.priority,
                    is_urgent_insert=body.is_urgent_insert,
                    pinned_start_date=body.pinned_start_date,
                    factory=body.factory,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("WO_CREATE_ERROR", str(exc), 422)


@router.delete("/aps/work-orders/{mo_id}")
def aps_cancel_wo(
    mo_id: str,
    factory: str = Query(default="all"),
    actor: str = Query(default="排程员"),
    reason: str = Query(default=""),
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    from backend.app.services import aps_closed_loop

    try:
        with db_session() as conn:
            _ensure_plan_version_writable(conn, "aps")
            return ok(
                aps_closed_loop.cancel_work_order(
                    conn,
                    mo_id=mo_id,
                    reason=reason,
                    factory=factory,
                    actor=actor,
                )
            )
    except ValueError as exc:
        return err("WO_CANCEL_ERROR", str(exc), 422)


@router.post("/aps/work-orders/{mo_id}/split")
def aps_split_wo(
    mo_id: str,
    body: WoSplitReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    from backend.app.services import aps_closed_loop

    try:
        with db_session() as conn:
            _ensure_plan_version_writable(conn, "aps")
            return ok(
                aps_closed_loop.split_work_order(
                    conn,
                    mo_id=mo_id,
                    split_qty=body.split_qty,
                    target_line_code=body.target_line_code,
                    target_due_date=body.target_due_date,
                    factory=body.factory,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("WO_SPLIT_ERROR", str(exc), 422)


@router.post("/aps/work-orders/merge")
def aps_merge_wos(
    body: WoMergeReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    from backend.app.services import aps_closed_loop

    try:
        with db_session() as conn:
            _ensure_plan_version_writable(conn, "aps")
            return ok(
                aps_closed_loop.merge_work_orders(
                    conn,
                    mo_ids=body.mo_ids,
                    target_due_date=body.target_due_date,
                    factory=body.factory,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("WO_MERGE_ERROR", str(exc), 422)


@router.get("/aps/shortage-allocation")
def aps_shortage_allocation_get(factory: str = Query(default="all")) -> dict[str, Any]:
    from backend.app.services import aps_closed_loop

    with db_session() as conn:
        return ok(aps_closed_loop.get_shortage_allocations(conn, factory=factory))


@router.put("/aps/shortage-allocation")
def aps_shortage_allocation_put(
    body: ShortageAllocReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    from backend.app.services import aps_closed_loop

    try:
        with db_session() as conn:
            return ok(
                aps_closed_loop.update_shortage_allocations(
                    conn,
                    sku_id=body.sku_id,
                    allocations=body.allocations,
                    factory=body.factory,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("SHORTAGE_ALLOC_ERROR", str(exc), 422)


@router.get("/aps/undo-history")
def aps_undo_history(limit: int = Query(default=10, ge=1, le=30)) -> dict[str, Any]:
    from backend.app.services import aps_closed_loop

    with db_session() as conn:
        return ok({"items": aps_closed_loop.get_undo_history(conn, limit=limit)})


@router.post("/aps/undo")
def aps_undo_action(
    body: ApsUndoReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> Any:
    from backend.app.services import aps_closed_loop

    try:
        with db_session() as conn:
            return ok(
                aps_closed_loop.undo_last_aps_action(
                    conn,
                    snapshot_id=body.snapshot_id,
                    factory=body.factory,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("APS_UNDO_ERROR", str(exc), 422)


# ============================================================================
# 4.5 全维度高保真模拟推演沙箱（正式版 vs 模拟版对比 / 撤销 / 确认覆盖 / 放弃）
# ============================================================================


# 沙箱试算域：只读试算/临时推演对未登录访客开放；正式转正 /sandbox/{id}/commit 保持严格 RBAC
# ---------------------------------------------------------------------------
# v12 外部环境感知：天气查询 / 业务联动 / 行业情报雷达（只读，不写正式计划）
# ---------------------------------------------------------------------------


@router.get("/weather/current")
def weather_current(
    location: str = "",
    factory: str = "all",
    force: bool = False,
) -> Any:
    try:
        with db_session() as conn:
            return ok(weather.current_weather(conn, location=location, factory=factory, force=force))
    except ValueError as exc:
        return err("WEATHER_QUERY_ERROR", str(exc), 422)


@router.get("/weather/query")
def weather_query(
    location: str = "",
    start_date: str = "",
    end_date: str = "",
    factory: str = "all",
    force: bool = False,
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                weather.query_weather(
                    conn,
                    location=location,
                    start_date=start_date or None,
                    end_date=end_date or None,
                    factory=factory,
                    force=force,
                )
            )
    except ValueError as exc:
        return err("WEATHER_QUERY_ERROR", str(exc), 422)


@router.get("/weather/business-context")
def weather_business_context(factory: str = "all", force: bool = False) -> Any:
    try:
        with db_session() as conn:
            return ok(weather.get_business_context(conn, factory=factory, force=force))
    except ValueError as exc:
        return err("WEATHER_CONTEXT_ERROR", str(exc), 422)


@router.post("/weather/refresh")
def weather_refresh(
    factory: str = "all",
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> Any:
    try:
        with db_session() as conn:
            ctx = weather.get_business_context(conn, factory=factory, force=True)
            cur = weather.current_weather(conn, factory=factory, force=True)
            return ok({"business_context": ctx, "current": cur})
    except ValueError as exc:
        return err("WEATHER_REFRESH_ERROR", str(exc), 422)


@router.get("/intel/feed")
def intel_feed(
    force: bool = False,
    category: str = "",
    risk: str = "",
    limit: int = 40,
) -> Any:
    try:
        with db_session() as conn:
            return ok(industry_intel.get_feed(conn, force=force, category=category, risk=risk, limit=limit))
    except ValueError as exc:
        return err("INTEL_FEED_ERROR", str(exc), 422)


@router.post("/intel/refresh")
def intel_refresh(_user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS))) -> Any:
    try:
        with db_session() as conn:
            industry_intel.refresh_intel(conn, force=True)
            return ok(industry_intel.get_feed(conn, force=False))
    except ValueError as exc:
        return err("INTEL_REFRESH_ERROR", str(exc), 422)


# ---------------------------------------------------------------------------
# v12 多因子事件篮子沙箱（只写 sandbox_sessions 会话，转正仍走 commit + RBAC）
# ---------------------------------------------------------------------------


@router.post("/sandbox/basket/parse-preview")
def sandbox_basket_parse_preview(
    body: BasketPreviewReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> Any:
    from backend.app.services import sandbox_engine

    with db_session() as conn:
        return ok(sandbox_engine.parse_basket_preview(conn, raw_input=body.raw_input, factory=body.factory))


@router.post("/sandbox/start")
def sandbox_start(
    body: SandboxStartReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> dict[str, Any]:
    from backend.app.services import sandbox_engine

    with db_session() as conn:
        return ok(sandbox_engine.start_sandbox(conn, factory=body.factory, actor=body.actor))


@router.post("/sandbox/event")
def sandbox_start_event(
    body: SandboxEventReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> dict[str, Any]:
    """统一事件驱动快照沙箱：解析事件 → 真求解器输出 3 套可执行候选工单方案供并排对比与自由微调。"""
    from backend.app.services import sandbox_engine

    with db_session() as conn:
        return ok(
            sandbox_engine.start_event_sandbox(
                conn,
                event_text=body.event_text,
                params=body.params,
                factory=body.factory,
                actor=body.actor,
            )
        )


@router.post("/sandbox/{session_id}/basket/items")
def sandbox_basket_add_item(
    session_id: str,
    body: BasketItemAddReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> Any:
    from backend.app.services import sandbox_engine

    try:
        with db_session() as conn:
            return ok(
                sandbox_engine.add_basket_item(
                    conn,
                    session_id=session_id,
                    raw_input=body.raw_input,
                    source_type=body.source_type,
                    source_ref=body.source_ref,
                    preset=body.preset,
                    intel_id=body.intel_id,
                    location=body.location,
                    start_date=body.start_date,
                    end_date=body.end_date,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("BASKET_ADD_ERROR", str(exc), 422)


@router.post("/sandbox/{session_id}/basket/import")
def sandbox_basket_import(
    session_id: str,
    body: BasketImportReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> Any:
    from backend.app.services import sandbox_engine

    try:
        with db_session() as conn:
            return ok(
                sandbox_engine.import_basket_items(
                    conn,
                    session_id=session_id,
                    specs=body.items,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("BASKET_IMPORT_ERROR", str(exc), 422)


@router.put("/sandbox/{session_id}/basket/items/{item_id}")
def sandbox_basket_update_item(
    session_id: str,
    item_id: str,
    body: BasketItemUpdateReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> Any:
    from backend.app.services import sandbox_engine

    try:
        with db_session() as conn:
            return ok(
                sandbox_engine.update_basket_item(
                    conn,
                    session_id=session_id,
                    item_id=item_id,
                    raw_input=body.raw_input,
                    enabled=body.enabled,
                    params_patch=body.params_patch,
                )
            )
    except ValueError as exc:
        return err("BASKET_UPDATE_ERROR", str(exc), 422)


@router.delete("/sandbox/{session_id}/basket/items/{item_id}")
def sandbox_basket_remove_item(
    session_id: str,
    item_id: str,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> Any:
    from backend.app.services import sandbox_engine

    try:
        with db_session() as conn:
            return ok(sandbox_engine.remove_basket_item(conn, session_id=session_id, item_id=item_id))
    except ValueError as exc:
        return err("BASKET_REMOVE_ERROR", str(exc), 422)


@router.delete("/sandbox/{session_id}/basket")
def sandbox_basket_clear(
    session_id: str,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> Any:
    from backend.app.services import sandbox_engine

    try:
        with db_session() as conn:
            return ok(sandbox_engine.clear_basket(conn, session_id=session_id))
    except ValueError as exc:
        return err("BASKET_CLEAR_ERROR", str(exc), 422)


class MttrScenariosReq(BaseModel):
    line_code: str
    start_date: str
    factory: str = "all"
    actor: str = "计划员"


@router.post("/sandbox/mttr-scenarios")
def sandbox_mttr_scenarios(
    body: MttrScenariosReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> Any:
    from backend.app.services import sandbox_engine

    try:
        with db_session() as conn:
            return ok(
                sandbox_engine.evaluate_mttr_scenarios(
                    conn,
                    line_code=body.line_code,
                    start_date=body.start_date,
                    factory=body.factory,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("MTTR_SCENARIO_ERROR", str(exc), 422)


@router.post("/sandbox/{session_id}/basket/evaluate")
def sandbox_basket_evaluate(
    session_id: str,
    body: BasketEvaluateReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> Any:
    from backend.app.services import sandbox_engine

    try:
        with db_session() as conn:
            return ok(sandbox_engine.evaluate_basket_session(conn, session_id=session_id, actor=body.actor))
    except ValueError as exc:
        return err("BASKET_EVALUATE_ERROR", str(exc), 422)


@router.post("/sandbox/{session_id}/select-candidate")
def sandbox_select_candidate(
    session_id: str,
    body: SandboxSelectCandidateReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> Any:
    from backend.app.services import sandbox_engine

    try:
        with db_session() as conn:
            return ok(
                sandbox_engine.select_sandbox_candidate(
                    conn,
                    session_id=session_id,
                    candidate_id=body.candidate_id,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("SANDBOX_CANDIDATE_ERROR", str(exc), 422)


class SaveSandboxScenarioReq(BaseModel):
    name: str = ""
    note: str = ""
    notes: str = ""
    tier: str = "saved"
    actor: str = ""


class ApplyAltBomReq(BaseModel):
    mo_id: str
    primary_material_id: str
    alt_material_id: str = ""
    actor: str = "计划员"


@router.post("/sandbox/{session_id}/scenarios")
def api_save_sandbox_scenario(
    session_id: str,
    body: SaveSandboxScenarioReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> dict[str, Any]:
    from backend.app.services import sandbox_engine

    with db_session() as conn:
        actor = str(body.actor or "计划员")
        data = sandbox_engine.save_named_scenario(
            conn,
            session_id=session_id,
            name=str(body.name or ""),
            note=str(body.note or body.notes or ""),
            actor=actor,
        )
    return ok(data)


@router.get("/sop/expiry-clearance")
def api_sop_expiry_clearance(factory: str = "all") -> dict[str, Any]:
    from backend.app.services import shelf_life as shelf_life_svc

    with db_session() as conn:
        data = shelf_life_svc.build_expiry_clearance_board(conn, factory=factory)
    return ok(data)


@router.get("/aps/food-economics")
def api_aps_food_economics(factory: str = "all") -> dict[str, Any]:
    from backend.app.services import alt_bom as alt_bom_svc

    with db_session() as conn:
        aps_ov = aps.get_aps_overview(conn, factory=factory, plan_id="方案C", horizon_days=14)
        alt_res = alt_bom_svc.evaluate_alt_bom_options(conn, factory=factory)
        tou_res = alt_bom_svc.compute_tou_energy_bill(aps_ov, conn=conn)
    return ok({"alt_bom": alt_res, "tou_energy": tou_res})


@router.post("/ingestion/jobs/{job_id}/rollback")
def api_rollback_ingestion_job(
    job_id: str,
    actor: str = "管理员",
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DATA_WRITE)),
) -> dict[str, Any]:
    from backend.app.services import ingestion as ing_svc

    with db_session() as conn:
        try:
            res = ing_svc.rollback_ingestion_job(conn, job_id=job_id, actor=actor)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ok(res)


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
                actor=req.actor,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ok(res)


@router.get("/sandbox/scenarios")
def api_list_sandbox_scenarios(factory: str = "all", limit: int = 30) -> dict[str, Any]:
    from backend.app.services import sandbox_engine

    with db_session() as conn:
        data = sandbox_engine.list_saved_scenarios(conn, factory=factory, limit=limit)
    return ok({"scenarios": data, "count": len(data)})


@router.get("/sandbox/scenarios/compare")
def api_compare_sandbox_scenarios(a: str, b: str) -> dict[str, Any]:
    from backend.app.services import sandbox_engine

    with db_session() as conn:
        data = sandbox_engine.compare_saved_scenarios(conn, scenario_a_id=a, scenario_b_id=b)
    return ok(data)


@router.delete("/sandbox/scenarios/{scenario_id}")
def api_delete_sandbox_scenario(
    scenario_id: str,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> dict[str, Any]:
    from backend.app.services import sandbox_engine

    with db_session() as conn:
        data = sandbox_engine.delete_saved_scenario(conn, scenario_id=scenario_id)
    return ok(data)


@router.get("/sandbox/{session_id}")
def sandbox_get(session_id: str) -> Any:
    from backend.app.services import sandbox_engine

    try:
        with db_session() as conn:
            return ok(sandbox_engine.get_sandbox_state(conn, session_id=session_id))
    except ValueError as exc:
        return err("SANDBOX_NOT_FOUND", str(exc), 404)


@router.post("/sandbox/{session_id}/op")
def sandbox_apply_op(
    session_id: str,
    body: SandboxOpReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> Any:
    from backend.app.services import sandbox_engine

    try:
        with db_session() as conn:
            return ok(
                sandbox_engine.apply_sandbox_op(
                    conn,
                    session_id=session_id,
                    op_type=body.op_type,
                    payload=body.payload,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("SANDBOX_OP_ERROR", str(exc), 422)


@router.post("/sandbox/{session_id}/undo")
def sandbox_undo(
    session_id: str,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> Any:
    from backend.app.services import sandbox_engine

    try:
        with db_session() as conn:
            return ok(sandbox_engine.undo_sandbox_op(conn, session_id=session_id))
    except ValueError as exc:
        return err("SANDBOX_UNDO_ERROR", str(exc), 422)


@router.post("/sandbox/{session_id}/commit")
def sandbox_commit(
    session_id: str,
    body: SandboxCommitReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> Any:
    from backend.app.services import sandbox_engine

    try:
        with db_session() as conn:
            return ok(
                sandbox_engine.commit_sandbox_to_live(
                    conn,
                    session_id=session_id,
                    actor=body.actor,
                    note=body.note,
                )
            )
    except ValueError as exc:
        return err("SANDBOX_COMMIT_ERROR", str(exc), 422)


@router.delete("/sandbox/{session_id}")
def sandbox_discard(
    session_id: str,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> dict[str, Any]:
    from backend.app.services import sandbox_engine

    with db_session() as conn:
        return ok(sandbox_engine.discard_sandbox(conn, session_id))


# ============================================================================
# 统一共享计划策略中心（行业默认开箱模板 + 6 组跨环节联动规则）
# ============================================================================


class SharedPolicyUpdateReq(BaseModel):
    patch: dict[str, Any] = Field(default_factory=dict)
    updates: dict[str, Any] = Field(default_factory=dict)
    actor: str = "企业管理员"


class SharedPolicyTemplateReq(BaseModel):
    template_code: str
    actor: str = "企业管理员"


@router.get("/policies/shared")
def get_shared_policy_api() -> dict[str, Any]:
    from backend.app.services import planning_policy

    with db_session() as conn:
        return ok(planning_policy.get_shared_policy(conn))


@router.put("/policies/shared")
def update_shared_policy_api(
    body: SharedPolicyUpdateReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DATA_WRITE)),
) -> Any:
    from backend.app.services import planning_policy

    try:
        merged_patch = {**(body.updates or {}), **(body.patch or {})}
        with db_session() as conn:
            return ok(planning_policy.update_shared_policy(conn, patch=merged_patch, actor=body.actor))
    except ValueError as exc:
        return err("POLICY_UPDATE_ERROR", str(exc), 422)


@router.post("/policies/shared/apply-template")
def apply_shared_policy_template_api(
    body: SharedPolicyTemplateReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DATA_WRITE)),
) -> Any:
    from backend.app.services import planning_policy

    try:
        with db_session() as conn:
            return ok(
                planning_policy.apply_industry_template(
                    conn,
                    template_code=body.template_code,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("POLICY_TEMPLATE_ERROR", str(exc), 422)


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
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("APS_CREATE_LINE_ERROR", str(exc), 422)


@router.post("/aps/work-orders")
def aps_create_work_order(
    body: ApsCreateWorkOrderReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "排程主管", "需求计划员")),
) -> Any:
    try:
        with db_session() as conn:
            _ensure_plan_version_writable(conn, "aps")
            return ok(
                aps.create_work_order_or_new_sku(
                    conn,
                    is_new_sku=body.is_new_sku,
                    sku_id=body.sku_id,
                    new_sku_name=body.new_sku_name,
                    category=body.category,
                    line_code=body.line_code,
                    copy_from_sku_id=body.copy_from_sku_id,
                    qty=body.qty,
                    due_date=body.due_date,
                    priority=body.priority,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("APS_CREATE_WO_ERROR", str(exc), 422)


@router.post("/aps/work-orders/batch-move")
def aps_batch_move_work_orders(
    body: ApsBatchMoveReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "排程主管")),
) -> Any:
    try:
        with db_session() as conn:
            _ensure_plan_version_writable(conn, "aps")
            return ok(
                aps.batch_move_work_orders(
                    conn,
                    mo_ids=body.mo_ids,
                    new_line_code=body.new_line_code,
                    new_due_date=body.new_due_date,
                    new_priority=body.new_priority,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("APS_BATCH_MOVE_ERROR", str(exc), 422)


@router.post("/aps/plans/select")
def aps_select_plan(
    body: ApsPlanSelectReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(aps.select_aps_plan(conn, body.plan_id, actor=body.actor))
    except ValueError as exc:
        return err("APS_PLAN_ERROR", str(exc), 422)


@router.post("/aps/work-orders/{mo_id}/move")
def aps_move_work_order(
    mo_id: str,
    body: WorkOrderMoveReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            _ensure_plan_version_writable(conn, "aps")
            return ok(
                aps.move_work_order(
                    conn,
                    mo_id=mo_id,
                    new_line_code=body.new_line_code,
                    new_due_date=body.new_due_date,
                    new_priority=body.new_priority,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("WORK_ORDER_MOVE_REJECTED", str(exc), 422)


@router.get("/planning/clocks-status")
def planning_clocks_status() -> dict[str, Any]:
    from backend.app.services import planning_clocks

    with db_session() as conn:
        return ok(planning_clocks.get_clock_policies(conn))


@router.post("/aps/urgent/simulate")
def aps_urgent_simulate(
    body: UrgentSimReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_SOP_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(aps.simulate_urgent_order(conn, sku_id=body.sku_id, qty=body.qty, due_date=body.due_date))
    except ValueError as exc:
        return err("URGENT_SIM_ERROR", str(exc), 422)


@router.post("/aps/urgent/commit")
def aps_urgent_commit(
    body: UrgentCommitReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                aps.commit_urgent_order(
                    conn,
                    sku_id=body.sku_id,
                    qty=body.qty,
                    due_date=body.due_date,
                    option_id=body.option_id,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("URGENT_COMMIT_ERROR", str(exc), 422)


@router.get("/aps/diagnostics")
def aps_workbench_diagnostics(factory: str = Query(default="all")) -> dict[str, Any]:
    importer_trace = None  # noqa: F841
    with db_session() as conn:
        res = aps_orchestrator.get_aps_workbench_diagnostics(conn, factory=factory)
        try:
            from backend.app.services import tracing as _tracing

            _tracing.record_span(
                conn,
                span_kind="aps_diag",
                name="排产诊断（瓶颈/齐套/冻结/约束体检）",
                elapsed_ms=25,
                status="ok",
                attributes={
                    "module": "aps_diag", "ok": True, "args": {"factory": factory},
                    "input": {"factory": factory},
                    "output": _tracing.json.dumps(res, ensure_ascii=False, default=str)[:1200],
                    "result_preview": _tracing.json.dumps(res, ensure_ascii=False, default=str)[:8000],
                    "data_recalled": {"keys": list(res.keys())[:12] if isinstance(res, dict) else []},
                    "rules": [{"rule_id": "APS-DIAG", "label": "排产体检规则", "detail": "冻结区/物料齐套/产能负荷/换线约束统一诊断"}],
                },
            )
        except Exception:
            pass
        return ok(res)


@router.post("/aps/rules/learn")
def aps_learn_manual_rule(
    body: ApsLearnRuleReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "排程主管")),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                aps_orchestrator.learn_manual_scheduling_rule(
                    conn,
                    rule_type=body.rule_type,
                    from_line_code=body.from_line_code,
                    to_line_code=body.to_line_code,
                    sku_id=body.sku_id,
                    sku_name=body.sku_name,
                    line_code=body.line_code,
                    buffer_hours=body.buffer_hours,
                    note_text=body.note_text,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("APS_LEARN_RULE_ERROR", str(exc), 422)


@router.put("/aps/rules/{rule_id}")
def aps_toggle_factory_rule(
    rule_id: str,
    body: ApsToggleRuleReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "排程主管")),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                aps_orchestrator.toggle_aps_factory_rule(
                    conn,
                    rule_id=rule_id,
                    enabled=body.enabled,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("APS_TOGGLE_RULE_ERROR", str(exc), 422)


@router.get("/aps/orchestration/studio")
def aps_orchestration_studio(factory: str = Query(default="all")) -> dict[str, Any]:
    with db_session() as conn:
        return ok(aps_orchestrator.get_orchestration_studio(conn, factory=factory))


@router.put("/aps/orchestration/operators/{op_id}")
def aps_orchestration_update_operator(
    op_id: str,
    body: ApsOperatorUpdateReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                aps_orchestrator.update_operator(
                    conn,
                    op_id=op_id,
                    is_enabled=body.is_enabled,
                    seq_order=body.seq_order,
                    params=body.params,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("APS_OPERATOR_ERROR", str(exc), 422)


@router.post("/aps/orchestration/playbooks")
def aps_orchestration_save_playbook(
    body: ApsPlaybookSaveReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                aps_orchestrator.save_playbook(
                    conn,
                    name=body.name,
                    description=body.description,
                    operator_overrides=body.operator_overrides,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("APS_PLAYBOOK_ERROR", str(exc), 422)


@router.post("/aps/orchestration/run")
def aps_orchestration_run(
    body: ApsOrchestrateRunReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                aps_orchestrator.run_ai_aps_orchestration(
                    conn,
                    playbook_id=body.playbook_id,
                    user_intent=body.user_intent,
                    factory=body.factory,
                    horizon_days=body.horizon_days,
                    start_date=body.start_date,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("APS_ORCHESTRATE_ERROR", str(exc), 422)


@router.post("/aps/orchestration/drafts/{draft_id}/review")
def aps_orchestration_review_draft(
    draft_id: str,
    body: ApsDraftReviewReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "排程主管")),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                aps_orchestrator.review_aps_draft(
                    conn,
                    draft_id=draft_id,
                    decision=body.decision,
                    feedback_text=body.feedback_text,
                    save_as_kb_rule=body.save_as_kb_rule,
                    reorchestrate=body.reorchestrate,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("APS_DRAFT_REVIEW_ERROR", str(exc), 422)


# ============================================================================
# 5. 执行层 · 执行闭环
# ============================================================================


@router.get("/execution/overview")
def execution_overview(factory: str = Query(default="all")) -> dict[str, Any]:
    with db_session() as conn:
        return ok(execution.get_execution_overview(conn, factory=factory))


@router.post("/execution/feedback")
def execution_feedback(
    body: ExecutionFeedbackReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_EXEC_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(execution.apply_execution_feedback(conn, cause_code=body.cause_code, actor=body.actor))
    except ValueError as exc:
        return err("FEEDBACK_ERROR", str(exc), 404)


@router.post("/execution/calibrate-rate")
def execution_calibrate_rate(
    body: MesRateCalibrateReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_EXEC_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                execution.apply_mes_rate_calibration(
                    conn,
                    line_code=body.line_code,
                    new_net_rate=body.new_net_rate,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("CALIBRATE_RATE_ERROR", str(exc), 422)


@router.post("/execution/rolling-replan")
def execution_rolling_replan(
    _user: dict[str, Any] = Depends(require_roles(*ROLE_EXEC_WRITE)),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(execution.rolling_replan(conn))


@router.post("/execution/reports")
def execution_submit_report(
    body: WorkOrderReportReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_EXEC_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                execution.submit_work_order_report(
                    conn,
                    mo_id=body.mo_id,
                    actual_qty=body.actual_qty,
                    actual_hours=body.actual_hours,
                    dev_cause=body.dev_cause,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("REPORT_SUBMIT_ERROR", str(exc), 422)


# ============================================================================
# 6. 平台层 · 企业配置、数据中台与 SKU 画像档案室
# ============================================================================


@router.get("/config/bundle")
def config_bundle() -> dict[str, Any]:
    with db_session() as conn:
        return ok(governance.get_enterprise_config_bundle(conn))


@router.post("/config/template")
def config_apply_template(
    body: TemplateApplyReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DATA_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(governance.apply_industry_template(conn, body.template_name, actor=body.actor))
    except ValueError as exc:
        return err("TEMPLATE_ERROR", str(exc), 422)


@router.put("/config/constraints")
def config_update_constraint(
    body: ConstraintUpdateReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "数据管理员", "排程主管")),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                governance.update_constraint(
                    conn,
                    item_name=body.item_name,
                    value_num=body.value_num,
                    is_enabled=body.is_enabled,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("CONSTRAINT_ERROR", str(exc), 422)


@router.put("/config/changeover")
def config_update_changeover(
    body: ChangeoverUpdateReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "数据管理员", "排程主管")),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                governance.update_changeover(
                    conn, scenario=body.scenario, duration_min=body.duration_min, actor=body.actor
                )
            )
    except ValueError as exc:
        return err("CHANGEOVER_ERROR", str(exc), 422)


@router.post("/config/factors")
def config_add_factor(
    body: FactorAddReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DATA_OR_DEMAND)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(governance.add_factor(conn, factor_name=body.factor_name, factor_type=body.factor_type, owner=body.owner))
    except ValueError as exc:
        return err("FACTOR_ERROR", str(exc), 422)


@router.delete("/config/factors/{factor_name}")
def config_delete_factor(
    factor_name: str,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DATA_OR_DEMAND)),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(governance.delete_factor(conn, factor_name))


@router.post("/config/factors/screen")
def config_screen_factors(
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DATA_OR_DEMAND)),
) -> dict[str, Any]:
    with db_session() as conn:
        ent = conn.execute("SELECT active_batch_id FROM enterprise_config WHERE id = 1").fetchone()
        bid = str(ent["active_batch_id"]) if ent else "B20261207-03"
        return ok(forecasting.screen_factors(conn, bid, actor="计划员"))


# ---- 双层治理中心（企业管理员治理层 + 实施运维排障层） ----

class GovPolicyUpdateReq(BaseModel):
    policy_key: str
    value_num: float
    actor: str = "企业管理员"


class GovFlagUpdateReq(BaseModel):
    enabled: bool
    actor: str = "企业管理员"


class GovQuarantineResolveReq(BaseModel):
    action: str = Field(default="fix", pattern="^(fix|ignore)$")
    actor: str = "数据管理员"
    fields: dict[str, Any] | None = None


class GovChangeRequestReq(BaseModel):
    scenario: str = ""
    scope: str = ""
    kpi_preview: dict[str, Any] = Field(default_factory=dict)
    actor: str = "计划主管"
    note: str = ""
    cr_no: str | None = None
    kind: str = "policy"
    patch: dict[str, Any] | None = None
    payload: dict[str, Any] | None = None


@router.get("/governance/center")
def governance_center() -> dict[str, Any]:
    with db_session() as conn:
        return ok(governance_center_service.get_governance_center(conn))


@router.post("/governance/reconciliation/run")
def governance_reconciliation_run(
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DATA_OR_DEMAND)),
) -> Any:
    with db_session() as conn:
        return ok(governance_center_service.run_reconciliation(conn, actor="数据管理员"))


@router.post("/governance/quarantine/{item_id}/resolve")
def governance_resolve_quarantine(
    item_id: str,
    body: GovQuarantineResolveReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DATA_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            if body.action == "fix" and body.fields:
                return ok(config_center.fix_quarantine_item(conn, item_id=item_id, fields=body.fields, actor=body.actor))
            return ok(governance_center_service.resolve_quarantine(conn, item_id, body.action, actor=body.actor))
    except ValueError as exc:
        return err("QUARANTINE_ERROR", str(exc), 422)


@router.put("/governance/policies")
def governance_update_policy(
    body: GovPolicyUpdateReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DATA_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(governance_center_service.update_policy(conn, body.policy_key, body.value_num, actor=body.actor))
    except ValueError as exc:
        return err("POLICY_ERROR", str(exc), 422)


@router.put("/governance/flags/{flag_key}")
def governance_set_flag(
    flag_key: str,
    body: GovFlagUpdateReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DATA_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(governance_center_service.set_flag(conn, flag_key, body.enabled, actor=body.actor))
    except ValueError as exc:
        return err("FLAG_ERROR", str(exc), 422)


@router.post("/governance/unit-conversions/{record_id}/replay")
def governance_replay_unit_conversion(
    record_id: str,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(governance_center_service.replay_unit_conversion(conn, record_id, actor="运维工程师"))
    except ValueError as exc:
        return err("REPLAY_ERROR", str(exc), 422)


@router.get("/governance/change-requests")
def governance_change_requests(
    limit: int = Query(default=8, ge=1, le=50),
    _user: dict[str, Any] = Depends(require_authenticated),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(governance_center_service.get_change_requests(conn, limit=limit))


@router.get("/governance/change-requests/next")
def governance_next_change_request() -> dict[str, Any]:
    with db_session() as conn:
        return ok(governance_center_service.next_change_request_no(conn))


@router.post("/governance/change-requests")
def governance_create_change_request(
    body: GovChangeRequestReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                governance_center_service.create_change_request(
                    conn,
                    scenario=body.scenario,
                    scope=body.scope,
                    kpi_preview=body.kpi_preview,
                    actor=body.actor,
                    note=body.note,
                    cr_no=body.cr_no,
                    kind=body.kind,
                    patch=body.patch,
                    payload=body.payload,
                )
            )
    except ValueError as exc:
        return err("CHANGE_REQUEST_ERROR", str(exc), 422)


@router.get("/profiles")
def profiles_list(review_status: str | None = Query(default=None)) -> dict[str, Any]:
    with db_session() as conn:
        return ok(profiles.list_profiles(conn, review_status=review_status))


@router.get("/profiles/{sku_id}")
def profile_detail(sku_id: str) -> Any:
    with db_session() as conn:
        data = profiles.get_profile(conn, sku_id)
        if data is None:
            return err("PROFILE_NOT_FOUND", f"未找到 SKU {sku_id} 的画像档案", 404)
        return ok(data)


@router.post("/profiles/generate")
def profiles_generate(
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DATA_OR_DEMAND)),
) -> dict[str, Any]:
    with db_session() as conn:
        ent = conn.execute("SELECT active_batch_id FROM enterprise_config WHERE id = 1").fetchone()
        bid = str(ent["active_batch_id"]) if ent else "B20261207-03"
        return ok(profiles.generate_profiles_for_batch(conn, bid, generated_by="manual-refresh"))


@router.patch("/profiles/{sku_id}")
def profile_update(
    sku_id: str,
    body: ProfileUpdateReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DATA_OR_DEMAND)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                profiles.update_profile_review(
                    conn,
                    sku_id=sku_id,
                    review_status=body.review_status,
                    ai_summary=body.ai_summary,
                    manual_notes=body.manual_notes,
                    risk_explanation=body.risk_explanation,
                    tags=body.tags,
                    actor=body.actor,
                    reason=body.reason,
                )
            )
    except ValueError as exc:
        return err("PROFILE_UPDATE_ERROR", str(exc), 422)


# ============================================================================
# 7. 平台层 · 运维、审核中心、知识库、导入导出
# ============================================================================


@router.get("/ops/overview")
def ops_overview() -> dict[str, Any]:
    with db_session() as conn:
        return ok(governance.get_ops_overview(conn))


@router.post("/ops/reviews/{todo_id}/act")
def ops_review_act(
    todo_id: str,
    body: ReviewActReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_SOP_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                governance.act_on_review_todo(
                    conn,
                    todo_id=todo_id,
                    action=body.action,
                    conclusion=body.conclusion,
                    write_kb_rule=body.write_kb_rule,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("REVIEW_ACT_ERROR", str(exc), 422)


@router.patch("/ops/knowledge-rules/{rule_id}")
def ops_rule_toggle(
    rule_id: str,
    body: RuleToggleReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "数据管理员", "排程主管", "需求计划员")),
) -> Any:
    try:
        with db_session() as conn:
            return ok(governance.toggle_knowledge_rule(conn, rule_id=rule_id, status=body.status, actor=body.actor))
    except ValueError as exc:
        return err("RULE_TOGGLE_ERROR", str(exc), 422)


@router.post("/ops/inbox/clear")
def ops_inbox_clear(
    user: dict[str, Any] = Depends(require_roles("管理层", "计划主管")),
) -> dict[str, Any]:
    """一键归档当前收件箱中的待处理演示事件与追问，进入清爽空白收件箱（不改动任何业务主数据）。"""
    from backend.app.db.connection import append_audit, now_iso

    with db_session() as conn:
        ts = now_iso()
        actor = str(user.get("display_name") or user.get("username") or "管理员")
        c1 = conn.execute(
            "UPDATE review_todos SET status='已忽略', handler=?, handled_at=?, conclusion='批量归档清空收件箱' WHERE status='待审核'",
            (actor, ts),
        ).rowcount
        c2 = conn.execute(
            "UPDATE ai_clarifications SET status='已忽略', answered_at=? WHERE status='待回答'",
            (ts,),
        ).rowcount
        append_audit(
            conn,
            actor=actor,
            action_type="清空待办收件箱",
            target_obj="inbox",
            before_val=f"待审核 {c1} / 待澄清 {c2}",
            after_val="已全部归档",
            notes="用户主动清空待办收件箱以进入清爽工作态",
        )
        return ok({"cleared_reviews": int(c1 or 0), "cleared_clarifications": int(c2 or 0)})


@router.post("/ops/import/seed")
def ops_import_seed(
    user: dict[str, Any] = Depends(require_roles("管理层")),
) -> Any:
    if get_settings().platform_env == "production" and os.environ.get("ALLOW_SEED_RESET", "").strip().lower() != "true":
        return err("SEED_RESET_DISABLED", "生产环境默认禁止清空重置演示数据（需显式配置 ALLOW_SEED_RESET=true）", 403)
    with db_session() as conn:
        res = importer.import_seed_workbooks(conn, reset=True)
        prof_res = profiles.generate_profiles_for_batch(conn, "B20261207-03", generated_by="seed-bootstrap")
        res["generated_profiles"] = prof_res["generated_profiles"]
        append_audit(
            conn,
            actor=str(user.get("display_name") or user.get("username") or "管理层"),
            action_type="演示数据重置",
            target_obj="seed_workbooks",
            before_val="历史业务表",
            after_val="已重新导入标准演示数据（审计日志完整保留）",
            approval_status="已生效",
            notes="受管理层权限保护的数据重置操作",
        )
        return ok(res)


@router.post("/ops/import/upload")
async def ops_import_upload(
    file: UploadFile = File(...),
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DATA_WRITE)),
) -> Any:
    try:
        content = await read_upload_bytes_limited(file)
        with db_session() as conn:
            res = importer.import_uploaded_sales_file(conn, file.filename or "upload.csv", content)
            return ok(res)
    except UploadTooLargeError as exc:
        return err("UPLOAD_TOO_LARGE", str(exc), 413)
    except ValueError as exc:
        return err("UPLOAD_IMPORT_ERROR", str(exc), 422)


@router.get("/ops/exports/{report_type}")
def ops_export_report(
    report_type: str,
    version: str | None = Query(default=None),
    factory: str = Query(default="all"),
) -> Any:
    try:
        with db_session() as conn:
            path, fname = exporter.export_report(conn, report_type, version=version, factory=factory)
        return FileResponse(
            path=str(path),
            filename=fname,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    except ValueError as exc:
        return err("EXPORT_ERROR", str(exc), 422)


# ============================================================================
# 8. 受控 AI Agent 编排接口
# ============================================================================


@router.post("/agent/chat")
def agent_chat(
    body: AgentChatReq,
    user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> dict[str, Any]:
    # 强制使用签名 Token 解析出的真实角色覆写前端 context，杜绝角色伪造绕过 Harness 工具隔离
    safe_ctx = dict(body.context or {})
    safe_ctx["role"] = str(user.get("role") or "管理层")
    safe_ctx["username"] = str(user.get("username") or "admin")
    if "route" not in safe_ctx and safe_ctx.get("page"):
        safe_ctx["route"] = safe_ctx["page"]
    with db_session() as conn:
        return ok(orchestrator.ask_agent(conn, question=body.question, context=safe_ctx, history=body.history))


@router.post("/agent/chat/stream")
def agent_chat_stream(
    body: AgentChatReq,
    user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> StreamingResponse:
    """SSE 流式 AI 助手对话接口：实时返回中文业务查数进度、逐段文本与最终结构化溯源卡片。"""
    safe_ctx = dict(body.context or {})
    safe_ctx["role"] = str(user.get("role") or "管理层")
    safe_ctx["username"] = str(user.get("username") or "admin")
    if "route" not in safe_ctx and safe_ctx.get("page"):
        safe_ctx["route"] = safe_ctx["page"]
    gen = orchestrator.stream_agent_chat(
        question=body.question,
        context=safe_ctx,
        history=body.history,
    )
    return StreamingResponse(
        gen,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/agent/runs")
def agent_runs(limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
    with db_session() as conn:
        return ok(ledger.list_recent_runs(conn, limit=limit))


# ============================================================================
# 9. 可视化大模型配置、AI 异构数据接入 Harness、关系中台图谱与画像编排接口
# ============================================================================


@router.get("/config/llm")
def config_llm_get() -> dict[str, Any]:
    with db_session() as conn:
        return ok(llm_client.get_public_llm_config(conn))


@router.put("/config/llm")
def config_llm_save(
    body: LlmConfigSaveReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "数据管理员")),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(
            llm_client.save_llm_config(
                conn,
                provider_preset=body.provider_preset,
                base_url=body.base_url,
                api_key=body.api_key,
                model=body.model,
                temperature=body.temperature,
                enabled=body.enabled,
                actor=body.actor,
            )
        )


@router.post("/config/llm/test")
def config_llm_test(
    body: LlmTestReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "数据管理员")),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(
            llm_client.test_llm_connection(
                conn,
                provider_preset=body.provider_preset,
                base_url=body.base_url,
                api_key=body.api_key,
                model=body.model,
            )
        )


@router.get("/ingestion/state")
def ingestion_state() -> dict[str, Any]:
    with db_session() as conn:
        return ok(ingestion.list_recipes_and_jobs(conn))


@router.post("/ingestion/preview")
async def ingestion_preview(
    file: UploadFile = File(...),
    sheet_name: str | None = Query(default=None),
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DATA_WRITE)),
) -> Any:
    try:
        content = await read_upload_bytes_limited(file)
        with db_session() as conn:
            return ok(
                ingestion.preview_heterogeneous_file(
                    conn, filename=file.filename or "upload.csv", content=content, sheet_name=sheet_name
                )
            )
    except UploadTooLargeError as exc:
        return err("UPLOAD_TOO_LARGE", str(exc), 413)
    except ValueError as exc:
        return err("INGESTION_PREVIEW_ERROR", str(exc), 422)


@router.post("/ingestion/commit")
def ingestion_commit(
    body: IngestionCommitReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DATA_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                ingestion.commit_ingestion_job(
                    conn,
                    job_id=body.job_id,
                    target_table=body.target_table,
                    column_mapping=body.column_mapping,
                    granularity=body.granularity,
                    unit_multiplier=body.unit_multiplier,
                    skip_anomalies=body.skip_anomalies,
                    save_recipe=body.save_recipe,
                    recipe_name=body.recipe_name,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("INGESTION_COMMIT_ERROR", str(exc), 422)


@router.get("/graph/metrics")
def graph_flexible_metrics(
    metric: str = Query(...),
    sku_id: str | None = Query(default=None),
    month: str | None = Query(default=None),
    category: str | None = Query(default=None),
    factory: str = Query(default="all"),
    version: str | None = Query(default=None),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                graph.query_flexible_metrics(
                    conn, metric=metric, sku_id=sku_id, month=month, category=category, factory=factory, version=version
                )
            )
    except ValueError as exc:
        return err("GRAPH_METRIC_ERROR", str(exc), 422)


@router.get("/graph/{entity_type}/{entity_id}")
def graph_entity(entity_type: str, entity_id: str, version: str | None = Query(default=None)) -> Any:
    try:
        with db_session() as conn:
            return ok(graph.query_entity_graph(conn, entity_type=entity_type, entity_id=entity_id, version=version))
    except ValueError as exc:
        return err("GRAPH_ENTITY_ERROR", str(exc), 404)


@router.get("/profiles/{sku_id}/analogs")
def profile_analogs(sku_id: str, top_k: int = Query(default=3, ge=1, le=6)) -> Any:
    try:
        with db_session() as conn:
            return ok(profiles.match_analog_skus(conn, sku_id, top_k=top_k))
    except ValueError as exc:
        return err("ANALOG_ERROR", str(exc), 404)


@router.post("/profiles/{sku_id}/ai-enrich")
def profile_ai_enrich(
    sku_id: str,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DATA_OR_DEMAND)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(profiles.enrich_profile_with_ai(conn, sku_id))
    except ValueError as exc:
        return err("PROFILE_ENRICH_ERROR", str(exc), 422)


@router.post("/profiles/{sku_id}/scenario-draft")
def profile_scenario_draft(
    sku_id: str,
    body: ScenarioDraftReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DEMAND_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                profiles.generate_special_scenario_draft(
                    conn,
                    sku_id=sku_id,
                    scenario_type=body.scenario_type,
                    prompt_hint=body.prompt_hint,
                    weeks=body.weeks,
                    version=body.version,
                )
            )
    except ValueError as exc:
        return err("SCENARIO_DRAFT_ERROR", str(exc), 422)


# ============================================================================
# 10. 分级自治、全局追问收口（含角色域）、规则文档自动配参、全链路定时计划
# ============================================================================


@router.get("/autonomy/policy")
def get_autonomy_policy_api() -> dict[str, Any]:
    with db_session() as conn:
        return ok(autonomy_and_docs.get_autonomy_policy(conn))


@router.put("/autonomy/policy")
def update_autonomy_policy_api(
    body: AutonomyPolicyReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ADMIN)),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(
            autonomy_and_docs.update_autonomy_policy(
                conn,
                autonomy_mode=body.autonomy_mode,
                auto_clean_low_risk=body.auto_clean_low_risk,
                max_demand_total_delta_pct=body.max_demand_total_delta_pct,
                max_aps_ot_cost_increase=body.max_aps_ot_cost_increase,
                auto_adopt_clean_factors=body.auto_adopt_clean_factors,
                actor=body.actor,
            )
        )


@router.get("/clarifications")
def list_clarifications_api(
    owner_role: str = Query(default="all"),
    status: str = Query(default="待回答"),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok({
            "items": autonomy_and_docs.list_clarifications(conn, owner_role=owner_role, status=status),
            "roles": list(autonomy_and_docs.ROLE_OPTIONS),
        })


@router.post("/clarifications/{clarification_id}/answer")
def answer_clarification_api(
    clarification_id: str,
    body: ClarificationAnswerReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                autonomy_and_docs.answer_clarification(
                    conn,
                    clarification_id=clarification_id,
                    answer_value=body.answer_value,
                    ignore=body.ignore,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("CLARIFICATION_ERROR", str(exc), 422)


@router.get("/auto-plan/schedule")
def get_auto_plan_schedule_api() -> dict[str, Any]:
    with db_session() as conn:
        return ok(autonomy_and_docs.get_auto_plan_schedule(conn))


@router.put("/auto-plan/schedule")
def update_auto_plan_schedule_api(
    body: AutoPlanScheduleReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "排程主管", "需求计划员")),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(
            autonomy_and_docs.update_auto_plan_schedule(
                conn,
                is_enabled=body.is_enabled,
                cadence=body.cadence,
                run_weekday=body.run_weekday,
                run_time=body.run_time,
                interval_hours=body.interval_hours,
                factory=body.factory,
                actor=body.actor,
            )
        )


@router.post("/auto-plan/run")
def run_auto_plan_api(
    body: AutoPlanRunReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "排程主管", "需求计划员")),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(
            autonomy_and_docs.run_full_chain_auto_plan(
                conn,
                factory=body.factory,
                trigger_source=body.trigger_source,
                actor=body.actor,
            )
        )


@router.get("/rule-docs/imports")
def list_rule_docs_api() -> dict[str, Any]:
    with db_session() as conn:
        return ok(autonomy_and_docs.list_rule_doc_imports(conn))


@router.post("/rule-docs/parse-text")
def parse_rule_doc_text_api(
    body: RuleDocTextReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DATA_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                autonomy_and_docs.parse_rule_document(
                    conn,
                    filename=body.filename,
                    raw_text=body.raw_text,
                    auto_apply=body.auto_apply,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("RULE_DOC_ERROR", str(exc), 422)


@router.post("/rule-docs/parse-file")
async def parse_rule_doc_file_api(
    file: UploadFile = File(...),
    auto_apply: bool = Query(default=False),
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DATA_WRITE)),
) -> Any:
    try:
        content = await read_upload_bytes_limited(file)
        with db_session() as conn:
            return ok(
                autonomy_and_docs.parse_rule_document(
                    conn,
                    filename=file.filename or "规则文档.txt",
                    content_bytes=content,
                    auto_apply=auto_apply,
                )
            )
    except UploadTooLargeError as exc:
        return err("UPLOAD_TOO_LARGE", str(exc), 413)
    except ValueError as exc:
        return err("RULE_DOC_FILE_ERROR", str(exc), 422)


@router.post("/rule-docs/{import_id}/apply")
def apply_rule_doc_api(
    import_id: str,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DATA_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(autonomy_and_docs.apply_rule_doc_import(conn, import_id=import_id))
    except ValueError as exc:
        return err("RULE_DOC_APPLY_ERROR", str(exc), 422)


# ============================================================================
# 11. 按域拆分的高内聚子路由聚合挂载
# ============================================================================
from backend.app.api.routers.cleaning_factors import router as cleaning_factors_router
from backend.app.api.routers.enterprise import router as enterprise_router

router.include_router(cleaning_factors_router)
router.include_router(enterprise_router)


@router.get("/sop/workbench")
def sop_inventory_workbench(
    category: str = Query(default="all"),
    search: str = Query(default=""),
    health: str = Query(default="all"),
    warehouse: str = Query(default="all"),
    factory: str = Query(default="all"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(
            sop.get_inventory_workbench(
                conn,
                category=category,
                search=search,
                health=health,
                warehouse=warehouse,
                factory=factory,
                page=page,
                page_size=page_size,
            )
        )


@router.get("/sop/workbench/sku/{sku_id}")
def sop_inventory_workbench_sku(sku_id: str) -> Any:
    try:
        with db_session() as conn:
            return ok(sop.get_sku_workbench_detail(conn, sku_id))
    except ValueError as exc:
        return err("SKU_NOT_FOUND", str(exc), 404)


class SkuInventoryParamsReq(BaseModel):
    reorder_mode: str | None = None
    moq_qty: float | None = None
    max_stock_days: float | None = None
    transfer_floor_days: float | None = None
    actor: str = "库存计划员"


@router.put("/sop/workbench/params/{sku_id}")
def sop_inventory_params_update(
    sku_id: str,
    body: SkuInventoryParamsReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_SOP_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                sop.update_sku_inventory_params(
                    conn,
                    sku_id=sku_id,
                    reorder_mode=body.reorder_mode,
                    moq_qty=body.moq_qty,
                    max_stock_days=body.max_stock_days,
                    transfer_floor_days=body.transfer_floor_days,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("INVENTORY_PARAMS_ERROR", str(exc), 422)


# ============================================================================
# 9. V8 核心主闭环：全要素配置 / 可执行生产计划表 / 车间执行回流
# ============================================================================


@router.get("/core/config")
def core_config_get() -> dict[str, Any]:
    with db_session() as conn:
        return ok(core_loop.get_core_config(conn))


@router.put("/core/config/policy")
def core_config_policy_update(body: dict[str, Any], _user: Any = Depends(require_roles("管理层", "数据管理员", "需求计划员", "排程主管"))) -> Any:
    try:
        with db_session() as conn:
            patch = body.get("patch") if isinstance(body.get("patch"), dict) else {k: v for k, v in body.items() if k != "actor"}
            return ok(core_loop.update_forecast_and_inventory_policy(conn, patch, actor=str(body.get("actor") or "计划经理")))
    except ValueError as exc:
        return err("CORE_CONFIG_ERROR", str(exc), 422)


@router.put("/core/config/customer-rule")
def core_config_customer_rule(body: dict[str, Any], _user: Any = Depends(require_roles("管理层", "数据管理员", "需求计划员", "排程主管"))) -> Any:
    try:
        with db_session() as conn:
            return ok(core_loop.upsert_customer_rule(conn, body, actor=str(body.get("actor") or "计划经理")))
    except ValueError as exc:
        return err("CORE_CUSTOMER_RULE_ERROR", str(exc), 422)


@router.put("/core/config/routing/{sku_id}")
def core_config_routing(sku_id: str, body: dict[str, Any], _user: Any = Depends(require_roles("管理层", "数据管理员", "排程主管"))) -> Any:
    try:
        with db_session() as conn:
            return ok(core_loop.upsert_sku_routing(conn, sku_id, body, actor=str(body.get("actor") or "工艺工程师")))
    except ValueError as exc:
        return err("CORE_ROUTING_ERROR", str(exc), 422)


@router.put("/core/config/changeover")
def core_config_changeover(body: dict[str, Any], _user: Any = Depends(require_roles("管理层", "数据管理员", "排程主管"))) -> Any:
    try:
        with db_session() as conn:
            return ok(core_loop.upsert_asymmetric_changeover(conn, body, actor=str(body.get("actor") or "工艺工程师")))
    except ValueError as exc:
        return err("CORE_CHANGEOVER_ERROR", str(exc), 422)


@router.put("/core/config/bom/{sku_id}")
def core_config_bom(sku_id: str, body: dict[str, Any], _user: Any = Depends(require_roles("管理层", "数据管理员", "排程主管"))) -> Any:
    try:
        with db_session() as conn:
            return ok(core_loop.upsert_bom_config(conn, sku_id, body, actor=str(body.get("actor") or "工艺工程师")))
    except ValueError as exc:
        return err("CORE_BOM_ERROR", str(exc), 422)


@router.put("/core/config/analog/{sku_id}")
def core_config_analog(sku_id: str, body: dict[str, Any], _user: Any = Depends(require_roles("管理层", "数据管理员", "需求计划员", "排程主管"))) -> Any:
    try:
        with db_session() as conn:
            return ok(
                core_loop.upsert_sku_analog(
                    conn, sku_id, str(body.get("analog_sku_id") or ""),
                    scale_factor=float(body.get("scale_factor") or 1.0),
                    actor=str(body.get("actor") or "计划经理"),
                )
            )
    except ValueError as exc:
        return err("CORE_ANALOG_ERROR", str(exc), 422)


@router.get("/core/trace/material/{material_id}")
def core_trace_material(material_id: str) -> dict[str, Any]:
    with db_session() as conn:
        return ok(core_loop.trace_material_impact(conn, material_id))


@router.get("/aps/executable-plan")
def aps_executable_plan(
    factory: str = Query(default="all"),
    horizon_days: int = Query(default=14, ge=3, le=90),
    start_date: str | None = Query(default=None),
) -> Any:
    try:
        with db_session() as conn:
            return ok(core_loop.build_executable_plan(conn, factory=factory, horizon_days=horizon_days, start_date=start_date))
    except ValueError as exc:
        return err("EXEC_PLAN_ERROR", str(exc), 422)


@router.get("/aps/executable-plan/export")
def aps_executable_plan_export(
    factory: str = Query(default="all"),
    horizon_days: int = Query(default=14, ge=3, le=90),
    start_date: str | None = Query(default=None),
) -> Any:
    from urllib.parse import quote

    try:
        with db_session() as conn:
            data, fname = core_loop.export_executable_plan_xlsx(conn, factory=factory, horizon_days=horizon_days, start_date=start_date)
        return StreamingResponse(
            iter([data]),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname)}"},
        )
    except ValueError as exc:
        return err("EXEC_PLAN_EXPORT_ERROR", str(exc), 422)


@router.get("/execution/dashboard")
def execution_dashboard(factory: str = Query(default="all")) -> dict[str, Any]:
    with db_session() as conn:
        return ok(core_loop.get_execution_dashboard(conn, factory=factory))


@router.post("/execution/mes-reports")
def execution_mes_report_post(
    body: dict[str, Any],
    _user: Any = Depends(require_roles(*ROLE_EXEC_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                core_loop.report_work_order(
                    conn,
                    mo_id=str(body.get("mo_id") or ""),
                    good_qty=float(body.get("good_qty") or 0.0),
                    scrap_qty=float(body.get("scrap_qty") or 0.0),
                    actual_hours=float(body.get("actual_hours") or 0.0),
                    report_date=body.get("report_date"),
                    operator=str(body.get("operator") or "车间班长"),
                    notes=str(body.get("notes") or ""),
                )
            )
    except (ValueError, TypeError) as exc:
        return err("MES_REPORT_ERROR", str(exc), 422)


@router.post("/execution/mes-reports/import")
async def execution_mes_reports_import(
    file: UploadFile = File(...),
    _user: Any = Depends(require_roles(*ROLE_EXEC_WRITE)),
) -> Any:
    try:
        content = await read_upload_bytes_limited(file)
        with db_session() as conn:
            return ok(core_loop.import_reports_bulk(conn, content, file.filename or "reports.csv"))
    except UploadTooLargeError as exc:
        return err("UPLOAD_TOO_LARGE", str(exc), 413)
    except ValueError as exc:
        return err("MES_REPORT_IMPORT_ERROR", str(exc), 422)


@router.post("/execution/receipts")
def execution_receipt_post(
    body: dict[str, Any],
    _user: Any = Depends(require_roles(*ROLE_EXEC_WRITE, *ROLE_SOP_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                core_loop.receipt_finished_goods(
                    conn,
                    mo_id=str(body.get("mo_id") or ""),
                    qty=float(body.get("qty") or 0.0),
                    warehouse_code=str(body.get("warehouse_code") or "WH-DG"),
                    production_date=body.get("production_date"),
                    auto_release=bool(body.get("auto_release") or False),
                    operator=str(body.get("operator") or "仓库管理员"),
                )
            )
    except (ValueError, TypeError) as exc:
        return err("RECEIPT_ERROR", str(exc), 422)


@router.post("/execution/qa-release")
def execution_qa_release_post(
    body: dict[str, Any],
    _user: Any = Depends(require_roles(*ROLE_EXEC_WRITE, *ROLE_SOP_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                core_loop.release_finished_batch(
                    conn,
                    batch_no=str(body.get("batch_no") or ""),
                    mo_id=str(body.get("mo_id") or ""),
                    decision=str(body.get("decision") or "release"),
                    actor=str(body.get("actor") or "质检员"),
                )
            )
    except ValueError as exc:
        return err("QA_RELEASE_ERROR", str(exc), 422)


@router.post("/execution/shipments")
def execution_shipment_post(
    body: dict[str, Any],
    _user: Any = Depends(require_roles(*ROLE_EXEC_WRITE, *ROLE_SOP_WRITE)),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                core_loop.ship_sales_order(
                    conn,
                    order_id=(str(body.get("order_id")) if body.get("order_id") else None),
                    sku_id=(str(body.get("sku_id")) if body.get("sku_id") else None),
                    qty=(float(body.get("qty")) if body.get("qty") is not None else None),
                    customer=str(body.get("customer") or ""),
                    channel=str(body.get("channel") or ""),
                    ship_date=body.get("ship_date"),
                    warehouse_code=(str(body.get("warehouse_code")) if body.get("warehouse_code") else None),
                    actor=str(body.get("actor") or "仓库发货员"),
                    refresh_forecast=bool(body.get("refresh_forecast", True)),
                )
            )
    except (ValueError, TypeError) as exc:
        return err("SHIPMENT_ERROR", str(exc), 422)


@router.post("/execution/receipts/import")
async def execution_receipts_import(
    file: UploadFile = File(...),
    _user: Any = Depends(require_roles(*ROLE_EXEC_WRITE, *ROLE_SOP_WRITE)),
) -> Any:
    try:
        content = await read_upload_bytes_limited(file)
        with db_session() as conn:
            return ok(core_loop.import_receipts_bulk(conn, content, file.filename or "receipts.csv"))
    except UploadTooLargeError as exc:
        return err("UPLOAD_TOO_LARGE", str(exc), 413)
    except ValueError as exc:
        return err("RECEIPT_IMPORT_ERROR", str(exc), 422)


@router.post("/execution/shipments/import")
async def execution_shipments_import(
    file: UploadFile = File(...),
    refresh_forecast: bool = Query(default=True),
    _user: Any = Depends(require_roles(*ROLE_EXEC_WRITE, *ROLE_SOP_WRITE)),
) -> Any:
    try:
        content = await read_upload_bytes_limited(file)
        with db_session() as conn:
            return ok(core_loop.import_shipments_bulk(conn, content, file.filename or "shipments.csv", refresh_forecast=refresh_forecast))
    except UploadTooLargeError as exc:
        return err("UPLOAD_TOO_LARGE", str(exc), 413)
    except ValueError as exc:
        return err("SHIPMENT_IMPORT_ERROR", str(exc), 422)


# ============================================================================
# V9 配置与排障中心（扁平单一数据源：基础主数据 / 计划规则 / 数据治理 / AI 排障）
# ============================================================================


class ConfigOpenReq(BaseModel):
    mode: str = "immediate"
    actor: str = "计划经理"


class ConfigRulesUpdateReq(BaseModel):
    updates: dict[str, Any] = Field(default_factory=dict)
    mode: str = "immediate"  # immediate 立即生效 / pending 提交变更单审批
    actor: str = "计划经理"
    note: str = ""


class ConfigUnitsReq(BaseModel):
    base_unit: str = "箱"
    conversions: list[dict[str, Any]] = Field(default_factory=list)
    actor: str = "数据管理员"


class ConfigChangeReq(BaseModel):
    kind: str = "policy"
    patch: dict[str, Any] | None = None
    payload: dict[str, Any] | None = None
    scenario: str = ""
    scope: str = ""
    actor: str = "计划经理"
    note: str = ""
    kpi_preview: dict[str, Any] = Field(default_factory=dict)


class ConfigQuarantineFixReq(BaseModel):
    fields: dict[str, Any] = Field(default_factory=dict)
    actor: str = "数据管理员"


class ConfigDecisionReq(BaseModel):
    actor: str = "企业管理员"
    reason: str = ""


class ConfigSnapshotReq(BaseModel):
    action_label: str = "手动安全快照"
    target_ref: str = "配置与排障中心"
    actor: str = "企业管理员"


class ConfigSkuLineRateReq(BaseModel):
    sku_id: str
    line_code: str
    net_rate: float
    eff_factor: float | None = None
    is_primary: bool | None = None
    is_enabled: bool = True
    actor: str = "工艺工程师"


@router.get("/config-center/processes")
def config_center_processes() -> dict[str, Any]:
    with db_session() as conn:
        mat = config_center.get_sku_line_rate_matrix(conn)
        return ok({"processes": mat["processes"], "process_line_compat": mat["process_line_compat"]})


@router.get("/config-center/sku-line-rates")
def config_center_list_sku_line_rates(
    line_code: str | None = Query(default=None),
    sku_id: str | None = Query(default=None),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(config_center.get_sku_line_rate_matrix(conn, line_code=line_code, sku_id=sku_id))


@router.put("/config-center/sku-line-rates")
def config_center_upsert_sku_line_rate(
    body: ConfigSkuLineRateReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "排程主管", "数据管理员")),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                config_center.upsert_sku_line_rate(
                    conn,
                    sku_id=body.sku_id,
                    line_code=body.line_code,
                    net_rate=body.net_rate,
                    eff_factor=body.eff_factor,
                    is_primary=body.is_primary,
                    is_enabled=body.is_enabled,
                    actor=body.actor or str(_user.get("display_name") or "工艺工程师"),
                )
            )
    except ValueError as exc:
        return err("CONFIG_SKU_LINE_RATE_ERROR", str(exc), 422)


@router.get("/config-center/bootstrap")
def config_center_bootstrap() -> dict[str, Any]:
    with db_session() as conn:
        return ok(config_center.get_config_center_bootstrap(conn))


@router.post("/config-center/rules")
@router.put("/config-center/rules")
def config_center_update_rules(
    body: ConfigRulesUpdateReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "数据管理员", "需求计划员", "排程主管")),
) -> Any:
    try:
        with db_session() as conn:
            from backend.app.services import planning_policy

            if not body.updates:
                return err("CONFIG_RULES_EMPTY", "未提供任何规则变更", 422)
            if body.mode == "pending":
                cr = config_center.create_config_change_request(
                    conn, kind="policy", patch=body.updates, scenario=body.note or "计划规则变更",
                    actor=body.actor, note=body.note,
                )
                return ok({"mode": "pending", "change_request": cr, "policy": planning_policy.get_shared_policy(conn)["policy"]})
            before = planning_policy.get_shared_policy(conn)["policy"]
            updated = planning_policy._coerce_policy_patch(before, dict(body.updates))
            diff = config_center.policy_diff(before, updated)
            if not diff:
                return err("CONFIG_RULES_NOOP", "没有检测到任何规则差异", 422)
            res = planning_policy.update_shared_policy(conn, patch=dict(body.updates), actor=body.actor)
            return ok({"mode": "immediate", "policy": res["policy"], "diff": diff, "change_request": None})
    except ValueError as exc:
        return err("CONFIG_RULES_ERROR", str(exc), 422)


@router.post("/config-center/rules/apply-preset")
def config_center_apply_preset(
    body: ConfigOpenReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "数据管理员", "需求计划员", "排程主管")),
) -> Any:
    """唯一开箱预设：一键帮填默认规则值（写入同一份单源规则，可逐项微调）。"""
    try:
        with db_session() as conn:
            from backend.app.services import planning_policy

            default_pol = dict(planning_policy.INDUSTRY_TEMPLATES["fmcg_standard"]["values"])
            patch = {k: v for k, v in default_pol.items() if k not in ("template_code", "template_name")}
            if body.mode == "pending":
                cr = config_center.create_config_change_request(
                    conn, kind="policy", patch=patch, scenario="一键回填开箱默认规则", actor=body.actor, note=body.actor,
                )
                return ok({"mode": "pending", "change_request": cr})
            before = planning_policy.get_shared_policy(conn)["policy"]
            updated = planning_policy._coerce_policy_patch(before, patch)
            diff = config_center.policy_diff(before, updated)
            res = planning_policy.update_shared_policy(conn, patch=patch, actor=body.actor)
            return ok({"mode": "immediate", "policy": res["policy"], "diff": diff, "template": planning_policy.INDUSTRY_TEMPLATES["fmcg_standard"]["template_name"]})
    except ValueError as exc:
        return err("CONFIG_PRESET_ERROR", str(exc), 422)


@router.get("/config-center/units")
def config_center_list_units() -> dict[str, Any]:
    with db_session() as conn:
        return ok({"items": config_center.list_sku_units(conn)})


@router.get("/config-center/units/{sku_id}")
def config_center_get_units(sku_id: str) -> dict[str, Any]:
    with db_session() as conn:
        items = config_center.list_sku_units(conn, sku_id=sku_id)
        if not items:
            return err("CONFIG_UNIT_NOT_FOUND", f"未找到 SKU：{sku_id}", 404)
        return ok(items[0])


@router.put("/config-center/units/{sku_id}")
def config_center_save_units(
    sku_id: str,
    body: ConfigUnitsReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "数据管理员", "需求计划员")),
) -> Any:
    try:
        with db_session() as conn:
            res = config_center.upsert_sku_units(
                conn, sku_id=sku_id, base_unit=body.base_unit, conversions=body.conversions, actor=body.actor,
            )
            return ok(res)
    except ValueError as exc:
        return err("CONFIG_UNIT_ERROR", str(exc), 422)


@router.post("/config-center/lines")
@router.put("/config-center/lines/{line_code}")
def config_center_save_line(
    body: dict[str, Any],
    line_code: str | None = None,
    _user: dict[str, Any] = Depends(require_roles("管理层", "排程主管", "数据管理员")),
) -> Any:
    payload = dict(body or {})
    if line_code:
        payload["line_code"] = line_code
    try:
        with db_session() as conn:
            return ok(config_center.save_production_line(conn, payload, actor=str(payload.get("actor") or "排程主管")))
    except ValueError as exc:
        return err("CONFIG_LINE_ERROR", str(exc), 422)


@router.delete("/config-center/lines/{line_code}")
def config_center_disable_line(
    line_code: str,
    actor: str = Query(default="排程主管"),
    _user: dict[str, Any] = Depends(require_roles("管理层", "排程主管", "数据管理员")),
) -> Any:
    try:
        with db_session() as conn:
            return ok(config_center.save_production_line(conn, {"line_code": line_code, "status": "停用"}, actor=actor))
    except ValueError as exc:
        return err("CONFIG_LINE_ERROR", str(exc), 422)


@router.post("/config-center/shifts")
def config_center_save_shift(
    body: dict[str, Any],
    _user: dict[str, Any] = Depends(require_roles("管理层", "排程主管", "数据管理员")),
) -> Any:
    try:
        with db_session() as conn:
            return ok(config_center.save_shift_item(conn, body, actor=str(body.get("actor") or "排程主管")))
    except ValueError as exc:
        return err("CONFIG_SHIFT_ERROR", str(exc), 422)


@router.delete("/config-center/shifts/{item_id}")
def config_center_delete_shift(
    item_id: int,
    actor: str = Query(default="排程主管"),
    _user: dict[str, Any] = Depends(require_roles("管理层", "排程主管", "数据管理员")),
) -> Any:
    try:
        with db_session() as conn:
            return ok(config_center.delete_shift_item(conn, item_id, actor=actor))
    except ValueError as exc:
        return err("CONFIG_SHIFT_ERROR", str(exc), 422)


@router.post("/config-center/downtime")
def config_center_save_downtime(
    body: dict[str, Any],
    _user: dict[str, Any] = Depends(require_roles("管理层", "排程主管", "数据管理员")),
) -> Any:
    try:
        with db_session() as conn:
            return ok(config_center.save_downtime(conn, body, actor=str(body.get("actor") or "排程主管")))
    except ValueError as exc:
        return err("CONFIG_DOWNTIME_ERROR", str(exc), 422)


@router.delete("/config-center/downtime/{downtime_id}")
def config_center_delete_downtime(
    downtime_id: int,
    actor: str = Query(default="排程主管"),
    _user: dict[str, Any] = Depends(require_roles("管理层", "排程主管", "数据管理员")),
) -> Any:
    try:
        with db_session() as conn:
            return ok(config_center.delete_downtime_row(conn, downtime_id, actor=actor))
    except ValueError as exc:
        return err("CONFIG_DOWNTIME_ERROR", str(exc), 422)


@router.post("/config-center/changeover")
def config_center_save_changeover(
    body: dict[str, Any],
    _user: dict[str, Any] = Depends(require_roles("管理层", "排程主管", "数据管理员")),
) -> Any:
    try:
        with db_session() as conn:
            return ok(config_center.save_changeover_matrix(conn, body, actor=str(body.get("actor") or "工艺工程师")))
    except ValueError as exc:
        return err("CONFIG_CHANGEOVER_ERROR", str(exc), 422)


@router.post("/config-center/customer-rules")
def config_center_save_customer_rule(
    body: dict[str, Any],
    _user: dict[str, Any] = Depends(require_roles("管理层", "数据管理员", "需求计划员")),
) -> Any:
    try:
        with db_session() as conn:
            return ok(core_loop.upsert_customer_rule(conn, body, actor=str(body.get("actor") or "计划经理")))
    except ValueError as exc:
        return err("CONFIG_CUSTOMER_RULE_ERROR", str(exc), 422)


@router.get("/config-center/quarantine")
def config_center_quarantine(status: str | None = Query(default=None)) -> dict[str, Any]:
    with db_session() as conn:
        return ok(config_center.list_quarantine(conn, status=status))


@router.post("/config-center/quarantine/{item_id}/fix")
def config_center_quarantine_fix(
    item_id: str,
    body: ConfigQuarantineFixReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "数据管理员", "需求计划员")),
) -> Any:
    try:
        with db_session() as conn:
            return ok(config_center.fix_quarantine_item(conn, item_id=item_id, fields=body.fields, actor=body.actor))
    except ValueError as exc:
        return err("CONFIG_QUARANTINE_FIX_ERROR", str(exc), 422)


@router.post("/config-center/quarantine/{item_id}/ignore")
def config_center_quarantine_ignore(
    item_id: str,
    body: ConfigDecisionReq | None = None,
    _user: dict[str, Any] = Depends(require_roles("管理层", "数据管理员", "需求计划员")),
) -> Any:
    try:
        actor = (body.actor if body else "数据管理员") or "数据管理员"
        with db_session() as conn:
            return ok(config_center.ignore_quarantine_item(conn, item_id, actor=actor))
    except ValueError as exc:
        return err("CONFIG_QUARANTINE_IGNORE_ERROR", str(exc), 422)


@router.post("/governance/change-requests/{cr_no}/approve")
def governance_approve_change_request(cr_no: str, body: ConfigDecisionReq | None = None, _user: dict[str, Any] = Depends(require_roles("管理层", "数据管理员"))) -> Any:
    try:
        actor = (body.actor if body else "企业管理员") or "企业管理员"
        with db_session() as conn:
            return ok(config_center.approve_change_request(conn, cr_no, actor=actor))
    except ValueError as exc:
        return err("CHANGE_APPROVE_ERROR", str(exc), 422)


@router.post("/governance/change-requests/{cr_no}/reject")
def governance_reject_change_request(cr_no: str, body: ConfigDecisionReq | None = None, _user: dict[str, Any] = Depends(require_roles("管理层", "数据管理员"))) -> Any:
    try:
        actor = (body.actor if body else "企业管理员") or "企业管理员"
        reason = (body.reason if body else "") or ""
        with db_session() as conn:
            return ok(config_center.reject_change_request(conn, cr_no, actor=actor, reason=reason))
    except ValueError as exc:
        return err("CHANGE_REJECT_ERROR", str(exc), 422)


@router.get("/config-center/change-requests")
def config_center_change_requests(
    limit: int = Query(default=30, ge=1, le=100),
    _user: dict[str, Any] = Depends(require_authenticated),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(config_center.list_change_requests(conn, limit=limit))


@router.post("/config-center/change-requests")
def config_center_create_change_request(
    body: ConfigChangeReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "数据管理员", "需求计划员", "排程主管")),
) -> Any:
    try:
        with db_session() as conn:
            return ok(config_center.create_config_change_request(
                conn, kind=body.kind, patch=body.patch, payload=body.payload,
                scenario=body.scenario, scope=body.scope, actor=body.actor, note=body.note,
                kpi_preview=body.kpi_preview,
            ))
    except ValueError as exc:
        return err("CONFIG_CHANGE_REQUEST_ERROR", str(exc), 422)


@router.post("/config-center/change-requests/{cr_no}/approve")
def config_center_approve_change_request(
    cr_no: str,
    body: ConfigDecisionReq | None = None,
    _user: dict[str, Any] = Depends(require_roles("管理层", "数据管理员")),
) -> Any:
    try:
        actor = (body.actor if body else "企业管理员") or "企业管理员"
        with db_session() as conn:
            return ok(config_center.approve_change_request(conn, cr_no, actor=actor))
    except ValueError as exc:
        return err("CONFIG_CHANGE_APPROVE_ERROR", str(exc), 422)


@router.post("/config-center/change-requests/{cr_no}/reject")
def config_center_reject_change_request(
    cr_no: str,
    body: ConfigDecisionReq | None = None,
    _user: dict[str, Any] = Depends(require_roles("管理层", "数据管理员")),
) -> Any:
    try:
        actor = (body.actor if body else "企业管理员") or "企业管理员"
        reason = (body.reason if body else "") or ""
        with db_session() as conn:
            return ok(config_center.reject_change_request(conn, cr_no, actor=actor, reason=reason))
    except ValueError as exc:
        return err("CONFIG_CHANGE_REJECT_ERROR", str(exc), 422)


@router.post("/config-center/snapshots")
def config_center_create_snapshot(
    body: ConfigSnapshotReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "数据管理员", "需求计划员", "排程主管")),
) -> Any:
    try:
        with db_session() as conn:
            from backend.app.services import snapshots as snap_service

            snap_id = snap_service.create_snapshot(
                conn, domain="config", action_label=body.action_label, target_ref=body.target_ref, actor=body.actor,
            )
            return ok({"snapshot_id": snap_id, "domain": "config", "status": "可回滚"})
    except ValueError as exc:
        return err("CONFIG_SNAPSHOT_ERROR", str(exc), 422)


@router.post("/traces/{trace_id}/feedback")
def post_trace_feedback(
    trace_id: str,
    body: dict[str, Any],
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> Any:
    try:
        from backend.app.services import tracing as tracing_svc

        with db_session() as conn:
            return ok(
                tracing_svc.save_trace_feedback(
                    conn,
                    trace_id,
                    rating=str(body.get("rating") or ""),
                    comment=str(body.get("comment") or ""),
                    actor=str(body.get("actor") or _user.get("display_name") or "计划员"),
                )
            )
    except ValueError as exc:
        return err("TRACE_FEEDBACK_ERROR", str(exc), 422)


@router.delete("/config-center/customer-rules/{rule_id}")
def delete_config_customer_rule(
    rule_id: str,
    actor: str = Query(default="品控"),
    _user: dict[str, Any] = Depends(require_roles("管理层", "数据管理员", "排程主管", "计划主管")),
) -> Any:
    try:
        with db_session() as conn:
            return ok(config_center.delete_customer_rule(conn, rule_id, actor=actor))
    except ValueError as exc:
        return err("CUSTOMER_RULE_DELETE_ERROR", str(exc), 422)


# ======================== v12.6 可插拔行业包架构与企业闭环 API ========================

@router.get("/platform/capabilities")
def get_platform_capabilities_api() -> Any:
    from backend.app.core import industry_packs

    with db_session() as conn:
        return ok(industry_packs.get_platform_capabilities(conn))


@router.put("/platform/industry-pack")
def put_platform_industry_pack_api(
    body: dict[str, Any],
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ADMIN)),
) -> Any:
    from backend.app.core import industry_packs

    try:
        pack_id = str(body.get("pack_id") or "").strip()
        actor = str(body.get("actor") or _user.get("display_name") or "企业管理员")
        with db_session() as conn:
            return ok(industry_packs.switch_industry_pack(conn, pack_id=pack_id, actor=actor))
    except ValueError as exc:
        return err("INDUSTRY_PACK_ERROR", str(exc), 422)


@router.put("/platform/capabilities")
def put_platform_capabilities_api(
    body: dict[str, Any],
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ADMIN)),
) -> Any:
    from backend.app.core import industry_packs

    try:
        actor = str(body.get("actor") or _user.get("display_name") or "企业管理员")
        with db_session() as conn:
            return ok(
                industry_packs.update_platform_capabilities(
                    conn,
                    capabilities=body.get("capabilities"),
                    uom=body.get("uom") or body.get("uom_overrides"),
                    custom_intel_keywords=body.get("custom_intel_keywords"),
                    actor=actor,
                )
            )
    except ValueError as exc:
        return err("CAPABILITIES_UPDATE_ERROR", str(exc), 422)


@router.get("/sop/drp/transit")
def get_drp_transit_orders_api(status: str = Query(default="all")) -> Any:
    with db_session() as conn:
        return ok(sop.list_drp_transit_orders(conn, status=status))


@router.post("/sop/drp/transit/{transit_id}/receive")
def post_drp_transit_receive_api(
    transit_id: str,
    body: dict[str, Any] | None = None,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_SOP_WRITE)),
) -> Any:
    try:
        actor = str((body or {}).get("actor") or _user.get("display_name") or "收货仓管员")
        with db_session() as conn:
            return ok(sop.receive_drp_transit_order(conn, transit_id=transit_id, actor=actor))
    except ValueError as exc:
        return err("DRP_TRANSIT_RECEIVE_ERROR", str(exc), 422)


@router.get("/sop/lots")
def get_sop_lots_api(
    warehouse: str = Query(default="all"),
    sku_id: str | None = Query(default=None),
    qc_status: str = Query(default="all"),
    limit: int = Query(default=80, ge=1, le=500),
) -> Any:
    from backend.app.services import lot_lifecycle

    with db_session() as conn:
        return ok(
            lot_lifecycle.get_lot_lifecycle_overview(
                conn,
                warehouse=warehouse,
                sku_id=sku_id,
                qc_status=qc_status,
                limit=limit,
            )
        )


@router.post("/sop/lots/{lot_id}/release")
def post_sop_lot_release_api(
    lot_id: str,
    body: dict[str, Any] | None = None,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_SOP_WRITE)),
) -> Any:
    from backend.app.services import lot_lifecycle

    try:
        actor = str((body or {}).get("actor") or _user.get("display_name") or "品控主管")
        with db_session() as conn:
            return ok(lot_lifecycle.release_qa_lot(conn, lot_id=lot_id, actor=actor))
    except ValueError as exc:
        return err("LOT_RELEASE_ERROR", str(exc), 422)


@router.put("/sop/eligibility-rules")
def put_sop_eligibility_rules_api(
    body: dict[str, Any],
    _user: dict[str, Any] = Depends(require_roles(*ROLE_SOP_WRITE)),
) -> Any:
    from backend.app.services import lot_lifecycle

    try:
        channel_name = str(body.get("channel_name") or body.get("channel_code") or "").strip()
        min_rem_ratio = float(body.get("min_remaining_ratio", body.get("min_rem_ratio", 0.5)))
        hold_h = float(body.get("hold_hours_default", 48.0))
        desc = str(body.get("description") or "")
        actor = str(body.get("actor") or _user.get("display_name") or "品控主管")
        with db_session() as conn:
            return ok(
                lot_lifecycle.update_eligibility_rule(
                    conn,
                    channel_name=channel_name,
                    min_remaining_ratio=min_rem_ratio,
                    hold_hours_default=hold_h,
                    description=desc,
                    actor=actor,
                )
            )
    except ValueError as exc:
        return err("ELIGIBILITY_RULE_ERROR", str(exc), 422)


@router.get("/orders/soft-pegs")
def get_order_soft_pegs_api(
    sku_id: str | None = Query(default=None),
    active_only: bool = Query(default=True),
) -> Any:
    from backend.app.services import order_feasibility

    with db_session() as conn:
        items = order_feasibility.list_soft_pegs(conn, sku_id=sku_id, active_only=active_only)
        return ok({"items": items, "count": len(items)})


@router.post("/orders/soft-pegs")
def post_order_soft_peg_api(
    body: dict[str, Any],
    _user: dict[str, Any] = Depends(require_roles(*ROLE_SOP_WRITE)),
) -> Any:
    from backend.app.services import order_feasibility

    try:
        actor = str(body.get("actor") or _user.get("display_name") or "销售计划员")
        with db_session() as conn:
            return ok(
                order_feasibility.create_soft_peg(
                    conn,
                    sku_id=str(body.get("sku_id") or "").strip(),
                    qty=float(body.get("qty") or 0),
                    customer=str(body.get("customer") or body.get("customer_name") or "大客户意向单").strip(),
                    channel=str(body.get("channel") or "").strip(),
                    warehouse_code=str(body.get("warehouse_code") or "").strip().upper(),
                    requested_due_date=str(body.get("requested_due_date") or body.get("requested_date") or "").strip(),
                    ttl_hours=int(body.get("ttl_hours") or 24),
                    actor=actor,
                )
            )
    except ValueError as exc:
        return err("SOFT_PEG_CREATE_ERROR", str(exc), 422)


@router.post("/orders/soft-pegs/{peg_id}/confirm")
def post_order_soft_peg_confirm_api(
    peg_id: str,
    body: dict[str, Any] | None = None,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_SOP_WRITE)),
) -> Any:
    from backend.app.services import order_feasibility

    try:
        actor = str((body or {}).get("actor") or _user.get("display_name") or "销售计划员")
        with db_session() as conn:
            return ok(order_feasibility.confirm_soft_peg(conn, peg_id=peg_id, actor=actor))
    except ValueError as exc:
        return err("SOFT_PEG_CONFIRM_ERROR", str(exc), 422)


@router.post("/orders/soft-pegs/{peg_id}/release")
def post_order_soft_peg_release_api(
    peg_id: str,
    body: dict[str, Any] | None = None,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_SOP_WRITE)),
) -> Any:
    from backend.app.services import order_feasibility

    try:
        actor = str((body or {}).get("actor") or _user.get("display_name") or "销售计划员")
        with db_session() as conn:
            return ok(order_feasibility.release_soft_peg(conn, peg_id=peg_id, actor=actor))
    except ValueError as exc:
        return err("SOFT_PEG_RELEASE_ERROR", str(exc), 422)


@router.get("/cockpit/accountability")
def get_cockpit_accountability_api(factory: str = Query(default="all")) -> Any:
    from backend.app.services import accountability

    with db_session() as conn:
        return ok(accountability.get_accountability_scorecard(conn, factory=factory))


# ============================================================================
# v12.7 深度企业化闭环：缺货配额 Allocation / 多级 BOM 展算 / FVA 审计 / Outbox 连接器
# ============================================================================

@router.get("/allocation/rules")
def api_v127_allocation_rules(sku_id: str = Query(default="*")) -> dict[str, Any]:
    from backend.app.services import allocation as alloc_svc
    with db_session() as conn:
        return ok(alloc_svc.list_allocation_rules(conn, sku_id=sku_id))


@router.put("/allocation/rules")
def api_v127_allocation_rules_put(
    payload: dict[str, Any],
    user: dict[str, Any] = Depends(require_roles(*ROLE_SOP_WRITE)),
) -> Any:
    from backend.app.services import allocation as alloc_svc
    try:
        with db_session() as conn:
            return ok(
                alloc_svc.upsert_allocation_rules(
                    conn,
                    sku_id=str(payload.get("sku_id") or "*"),
                    rules=list(payload.get("rules") or []),
                    actor=str(user.get("display_name") or "S&OP计划员"),
                )
            )
    except ValueError as exc:
        return err("ALLOCATION_INVALID", str(exc), 422)


@router.post("/allocation/simulate")
def api_v127_allocation_simulate(
    payload: dict[str, Any],
    _user: dict[str, Any] = Depends(require_roles(*ROLE_SOP_WRITE)),
) -> dict[str, Any]:
    from backend.app.services import allocation as alloc_svc
    with db_session() as conn:
        return ok(
            alloc_svc.simulate_shortage_allocation(
                conn,
                sku_id=str(payload.get("sku_id") or "SKU-1001"),
                total_available_qty=float(payload.get("total_available_qty") or 500.0),
                channel_demands=payload.get("channel_demands"),
            )
        )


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


@router.get("/demand/fva-audit")
def api_v127_fva_audit(factory: str = Query(default="all")) -> dict[str, Any]:
    from backend.app.services import fva_audit as fva_svc
    with db_session() as conn:
        return ok(fva_svc.get_fva_audit_report(conn, factory=factory))


@router.get("/connectors/dashboard")
def api_v127_connectors_dashboard(
    _user: dict[str, Any] = Depends(require_authenticated),
) -> dict[str, Any]:
    from backend.app.services import connectors as conn_svc
    with db_session() as conn:
        return ok(conn_svc.get_connectors_dashboard(conn))


@router.post("/connectors/outbox/dispatch")
def api_v127_connectors_outbox_dispatch(
    payload: dict[str, Any] | None = None,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DATA_WRITE)),
) -> dict[str, Any]:
    from backend.app.services import connectors as conn_svc
    body = payload or {}
    with db_session() as conn:
        return ok(
            conn_svc.dispatch_outbox_sandbox(
                conn,
                sandbox_mode=bool(body.get("sandbox_mode", True)),
                limit=int(body.get("limit") or 10),
            )
        )


@router.post("/connectors/outbox/{outbox_id}/replay")
def api_v127_connectors_outbox_replay(
    outbox_id: str,
    user: dict[str, Any] = Depends(require_roles(*ROLE_DATA_WRITE)),
) -> Any:
    from backend.app.services import connectors as conn_svc
    try:
        with db_session() as conn:
            return ok(
                conn_svc.replay_outbox_item(
                    conn,
                    outbox_id=outbox_id,
                    actor=str(user.get("display_name") or "系统管理员"),
                )
            )
    except ValueError as exc:
        return err("OUTBOX_REPLAY_ERROR", str(exc), 404)


# ==============================================================================
# v13.0 Industrial Hard-Constraint APS & Closed-Loop Execution Endpoints
# ==============================================================================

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


# ==============================================================================
# v13.1 QMS Quality Hold & Scrap Replenishment, Transfer Batch, Subcontracting
# ==============================================================================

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


@router.get("/aps/work-orders/{mo_id}/pegging-trace")
def aps_work_order_pegging_trace(
    mo_id: str,
    factory: str = Query(default="all"),
    horizon_days: int = Query(default=14, ge=3, le=60),
) -> dict[str, Any]:
    with db_session() as conn:
        data = aps.get_work_order_pegging_trace(conn, mo_id, factory=factory, horizon_days=horizon_days)
    return ok(data)


# =============================================================================
# v13.5.0 Phase 3: 旺季高负荷实战压力包 (85%-95%) 切换接口
# =============================================================================
class LoadProfileToggleRequest(BaseModel):
    enable: bool = True
    actor: str = "计划员"


@router.get("/aps/load-profile")
def api_get_load_profile() -> dict[str, Any]:
    try:
        from app.services.aps_enterprise_constraints import get_load_profile_status
    except ImportError:
        from backend.app.services.aps_enterprise_constraints import get_load_profile_status
    with db_session() as conn:
        return ok(get_load_profile_status(conn))


@router.post("/aps/load-profile/toggle")
def api_toggle_load_profile(
    req: LoadProfileToggleRequest,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_APS_WRITE)),
) -> dict[str, Any]:
    try:
        from app.services.aps_enterprise_constraints import toggle_peak_stress_mode
    except ImportError:
        from backend.app.services.aps_enterprise_constraints import toggle_peak_stress_mode
    with db_session() as conn:
        res = toggle_peak_stress_mode(conn, enable=req.enable, actor=req.actor)
        try:
            from app.db.cache import bump_write_version as _bwv
        except ImportError:
            from backend.app.db.cache import bump_write_version as _bwv
        _bwv(conn)
        return ok(res, "已切换至旺季满载实战模式 (85%-95%)" if req.enable else "已 100% 无损还原至常态基线")


# ==============================================================================
# v13.6.0: 上线与试运行交付（5 张标准主数据模板 + 脏数据预检器 + Shadow Run ROI + Outbox 加固）
# ==============================================================================

@router.get("/rollout/templates")
def api_v136_rollout_templates() -> Any:
    from backend.app.services import enterprise_rollout as ro_svc
    return ok({"templates": ro_svc.list_master_data_templates()})


@router.get("/rollout/templates/{template_key}/download")
def api_v136_rollout_template_download(template_key: str) -> Any:
    from fastapi.responses import Response
    from backend.app.services import enterprise_rollout as ro_svc
    try:
        filename, csv_content = ro_svc.render_template_csv(template_key)
        return Response(
            content=csv_content.encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    except ValueError as exc:
        return err("TEMPLATE_NOT_FOUND", str(exc), 404)


@router.post("/rollout/validate-csv")
def api_v136_rollout_validate_csv(
    body: dict[str, Any] = Body(...),
    _user: dict[str, Any] = Depends(require_roles(*ROLE_DATA_WRITE)),
) -> Any:
    from backend.app.services import enterprise_rollout as ro_svc
    try:
        with db_session() as conn:
            res = ro_svc.validate_master_data_csv(
                conn,
                template_key=str(body.get("template_key") or "skus"),
                csv_text=str(body.get("csv_text") or ""),
            )
            return ok(res)
    except ValueError as exc:
        return err("CSV_VALIDATE_ERROR", str(exc), 400)


@router.get("/rollout/shadow-run-report")
def api_v136_shadow_run_report() -> Any:
    from backend.app.services import enterprise_rollout as ro_svc
    with db_session() as conn:
        return ok(ro_svc.compute_shadow_run_report(conn))


@router.post("/rollout/shadow-run-snapshot")
def api_v136_shadow_run_snapshot(
    body: dict[str, Any] = Body(default={}),
    user: dict[str, Any] = Depends(require_roles(*ROLE_DATA_WRITE)),
) -> Any:
    from backend.app.services import enterprise_rollout as ro_svc
    with db_session() as conn:
        snap = ro_svc.save_shadow_run_snapshot(
            conn,
            actor=str(user.get("display_name") or "厂长"),
            note=str(body.get("note") or ""),
        )
        return ok({"snapshot": snap, "snapshots": ro_svc.list_shadow_run_snapshots(conn)})


@router.get("/rollout/outbox-status")
def api_v136_outbox_status() -> Any:
    from backend.app.services import enterprise_rollout as ro_svc
    with db_session() as conn:
        return ok(ro_svc.get_outbox_status(conn))


@router.post("/rollout/outbox/{outbox_id}/retry")
def api_v136_outbox_retry(
    outbox_id: str,
    user: dict[str, Any] = Depends(require_roles(*ROLE_DATA_WRITE)),
) -> Any:
    from backend.app.services import enterprise_rollout as ro_svc
    try:
        with db_session() as conn:
            res = ro_svc.retry_outbox_entry(
                conn,
                outbox_id=outbox_id,
                actor=str(user.get("display_name") or "系统管理员"),
            )
            return ok(res)
    except ValueError as exc:
        return err("OUTBOX_RETRY_ERROR", str(exc), 404)


@router.post("/rollout/outbox/test-idempotency")
def api_v136_outbox_test_idempotency(
    user: dict[str, Any] = Depends(require_roles(*ROLE_DATA_WRITE)),
) -> Any:
    from backend.app.services import enterprise_rollout as ro_svc
    with db_session() as conn:
        res = ro_svc.test_outbox_idempotency(
            conn,
            actor=str(user.get("display_name") or "系统管理员"),
        )
        return ok(res)


# =============================================================================
# v14.2.0: 断货一键补产自动排产闭环 + 全站统一计划版本管理（demand/mps/aps）
# =============================================================================

@router.post("/sop/shortage-auto-schedule")
def api_v142_sop_shortage_auto_schedule(
    body: dict[str, Any] = Body(default_factory=dict),
    user: dict[str, Any] = Depends(require_roles(*ROLE_SOP_WRITE)),
) -> Any:
    from backend.app.services import sop as sop_svc
    from backend.app.db.cache import bump_write_version

    try:
        with db_session() as conn:
            _ensure_plan_version_writable(conn, "aps")
            res = sop_svc.auto_schedule_shortage_replenishment(
                conn,
                sku_id=str(body["sku_id"]) if body.get("sku_id") else None,
                warehouse_code=str(body["warehouse_code"]) if body.get("warehouse_code") else None,
                top_n=int(body.get("top_n") or 5),
                actor=str(user.get("display_name") or "计划主管"),
                factory=str(body.get("factory") or "all"),
            )
            bump_write_version(conn)
            return ok(res)
    except ValueError as exc:
        return err("SHORTAGE_AUTO_SCHEDULE_ERROR", str(exc), 400)


@router.get("/versions")
def api_v142_list_versions(domain: str = Query(default="aps")) -> Any:
    from backend.app.services import plan_versions as pv_svc

    try:
        with db_session() as conn:
            return ok({"domain": domain, "versions": pv_svc.list_versions(conn, domain=domain)})
    except ValueError as exc:
        return err("VERSION_LIST_ERROR", str(exc), 400)


@router.post("/versions/publish")
def api_v142_publish_version(
    body: dict[str, Any] = Body(default_factory=dict),
    user: dict[str, Any] = Depends(require_roles(*ROLE_SOP_WRITE)),
) -> Any:
    from backend.app.services import plan_versions as pv_svc

    try:
        with db_session() as conn:
            ver = pv_svc.publish_version(
                conn,
                domain=str(body.get("domain") or "aps"),
                version_tag=str(body["version_tag"]) if body.get("version_tag") else None,
                freeze=bool(body.get("freeze", False)),
                notes=str(body.get("notes") or ""),
                actor=str(user.get("display_name") or "计划主管"),
            )
            return ok({"version": ver, "versions": pv_svc.list_versions(conn, domain=str(body.get("domain") or "aps"))})
    except ValueError as exc:
        return err("VERSION_PUBLISH_ERROR", str(exc), 400)


@router.get("/versions/diff")
def api_v142_diff_versions(
    base_id: str = Query(...),
    target_id: str = Query(...),
) -> Any:
    from backend.app.services import plan_versions as pv_svc

    try:
        with db_session() as conn:
            return ok(pv_svc.diff_versions(conn, base_id=base_id, target_id=target_id))
    except ValueError as exc:
        return err("VERSION_DIFF_ERROR", str(exc), 400)


@router.post("/versions/{version_id}/rollback")
def api_v142_rollback_version(
    version_id: str,
    user: dict[str, Any] = Depends(require_roles(*ROLE_SOP_WRITE)),
) -> Any:
    from backend.app.services import plan_versions as pv_svc
    from backend.app.db.cache import bump_write_version

    try:
        with db_session() as conn:
            res = pv_svc.rollback_version(
                conn,
                version_id=version_id,
                actor=str(user.get("display_name") or "计划主管"),
            )
            bump_write_version(conn)
            return ok({**res, "versions": pv_svc.list_versions(conn, domain=res["domain"])})
    except ValueError as exc:
        return err("VERSION_ROLLBACK_ERROR", str(exc), 400)
