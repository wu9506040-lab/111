"""SDD-T01-SPEC-A4 / S-T01-T05：T01 API 入口（W2 强校验的 HTTP 落点）。

权威源：
- SDD规格-T01.md A4（健康检查 10 次三字段齐全且 code=OK）；
- T01技术方案与任务拆解.md 第一部分 §2 接口契约 / S-T01-T05 详情 / A4 判据；
- 架构与编码约定.md §3.3（响应统一 {code,data,message}、错误码取唯一表不自造）；
- 技术架构方案.md §7.3（RequestValidationError → 422 + §11.1.2 错误码）。

边界（严格不越界）：
- 不写 SQL、不做业务判断、不直接调模型（T02–T05 业务接口不在本任务）；
- 错误码只取 core/contracts/requests.py 已有权威常量，域内不自造；
- /health 不读请求体、不接 tenant_id、不引入鉴权依赖、不做业务判断、不查库。
"""

from __future__ import annotations

from typing import cast

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from backend.app.api.v1.ai_suggestions import router as ai_suggestions_router
from backend.app.api.v1.board import router as board_router
from backend.app.api.v1.cleaning import router as cleaning_router
from backend.app.api.v1.events import router as events_router
from backend.app.api.v1.experiment import router as experiment_router
from backend.app.api.v1.features import router as features_router
from backend.app.api.v1.forecast import router as forecast_router
from backend.app.api.v1.ingest import router as ingest_router
from backend.app.api.v1.pipeline_data import router as pipeline_data_router
from backend.app.services.replenishment.api import router as replenishment_router
from backend.app.services.demand_sensing.api import router as demand_sensing_router
from backend.app.services.value_proof.api import router as value_proof_router
from backend.app.services.scenario.whatif.api import router as whatif_router
from backend.app.services.pipeline.backtest.api import router as pipe_backtest_router
from backend.app.services.pipeline.caliber.api import router as pipe_caliber_router
from backend.app.services.pipeline.draft.api import router as pipe_draft_router
from backend.app.services.pipeline.impact.api import router as pipe_impact_router
from backend.app.services.pipeline.monitor.api import router as pipe_monitor_router
from backend.app.services.pipeline.probe.api import router as pipe_probe_router
from backend.app.services.pipeline.push.api import router as pipe_push_router
from backend.app.services.pipeline.robustness.api import router as pipe_robustness_router
from backend.app.services.pipeline.trace.api import router as pipe_trace_router
from backend.app.core.contracts.requests import (
    EXTRA_FIELD_FORBIDDEN,
    LEAK_GUARD_VIOLATION,
    violation_codes,
)

app = FastAPI(
    title="SDD T01 骨架 API",
    version="0.1.0",
    description="统一响应包装、请求校验 422、健康检查；T02/T03 业务接口已装配",
)

# 业务路由装配（总控集成动作）：T02 接入/清洗 + T03 预测 + T04 实验/门禁。
# 解释区随 /detail 返回；预测产物携带冻结参数后再注入 explanation bundle。
app.include_router(ingest_router)
app.include_router(cleaning_router)
app.include_router(forecast_router)
app.include_router(experiment_router)
# M2 能力：因子体系 / 事件治理 / AI 建议箱（router 由各模块导出，主理人统一装配）
app.include_router(features_router)
app.include_router(events_router)
app.include_router(ai_suggestions_router)
# 8步自动建因子流水线（总控统一装配；各模块 router 由自身导出）
for _pipe_router in (
    pipe_probe_router, pipe_caliber_router, pipe_impact_router,
    pipe_draft_router, pipe_backtest_router, pipe_robustness_router,
    pipe_push_router, pipe_monitor_router, pipe_trace_router,
    pipeline_data_router,  # 演示数据加载：CSV 采样供前端调 probe 用
    replenishment_router,  # 备货建议：只出建议+人工确认，不自动写回
    demand_sensing_router,  # 需求感知：早期销售修正，只消费已知观测
    value_proof_router,  # 价值看板：只给指标变化，不出金额类结论
    whatif_router,  # 场景假设：有分布给区间，无分布只给方向，不出金额
    board_router,  # 老板总览：全公司 SKU 汇总，总量=ΣP50，无金额字段
):
    app.include_router(_pipe_router)


def wrap_response(code: str, data: object, message: str) -> dict[str, object]:
    """统一 {code, data, message} 三字段响应体（架构与编码约定 §3.3）。"""
    return {"code": code, "data": data, "message": message}


def pick_violation_code(codes: list[str]) -> str:
    """从 violation_codes() 的结果中选出写入 code 的权威错误码。

    Pydantic strict 模式下，HTTP JSON 的 as_of 字符串可能先触发 datetime_type；
    额外字段仍须稳定映射回 §11.1.2 权威码，故按承重墙优先级选取，不自造新码。
    """
    if LEAK_GUARD_VIOLATION in codes:
        return LEAK_GUARD_VIOLATION
    if EXTRA_FIELD_FORBIDDEN in codes:
        return EXTRA_FIELD_FORBIDDEN
    return codes[0] if codes else "VALIDATION_ERROR"


@app.exception_handler(RequestValidationError)
async def request_validation_exception_handler(
    request: Request,  # noqa: ARG001 -- 处理器签名要求，本处理器不读取请求
    exc: RequestValidationError,
) -> JSONResponse:
    """Pydantic 校验失败 → HTTP 422，权威错误码写入统一响应体 code 字段。

    错误码经 T03 的 violation_codes() 从 ValidationError 提取，HTTP 层不自造。
    """
    # FastAPI 的 RequestValidationError 与 pydantic.ValidationError 运行时均提供
    # errors()，但类型声明不同，此处 cast 仅为满足严格类型检查。
    codes = violation_codes(cast(ValidationError, exc))
    message = "; ".join(
        f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
        for error in exc.errors()
    )
    return JSONResponse(
        status_code=422,
        content=wrap_response(pick_violation_code(codes), None, message),
    )


@app.get("/health")
async def health() -> dict[str, object]:
    """健康检查：无请求体、无 tenant_id、无鉴权、无业务判断、无查库。"""
    return wrap_response("OK", {"status": "ok"}, "")
