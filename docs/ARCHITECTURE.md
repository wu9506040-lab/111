# 技术架构设计 · MTS 智能产销决策平台（Wave 57 收官架构基线）

## 1. 总体架构

采用 **前后端分离 + 严格四层后端分层（`L0 core → L1 db.repositories → L2/L3 services → api/routers`）+ 双引擎统一数据中台（SQLite WAL / PostgreSQL 16）+ L0/L1/L2 分层共享策略中心 + 确定性有限产能排产/沙箱求解引擎 + 受控流式 AI Agent Harness** 架构。面向单厂私有化部署开箱即用，同时兼容多进程容器化 PostgreSQL 16 生产环境（演示企业：**东莞鼎峰食品有限公司**，3 工厂 `DG / FS / SZ`、12 产线 `L1–L12`、统一 `12h/天` 班制 `08:00–20:00`、`peak_prebuild_weeks = 6`）。

```mermaid
flowchart TB
  UI["React 18 + TypeScript + Vite + Recharts\n9 个页面 + 81 个模块化组件 (顶层组件全量 <850 行) | 0 any / 0 未匹配 API 契约 | 多因子事件篮子沙箱 + 流式 AI 助手"]
  API["FastAPI REST & SSE API (/api/v1/*)\n22 个领域路由 + 4 schema 模块 (全量 ≤548 行) | 100% 写接口 RBAC (401/403) | 0 重复路由 | X-Trace-ID 链路日志"]
  AGENT["受控 AI Agent Harness 层 (backend/app/agent/)\n流式编排 + 白名单无损工具台账 + 离线 local_fallback 对齐 + 数值/冻结红线验真门 + 溯源徽章"]
  ENG["L2/L3 确定性计算与排程内核 (backend/app/services/, 114 模块, 全量 <1,800 行)\n纯计算核拆解: aps_solver_kernel / sop_drp_workbench / forecasting_models / demand_mrp_engine / aps_dispatch_sheet / aps_downtime\nL0/L1/L2 共享策略 | 三段时界与实单冲销 | 效期感知净算与多级防环 BOM | 14 天多工序 APS & CP-SAT | 隔离快照沙箱"]
  REPO["L1 单写者仓储层 (backend/app/db/repositories/, 11 仓储)\n0 多写者表 | 统一事务边界与 SQL 方言隔离"]
  CORE["L0 核心基础设施层 (backend/app/core/, 5 模块)\nhooks / ledger / llm_client / embeddings / utils"]
  DB[("双引擎数据中台（SQLite WAL / PostgreSQL 16）\nSSOT 库存与需求 | planning_policies | work_orders & safety_stock_borrows | sandbox_sessions | operation_snapshots | audit_logs")]

  UI -->|HTTP JSON / SSE / XLSX| API
  API --> AGENT
  API --> ENG
  AGENT -->|白名单只读/试算/预览工具| ENG
  ENG --> REPO
  ENG --> CORE
  REPO --> CORE
  REPO <--> DB
  AGENT --> REPO
```

---

## 2. 严格四层架构与自动化工程棘轮守卫（Wave 0–57）

为防止长期演进中的架构腐化、巨石膨胀与前后端契约漂移，仓库在 `backend/tests/` 与 `backend/tests/baselines/` 固化了 **8 组自动化架构与工程棘轮守卫**（CI / 本地 `pytest` 自动强制校验）：

1. **四层单向依赖 DAG 守卫（`test_v14_2_wp14_architecture_guard.py`）**：
   - 强制层级顺序：`L0 core` → `L1 db.repositories` → `L2/L3 services` → `api/routers`；
   - 严禁任何向上反向导入（如 `repositories` 导入 `services` 或 `core` 导入 `db`），严禁任何 `A <-> B` 循环依赖。
2. **Wave 0 / Wave 16 后端纯净度三棘轮（`wave0_ratchet_baseline.json`）**：
   - **单写者表归属**：全库 `0` 张多写者表（已从 59 张收敛至 11 个领域仓储单点写入）；
   - **业务常量零硬编码**：`company_name`、`base_date_literal`、`factory_codes`、`sku_100x`、`food_categories` 全部 `0` 命中（`line_codes` 仅允许 `enterprise_kb_bridge.py` 中 21 处知识库权威分级 `L1~L4`，生产产线编码硬编码为 `0`）；
   - **确定性与异常显式化**：12 个核心计划服务（`aps.py`、`aps_cpsat.py`、`aps_solver.py`、`consensus.py`、`forecasting.py`、`sop.py`、`mrp_engine.py`、`inventory_truth.py`、`lot_lifecycle.py`、`safety_stock_engine.py`、`cockpit.py`、`ingestion.py`）保持 `0` 墙钟调用、`0` `random` 调用、`0` 静默 `except`。
3. **Wave 17–56 前端工程与契约棘轮（`wave17_frontend_ratchet_baseline.json`）**：
   - `frontend/src` 严格 `0` 处 `: any` / `as any` / `<any>`，`0` 处未匹配后端路由的前端 API 调用；
   - 新建页面上限 `≤ 1,200` 行，新建组件上限 `≤ 900` 行；9 个页面中 8 个 `< 2,000` 行（`ApsPage.tsx` 2,968、`DemandPage.tsx` 1,985、`ConfigCenterPage.tsx` 1,950、`CockpitPage.tsx` 1,843、`SopPage.tsx` 1,649、`InventoryKittingPage.tsx` 1,396），全部 10 个受控顶层组件 `< 850` 行（`GlobalSimBar.tsx` 835、`AutonomyBranchPanel.tsx` 795、`AiSidebar.tsx` 783、`ApsEnterpriseConstraintsPanel.tsx` 760、`ApsInterventionModals.tsx` 14 行 barrel）。
4. **Wave 23–50 后端 API 安全与路由体积棘轮（`test_wave23_backend_api_security_and_router_ratchet.py`）**：
   - 22 个按域拆分的路由模块（辅以 4 个 `*_schemas.py` 模型模块）全部收敛至 `≤ 548` 行（上限 `≤ 650` 行）；
   - 100% 写接口强制挂载 `Depends(require_roles(...))`（未认证 `401`、越权 `403`），全局 `0` 重复路径注册。
5. **Wave 24–53 后端服务体积棘轮（`wave24_backend_service_ratchet_baseline.json`）**：
   - 新建服务模块上限 `≤ 1,800` 行，全站 114 个服务模块已 100% 收敛至 `< 1,800` 行且只降不升；
   - 当前最大模块：`cockpit.py`（1,780 行）、`sandbox_engine.py`（1,765 行）、`aps.py`（1,754 行）、`weather.py`（1,734 行）、`food_factory_seed.py`（1,729 行）。
6. **Wave 34 零硬编码齐套兜底守卫（`test_wave34_no_hardcoded_kitting_fallback.py`）**：严禁缺省/异常分支硬编码 `'齐套'`。
7. **Wave 35 全后端零静默异常守卫（`test_wave35_no_silent_except_pass.py`）**：全后端 `0` 处静默 `except: pass` 吞异常。
8. **Wave 36 前端 SSOT 红线守卫（`test_wave36_frontend_ssot_redlines.py`）**：严禁前端伪造 `on_hand` 库存兜底或脏口径毛利改名。

---

## 3. 单一真相源（SSOT）与增量迁移底座

通过 `backend/app/db/adapter.py` 屏蔽 SQLite WAL 与 PostgreSQL 16 方言差异，由 `backend/app/db/migrations.py` 中的 `run_migrations` 与运行期幂等守卫保障老库平滑升级（杜绝缺列 500）：

1. **L0/L1/L2 共享策略中心 (`planning_policies` / `services/planning_policy.py`)**：
   - **L0 企业工作流与交互治理**：`aps_edit_mode`（只读保护/沙箱为主/敏捷直改）、`sandbox_auto_navigate_aps`、`enable_ss_borrow_pool`、`warehouse_mode`、`primary_unit`；
   - **L1 通用制造内核**：三段时界（`demand_time_fence_days` / `planning_time_fence_days` 双向映射 `consumption_window_days`）、可配置车间冻结策略（`freeze_mode` / `freeze_days` / `allow_freeze_gap_insert`）、订货批量与投放窗（`moq_cases` / `lot_multiple_cases` / `process_scrap_pct` / `wo_release_fence_days`）、多线选线策略、多工位并发与显式加班口径（`allow_implicit_baseline_overtime` 默认关闭）；
   - **L2 可插拔行业特性包**：效期控制开关（`enable_shelf_life_control`）、分渠道允收红线（KA/电商/特通）、`FEFO` 效期先出、`DRP` 跨仓优先、多工序质检静置缓冲（`qc_hold_hours_default`）与换产/CIP 清洗模式（`changeover_mode` / `allergen_cip_minutes`）；内置 5 套跨行业开箱模板，修改任意策略自动级联同步镜像表并清空排程缓存。
2. **SSOT 库存与供需域**：
   - 全站所有计划与监控模块统一以 `finished_goods_inventory` / `warehouse_inventory` / `work_orders` / `active_aps_schedule` 为唯一真相源，成品单位 100% 统一为 **「箱」**，PAB 守恒误差为 `0.0`，`/inventory` 与 `/api/v1/sop/materials-v3` 1:1 对齐。
3. **排产、人机共驾与沙箱扩展台账**：
   - `production_lines`：`parallel_stations`、`aux_resource_code`、`continuous_ops`、`rest_weekday`；
   - `work_orders`：`pinned_start_date`、`pinned_start_hour`、`is_locked`、`parent_mo_id`、`stage_label`、`order_level`（`FG`/`SFG`）、`station_slot`、`overlap_ratio`、`ss_borrow_qty`、`ss_replenish_date`、`partial_deliver_qty`、`backorder_qty`、`material_eta_date`、`manual_override_note`；
   - `downtime_events`：严格三态设备事件（`PM` 计划检修 / `BD` 今日突发故障 / `PdM` 预测预警）与降速运行比例 `degraded_speed_pct`；
   - `safety_stock_borrows`、`sandbox_sessions`、`operation_snapshots`、`audit_logs` 完整纳入快照与审计闭环。

---

## 4. 核心计算与闭环引擎设计

### 4.1 需求共识、预测模型与效期感知净需求 (`services/consensus.py`, `services/demand_mrp_engine.py`, `services/forecasting.py`, `services/forecasting_models.py`, `services/planning_clocks.py`)
- **三层预测与三段时界冲销**：`当前共识 = 统计基线（只读）+ 季节/因子修正 + 已确认活动 + 人工调整 − 促后透支`，结合实单冲销 $GR_t = \max(F_t, O_t)$ 与 15% 慢时钟安全库存死区防抖；`forecasting_models.py` 封装多模型回测与时间序列核心算法；
- **效期感知逐期净算与多级 BOM 展开（`demand_mrp_engine.py`）**：自动剔除超渠道允收期的临期批次，扣减在库现货、在途与 WIP，经 MOQ/整锅倍数/工艺损耗放大后，产出 **成品建议工单 + 关键半成品建议工单池（`semi_finished_orders`）**，并承接 APS 回写的 `atp_feedback_by_sku`。

### 4.2 库存健康、DRP 工作台与齐套引擎 (`services/sop.py`, `services/sop_drp_workbench.py`, `services/inventory_truth.py`, `services/mrp_engine.py`)
- **8 周真实 PAB 滚算与分渠道效期分级**：按真实周预测、排产产出与在途到货逐周滚算库存轨迹与首次断货拐点，严格保持 PAB 守恒误差 `0.0`；
- **DRP 跨仓调拨与多级防环 BOM 齐套（`sop_drp_workbench.py`）**：支持整托/MOQ 补产、同线路多品拼车（TLB）、已审批替代料切换及放宽安全垫解锁，与 `/api/v1/sop/materials-v3` 唯一口径对齐。

### 4.3 多工序有限产能 APS 与人机共驾 (`services/aps.py`, `services/aps_solver_kernel.py`, `services/aps_closed_loop.py`, `services/aps_dispatch_sheet.py`, `services/aps_downtime.py`, `services/aps_cpsat.py`)
- **纯计算求解核（`aps_solver_kernel.py`）**：两阶段槽位日历 + 空档自动回填、前道→质检静置→包装三段流水重叠、单品×产线独立节拍矩阵、可配置冻结策略、KB-010 缺料硬门禁、早于原料 ETA 拖拽硬拦截、非对称过敏原 CIP 清洗与 OR-Tools CP-SAT 联合求解；
- **三态设备生命周期（`aps_downtime.py`）**：支持 `PM` 改期/取消、`BD` 提前修好/延长 ETTR/带病降速、`PdM` 转 PM 或降速扛急单；
- **4 表车间执行闭环 + 4 Sheet 真 Excel（`aps_dispatch_sheet.py`）**：输出生产计划指令单、工单派工汇总、按工序仓库领料清单、缺料催料与替代料确认单，支持 `.xlsx` 导出。

### 4.4 统一事件快照沙箱与多因子事件篮子 (`services/sandbox_engine.py`, `services/simulator.py`, `services/external_signals.py`)
- **全站唯一隔离沙箱轨道**：克隆库执行真实确定性预测与 APS 求解，支持外部行业情报 + 天气信号 + 手输事件组合推演，输出「正式基线 vs 组合推演」对比、逐条因子归因、`wo_diff` 与 `conflict_alerts`；支持多步撤销，转正后生成 `CR-...` 变更单与整包回滚快照。

---

## 5. 受控流式 AI Agent Harness (`backend/app/agent/`)

- **架构分工**：确定性引擎负责 100% 数值算账与排产，AI 专注业务诊断、脏数据排雷（`audit_preschedule_data`）、手工拖拽隐性规律挖掘（`detect_implicit_scheduling_rules`）、单品 360 溯源（`query_sku_360`）与沙箱方案预览；
- **SSE 流式 + 结构化模板 + 点击溯源**：`POST /api/v1/agent/chat/stream` 实时推送中文查数进度 → 逐段回答 → 结构化卡片与点击直达的来源徽章；
- **离线 `local_fallback` 全口径对齐**：无 API Key 或模型超时降级时，完整读取确定性工具真实字段，与页面真值 100% 一致，严格拦截写操作与冻结区篡改。

---

## 6. 模块化 REST & SSE API 清单（`/api/v1` 前缀）

后端 API 按业务域拆分为 **22 个独立路由模块**（辅以 4 个 `*_schemas.py` 请求模型模块，位于 `backend/app/api/routers/`，全量 `≤ 548` 行，共享依赖在 `_common.py`）：`agent`、`aps_calendar`、`aps_constraints`、`aps_core`、`aps_ops`、`autonomy`、`cleaning_factors`、`cockpit`、`config_center`、`config_core`、`connectors_jobs`、`decisions`、`demand`、`demand_events`、`enterprise`、`governance`、`inventory`、`master_data`、`profiles_ingestion`、`sandbox`、`simulation`、`sop`。

核心代表接口：
- **鉴权与上下文（`enterprise` / `config_core`）**：`POST /api/v1/auth/login`、`POST /api/v1/auth/switch`、`GET /api/v1/auth/me`、`GET /api/v1/meta/context`
- **统一计划策略中心（`config_core` / `config_center`）**：`GET|PUT /api/v1/policies/shared`、`POST /api/v1/policies/apply-template`
- **经营总览与销售预测（`cockpit` / `demand` / `demand_events`）**：`GET /api/v1/cockpit/overview`、`GET /api/v1/demand/overview`、`GET /api/v1/demand/consensus`、`POST /api/v1/demand/mps/generate-wo`
- **库存健康与 BOM 齐套（`sop` / `inventory`）**：`GET /api/v1/sop/inventory-health`、`GET /api/v1/sop/materials-v3`、`POST /api/v1/sop/alternates/{material_id}/toggle`、`PUT /api/v1/sop/safety-stock`
- **智能排产 APS 与人机共驾（`aps_core` / `aps_ops` / `aps_calendar` / `aps_constraints`）**：
  - `GET /api/v1/aps/overview?horizon_days=14`、`POST /api/v1/aps/recompute`、`POST /api/v1/aps/optimize-sequence`、`POST /api/v1/aps/undo`
  - `PUT /api/v1/aps/work-orders/{mo_id}/drag-move`、`PUT /api/v1/aps/work-orders/{mo_id}/qty-lock`、`POST /api/v1/aps/work-orders/{mo_id}/split`、`POST /api/v1/aps/work-orders/merge`、`DELETE /api/v1/aps/work-orders/{mo_id}`
  - `PUT /api/v1/aps/lines/{line_code}/calendar-policy`、`POST /api/v1/aps/lines/{line_code}/parallel-add`、`PUT /api/v1/aps/work-orders/{mo_id}/overlap`、`GET|POST /api/v1/aps/safety-stock-balance(/apply)`、`POST /api/v1/aps/work-orders/{mo_id}/partial-delivery`、`POST /api/v1/aps/downtime/{id}/lifecycle`
  - `GET /api/v1/aps/dispatch-sheet`、`GET /api/v1/aps/dispatch-sheet/export`
- **统一事件快照沙箱与推演（`sandbox` / `simulation`）**：`POST /api/v1/sandbox/start`、`POST /api/v1/sandbox/event`、`POST /api/v1/sandbox/{id}/select-candidate`、`POST /api/v1/sandbox/{id}/op`、`POST /api/v1/sandbox/{id}/undo`、`POST /api/v1/sandbox/{id}/commit`、`DELETE /api/v1/sandbox/{id}`
- **AI 助手、治理与连接器（`agent` / `governance` / `connectors_jobs`）**：`POST /api/v1/agent/chat`、`POST /api/v1/agent/chat/stream`、`GET /api/v1/governance/center`、`POST /api/v1/ops/snapshots/{id}/rollback`
