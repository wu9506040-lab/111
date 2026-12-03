"""S-PIPE-T07 第 8 步后半（8 周跟踪与降级）。

权威源：8步流水线-设计.md §1.7 / §1.8 / §2 接口 12-13 / §3.1 / §8.15、
SDD规格-8步流水线.md A25/A26/A27/A29、需求评估-8步流水线-技术视角.md §2.3、
需求评估-8步流水线-产品视角.md §1.3 / §3 风险 3 / §4.2 第 8 步降级透明、
8步流水线-任务拆解.md §4 S-PIPE-T07。

边界纪律（不可越界）：
- 全部新代码落本包；``core/`` 与 ``services/`` 已有文件只读引用，一个字不改；
- 跟踪起点绑定 T06 ``promote_bridge`` 产出的 ``promote_ref``（A25），不提供第二条生效路径；
- ``as_of`` 必填无默认，逐行复用 T01 ``assert_known_at_batch`` 双断言（W1）；
- 降级四条件（delta_pp ≥ 1pp / ci_lower > 0 / 连续 2 窗 / n ≥ 400）同时成立才走
  ``disable()`` 反向状态机（W4，与 promote() 对称），缺一即只告警不降级；
- 降级事件 append-only + 主动通知 + 区分「因子失效 / 外部环境变化」，
  措辞对事不对人、不暗示客户当初同意有误，允许补业务说明后重提（A29）。

子模块：
- ``tracking`` ：8 周滚动原点 WAPE 跟踪、逐行 known_at 断言、第 4 周预警依据；
- ``demotion`` ：四条件判定 + ``disable()`` 反向状态机 + 8 周编排；
- ``alert``    ：效果预警 / 降级通知 append-only 留痕、主动通知、原因分类与措辞守卫；
- ``api``      ：导出 router（不注册 main.py）。
"""

from __future__ import annotations

__all__: list[str] = []
