"""API 路由公共辅助函数与共享请求模型。"""

from __future__ import annotations

import inspect
from typing import Any

from pydantic import BaseModel, Field

from backend.app.api.deps import err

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

class ApsDraftReviewReq(BaseModel):
    decision: str
    feedback_text: str = ""
    save_as_kb_rule: bool = True
    reorchestrate: bool = False
    actor: str = "排程主管"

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

class EventCancelReq(BaseModel):
    actor: str = "需求计划员"
    reason: str = ""

class ConfigDecisionReq(BaseModel):
    actor: str = "企业管理员"
    reason: str = ""
