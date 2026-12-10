"""企业级扩展子路由：回滚快照、多级 BOM 请购、RBAC 登录切换、ERP/MES 连接器、五大 AI 产品化场景。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

from backend.app.api.auth_guard import require_roles, resolve_request_user
from backend.app.api.deps import UploadTooLargeError, err, ok, read_upload_bytes_limited, validate_upload_bytes
from backend.app.db import security
from backend.app.db.connection import db_session
from backend.app.services import (
    autonomy_and_docs,
    connectors,
    data_hub,
    demand_orchestrator,
    enterprise_kb_bridge,
    executive_sandbox,
    job_runner,
    kb_engine,
    onboarding_wizard,
    order_feasibility,
    retrieval,
    root_cause,
    snapshots,
    sop,
    sop_briefing,
    tracing,
)

router = APIRouter()


class SnapshotRollbackReq(BaseModel):
    actor: str = "计划主管"


class RoleSwitchReq(BaseModel):
    username: str


class LoginReq(BaseModel):
    username: str
    password: str


class ConnectorUpsertReq(BaseModel):
    connector_id: str | None = None
    name: str
    system_type: str = "ERP Webhook"
    direction: str = "push"
    endpoint_url: str
    auth_header: str = ""
    target_table: str = "active_aps_schedule"
    schedule_cron: str = "manual"
    is_enabled: bool = True
    actor: str = "数据管理员"


class ConnectorSyncReq(BaseModel):
    dry_run: bool = True
    actor: str = "数据管理员"


class OrderFeasibilityTextReq(BaseModel):
    raw_text: str = ""
    sku_id: str | None = None
    qty: float | None = None
    due_date: str | None = None


class SandboxSimulateReq(BaseModel):
    demand_growth_pct: float = 0.0
    target_category: str = "all"
    extra_shift_lines: list[str] = []
    drop_tail_skus: int = 0
    outsource_ratio_pct: float = 0.0
    factory: str = "all"
    focus_month: str = "2027-01"


class OnboardingApplyReq(BaseModel):
    enterprise_name: str = ""
    industry: str = "食品快消（保质期+大促+CIP）"
    box_ratio: int = 12
    cip_minutes: int = 45
    daily_ot_cap_h: float = 2.0
    return_mode: str = "flag_isolate"
    autonomy_mode: str = "exception_auto"
    run_initial_plan: bool = False
    actor: str = "AI实施顾问"


@router.get("/ops/snapshots")
def list_snapshots_api(
    domain: str = Query(default="all"),
    limit: int = Query(default=20, ge=1, le=60),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok({"items": snapshots.list_snapshots(conn, domain=domain, limit=limit)})


@router.post("/ops/snapshots/{snapshot_id}/rollback")
def rollback_snapshot_api(
    snapshot_id: str,
    body: SnapshotRollbackReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "数据管理员", "需求计划员", "排程主管")),
) -> Any:
    try:
        with db_session() as conn:
            return ok(snapshots.rollback_snapshot(conn, snapshot_id=snapshot_id, actor=body.actor))
    except ValueError as exc:
        return err("ROLLBACK_ERROR", str(exc), 422)


@router.get("/sop/procurement")
def sop_procurement_api(
    version: str | None = Query(default=None),
    factory: str = Query(default="all"),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(sop.generate_procurement_requisitions(conn, version=version, factory=factory))


@router.get("/auth/users")
def auth_list_users_api() -> dict[str, Any]:
    with db_session() as conn:
        return ok({"users": security.list_local_users(conn)})


@router.get("/auth/me")
def auth_me_api(user: dict[str, Any] = Depends(resolve_request_user)) -> dict[str, Any]:
    return ok(user)


@router.post("/auth/login")
def auth_login_api(body: LoginReq) -> Any:
    try:
        with db_session() as conn:
            return ok(security.login_local_user(conn, username=body.username, password=body.password))
    except ValueError as exc:
        return err("AUTH_LOGIN_ERROR", str(exc), 401)


@router.post("/auth/switch")
def auth_switch_user_api(body: RoleSwitchReq) -> Any:
    try:
        with db_session() as conn:
            return ok(security.switch_local_user(conn, username=body.username))
    except ValueError as exc:
        return err("AUTH_SWITCH_ERROR", str(exc), 404)


# --- B3: 外部 ERP / MES 双向连接器 ---

@router.get("/connectors")
def list_connectors_api() -> dict[str, Any]:
    with db_session() as conn:
        return ok(connectors.list_connectors(conn))


@router.post("/connectors")
def upsert_connector_api(
    body: ConnectorUpsertReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "数据管理员")),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                connectors.upsert_connector(
                    conn,
                    connector_id=body.connector_id,
                    name=body.name,
                    system_type=body.system_type,
                    direction=body.direction,
                    endpoint_url=body.endpoint_url,
                    auth_header=body.auth_header,
                    target_table=body.target_table,
                    schedule_cron=body.schedule_cron,
                    is_enabled=body.is_enabled,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("CONNECTOR_ERROR", str(exc), 422)


@router.post("/connectors/{connector_id}/sync")
def sync_connector_api(
    connector_id: str,
    body: ConnectorSyncReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "数据管理员", "排程主管")),
) -> Any:
    try:
        with db_session() as conn:
            return ok(connectors.sync_connector(conn, connector_id=connector_id, dry_run=body.dry_run, actor=body.actor))
    except ValueError as exc:
        return err("CONNECTOR_SYNC_ERROR", str(exc), 422)


# --- C1: 截图 / PDF / 文本急单 10 秒可行性秒答 ---

@router.post("/aps/urgent/feasibility-check")
def urgent_feasibility_text_api(body: OrderFeasibilityTextReq) -> Any:
    try:
        with db_session() as conn:
            return ok(
                order_feasibility.evaluate_order_feasibility(
                    conn,
                    raw_text=body.raw_text,
                    sku_id_override=body.sku_id,
                    qty_override=body.qty,
                    due_date_override=body.due_date,
                )
            )
    except ValueError as exc:
        return err("FEASIBILITY_ERROR", str(exc), 422)


@router.post("/aps/urgent/feasibility-file")
async def urgent_feasibility_file_api(
    file: UploadFile = File(...),
    hint_text: str = Form(default=""),
) -> Any:
    try:
        content = await read_upload_bytes_limited(file)
        with db_session() as conn:
            return ok(
                order_feasibility.evaluate_order_feasibility(
                    conn,
                    raw_text=hint_text,
                    filename=file.filename or "order.pdf",
                    content_bytes=content,
                )
            )
    except UploadTooLargeError as exc:
        return err("UPLOAD_TOO_LARGE", str(exc), 413)
    except ValueError as exc:
        return err("FEASIBILITY_FILE_ERROR", str(exc), 422)


# --- C2: 每周 S&OP 会前决策简报 + Word (.docx) 导出 ---

@router.get("/sop/briefing")
def sop_briefing_api(
    factory: str = Query(default="all"),
    focus_month: str | None = Query(default=None),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(sop_briefing.generate_sop_briefing(conn, factory=factory, focus_month=focus_month))


@router.get("/sop/briefing/export")
def sop_briefing_export_api(
    factory: str = Query(default="all"),
    focus_month: str | None = Query(default=None),
) -> Response:
    with db_session() as conn:
        brief = sop_briefing.generate_sop_briefing(conn, factory=factory, focus_month=focus_month)
        docx_bytes = sop_briefing.build_briefing_docx_bytes(brief)
    resolved_m = str(brief.get("focus_month") or focus_month or "current")
    return Response(
        content=docx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="SOP_Briefing_{resolved_m}.docx"'},
    )


# --- C3: 计划失真体检官 ---

@router.get("/ops/root-cause-audit")
def root_cause_audit_api(factory: str = Query(default="all")) -> dict[str, Any]:
    with db_session() as conn:
        return ok(root_cause.audit_plan_distortion(conn, factory=factory))


# --- C4: 老板纯沙箱经营沙盘推演 ---

@router.post("/cockpit/sandbox/simulate")
def executive_sandbox_api(body: SandboxSimulateReq) -> dict[str, Any]:
    with db_session() as conn:
        return ok(
            executive_sandbox.run_executive_sandbox(
                conn,
                demand_growth_pct=body.demand_growth_pct,
                target_category=body.target_category,
                extra_shift_lines=body.extra_shift_lines,
                drop_tail_skus=body.drop_tail_skus,
                outsource_ratio_pct=body.outsource_ratio_pct,
                factory=body.factory,
                focus_month=body.focus_month,
            )
        )


# --- C5: 3 天上线对话式 AI 实施顾问向导 ---

@router.get("/onboarding/state")
def onboarding_state_api() -> dict[str, Any]:
    with db_session() as conn:
        return ok(onboarding_wizard.get_onboarding_wizard_state(conn))


@router.get("/connectors/outbox")
def list_connectors_outbox_api(limit: int = Query(default=30, ge=1, le=200)) -> dict[str, Any]:
    with db_session() as conn:
        return ok({"items": connectors.list_outbox(conn, limit=limit)})


@router.get("/jobs")
def list_async_jobs_api(limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
    with db_session() as conn:
        return ok({"items": job_runner.list_jobs(conn, limit=limit)})


@router.get("/jobs/{job_id}")
def get_async_job_api(job_id: str) -> Any:
    with db_session() as conn:
        job = job_runner.get_job(conn, job_id)
        if job is None:
            return err("JOB_NOT_FOUND", f"未找到异步任务：{job_id}", 404)
        return ok(job)


@router.post("/jobs/auto-plan")
def submit_async_auto_plan_api(
    factory: str = Query(default="all"),
    user: dict[str, Any] = Depends(require_roles("管理层", "计划主管")),
) -> dict[str, Any]:
    """异步提交全链路智能计划（防中大厂 500~2,000 SKU 同步阻塞 HTTP）。"""
    actor = str(user.get("display_name") or "计划主管")

    def _work(report):
        report(25, "正在执行 12 步数据体检与清洗…")
        with db_session() as conn:
            res = autonomy_and_docs.run_full_chain_auto_plan(
                conn,
                factory=factory,
                trigger_source="异步任务引擎",
                actor=actor,
            )
        report(92, "全链路计算完毕，正在落库与刷新缓存…")
        return res

    job = job_runner.submit_job(
        job_type="full_chain_auto_plan",
        title=f"全链路智能计划（工厂={factory}）",
        actor=actor,
        payload={"factory": factory},
        worker_fn=_work,
    )
    return ok(job)


@router.post("/jobs/demand-recompute")
def submit_async_demand_api(
    factory: str = Query(default="all"),
    playbook_id: str | None = Query(default=None),
    user: dict[str, Any] = Depends(require_roles("管理层", "计划主管", "需求计划员")),
) -> dict[str, Any]:
    """异步提交高精度多模型需求预测重算。"""
    actor = str(user.get("display_name") or "需求计划员")

    def _work(report):
        report(30, "正在执行滚动回测、多模型竞赛与层级调和…")
        with db_session() as conn:
            res = demand_orchestrator.run_ai_demand_orchestration(
                conn,
                playbook_id=playbook_id,
                factory=factory,
                actor=actor,
            )
        report(95, "预测草案生成完毕，正在保存影子对比…")
        return {"draft_id": res.get("draft_id"), "shadow_diff": res.get("shadow_diff")}

    job = job_runner.submit_job(
        job_type="demand_orchestration",
        title=f"高精度需求预测重算（工厂={factory}）",
        actor=actor,
        payload={"factory": factory, "playbook_id": playbook_id},
        worker_fn=_work,
    )
    return ok(job)


class MdmUpsertReq(BaseModel):
    entity_type: str = "sku"
    internal_id: str
    external_system: str
    external_code: str
    external_name: str = ""


@router.get("/kb/conflicts")
def kb_conflicts_api() -> dict[str, Any]:
    with db_session() as conn:
        items = kb_engine.detect_rule_conflicts(conn)
        return ok({"conflict_count": len(items), "conflicts": items})


@router.get("/data-hub/overview")
def data_hub_overview_api() -> dict[str, Any]:
    with db_session() as conn:
        return ok(data_hub.get_data_hub_overview(conn))


@router.post("/data-hub/mdm")
def data_hub_upsert_mdm_api(
    body: MdmUpsertReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "数据管理员", "计划主管")),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(
            data_hub.upsert_mdm_mapping(
                conn,
                entity_type=body.entity_type,
                internal_id=body.internal_id,
                external_system=body.external_system,
                external_code=body.external_code,
                external_name=body.external_name,
            )
        )


@router.get("/search/hybrid")
def hybrid_search_api(
    q: str = Query(..., min_length=1),
    domains: str = Query(default=""),
    top_k: int = Query(default=8, ge=1, le=20),
) -> dict[str, Any]:
    dom_list = [d.strip() for d in domains.split(",") if d.strip()] or None
    with db_session() as conn:
        return ok(retrieval.hybrid_search(conn, q, domains=dom_list, top_k=top_k))


@router.get("/traces")
def list_traces_api(limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
    with db_session() as conn:
        return ok({"items": tracing.list_recent_traces(conn, limit=limit)})


@router.get("/traces/{trace_id}")
def get_trace_waterfall_api(trace_id: str) -> Any:
    with db_session() as conn:
        wf = tracing.get_trace_waterfall(conn, trace_id)
        if wf is None:
            return err("TRACE_NOT_FOUND", f"未找到链路 Trace：{trace_id}", 404)
        return ok(wf)


class ExternalKBUpdateReq(BaseModel):
    name: str | None = None
    protocol: str | None = None
    endpoint_url: str | None = None
    auth_header: str | None = None
    mcp_search_tool: str | None = None
    mcp_changes_tool: str | None = None
    allowed_domains: list[str] | None = None
    min_authority: str | None = None
    fallback_rrf_threshold: float | None = None
    auto_distill_enabled: bool | None = None
    is_enabled: bool | None = None
    actor: str = "数据管理员"


class ExternalKBTestSearchReq(BaseModel):
    query: str
    top_k: int = 4


@router.get("/external-kb/sources")
def list_external_kb_sources_api() -> dict[str, Any]:
    with db_session() as conn:
        return ok(enterprise_kb_bridge.list_external_kb_sources(conn))


@router.put("/external-kb/sources/{source_id}")
def update_external_kb_source_api(
    source_id: str,
    body: ExternalKBUpdateReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "数据管理员", "计划主管")),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                enterprise_kb_bridge.update_external_kb_source(
                    conn,
                    source_id=source_id,
                    name=body.name,
                    protocol=body.protocol,
                    endpoint_url=body.endpoint_url,
                    auth_header=body.auth_header,
                    mcp_search_tool=body.mcp_search_tool,
                    mcp_changes_tool=body.mcp_changes_tool,
                    allowed_domains=body.allowed_domains,
                    min_authority=body.min_authority,
                    fallback_rrf_threshold=body.fallback_rrf_threshold,
                    auto_distill_enabled=body.auto_distill_enabled,
                    is_enabled=body.is_enabled,
                    actor=body.actor,
                )
            )
    except ValueError as exc:
        return err("EXTERNAL_KB_UPDATE_ERROR", str(exc), 422)


@router.post("/external-kb/sources/{source_id}/sync-distill")
def sync_distill_external_kb_api(
    source_id: str,
    user: dict[str, Any] = Depends(require_roles("管理层", "数据管理员", "计划主管")),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                enterprise_kb_bridge.sync_and_distill_external_kb(
                    conn,
                    source_id=source_id,
                    actor=str(user.get("display_name") or "AI自动蒸馏引擎"),
                )
            )
    except Exception as exc:
        return err("EXTERNAL_KB_SYNC_ERROR", str(exc), 422)


@router.post("/external-kb/sources/{source_id}/test-search")
def test_search_external_kb_api(
    source_id: str,
    body: ExternalKBTestSearchReq,
    user: dict[str, Any] = Depends(resolve_request_user),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(
            enterprise_kb_bridge.federated_search_external_kb(
                conn,
                query=body.query,
                top_k=body.top_k,
                user_role=str(user.get("role") or "计划员"),
                source_id=source_id,
            )
        )


@router.post("/onboarding/apply-answers")
def onboarding_apply_api(
    body: OnboardingApplyReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "数据管理员")),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(
            onboarding_wizard.apply_onboarding_answers(
                conn,
                enterprise_name=body.enterprise_name,
                industry=body.industry,
                box_ratio=body.box_ratio,
                cip_minutes=body.cip_minutes,
                daily_ot_cap_h=body.daily_ot_cap_h,
                return_mode=body.return_mode,
                autonomy_mode=body.autonomy_mode,
                run_initial_plan=body.run_initial_plan,
                actor=body.actor,
            )
        )

