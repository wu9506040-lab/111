"""S-PIPE-T04 第 5 步：单因子 12 原点回测编排。

权威源：施工图纸-终版.md §6.1 / §6.2 / §15.3 接口 6、8步流水线-设计.md §2 接口 6、
SDD规格-8步流水线.md A15–A16、8步流水线-任务拆解.md §4 S-PIPE-T04。

边界纪律：
- 协议冻结、12 原点、样本门槛、WAPE / CI / ``α_family`` / 三态判定全部复用
  ``services/backtest_service.py``（``EvaluationProtocol.freeze`` + ``BacktestService.evaluate``）；
- 取数前复用 T01 ``known_at`` 双断言 + ``as_of`` 截断，禁止偷看未来；
- 结论标「观察性（非实验）」、证据等级封顶「品类默认」、CI 跨 0 写「无显著证据」；
- 无历史进池挂观察，不即时回测；仅全样本有效的进入 T05 稳健性。
"""

from __future__ import annotations

__all__: list[str] = []
