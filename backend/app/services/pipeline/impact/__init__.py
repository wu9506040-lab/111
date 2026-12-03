"""S-PIPE-T03 影响面四层防线：跨 SKU 群相关性与滞后互相关的防伪相关判据。

权威源：需求评估-8步流水线-技术视角.md §2.1（第 3 步四层防线完整方案）、
8步流水线-设计.md §1.3 / §2 接口 4 / §8.15.3、SDD规格-8步流水线.md A8–A11、
8步流水线-任务拆解.md §4 S-PIPE-T03。

边界纪律：
- 四层串联：分解去趋势 / 稀疏选系数 → α_family 校正 → ±2 周平移检验 →
  群内一致性 ≥ 60% 且证据等级封顶「品类默认」。缺任一层 → ``verdict=证据不足``，
  不产出正向候选。
- 本包只读引用 ``core/`` 与 ``services/`` 既有能力（backtest_service 的 α 口径、
  group_template 的 deviation_score、evidence 的证据封顶、T01 shared 守卫），
  一个字不改；不产生 ``feature_id``（属 T04）；不注册 main.py。
"""

from __future__ import annotations

__all__: list[str] = []
