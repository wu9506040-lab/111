"""F-T01 备货建议 API（施工图纸-终版.md §16.3 #1–#4 / §16.5）。

只导出 ``router``，不改 main.py（由主理人统一装配）。
- tenant_id 由网关注入（Header），请求体传值一律拒绝；
- as_of 必填无默认、必须 aware，缺失 / naive → LEAK_GUARD_VIOLATION；
- 响应统一 {code, data, message}；字段缺失返回「证据不足」，不编建议数字；
- 不提供任何自动写回开关：出现执行意图字段即 409 拒绝。
"""

from __future__ import annotations

import csv
from datetime import datetime
from functools import lru_cache
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.app.core.contracts.requests import (
    EXTRA_FIELD_FORBIDDEN,
    LEAK_GUARD_VIOLATION,
    ContractViolation,
)
from backend.app.services.replenishment.service import (
    DEFAULT_EXTENDED_CSV,
    AdviceRepository,
    CsvDemoRepository,
    ReplenishmentError,
    build_advice,
    confirm_advice,
    http_status_for,
)

router = APIRouter(prefix="/v1/replenishment", tags=["replenishment"])


def wrap(code: str, data: object, message: str) -> dict[str, object]:
    """统一三字段响应包络（架构与编码约定 §3.3）。"""
    return {"code": code, "data": data, "message": message}


def error_response(code: str, message: str, status: int = 422) -> JSONResponse:
    return JSONResponse(status_code=status, content=wrap(code, None, message))


def _parse_aware(value: object, field: str) -> datetime:
    """ISO 8601 → aware datetime；naive / 非法一律防泄漏违规。"""
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ContractViolation(
                LEAK_GUARD_VIOLATION, f"{field} 不是合法 ISO 8601 时间"
            ) from exc
    else:
        raise ContractViolation(LEAK_GUARD_VIOLATION, f"{field} 必填且必须为 aware datetime")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ContractViolation(LEAK_GUARD_VIOLATION, f"{field} 必须是 aware datetime，禁止 naive")
    return parsed


@lru_cache(maxsize=1)
def get_repository() -> AdviceRepository:
    """演示数据仓库单例；真实数据接入后替换此依赖，接口不变。"""
    return CsvDemoRepository()


class AdviceRequest(BaseModel):
    """POST /advice 入参；执行意图字段仅为显式拒绝而列，任何真值一律 409。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    sku_id: str = Field(..., min_length=1)
    as_of: datetime
    location_id: str = "LOC-274"
    auto_execute: bool | None = None
    auto_write: bool | None = None
    auto_write_back: bool | None = None
    write_to_production: bool | None = None
    create_order: bool | None = None
    create_production: bool | None = None
    update_price: bool | None = None

    @model_validator(mode="before")
    @classmethod
    def _guard(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        if "as_of" not in data:
            raise ContractViolation(LEAK_GUARD_VIOLATION, "as_of 必填无默认值：缺失视为防泄漏违规")
        if "tenant_id" in data:
            raise ContractViolation(
                EXTRA_FIELD_FORBIDDEN, "tenant_id 仅由网关注入，不接受请求体传值"
            )
        updated = dict(data)
        updated["as_of"] = _parse_aware(updated["as_of"], "as_of")
        return updated

    def auto_write_hits(self) -> list[str]:
        """返回请求中显式携带的执行意图字段名，供 409 拒绝取证。"""
        return sorted(
            name for name in (
                "auto_execute", "auto_write", "auto_write_back", "write_to_production",
                "create_order", "create_production", "update_price",
            )
            if getattr(self, name) is not None
        )


class PolicyQuery(BaseModel):
    """GET /policy 查询模型；as_of 必填无默认，缺字段同样触发防泄漏违规。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    sku_id: str = Field(..., min_length=1)
    as_of: str = Field(..., min_length=1)
    location_id: str = "LOC-274"

    @model_validator(mode="before")
    @classmethod
    def _guard(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        if "as_of" not in data:
            raise ContractViolation(LEAK_GUARD_VIOLATION, "as_of 必填无默认值：缺失视为防泄漏违规")
        return data

    @field_validator("as_of")
    @classmethod
    def _validate_as_of(cls, value: str) -> str:
        _parse_aware(value, "as_of")
        return value


class ConfirmRequest(BaseModel):
    """POST /advice/confirm 入参；确认必须带非空 confirmation_ref。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    advice_id: str = Field(..., min_length=1)
    decision: Literal["确认", "暂不确认"]
    reason_code: str = Field(..., min_length=1)
    confirmation_ref: str | None = None
    as_of: datetime

    @model_validator(mode="before")
    @classmethod
    def _guard(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        if "as_of" not in data:
            raise ContractViolation(LEAK_GUARD_VIOLATION, "as_of 必填无默认值：缺失视为防泄漏违规")
        if "tenant_id" in data:
            raise ContractViolation(
                EXTRA_FIELD_FORBIDDEN, "tenant_id 仅由网关注入，不接受请求体传值"
            )
        updated = dict(data)
        updated["as_of"] = _parse_aware(updated["as_of"], "as_of")
        return updated


class BatchAdviceRequest(BaseModel):
    """POST /advices/batch 入参：一次取全部 SKU 建议；as_of 必填无默认。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    as_of: datetime
    location_id: str = "LOC-274"

    @model_validator(mode="before")
    @classmethod
    def _guard(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        if "as_of" not in data:
            raise ContractViolation(LEAK_GUARD_VIOLATION, "as_of 必填无默认值：缺失视为防泄漏违规")
        if "tenant_id" in data:
            raise ContractViolation(
                EXTRA_FIELD_FORBIDDEN, "tenant_id 仅由网关注入，不接受请求体传值"
            )
        updated = dict(data)
        updated["as_of"] = _parse_aware(updated["as_of"], "as_of")
        return updated


def _sku_ids_for_location(location_id: str) -> list[str]:
    """从扩展版 CSV 枚举该库位的全部 SKU；清单来自数据源，不做前端硬编码。"""
    sku_ids: set[str] = set()
    if not DEFAULT_EXTENDED_CSV.is_file():
        return []
    with DEFAULT_EXTENDED_CSV.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            store = str(row.get("store_id") or "")
            if not store:
                continue
            try:
                row_location = f"LOC-{int(float(store))}"
            except ValueError:
                continue
            if row_location != location_id:
                continue
            sku_id = str(row.get("product_id") or "")
            if sku_id:
                sku_ids.add(sku_id)
    return sorted(sku_ids)


@router.post("/advice", response_model=None)
def post_advice(
    payload: AdviceRequest,
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id", min_length=1)],
    repository: Annotated[AdviceRepository, Depends(get_repository)],
) -> dict[str, object] | JSONResponse:
    """由策略 + 水位 + 预测生成建议区间；字段缺失返回证据不足。"""
    hits = payload.auto_write_hits()
    if hits:
        return error_response(
            "REPL_AUTO_WRITE_REJECTED",
            f"拒绝自动写回字段 {hits}：行动出口只出建议 + 人工确认（红线 8）",
            status=409,
        )
    try:
        return build_advice(
            repository,
            tenant_id=tenant_id,
            sku_id=payload.sku_id,
            as_of=payload.as_of,
            location_id=payload.location_id,
            auto_write_fields=hits,
        )
    except ReplenishmentError as exc:
        return error_response(exc.code, exc.message, exc.status)


@router.get("/policy", response_model=None)
def get_policy(
    query: Annotated[PolicyQuery, Query()],
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id", min_length=1)],
    repository: Annotated[AdviceRepository, Depends(get_repository)],
) -> dict[str, object] | JSONResponse:
    """查询补货策略与版本链；无有效策略时按权威码拒绝。"""
    del tenant_id  # tenant_id 由网关注入；演示仓库只读公共补丁数据，不做租户过滤。
    as_of = _parse_aware(query.as_of, "as_of")
    policy = repository.get_policy(query.sku_id, query.location_id, as_of)
    if policy is None:
        return error_response("REPL_POLICY_MISSING", "未找到有效补货策略引用")
    return wrap("OK", {
        "sku_id": policy.sku_id,
        "location_id": policy.location_id,
        "policy_id": str(policy.policy_id),
        "lead_time_days": policy.lead_time_days,
        "service_level_target": policy.service_level_target,
        "policy_version": policy.policy_version,
        "evidence_grade": policy.evidence_grade,
        "simulation_flag": policy.simulation_flag,
        "as_of": as_of.isoformat(),
    }, "")


@router.post("/advice/confirm", response_model=None)
def post_advice_confirm(
    payload: ConfirmRequest,
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id", min_length=1)],
) -> dict[str, object] | JSONResponse:
    """人工确认：只追加新状态行，不修改原建议行、不产生下游执行指令。"""
    del tenant_id  # tenant_id 已由网关注入；确认引用由审核状态机签发。
    try:
        return confirm_advice(
            payload.advice_id,
            decision=payload.decision,
            confirmation_ref=payload.confirmation_ref,
            reason_code=payload.reason_code,
            as_of=payload.as_of,
        )
    except ReplenishmentError as exc:
        return error_response(exc.code, exc.message, http_status_for(exc.code))


@router.post("/advices/batch", response_model=None)
def post_advices_batch(
    payload: BatchAdviceRequest,
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id", min_length=1)],
    repository: Annotated[AdviceRepository, Depends(get_repository)],
) -> dict[str, object] | JSONResponse:
    """批量取全部 SKU 建议；单 SKU 缺证据只记原因，不中断整批、不编数字。

    仍逐条走 build_advice，与单 SKU 接口同源同算法；只是把 101 次 HTTP 往返
    收敛为 1 次，且 SKU 清单直接来自扩展版 CSV，避免前端硬编码清单漂移。
    """
    items: list[dict[str, object]] = []
    for sku_id in _sku_ids_for_location(payload.location_id):
        try:
            envelope = build_advice(
                repository,
                tenant_id=tenant_id,
                sku_id=sku_id,
                as_of=payload.as_of,
                location_id=payload.location_id,
            )
        except ReplenishmentError as exc:
            items.append({
                "sku_id": sku_id,
                "verdict": "证据不足",
                "advice_id": None,
                "location_id": payload.location_id,
                "suggested_qty_low": None,
                "suggested_qty_high": None,
                "service_level": None,
                "on_hand_qty": None,
                "unit": None,
                "evidence_grade": None,
                "simulation_flag": None,
                "state": None,
                "missing_fields": [exc.code],
                "reason": exc.message,
            })
            continue
        data = envelope.get("data")
        if not isinstance(data, dict):
            continue
        items.append({
            "sku_id": sku_id,
            "verdict": data.get("verdict"),
            "advice_id": data.get("advice_id"),
            "location_id": data.get("location_id"),
            "suggested_qty_low": data.get("suggested_qty_low"),
            "suggested_qty_high": data.get("suggested_qty_high"),
            "service_level": data.get("service_level"),
            "on_hand_qty": data.get("on_hand_qty"),
            "unit": data.get("unit"),
            "evidence_grade": data.get("evidence_grade"),
            "simulation_flag": data.get("simulation_flag"),
            "state": data.get("state"),
            "missing_fields": data.get("missing_fields"),
            "reason": envelope.get("message"),
        })
    return wrap("OK", {
        "as_of": payload.as_of.isoformat(),
        "location_id": payload.location_id,
        "total": len(items),
        "items": items,
    }, "")
