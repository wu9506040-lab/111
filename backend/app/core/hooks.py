"""进程内轻量级依赖倒置回调注册表（DIP Hook Registry）。

用于消除 L3 services 内部的双向互引（例如 aps_pegging_svc -> aps、aps -> sandbox_engine、
forecasting -> fva_audit），让低层模块只依赖 L2 core.hooks，高层模块在导入时注册实现。
同时内置惰性解析表 _HOOK_PROVIDERS，避免冷启动只调用单个服务时因未预导入提供方模块而报 RuntimeError。
"""

from __future__ import annotations

import importlib
import threading
from collections.abc import Callable
from typing import Any

_HOOKS_LOCK = threading.RLock()
_HOOKS: dict[str, Callable[..., Any]] = {}

_HOOK_PROVIDERS: dict[str, str] = {
    "aps.get_aps_overview": "backend.app.services.aps",
    "aps.evaluate_wo_kitting": "backend.app.services.aps_closed_loop",
    "aps.build_closed_loop_meta": "backend.app.services.aps_closed_loop",
    "consensus.get_consensus_board": "backend.app.services.consensus",
    "consensus.compute_net_requirements": "backend.app.services.consensus",
    "consensus.generate_work_orders_from_demand": "backend.app.services.consensus",
    "consensus.apply_promo_batch": "backend.app.services.consensus",
    "kb.federated_search": "backend.app.services.enterprise_kb_bridge",
    "fva.get_audit_report": "backend.app.services.fva_audit",
    "sandbox.execute_op": "backend.app.services.sandbox_engine",
}


def register_hook(name: str, fn: Callable[..., Any]) -> None:
    """线程安全注册或覆盖指定名称的回调实现（#132）。"""
    with _HOOKS_LOCK:
        _HOOKS[name] = fn


def get_hook(name: str) -> Callable[..., Any] | None:
    """读取已注册回调；未注册时返回 None。"""
    with _HOOKS_LOCK:
        return _HOOKS.get(name)


def call_hook(name: str, *args: Any, **kwargs: Any) -> Any:
    """调用已注册回调；未注册时按 _HOOK_PROVIDERS 惰性导入提供方模块后再调用（#132）。"""
    with _HOOKS_LOCK:
        fn = _HOOKS.get(name)
        if fn is None:
            provider = _HOOK_PROVIDERS.get(name)
            if provider:
                importlib.import_module(provider)
                fn = _HOOKS.get(name)
    if fn is None:
        raise RuntimeError(f"Service hook '{name}' is not registered yet")
    return fn(*args, **kwargs)
