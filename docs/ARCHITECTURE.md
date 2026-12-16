# 技术架构设计 · MTS 智能产销决策平台（V5.0）

## 1. 总体架构

采用 **前后端分离 + 双引擎统一数据中台（SQLite WAL / PostgreSQL 16）+ L1/L2 分层共享策略中心 + 确定性有限产能排产/沙箱求解引擎 + 受控流式 AI Agent Harness** 架构。面向单厂私有化部署开箱即用，同时兼容多进程容器化 PostgreSQL 16 生产环境。

```mermaid
flowchart TB
  UI["React 18 + TypeScript + Vite + Recharts\n4 页计划主线(总览/预测/库存/排产) + 双层治理与 L1/L2 策略中心 + 统一事件推演沙箱条 + 流式 AI 决策助手"]
  API["FastAPI REST & SSE API (/api/v1/*)\n全量写/删/沙箱接口严格 RBAC (401/403) | 上传魔数守卫 | 异步任务队列 | X-Trace-ID 链路日志"]
  AGENT["可信赖 AI Agent Harness 层\nAgno/OpenAILike 流式编排 + 全量无损工具台账 + 离线 local_fallback 对齐 + 数值/冻结红线验真门 + 溯源徽章"]
  ENG["确定性计算与排程内核\nL1/L2 共享策略联动 | 三段时界与实单冲销 | 效期感知净算与多级防环 BOM | 14 天多工序/多工位 APS & OR-Tools CP-SAT\nV5 人机共驾(单线连轴/并排SKU/多工序重叠/安全库存蓄水池/分批保发) | 统一事件快照沙箱(3方案真求解) | 4 表真 Excel 导出"]
  DB[("双引擎数据中台（SQLite WAL / PostgreSQL 16）\nSSOT 库存与需求 | planning_policies | work_orders & safety_stock_borrows | sandbox_sessions | operation_snapshots | audit_logs")]

  UI -->|HTTP JSON / SSE / XLSX| API
  API --> AGENT
  API --> ENG
  AGENT -->|白名单只读/试算/预览工具| ENG
  ENG <--> DB
  AGENT --> DB
```

---

## 2. 单一真相源（SSOT）与增量迁移底座

通过 `backend/app/db/adapter.py` 屏蔽 SQLite WAL 与 PostgreSQL 16 方言差异，由 `backend/app/db/migrations.py` 中的 `run_migrations` 与运行期幂等守卫 `ensure_v4_schema_columns(conn)` 保障老库无缝平滑升级（杜绝缺列 500）：

1. **L1/L2 共享策略中心 (`planning_policies` / `services/planning_policy.py`)**：
   - **L1 通用制造内核**：三段时界（`demand_time_fence_days` / `planning_time_fence_days` 双向映射 `consumption_window_days`）、车间硬冻结期（`freeze_days`）、订货批量与投放窗（`moq_cases` / `lot_multiple_cases` / `process_scrap_pct` / `wo_release_fence_days`）、多线选线策略（`fastest_delivery` / `lowest_changeover` / `lowest_cost` / `load_balance`）、多工位并发与显式加班口径（`allow_implicit_baseline_overtime` 默认关闭，严守基线正班 `¥0` 加班费）；
   - **L2 食品快消行业配置包**：商超剩余保质期允收红线（`shelf_life_acceptance_ratio = 0.333`）、`FEFO` 效期先出、`DRP` 跨仓优先、多工序质检冷却静置缓冲（`qc_hold_hours_default`）与过敏原 CIP 深度清洗矩阵（`allergen_cip_minutes`）；
   - 修改任意策略自动级联同步 `gov_policies` / `aps_constraints` / `changeover_matrix` / `sku_routings` / `system_kv` 并清空排程缓存，全链路实时联动。
2. **SSOT 库存与供需域**：
   - 全站 6 大模块（经营总览、销售预测、库存健康、14 天智能排产、通知中心、治理中心）及安全库存平衡池统一以 `finished_goods_inventory` / `warehouse_inventory` / `work_orders` / `active_aps_schedule` 为唯一真相源，成品单位 100% 统一为 **「箱」**。
3. **V4/V5 排产与人机共驾扩展列及台账**：
   - `production_lines`：`parallel_stations`、`aux_resource_code`、`continuous_ops`（单线人休机不停 7 天连轴）、`rest_weekday`（`-1` 连轴或 `0..6` 单线错峰轮休日）；
   - `work_orders`：`pinned_start_date`、`pinned_start_hour`（精细班次小时槽）、`is_locked`、`parent_mo_id`、`stage_label`、`order_level`（`FG`/`SFG`）、`station_slot`（同线并发工位）、`overlap_ratio`（前道→后道流水重叠比例）、`ss_borrow_qty`、`ss_replenish_date`、`partial_deliver_qty`、`backorder_qty`、`manual_override_note`；
   - `safety_stock_borrows`：安全库存蓄水池借用与淡日回补工单（`MO-REPL-...`）全周期台账，并完整纳入 `operation_snapshots` 的 `plan_bundle` 快照，支持全量一键 Undo；
   - `sandbox_sessions`：数据库持久化统一事件快照沙箱表（含 `event_meta_json`、`candidates_json`、`active_candidate_id` 与 TTL 回收），支持多进程与 SQLite/PG 部署。

---

## 3. 核心计算与闭环引擎设计

### 3.1 需求共识、效期感知净需求与 BOM 半成品成型 (`services/consensus.py`, `services/forecasting.py`, `services/planning_clocks.py`)
- **三层预测与三段时界冲销**：`当前共识 = 统计基线（只读）+ 白名单因子贡献 + 已采纳人工事件`，结合实单冲销 $GR_t = \max(F_t, O_t)$ 与 15% 慢时钟安全库存死区防抖；
- **效期感知逐期净算与多级 BOM 展开**：自动剔除超商超允收期的临期批次，扣减在库现货、在途与 WIP，经 MOQ/整锅倍数/工艺损耗放大后，产出 **成品建议工单 + 关键半成品建议工单池（`semi_finished_orders`）**，并实时承接 APS 回写的 **`atp_feedback_by_sku`**（预计完工期）。

### 3.2 多工序有限产能 APS 与 V5.0 人机共驾 (`services/aps.py`, `services/aps_closed_loop.py`, `services/aps_cpsat.py`)
- **精细有限产能排程**：支持前道加工 → 质检/冷却静置缓冲 → 灌装/包装多工序串联（`_build_stage_segments` 动态计算三段重叠占比）、单品×产线独立节拍矩阵（修改节拍自动级联重算 `line_weekly_calendar.effective_cap` 与甘特条宽）、D1–D3 硬冻结锁位、KB-010 缺料硬门禁、非对称过敏原 CIP 清洗与 OR-Tools CP-SAT 联合求解；
- **单线独立班制与同线并发**：`_simulate_line` 按产线级 `continuous_ops` / `rest_weekday` 生成每条线独立工作日历，支持同线 `station_slot >= 2` 多 SKU 同日并排且统一累加至当日产线容量上限台账（超载精准告警）；
- **4 表车间执行闭环 + 4 Sheet 真 Excel**：输出 ① 按日×产线×SKU 生产计划指令单、② 工单派工汇总、③ 按工序仓库领料清单（含 `stage_name`）、④ 缺料催料与替代料确认单，支持弹窗内一键启用替代料解锁工单及 `.xlsx` 导出。

### 3.3 统一事件驱动快照沙箱 (`services/sandbox_engine.py`, `services/simulator.py`)
- **全站唯一沙箱轨道**：彻底消除旧版双轨推演与写死常量假 KPI；克隆前主动提交 SQLite 挂起事务防止同连接 `backup()` 自锁；
- **3 套可执行新工单方案 + 全维微调**：突发事件（急单插单、产线停机、原料延迟、大促加量）在隔离快照上真实求解 A/B/C 三套候选方案及逐单 `wo_diff` 与 `conflict_alerts`；支持在沙箱内执行包括 V5 全部动作（单线连轴、并排加 SKU、微调重叠、安全库存借用、分批保发）在内的全维度微调，多步撤销，满意后一键转正生成 `CR-...` 变更单与整包回滚快照。

---

## 4. 受控流式 AI Agent Harness (`backend/app/agent/`)

- **架构分工**：确定性引擎负责 100% 数值算账与排产，AI 专注业务诊断、脏数据排雷（`audit_preschedule_data`）、手工拖拽隐性规律挖掘（`detect_implicit_scheduling_rules`）与沙箱 3 方案预览（`preview_event_sandbox_candidates`）；
- **SSE 流式 + 结构化模板 + 点击溯源**：`POST /api/v1/agent/chat/stream` 实时推送中文查数进度 → 逐段回答 → 场景化结构卡片（结论摘要、指标条、对比表、内联 Recharts 迷你图、可点击跳转高亮源记录的来源徽章、默认折叠的纯中文白盒算式）；
- **离线 `local_fallback` 全口径对齐**：无 API Key 或模型超时降级时，完整读取核心工具顶层与嵌套汇总字段，红灯诊断、库存效期、大盘汇总均与页面真值 100% 一致，零 `0% / 0 单` 失真。

---

## 5. 核心 REST & SSE API 清单（`/api/v1` 前缀）

- **鉴权与上下文**：`POST /api/v1/auth/login`、`POST /api/v1/auth/switch`、`GET /api/v1/auth/me`、`GET /api/v1/meta/context`
- **统一计划策略中心（L1/L2）**：`GET|PUT /api/v1/policies/shared`、`POST /api/v1/policies/apply-template`
- **经营总览与销售预测**：`GET /api/v1/cockpit/overview`、`GET /api/v1/demand/overview`、`GET /api/v1/demand/consensus`、`POST /api/v1/demand/mps/generate-wo`
- **库存健康与 BOM 齐套**：`GET /api/v1/sop/inventory-health`、`GET /api/v1/sop/materials-kitting`、`POST /api/v1/sop/materials/alternate`
- **智能排产（APS）与 V5 人机共驾**：
  - `GET /api/v1/aps/overview?horizon_days=14`、`POST /api/v1/aps/undo`
  - `PUT /api/v1/aps/work-orders/{mo_id}/drag-move`（支持 `target_start_hour`）、`PUT /api/v1/aps/work-orders/{mo_id}/qty-lock`、`POST /api/v1/aps/work-orders/{mo_id}/split`、`POST /api/v1/aps/work-orders/merge`、`DELETE /api/v1/aps/work-orders/{mo_id}`
  - `PUT /api/v1/aps/sku-rates`、`PUT /api/v1/aps/daily-calendar`、`PUT /api/v1/aps/daily-calendar/batch`、`POST /api/v1/aps/lines/backup`
  - **V5 单线连轴/并排/重叠/借库/分批**：
    - `PUT /api/v1/aps/lines/{line_code}/calendar-policy`
    - `POST /api/v1/aps/lines/{line_code}/parallel-add`
    - `PUT /api/v1/aps/work-orders/{mo_id}/overlap`
    - `GET /api/v1/aps/safety-stock-balance`、`POST /api/v1/aps/safety-stock-balance/apply`
    - `POST /api/v1/aps/work-orders/{mo_id}/partial-delivery`
  - **4 表车间计划单与导出**：`GET /api/v1/aps/dispatch-sheet`、`GET /api/v1/aps/dispatch-sheet/export`
- **统一事件快照沙箱**：`POST /api/v1/sandbox/start`、`POST /api/v1/sandbox/event`、`POST /api/v1/sandbox/{id}/select-candidate`、`POST /api/v1/sandbox/{id}/op`、`POST /api/v1/sandbox/{id}/undo`、`POST /api/v1/sandbox/{id}/commit`、`DELETE /api/v1/sandbox/{id}`
- **AI 助手与治理运维**：`POST /api/v1/agent/chat`、`POST /api/v1/agent/chat/stream`、`GET /api/v1/governance/center`、`POST /api/v1/ops/snapshots/{id}/rollback`
