"""S-PIPE-T07 API：``GET /v1/pipeline/tracking/status`` 与 ``GET /v1/pipeline/alerts/demotion``。

只导出 ``router``，不注册 main.py（由主理人统一装配）。``tenant_id`` 由网关注入，
``as_of`` 必填无默认且必须 aware；响应统一 ``{code, data, message}``。

- tracking/status：返回该因子版本的 8 周跟踪记录、当前监控态与四条件评估；
- alerts/demotion：返回效果预警 / 降级通知（append-only）与补充说明重提闭环记录。
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Header, Query
from fastapi.responses import JSONResponse

from backend.app.services.pipeline.monitor.alert import (
    VALID_ALERT_TYPES,
    get_alerts,
    get_resubmissions,
)
from backend.app.services.pipeline.monitor.demotion import (
    assess_windows,
    build_windows,
)
from backend.app.services.pipeline.monitor.tracking import (
    get_context,
    get_monitor_state,
    get_weeks,
)
from backend.app.services.pipeline.shared.errors import PIPE_KNOWN_AT_ASSERT
from backend.app.services.pipeline.shared.response import error_response, ok

router = APIRouter(prefix="/v1/pipeline", tags=["pipeline-monitor"])


def _aware_as_of(value: datetime | None) -> datetime | JSONResponse:
    if value is None:
        return error_response(PIPE_KNOWN_AT_ASSERT, "as_of 必填，无默认值")
    if value.tzinfo is None or value.utcoffset() is None:
        return error_response(PIPE_KNOWN_AT_ASSERT, "as_of 必须为 aware datetime")
    return value


@router.get("/tracking/status", response_model=None)
def tracking_status(
    feature_id: Annotated[str, Query(min_length=1)],
    version: Annotated[str, Query(min_length=1)],
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id", min_length=1)],
    as_of: Annotated[datetime | None, Query()] = None,
) -> dict[str, object] | JSONResponse:
    """客户主动查 8 周跟踪状态；系统不替客户决定是否查看。"""
    checked = _aware_as_of(as_of)
    if isinstance(checked, JSONResponse):
        return checked
    weeks = get_weeks(tenant_id, feature_id, version)
    context = get_context(tenant_id, feature_id, version)
    assessment = assess_windows(build_windows(weeks))
    return ok(
        {
            "feature_id": feature_id,
            "version": version,
            "as_of": checked.isoformat(),
            "state": get_monitor_state(tenant_id, feature_id, version),
            "promote_ref": context.promote_ref if context is not None else None,
            "baseline_wape": context.baseline_wape if context is not None else None,
            "week_index": weeks[-1].week_index if weeks else 0,
            "weeks": [row.as_dict() for row in weeks],
            "assessment": assessment.as_dict(),
        },
        "8 周跟踪状态（强制 as_of + 逐行 known_at 断言，证据不足不出点估计）",
    )


@router.get("/alerts/demotion", response_model=None)
def demotion_alerts(
    tenant_id: Annotated[str, Header(alias="X-Tenant-Id", min_length=1)],
    feature_id: Annotated[str | None, Query()] = None,
    alert_type: Annotated[str | None, Query()] = None,
    as_of: Annotated[datetime | None, Query()] = None,
) -> dict[str, object] | JSONResponse:
    """降级告警查询：预警 / 降级事件、四条件组、原因分类与通知引用。"""
    checked = _aware_as_of(as_of)
    if isinstance(checked, JSONResponse):
        return checked
    if alert_type is not None and alert_type not in VALID_ALERT_TYPES:
        return error_response(PIPE_KNOWN_AT_ASSERT, "alert_type 只允许 效果预警 / 降级通知")
    alerts = get_alerts(tenant_id, feature_id=feature_id, alert_type=alert_type)
    rows = [alert.as_dict() for alert in alerts]
    for row in rows:
        row["resubmissions"] = [
            item.as_dict() for item in get_resubmissions(str(row["alert_id"]))
        ]
    return ok(
        {
            "tenant_id": tenant_id,
            "as_of": checked.isoformat(),
            "alerts": rows,
        },
        "降级告警（append-only + 主动通知 + 区分因子失效与外部环境变化）",
    )


__all__ = ["router", "tracking_status", "demotion_alerts"]
