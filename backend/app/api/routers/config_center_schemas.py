"""配置中心路由 Pydantic 请求模型定义。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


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


class ConfigSnapshotReq(BaseModel):
    action_label: str = "手动安全快照"
    target_ref: str = "配置与排障中心"
    actor: str = "企业管理员"


class ConfigSkuLineRateReq(BaseModel):
    sku_id: str
    line_code: str
    net_rate: float | None = None
    eff_factor: float | None = None
    sku_maturity_factor: float | None = None
    manual_rate_override: bool | None = None
    is_primary: bool | None = None
    is_enabled: bool = True
    actor: str = "工艺工程师"


class ConfigProcessUpdateReq(BaseModel):
    default_rate: float | None = None
    process_eff_factor: float | None = None
    notes: str | None = None
    actor: str = "工艺工程师"
