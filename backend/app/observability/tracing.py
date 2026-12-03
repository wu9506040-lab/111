"""T04 轻量可观测：JSON 结构化日志 + 承重墙拒绝事件单独计数（不接 OTel 完整栈）。

权威源：施工图纸 §13（拒绝事件单独计数告警）、技术架构方案 §12.3、
架构与编码约定 §3.6（拒绝事件不能当普通错误淹没）；M1 用 JSON logging 落点，
M3+ 按 §5.3 判据才激活 OTel / Prom / Grafana。
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from datetime import datetime, timezone

logger = logging.getLogger("sft.t04")


def emit(event: str, **fields: object) -> dict[str, object]:
    """一条 JSON 结构化日志；返回原事件便于测试取证。"""
    payload: dict[str, object] = {
        "event": event,
        "ts": datetime.now(timezone.utc).isoformat(),
        **fields,
    }
    logger.info(json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str))
    return payload


class GateRejectCounter:
    """门禁拒绝计数器：按 (错误码, 入口) 分桶，单独告警不淹没在普通错误里。"""

    def __init__(self) -> None:
        self._counts: dict[str, int] = {}

    def record(self, code: str, entrypoint: str, experiment_id: str = "") -> dict[str, object]:
        """记一次拒绝事件；同一桶累加，返回当前计数。"""
        key = f"{code}|{entrypoint}"
        self._counts[key] = self._counts.get(key, 0) + 1
        emit(
            "gate_reject",
            code=code,
            entrypoint=entrypoint,
            experiment_id=experiment_id,
            count=self._counts[key],
        )
        return {"code": code, "entrypoint": entrypoint, "count": self._counts[key]}

    def counts(self) -> dict[str, int]:
        """只读计数快照。"""
        return dict(self._counts)

    @staticmethod
    def summary(counts: Mapping[str, int]) -> dict[str, object]:
        """给告警用的汇总：总拒绝数与分桶明细。"""
        return {"total": sum(counts.values()), "buckets": dict(counts)}

    def reset(self) -> None:
        """仅供测试隔离；生产代码不得调用（拒绝计数用于告警）。"""
        self._counts.clear()


gate_reject_log = GateRejectCounter()

__all__ = ["GateRejectCounter", "emit", "gate_reject_log"]
