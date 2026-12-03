"""八步流水线演示数据接入 API：``POST /v1/pipeline/data/sample``。

职责边界（严格）：只读 poC CSV、按固定种子确定性采样、把采样行原样交还前端；
**不做任何业务判断**（探查 / 口径 / 影响面等判断仍由各自已有 API 负责）。
对应 ``backend/scripts/demo_pipeline_e2e.py`` 的 ``load_sample`` 逻辑，保证前端
走 HTTP 与演练脚本直调服务层拿到同一批确定性数据。

纪律：
- 只导出 ``router``，不注册 main.py（由主理人统一装配）；
- ``tenant_id`` 由网关注入，不接请求体自报；本接口不接 ``as_of``（无默认即不设）；
- 响应统一 ``{code, data, message}``（复用 T01 shared/response）；错误码只取权威表；
- 数据文件缺失 / 损坏时诚实返回错误，绝不返回伪造行。
"""

from __future__ import annotations

import random
from typing import Annotated

from fastapi import APIRouter, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from backend.app.services.pipeline.shared.errors import PIPE_PROBE_INSUFFICIENT
from backend.app.services.pipeline.shared.response import error_response, ok
from backend.scripts.import_demo_csv import DEFAULT_CSV, compute_sha256, load_rows

router = APIRouter(prefix="/v1/pipeline", tags=["pipeline-data"])

# 与 demo_pipeline_e2e.py 的 SEED / SAMPLE_SIZE 保持一致；source_ref 改为无斜杠，
# 因 GET /v1/pipeline/trace/{source_ref} 的路径参数不能跨斜杠匹配（会 404）。
SOURCE_REF = "batch-e2e-20261202.sale_amount.日"
DEFAULT_SEED = 20261202
DEFAULT_SAMPLE_SIZE = 480


class SampleRequest(BaseModel):
    """采样入参：只控制确定性抽样，不含任何业务放行字段。"""

    model_config = ConfigDict(extra="forbid")

    sample_size: int = Field(default=DEFAULT_SAMPLE_SIZE, ge=1)
    seed: int = Field(default=DEFAULT_SEED)


@router.post("/data/sample", response_model=None)
def sample_pipeline_data(
    payload: SampleRequest,
    # 与流水线其他接口一致要求网关注入租户头；本接口只读公共演示 CSV，不按租户过滤。
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id", min_length=1)],  # noqa: ARG001
) -> dict[str, object] | JSONResponse:
    """读真实 CSV 做确定性采样，返回列、行、来源标识、行数与文件指纹。"""
    if not DEFAULT_CSV.is_file():
        return error_response(
            PIPE_PROBE_INSUFFICIENT,
            f"演示数据文件不存在：{DEFAULT_CSV}（不伪造任何数据行）",
        )
    try:
        sha256 = compute_sha256(DEFAULT_CSV)
        columns, rows = load_rows(DEFAULT_CSV)
    except (OSError, ValueError) as exc:
        return error_response(
            PIPE_PROBE_INSUFFICIENT,
            f"演示数据文件读取失败：{exc}（不伪造任何数据行）",
        )

    size = min(payload.sample_size, len(rows))
    indices = sorted(random.Random(payload.seed).sample(range(len(rows)), size))
    sample = [rows[index] for index in indices]
    # mode="json" 把 date / datetime 转 ISO 字符串，保证可安全 JSON 序列化。
    data_rows: list[dict[str, object]] = [
        row.model_dump(mode="json") for row in sample
    ]
    return ok(
        {
            "columns": columns,
            "rows": data_rows,
            "source_ref": SOURCE_REF,
            "row_count": len(data_rows),
            "sha256": sha256,
        }
    )


__all__ = ["router", "SampleRequest"]
