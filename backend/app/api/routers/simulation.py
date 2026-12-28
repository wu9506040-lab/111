"""经营推演、高管沙箱、主线多方案决策与白盒归因追溯子路由。"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from pydantic import BaseModel

from backend.app.api.auth_guard import (
    trusted_actor_name,
    ROLE_ALL_OPERATORS,
    ROLE_SOP_WRITE,
    require_roles,
)
from backend.app.api.deps import UploadTooLargeError, err, ok, read_upload_bytes_limited, validate_upload_bytes
from backend.app.config import get_settings
from backend.app.db.connection import db_session
from backend.app.services import (
    decision_options,
    executive_sandbox,
    explainability,
    simulator,
)

router = APIRouter()
_LOG = logging.getLogger(__name__)


class SandboxSimulateReq(BaseModel):
    demand_growth_pct: float = 0.0
    target_category: str = "all"
    extra_shift_lines: list[str] = []
    drop_tail_skus: int = 0
    outsource_ratio_pct: float = 0.0
    factory: str = "all"
    focus_month: str | None = None
    horizon_days: int | None = None
    actor: str = "管理层"


class DecisionOptionApplyReq(BaseModel):
    option_id: str
    factory: str = "all"
    actor: str = "管理层"


class SimRecomputeReq(BaseModel):
    params: dict[str, Any]
    strategies: dict[str, Any] | None = None
    aps_overrides: list[dict[str, Any]] | None = None
    factory: str = "all"
    actor: str = "计划员"
    parsed_by: str = "manual-recompute"


class SimPublishReq(BaseModel):
    publish_demand: bool = False
    demand_version_name: str = ""
    publish_aps: bool = False
    aps_version_name: str = ""
    note: str = ""
    demand_draft: dict[str, Any] | None = None
    aps_draft: dict[str, Any] | None = None
    maint_blocks: list[dict[str, Any]] | None = None
    selected_change_ids: list[str] | None = None
    strategies: dict[str, Any] | None = None
    actor: str = "计划员"


# --- 高管沙箱推演 ---

@router.get("/cockpit/sandbox/meta")
def executive_sandbox_meta_api(factory: str = Query(default="all")) -> dict[str, Any]:
    with db_session() as conn:
        return ok(executive_sandbox.get_sandbox_meta(conn, factory=factory))


@router.post("/cockpit/sandbox/simulate")
def executive_sandbox_api(
    body: SandboxSimulateReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> dict[str, Any]:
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
                horizon_days=body.horizon_days,
            )
        )


@router.post("/cockpit/sandbox/apply")
def executive_sandbox_apply_api(
    body: SandboxSimulateReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "排程主管", "需求计划员")),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(
            executive_sandbox.apply_sandbox_to_mainline(
                conn,
                demand_growth_pct=body.demand_growth_pct,
                target_category=body.target_category,
                extra_shift_lines=body.extra_shift_lines,
                drop_tail_skus=body.drop_tail_skus,
                outsource_ratio_pct=body.outsource_ratio_pct,
                factory=body.factory,
                focus_month=body.focus_month,
                horizon_days=body.horizon_days,
                actor=trusted_actor_name(_user),
            )
        )


# --- 主线多方案决策引擎 ---

@router.get("/cockpit/decision-options")
def decision_options_api(
    factory: str = Query(default="all"),
    version: str | None = Query(default=None),
    focus_month: str | None = Query(default=None),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(
            decision_options.get_mainline_decision_options(
                conn,
                factory=factory,
                version=version,
                focus_month=focus_month,
            )
        )


@router.post("/cockpit/decision-options/apply")
def apply_decision_option_api(
    body: DecisionOptionApplyReq,
    _user: dict[str, Any] = Depends(require_roles("管理层", "排程主管")),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                decision_options.apply_decision_option(
                    conn,
                    option_id=body.option_id,
                    factory=body.factory,
                    actor=trusted_actor_name(_user),
                )
            )
    except ValueError as exc:
        return err("DECISION_OPTION_ERROR", str(exc), 422)


# --- 统一白盒归因追溯 ---

@router.get("/explain/forecast")
def explain_forecast_api(
    sku_id: str | None = Query(default=None),
    category: str | None = Query(default=None),
    week_start: str | None = Query(default=None),
    version: str | None = Query(default=None),
    factory: str = Query(default="all"),
) -> dict[str, Any]:
    with db_session() as conn:
        return ok(
            explainability.explain_forecast(
                conn,
                sku_id=sku_id,
                category=category,
                week_start=week_start,
                version=version,
                factory=factory,
            )
        )


@router.get("/explain/schedule")
def explain_schedule_api(
    mo_id: str | None = Query(default=None),
    line_code: str | None = Query(default=None),
    factory: str = Query(default="all"),
) -> Any:
    try:
        with db_session() as conn:
            return ok(
                explainability.explain_schedule(
                    conn,
                    mo_id=mo_id,
                    line_code=line_code,
                    factory=factory,
                )
            )
    except ValueError as exc:
        return err("EXPLAIN_SCHEDULE_ERROR", str(exc), 404)


# --- 全局模拟经营：事件分流推演与版本发布 ---

@router.post("/sim/parse-and-run")
async def sim_parse_and_run_api(
    text: str = Form(default=""),
    factory: str = Form(default="all"),
    actor: str = Form(default="计划员"),
    files: list[UploadFile] | None = File(default=None),
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> dict[str, Any]:
    """接收一句话（可带附件），分流为工厂侧/插单/市场侧/混合四类事件并做只读推演。"""
    merged_text = text or ""
    file_names: list[str] = []
    file_notes: list[str] = []
    settings = get_settings()
    pending: list[tuple[str, bytes]] = []
    if files:
        for f in files:
            if not f or not f.filename:
                continue
            file_names.append(f.filename)
            try:
                blob = await read_upload_bytes_limited(f, max_mb=settings.max_upload_mb)
                validate_upload_bytes(f.filename, blob, max_mb=settings.max_upload_mb)
            except UploadTooLargeError as exc:
                return err("UPLOAD_TOO_LARGE", str(exc), 413)
            except ValueError as exc:
                return err("UPLOAD_INVALID", str(exc), 400)
            pending.append((f.filename, blob))

    with db_session() as conn:
        for name, blob in pending:
            lower = name.lower()
            if lower.endswith((".csv", ".txt", ".md")):
                try:
                    merged_text += "\n" + blob.decode("utf-8", errors="ignore")[:3000]
                except Exception as exc:
                    _LOG.warning("simulation upload decode failed for %s: %s", name, exc)
                continue
            if lower.endswith((".xlsx", ".xlsm", ".xls")):
                try:
                    import io as _io

                    import openpyxl

                    wb = openpyxl.load_workbook(_io.BytesIO(blob), data_only=True, read_only=True)
                    sheet_lines: list[str] = []
                    for sname in wb.sheetnames[:3]:
                        ws = wb[sname]
                        for i, row in enumerate(ws.iter_rows(values_only=True)):
                            if i >= 30:
                                break
                            vals = [str(c).strip() for c in row if c is not None and str(c).strip()]
                            if vals:
                                sheet_lines.append(" | ".join(vals))
                    try:
                        wb.close()
                    except Exception as exc:
                        _LOG.warning("simulation upload workbook close failed for %s: %s", name, exc)
                    if sheet_lines:
                        merged_text += f"\n[表格《{name}》节选]\n" + "\n".join(sheet_lines)
                    else:
                        file_notes.append(f"{name}：表格为空")
                except Exception as exc:
                    file_notes.append(f"{name}：表格未解析（{exc}）")
                continue
            if lower.endswith((".pdf", ".png", ".jpg", ".jpeg", ".webp")):
                try:
                    from backend.app.services import multimodal_parser

                    parsed = multimodal_parser.extract_text_from_file(name, blob, conn=conn, hint_text=text or "")
                    extracted = str(parsed.get("text") or "").strip()
                    if extracted:
                        merged_text += f"\n[附件《{name}》解析结果·{parsed.get('mode')}]\n{extracted[:3000]}"
                except Exception as exc:
                    file_notes.append(f"{name}：暂未解析（{exc}）")
                continue
            file_notes.append(f"{name}：暂不支持此格式，仅登记文件名")

        if file_names:
            merged_text += f"\n[附件：{', '.join(file_names)}]"
        if file_notes:
            merged_text += "\n[解析提示：" + "；".join(file_notes) + "]"

        return ok(simulator.parse_and_run(conn, text=merged_text, factory=factory, actor=actor))


@router.post("/sim/recompute")
def sim_recompute_api(
    body: SimRecomputeReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_ALL_OPERATORS)),
) -> dict[str, Any]:
    """人工微调推演参数或勾选 3 大策略组合拳后，即时重算 4 步白盒流水与四页业财对比。"""
    with db_session() as conn:
        return ok(
            simulator.recompute(
                conn,
                params=body.params,
                strategies=body.strategies,
                aps_overrides=body.aps_overrides,
                factory=body.factory,
                actor=trusted_actor_name(_user),
                parsed_by=body.parsed_by,
            )
        )


@router.post("/sim/publish")
def sim_publish_api(
    body: SimPublishReq,
    _user: dict[str, Any] = Depends(require_roles(*ROLE_SOP_WRITE)),
) -> dict[str, Any]:
    """按人工审查后的改动清单发布生效，并写入版本快照与审计日志。"""
    with db_session() as conn:
        return ok(
            simulator.publish(
                conn,
                publish_demand=body.publish_demand,
                demand_version_name=body.demand_version_name,
                publish_aps=body.publish_aps,
                aps_version_name=body.aps_version_name,
                note=body.note,
                demand_draft=body.demand_draft,
                aps_draft=body.aps_draft,
                maint_blocks=body.maint_blocks,
                selected_change_ids=body.selected_change_ids,
                strategies=body.strategies,
                actor=trusted_actor_name(_user),
            )
        )
