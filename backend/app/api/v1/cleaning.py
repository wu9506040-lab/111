"""T02 路由层：清洗 DAG 触发 / 状态 / 三口径同屏 / 覆盖率。

只解析请求、调服务层、包 `{code,data,message}`；不写 SQL、不做业务判断。
本文件只导出 `router`，不注册到 app（路由注册由 T01 主理人统一完成）。
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.app.core.contracts.requests import (
    LEAK_GUARD_VIOLATION,
    ContractViolation,
)
from backend.app.core.profiling.cleaning_dag import CLEANING_STEPS
from backend.app.core.profiling.error_codes import CleaningError
from backend.app.services import cleaning_service

router = APIRouter()


def wrap_response(code: str, data: object, message: str) -> dict[str, object]:
    """统一 {code,data,message} 三字段响应体。"""
    return {"code": code, "data": data, "message": message}


def fail(exc: CleaningError, status: int = 422) -> JSONResponse:
    """权威错误码 → HTTP 响应体；不在此处自造新码。"""
    return JSONResponse(
        status_code=status,
        content=wrap_response(exc.code, None, exc.message),
    )


def parse_as_of(value: str | None) -> datetime:
    """`as_of` 必填无默认值；缺失/naive/非法格式一律 LEAK_GUARD_VIOLATION。"""
    if not value:
        raise ContractViolation(
            LEAK_GUARD_VIOLATION,
            "as_of 必填无默认值：缺失视为防泄漏违规（决策 18）",
        )
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ContractViolation(
            LEAK_GUARD_VIOLATION, "as_of 必须是 ISO 8601 UTC 时间"
        ) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ContractViolation(
            LEAK_GUARD_VIOLATION, "as_of 必须是 aware datetime，禁止 naive"
        )
    return parsed


class CleaningRunRequest(BaseModel):
    """POST /v1/cleaning/runs 入参；as_of 必填且不得为 naive。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    batch_id: str
    as_of: str
    control_groups: dict[str, float] = Field(default_factory=dict)
    evidence_refs: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _require_as_of(cls, data: object) -> object:
        if isinstance(data, dict) and "as_of" not in data:
            raise ContractViolation(
                LEAK_GUARD_VIOLATION,
                "as_of 必填无默认值：缺失视为防泄漏违规",
            )
        return data

    @model_validator(mode="after")
    def _as_of_must_be_aware(self) -> CleaningRunRequest:
        parse_as_of(self.as_of)
        return self


@router.get("/v1/cleaning/steps")
def list_steps() -> dict[str, object]:
    """12 步固定 DAG 定义，供治理页 CleaningStepper 渲染。"""
    return wrap_response(
        "OK",
        [step.model_dump(mode="json") for step in CLEANING_STEPS],
        "",
    )


@router.post("/v1/cleaning/runs", response_model=None)
def create_cleaning_run(request: CleaningRunRequest) -> dict[str, object] | JSONResponse:
    """触发清洗：按 as_of 截断后执行固定 12 步，返回 run 摘要。"""
    try:
        result = cleaning_service.run_cleaning(
            request.batch_id,
            as_of=parse_as_of(request.as_of),
            control_groups=request.control_groups,
            evidence_refs=request.evidence_refs,
        )
    except CleaningError as exc:
        return fail(exc)
    data = {
        "batch_id": result.batch_id,
        "rule_version": result.rule_version,
        "mapping_version": result.mapping_version,
        "steps": [log.model_dump(mode="json") for log in result.step_logs],
        "lineage": result.lineage,
        "strict_days": result.strict_days,
        "stockout_days": result.stockout_days,
        "promo_days": result.promo_days,
        "row_count": len(result.records),
    }
    return wrap_response("OK", data, "")


@router.get("/v1/cleaning/runs/{batch_id}", response_model=None)
def get_cleaning_run(batch_id: str) -> dict[str, object] | JSONResponse:
    """查清洗结果：12 步留痕、更正台账、还原区间与剥离 lift。"""
    try:
        result = cleaning_service.get_cleaning_result(batch_id)
    except CleaningError as exc:
        return fail(exc, status=404)
    return wrap_response("OK", result.model_dump(mode="json"), "")


@router.get("/v1/actual-values/triples", response_model=None)
def get_triples(batch_id: str, as_of: str | None = None) -> dict[str, object] | JSONResponse:
    """三口径同屏一次拿全；缺任一栏 422 `ACTUAL_BASIS_INCOMPLETE`，前端不渲染。"""
    try:
        triple = cleaning_service.get_triples(batch_id, as_of=parse_as_of(as_of))
    except CleaningError as exc:
        return fail(exc)
    except ContractViolation as exc:
        return fail(CleaningError(exc.code, exc.message))
    return wrap_response("OK", triple.model_dump(mode="json"), "")


@router.get("/v1/actual-values/coverage", response_model=None)
def get_coverage(
    batch_id: str,
    as_of: str | None = None,
) -> dict[str, object] | JSONResponse:
    """严格口径覆盖率 + 全量污染率，与 triples 同一次拿全。"""
    try:
        triple = cleaning_service.get_triples(batch_id, as_of=parse_as_of(as_of))
    except CleaningError as exc:
        return fail(exc)
    except ContractViolation as exc:
        return fail(CleaningError(exc.code, exc.message))
    return wrap_response(
        "OK",
        {
            "strict_coverage_rate": triple.strict.coverage_rate,
            "pollution_rate": triple.full.pollution_rate,
            "pollution_codes": triple.full.pollution_codes,
            "n_points": {
                "strict": triple.strict.n_points,
                "restored": triple.restored.n_points,
                "full": triple.full.n_points,
            },
        },
        "",
    )
