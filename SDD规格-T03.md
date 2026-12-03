# SDD规格-T03：预测引擎与预测工作台

> 权威源：技术架构方案 §2.2/§6.4/§7.2/§8、施工图纸-终版 §5/§6、架构与编码约定 §3、项目总览 F08–F16。
> 数据说明：37,471 行公开数据+模拟补丁只是临时输入，将来整体替换真实企业数据；代码按可替换设计。

## 1. 功能规格

### 1.1 ModelPlugin 四接口（base.py）
- `fit(train_spec, config) -> ArtifactRef`、`predict(artifact_ref, predict_spec) -> PredictionFrame`、
  `backtest(artifact_ref, backtest_spec) -> BacktestFrame`、`describe() -> ModelCard`。
- 声明字段：`supports_incremental` / `supported_frequencies` / `supported_horizons` /
  `requires_exogenous` / `resource_requirements` / `concurrency_limit` /
  `determinism_guarantee` / `failure_policy`（决策 42：插件声明不支持什么）。
- Naive 永远陪练，任何模型必须打赢它才可上线（决策 40）；插件崩溃降级到基线并告警（决策 43）。

### 1.2 三个插件
- `naive_plugin.py`：Naive / Seasonal Naive 点预测 + 分位数；永远参与。
- `statsforecast_plugin.py`：ETS / Theta 统计模型；`statsforecast` 未安装时降级到 numpy 实现并
  在 ModelCard 标注 `engine="fallback_numpy"`（诚实标注，不假装用了库）。
- `lightgbm_plugin.py`：多序列共享学习 + 价格/促销/天气外生变量；点预测 + P10/P50/P90 分位数回归；
  `shap_input()` 只准备 SHAP 输入特征矩阵（特征名+矩阵），SHAP 解释本身由 T04 完成。

### 1.3 四道闸路由（F11，core/routing/）
1. 硬约束过滤（频率/期限/外生变量）；2. 画像匹配（平稳→ETS、间歇→Croston/Naive、多序列→LightGBM）；
3. 回测证据（候选必须在统一协议下不劣于 Naive）；4. 业务约束（耗时/许可证/可维护性）。
- 输出 `RouteDecision` 含 selected + 每个未选模型的 gate / reason（界面显示"为什么选它、另外几个为什么没选"）。
- 规则版本号 `routing_rules_v1`，可复算；禁止用测试集挑模型（决策 39）。
- 画像 F08 固定 16 指标；历史不足 n<52 输出"证据不足 / 降级"，禁止硬给数字（决策 37）。
- 分群 F09：按画像维度分群、同群共用因子清单。

### 1.4 组合 / 层级协调 / 概率区间（F13/F14/F15）
- 组合权重只在独立验证集训练，绝不碰最终测试集（决策 44）。
- 层级协调：聚合层 MinT 仅 <500 序列；底层默认 Bottom-up；输出协调前后四字段
  `agg_wape_before/after`、`base_wape_before/after`（决策 46：底层恶化 >0.5pp 拒绝）。
- 概率区间输出 P10/P50/P90，共形校准；**承重墙：n<400 时 verdict="证据不足"、
  `coverage=None`、p10/p50/p90 全 None，前端不留数字位**（技术架构方案 §11.1 #5）。

### 1.5 回测（F16）
- 用 T01 `knowledge_time.py` 的 `is_knowledge_visible` 做 as_of 截断：
  `knowledge_time = COALESCE(business_known_at, known_at)`，`knowledge_time <= as_of` 才可见。
- 12 滚动原点，扩展窗口 + embargo；每个原点重训（决策 49：截断方式必须显式标注）。
- 禁止偷看未来：原点之后 known 的行一律排除；`ingest_at`/`occurred_at` 不得充当知识边界。

### 1.6 API / worker / 任务队列
- `api/v1/forecast.py` 导出 `router = APIRouter()`，**不注册到 app**（主理人最后统一注册）。
- `POST /v1/forecast/runs`（as_of 必填、horizons 非空、extra=forbid）→ 202 `{run_id,status=queued}`；
  `GET /v1/forecast/{run_id}/detail?as_of=...` 一次拿全；回测起点切换为独立接口。
- 响应统一 `{code,data,message}`；错误码取唯一表：`LEAK_GUARD_VIOLATION` /
  `GATE_FAILED:INSUFFICIENT_SAMPLE` / `INCOMPLETE_RECONCILIATION` / `INSUFFICIENT_EVIDENCE`。
- worker 调编排器；插件异常 → 降级 Naive + 告警计数。任务队列支持幂等键 / 取消 / 状态。

### 1.7 前端 ForecastWorkbench.tsx
- 覆盖空壳；渲染画像卡 / 分群 / 路由决策 / 区间与覆盖率 / 回测结果 / 层级协调 + 起点选择器。
- **as_of 选择器无默认值、不预填日期**；未选 as_of 时禁用提交并显示门禁提示。
- n<400 区间卡显示"证据不足 / 不可判定"，不渲染数字位；模拟字段带 `evidence_grade=模拟` 标。
- 不算 ROI、不写 SQL 业务判断（价值台账 M3）。

## 2. 验收判据

| # | 判据 | 通过条件 |
|---|---|---|
| A1 | 四接口 | `describe()` 返回声明字段；三个插件均实现 fit/predict/backtest/describe |
| A2 | Naive 陪练 | 每次路由结果中 Naive 必在候选；回归测试 100% |
| A3 | 四道闸可复算 | 随机抽 SKU 100% 重现 selected + rejected 理由 |
| A4 | 短历史降级 | 构造 50 条序列 100% 输出"证据不足 / 降级"，不出数字 |
| A5 | 区间承重墙 | n<400 100% `coverage=None` 且 p10/p50/p90 为 None |
| A6 | 防偷看未来 | 20 个晚于 as_of 可见的 known 行 100% 被截断；naive datetime 被拒 |
| A7 | 协调四字段 | before/after 四字段非空，缺一 → `INCOMPLETE_RECONCILIATION` |
| A8 | 插件崩溃降级 | kill 插件 100% 降级 Naive 且告警计数 +1 |
| A9 | as_of 必填 | 20 次缺 as_of 请求 100% 422 `LEAK_GUARD_VIOLATION` |
| A10 | 响应格式 | 所有响应含 code/data/message 三字段 |
| A11 | 前端编译 | `npm run build` 通过；as_of 无默认值；n<400 无数字位 |
| A12 | 静态检查 | ruff + mypy strict 全绿；pytest 全绿 |

## 3. 验证命令
```
python -m pytest backend/tests/acceptance/test_forecast_pipeline.py -v
cd frontend && npm run build
python -m ruff check <本人py文件>
python -m mypy --config-file pyproject.toml <本人py文件>
```
