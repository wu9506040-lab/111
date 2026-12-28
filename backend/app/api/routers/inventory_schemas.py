"""库存与执行反馈路由 Pydantic 请求模型定义。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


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


class MrpReleaseReq(BaseModel):
    items: list[dict[str, Any]]
    actor: str = "物控计划员"
