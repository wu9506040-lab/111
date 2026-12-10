"""标准化算子插件注册表（OperatorRegistry）：统一管理清洗/预测/排产算子，支持声明式注册与按序 DAG 调度。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass(frozen=True)
class RegisteredOperator:
    domain: str  # "cleaning" | "demand" | "aps"
    op_id: str
    name: str
    step_no: int
    stage: str
    handler: Callable[..., Any]
    description: str = ""
    default_params: dict[str, Any] = field(default_factory=dict)


class OperatorRegistry:
    """高内聚、可扩展的算子注册中心：新增行业算子只需注册，无需修改核心编排循环。"""

    def __init__(self) -> None:
        self._ops: dict[str, dict[str, RegisteredOperator]] = {
            "cleaning": {},
            "demand": {},
            "aps": {},
        }

    def register(
        self,
        *,
        domain: str,
        op_id: str,
        name: str,
        step_no: int,
        stage: str = "core",
        description: str = "",
        default_params: dict[str, Any] | None = None,
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def _decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
            self._ops.setdefault(domain, {})[op_id] = RegisteredOperator(
                domain=domain,
                op_id=op_id,
                name=name,
                step_no=step_no,
                stage=stage,
                handler=fn,
                description=description,
                default_params=dict(default_params or {}),
            )
            return fn

        return _decorator

    def get(self, domain: str, op_id: str) -> RegisteredOperator | None:
        return self._ops.get(domain, {}).get(op_id)

    def list_domain(self, domain: str) -> list[RegisteredOperator]:
        return sorted(self._ops.get(domain, {}).values(), key=lambda x: (x.step_no, x.op_id))

    def execute_pipeline(
        self,
        domain: str,
        enabled_params: dict[str, dict[str, Any]],
        context: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """按 step_no 顺序执行该域所有已启用算子，返回标准化执行轨迹。"""
        trace: list[dict[str, Any]] = []
        for op in self.list_domain(domain):
            if op.op_id not in enabled_params:
                continue
            merged_params = {**op.default_params, **(enabled_params.get(op.op_id) or {})}
            res = op.handler(context, merged_params)
            trace.append({
                "op_id": op.op_id,
                "name": op.name,
                "step_no": op.step_no,
                "stage": op.stage,
                "result": res,
            })
        return trace


# 全局单例算子注册中心
REGISTRY = OperatorRegistry()
