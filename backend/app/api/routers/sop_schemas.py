"""S&OP 路由 Pydantic 请求模型定义。"""

from __future__ import annotations

from pydantic import BaseModel, Field


class ScenarioSelectReq(BaseModel):
    scenario_name: str
    actor: str = "计划员"


class AdviceAdoptReq(BaseModel):
    actor: str = "计划员"


class MpsCommitReq(BaseModel):
    selected_skus: list[str] | None = None
    version: str | None = None
    factory: str = "all"
    horizon_weeks: int = Field(default=1, ge=1, le=4)
    actor: str = "计划员"


class AlternateToggleReq(BaseModel):
    enabled: bool
    actor: str = "计划员"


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
    via_branch: bool = False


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
    via_branch: bool = False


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


class SkuInventoryParamsReq(BaseModel):
    reorder_mode: str | None = None
    moq_qty: float | None = None
    max_stock_days: float | None = None
    transfer_floor_days: float | None = None
    actor: str = "库存计划员"
