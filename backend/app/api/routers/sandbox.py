"""推演沙盘、事件篮子与多场景对比路由。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from pydantic import BaseModel, Field

from backend.app.api.auth_guard import (
    trusted_actor_name,
    ROLE_ALL_OPERATORS,
    require_authenticated_in_production,
    require_roles,
)
from backend.app.api.deps import err, ok
from backend.app.db.connection import db_read_session, db_session

router = APIRouter()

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


class MttrScenariosReq(BaseModel):
    line_code: str
    start_date: str
    factory: str = "all"
    actor: str = "计划员"


class SaveSandboxScenarioReq(BaseModel):
    name: str = ""
    note: str = ""
    notes: str = ""
    tier: str = "saved"
    actor: str = ""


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
        return ok(sandbox_engine.start_sandbox(conn, factory=body.factory, actor=trusted_actor_name(_user)))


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
                actor=trusted_actor_name(_user),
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
                    actor=trusted_actor_name(_user),
                )
            )
    except ValueError as exc:
        return err("BASKET_ADD_ERROR", str(exc), 422)




@router.post("/sandbox/{session_id}/basket/upload")
async def sandbox_basket_upload_item(
    session_id: str,
    file: UploadFile = File(...),
    hint_text: str = Form(default=""),
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> Any:
    """多模态文件/截图上传入事件篮子（#125）：复用统一 multimodal_parser 解析后直通 add_basket_item。"""
    from backend.app.services import multimodal_parser, sandbox_engine

    filename = str(file.filename or "upload.txt")
    content = await file.read()
    if not content:
        return err("BASKET_UPLOAD_EMPTY", "上传文件为空", 422)
    if len(content) > 10 * 1024 * 1024:
        return err("BASKET_UPLOAD_TOO_LARGE", "单个文件不能超过 10MB", 422)
    try:
        with db_session() as conn:
            extracted = multimodal_parser.extract_text_from_file(
                filename,
                content,
                conn=conn,
                hint_text=str(hint_text or ""),
            )
            extracted_text = str(extracted.get("text") or "").strip()
            combined = f"{hint_text.strip()} {extracted_text}".strip() if hint_text.strip() and hint_text.strip() not in extracted_text else extracted_text
            if not combined:
                return err("BASKET_UPLOAD_UNREADABLE", f"未能从《{filename}》中提取有效事件文本", 422)
            raw_input = combined[:1200]
            return ok(
                sandbox_engine.add_basket_item(
                    conn,
                    session_id=session_id,
                    raw_input=raw_input,
                    source_type="file",
                    source_ref={
                        "filename": filename,
                        "extract_mode": extracted.get("mode", ""),
                        "pages": extracted.get("pages", 1),
                    },
                    actor=trusted_actor_name(_user),
                )
            )
    except ValueError as exc:
        return err("BASKET_UPLOAD_ERROR", str(exc), 422)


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
                    actor=trusted_actor_name(_user),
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
                    actor=trusted_actor_name(_user),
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
            return ok(sandbox_engine.evaluate_basket_session(conn, session_id=session_id, actor=trusted_actor_name(_user)))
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
                    actor=trusted_actor_name(_user),
                )
            )
    except ValueError as exc:
        return err("SANDBOX_CANDIDATE_ERROR", str(exc), 422)


@router.post("/sandbox/{session_id}/scenarios")
def api_save_sandbox_scenario(
    session_id: str,
    body: SaveSandboxScenarioReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> dict[str, Any]:
    from backend.app.services import sandbox_engine

    with db_session() as conn:
        actor = str(trusted_actor_name(_user))
        data = sandbox_engine.save_named_scenario(
            conn,
            session_id=session_id,
            name=str(body.name or ""),
            note=str(body.note or body.notes or ""),
            actor=actor,
        )
    return ok(data)


@router.get("/sandbox/scenarios")
def api_list_sandbox_scenarios(factory: str = "all", limit: int = Query(default=30, ge=1, le=100)) -> dict[str, Any]:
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
                    actor=trusted_actor_name(_user),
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
                    actor=trusted_actor_name(_user),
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


@router.get("/simulation/rolling-pk")
def simulation_rolling_pk(
    factory: str = "all",
    weeks: int = 8,
    seed: int = 42,
    demand_noise_pct: float = 15.0,
    scrap_rate_pct: float = 2.0,
    breakdown_prob: float = 0.12,
    late_material_prob: float = 0.10,
    urgent_order_prob: float = 0.25,
    _user: dict[str, Any] = Depends(require_authenticated_in_production),
) -> dict[str, Any]:
    """8 周滚动时域虚拟工厂与影子模式 PK 仿真（只读内存运行，兼容 PRAGMA query_only=ON）。"""
    from backend.app.services import rolling_simulator

    with db_read_session() as conn:
        return ok(
            rolling_simulator.run_rolling_horizon_pk(
                conn,
                factory=factory,
                weeks=weeks,
                seed=seed,
                demand_noise_pct=demand_noise_pct,
                scrap_rate_pct=scrap_rate_pct,
                breakdown_prob=breakdown_prob,
                late_material_prob=late_material_prob,
                urgent_order_prob=urgent_order_prob,
            )
        )
