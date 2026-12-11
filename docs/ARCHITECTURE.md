# 技术架构设计 · 智造计划智能体平台

## 1. 总体架构

采用 **前后端分离 + 双引擎统一数据中台（SQLite WAL / PostgreSQL 16）+ 确定性算法求解引擎 + 受控 AI Agent Harness 编排层** 架构，面向单厂私有化部署，开箱零重型中间件依赖，同时支持容器化一键拉起中大厂 PostgreSQL 16 生产环境。

```mermaid
flowchart TB
  UI["React 18 + TypeScript + Vite + Recharts\n计划主线 5 页 + 设置与数据中心 + 顶栏异常通知中心 + 全局白盒抽屉 + 经营推演分支 + AI 副驾驶"]
  API["FastAPI REST API (/api/v1/* · 137 路由)\n全量写接口 RBAC 鉴权 + 生产门禁 | 上传魔数守卫 | 异步重算队列 | X-Trace-ID 链路日志"]
  AGENT["受控 AI Agent Harness 编排层\nPlanner(LLM/本地降级) + 角色工具裁剪(27工具) + 观测压缩 + 后置验真门 + 禁写红线 + 动作台账"]
  ENG["确定性业务与算法计算引擎\n12步双轨清洗 | 17因子筛选 | 52周季节多模型预测(4~52w) | 多方案决策 | 白盒归因 | 异常通知总线\n多级防环BOM与齐套 | 3~90天有限排产(含订单交期/CP-SAT) | 经营沙箱应用/回滚 | 节拍校准 | 7类导出"]
  DB[("双引擎数据中台（SQLite WAL / PostgreSQL 16，85 张表）\n主数据与MDM | 双轨销量与多版本预测 | 产能/BOM/工单/唯一生效排程 | 知识库/切片/画像 | 告警/快照/Trace/Outbox")]

  UI -->|HTTP JSON / XLSX / DOCX| API
  API --> AGENT
  API --> ENG
  AGENT -->|白名单只读/试算/草稿工具| ENG
  ENG <--> DB
  AGENT --> DB
```

---

## 2. 双引擎数据中台 Schema（85 张表）

通过 `backend/app/db/adapter.py` 屏蔽 SQLite WAL 与 PostgreSQL 16（`psycopg` 连接池）方言差异，启动时自动由 `backend/app/db/migrations.py` 增量补齐新表新列（支持老库无损升级）：

1. **主数据与 MDM 域**：`factories`、`production_lines`、`skus`、`channels`、`materials`、`bom_items`、`changeover_matrix`、`sku_changeover_matrix`、`routing_operations`、`shifts_calendar`、`enterprise_config`、`entity_id_mapping`、`metric_catalog`。
2. **需求、清洗与因子域**：`sales_history`（三轨：`raw_qty` / `actual_qty` / `uncensored_qty`）、`cleaning_operators`、`cleaning_playbooks`、`cleaning_draft_runs`、`cleaning_logs`、`factor_pool`、`factor_definitions`、`factor_values`、`factor_category_scores`、`factor_logs`、`factor_contributions`、`model_pool`、`sku_model_selection`、`forecast_baseline`、`demand_events`、`event_weekly_impacts`、`forecast_versions`、`demand_orchestration_operators`、`demand_playbooks`、`demand_draft_runs`、`channel_distribution`。
3. **供应、产能与工单域**：`line_weekly_calendar`、`downtime_events`、`material_inventory`、`finished_goods_inventory`、`sales_orders`、`work_orders`、`work_order_reports`、`urgent_orders`、`deviation_causes`。
4. **S&OP、APS 与唯一生效排程域**：`sop_scenarios`、`sop_advices`、`aps_constraints`（含加班上限、费率、夜班日增工时与周增成本）、`aps_weights`、`aps_orchestration_operators`、`aps_playbooks`、`aps_draft_runs`、`active_aps_meta`、`active_aps_schedule`、`whatif_options`。
5. **知识库、画像与文档解析域**：`knowledge_rules`、`kb_chunks`、`rule_doc_imports`、`external_kb_sources`、`sku_profiles`、`sku_profile_versions`、`sku_profile_revisions`、`review_todos`、`ai_clarifications`、`ingestion_jobs`、`ingestion_recipes`、`data_sources`、`io_configs`。
6. **告警通知、自治、连接器与安全审计域**：`alert_rules`、`notification_states`、`autonomy_policy`、`auto_plan_runs`、`auto_plan_schedule`、`operation_snapshots`、`async_jobs`、`external_connectors`、`connector_outbox`、`connector_sync_logs`、`llm_config`、`local_users`、`system_kv`、`pipeline_batches`、`pipeline_steps`、`audit_logs`、`agent_runs`、`agent_actions`、`trace_spans`。

---

## 3. 核心计算引擎设计

### 3.1 数据接入与 12 步诊断清洗 (`services/ingestion.py`, `services/cleaning_orchestrator.py`)
- **杂乱表接入**：支持 Excel/CSV（20MB 与魔数安全守卫），自动识别表头、复用 `ingestion_recipes` 表头指纹、自动日度→周度聚合与单位换算、仅高亮低置信异常。
- **12 步诊断清洗**：先做 12 项体检，按需勾选命中算子执行（脏行剔除、周次对齐、箱规换算、渠道归一、模糊去重、断周补零、缺失隔离、退货红冲、大促保护 3σ、断货还原、新老码历史继承、跨表硬校验）；执行前拍全量快照，回滚时**同时删除新增行、还原被改字段并重插被删记录**。

### 3.2 分品类因子工坊与 52 周多周期预测引擎 (`services/factor_studio.py`, `services/forecasting.py`, `services/demand_orchestrator.py`)
- **年度历史支撑**：提供幂等脚本 [backfill_yearly_history.py](file:///E:/new/backend/scripts/backfill_yearly_history.py)，按 `(sku_id, channel)` 粒度补齐 52 周完整年度季节历史，无损保留原始数据集。
- **因子筛选**：内置 4 个自动日历/季节衍生因子 + 自定义上传，按「品类 × 因子」算 Pearson/Spearman 相关性、最佳滞后周与 VIF（≤5），严守 `known_future` 防未来泄漏门控。
- **11 模型赛马与长周期外推**：
  - 严格按 `as_of` 截断留出回测计算真实 WAPE / MAE / FVA（未来未到期周绝不造假）；
  - 当历史 `n >= 40` 周时，Prophet 风格模型自动启用 52 周 1/2 阶傅里叶年度谐波，LightGBM 启用 `lag52` 同比特征；
  - `extend_weekly_forecast_rows(..., horizon_weeks=4..52)` 保留第 1~12 周已发布预测与业务事件，并将第 13~52 周通过年度季节因子 + 傅里叶谐波平滑外推，同时基于真实非对称残差计算随跨度展开的 `P10 ~ P90` 备货区间；
  - 前端 [ChartUtils.tsx](file:///E:/new/frontend/src/components/ChartUtils.tsx) 的 `buildBalancedTimeSeries` 执行**自然日历天月度精确折算**（消除 5 周一月失真）、黄金比例窗口裁剪与历史→预测无缝桥接。

### 3.3 S&OP、多级 BOM 与配置化经济账 (`services/sop.py`, `services/aps.py`)
- **统一成本与排产参数 (`aps.load_planning_cost_params`)**：从 `aps_constraints` 与知识库统一读取工作日/周末加班上限、加班小时费率、夜班日增工时/周增成本、外协单件加价与延交成本，消除硬编码。
- **10 层防环 BOM 与真实齐套**：递归展开含损耗率放大，扣减库存保留安全库存，缺失物料库存记录不误判齐套；输出工单齐套状态、FEFO 临期预警、按 MOQ 与提前期倒推的《紧急采购请购单》及 MPS 净需求转工单。

### 3.4 APS 14 算子 + OR-Tools CP-SAT (`services/aps.py`, `services/aps_orchestrator.py`)
- **硬约束真实落地**：`KB-010` 缺料绝不进主排程、`KB-014` 冻结工单原地锁定时间槽不重算、修复跨品类换线矩阵触发与每次局部搜索重置共享班组容量（结果完全可复现）、周末加班严格受可配置上限约束、支持前道/后道多工序衔接与过敏原非对称 CIP。
- **工业求解器**：接入 Google OR-Tools CP-SAT 在限时内联合优化延期/换线/加班成本（超时自动无感降级启发式）。

### 3.5 五大最新核心底座服务（主线体验与白盒闭环）
1. **主线多方案决策引擎 (`services/decision_options.py`)**：基于同一确定性求解器实时生成 3 套主线可行方案（`OPT-DELIVERY` 保交期、`OPT-BALANCED` 均衡稳健、`OPT-COST` 控成本），量化 OTD/加班/换线/权衡项；采纳时写入 `active_aps_schedule` 与回滚快照，支持一键撤销。
2. **统一白盒归因服务 (`services/explainability.py`)**：面向预测（`explain_forecast`）与排产（`explain_schedule`）实时聚合模型基线、因子贡献、已采纳事件、后台清洗/齐套证据与生效 `KB-*` / `aps_constraints` 规则，供前端 `<WhiteBoxDrawer />` 全局按需滑出展示。
3. **可配置异常提醒规则与通知总线 (`services/notifications.py`)**：管理 `alert_rules` 5 项门槛与 `notification_states` 已读/忽略状态，动态扫描负荷超线、低库存天数、预测漂移、缺料待排与数据异常并推送至顶栏通知铃铛，每条附带目标主线跳转路由。
4. **商业化经营推演分支 (`services/executive_sandbox.py`, `services/snapshots.py`)**：`get_sandbox_meta` 动态返回当前工厂真实产线、品类、实时基线指标与成本参数；`run_executive_sandbox` 在数据库事务沙箱内试算需求增减/加夜班/砍长尾/外协连锁影响并回滚；`apply_sandbox_to_mainline` 将选定组合正式合并回主线并写入 `plan_bundle` 整包回滚快照。
5. **跨系统治理与外部知识库桥接 (`services/kb_engine.py`, `data_hub.py`, `retrieval.py`, `tracing.py`, `enterprise_kb_bridge.py`, `connectors.py`)**：长文档切片与规则冲突检测、MDM 编码映射、BM25+语义+RRF 三路混合检索、全链路 Trace 瀑布树、ERP/MES Outbox 幂等投递与 HTTP/MCP 企业总知识库四道防线桥接。

---

## 4. 受控 AI Agent Harness 架构 (`backend/app/agent/`)

- **27 个白名单只读/试算/编排工具 + 6 条禁写红线 (`FORBIDDEN_TOOLS`)**：严禁静默采纳事件、强覆生效排产、篡改统计基线、关闭缺料硬门、执行原始 SQL 或删改审计日志。
- **8 项工程护栏**：按登录 Token 解出的真实角色与当前页面动态裁剪工具、结构化 JSON 观测压缩、同参调用去重熔断、满轮 `tool_choice="none"` 强制收口、入参自愈校验、后置验真门（核验数字落地率与未审阅画像标注）、Prompt 注入 `<untrusted_data>` 隔离、退避重试 + 60 秒熔断无缝降级本地工具推理。

---

## 5. 核心 REST API 路由概览（统一 `/api/v1` 前缀）

- **基础与鉴权**：`GET /health`、`GET /api/v1/meta/context`、`POST /api/v1/auth/login`、`GET /api/v1/jobs`
- **主线核心**：
  - 经营总览：`GET /api/v1/cockpit/overview?horizon_weeks=4..52`
  - 主线多方案：`GET /api/v1/cockpit/decision-options`、`POST /api/v1/cockpit/decision-options/apply`
  - 经营推演分支：`GET /api/v1/cockpit/sandbox/meta`、`POST /api/v1/cockpit/sandbox/simulate`、`POST /api/v1/cockpit/sandbox/apply`
  - 需求预测：`GET /api/v1/demand/overview`、`GET /api/v1/demand/skus/{sku_id}?horizon_weeks=4..52`、事件起草/采纳与 AI 编排接口
  - 产销与齐套：`GET /api/v1/sop/overview`、`GET /api/v1/sop/briefing`、`GET /api/v1/sop/briefing/export`、采购请购与 MPS 转工单
  - 智能排产：`GET /api/v1/aps/overview?horizon_days=3..90`、新增产线/工单/新品（`POST /api/v1/aps/lines`、`/aps/work-orders`）、批量调单（`/aps/work-orders/batch-move`）、经验学习与规则开关（`/aps/rules/learn`、`PUT /api/v1/aps/rules/{rule_id}`）、急单评估（`POST /api/v1/aps/urgent/feasibility-check|file`）
  - 执行反馈：`GET /api/v1/execution/overview`、报工与节拍校准回滚
- **白盒归因与异常通知**：
  - `GET /api/v1/explain/forecast`、`GET /api/v1/explain/schedule`
  - `GET /api/v1/notifications`、`POST /api/v1/notifications/state`
  - `GET|PUT /api/v1/config/alert-rules`
- **数据治理、知识库、连接器与 Agent**：
  - 杂乱表接入与 12 步清洗、特征因子工坊、SKU 画像档案、制度文档导入、快照一键回滚（含 `plan_bundle`）
  - 混合检索、规则冲突检测、MDM 映射、外部知识库 HTTP/MCP 桥接、ERP/MES Outbox 连接器、全链路 Trace 树
  - 可视化大模型配置（含 SSRF 守卫）：`GET|PUT /api/v1/config/llm`、`POST /api/v1/config/llm/test`
  - 受控 Agent 对话与台账：`POST /api/v1/agent/chat`、`GET /api/v1/agent/runs`
