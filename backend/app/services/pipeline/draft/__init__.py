"""S-PIPE-T04 第 4 步：因子定义草稿（组合已有算子配方，停在草稿态）。

权威源：施工图纸-终版.md 第 15 章 / §8.3 / §8.5、8步流水线-设计.md §2 接口 5、
SDD规格-8步流水线.md A12–A14、8步流水线-任务拆解.md §4 S-PIPE-T04。

边界纪律：
- 只组合既有算子配方，不生成新算子；入场券 12 项校验直接复用
  ``core/features/factor_registry.py``，不自造第二套；
- ``describe()`` 一致性复用 ``check_plugin_card``，不一致 422 且列差异字段；
- 非标准长表 / 算子库无匹配配方 → ``PIPE_MANUAL_MODELING_REQUIRED`` 转人工轨道，
  不阻塞同批标准长表；
- 草稿只停「草稿 / 已注册未启用」，不产生 ``feature_id``、不影响预测。
"""

from __future__ import annotations

__all__: list[str] = []
