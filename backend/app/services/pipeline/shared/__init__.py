"""流水线共享守卫：错误码、时间断言、状态机、引用与响应包络。

本包是 T02–T08 唯一的公共依赖入口；所有实现只读引用 ``core/`` 与 ``services/``
既有能力，不改动其不变量（施工图纸 §15.8.4 冻结清单）。
"""

from __future__ import annotations

__all__: list[str] = []
