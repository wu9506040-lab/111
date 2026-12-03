"""SDD-T04-SPEC-W4/W6/R11：实验 / 发布 / 方案评估 API（只解析、鉴权占位、调服务、包装）。

严格边界：不写 SQL、不做业务判断、不注册到 app（主理人统一装配）；
响应统一 {code,data,message}，错误码取 §11.1.2 唯一表，域内不自造。
`as_of` 必填无默认值，`tenant_id` 只由网关注入、请求体出现即拒绝。
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.app.core.contracts.requests import (
    EXTRA_FIELD_FORBIDDEN,
    LEAK_GUARD_VIOLATION,
    ContractViolation,
)
from backend.app.core.guards.evidence import (
    CRITICAL_PARAMS,
    EVIDENCE_HYPOTHESIS,
    EVIDENCE_REAL,
    EvidenceError,
    render_mode_for_params,
    validate_evidence_grade,
)
from backend.app.core.guards.promote import (
    CONFLICT,
    FORBIDDEN,
    LEAK_PATHS,
    PromoteError,
    promote_from_payload,
)
from backend.app.observability.tracing import gate_reject_log

router = APIRouter()


def wrap(code: str, data: object, message: str) -> dict[str, object]:
    """统一响应三字段（架构与编码约定 §3.3）。"""
    return {"code": code, "data": data, "message": message}


def _parse_aware(value: object, field: str) -> datetime:
    """ISO 8601 字符串 / datetime → aware datetime；缺 / naive 一律防泄漏违规。"""
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ContractViolation(LEAK_GUARD_VIOLATION, f"{field} 非法时间格式") from exc
    else:
        raise ContractViolation(LEAK_GUARD_VIOLATION, f"{field} 必填且为 aware datetime")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ContractViolation(LEAK_GUARD_VIOLATION, f"{field} 禁止 naive datetime")
    return parsed


def _guard_body(data: object) -> object:
    """所有业务请求共用：as_of 必填、tenant_id 不接受请求体传值。"""
    if not isinstance(data, dict):
        return data
    if "as_of" not in data:
        raise ContractViolation(LEAK_GUARD_VIOLATION, "as_of 必填无默认值")
    if "tenant_id" in data:
        raise ContractViolation(EXTRA_FIELD_FORBIDDEN, "tenant_id 仅由网关注入")
    updated = dict(data)
    updated["as_of"] = _parse_aware(updated["as_of"], "as_of")
    return updated


def _status_for(code: str) -> int:
    """权威错误码 → HTTP 状态（§11.1.2）；GATE_FAILED 模板统一 422。"""
    if code == FORBIDDEN:
        return 403
    if code == CONFLICT:
        return 409
    return 422


def _reject(code: str, message: str, entrypoint: str, experiment_id: str = "") -> JSONResponse:
    """拒绝时单独记 gate_reject_log 计数，不当普通错误淹没（契约 #29）。"""
    gate_reject_log.record(code, entrypoint, experiment_id)
    return JSONResponse(
        status_code=_status_for(code),
        content=wrap(code, None, message),
    )


class AsOfQuery(BaseModel):
    """GET 查询参数模型：as_of 必填，无默认值。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    as_of: str = Field(..., min_length=1)

    @field_validator("as_of")
    @classmethod
    def _aware(cls, value: str) -> str:
        _parse_aware(value, "as_of")
        return value


class ExperimentCreateRequest(BaseModel):
    """POST /v1/experiments：创建后 append-only，不可修改。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    as_of: datetime
    hypothesis: str = Field(..., min_length=1)
    protocol_ref: str = Field(..., min_length=1)
    protocol_frozen: bool
    primary_metric: str = Field(..., min_length=1)
    baseline_ref: str = Field(..., min_length=1)
    candidate_refs: list[str] = Field(..., min_length=1)
    snapshot_ref: str = Field(..., min_length=1)
    model_version: str = Field(..., min_length=1)
    n_comparisons: int = Field(..., gt=0)

    @model_validator(mode="before")
    @classmethod
    def _guard(cls, data: object) -> object:
        return _guard_body(data)

    @field_validator("as_of")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        return _parse_aware(value, "as_of")


class PromoteRequest(BaseModel):
    """POST promote：所有门禁证据由服务端聚合，客户端不能自报 through。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    as_of: datetime
    model_version: str = Field(..., min_length=1)
    snapshot_id: str = Field(..., min_length=1)
    evidence_grade: str = Field(..., min_length=1)
    verdict: str = Field(..., min_length=1)
    protocol_frozen: bool
    primary_metric: str = Field(..., min_length=1)
    n_comparisons: int = Field(..., gt=0)
    sample_n: int
    actual_basis_complete: bool
    leak_assertions: dict[str, bool]
    effect_size_pp: float | None = None
    ci_lower: float | None = None
    ci_upper: float | None = None
    bias_not_worse: bool
    segments_no_regression: bool
    window_stability: bool
    cost_acceptable: bool
    model_card_complete: bool
    rollback_plan_complete: bool
    approval_ref: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _guard(cls, data: object) -> object:
        return _guard_body(data)

    @field_validator("as_of")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        return _parse_aware(value, "as_of")

    @field_validator("leak_assertions")
    @classmethod
    def _paths(cls, value: dict[str, bool]) -> dict[str, bool]:
        missing = [name for name in LEAK_PATHS if name not in value]
        if missing:
            raise ContractViolation(LEAK_GUARD_VIOLATION, f"泄漏断言缺路径：{missing}")
        return value


class ScenarioEvaluateRequest(BaseModel):
    """POST /v1/scenarios/evaluate：R11 展示门禁的服务契约层。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    as_of: datetime
    scenario_desc: str = Field(..., min_length=1)
    sku_keys: list[str] = Field(..., min_length=1)
    period: str = Field(..., min_length=1)
    param_grades: dict[str, str]
    param_refs: dict[str, str | None] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _guard(cls, data: object) -> object:
        return _guard_body(data)

    @field_validator("as_of")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        return _parse_aware(value, "as_of")


@router.post("/v1/experiments", response_model=None)
def create_experiment(request: ExperimentCreateRequest) -> dict[str, object] | JSONResponse:
    """创建实验：协议未冻结 / 主指标缺失即 FORBIDDEN（§11.6）。"""
    if not request.protocol_frozen or not request.primary_metric:
        return _reject(FORBIDDEN, "C1 预注册失败：协议未冻结或主指标未声明", "api")
    return wrap(
        "OK",
        {
            "experiment_id": "exp-" + request.protocol_ref,
            "status": "Created",
            "created_at": request.as_of.isoformat(),
        },
        "",
    )


@router.post("/v1/experiments/{experiment_id}/promote", response_model=None)
def promote_experiment(
    experiment_id: str, request: PromoteRequest
) -> dict[str, object] | JSONResponse:
    """唯一发布入口的 HTTP 门面：与 UI / Agent / 脚本 / 直连库共用同一函数。"""
    payload: dict[str, object] = {
        "experiment_id": experiment_id,
        "as_of": request.as_of.isoformat(),
        "model_version": request.model_version,
        "snapshot_id": request.snapshot_id,
        "evidence_grade": request.evidence_grade,
        "verdict": request.verdict,
        "protocol_frozen": request.protocol_frozen,
        "primary_metric": request.primary_metric,
        "n_comparisons": request.n_comparisons,
        "sample_n": request.sample_n,
        "actual_basis_complete": request.actual_basis_complete,
        "leak_assertions": request.leak_assertions,
        "effect_size_pp": request.effect_size_pp,
        "ci_lower": request.ci_lower,
        "ci_upper": request.ci_upper,
        "bias_not_worse": request.bias_not_worse,
        "segments_no_regression": request.segments_no_regression,
        "window_stability": request.window_stability,
        "cost_acceptable": request.cost_acceptable,
        "model_card_complete": request.model_card_complete,
        "rollback_plan_complete": request.rollback_plan_complete,
        "approval_ref": request.approval_ref,
    }
    def on_reject(code: str, _entry: str, _eid: str) -> None:
        gate_reject_log.record(code, "api", experiment_id)

    try:
        result = promote_from_payload(
            payload,
            entrypoint="api",
            on_reject=on_reject,
        )
    except PromoteError as exc:
        return _reject(exc.code, exc.message, "api", experiment_id)
    return wrap(
        "OK",
        {
            "status": result.status,
            "gate_results": [
                {"gate": item.gate, "passed": item.passed, "detail": item.detail}
                for item in result.gate_results
            ],
            "effect_size": result.effect_size_pp,
            "ci": list(result.ci) if result.ci is not None else None,
            "alpha_family": result.alpha_family,
        },
        "",
    )


@router.post("/v1/scenarios/evaluate", response_model=None)
def evaluate_scenario(request: ScenarioEvaluateRequest) -> dict[str, object] | JSONResponse:
    """R11：任一关键参数人工假设 → ab_guidance，默认不渲染净损益排名。"""
    grades: dict[str, str] = {}
    refs: dict[str, object] = {}
    try:
        for name, grade in request.param_grades.items():
            raw_ref = request.param_refs.get(name)
            validate_evidence_grade(grade, raw_ref)
            grades[name] = grade
            refs[name] = {
                "experiment_id": raw_ref if grade == EVIDENCE_REAL else None,
                "source": grade,
            }
        for name in CRITICAL_PARAMS:
            if name not in grades:
                grades[name] = EVIDENCE_HYPOTHESIS
                refs[name] = {"experiment_id": None, "source": EVIDENCE_HYPOTHESIS}
        mode = render_mode_for_params(grades)
    except EvidenceError as exc:
        return _reject(exc.code, exc.message, "api")

    data: dict[str, object] = {
        "param_evidence_grade": grades,
        "param_evidence_ref": refs,
        "render_mode": mode,
        "sensitivity": {"status": "不可计算", "note": "无实证分布时不伪造扰动区间"},
        "disclaimer": "这是情景假设，不是预测，不是因果",
    }
    if mode == "ab_guidance":
        data["a_b_guide"] = {
            "design": "先做 A/B 实验把关键参数量出来",
            "min_n_per_group": 400,
            "period": request.period,
        }
    return wrap("OK", data, "")


@router.get("/v1/experiments/{experiment_id}/gate-rejects", response_model=None)
def get_gate_rejects(
    experiment_id: str, query: Annotated[AsOfQuery, Query()]
) -> dict[str, object]:
    """取证接口：返回拒绝计数（as_of 必填）；不暴露业务数值。"""
    del query
    return wrap(
        "OK",
        {"experiment_id": experiment_id, "counts": gate_reject_log.counts()},
        "",
    )


__all__ = ["router"]
