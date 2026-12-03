"""S-PIPE-T05 第 6 步：稳健性三道串联 + §8.15 因子准入判定。

权威源：8步流水线-设计.md §1.4/§1.5/§8.15、SDD规格-8步流水线.md A17–A21/A28/
A31–A35、需求评估-8步流水线-技术视角.md §2.2、8步流水线-任务拆解.md §4 S-PIPE-T05。

边界纪律（不可越界）：
- 全部新代码落本包；``core/`` 与 ``services/`` 已有文件全程只读引用，一个字不改；
- 复用 T04 ``backtest_orchestrator`` 的回测结果（只读消费，不重算效应量点估计）、
  ``backtest_service.FrozenProtocol.assert_same`` 的协议冻结、T01 ``shared`` 的
  错误码 / 双断言 / 三态四态状态机 / 引用生成；
- 三态结论只用 ``通过 / 不通过 / 证据不足``；四态 ``启用/观察/限子群/拒绝`` 是
  消费三态与硬拦标志的准入处置层，不新增第五个结论词；
- 只有硬拦类（泄漏 / 无时间戳 / 门禁未过）写 ``pipeline_elimination_audit``；
  非泄漏污染与数据少一律落观察 / 限子群降级事件，不一刀切拒绝；
- 审计与事件均 append-only，只记引用 / 门禁码 / 失败道名，不记业务数值。

子模块：
- ``split_time``        ：分时段道（前 52 / 后 52 同号且各段 CI 下界 > 0）；
- ``split_group``       ：分群道（≥60% 群 + 覆盖 SKU ≥60% + leave-one-group-out）；
- ``holdout``           ：留出集道（最后 12 周不调参，协议冻结物理拦截）；
- ``robustness_service``：三道串联门禁 + append-only 淘汰审计 / 降级事件；
- ``admission_thresholds``：五维阈值、默认值、可配范围与不足时处置；
- ``admission_routing`` ：四种数据少分流与 pool_tier / source_label 链；
- ``admission_pollution``：六类污染检出，仅时间泄漏硬拦；
- ``admission_service`` ：三态→四态单向映射、四态流转与观察→启用升级四条件；
- ``api``               ：导出 router（不注册 main.py）。
"""

from __future__ import annotations

__all__: list[str] = []
