"""T03 预测 API 路由层：只解析 Pydantic 请求、调 worker / 任务队列、包 {code,data,message}。

严格边界：不写 SQL、不做业务判断、不直接调模型、不注册到 app（主理人最后统一注册）。
as_of 必填无默认值，缺失 / naive 一律 422 + LEAK_GUARD_VIOLATION（T01 契约）。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.app.core.contracts.requests import (
    EXTRA_FIELD_FORBIDDEN,
    LEAK_GUARD_VIOLATION,
    ContractViolation,
)
from backend.app.infra.task_queue import TaskRecord, get_task_queue
from backend.app.plugins.models.base import EVIDENCE_SIMULATED, Observation, Series
from backend.app.services.demand_sensing.borrow_history import (
    BorrowSynthesisRequest,
    EnrichedReference,
    synthesize_borrowed_reference,
)
from backend.app.services.demand_sensing.similarity import ProductContext
from backend.app.services.explanation_service import ExplanationService
from backend.app.services.forecast_orchestrator import attach_enriched_source_fields
from backend.app.workers.forecast_worker import drain_pending

router = APIRouter()

# 解释注入的冻结三键；缺任一即保持 detail 原样（前端诚实占位层，fail-closed）。
_FROZEN_KEYS = ("model_version", "snapshot_id", "frozen_at")


def wrap(code: str, data: object, message: str) -> dict[str, object]:
    """统一响应三字段（架构与编码约定 §3.3）。"""
    return {"code": code, "data": data, "message": message}


def _parse_aware(value: object, field: str) -> datetime:
    """把 ISO 8601 字符串解析为 aware datetime；naive / 非法一律防泄漏违规。"""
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


class ObservationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    occurred_at: datetime
    value: float
    known_at: datetime | None = None
    business_known_at: datetime | None = None
    exogenous: dict[str, float] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _parse_times(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        updated = dict(data)
        for name in ("occurred_at", "known_at", "business_known_at"):
            if name in updated and updated[name] is not None:
                updated[name] = _parse_aware(updated[name], name)
        return updated


class SeriesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    series_id: str
    observations: list[ObservationRequest] = Field(..., min_length=1)
    group_id: str = ""
    level: str = "base"


class ForecastRunRequest(BaseModel):
    """POST /runs 请求体；tenant_id 只由网关注入，请求体出现即拒绝。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    as_of: datetime
    horizons: list[int] = Field(..., min_length=1)
    series: list[SeriesRequest] = Field(..., min_length=1)
    idempotency_key: str | None = None
    # 未来外生变量，按 horizons 顺序逐期给出；不传等价于无未来促销计划。
    future_exogenous: list[dict[str, float]] | None = None

    @model_validator(mode="before")
    @classmethod
    def _guard(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        if "as_of" not in data:
            raise ContractViolation(
                LEAK_GUARD_VIOLATION,
                "as_of 必填无默认值：缺失视为防泄漏违规（施工图纸 §3.2.2 决策 18）",
            )
        if "tenant_id" in data:
            raise ContractViolation(
                EXTRA_FIELD_FORBIDDEN, "tenant_id 仅由依赖注入提供，不接受请求体传值"
            )
        updated = dict(data)
        updated["as_of"] = _parse_aware(updated["as_of"], "as_of")
        return updated


class AsOfQuery(BaseModel):
    """GET 查询参数模型；as_of 必填无默认值。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    as_of: str = Field(..., min_length=1)

    @field_validator("as_of")
    @classmethod
    def _validate_as_of(cls, value: str) -> str:
        _parse_aware(value, "as_of")
        return value


def _payload(request: ForecastRunRequest, tenant_id: str) -> dict[str, Any]:
    return {
        "as_of": request.as_of,
        "horizons": tuple(request.horizons),
        "series": [
            {
                "series_id": item.series_id,
                "group_id": item.group_id,
                "level": item.level,
                "observations": [
                    {
                        "occurred_at": obs.occurred_at,
                        "value": obs.value,
                        "known_at": obs.known_at,
                        "business_known_at": obs.business_known_at,
                        "exogenous": obs.exogenous,
                    }
                    for obs in item.observations
                ],
            }
            for item in request.series
        ],
        "future_exogenous": [
            dict(item) for item in (request.future_exogenous or [])
        ],
        "tenant_id": tenant_id,
    }


def _enqueue(
    kind: str, request: ForecastRunRequest, tenant_id: str
) -> dict[str, object]:
    queue = get_task_queue()
    key = request.idempotency_key or uuid.uuid4().hex
    task, hit = queue.enqueue(kind, _payload(request, tenant_id), key)
    return wrap(
        "OK",
        {"run_id": task.task_id, "status": task.status, "idempotent_hit": hit},
        "",
    )


def _inject_explanation(result: dict[str, object]) -> None:
    """三冻结键齐全时把同批次四层解释注入 data.explanation；否则保持原样。

    解释构造失败不阻断 detail 主响应：只追加 degradation_events，异常不外抛。
    """
    if result.get("code") != "OK":
        return
    data = result.get("data")
    if not isinstance(data, dict) or "explanation" in data:
        return
    if any(not data.get(key) for key in _FROZEN_KEYS):
        return
    try:
        bundle = ExplanationService().build(
            data,
            model_version=str(data["model_version"]),
            snapshot_id=str(data["snapshot_id"]),
            frozen_at=str(data["frozen_at"]),
            # detail 的 shap_inputs 只带特征名与样本数、不带对齐矩阵；
            # build 按可用性降级并诚实标注引擎，绝不伪装成 TreeSHAP。
            shap_input=None,
        )
    except Exception as exc:  # noqa: BLE001 -- 解释失败必须降级，不许阻断主响应
        events = data.get("degradation_events")
        if not isinstance(events, list):
            events = []
            data["degradation_events"] = events
        events.append(
            {
                "explanation": "build_failed",
                "error": str(exc),
                "fallback": "insufficient_evidence",
            }
        )
        return
    data["explanation"] = bundle.as_dict()


def _synthesize_enriched_source(
    payload: dict[str, object], data: dict[str, object]
) -> EnrichedReference | None:
    """用 detail/latest 的同批输入调真实借历史服务，取得 EnrichedReference。

    演示请求尚未携带品类 / 价格 / 属性等静态主数据，这里只取请求里真实存在的字段：
    品类取分组标记，价格取观测自带的外生价格；缺失时用不参与业务数值的中性占位，
    由服务层如实标注来源等级与证据等级。包装层不编造任何业务数值。
    """
    raw_as_of = payload.get("as_of")
    if not isinstance(raw_as_of, datetime):
        return None
    raw_series = payload.get("series")
    if not isinstance(raw_series, (list, tuple)):
        return None
    contexts: list[ProductContext] = []
    for item in raw_series:
        if not isinstance(item, dict):
            continue
        raw_observations = item.get("observations")
        if not isinstance(raw_observations, (list, tuple)):
            continue
        observations = tuple(
            Observation(
                occurred_at=obs["occurred_at"],
                value=float(obs["value"]),
                known_at=obs.get("known_at"),
                business_known_at=obs.get("business_known_at"),
                exogenous=dict(obs.get("exogenous") or {}),
            )
            for obs in raw_observations
            if isinstance(obs, dict)
        )
        if not observations:
            continue
        prices = [
            float(obs.exogenous["price"])
            for obs in observations
            if isinstance(obs.exogenous.get("price"), (int, float))
            and float(obs.exogenous["price"]) > 0
        ]
        contexts.append(
            ProductContext(
                series=Series(
                    series_id=str(item.get("series_id", "")),
                    observations=observations,
                    group_id=str(item.get("group_id", "")),
                    level=str(item.get("level", "base")),
                ),
                category=str(item.get("group_id") or "未标注品类"),
                price=prices[0] if prices else 1.0,
                evidence_grade=EVIDENCE_SIMULATED,
            )
        )
    if not contexts:
        return None
    raw_horizons = data.get("horizons")
    horizons = (
        tuple(int(h) for h in raw_horizons if isinstance(h, int) and h > 0)
        if isinstance(raw_horizons, (list, tuple))
        else ()
    ) or (1, 2, 4, 8)
    return synthesize_borrowed_reference(
        BorrowSynthesisRequest(
            target=contexts[0],
            candidates=tuple(contexts[1:]),
            as_of=raw_as_of,
            horizons=horizons,
        )
    )


def _enrich_b_tier_references(
    result: dict[str, object], payload: dict[str, object]
) -> None:
    """B 档 detail/latest：把真实来源字段透传进 references[]。

    A / C 档没有 references，直接返回；接缝失败只降级为不加字段，绝不编造来源数据。
    同一 result 重复读取时以 source_note 是否已存在判幂等，避免重复调用模型。
    """
    if result.get("code") != "OK":
        return
    data = result.get("data")
    if not isinstance(data, dict) or data.get("min_history_rejected"):
        return
    refs = data.get("references")
    if not isinstance(refs, list) or not refs:
        return
    if any(isinstance(row, dict) and "source_note" in row for row in refs):
        return
    enriched = _synthesize_enriched_source(payload, data)
    if enriched is None:
        return
    attach_enriched_source_fields(refs, enriched.as_dict())


def _detail(run_id: str, query: AsOfQuery, kind: str) -> dict[str, object] | JSONResponse:
    """一次拿全；惰性 drain 让 M1 无独立 worker 进程也能取到结果。"""
    del query  # as_of 已由 AsOfQuery 强校验；结果本身绑定 run_id 的 as_of
    queue = get_task_queue()
    drain_pending()
    task = queue.get(run_id)
    if task is None:
        return JSONResponse(
            status_code=404,
            content=wrap("NOT_FOUND", None, f"任务 {run_id} 不存在"),
        )
    if task.kind != kind:
        return JSONResponse(
            status_code=404,
            content=wrap("NOT_FOUND", None, f"任务 {run_id} 类型不匹配"),
        )
    if task.status == "failed":
        return JSONResponse(
            status_code=409, content=wrap("CONFLICT", None, task.error or "任务失败")
        )
    if task.status == "cancelled":
        return JSONResponse(status_code=409, content=wrap("CONFLICT", None, "任务已取消"))
    if task.result is None:
        return wrap("OK", {"run_id": run_id, "status": task.status}, "")
    _inject_explanation(task.result)
    _enrich_b_tier_references(task.result, dict(task.payload))
    return task.result


@router.post("/v1/forecast/backtests", status_code=202, response_model=None)
def create_backtest(request: ForecastRunRequest) -> dict[str, object]:
    """滚动起点回测：异步任务，返回 run_id。"""
    return _enqueue("forecast.backtest", request, "")


@router.get("/v1/forecast/backtests/{run_id}", response_model=None)
def get_backtest(
    run_id: str, query: Annotated[AsOfQuery, Query()]
) -> dict[str, object] | JSONResponse:
    return _detail(run_id, query, "forecast.backtest")


@router.post("/v1/forecast/runs", status_code=202, response_model=None)
def create_run(request: ForecastRunRequest) -> dict[str, object]:
    """生成预测：异步任务，返回 run_id；as_of 由请求体强校验。"""
    return _enqueue("forecast.run", request, "")


def _recent_row(task: TaskRecord) -> dict[str, object]:
    """从成功任务结果里取展示字段；取不到就诚实留空 / 标未知范围，不编造。"""
    result = task.result
    data: dict[str, object] = {}
    if isinstance(result, dict):
        raw_data = result.get("data")
        if isinstance(raw_data, dict):
            data = raw_data

    def first_field(rows_key: str, field: str) -> str:
        rows = data.get(rows_key)
        if isinstance(rows, (list, tuple)) and rows:
            first = rows[0]
            if isinstance(first, dict):
                value = first.get(field)
                if isinstance(value, str) and value:
                    return value
        return ""

    series_id = (
        first_field("shap_inputs", "series_id")
        or first_field("points", "series_id")
        or first_field("visible_observations", "series_id")
        or first_field("references", "series_id")
    )
    if not series_id:
        rows = task.payload.get("series")
        if isinstance(rows, (list, tuple)) and rows:
            first = rows[0]
            if isinstance(first, dict):
                value = first.get("series_id")
                if isinstance(value, str) and value:
                    series_id = value

    raw_as_of = data.get("as_of")
    as_of = raw_as_of if isinstance(raw_as_of, str) and raw_as_of else ""
    if not as_of:
        payload_as_of = task.payload.get("as_of")
        if isinstance(payload_as_of, datetime):
            as_of = payload_as_of.isoformat()
        elif isinstance(payload_as_of, str):
            as_of = payload_as_of

    raw_verdict = data.get("verdict")
    verdict = raw_verdict if isinstance(raw_verdict, str) else ""

    return {
        "run_id": task.task_id,
        "created_at": task.created_at.isoformat(),
        "series_id": series_id or "未知范围",
        "as_of": as_of,
        "verdict": verdict,
    }


class RecentQuery(BaseModel):
    """最近预测的查询参数：as_of 必填无默认，limit 限定 1–50。

    不继承 AsOfQuery 的 strict=True：查询串里的 limit 是字符串，需 Pydantic 正常强转。
    """

    model_config = ConfigDict(extra="forbid")

    as_of: str = Field(..., min_length=1)
    limit: int = Field(default=10, ge=1, le=50)

    @field_validator("as_of")
    @classmethod
    def _validate_as_of(cls, value: str) -> str:
        _parse_aware(value, "as_of")
        return value


@router.get("/v1/forecast/recent", response_model=None)
def get_recent(query: Annotated[RecentQuery, Query()]) -> dict[str, object]:
    """模型实验室「最近预测」下拉：只读列表，调用方不需要知道 run_id。

    as_of 必填强校验但不按它过滤；空队列返回 OK + 空数组，不报错、不造假记录。
    """
    queue = get_task_queue()
    drain_pending()  # 与 latest / detail 一致：刚提交的预测也能立刻出现在列表里
    runs = [_recent_row(task) for task in queue.recent("forecast.run", query.limit)]
    return wrap("OK", {"runs": runs, "total": len(runs)}, "")


@router.get("/v1/forecast/latest", response_model=None)
def get_latest(query: Annotated[AsOfQuery, Query()]) -> dict[str, object] | JSONResponse:
    """打开看板自动取最近一次预测：与 detail 同构，不需要调用方指定 run_id。

    as_of 仍按项目约定必填并强校验，但结果本身不按 as_of 过滤。
    队列无成功预测时返回 NO_FORECAST_RESULT 空态，不报错、不造假数。
    """
    del query
    queue = get_task_queue()
    drain_pending()  # 与 detail 一致：惰性消费，刚提交的预测也能立刻取到
    task = queue.latest("forecast.run")
    if task is None or task.result is None:
        return JSONResponse(
            status_code=200,
            content=wrap(
                "NO_FORECAST_RESULT",
                None,
                "还没有可展示的预测结果，请先跑一次预测。",
            ),
        )
    # 与 detail 完全一致的组装：同一个 result 信封 + 同一处解释注入 / 来源字段透传。
    _inject_explanation(task.result)
    _enrich_b_tier_references(task.result, dict(task.payload))
    return task.result


@router.get("/v1/forecast/{run_id}/detail", response_model=None)
def get_detail(
    run_id: str, query: Annotated[AsOfQuery, Query()]
) -> dict[str, object] | JSONResponse:
    """一次拿全：画像 / 分群 / 路由 / 点 / 区间 / 回测 / 协调 / SHAP 输入。"""
    return _detail(run_id, query, "forecast.run")


@router.post("/v1/forecast/{run_id}/cancel", response_model=None)
def cancel_run(run_id: str) -> dict[str, object] | JSONResponse:
    """取消 queued 任务；已 running 不允许取消。"""
    if not get_task_queue().cancel(run_id):
        return JSONResponse(
            status_code=409, content=wrap("CONFLICT", None, "任务不存在或已开始，无法取消")
        )
    return wrap("OK", {"run_id": run_id, "status": "cancelled"}, "")
