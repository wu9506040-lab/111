# T05 · 集成、golden test 与三块验收 · SDD 规格

## 元信息
- 任务编号：T05（依赖 T02、T04；M1 最后任务）
- 里程碑：M1
- 权威源：技术架构方案 §11 验收、§11.1 #9、§12.1 T05、§12.3 复算；SDD规范开发文档 §3；架构与编码约定 §3.6/§3.7
- 状态：已实现 / 待验证
- 版本与日期：v1.0 · 2026-12-03

## 一句话目标
用固定数据集与冻结协议证明「同种子重跑误差为 0」，并把清洗→预测→解释三块链路变成可证伪的端到端验收。

## 可证伪判据（验证规格）
| # | 判据 | 指标 | 阈值 | 采样 / 规程 | 判定 |
|---|---|---|---|---|---|
| A1 | golden 重跑 | 两次 canonical 输出 SHA-256 | 完全相等且等于冻结指纹，误差 = 0 | 种子 20261202 确定性采样 + 冻结协议 + 同代码连跑两次 | 通过 / 不通过 |
| A2 | 时间穿越 | 晚于原点的注入被拦比例 | 100%（20/20） | 销量 / 因子 / 事件 / 实际值各 5 条 | 通过 / 不通过 |
| A3 | 缺货还原 | 区间 > 0 且 quality_flag=估算 且非实证 | 100% | 真实 CSV 含缺货切片跑 12 步 DAG | 通过 / 不通过 |
| A4 | 采样不足 | n<400 → verdict=证据不足、coverage=None、point=None | 100% | 真实 CSV 399 行切片 | 通过 / 不通过 |
| A5 | 解释绑定 | bundle.run_id == forecast.run_id；四层齐全；无净损益排名 | 100% | 同一 detail 构造 ExplanationBundle | 通过 / 不通过 |
| A6 | explanation 接线 | 产物是否带 model_version / snapshot_id / frozen_at | 齐全才可注入；缺则诚实占位 fail-closed | 检查 detail.data 键 | 通过 / 不通过 |
| A7 | 全量回归 | pytest passed 数 | ≥ 192 | `python -m pytest backend/tests -q` | 通过 / 不通过 |
| A8 | 静态检查 | ruff / mypy / npm build | 0 错误 | 三条命令逐条执行 | 通过 / 不通过 |

## 构造测试
| # | 场景 | 构造 | 期望 | 错误码 / 表现 |
|---|---|---|---|---|
| 1 | 时间穿越注入 | 20 条 knowledge_time > 原点的销量/因子/事件/实际值 | 全部不进入可见集 | 截断后不可见 |
| 2 | 缺货当真值 | 观测 0 直接进预测 | 拒绝，必须走还原区间 | quality_flag=估算 |
| 3 | 缺冻结参数注入解释 | 用缺三键的 detail 自动注入 | 不注入 | 前端诚实占位层 |
| 4 | 净损益排名 | 解释输出含 net_profit / 净损益排名 | 不出现 | ab_guidance |

## 契约测试引用（复用 T04，不重复造）
#9 golden（本任务新增）、#1 时间穿越（本任务补 20 条注入）、#5 采样不足（T03+T04 已覆盖，e2e 复用）、#7 解释冻结（T04 已覆盖）、#13 证据等级（T04 已覆盖）、#21 三口径（T02 已覆盖）。

## 承重墙约束
| 承重墙 | 不可砍的表现 | 物理强制落点 |
|---|---|---|
| W1 双时间 | 20 条晚到数据 100% 拦下 | knowledge_time COALESCE + RLS + 回测断言 |
| W5 解释冻结 | 同一 run_id 绑定，无净损益 | ExplanationBundle + 004 migration |
| W6 证据等级 | 缺货只给区间/估算标 | RestorationResult 模型 + 前端门禁 |
| W8 协议冻结 | 同种子重跑误差为 0 | golden_test.py SHA-256 指纹 |
| W9 三口径 | 缺货三口径同屏 | 复用 T02 `build_triple` |

## 范围边界
### 做什么
写 golden_test.py、独立 leak_guard 契约测试、端到端验收测试、common 共享组件、README 集成说明；真跑全部验证。
### 不做什么
不改 main.py / T01–T04 源文件 / 三个页面；不新建与 T04 语义重复的契约测试；不伪造冻结参数；不算 ROI / 净损益。

## explanation 接线取证结论
`ForecastResult.as_dict()` 仅含 run_id/as_of/horizons/profiles/clusters/routes/points/intervals/reconciliation/backtests/shap_inputs/degradation_events/verdict/evidence_grade，**不含** model_version / snapshot_id / frozen_at。因此在不改 T03 源文件的前提下无法自动注入 `data["explanation"]`；前端走到 detail 无 explanation 时显示诚实占位层是正确的 fail-closed，不硬凑参数、不伪造冻结信息。
