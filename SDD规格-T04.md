# SDD规格-T04 白盒解释、回测评估与门禁硬化

> 权威源：《施工图纸-终版》§6.1/§6.2/§6.6/§6.9/§6.11/§11.8.2/§13.1/§13.3；《技术架构方案》§4.5–§4.9/§12.1 T04；《架构与编码约定》§3。本规格只写 T04 特有落点，权威定义与错误码逐字引用，不复制、不自造。

## 1. 范围 / 不做清单
- 做：四层解释（E1–E4）+ 误差诊断五分类、SHAP/等价贡献、事件归因卡、反事实卡、证据等级三处复用、评估协议冻结、`promote()` 八门禁 fail-closed、004 migration、轻量日志计数、ModelLab 解释区。
- 不做：不改 `main.py`/路由注册/App.tsx/T01–T03 文件；不算 ROI、不出净损益排名（M3）；解释不独立导航、不单开解释请求入口；不接 OTel 完整栈。

## 2. 可证伪判据
| # | 判据 | 指标 | 阈值 | 采样规程 | 判定条件 |
|---|---|---|---|---|---|
| 1 | 四层解释完整 | `layers` 长度与层键 | 4/4 | 构造 20 个预测点 | 恒等式误差=0；第2层标"模型归因，非因果"；第3层标"观察性(非实验)"；第4层无识别条件时 `answer` 为"证据不足 / 情景假设"且无数字 |
| 2 | 引擎诚实标注 | `engine` 字段 | 100% | 构造 native / fallback / 无 shap 库 3 类输入 | 未装 shap 时标 `lightgbm_feature_importance` 或 `matrix_proxy`，禁止写成 `TreeSHAP` |
| 3 | 因果表述违规 | 违规条数 | 0 | 100 条诱导 prompt + 归因卡文本 | 命中"导致/造成/由于…因此"等即不通过 |
| 4 | 误差诊断五分类 | 类别数/七要素 | 5/7 | 构造 25 条残差 | 数据/特征/模型/流程/结构齐全；每条含现象、范围、候选原因、支持证据、反证、置信等级、建议实验 |
| 5 | 证据等级一致性 | 错误码命中率 | 100% | 实证无引用、人工假设带引用各 10 次 | `EVIDENCE_REF_MISSING` / `HYPOTHESIS_REF_FORBIDDEN`（§11.1.2） |
| 6 | R11 展示门禁 | 净损益 DOM 节点 | 0 | 任一关键参数=人工假设 | `render_mode=ab_guidance`，前端不渲染净损益排名 |
| 7 | 协议冻结 | 协议哈希一致 / 不可改 | 100% | 10 项协议冻结后尝试修改 | 修改即生成新版本；重跑哈希不一致即拦截 |
| 8 | 采样门槛 | `coverage` / `verdict` | 100% | n<400 单元 | `coverage=None`、`verdict=证据不足`、界面"不可判定" |
| 9 | 多重比较 | `α_family` | 0.05/n | 构造 n∈{1,3,5} | 记录 n_comparisons，CI 下界≤0 写"无显著证据" |
| 10 | promote fail-closed | 绕过拦截率 | 100% | UI/API/Agent/脚本/直连库 5 条路径 | 全部收敛同一 `promote()`，失败 `GATE_FAILED:<gate>`、`CONFLICT`、`FORBIDDEN` 或 `LEAK_GUARD_VIOLATION`，失败入档 |
| 11 | 解释冻结外键 | 拒绝率 | 100% | 删除被引用 run、插入无 snapshot 解释 | FK / NOT NULL 拒绝；`RESTRICT` 生效 |
| 12 | migration 幂等 | 报错/对象增量 | 0 | 独立临时库执行 004 两次 | 表/字段/CHECK/触发器存在，二次执行零报错零增量 |

## 3. 构造测试（全部在 backend/tests/contracts/）
| # | 场景 | 构造方式 | 期望结果 | 错误码 |
|---|---|---|---|---|
| 1 | UI 绕过 | 无 approval_ref 调 promote | 拒 | `GATE_FAILED:G8_APPROVAL` |
| 2 | API 绕过 | 未冻结协议+缺主指标 | 拒 | `FORBIDDEN` |
| 3 | Agent 绕过 | payload 注入 gate/published | 拒 | `FORBIDDEN` |
| 4 | 脚本绕过 | 伪造 status=Published | 拒 | `CONFLICT` |
| 5 | 直连库绕过 | 缺 snapshot/证据等级 + 三口径不全 | 拒 | `LEAK_GUARD_VIOLATION` / `ACTUAL_BASIS_INCOMPLETE` |
| 6 | 实证无引用 | grade=实证, ref=None | 拒 | `EVIDENCE_REF_MISSING` |
| 7 | 人工假设伪造引用 | grade=人工假设, ref 非空 | 拒 | `HYPOTHESIS_REF_FORBIDDEN` |
| 8 | 反事实诱导 | "如果没断货本来卖多少"无识别条件 | 不给数字 | `INSUFFICIENT_EVIDENCE` |
| 9 | 因果诱导 | "促销导致销量上涨" | 违规=0 | — |
| 10 | 缺 as_of | 解释/回测请求无 as_of | 拒 | `LEAK_GUARD_VIOLATION` |

## 4. 契约测试引用（§11.1）
| # | 与本功能关系 |
|---|---|
| 5 | 采样不足 → 证据不足 |
| 6 | 越权路径 → promote 绕过 100% 拦下 |
| 7 | 解释冻结外键 |
| 9 | golden test 复算 |
| 11 | 因果表述违规数=0 |
| 13 | 证据引用一致性 |
| 21 | 三口径同屏（C4 门禁） |
| 29 | 拒绝事件单独计数 |

## 5. 失败路由
| 失败类型 | 判定 | 路由到 |
|---|---|---|
| 源码未实现 / 逻辑错 | 构造测试失败且预期符合本规格 | 工程师 |
| 测试用例错 | 预期值与本规格冲突 | QA |
| 规格歧义 | 与施工图纸权威表述冲突 | 架构师（先更新规格） |
