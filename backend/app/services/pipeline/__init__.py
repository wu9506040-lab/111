"""S-PIPE-T01 地基：八步自动建因子流水线公共包。

权威源：施工图纸-终版.md 第 15 章（决策 120–128）、8步流水线-设计.md §0–§5、
SDD规格-8步流水线.md A21 / A33 / A36、8步流水线-任务拆解.md §1 T01。

边界纪律（不可越界）：
- 本包及其子模块是流水线唯一的源码新增落点；``core/`` 与 ``services/`` 已有文件
  全程只读引用，一个字不改。
- 唯一允许触达的已有文件是 ``backend/app/main.py``，且仅由主理人做 router 装配。
- 本包不提供第二条生效路径、不新增结论词、不新增证据等级标签。

子模块：
- ``shared/errors``      ：设计 §4 / §15.5 全量权威错误码与 HTTP 映射；
- ``shared/known_at_assert``：取数前逐行双断言（整批拒绝，零部分结果）；
- ``shared/state_machine``  ：执行态 / 生命周期态 / 四态准入三条状态机；
- ``shared/refs``          ：引用与幂等键生成；
- ``shared/response``      ：``{code, data, message}`` 响应包络与异常映射。
"""

from __future__ import annotations

__all__: list[str] = []
