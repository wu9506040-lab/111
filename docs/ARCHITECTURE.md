# 技术架构设计 · 智造计划智能体平台

## 1. 总体架构

采用 **单仓前后端分离 + 统一 SQLite 数据中台 + 真实算法求解引擎 + 受控 AI Agent 编排层** 架构，零外部重型中间件依赖，单机开箱即跑，表结构与服务边界同时支持后续平滑升级 PostgreSQL。

```mermaid
flowchart TB
  UI["React 18 + TypeScript + Vite + Recharts\n7 大工作台 + 交互式甘特图 + 全局 AI 侧栏"]
  API["FastAPI REST API (/api/v1/*)"]
  AGENT["受控 AI Agent 编排层\nPlanner(LLM/本地降级) + Tool Registry + Guard + Action Ledger"]
  ENG["业务与算法计算引擎\n清洗 | 因子筛选 | 多模型赛马 | 事件叠加 | SKU画像 | S&OP/齐套 | APS求解 | 执行闭环 | 导出"]
  DB[("SQLite 统一数据中台 var/platform.db\n主数据域 | 需求域 | 供应与工单域 | 排产域 | 知识库与画像域 | 审计与编排台账")]

  UI -->|HTTP JSON / XLSX| API
  API --> AGENT
  API --> ENG
  AGENT -->|白名单只读/试算/草稿工具| ENG
  ENG <--> DB
  AGENT --> DB
```

---

## 2. 统一数据中台 Schema（`var/platform.db`）

按六大业务域分表（位于 `backend/app/db/schema.sql`）：

1. **主数据域**：`factories`、`production_lines`、`skus`、`channels`、`materials`、`bom_items`、`changeover_matrix`、`shifts_calendar`、`enterprise_config`。
2. **需求与预测域**：`sales_history`、`cleaning_logs`、`factor_pool`、`factor_values`、`factor_logs`、`model_pool`、`sku_model_selection`、`forecast_baseline`、`factor_contributions`、`demand_events`、`event_weekly_impacts`、`forecast_versions`、`channel_distribution`。
3. **供应、产能与工单域**：`line_weekly_calendar`、`downtime_events`、`material_inventory`、`finished_goods_inventory`、`sales_orders`、`work_orders`、`work_order_reports`、`urgent_orders`、`deviation_causes`。
4. **S&OP 与 APS 域**：`sop_scenarios`、`sop_advices`、`aps_constraints`、`aps_weights`、`aps_schedules`、`whatif_options`。
5. **知识库、审核与 SKU 画像域**：`review_todos`、`knowledge_rules`、`sku_profiles`、`sku_profile_versions`、`sku_profile_revisions`、`data_sources`、`io_configs`。
6. **运行与审计域**：`pipeline_batches`、`pipeline_steps`、`audit_logs`、`agent_runs`、`agent_actions`。

---

## 3. 核心计算引擎设计

### 3.1 Excel 导入与清洗引擎 (`services/importer.py`, `services/cleaning.py`)
- 启动或手动触发一键导入 `E:\new\数据\01~07*.xlsx`，按公式口径补算派生值并全量入库；同时支持用户上传自定义 `.xlsx`/`.csv` 文件（自动校验必填列、走清洗规则落库并生成新批次）。
- 清洗引擎按 `knowledge_rules` 生效规则执行 7 类处理（去重、断货标记、3σ 尖峰平滑、单位换算、缺失不插补、负值待审、促销双计检查），生成 `cleaning_logs` 与待审项。

### 3.2 因子筛选与多模型预测引擎 (`services/forecasting.py`)
- **因子筛选**：对 `factor_values` 与清洗后周销量计算真实皮尔逊相关系数 `|r|` 和方差膨胀因子 `VIF`（OLS 回归 `1 / (1 - R²)`），按 `|r| ≥ 0.3`、`VIF ≤ 5`、数据源可用性自动判定 `入池 / 剔除 / 待观察`。
- **多模型池**（均严格按 `as_of` 截断，无未来泄漏）：
  - `LightGBM`（真实 `lightgbm` 分位数/回归 + 外生因子特征）
  - `GBDT-Robust`（抗噪正则化 LightGBM / XGBoost 风格备选）
  - `Prophet-Trend`（傅里叶季节项 + 线性趋势 + 节假日回归）
  - `SARIMA-AR`（自回归 + 季节差分模型）
  - `Holt-Winters`（双指数/三指数平滑）
  - `Croston`（间歇需求 SBA 修正，用于零销周占比 >50% 的长尾 SKU）
  - `Analogous`（相似品借历史，用于历史 <12 周的新品冷启动）
  - `Discontinued`（停产 SKU 强制置 0）
  - `Naive`（季节朴素常驻陪练）
- **择优与区间**：按 SKU 滚动切分回测计算 WAPE / MAE，自动选最优模型；结合残差分布计算 80% 置信区间（新品/间歇按规则加宽）；叠加白名单因子贡献与 `已采纳` 人工事件，计算三层预测与 FVA（`基线WAPE − 调整后WAPE`）。

### 3.3 事件驱动与 SKU 画像档案库 (`services/events.py`, `services/profiles.py`)
- **事件流**：提交自然语言事件描述 → `draft_event_impact()` 解析类型/周期/幅度并结合历史基线生成周度建议草稿 → 校验必填原因与 ±50% 阈值 → 人工采纳后写入 `demand_events` & `event_weekly_impacts`、联动更新预测与审核审计。
- **SKU 画像**：批次/预测发布后调用 `generate_profiles_for_batch()`，仅从 `PROFILE_FEATURE_WHITELIST` 确定性计算事实指标并生成新版本；人工标记 `seen/verified/rejected` 或修改标签/摘要/备注时追加 `sku_profile_revisions` 并写入知识记录。

### 3.4 S&OP 与物料齐套引擎 (`services/sop.py`)
- 从 `line_weekly_calendar` 和 `downtime_events` 逐周计算各产线 `可用工时` 与 `有效产能`，按周起始日归属月聚合，对比需求月度汇总生成月度平衡与品类缺口。
- 动态计算 S0（基准）/ S1（L4 加班扩能）/ S2（礼盒装盒外协）/ S3（1 月部分需求延至 2 月）四场景的缺口、负荷、成本增量与 OTD 估算。
- 按 `bom_items` 展开月度/周度物料毛需求，结合 `material_inventory` 按工单交期先后分配现有库存与达期在途库存，实时输出每个工单的齐套状态（`齐套 / 部分齐套 / 缺料`）与缺口明细。

### 3.5 APS 有限产能排产与插单引擎 (`services/aps.py`)
- 读取 `work_orders`、`production_lines`、`changeover_matrix`、`aps_constraints`、`aps_weights`。
- **求解器**：
  - 过滤硬约束：缺料工单进入待排队列（`status=缺料待排`）；冻结期内工单锁定原位。
  - 分别按三策略排程并实时算指标：
    - `方案A（交期优先）`：按交期与优先级排序；
    - `方案B（换线优先）`：同 SKU/同品类聚集排序，最小化换线工时；
    - `方案C（加班扩能）`：启用班后/周日加班工时上限消化超载产线；
    - 并支持按用户自定义滑块权重（交期/换线/成本）即时重排。
- **工单微调**：校验冻结期（拦截）与产线品类兼容性，更新后全链路重算甘特图与 OTD/负荷指标并写审计日志。
- **急单插单 What-if**：输入 `(sku, qty, due_date)` 测算所需工时、目标产线剩余产能、被挤占工单，并生成 W1 拆批 / W2 整单排入 / W3 外协装盒 三备选方案；确认后写入新工单并重排。

### 3.6 执行闭环与审核知识库 (`services/execution.py`, `services/governance.py`)
- 计算报工工单的工时偏差、数量达成率、按 `deviation_causes` 聚合损失工时；支持一键把实测换线/停机偏差反写到 `changeover_matrix`/`downtime_events` 并触发滚动重排。
- 审核待办（`review_todos`）支持 `采纳 / 驳回 / 修正并回写规则`，自动联动更新事件状态或清洗/知识库规则 `KB-*` 并记入 `audit_logs`。

---

## 4. 受控 AI Agent Harness 编排架构 (`backend/app/agent/` & `services/graph.py`, `services/ingestion.py`)

- **`llm_client.py`（统一 LLM 客户端与可视化模型配置）**：支持在前端「配置与画像档案 → AI 模型配置」中可视化配置并测试任意 OpenAI 兼容模型（DeepSeek / 通义千问 / 豆包 / OpenAI / 本地 Ollama），无 Key 时自动降级至本地确定性规则与工具编排。
- **`services/ingestion.py`（AI 异构数据接入 Harness）**：上传任意企业杂乱 CSV / Excel，AI 自动识别目标中台表（`sales_history` / `skus` / `finished_goods_inventory` / `bom_items` / `work_orders`）、语义映射列名、检测日度→周度聚合与单位换算；采用**置信度分层例外审核**（高置信自动折叠、仅高亮低置信列与异常行），确认入库后按表头指纹沉淀 `ingestion_recipes` 配方并自动刷新 SKU 画像。
- **`services/graph.py`（关系型网状数据中台）**：将 `factory ↔ line ↔ sku ↔ profile ↔ bom_item ↔ material ↔ inventory ↔ event ↔ work_order ↔ customer_order` 连接成双向穿透图谱，提供 `query_entity_graph` 与 `query_flexible_metrics`（任意维度聚合 + 动态 `chart_spec`）。
- **`registry.py`（14 个白名单工具 + 禁用守卫）**：涵盖驾驶舱、预测拆解、事件起草、画像与类比品冷启动草案、关系图谱穿透、灵活指标画图、S&OP/齐套、APS/插单、执行报工、审核知识库与 Excel 导出；显式封禁静默写回类高危工具。
- **`orchestrator.py` & `ledger.py`**：执行多轮 Function Calling（或本地降级工具编排），全链路记录 `agent_runs` / `agent_actions` 台账，响应自动携带 **动态 Recharts `chart_spec`、网状影响链 `impact_chain`、白盒依据 `whitebox_evidence` 与人工可确认 `action_draft`**。

---

## 5. REST API 路由概览（统一 `/api/v1` 前缀）

- `GET /health`、`GET /api/v1/meta/context`
- 驾驶舱 / 需求预测 / S&OP / APS / 执行闭环 / 运维审核导出：全链路业务接口
- 可视化模型配置：`GET|PUT /api/v1/config/llm`、`POST /api/v1/config/llm/test`
- AI 异构数据接入 Harness：`GET /api/v1/ingestion/state`、`POST /api/v1/ingestion/preview`、`POST /api/v1/ingestion/commit`
- 关系型网状中台与灵活指标：`GET /api/v1/graph/{entity_type}/{entity_id}`、`GET /api/v1/graph/metrics`
- 画像驱动编排与草案：`GET /api/v1/profiles/{sku_id}/analogs`、`POST /api/v1/profiles/{sku_id}/ai-enrich`、`POST /api/v1/profiles/{sku_id}/scenario-draft`
- 受控 Agent 对话与台账：`POST /api/v1/agent/chat`、`GET /api/v1/agent/runs`
