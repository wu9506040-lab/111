"""连接器、异步任务、数据中台、混合检索、链路追踪与外部知识库子路由。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from backend.app.api.auth_guard import (
    trusted_actor_name,
    ROLE_ALL_OPERATORS,
    require_authenticated,
    require_roles,
)
from backend.app.api.deps import err, ok
from backend.app.db.connection import db_session
from backend.app.services import (
    autonomy_and_docs,
    connectors,
    data_hub,
    demand_orchestrator,
    enterprise_kb_bridge,
    job_runner,
    kb_engine,
    retrieval,
    tracing,
)

router = APIRouter()


class ConnectorPullReq(BaseModel):
    dry_run: bool = True
    mock_payload: dict[str, Any] | None = None
    actor: str = "数据管理员"


class ConnectorUpsertReq(BaseModel):
    connector_id: str | None = None
    name: str
    system_type: str = "ERP Webhook"
    direction: str = "push"
    endpoint_url: str
    auth_header: str = ""
    auth_token: str = ""
    token: str = ""
    auth_header_enc: str = ""
    target_table: str = "active_aps_schedule"
    schedule_cron: str = "manual"
    is_enabled: bool = True
    actor: str = "数据管理员"


class ConnectorSyncReq(BaseModel):
    dry_run: bool = True
    actor: str = "数据管理员"


class MdmUpsertReq(BaseModel):
    entity_type: str = "sku"
    internal_id: str
    external_system: str
    external_code: str
    external_name: str = ""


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


# --- 外部 ERP / MES 双向连接器 ---

@router.get("/connectors")
def list_connectors_api(
    _user: dict[str, Any] = Depends(require_authenticated),
) -> dict[str, Any]:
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
                    auth_header=body.auth_header or body.auth_token or body.token or body.auth_header_enc,
                    target_table=body.target_table,
                    schedule_cron=body.schedule_cron,
                    is_enabled=body.is_enabled,
                    actor=trusted_actor_name(_user),
                )
            )
    except ValueError as exc:
        return err("CONNECTOR_ERROR", str(exc), 422)


@router.post("/connectors/{connector_id}/pull")
def connector_pull_api(
    connector_id: str,
    body: ConnectorPullReq,
    user: dict[str, Any] = Depends(require_roles("管理层", "数据管理员")),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                connectors.pull_from_connector(
                    conn,
                    connector_id,
                    dry_run=body.dry_run,
                    mock_payload=body.mock_payload,
                    actor=str(user.get("display_name") or trusted_actor_name(user)),
                )
            )
    except ValueError as exc:
        return err("CONNECTOR_PULL_ERROR", str(exc), 422)


@router.post("/connectors/{connector_id}/sync")
def sync_connector_api(
    connector_id: str,
    body: ConnectorSyncReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "数据管理员", "排程主管")),
) -> Any:
    try:
        with db_session() as conn:
            return ok(connectors.sync_connector(conn, connector_id=connector_id, dry_run=body.dry_run, actor=trusted_actor_name(_user)))
    except ValueError as exc:
        return err("CONNECTOR_SYNC_ERROR", str(exc), 422)


@router.get("/connectors/outbox")
def list_connectors_outbox_api(
    limit: int = Query(default=30, ge=1, le=200),
    _user: dict[str, Any] = Depends(require_authenticated),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok({"items": connectors.list_outbox(conn, limit=limit)})


# --- 异步任务引擎 ---

@router.get("/jobs")
def list_async_jobs_api(
    limit: int = Query(default=20, ge=1, le=100),
    _user: dict[str, Any] = Depends(require_authenticated),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok({"items": job_runner.list_jobs(conn, limit=limit)})


@router.get("/jobs/{job_id}")
def get_async_job_api(
    job_id: str,
    _user: dict[str, Any] = Depends(require_authenticated),
) -> Any:
    with db_session() as conn:
        job = job_runner.get_job(conn, job_id)
        if job is None:
            return err("JOB_NOT_FOUND", f"未找到异步任务：{job_id}", 404)
        return ok(job)


@router.post("/jobs/auto-plan")
def submit_async_auto_plan_api(
    factory: str = Query(default="all"),
    user: dict[str, Any] = Depends(require_roles("管理层", "需求计划员")),
) -> dict[str, Any]:
    """异步提交全链路智能计划（防中大厂 500~2,000 SKU 同步阻塞 HTTP）。"""
    actor = str(user.get("display_name") or "需求计划员")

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
    user: dict[str, Any] = Depends(require_roles("管理层", "需求计划员", "需求计划员")),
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


# --- 知识冲突、数据中台 MDM、混合检索、链路追踪与外部知识库 ---

@router.get("/kb/conflicts")
def kb_conflicts_api(
    _user: dict[str, Any] = Depends(require_authenticated),
) -> dict[str, Any]:
    with db_session() as conn:
        items = kb_engine.detect_rule_conflicts(conn)
        return ok({"conflict_count": len(items), "conflicts": items})


@router.get("/data-hub/overview")
def data_hub_overview_api(
    _user: dict[str, Any] = Depends(require_authenticated),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(data_hub.get_data_hub_overview(conn))


@router.post("/data-hub/mdm")
def data_hub_upsert_mdm_api(
    body: MdmUpsertReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "数据管理员", "需求计划员")),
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
    _user: dict[str, Any] = Depends(require_authenticated),
) -> dict[str, Any]:
    dom_list = [d.strip() for d in domains.split(",") if d.strip()] or None
    with db_session() as conn:
        return ok(retrieval.hybrid_search(conn, q, domains=dom_list, top_k=top_k))


@router.get("/traces")
def list_traces_api(
    limit: int = Query(default=20, ge=1, le=100),
    _user: dict[str, Any] = Depends(require_authenticated),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok({"items": tracing.list_recent_traces(conn, limit=limit)})


@router.get("/traces/evidence")
def list_evidence_traces_api(
    status: str | None = Query(default=None),
    module: str | None = Query(default=None),
    since: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    _user: dict[str, Any] = Depends(require_authenticated),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(tracing.list_evidence_traces(conn, status=status, module=module, since=since, limit=limit))


@router.get("/traces/{trace_id}/evidence")
def get_trace_evidence_api(
    trace_id: str,
    _user: dict[str, Any] = Depends(require_authenticated),
) -> Any:
    with db_session() as conn:
        ev = tracing.get_trace_evidence(conn, trace_id)
        if ev is None:
            return err("TRACE_NOT_FOUND", f"未找到链路 Trace：{trace_id}", 404)
        return ok(ev)


@router.get("/traces/{trace_id}")
def get_trace_waterfall_api(
    trace_id: str,
    _user: dict[str, Any] = Depends(require_authenticated),
) -> Any:
    with db_session() as conn:
        wf = tracing.get_trace_waterfall(conn, trace_id)
        if wf is None:
            return err("TRACE_NOT_FOUND", f"未找到链路 Trace：{trace_id}", 404)
        return ok(wf)


@router.get("/external-kb/sources")
def list_external_kb_sources_api(
    _user: dict[str, Any] = Depends(require_authenticated),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(enterprise_kb_bridge.list_external_kb_sources(conn))


@router.put("/external-kb/sources/{source_id}")
def update_external_kb_source_api(
    source_id: str,
    body: ExternalKBUpdateReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "数据管理员", "需求计划员")),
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
                    actor=trusted_actor_name(_user),
                )
            )
    except ValueError as exc:
        return err("EXTERNAL_KB_UPDATE_ERROR", str(exc), 422)


@router.post("/external-kb/sources/{source_id}/sync-distill")
def sync_distill_external_kb_api(
    source_id: str,
    user: dict[str, Any] = Depends(require_roles("管理层", "数据管理员", "需求计划员")),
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
    user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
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
