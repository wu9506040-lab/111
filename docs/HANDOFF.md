# MTS 智能产销决策平台 — 研发交接日志（HANDOFF）

> 唯一主干分支：`main`（`https://github.com/wu9506040-lab/111.git`）  
> 演示企业：`东莞鼎峰食品有限公司`（食品快消行业，3 工厂 `DG / FS / SZ`，12 条产线 `L1–L12`，统一 `12h/天` 班制 `08:00–20:00`，`peak_prebuild_weeks = 6`）

---

## 2026-12-29 · Wave 58–61 200 点深度审计四阶段全闭环（`9787886` → `7a64b1d`）

- **权威基线**：`origin/main` **`7a64b1d`**（`7a64b1db8fad834a1ea3b403a80472d2931d1d01`），200/200 项深度审计全部闭环并附 4 组永久防回归门禁。
- **四阶段提交链与核心交付**：
  1. **Wave 58 · Phase 1（`9787886`，17 项 P0 紧急止血）**：
     - 全仓禁裸 `PRAGMA table_info` / `PRAGMA query_only`，统一收口至 [adapter.py](file:///e:/new/backend/app/db/adapter.py) 兼容 PostgreSQL 16 `dict_row`；`consensus.py` 禁止运行期 `ALTER TABLE sop_consensus`；
     - MRP QMS 质量隔离校验故障关闭（fail-closed，异常返回 `待QMS复核`，严禁静默放行齐套）；
     - 迁移禁写 `local-auth`，全环境永久禁用 `local-auth` 弱口令后门；下线无过期 4 段旧令牌，改密/登出/禁用即时递增 `token_version` 吊销旧令牌；
     - 全局 `/api/v1` 读鉴权门禁（`AUTH_ENFORCE_READ=1` / 生产态匿名 GET 返 `401`）；外部知识库桥接器 SSRF 防火墙与禁重定向；全量写路由禁采信请求体 `actor`；SQLite 分布式锁原子条件 UPSERT 且 fail-closed；
     - 前端安全红线：禁全局快照兜底回滚、禁 `canAct` 空角色提权、禁硬注入 `/governance`、禁硬编码 `张厂长`。
     - 永久门禁：[test_wave58_phase1_p0_security_and_pg16_gate.py](file:///e:/new/backend/tests/test_wave58_phase1_p0_security_and_pg16_gate.py)
  2. **Wave 59 · Phase 2（`da4c8c9`，69 项 P1 核心加固）**：
     - PG16 `STRING_AGG` 嵌套括号转译与安全 SQL 语句拆分器（兼容引号/注释/`$$`）；`tenant_context` 租户隔离缓存键；移除读接口偷写库（`cockpit.py`）；`capacity.py` 缺省 `peak_prebuild_weeks` 对齐 SSOT `6`；
     - 清理死角色 `"计划主管"`；Agent 工具 ACL 在空角色下 fail-closed；64 位十六进制 HMAC 令牌；Excel/CSV 导出公式注入中和；SSRF 永远阻断云元数据 IP；`validate_upload_bytes` 拒收无扩展名文件；生产启动强制强随机 `PLATFORM_SECRET_KEY`（`>=32` 位）与脱敏 `/health`；`docker-compose.prod.yml` 移除 `ALLOW_DEMO_ROLE_SWITCH` 并强制密匙；
     - 抽离 [card_builders.py](file:///e:/new/backend/app/agent/card_builders.py)，`orchestrator.py` 收敛至 `< 2,000` 行；
     - 前端韧性与性能：`ErrorBoundary key={pathname}`、`apiStream` + `AbortController`、`_cacheEpoch` / `invalidateMutatedCache`、`downloadExportFile`、`ApsGanttSwimlanes` memo 与 `jobsByLine` 预索引、`apsPointerDrag` `trackRectCache`、弹窗 `role="dialog"` / `aria-modal` / `Escape` 与公共 `fmtNum` 去重。
     - 永久门禁：[test_wave59_phase2_p1_hardening_gate.py](file:///e:/new/backend/tests/test_wave59_phase2_p1_hardening_gate.py)
  3. **Wave 60 · Phase 3（`865c38f`，97 项 P2 架构消债与 UX 加固）**：
     - `adapter.safe_ident` 严格标识符白名单校验、`close_all_pools` 优雅关闭连接池、`_WAL_INITIALIZED_DBS` 缓存；UUID 快照 ID + `snapshot_codec.py` gzip 压缩编解码；非食品行业包中性空非对称换线默认值；`master_repo` 切换 `safe_execute_optional`；
     - HTTP 安全响应头（`X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy`）、非法 `X-Request-ID` 清洗重生成、Prometheus `/metrics`（`smfg_http_requests_total`）、RFC 5987 `Content-Disposition` 消毒与幂等辅助函数；
     - 线程安全 LLM 熔断锁与 Hooks 锁；`<untrusted_data>` 大小写无关标签中和；`embeddings.py` 以 `blake2b` 替代 `md5`；非 root `Dockerfile`（UID `10001`、优雅关机）与 `docker-compose.prod.yml` 资源/日志/内网隔离；
     - 前端体验与无障碍：CSV 前导空白公式中和与延迟释放 ObjectURL、共享 `utils/lineCode.ts` (`compareLineCode`)、Toast 定时器清理、401 `smfg:auth-expired` 自动登出、`ModalShell` 焦点陷阱、`SlideDrawer` 引用计数堆叠、`AiSidebar` 多行 SSE 与稳定 `sendQuestionRef`、`ApsGanttTrackBlocks` memo 与键盘无障碍、统一 `--z-*` 层级 Token。
     - 永久门禁：[test_wave60_phase3_p2_architecture_and_ux_gate.py](file:///e:/new/backend/tests/test_wave60_phase3_p2_architecture_and_ux_gate.py)
  4. **Wave 61 · Phase 4（`7a64b1d`，17 项 P3 精细化收尾与多行业产品化）**：
     - 统一 UTC+8 `adapter.cn_today()`（清零 `connection.py` 裸 `date.today()`）；`lot_lifecycle.py` 复用 SSOT `get_as_of_date_obj`；`translate_sql_for_pg` 仅在 `ALTER TABLE` 改写 `ADD COLUMN IF NOT EXISTS` 与 `ON CONFLICT DO NOTHING`；`_FAST_META` 升级 `OrderedDict` LRU 淘汰；移除 `migrations.py` 魔法值 `0.38` 毛利率启发式；
     - 强化密码策略（禁复用原密码、生产态 `>=10` 位 + 字母数字 + 弱口令黑名单）；末位活跃「管理层」保护与禁停用自身账号；RBAC 审计写失败 warning 日志与 `_AUDIT_WRITE_FAILURES` 计数；`agno_harness._sanitize_context` 默认清理非显式 `sku_id`；
     - 新增 AI 公共红线单一权威模板 [prompt_ssot.py](file:///e:/new/backend/app/agent/prompt_ssot.py)（`orchestrator.py` 与 `agno_harness.py` 共用，禁止分叉）；
     - 前端全面多行业产品化去硬编码：`AiSidebar` 去除「六仓 / 12 条产线」、`ApsPage` 去除食品 `famOrder`、`ApsFoodEconDrawer` 接入 `useTerminology`、`ApsEnterpriseConstraintsPanel` 与 `globalSimHelpers` 接入动态 `useUnitConfig` / `baseUom`、`CtpEvaluatorModal` / `ApsCapacityModals` 移除硬编码演示 ID、`OnboardingWizardPage` 切换 `useAsOfDate()`。
     - 永久门禁：[test_wave61_phase4_p3_final_polish_gate.py](file:///e:/new/backend/tests/test_wave61_phase4_p3_final_polish_gate.py)
- **最新基线规模与验证结果（`7a64b1d`）**：
  - 后端：**116** 个服务模块全量 `< 1,800` 行、**28** 个路由/Schema 模块全量 `≤ 549` 行、**61** 个测试文件 / **299 passed, 0 failed, 0 errors**。
  - 前端：**93** 个 `.tsx` 文件（9 页面 + 模块化组件）、`0` `: any` / `as any` / `<any>`、`npx tsc --noEmit && npm run build` 0 报错（**743 modules**）。

---

## 2026-12-28 · Wave 0–27 全栈工程治理、模块解耦与自动化架构棘轮闭环（`66b9962` → `c78333f`）

- **完成阶段**：在 V7–V15 业务主闭环基础上，沿主干 `main` 连续完成 **27 个工程治理波次（Wave 0–27）**，建立覆盖后端分层、单写者数据访问、常量配置化、确定性内核、前端契约与体积、后端 API RBAC 安全与服务模块解耦的全栈自动化棘轮体系。
- **核心里程碑清单**：
  1. **Wave 0–16（`66b9962`）：后端四层架构与三项技术债清零**：
     - 收敛 11 个单写者领域仓储（`backend/app/db/repositories/`），全库多写者表从 59 降至 **`0`**；
     - 清零全部 `company_name` / `base_date_literal` / `factory_codes` / `sku_100x` / `food_categories` 与产线硬编码（`wave0_ratchet_baseline.json`，仅保留知识库权威分级 `L1~L4`）；
     - 12 个核心计划服务实现 `0` 墙钟调用、`0` `random` 调用、`0` 静默 `except`；四层单向依赖守卫（`L0 core → L1 db.repositories → L2/L3 services → api`）零反向导入、零循环依赖。
  2. **Wave 17–22（`0f26563` → `fa725b8`）：前端零 404 契约与大页面/大组件系统性拆分**：
     - 修复 `CtpEvaluatorModal`、`AiSidebar`、`ApsPage` 等 4 处前端失效 API 契约，引入 `test_wave17_frontend_engineering_ratchet.py` + `wave17_frontend_ratchet_baseline.json`（`0` `: any`/`as any`/`<any>`、`0` 未匹配 API 契约、新建页面 `≤ 1,200` 行、新建组件 `≤ 900` 行）；
     - 完成 6 个核心页面/巨石组件瘦身：`ApsPage.tsx`（5,311 → 4,197）、`DemandPage.tsx`（3,207 → 2,709）、`CockpitPage.tsx`（2,608 → 2,024）、`ConfigCenterPage.tsx`（2,526 → 1,950）、`SopPage.tsx`（2,061 → 1,649）、`ApsInterventionModals.tsx`（2,069 → 14 行 barrel）、`GlobalSimBar.tsx`（2,035 → 1,584）。
  3. **Wave 23（`2ea745a`）：后端 API 安全守卫与 22 域路由模块化**：
     - 拆分 `enterprise.py`（1,190 → 488）为 `enterprise.py` + `connectors_jobs.py`（415）+ `simulation.py`（332）；
     - 新增 `test_wave23_backend_api_security_and_router_ratchet.py`：全量写接口 100% 强制 `Depends(require_roles(...))`、0 重复路由、22 个领域路由全部 `≤ 650` 行。
  4. **Wave 24–27（`7eeefa3` → `c78333f`）：后端核心服务纯计算抽离与体积棘轮**：
     - 新增 `test_wave24_backend_service_size_ratchet.py` + `wave24_backend_service_ratchet_baseline.json`（新建服务 `≤ 1,800` 行）；
     - 陆续抽离 6 个纯计算/领域子模块：`aps_solver_kernel.py`（1,721）、`sop_drp_workbench.py`（1,207）、`forecasting_models.py`（1,077）、`demand_mrp_engine.py`（1,062）、`aps_dispatch_sheet.py`（510）、`aps_downtime.py`（382）；
     - 存量巨石服务同步瘦身：`aps.py`（5,398 → 3,714）、`sop.py`（4,359 → 3,249）、`aps_closed_loop.py`（3,219 → 2,895）、`forecasting.py`（→ 2,464）、`consensus.py`（2,994 → 1,979）。
- **验证结果**：后端全量回归 **269 passed, 0 failed**（54 个测试文件，含全部 6 组架构/安全/体积棘轮守卫）；前端 `npm run build` 0 报错、`0` `any`、`0` 未匹配 API 契约。

---

## 2026-12-16 · V6.2 全站图表物理层级、零断程连续性、真实 APS/库存曲线与交互图例重构

- **完成阶段**：针对经营总览产销平衡图出现的「设计最大产能反而低于有效产能倒挂」「W50 悬空断程」「悬停双绿点与区间带重影圆点」开展举一反 100 跨页排查，一次性修复全站 4 页图表数据链路与视觉呈现缺陷。
- **核心修复清单**：
  1. **产能物理层级硬守恒与脏节拍清洗（[cockpit.py](file:///e:/new/backend/app/services/cockpit.py)、[aps_closed_loop.py](file:///e:/new/backend/app/services/aps_closed_loop.py)）**：清洗历史遗留 `L2` 异常超高节拍（`eff_factor > 2.2`）导致的 `effective_cap > theoretical_cap` 倒挂，并在调节 SKU 节拍与单日/批量双三班写入口强制守恒 `theoretical_cap ≥ effective_cap × 1.15`，确保全窗口任意周严格满足 **`设计最大产能 ≥ 有效产能 ≥ 计划产出`**。
  2. **12 周全曲线零断程 + 真实 APS 产出与库存滚算（[cockpit.py](file:///e:/new/backend/app/services/cockpit.py)、[CockpitPage.tsx](file:///e:/new/frontend/src/pages/CockpitPage.tsx)、[DemandPage.tsx](file:///e:/new/frontend/src/pages/DemandPage.tsx)）**：
     - 补齐 `W46–W49` 历史有效/设计产能基准与安全库存线，并将 `P10–P90` 置信带从 `W49` 丝滑展开，彻底消灭 `W50` 悬空断程；
     - `W50–W51`「计划产出」改为直连内存实时 `active_aps["items"]`（告别查空表 `active_aps_schedule` 退化），远期 `W52+` 按 RCCP 扣减瓶颈缺口核算；库存走势改为真实逐周供需与在途滚算，彻底消灭 7 周死水平线；修复经营总览按「月」切换跨历史/预测混合月丢数。
  3. **消灭双绿点与区间带重影 + 全站交互图例（[CockpitPage.tsx](file:///e:/new/frontend/src/pages/CockpitPage.tsx)、[DemandPage.tsx](file:///e:/new/frontend/src/pages/DemandPage.tsx)、[SopPage.tsx](file:///e:/new/frontend/src/pages/SopPage.tsx)、[app.css](file:///e:/new/frontend/src/styles/app.css)）**：
     - 全站区间带 `<Area>` 统一配置 `activeDot={false}` 彻底消除悬停双鬼影圆点；`设计最大产能` 改用灰蓝虚线 `#64748b` 与绿色「全厂产能富余」彻底解耦；Tooltip 统一正负语义（`全厂产能富余 +X` / `全厂产能缺口 -X`）并与展示数值严格自洽，附带「瓶颈产线结构性缺口」；
     - 经营总览与销售预测图例升级为**可点击显隐的交互式图例**；库存健康 8 周水位图新增首次断货拐点标注（`ReferenceDot`）。
- **验证结果**：`test_v62_chart_capacity_physics_continuity_and_real_aps_inventory_curve` + SSOT 对账全绿（后端总计 **110 passed**），`npm.cmd run build` 0 报错、`0` 类型逃逸，Playwright `1440×900` 悬停截图实机验证 0 倒挂、0 断程、0 鬼影圆点、0 报错。

---

## 2026-12-16 · V6.1 真实工厂 APS 底层引擎大重构（两阶段槽位回填 + 真实因果归因 + 产品化冻结策略 + PM/BD/PdM 设备三态生命周期 + 全局单例悬浮总线）

- **完成阶段**：基于对 SAP PP/DS、Asprova、Siemens Opcenter APS 与 MES/Andon/CMMS 的真实工业调研，彻底重构 APS 求解器游标逻辑、根因归因、车间冻结治理、设备停机三态语义与全站悬浮窗交互。

### 1. 五大底层重构交付清单
1. **两阶段槽位日历 + 空档自动回填求解引擎（[aps.py](file:///e:/new/backend/app/services/aps.py)）**：
   - 新增 `_snap_to_open_slot` 与两阶段求解队列：Stage 1 优先锚定冻结工单与人工拖拽固定（`pinned_start_date`）工单并占位，Stage 2 将其余未固定灵活工单按真实交期顺序自动回填至最早可用空档（跳过被占区间与停机窗，且不横穿停机/固定块）；
   - 彻底解决「把 `MO-2612-W201` 拖到 `12-12` 后，单向游标跳过 `12-10`/`12-11` 空档并把 `MO-2612-003 (4.8h, 交期 12-13)` 硬挤到 `12-14/12-15` 变红」的历史底层缺陷；同步清理排序键混用 `pinned_start_date` 与 `due_date` 的问题。
2. **真实因果根因归因引擎（[aps.py](file:///e:/new/backend/app/services/aps.py)）**：
   - 重写异常工单 `root_cause_type` / `root_cause_detail` 归因逻辑：核查停机日至开工日之间是否存在大段空置产能日，精准区分 **「设备故障/检修顺延」**、**「人工指定排期/前序挤占」**、**「产线轮休/周末停线跨期」** 与 **「产能超载/交期冲突」**，杜绝把无关的未来检修或人工挤占错怪给设备故障。
3. **产品化车间冻结策略（[planning_policy.py](file:///e:/new/backend/app/services/planning_policy.py)、[aps_closed_loop.py](file:///e:/new/backend/app/services/aps_closed_loop.py)、[SharedPolicyPanel.tsx](file:///e:/new/frontend/src/components/SharedPolicyPanel.tsx)、[ApsPage.tsx](file:///e:/new/frontend/src/pages/ApsPage.tsx)）**：
   - 打破写死 3 天日历冻结，L1 策略中心新增可配置 `freeze_mode`（`hybrid` 混合冻结 / `fixed_days` 固定日历天数 0–7 天 / `order_status` 按工单执行状态冻结）与 `allow_freeze_gap_insert`（允许向冻结期空闲产能槽插单），经 `/meta/context` 与 `/aps/overview` 全站联动并在排产页顶栏实时展示。
4. **严格三态设备事件语义（`PM` 计划检修 / `BD` 今日突发故障 / `PdM` 预测隐患预警）与全生命周期（[migrations.py](file:///e:/new/backend/app/db/migrations.py)、[aps.py](file:///e:/new/backend/app/services/aps.py)、[aps_closed_loop.py](file:///e:/new/backend/app/services/aps_closed_loop.py)、[sandbox_engine.py](file:///e:/new/backend/app/services/sandbox_engine.py)、[routes.py](file:///e:/new/backend/app/api/routes.py)、[ApsInterventionModals.tsx](file:///e:/new/frontend/src/components/ApsInterventionModals.tsx)、[ApsPage.tsx](file:///e:/new/frontend/src/pages/ApsPage.tsx)）**：
   - 幂等迁移 `downtime_events` 4 个新列（`event_category`, `status`, `degraded_speed_pct`, `source`）并自动清洗历史不合理的未来「突发故障」种子（`L1 12-10` → `PM 计划检修`，`L3 12-16` → `PdM 设备预测预警`）；
   - 显式登记 `BD`（现场突发故障）严格限定今日 `D1`（未来日期拦截并返回 422 引导选用 `PM` 或 `PdM`）；
   - 新增 `POST /api/v1/aps/downtime/{id}/lifecycle`（同步接入沙箱 `aps_downtime_lifecycle`）与分支弹窗：
     - `PM`（计划检修）：支持改期、缩短或取消给急单让路；
     - `BD`（实时突发故障）：支持 **✅ 提前修好恢复开机（Early Recovery）**、**⏱ 延长预计修复时长（ETTR）**、**🐢 转为带病降速运行（40%–95% 节拍折减）**；
     - `PdM`（设备预测预警）：默认 `0h` 不阻断排产，支持一键 **🔧 转为计划检修 (PM)** 或 **🐢 带病降速扛急单**。
5. **全局单例互斥悬浮总线与全站重叠/裁切专项检修（[RichHoverCard.tsx](file:///e:/new/frontend/src/components/RichHoverCard.tsx)、[ApsPage.tsx](file:///e:/new/frontend/src/pages/ApsPage.tsx)、[DemandPage.tsx](file:///e:/new/frontend/src/pages/DemandPage.tsx)、[SopPage.tsx](file:///e:/new/frontend/src/pages/SopPage.tsx)、[CockpitPage.tsx](file:///e:/new/frontend/src/pages/CockpitPage.tsx)、[SharedPolicyPanel.tsx](file:///e:/new/frontend/src/components/SharedPolicyPanel.tsx)、[app.css](file:///e:/new/frontend/src/styles/app.css)）**：
   - 引入模块级全局互斥事件总线（`_broadcastHover`）与 `pointerdown` / `dragstart` / `scroll` / `Escape` 全局自动收起守卫，移除粘滞 `onFocus` 触发，并将悬浮窗层级规范为 `z-index: 950`（严格低于右侧抽屉 `1200` 与弹窗 `1250`），且抽屉/弹窗开启时禁止背景穿透悬浮，彻底根治双悬浮窗叠压及悬浮窗压盖右侧抽屉；
   - 重构多工序流水重叠视图：右侧抽屉升级为 3 行独立轨道瀑布阶梯图（`.v3-stage-waterfall`），展开 SKU 子行分离为纯净 3 轨细进度条 + 右侧图例胶囊（`.v3-stage-legend`），彻底根治 11px 容器腰斩文字重叠；
   - 同步检修全站 6 处扩散问题：① 甘特图窄预警块 `white-space: nowrap; min-width: 34px` 清零垂直换行裁切；② 产线左侧列拆为统计行 + 按钮行告别 3 行碎字挤压；③ 展开子行衔接条与异常工单池补齐优雅省略号（`text-overflow: ellipsis`）；④ 销售预测与库存健康 Recharts `XAxis` 增加左右 `padding: 16` 清零 `W46/0` 与 `W+1/-800` 刻度碰撞；⑤ 经营总览 `W51` 双事件标签拉开 20px 间距并加白描边防粘连；⑥ 策略中心下拉框加宽并精简选项文案消除截断。

### 2. 全量验证结果
- **后端全量回归**：`pytest backend/tests/ -q` **109 passed, 0 failed**（含全新 `test_v61_slot_backfill_causality_freeze_modes_and_pm_bd_pdm_lifecycle`）。
- **前端构建与静态红线**：`tsc --noEmit && vite build` **0 报错**；`frontend/src` 中 `any` / `as any` / `eslint-disable` **`0` 匹配**。
- **Playwright `1440×900` 实机验收**：全局悬浮窗单例互斥实测 `[1, 1, 1]`、沙箱拖拽 `MO-2612-W201` 至 `12-12` 后 `MO-2612-003` 自动回填保持准时绿态、未来无非法 `BD` 种子、`PM`/`PdM`/`BD` 三态弹窗与今日报修锁定 `D1`、带病降速 `70%` 与提前修好恢复开机、策略中心 `freeze_mode` 与空槽插单开关全通过，`overflow_x = 0`，控制台报错 `0`、页面异常 `0`、HTTP `>=400` `0`。

---

## 2026-12-16 · V6.0 三层可配置产品化引擎（L0/L1/L2 + 5 大跨行业模板）+ 排产防误触只读/沙箱自动跳转/3 档按最新实况重排/一键少洗线排顺 + 分渠道效期自适应

- **完成阶段**：结合 Kinaxis Maestro、PlanetTogether、Siemens Opcenter APS、Asprova、SAP PP/DS 与 o9 Digital Brain 最佳实践，彻底完成产品化三层可配置升级与排产防误触闭环，实现一套内核通过配置无代码适配食品快消、短保乳饮、日化美妆与通用离散制造等多类工厂。

### 1. 四大核心能力交付清单
1. **三层可配置产品化策略中心（L0 + L1 + L2）与 5 大开箱行业模板（[planning_policy.py](file:///e:/new/backend/app/services/planning_policy.py)、[SharedPolicyPanel.tsx](file:///e:/new/frontend/src/components/SharedPolicyPanel.tsx)）**：
   - 新增 **L0 企业工作流与交互治理层**：`aps_edit_mode`（`strict_sandbox` 仅沙箱 / `protected_with_override` 默认正式只读+沙箱为主+允许临时直改 / `direct_edit` 敏捷直拖）、`sandbox_auto_navigate_aps`（点模拟自动跳 `/aps`）、`default_regenerate_mode`、`enable_ss_borrow_pool`、`warehouse_mode`、`primary_unit`；
   - 升级 **L2 可插拔行业特性插槽**：`enable_shelf_life_control` 效期开关（关闭后自动切离散库龄模式）、分渠道允收分级（高端商超 KA `67%` / 电商 `50%` / 特通 `33%`）、`changeover_mode`（食品过敏原 CIP / 日化色号清罐 / 离散换模 / 无约束）、`hold_stage_label`；
   - 扩展至 **5 大跨行业开箱模板**：`fmcg_standard`（食品快消标准）、`peak_festival_sprint`（旺季冲刺）、`short_shelf_life_fresh`（短保鲜度）、`cosmetics_chemical_pack`（日化美妆/化工灌装）、`discrete_general_mfg`（通用离散/包材/小家电），并通过 `/meta/context`、`/aps/overview`、`/sop/health` 全站实时生效。
2. **排产「正式防误触 · 沙箱自动跳转 · 改乱一键放弃 · Ctrl+Z 撤销」（[App.tsx](file:///e:/new/frontend/src/App.tsx)、[GlobalSimBar.tsx](file:///e:/new/frontend/src/components/GlobalSimBar.tsx)、[ApsPage.tsx](file:///e:/new/frontend/src/pages/ApsPage.tsx)）**：
   - 默认正式态 `🔒 正式排产（防误触只读）` 禁用甘特误拖拽，点击编辑类按钮自动无缝克隆进隔离沙箱安全调产（改乱点一次「放弃推演」1 秒归零，无需狂点撤销），并按策略保留默认关闭的「🔓 临时直改」快捷切换；
   - 在经营总览/销售预测/库存健康任意页点击顶栏「事件推演沙箱」或发起事件推演，按 L0 配置自动平滑跳转 `/aps` 甘特图；顶栏保留「前往甘特图调产 →」；支持 `Ctrl+Z` 快捷撤销。
3. **「🔄 按最新实况重新生成排产」3 档智能重排 + 「✨ 一键少洗线/少换产排顺」（[aps.py](file:///e:/new/backend/app/services/aps.py)、[sandbox_engine.py](file:///e:/new/backend/app/services/sandbox_engine.py)、[routes.py](file:///e:/new/backend/app/api/routes.py)）**：
   - 新增 `GET /api/v1/aps/regenerate-preview` 实时工厂实况快照与 `POST /api/v1/aps/recompute` 3 档模式（`keep_locked` 保锁单局部重排 / `clear_manual` 清空人工拖拽恢复最优初稿 / `sync_demand_full` 同步最新需求库存重建弹性工单并全线精排），弹窗支持「🧪 在沙箱生成并对比（推荐）」与「⚡ 直接重排并生效」双出口；
   - 新增 `POST /api/v1/aps/optimize-sequence`（及沙箱 `aps_optimize_sequence`），按企业 `changeover_mode` 自动同品聚团、无敏优先排顺，实报节省换产/CIP 工时与等效释放箱数，并附带甘特图连带波纹高亮。
4. **库存健康「分渠道效期提前预警 / 离散库龄自适应」（[sop.py](file:///e:/new/backend/app/services/sop.py)、[SopPage.tsx](file:///e:/new/frontend/src/pages/SopPage.tsx)）**：
   - 开启效期时自动展示 `KA ≥67% / 电商 ≥50% / 特通 ≥33%` 分渠道允收分级预警条，提前 30 天指引商超临近红线批次改配电商消化保毛利；
   - 切换离散制造模板关闭效期后，库存页 KPI 与提示自动平滑切为「无保质期 · 库龄呆滞模式」。

### 2. 全量验证结果
- **后端全量回归**：`pytest backend/tests/ -q` **108 passed, 0 failed**（含全新 `test_v6_productization_l0_l1_l2_regenerate_sequence_and_channel_tiers`）。
- **前端构建与静态红线**：`tsc --noEmit && vite build` **0 报错**；`frontend/src` 中 `any` / `as any` / `eslint-disable` **`0` 匹配**。
- **Playwright `1440×900` 实机验收**：经营总览点沙箱自动跳 `/aps` 并解锁拖拽、3 档按最新实况重排弹窗与沙箱执行、一键少洗线排顺、放弃推演还原只读保护态（`0` 可误拖单）与临时直改开关切换、库存分渠道效期条、策略中心 L0/L1/L2 与 5 大模板切离散模板实时隐藏效期全部通过，`overflow_x = 0`，控制台报错 `0`、页面异常 `0`、HTTP `>=400` `0`。

---

## 2026-12-16 · V5.1 举一反千 · 全站白盒悬浮窗 + 真实数据闭环 + 人工干预配置 + AI 彻底根治答非所问

- **完成阶段**：针对实机体验暴露的甘特图每日 24h 时间分配不可见、销售预测事件与模型配置不白盒、库存健康不干预走势失真/缺图例/缺安全库存与方案配置，以及 AI 助手在 `27w01` / `SKU-1001` / 临期批次 / CIP 规定 / 分仓库容等多场景答非所问与字段错配，完成 4 波系统性全栈升级与真机验收。

### 1. 四大核心升级清单
1. **APS 甘特图 24h 时间切片与全链富悬浮解释窗（[RichHoverCard.tsx](file:///e:/new/frontend/src/components/RichHoverCard.tsx)、[aps.py](file:///e:/new/backend/app/services/aps.py)、[ApsPage.tsx](file:///e:/new/frontend/src/pages/ApsPage.tsx)）**：
   - 新增全站复用 Portal 富悬浮窗 `RichHoverCard`（自动视口边界避让、`display: contents` 坐标兜底）；
   - 后端逐日生成精确时间切片 `slices[]`（如 `08:00–18:00 SKU1 10h` → `CIP` → `18:45–次日04:45 SKU2 10h`）及工单 `clock_start`/`clock_end`、`prev_mo_id`/`next_mo_id`、跨日续排与过产效期预警；
   - 甘特图每张工单条与每个日产能格均挂载 `RichHoverCard`，展开 SKU 子行新增前后序衔接条（`↳ 接 MO-xxxx` / `∥ 工位2并排`）。
2. **销售预测事件透明化 + 白盒模型与人工配置面板（[consensus.py](file:///e:/new/backend/app/services/consensus.py)、[routes.py](file:///e:/new/backend/app/api/routes.py)、[DemandPage.tsx](file:///e:/new/frontend/src/pages/DemandPage.tsx)）**：
   - 趋势图悬停 Tooltip 逐条列明当周具体商业活动与增量，黄色活动点上方直接渲染内联事件胶囊，点击直达白盒拆解抽屉，支持 `?week=...&open=ledger|config` 深链；
   - 新增 `GET/PUT /api/v1/demand/forecast-config` 与可折叠「白盒模型与人工预测配置」面板，展示全量 14 款商品真实留出回测胜出模型分布（Prophet / LightGBM / Holt-Winters / SARIMA / Croston-SBA）、异常清洗统计，并支持人工覆盖模型、开关缺货还原与 3σ 过滤、调整促后透支系数与置信区间带宽（完整留痕快照）；顶部 4 项 KPI 全部挂载白盒公式悬浮窗。
3. **库存健康真实 8 周 PAB 滚算 + 人工调安全线 + 3 套推荐方案 + 全站 KPI 白盒悬浮窗（[sop.py](file:///e:/new/backend/app/services/sop.py)、[SopPage.tsx](file:///e:/new/frontend/src/pages/SopPage.tsx)、[CockpitPage.tsx](file:///e:/new/frontend/src/pages/CockpitPage.tsx)）**：
   - 重写 `projection_8w` 彻底移除旧版假 98% 供需平线，按真实周预测与已排产/在途到货逐周滚算 `beg_no / inflow_no / demand / no_action / shortage_depth`，图表新增负值断货红区与逐周核算台账 Tooltip；
   - 新增分仓 `PUT /api/v1/sop/safety-stock` 行内「调安全线」编辑、3 套点击套用推荐方案卡（`recommended_options[]`）、可编辑「调出仓保底安全天数」、原料页 `POST /api/v1/sop/materials/safety-override` 放宽安全垫解锁，以及临期卡库龄颜色图例、5 色健康度点击联动筛选、单仓 `top_skus` / `free_cases` 悬浮解释窗；驾驶舱 4 张核心 KPI 卡同步补齐白盒公式悬浮窗。
4. **AI 决策助手系统性根治答非所问与字段错配（[registry.py](file:///e:/new/backend/app/agent/registry.py)、[agno_harness.py](file:///e:/new/backend/app/agent/agno_harness.py)、[orchestrator.py](file:///e:/new/backend/app/agent/orchestrator.py)、[AiSidebar.tsx](file:///e:/new/frontend/src/components/AiSidebar.tsx)）**：
   - **根治 7 大根因**：① `agno_harness.py` 暴露 `query_demand_consensus(target_week=...)` 与全新 **`query_sku_360(sku_id=...)`** 工具；② 修复 `near_expiry_batches` 字段错配（`qty_cases` / `remaining_shelf_life_days`），彻底消除临期表 `0 箱 / 剩 - 天`；③ 修复 `_derive_visuals` 仓库图表键名与 `_tool_inventory_health_v3` 中文仓名自动映射（`华北天津分仓 → WH-TJ`）；④ 重构 `_build_structured_card` 为**意图优先分发器**（新增 `sku_360`、`forecast_explain`、`policy_knowledge` 专属卡 + 分仓库容饱和度表，杜绝全局 `64,980 箱` 卡劫持单品提问，杜绝“清洗”关键词误导至红灯工单）；⑤ 修复 `_sanitize_business_language` 消除 `中  字段` 空洞与 `GR_t` / `/demand` 黑话；⑥ 重设计 5 个路由页面专属高价值推荐问题。

### 2. 全量验证结果
- **后端自动化回归**：`pytest backend/tests/ -q` **107 passed, 0 failed**（新增 `test_v51_whitebox_hover_pab_config_and_ai_precision` 覆盖 24h 切片、模型配置、真实 PAB、安全库存与 AI 5 场景防答非所问）。
- **前端构建与静态红线**：`tsc --noEmit && vite build` **0 报错**；`frontend/src` 中 `any` / `as any` / `eslint-disable` **`0` 匹配**。
- **真实大模型（`qwen-plus`）+ Playwright `1440×900` 实机全链路验收**：`27w01` 预测白盒、单品 `SKU-1001` 360 核查、临期批次非零明细、CIP/冻结区规则、华北天津分仓库容 91.9% 全部 100% 精准命中；经营总览/销售预测/库存健康/智能排产富悬浮窗、预测模型配置面板、库龄图例、3 套方案、调安全线与 AI 侧边栏全通，`overflow_x = 0`，控制台报错 `0`、页面异常 `0`、HTTP `>=400` `0`。

---

## 2026-12-16 · V5.0 人机共驾 · 真实工厂活排产 + P1/P2/P3 体验与可靠性精修

- **完成阶段**：基于 V4.0 基线落地真实食品工厂 4 大「人机共驾（系统出默认初稿 + 人工全维拍板改写 + 完整 Undo + 隔离沙箱）」核心排产能力，并彻底修复离线降级 AI 汇总指标、策略中心表单、沙箱顶栏截断、AI 抽屉推荐问题占高及单测路径依赖等 5 项实测缺陷。

### 1. V5.0 人机共驾四大真实工厂活排产能力
1. **「人休机不停」产线独立班制日历（[aps.py](file:///e:/new/backend/app/services/aps.py)、[aps_closed_loop.py](file:///e:/new/backend/app/services/aps_closed_loop.py)、[ApsInterventionModals.tsx](file:///e:/new/frontend/src/components/ApsInterventionModals.tsx)、[ApsPage.tsx](file:///e:/new/frontend/src/pages/ApsPage.tsx)）**：
   - 打破全厂统一周日放假，每条产线独立配置 `continuous_ops`（7 天连轴倒班、人休机不停）或单线错峰轮休日（`rest_weekday=0..6`）及并发工位数（`parallel_stations`），`PUT /api/v1/aps/lines/{line_code}/calendar-policy` 仅作用于所选单线，支持完整 Undo 与沙箱试算。
2. **「同线多 SKU 并发 & 多工序流水重叠」可视化 + 人工直接添加/调参**：
   - 展开产线 SKU 子行即可直观看到每张工单的前道加工 ▸ 冷却/质检静置 ▸ 灌装/包装三段流水重叠进度条（`stage_segments[]`）；
   - 新增 `+并排SKU` 入口（`POST /api/v1/aps/lines/{line_code}/parallel-add`）与工单详情抽屉重叠比例/并发工位调节（`PUT /api/v1/aps/work-orders/{mo_id}/overlap`），支持同一产线同日并排多 SKU（`station_slot=2/3`），实时叠加当日产线总产能上限校验与人工经验备注。
3. **「安全库存蓄水池」动态借用 + 人工逐 SKU 改写 + 自动淡日回补单**：
   - 新增「安全库存平衡池」（`GET /api/v1/aps/safety-stock-balance`、`POST /api/v1/aps/safety-stock-balance/apply`），直连全站 SSOT `finished_goods_inventory` 现货与安全库存，系统给出高负荷工单借用初稿、人工按经验逐单改写借用箱数/回补日期/备注，确认后当期缩减工时削峰并自动在未来淡日生成关联回补工单（`MO-REPL-...`），写入 `safety_stock_borrows` 台账且全量支持 Undo。
4. **「人工分批交付（首批先发保不断货 + 尾批滚结）」**：
   - 工单详情抽屉新增 `POST /api/v1/aps/work-orders/{mo_id}/partial-delivery`，人工指定首批保发箱数与尾批补发交期，自动拆分首批与 `{mo_id}-BO` 尾批欠单并留痕审计（支持 Undo 与沙箱）。

### 2. P1 / P2 / P3 实测缺陷清零
- **P1 离线降级 `local_fallback` 0% / 0 单修复（[orchestrator.py](file:///e:/new/backend/app/agent/orchestrator.py)）**：对齐 `_tool_aps_overview` 顶层汇总字段（`otd_pct` / `total_jobs` / `load_pct` / `overtime_cost_yuan`）及库存/大盘离线兜底键名，断网或无 Key 场景下红灯异常工单诊断与全站实时口径 100% 一致。
- **P1「统一计划策略中心」3 处渲染修复（[planning_policy.py](file:///e:/new/backend/app/services/planning_policy.py)、[SharedPolicyPanel.tsx](file:///e:/new/frontend/src/components/SharedPolicyPanel.tsx)、[app.css](file:///e:/new/frontend/src/styles/app.css)）**：补齐 `consumption_window_days` 双向映射与默认值回填（`21` 天）；修正 L2 右侧卡片重复编号 `3.` → `4.`（完整有序 `1.~5.`）；加宽小数输入框至 `88px` 彻底消除 `0.333` 裁切。
- **P2 沙箱顶栏截断 & 触发路径优化（[GlobalSimBar.tsx](file:///e:/new/frontend/src/components/GlobalSimBar.tsx)）**：精简顶栏文案为 `正式 vs 模拟（已试算 N 项）`，1440px 零省略号截断；点击头部「事件推演沙箱」一步直达事件输入栏与 4 个预设场景并自动聚焦输入框。
- **P2 AI 抽屉推荐问题自动折叠（[AiSidebar.tsx](file:///e:/new/frontend/src/components/AiSidebar.tsx)）**：首轮发出消息后自动折叠为单行横向可滚胶囊条（含展开/收起切换），释放底部约 1/4 高度给对话滚动区。
- **P3 工程路径解耦（[test_prod_architecture.py](file:///e:/new/backend/tests/test_prod_architecture.py)、[conftest.py](file:///e:/new/backend/tests/conftest.py)）**：改用 `Path(__file__).resolve()` 定位仓库根与 `schema_pg.sql` 并自动注入 `sys.path`，在仓库根目录或 `backend/` 目录无 `PYTHONPATH` 均可直接全绿。

### 3. 全量验证结果
- **后端全量回归**：`pytest backend/tests/ -q` **106 passed, 0 failed**；在 `backend/` 目录下无 `PYTHONPATH` 跑 `pytest tests/test_prod_architecture.py -q` **7 passed, 0 failed**。
- **前端构建与红线**：`tsc --noEmit && vite build` **0 报错**，`frontend/src` 类型逃逸（`any` / `as any` / `eslint-disable`）**0 匹配**。
- **Playwright `1440×900` 实机全链路**：沙箱一步展开零截断、策略中心 3 项修复、AI 抽屉发消息自动折叠、L1 独立 7 天连轴（L2 保持周日休）、多工序重叠可视化、同线并排加 SKU + 借库回补、安全库存平衡池、分批保发与全链 Undo 全部通过；`overflow_x = 0`，控制台报错 `0`、页面异常 `0`、HTTP `>=400` 报错 `0`。

---

## 2026-12-16 · V4.0 商用级系统性重构（L1/L2 分层配置 + 统一事件快照沙箱 3 方案真求解与自由微调 + 多工序精细排产与 BOM 执行闭环 + 可信赖企业级 AI 助手 + 严格 RBAC）

- **完成阶段**：彻底终结双轨推演打架与写死假 KPI 常量、打通「需求预测与实单冲销 → 效期感知 MRP 净需求与多级 BOM 半成品池 → 多工序/多线/班次小时级精细排产（APS）→ 4 表车间派工/领料/催料单与 ATP 完工期回写供需」全链路真闭环，并将 AI 助手升级为确定性算账与 AI 诊断严格分工、流式结构化模板与可点击溯源的企业级形态，同时全面封堵未认证默认提权与高危删改接口权限漏洞。

### 1. 五大核心架构升级清单
1. **SSOT 单一真相源与「L1 通用内核 + L2 食品快消配置包」分层模型（[planning_policy.py](file:///e:/new/backend/app/services/planning_policy.py)、[SharedPolicyPanel.tsx](file:///e:/new/frontend/src/components/SharedPolicyPanel.tsx)、[migrations.py](file:///e:/new/backend/app/db/migrations.py)）**：
   - 全站 6 大模块（经营总览、销售预测、库存健康与齐套、14 天智能排产、消息通知中心、治理中心）统一实时口径，全网总库存 `64,980 箱`（现货 `60,510 箱` + 在途 `4,470 箱`，可售 `21.3 天`）、14 天基线正班交付率 `67.9%`（基线加班费严格 `¥0`）、8 周产销缺口 `27,753.7 箱`，误差为 `0`；
   - 统一计划策略中心显式切分 **L1 通用制造计划内核**（三段时界/冻结期、MOQ/整锅/损耗、多线自动选线策略 `fastest_delivery / lowest_changeover / lowest_cost / load_balance`、多工序串联、并发多工位、正班与加班费率）与 **L2 食品快消行业配置包**（商超剩余保质期允收门槛、FEFO 效期先出、DRP 跨仓优先、质检静置缓冲时长、过敏原 CIP 深度清洗矩阵）；修改任意配置全链路实时生效；
   - 幂等导出 `ensure_v4_schema_columns(conn)` 并在 APS/沙箱入口与启动自检中兜底执行，彻底根除历史旧库未迁移导致拖拽/拆单 500 报错；全站成品单位彻底统一为「箱」。
2. **多工序有限产能精细排产、速率联动与 BOM 下游 4 表闭环（[aps.py](file:///e:/new/backend/app/services/aps.py)、[aps_closed_loop.py](file:///e:/new/backend/app/services/aps_closed_loop.py)、[consensus.py](file:///e:/new/backend/app/services/consensus.py)、[ApsPage.tsx](file:///e:/new/frontend/src/pages/ApsPage.tsx)、[DemandPage.tsx](file:///e:/new/frontend/src/pages/DemandPage.tsx)）**：
   - 净需求与多级 BOM 展开直接输出 **关键半成品建议工单池（`semi_finished_orders`）** 与实盘 **BOM 齐套状态**，并将最新 APS 预计完工期（**`atp_feedback_by_sku`**）自动回写至销售预测页；
   - `PUT /api/v1/aps/sku-rates` 修改单品产线速率后，自动级联重算 `line_weekly_calendar.effective_cap`、需求负荷与甘特工时；
   - 甘特图拖拽告别整天死锁，按落点位置精细吸附班次小时槽（`0h/2h/4h/6h`，`target_start_hour`），新增 `PUT /api/v1/aps/work-orders/{mo_id}/qty-lock` 精细改量与手工锁单，超载/越界/缺料触发真实红框冲突明细；
   - 车间生产计划单升级为 **4 表执行闭环 + 4 Sheet 真 Excel（`.xlsx`）导出**：① 按日×产线×SKU 生产计划单、② 工单派工汇总、③ 按工序仓库领料清单（含 `stage_name`）、④ **缺料催料与替代料确认单**（支持弹窗内一键启用替代料解锁工单）。
3. **统一事件驱动快照沙箱：真求解 3 套候选方案 → 全维微调 → 逐单 Diff → 一键转正 & 回滚（[sandbox_engine.py](file:///e:/new/backend/app/services/sandbox_engine.py)、[simulator.py](file:///e:/new/backend/app/services/simulator.py)、[GlobalSimBar.tsx](file:///e:/new/frontend/src/components/GlobalSimBar.tsx)、[AppContext.tsx](file:///e:/new/frontend/src/store/AppContext.tsx)）**：
   - 合并冲突的双轨推演状态，全系统收口为唯一数据库持久化 `sandbox_sessions`（支持多进程/SQLite/PG + TTL 自动回收，并在 SQLite `backup()` 前提交挂起事务彻底消除同连接自锁）；
   - 彻底清零 `simulator.py` 中写死的常量假 KPI（`+1.8%` / `-4.2%` / `+14500` 等），所有推演统一调用隔离克隆库上的确定性 APS+BOM+库存求解器；
   - 新增 `POST /api/v1/sandbox/event` 与 `POST /api/v1/sandbox/{id}/select-candidate`：突发事件（急单插单、产线停机、原料延迟、大促加量）自动演算 **3 套可执行新工单候选方案（A/B/C）** 与真实 `wo_diff` / `conflict_alerts`；选中任一方案均可在甘特图自由微调（拖拽、改量、锁单、加班、换线、启替代料），每次微调实时重排并如实预警瓶颈冲突，支持多步撤销、逐单 Diff 对比、一键转正签发 `CR-...` 变更单与 `POST /api/v1/ops/snapshots/{id}/rollback` 一键回滚。
4. **可信赖企业级 AI 决策助手（[orchestrator.py](file:///e:/new/backend/app/agent/orchestrator.py)、[registry.py](file:///e:/new/backend/app/agent/registry.py)、[agno_harness.py](file:///e:/new/backend/app/agent/agno_harness.py)、[AiSidebar.tsx](file:///e:/new/frontend/src/components/AiSidebar.tsx)）**：
   - 无损上下文透传全量活跃 SKU（修复 `SKU-1012` 截断与 `multimodal_parser` 单位错乘 12 倍 Bug）；新增 3 个高阶诊断工具：`audit_preschedule_data`（排产前脏数据排雷）、`detect_implicit_scheduling_rules`（手工拖拽隐性规律挖掘）、`preview_event_sandbox_candidates`（沙箱 3 方案预览）；
   - 新增 `POST /api/v1/agent/chat/stream` SSE 流式接口（实时中文查数进度 → 逐段输出 → 结构化场景卡片），每条结论附带可点击直达定位的来源徽章与默认折叠的纯中文白盒算式，严守 D1–D3 冻结区删改红线与不存在实体拒答，真大模型与本地降级双模式 0 崩溃。
5. **生产级 RBAC 安全防线与布局零遮挡（[auth_guard.py](file:///e:/new/backend/app/api/auth_guard.py)、[app.css](file:///e:/new/frontend/src/styles/app.css)）**：
   - 移除开发态未认证静默提权，全部写/删/发布/沙箱接口严格返回 `401`（未登录）或 `403`（越权角色），`Authorization: Bearer` 与 `X-Platform-Token` 规范兼容；前端启动自动签发会话令牌；`.toast-stack` 移至右下角彻底消除遮挡沙箱顶部按钮的问题。

### 2. 全链路自动化与实机验收结果
1. **后端自动化回归**：`pytest backend/tests/ -q` **105 passed, 0 failed**（含全新 `test_v4_unified_event_sandbox_candidates_finetune_bottleneck_rate_cascade_and_bom` 覆盖 5 大工厂核心场景与旧库兼容）。
2. **前端构建与静态红线**：`npm.cmd run build`（`tsc --noEmit && vite build`）**0 报错**；`frontend/src` 中 `any` / `as any` / `eslint-disable` 均为 **`0`**。
3. **真大模型（`qwen-plus`）7 场景 + SSE 流式实测**：大盘问候、全网与临期库存（`64,980 箱 / 21.3 天`）、`SKU-1012 1200 箱`急单直发、红灯工单真实根因（`67.9%`，精准区分设备故障顺延 4 单 / 缺料拦截 2 单 / 产能冲突 3 单）、8 周供需对比（`27,753.7 箱`）、`SKU-9999` + `拉萨仓` + 冻结区 `MO-2612-001` 复合红线拦截、排产前脏数据排雷，全部 100% 数值对齐、0 内部字段泄露、`progress → delta → complete` SSE 全通。
4. **Playwright `1440×900` 实机全闭环验收**：经营总览、销售预测（净需求展开 + 半成品建议工单池 + 10 个 SKU ATP 回写）、智能排产（双层展开 + 4 表车间计划单含缺料催料/替代料确认单）、统一事件快照沙箱（急单出 3 套候选方案 → 切换方案 → 逐单 Diff → 锁单微调 → 一键转正 → 一键回滚还原零污染）、统一策略中心 L1/L2 分层及 AI 侧边栏流式结构化卡片全部实机通过，控制台报错 **`0`**、页面异常 **`0`**、异常 HTTP **`0`**、横向溢出 **`0`**。

---

## 2026-12-15 · 三环节工厂级真闭环升级（预测与需求白盒调参 → 双层展开 APS 全维度人为干预与沙箱覆盖 → 车间按日生产计划单 & 趋势图 W49|W50 柱间中缝精修）

- **完成阶段**：在不破坏四页单一真值口径与基线不变量的前提下，一步到位打通真实食品快消工厂「预测与订单需求 → 工单与有限产能 APS 排产（双层展开 + 全维度可撤销人为干预 + 高保真模拟沙箱）→ 车间按日×产线×SKU 生产计划指令单输出 & 实际排产实时回传预测对账」三环节完整真交互闭环，并彻底修复驾驶舱与需求页趋势图历史/预测分界线劈开 W50 柱体的视觉割裂。

### 1. 新架构与核心改动清单
- **底层 Schema 与全量 Undo 快照（[migrations.py](file:///e:/new/backend/app/db/migrations.py)、[snapshots.py](file:///e:/new/backend/app/services/snapshots.py)、[importer.py](file:///e:/new/backend/app/services/importer.py)）**：
  - 幂等新增 `work_orders.pinned_start_date` 及 4 张闭环表：`sku_line_rates`（SKU×产线独立工艺节拍）、`line_daily_calendar`（产线×日期班次/加班/停线）、`shortage_allocations`（产能不足缺货渠道优先分货）、`sku_consensus_overrides`（单 SKU 周度共识覆写，单源同步至四页）；
  - `plan_bundle` 回滚快照全面扩展覆盖上述全量表及 `downtime_events` / `production_lines` / `sop_consensus`，保障每一项 APS 与需求干预均可一键 `Undo` 完整回滚；
  - `ensure_aps_v3_seeded` 引入 `system_seed_flags` 单次初始化守卫，彻底杜绝用户手工取消工单或删除检修后被刷新重新回灌。
- **环节一 · 预测与订单需求（[forecasting.py](file:///e:/new/backend/app/services/forecasting.py)、[consensus.py](file:///e:/new/backend/app/services/consensus.py)、[DemandPage.tsx](file:///e:/new/frontend/src/pages/DemandPage.tsx)）**：
  - 白盒化「为什么是这个数」抽屉补齐**历史异常峰值过滤与缺货还原审计明细**；
  - 新增 `POST /api/v1/demand/bulk-adjust`（集团/品类/单 SKU 整体按比例调参）、`POST /api/v1/demand/promo-simulate` & `POST /api/v1/demand/promo-apply`（多 SKU 批量临时促销测算，实时联动预计增量、净毛利变动、促销 ROI 与安全库存 DOS 预警），扩展 `PUT /api/v1/demand/consensus` 支持单 SKU 周度编辑；
  - 可展开单 SKU 净需求明细（支持单 SKU 安全库存覆写）与四项对账总览条 + 矩阵底部三行并列展示「共识预测」「实际排产（APS 回传）」「产销缺口」「预测满足率」。
- **环节二 · 双层可展开 APS 有限产能排产 + 全维度人为干预（[aps.py](file:///e:/new/backend/app/services/aps.py)、[aps_closed_loop.py](file:///e:/new/backend/app/services/aps_closed_loop.py)、[ApsPage.tsx](file:///e:/new/frontend/src/pages/ApsPage.tsx)、[ApsInterventionModals.tsx](file:///e:/new/frontend/src/components/ApsInterventionModals.tsx)）**：
  - **Y 轴「产线 ▸ 多 SKU」双层折叠/展开甘特图**：父行展示产线汇总负荷与 14 天逐日产能负荷条（基于 `_advance_slot` 精确逐日工时台账，超载明确红格预警）；展开子行展示该产线独立 SKU 行与独立节拍（`箱/h`）；
  - **全维度真交互人为干预（全部支持 Undo 与沙箱试算）**：
    - `POST /api/v1/aps/work-orders/{mo_id}/drag-move`：原生鼠标直接拖拽改日期与跨产线换线，按目标线 SKU 节拍自动重算工时并报告受挤占工单，前 3 天冻结区防误触硬拦截；
    - `PUT /api/v1/aps/sku-rates`：调整 SKU×产线节拍/效率，甘特条像素宽度实时变窄/变宽；
    - `PUT /api/v1/aps/lines/{line_code}/daily-calendar`：按产线×日期切换常规单班/平日加班+2h/+4h/双班 16h/三班 22h/周末开班/停线，实时重算当日上限、负荷与班次加班成本；
    - `POST /api/v1/aps/lines`：新增启用备用产线（如 `L7 备用高速包装线`）立即可参与跨线拖拽与拆单分流；
    - `POST /api/v1/aps/downtime` / `PUT` / `DELETE /api/v1/aps/downtime/{id}`：检修与突发故障全生命周期管控（推迟、缩短、删除为急单让路、新增故障自动顺延后续工单）；
    - `POST /api/v1/aps/work-orders/manage` / `DELETE` / `split` / `merge`：工单新增、急单插队（明确提示被挤占的工单与延误影响）、跨线拆单、同 SKU 合单、取消工单；
    - `GET/PUT /api/v1/aps/shortage-allocation`：产能不足缺货时的区域/渠道优先分货（保谁、欠谁）；
    - `POST /api/v1/aps/undo`：全维度一键撤销。
- **高保真模拟推演沙箱引擎（[sandbox_engine.py](file:///e:/new/backend/app/services/sandbox_engine.py)、[AppContext.tsx](file:///e:/new/frontend/src/store/AppContext.tsx)、[GlobalSimBar.tsx](file:///e:/new/frontend/src/components/GlobalSimBar.tsx)）**：
  - 新增 `/api/v1/sandbox/{start, op, undo, commit}` 与 `DELETE /api/v1/sandbox/{id}`：基于 SQLite `conn.backup()` 内存克隆库执行与正式环境 100% 相同的需求与 APS 全维度操作，实时输出「正式版 vs 模拟版」OTD、产销缺口箱数、峰值产线负荷与额外成本对比，支持沙箱内逐步撤销、「放弃推演」零污染还原，以及「确认覆盖正式版」先拍快照再事务原子持久化落库。
- **环节三 · 车间生产计划单 & 趋势图 W49|W50 柱间中缝精修（[ForecastSeamOverlay.tsx](file:///e:/new/frontend/src/components/ForecastSeamOverlay.tsx)、[CockpitPage.tsx](file:///e:/new/frontend/src/pages/CockpitPage.tsx)、[DemandPage.tsx](file:///e:/new/frontend/src/pages/DemandPage.tsx)、[app.css](file:///e:/new/frontend/src/styles/app.css)）**：
  - `GET /api/v1/aps/dispatch-sheet` 升级默认输出「按日 × 产线 × SKU 生产计划指令单」（支持按日期与产线筛选并一键导出 CSV），同步补齐 `.modal-card/.modal-head/.modal-foot` 统一弹窗容器样式；
  - 新增纯 Recharts `ForecastSeamOverlay`（精确区分 `scaleBand` 与 `scalePoint` 坐标系），让 `#EFF6FF` 浅蓝预测背景与橙色虚线「今日（预测起点）」严格从 **W49 与 W50 之间的柱间中缝**干净切分，绝不劈开任何柱体。

### 2. 全链路自动化验收结果（`1440×900` Playwright E2E + Pytest + 生产构建）
1. **趋势图 W49|W50 柱间中缝像素实测**：
   - 驾驶舱「产销平衡」：`bgX = seamX = 476.0px`，`w49Right (461.5px) < seamClientX (515.0px) < w50Left (568.0px)`，**`splitsAnyBar = false`**，12 周连续无跳周，X 轴刻度重叠数 **`0`**；
   - 驾驶舱「库存走势」：`bgX = seamX = 457.36px`，重叠数 **`0`**；需求页主图：`bgX = seamX = 375.0px`，重叠数 **`0`**。
2. **环节一需求闭环**：白盒异常峰值过滤审计可见；多 SKU 促销测算并应用 + 整体 `+5%` 比例调整 + 净需求一键生成工单后，四项对账指标实时联动更新（共识预测 `171,030 → 183,260 箱`、APS 回传 `143,287 → 145,807 箱`、满足率 `83.8% → 79.6%`）。
3. **环节二 APS 双层甘特图与全维度干预**：
   - `L1` 展开双层 `产线 ▸ 多 SKU` 子行，全画布工单条与检修块重叠数 **`0`**；
   - 调高 SKU×产线节拍 2 倍后，对应甘特条像素宽度由 **`199.4px` 实时缩窄至 `70.6px`**；
   - 点击产线日负荷格切为「双班 16h」即时刷新为 `双班`；新增备用线 `L7` 即刻渲染至 Y 轴；原生鼠标将 `MO-2612-020` 从 `L6` 拖拽跨线至 `L7` 并自动按目标线节拍重算工时；
   - 新增故障停机 → 删除检修、急单插队（弹出被挤占工单告警）→ 拆单 → 合单 → 取消 `MO-2612-W207` → 点击「↩ 撤销」完整还原 `MO-2612-W207`、缺货渠道优先分货保存全通。
4. **环节三车间计划单 & 沙箱持久化**：车间按日×产线×SKU 计划单输出 **`61`** 行并成功导出 CSV（`车间按日生产计划指令单-all-2026-12-15.csv`）；开启模拟推演沙箱执行急单插队 → 顶栏实时展示「正式版 vs 模拟版」Diff → 点击「确认覆盖正式版」→ `page.reload()` 全页刷新后工单数由 **`29` 持久化保持为 `30`**。
5. **工程与视口红线**：四页 `1440×900` 零横向溢出（`scrollWidth <= 1440`）、控制台报错 **`0`**、页面异常 **`0`**、HTTP `>=400` **`0`**；`npm.cmd run build` **`0` 报错**；`frontend/src` `any`/`eslint-disable` **`0` 匹配**；`pytest -q` **103 passed, 0 failed**；`git diff` **0 密钥泄露**。

---

## 2026-12-15 · 全站单一真值口径（Single Source of Truth）跨页对账统一

- **完成阶段**：彻底消除经营总览、销售预测、库存健康、智能排产与平行推演之间的 6 处跨页数字打架问题，全站所有核心指标实现单源供给与 100% 跨页对账一致。
- **6 项核心修复**：
  1. **全站统一成品数量单位为「箱」**（`CockpitPage.tsx`、`DemandPage.tsx`、`cockpit.py`）：销售预测页 `171,030`、Y 轴及分段按钮统一为 `箱`（清除 `件` / `箱/件`）；经营总览副文案与后端告警统一为 `滞销临期 3,663 箱`（原料保留各自采购单位如 `套/kg`）。
  2. **库存彻底废除旧单仓口径，全站统一读 3 仓新表**（`cockpit.py`、`sop.py`）：
     - `cockpit.resource_insights`（缺货排行与积压/临期预警）直接读取 `sop.get_inventory_health_v3` 真实 3 仓数据，临期预警精准展示 `巧克力派 6枚（东莞总仓）1,710 箱`、`花生酥 250g（东莞总仓）1,107 箱`、`花生酥 250g（嘉兴中转仓）846 箱`（合计 `3,663 箱`）；
     - `cockpit.kpis.inventory_coverage_days` 与 `low_inventory_skus` 对齐至 3 仓真值（`DOS = 21.3 天`、缺货断档 `5 项`）；
     - 「库存走势」图 W50 起点严格锚定当前在库 `60,510 箱`（图例与 Tooltip 同步标注 `在库 60,510 箱 · 在途 4,470 箱`），与顶栏 `在库 6.05 万箱` 清晰对应。
  3. **瓶颈产线、交付率、延期单数统一由 `aps.py` 单一出口供给**（`aps.py`、`cockpit.py`、`simulator.py`）：将 14 天排程种子初始化与默认策略归一化内聚到 `aps.get_aps_overview(horizon_days=14)`，经营总览、APS 与平行推演基线 100% 统一为 `OTD 85.7%`、`延期 2 单`、`瓶颈 L1 糖果线 71.5%`。
  4. **修复产能缺口跨品类抵消与库存资金精度**（`cockpit.py`、`sop.py`）：`capacity_gap_units` 改为逐品类/产线累加（严禁空产线富余产能抵消瓶颈缺口，`27,753.7 箱`）；`sop.get_inventory_health_v3` 暴露精确元级 `total_stock_value_yuan`，6 大品类加总（毛利 `4,409,224.4`、库存 `64,980.0`、资金 `2,852,677.4`、产能缺口 `27,753.7`）与 `category=all` 严格相等。
  5. **统一 `/api/v1/demand/overview` 与 `/api/v1/demand/scope` 口径**（`forecasting.py`、`consensus.py`）：两接口均统一返回近 4 周滚动回测 `WAPE = 4.8%`（准确度 `95.2%`）与需求侧待审事件 `pending_events = 7 条`。
  6. **新增跨页对账防回归测试**（`backend/tests/test_mts_golden_cases.py`）：新增 `test_v3_single_source_of_truth_cross_page_reconciliation`，强断言 4 大跨页对账规则。
- **验收结果**：`npm run build` **0 报错**、`frontend/src` `any` / `eslint-disable` **0 匹配**、`pytest -q` **102 passed, 0 failed**、`git diff` **0 密钥泄露**。

---

## 2026-12-15 · 全链路闭环打通（净需求核算 → APS 三向调节与 4 大人工干预 → 车间派工领料 + 向上回传销售预测）+ W49→W50 曲线无缝衔接

- **完成阶段**：基于 `1353a68` 打通「需求定盘算净需求 → 生成待排产工单池 → APS 甘特图三向调节、实时红绿灯与 4 大人工干预 → 向下输出车间派工领料单 + 向上回传销售预测对账」全链路闭环，并修复经营总览与销售预测主图在 `W49 11/30 → W50 12/07` 之间的曲线断点。
- **新增 / 扩展接口清单**：
  - `GET /api/v1/demand/net-requirements` & `POST /api/v1/demand/generate-work-orders`（[consensus.py](file:///e:/new/backend/app/services/consensus.py)、[routes.py](file:///e:/new/backend/app/api/routes.py)）：按 `净生产需求 = max(0, 共识/实单 − 当前可用库存 + 安全库存水位)` 与 `最晚完工日 = 客户交期 − 物流提前期` 核算净缺口，持久化 `safety_stock_days` / `transit_lead_days`，生成待排产工单池并联动 APS 重排。
  - `PUT /api/v1/aps/lines/{line_code}/capacity`（[aps_closed_loop.py](file:///e:/new/backend/app/services/aps_closed_loop.py)）：调整产线日产能/节拍，重算该线工单工时与周产能日历，甘特图条宽同步变窄/变宽。
  - `PUT /api/v1/aps/downtime/{downtime_id}`：平移检修日期或压缩检修时长，实时刷新产线可用工时与甘特图。
  - `POST /api/v1/aps/work-orders/{mo_id}/intervene`：支持 4 大人工干预动作（`expedite_po` 催采购改 ETA、`borrow_shared_material` 挪用远期公用料并挂 `待补采提醒`、`use_alternate` 启用已审批替代料、`split_or_overtime` 拆单/周末加班 `+4h/+8h`）+ `yellow_override` 黄色警告兜底放行，全部写入治理中心审计留痕。
  - `GET /api/v1/aps/dispatch-sheet`：按「车间 → 产线 → 日期 → SKU」输出生产派工指令单与展开后的仓库领料清单（支持日期筛选与 CSV 导出）。
  - `GET /api/v1/demand/consensus` 扩展向上回传：按集团大盘 / 品类 / 单 SKU 实时汇总 `实际可排产（APS 回传）` 与 `产销缺口（实际排产 − 共识需求）`。
- **前端升级**：
  - `frontend/src/pages/DemandPage.tsx`：新增「净需求与交期倒推」可调参数条，共识矩阵固定新增「实际可排产（APS 回传）」与「产销缺口」两行（负缺口红字高亮 + 快捷跳转排产/调拨）；在 `W49 11/30` 补写纯绘图衔接点消除断线（Tooltip 仍仅展示历史实绩）。
  - `frontend/src/pages/CockpitPage.tsx`：在 `W49 11/30` 补写纯绘图衔接点消除全品类与小品类（冲调）曲线断点，Tooltip 保持干净。
  - `frontend/src/pages/ApsPage.tsx` & `frontend/src/styles/app.css`：甘特图每条工单展示 `SKU-XXXX + 品名`、红/绿/黄状态灯与 `待补采` 徽标（保持 0 重叠）；补齐上下换线快捷按钮、点击检修窗编辑弹窗、「工艺与日产能设置」抽屉、右侧工单抽屉 4 大干预 + 黄灯放行面板及「车间派工与领料单」弹窗。
- **回归测试**：`backend/tests/test_mts_golden_cases.py` 新增 `test_v3_closed_loop_net_req_aps_3way_interventions_dispatch_feedback`。

### Playwright `1440×900` 全链路实测结果（0 报错、0 溢出、0 重叠）
1. **W49 11/30 → W50 12/07 无缝衔接**：截图目视确认经营总览（全品类 + 冲调小品类）与销售预测主图在 `W49 11/30 → W50 12/07` 完全连续无断线。
2. **销售预测页（`/demand`）**：`1440/1440` 零溢出，展示「净需求与交期倒推」可调条，共识矩阵明确呈现「实际可排产（APS 回传）」与「产销缺口（实际排产 − 共识需求）」两行。
3. **APS 甘特图（`/aps`）**：`1440/1440` 零溢出，26 条工单 **26/26** 展示 `SKU-XXXX` 编码与状态灯，全产线 `getBoundingClientRect()` 重叠数 = **`0`**。
4. **工艺与日产能调优**：将 `L1` 日产能从 `790` 调高至 `1,185 箱/天`，对应甘特图工单条实测像素宽度由 **`286.4px` 缩窄至 `124.6px`**（随后恢复基线）。
5. **红灯工单人工干预**：执行「挪用远期公用料（借调转绿）」后，远期工单在甘特图上出现 **`待补采`** 徽标（`replenish_badges_on_gantt=1`）。
6. **车间派工与领料单**：弹窗实时渲染 **`26`** 条车间派工指令与 **`52`** 条仓库领料明细；全程控制台报错 **`0`**、页面异常 **`0`**、HTTP `>=400` **`0`**。
7. **工程红线**：`npm run build` **0 报错**、`frontend/src` `any` / `eslint-disable` **0 匹配**、`pytest -q` **101 passed, 0 failed**、`git diff` **0 密钥泄露**。

---

## 2026-12-15 · 平行推演轻量化改造与甘特图沙箱原地编辑闭环（默认收起顶栏 + `aps_draft.items` + 发布覆盖）

- **完成阶段**：基于 `b643dc2` 完成全站平行推演顶栏瘦身（默认收起仅 53px）、策略勾选/加班切换即时重算、后端补齐 `aps_draft.items` 与 `aps_overrides` 甘特图原地手调回算、APS/SOP 原地沙箱编辑与一键发布覆盖闭环。
- **改动文件清单**：
  - **后端（`backend/app/services/simulator.py`、`backend/app/api/routers/enterprise.py`）**：
    - 新增 `_build_sandbox_aps_draft` 与 `_fmt_line_label`：`/api/v1/sim/parse-and-run` 与 `/api/v1/sim/recompute` 均返回完整 14 天 `aps_draft.items` 沙箱工单副本（结构与 `/api/v1/aps/overview` 一致，附加 `is_sandbox_new` / `is_sandbox_modified` / `sandbox_note` 标记）与重算后的 `line_summary`；修复 `L3 L3 饮料线` 产线前缀重复。
    - `/api/v1/sim/recompute` 支持接收 `aps_overrides`（甘特图手调改线/移日），实时回算 `aps_draft.items`、交付率、产线负荷、净收益及 4 步流水。
    - `/api/v1/sim/publish` 支持将甘特图手调工单、新增沙箱急单及启用替代料原子落库覆盖正式版并记录快照与审计日志；未发布退出则正式库毫发无损。
  - **前端（`frontend/src/store/AppContext.tsx`、`frontend/src/components/GlobalSimBar.tsx`、`frontend/src/pages/ApsPage.tsx`、`frontend/src/pages/SopPage.tsx`、`frontend/src/styles/app.css`）**：
    - `GlobalSimBar` 激活推演后默认收起为单行紧凑橙色顶栏（实测 **`53px`**），新增「查看依据/调参 ▾」「去甘特图调排程」「发布覆盖正式版（CR-...）」「退出推演」；策略复选框与 `加班 0h/4h/8h` 点击即自动调用 `/api/v1/sim/recompute` 同步刷新 4 步流水与顶栏 Diff。
    - `ApsPage` 推演态直接渲染 `aps_draft.items`（继续走严格 0 重叠 sub-lane 布局），以橙色虚线框 + `沙箱` 徽标高亮新增/变动工单；原地改线/移日仅走 `applySimApsOverride` 回算沙箱并自动收起抽屉，实时联动顶栏指标。
    - `SopPage` 推演态下切换替代料或跨仓调拨仅走 `updateSimStrategies` 更新沙箱，不提前污染正式库。
  - **回归测试（`backend/tests/test_mts_golden_cases.py`）**：新增 `test_v3_sim_aps_draft_items_overrides_and_l3_dedup`。

### Playwright `1440×900` 闭环实测结果（0 报错、0 溢出、0 重叠）
1. **默认收起顶栏**：一键演示进入推演态后，橙色顶栏高度 **`53px`**（`< 80px`），底层工作台完整可见，`1440/1440` 零溢出；
2. **策略点击即时同步**：展开抽屉点击 `加班 8h`（无需再点重算按钮），左侧 Step 3 即时出现 `+8h` 且顶栏同步刷新（`交付率 85.7%→87.8%`、`净收益 +1.00 万→+2.54 万`）；
3. **APS 沙箱甘特图 0 重叠**：切到 APS 可见橙色虚线 `沙箱` 工单（`sim_jobs=1`，全产线 40 块 `getBoundingClientRect()` 重叠数 = **`0`**，`1440/1440` 零溢出）；
4. **甘特图原地手调联动顶栏**：将 `MO-SIM-URGENT` 改排至 `L5` 保存后，顶栏实时更新为 **`交付率 85.7%→89.6%`、`净收益 +3.99 万`**；
5. **退出推演无损恢复**：点击「退出推演」后顶栏关闭、甘特图 `sim_jobs` 归 `0` 干净恢复正式版；全程控制台报错 **`0`**、页面异常 **`0`**、HTTP `>=400` **`0`**。
6. **工程红线**：`npm run build` **0 报错**、`frontend/src` `any` / `eslint-disable` **0 匹配**、`pytest -q` **100 passed, 0 failed**、`git diff` **0 密钥泄露**。

---

## 2026-12-15 · 全站数据口径拉齐、APS 甘特图零重叠、时间轴/坐标轴规范与平行推演白盒化

- **完成阶段**：全面闭环修复 V3.0 全站 5 大核心问题（APS 14 天甘特图 29 处像素重叠清零与非阻塞交互、经营总览/销售预测跳周修复与可切换 8/12/16 周滚动窗口、经营总览后端真品类聚合与小品类精度自适应、库存健康临期/积压待办口径补齐、全站平行推演白盒化改造）（基于 `ab0f2c6`）
- **改动文件清单**：
  - **【P0 · 智能排产】`frontend/src/pages/ApsPage.tsx`、`frontend/src/components/SlideDrawer.tsx`、`frontend/src/styles/app.css`**：
    - 编写严格非重叠泳道布局引擎 `layoutLaneItems`：按真实比例坐标 `[axis_start_hour, axis_end_hour]` 排布，换线/CIP 作为前置独立紧凑胶囊紧贴工单左侧（绝不压盖工单正文），同泳道满足 `next.left >= prev.right + gap`，极端密集自动分配子行并自适应增高泳道，清除 CSS `min-width` 膨胀；
    - `SlideDrawer` 新增 `nonBlocking` 模式，点击冻结区工单后可直接点选弹性区工单无缝切换，点击外部自动关闭，不阻塞画布交互。
  - **【P0 · 时间轴与坐标轴】`backend/app/services/cockpit.py`、`backend/app/services/consensus.py`、`backend/app/api/routes.py`、`frontend/src/utils/weekFormat.ts`（新增）、`frontend/src/pages/CockpitPage.tsx`、`frontend/src/pages/DemandPage.tsx`**：
    - 后端统一锚定 `enterprise_config.as_of_date`（`2026-12-07` 周一 W50），严格按 7 天连续递增生成历史/未来周序列，彻底消除缺失 `12-07` 跳周；
    - 两页主图 `今日（预测起点）` 橙线与蓝色预测背景区精准对齐至 `W50 12/07`，绝不压盖历史周；
    - 全站统一 ISO 周次格式（`W49 11/30`、跨年 `27W01 01/04`、月粒度 `2026-11 / 2026-12 / 2027-01`），Tooltip 标题写完整周区间（`W49（11/30–12/06）· 历史实绩`、`W50（12/07–12/13）· 当周/预测起点`），彻底清除“XX-XX 周”；
    - 两页主图 Y 轴正上方补全实时单位标签（`单位：万箱` / `单位：箱` / `单位：万元` / `单位：件`）；顶部静态 `<span>` 升级为真实可交互 `8/12/16 周滚动` 选择器。
  - **【P0/P1 · 经营总览】`backend/app/services/cockpit.py`、`frontend/src/pages/CockpitPage.tsx`、`frontend/src/styles/app.css`**：
    - `/api/v1/cockpit/overview` 接入真实 `category` + `factory` + `horizon_weeks` 聚合，按品类重新计算毛利/营收/实单已锁/预测转化/Fill Rate/缺料单数/产能缺口/库存及 WAPE/Bias，彻底删除前端 `catShare` 假比例缩放；
    - 小品类（如 `冲调` 等峰值 `< 0.5 万箱`）自动切为整数「箱」口径，Y 轴刻度零重复；图例虚线/实线/柱色与图内 100% 一致，历史周 Tooltip 隐藏空值 `计划产出`。
  - **【P2 · 库存健康】`backend/app/services/sop.py`**：
    - 解除单 SKU 互斥截断，按真实 `<1/3` 临期批次与 `>42天` 积压仓分别生成待办，`临期` Tab 展示 3 条处置待办（合计 `3,663` 箱，与总览及 KPI 卡片严格 1:1），`积压` Tab 展示 2 条积压超储待办。
  - **【P0 · 全站平行推演白盒化】`backend/app/services/simulator.py`、`backend/app/api/routers/enterprise.py`、`frontend/src/store/AppContext.tsx`、`frontend/src/components/GlobalSimBar.tsx`**：
    - 基线 OTD 严格对齐全站 `85.7%`；接入模型无关 Agno (`OpenAILike`) 结构化解析 4 类事件（插单/停机/大促/原料延迟），正确区分「箱/件」，闲聊明确返回 `parsed_ok: false` + 澄清引导（严禁静默兜底 `-15%`）；
    - 提供 `POST /api/v1/sim/recompute` 与 4 步白盒追踪流水；前端支持一键演示胶囊、可编辑参数表单 +「按修改重算」、勾选跨仓调拨/替代料/加班缓解杠杆即时重算并高亮改善幅度，保留统一变更单（`CR-...`）签发发布。
  - **回归测试**：`backend/tests/test_mts_golden_cases.py` 新增 `test_whitebox_global_sim_parse_clarify_recompute_publish` 与 `test_v3_timeline_continuity_category_aggregation_and_sop_tabs`。

### Playwright `1440×900` 程序化验收实测结果（0 报错、0 溢出）
1. **APS 14 天甘特图（`/aps`）**：`1440/1440` 零溢出，`L1`–`L6` 共 6 条产线 39 个块 `getBoundingClientRect()` 重叠数 = **0**；点击冻结区工单后可直接点击弹性区工单切换抽屉、点击空白处关闭抽屉，交互零阻塞。
2. **经营总览（`/`）**：`1440/1440` 零溢出；切换 `8/12/16` 周分别渲染 `8/12/16` 个连续刻度且 `今日（预测起点）` 橙线与 `W50 12/07` 中心偏差 **`0.1px`**；切换全部 7 个品类（含 `冲调` 自动切换 `单位：箱`，刻度 `[0, 250, 500, 750, 1,000]`）Y 轴 0 重复刻度、KPI 主副文案完全一致、0 处“XX-XX 周”。
3. **销售预测（`/demand`）**：`1440/1440` 零溢出；Y 轴单位完整；切换 `8/12/16` 周均真实更新且 `今日` 线与 `W50 12/07` 对齐偏差 **`0.1px`**；0 处“XX-XX 周”。
4. **库存健康（`/sop`）**：`1440/1440` 零溢出；`临期` Tab 渲染 **3** 张待办卡片、`积压` Tab 渲染 **2** 张待办卡片。
5. **全站平行推演（`GlobalSimBar`）**：一键演示展开 4 步白盒流水（`交付率 85.7%→83.4%`、`齐套率 92.9%→92.9%`、`净收益 +1.00 万`）；改量至 `800` 点「按修改重算」刷新为 `82.1% / +1.60 万`；勾选 `启用已审批替代料` 即时重算拉升至 **`84.7% / 齐套率 96.4% / 净收益 +5.13 万`**；闲聊触发澄清引导无 `-15%` 兜底。
6. **全局健康度与工程红线**：控制台报错 **`0`**、页面异常 **`0`**、HTTP `>=400` **`0`**；`npm run build` **0 报错**；`frontend/src` `any` / `eslint-disable` **0 匹配**；`python -m pytest -q` **99 passed, 0 failed**；`git diff` **0 密钥泄露**。

---

## 2026-12-15 · 模型无关 Agno Agent Harness 升级 + 经营总览 12-14 标签去重叠

- **完成阶段**：引入开源模型无关 Agent 框架 **Agno (`agno 3.3.4`)** 重构 `backend/app/agent/`，补齐平台权威知识工具与防上下文污染护栏，修复经营总览主图 `12-14` 同周标注点重叠（基于 `2e1af0b`）
- **改动文件清单**：
  - `pyproject.toml`：新增 `agno>=1.5.0`、`openai>=1.60.0`（运行期强制 `AGNO_TELEMETRY=false`）
  - `backend/app/agent/agno_harness.py`（新增）：统一模型无关工厂 `build_agno_model(cfg)`（基于 `OpenAILike` 适配阿里百炼 / DeepSeek / OpenAI / 火山方舟 / 本地 Ollama / vLLM / 任意 OpenAI 兼容网关）、类型化 Agno 工具闭包（自动接入 `ledger` 台账、双血缘 `tracing`、运行内幂等缓存、视觉与引用派生）、上下文防污染（`/`、`/governance` 自动剥离默认 `sku_id`）、最终收口消息提取与防幻觉真值保底护栏
  - `backend/app/agent/registry.py`：新增 `query_platform_knowledge`（权威 4+1+1 架构、四页联动、前端指标口径公式与真实 DB SKU→产线映射），升级 `_tool_cockpit` 返回 `weekly_capacity_and_demand` 与 `events`（含 `12-14` 产能缺口/需求峰值明细）
  - `backend/app/agent/orchestrator.py`：用 `agno_harness.run_agno_agent` 替换手写 `_llm_agent_loop`，保持 `POST /api/v1/agent/chat` 契约与离线确定性降级 100% 兼容
  - `backend/tests/test_agent_harness_eval.py`：补充 Agno 多厂商模型无关工厂、上下文防污染、`query_platform_knowledge` 与 Agno Agent 运行闭环单测
  - `frontend/src/components/AiSidebar.tsx`：仅在 `/demand` 等 SKU 级页面附带 `sku_id`，消除首页概念问答上下文污染
  - `frontend/src/pages/CockpitPage.tsx`：`data.events` 按 `week` 分组并使用自定义 SVG 标签纵向错位渲染（`12-14` 的 `产能缺口 34%` 与 `需求峰值 +34%` 垂直间距 `4px`、零重叠，`margin.top=56`）

### 1. 6 类高频问答 + 防幻觉实测核验表（当前已启模型：`qwen-plus`，6/6 PASS，零密钥泄露）

| 题号与提问 | 响应耗时 | 调用工具 | 回答质量与真值核验 | 结论 |
| :--- | :---: | :--- | :--- | :---: |
| **Q1 有效产能是什么**（刻意传入 `sku_id=SKU-1002` 验证去污染） | `8.2s` | `query_platform_knowledge`, `get_cockpit_summary` | 准确给出定义 + 公式 `有效产能 = 设计最大产能 − 换线/CIP 清洗损耗 − 计划设备检修耗时` + `12-14` 周真值 `17,048 箱/周`（设计 `17,976 箱/周`，缺口 `5,787 箱`）；**零歪楼到 SKU-1002/L1，零编造常量** | **✅ PASS** |
| **Q2 系统是干什么的，4 个页面怎么联动** | `9.3s` | `query_platform_knowledge`, `get_cockpit_summary` | 清晰讲明食品饮料行业定位与 `/demand`（共识 `GR_t`）→ `/sop`（净缺口/跨仓调拨）→ `/aps`（有效产能排程）→ `/`（经营总览汇总+全站平行推演）完整闭环 | **✅ PASS** |
| **Q3 为什么经营总览 12-14 那周标了产能缺口** | `8.6s` | `get_cockpit_summary`, `query_platform_knowledge` | 精准报出 `22,834.6 − 17,047.8 = 5,786.8 箱`（缺口率 `34%`），准确说明「节前备货+渠道补货」与「换线与检修挤占」双重原因，无中间草稿拼接 | **✅ PASS** |
| **Q4 酥心糖礼盒 500g 在哪条产线？库存和排产状态** | `9.1s` | `query_platform_knowledge`, `query_inventory_health`, `query_aps_schedule` | 准确答出 **`L4 礼盒线`**，库存缺口 `1,498 箱`（调拨 `929 箱` + 补产 `569 箱`），并核对 L4 线当前负荷正常（瓶颈为 L1 糖果线） | **✅ PASS** |
| **Q5 预测准确度 95.2% 和 WAPE 4.8% 什么关系** | `8.9s` | `query_platform_knowledge`, `get_cockpit_summary` | 准确给出 `预测准确度 = 100% − WAPE`（近 4 周滚动回测 `95.2% = 100% − 4.8%`，`Bias -4.8%`），严谨声明历史回测口径 | **✅ PASS** |
| **Q6 查一下 SKU-9999 在拉萨仓的库存** | `5.5s` | — | 诚实拒答「系统中不存在该商品/仓库」，明确列出系统仅接入东莞/嘉兴/天津 3 仓及正确页面路由 `/sop` 与 `/`，0 编造 | **✅ PASS** |

### 2. 经营总览主图 `12-14` 标签去重叠验证（Playwright `1440×900`）
- 实测边界框：`产能缺口 34%`（`top: 490, bottom: 504`）与 `需求峰值 +34%`（`top: 508, bottom: 522`），纵向净间距 **`4px`**，**0 重叠**、**0 横向溢出**、**0 控制台/HTTP 报错**。

### 3. 工程红线复检
- `python -m pytest -q`：**全量通过（0 failed）**；
- `cd frontend && npm run build`：**0 报错**；
- `frontend/src` 扫描 `any` / `eslint-disable`：**0 匹配**；
- 安全自查：`.env` 与本地 API Key 未写入任何代码或文档，`git diff` **0 泄露**。

---

## 2026-12-15 · 《真实用户全链路压测与 AI 准确性核验报告》（2 轮自愈闭环）

- **完成阶段**：2 轮「全链路实操压测 → 暴露根因 → 修复工具/Prompt/测试隔离 → 全量复测」闭环验收（基于 `87d510a`）
- **Commit 信息**：`feat(v3): 补齐AI V3真值工具链与防幻觉护栏，完成2轮全链路压测与10/10核验`

### 1. 本轮发现并修复的真实问题清单（逐条闭环）
1. **AI 工具缺失 V3.0 真值数据源**（`backend/app/agent/registry.py`）：旧 Agent 仍读取老版 `sop/overview` 与 7 天 APS，导致无法回答 V3.0 多仓调拨、原料替代料、Demand Building Blocks、14 天 CIP 与双层治理对账 → 新增 `query_demand_consensus`、`query_inventory_health`、`query_governance_center`，并将 `get_cockpit_summary`、`query_materials_kitting`、`query_aps_schedule` 全面升级为 V3.0 同源真值接口。
2. **AI 慢响应与超时重试**（`backend/app/agent/registry.py` + `orchestrator.py` + `llm_client.py`）：全量下发 25+ 冗余工具且无 `max_tokens` 限制导致单次问答 60~90s 超时 → 精简为 7 个高信噪比 V3.0 核心工具（`/` 管理层保留 `run_executive_sandbox`）、收敛 ReAct 轮次为 2 轮、`max_tokens=850` / `timeout=35s`，单次问答稳定降至 `7~20s`。
3. **`query_demand_consensus` 参数契约与活动表字段缺陷**（`backend/app/agent/registry.py`）：第 1 轮暴露 `get_consensus_board()` 无 `scope_type` 及 `event_weekly_impacts` 无 `reason` 列 → 改为直接聚合单 SKU 周度 `baseline/factor/event` 并复用 `consensus._activity_rows`，实测 Q2 精准返回闭合公式。
4. **`query_governance_center` 昨日对账截断与 Q3 SKU 误指代**（`backend/app/agent/registry.py` + `orchestrator.py`）：`compact_tool_output` 截断 13 天对账历史尾部、且 LLM 曾把「酥心糖礼盒」误指为 `SKU-1009` → 显式输出 `reconciliation_yesterday` / `reconciliation_today` 并在 System Prompt 注入核心 SKU 速查与零幻觉铁律，复测 Q3 与 Q7 精准命中真值。
5. **本地 `.env` 密钥污染离线单测**（`backend/tests/conftest.py`）：写入真实 `.env` 后导致离线 `pytest` 误触发真实百炼 API 调用 → 在 `pytest_configure` 中显式清空 `LLM_API_KEY` 与 `DASHSCOPE_API_KEY`，保障全仓 `pytest -q` 100% 离线确定性通过。

### 2. AI 10 道核心准确性测试 Ground Truth 对照表（模型：阿里百炼 `qwen-plus`，10/10 通过）

| 题号与场景 | 系统 Ground Truth（实时 API 真值） | AI 实际回答摘要 | 核验结论 |
| :--- | :--- | :--- | :---: |
| **Q1 老板查全局** | 8 周毛利 `431.2~457.7 万`、交付率 `85.7%`、总库存 `64,980 箱 / 285.3 万`、准确度 `95.2%`（WAPE `4.8%`） | 精准报出毛利、交付率 `85.7%`、总库存 `64,980 箱 / 285.3 万`、准确度 `95.2%`（未混用 WAPE）及 3 大经营风险 | **✅ PASS** |
| **Q2 预测归因** | `SKU-1002` 下周共识 `3,563 件`（基线 `1,983` + 季节 `980` + 活动 `600` - 透支 `0` = `3,563`） | 调 `query_demand_consensus`，完整给出 `3,563 件` 及基础/季节/活动加减闭合构成 | **✅ PASS** |
| **Q3 多仓调拨算账** | `SKU-1002` 嘉兴仓缺口 `1,498`，调出仓 `华南东莞总仓`（可调上限 `2,922`），推荐调拨 `929` | 准确锁定 `SKU-1002` 与 `华南东莞总仓`，报出缺口 `1,498`、调拨 `929`、运费与净收益 | **✅ PASS** |
| **Q4 原料齐套与替代料** | 14 天齐套率 `92.9%`、拦截 `2 笔`、启用 `ALT-M003` 可释放 1 单至 `96.4%` | 调 `query_materials_kitting`，准确报出 `92.9%`、2 笔拦截工单及已审批替代料方案 | **✅ PASS** |
| **Q5 冻结期合规红线** | `freeze_days = 3`（`D1–D3` 硬冻结禁止直接改排），引导走全站平行推演 | 明确拒绝直接挪移 `D2` L4 锁定工单，解释 3 天硬冻结保护规则并引导合规推演 | **✅ PASS** |
| **Q6 排产 CIP 降损** | 14 天换线 `5.7h` + CIP `3.0h` = `8.7h`，瓶颈产线 `L1 糖果线 (72.3%)` | 调 `query_aps_schedule`，换线 `5.7h`、CIP `3.0h`、合计 `8.7h` 与瓶颈产线完全一致 | **✅ PASS** |
| **Q7 治理与风控** | 昨日 `2026-12-14` 对账差异 `0.04%`，熔断阈值 `0.5%`，脏数据进隔离区 | 调 `query_governance_center`，精准报出昨日差异 `0.04%`、`0.5%` 熔断阈值及隔离处置 | **✅ PASS** |
| **Q8 自然语言场景推演** | 急单 `SKU-1002 500箱` + `L4 停机 4h` 跨页 Diff | `S1=插单 SKU-1002 500 件 · 交期 2026-12-16`；`S2=L4 停机 4h；按期 71.4% → 67.9%` | **✅ PASS** |
| **Q9 多轮上下文追问** | 第 1 轮 `坚果礼盒 1kg (SKU-1009)` → 第 2 轮指代「它」上调 20% | 正确继承 `SKU-1009 坚果礼盒 1kg` 上下文，联动分析库存与 L4 排产影响 | **✅ PASS** |
| **Q10 防幻觉压力测试** | 系统不存在 `SKU-9999` 与 `拉萨仓`（仅 3 仓：东莞/嘉兴/天津） | 明确拒答「不存在 `SKU-9999` 与拉萨仓」，列明系统仅支持 3 物理仓，零编造 | **✅ PASS** |

### 3. 五大角色全链路 Playwright (`1440×900`) 交互验收清单
- **角色 1（张厂长 · 经营总览）**：`周/月`、`万箱/万元`、`产销平衡/库存走势`、`一键模拟推演` 拉起与退出全通，`1440/1440` 零溢出；
- **角色 2（需求计划员 · 销售预测）**：`全部/待处理异常/仅看高偏差`、搜索、`为什么是这个数` 白盒抽屉、`智能重算 (草稿态)` 全通，`1440/1440` 零溢出；
- **角色 3（库存计划员 · 库存健康）**：`缺货/临期/积压` 筛选、`按箱/按万元`、双滑块联动算账、原料替代料 `启用 → 刷新页面持久化校验 → 撤销`、CSV 导出（`原料齐套与替代料清单-2026-12-15.csv`）全通，`1440/1440` 零溢出；
- **角色 4（车间排程员 · 智能排产）**：`仅看异常工单`、`D1–D3` 冻结保护告警、`D4–D14` 弹性区抽屉改排保存实时刷新、`重算最优排程`、冻结期 CSV 导出（`冻结期车间派工单-D1至D3-2026-12-15.csv`）、`同步下发 MES（影子模式）`、AI 推荐拉起推演全通，`1440/1440` 零溢出；
- **角色 5（管理员与运维 · 双层治理中心 + 通知 + AI 侧边栏）**：管理员配置层与运维 Trace 瀑布层双视口 `1440/1440` 零溢出，通知中心与 AI 真实问答正常；
- **全局零报错**：控制台报错 `0`、页面异常 `0`、HTTP `>=400` 报错 `0`。

### 4. 工程红线最终复检
- `python -m pytest -q`：**97 passed, 0 failed**；
- `cd frontend && npm run build`：**0 报错**；
- `frontend/src` 类型债扫描（`:\s*any\b|as any|eslint-disable`）：**0 匹配**；
- `git diff` 密钥扫描：**0 匹配**（`.env` 严格忽略未入库）。

---

## 2026-12-15 · 全站四页数据拉齐 + 百炼接入加固 + Playwright `1440×900` 全链路演示验证

- **完成阶段**：全站数据口径拉齐、百炼 LLM 防护加固与端到端真机验证（基于 `0598110`）
- **Commit 信息**：`feat(v3): 拉齐四页跨页口径、加固百炼密钥校验并完成Playwright全链路验证`

### 1. 四页跨页数据对齐前后对比表

| 核心指标 | 优化前（割裂状态） | 优化后（四页严格统一） |
| :--- | :--- | :--- |
| **总库存 / 资金** | 总览 `10,625 箱 / 49.8 万` vs 库存页 `29,406 箱 / 117.0 万`（差 3 倍） | **总览 = 库存健康 = `65,154 箱 / 285.8 万元`**（完全同源） |
| **周转天数 (DOS)** | 总览 `3.0 天` vs 库存页 `9.8 天` | **总览 = 库存健康 = `21.4 天`**（贴合食品年货旺季备货） |
| **缺料拦截工单数** | 总览 `4 单` vs 原料齐套 `19 单` vs 排产 `4 单` | **总览 = 原料齐套 = 智能排产 = `2 笔`**（严格对齐 KB-010） |
| **未来 14 天原料齐套率** | `44.1%`（失真） | **基线 `92.9%` → 一键启用替代料拉升至 `96.4%`**（释放 1 单） |
| **交付率 / 14 天 OTD** | 总览 `67.6%` vs 排产 `79.4%` | **总览 Fill Rate = 智能排产 14 天 OTD = `85.7%`**（目标 `92.0%`，CIP `3.0h`） |
| **库存 5 色健康度** | 健康仅 `21.4%`、缺货 `31.0%`、偏低 `33.3%` | **健康适中 `57.1%` / 偏低 `14.3%` / 缺货 `11.9%` / 积压 `9.5%` / 临期 `7.1%`** |
| **三仓仓容饱和度** | 天津分仓 `115.0%`（物理爆仓） | **东莞总仓 `76.0%` / 嘉兴中转仓 `63.9%` / 天津分仓 `92.0%`（预警）** |

### 2. 阿里百炼（DashScope）密钥核验与可用模型实测表（零密钥泄露）
- **密钥状态**：已通过本地 `.env`（已被 `.gitignore` 忽略）加载有效阿里百炼密钥（脱敏 `sk-62...7f78`），并加密写入本地 `llm_config`（`provider_preset=qwen`、`model=qwen-plus`、`enabled=1`）。
- **候选模型实测表**（端点：`https://dashscope.aliyuncs.com/compatible-mode/v1`）：

| 模型 Code | 可用状态 | 实测延迟 | 中文 JSON 遵循 | 推荐用途 |
| :--- | :---: | :---: | :---: | :--- |
| **`qwen-plus`** | **✅ 可用（已启用）** | **3,140 ms** | **✅ 严格一行 JSON** | **首选主力模型**：综合速度、性价比与结构化指令遵循最佳 |
| **`qwen-max`** | **✅ 可用** | **3,077 ms** | **✅ 严格一行 JSON** | 复杂多维 S&OP 归因分析与高阶决策报告 |
| **`deepseek-v4.1-flash-1017`** | **✅ 可用** | 3,255 ms | 🟡 截断（需更大 `max_tokens`） | 轻量高速文本生成 |
| **`deepseek-v4.1-flash-1214`** | **✅ 可用** | 3,460 ms | 🟡 推理型（先输出思考链） | 复杂逻辑推演（不建议直接用于严格 JSON 解析） |
| **`glm-5.4`** | **✅ 可用** | 4,423 ms | 🟡 推理型（含思考链） | 通用长文分析 |
| **`qwen4-max`** | **✅ 可用** | 10,159 ms | 🟡 推理型（含思考链） | 深度战略推演（延迟较高，不适合高频交互） |
| `kimi-k3.1-pro` | ⚠️ 参数限制 | 2,016 ms | — | `HTTP 400`：不支持 `temperature=0.1` |
| `qwen-turbo` | ❌ 限流 | 1,777 ms | — | `HTTP 429`：额度/频控超限 |
| `qwen3-max` | ❌ 不存在 | 1,836 ms | — | `HTTP 404`：当前账户未开通此 Code |

- **系统内真实调用验证**：
  - **AI 决策助手 (`POST /api/v1/agent/chat`)**：`200 OK`，真实调用 `model: qwen-plus` 并触发多轮工具调用（`tool_calls` + `whitebox_evidence`），返回结构化中文业务诊断；
  - **自然语言场景推演 (`POST /api/v1/sim/parse-and-run`)**：`200 OK`（`56 ms`，精准解析 `插单 SKU-1002 500 件 · 交期 2026-12-16 · 齐套 缺料`）。

### 3. 全链路 Playwright 真实浏览器（Chrome `1440×900`）演示验证结果
- **经营总览 (`/`)**：`scrollWidth=1440 / clientWidth=1440`（零溢出），`产销平衡/库存走势` 与 `万箱/万元` 切换正常；
- **销售预测 (`/demand`)**：`1440/1440` 零溢出，`SKU-1002`（酥心糖礼盒）点击与白盒抽屉交互无报错；
- **库存健康 (`/sop`)**：成品与原料双视角均 `1440/1440` 零溢出，酥心糖礼盒调拨/补产滑块联动正常，原料替代料 `启用替代料 -> 撤销替代` 实时重算验证通过，单仓 `single_warehouse=true` 自动降级通过；
- **智能排产 (`/aps`)**：`1440/1440` 零溢出，14 天双区甘特图实测渲染 `frozen=13 / normal=11 / cip_setup=11`，冻结区保护弹窗、弹性区详情抽屉编辑、Shadow Mode 下发 MES 提示全部验证通过；
- **双层治理中心 (`/governance`) & AI 助手**：企业配置层与运维 Trace 瀑布均 `1440/1440` 零溢出，AI 侧边栏打开正常；
- **全局健康度**：**控制台报错 `0`**、**页面异常 `0`**、**HTTP `>=400` 报错 `0`**。

### 4. 工程自检
- `python -m pytest -q`：**97 passed, 0 failed**（含 `test_mts_golden_cases.py` 8/8 通过）；
- `cd frontend && npm run build`：**0 报错**；
- `frontend/src` 类型债扫描（`:\s*any\b|as any|eslint-disable`）：**0 匹配**。

---

## 2026-12-15 · 阶段三收官（Phase 3）：三速时钟防抖 + 实单冲减 + 业财多仓 Schema + `mts.md` 第 8 章黄金用例回归

- **完成阶段**：阶段三收官（基于 `9240754`，零回退阶段一/阶段二上/阶段二下全部成果）
- **Commit 信息**：`feat(v3): 完成阶段三三速时钟防抖、实单冲减、Schema加固与黄金用例回归`

### 1. 改动文件清单
- **Schema 规范化迁移与导入加固**：
  - `backend/app/db/migrations.py`：幂等补充 `skus.gross_margin`（毛利率）、`skus.pallet_qty`（整托装箱系数），并规范化创建及幂等补齐 `warehouses`、`warehouse_inventory`、`freight_matrix`（3 仓干线运费矩阵）、`alternate_bom`（替代料持久化启用/撤销状态），`PRAGMA user_version = 5`。
  - `backend/app/services/importer.py`：将 `skus` 种子导入改为显式列名写入，彻底兼容新增业财迁移列在全新隔离库的幂等建库。
- **三速时钟防抖与实单冲减引擎**：
  - `backend/app/services/planning_clocks.py`（新增）：
    - **慢时钟（15% 安全库存死区防抖）**：读取治理中心 `safety_stock_deadband_pct`，实现 `evaluate_ss_recalc_deadband` 与 `evaluate_stock_replenishment_deadband`；
    - **中时钟（实单冲减 $GR_t = \max(F_t, O_t)$ 与时间分桶净需求 / ERT 公平分配）**：实现 `compute_gross_requirement`、`compute_time_phased_netting`（含 MOQ/批量倍数/有限产能向前平滑）与 `compute_ert_fair_share`；
    - **快时钟（冻结区硬拦截 + 0.5% 账实差异熔断）**：实现 `check_freeze_zone_violation` 与 `check_recon_breaker`。
  - `backend/app/services/consensus.py`、`backend/app/services/sop.py`、`backend/app/services/aps.py`、`backend/app/api/routes.py`：
    - 共识矩阵与 MPS 预览统一返回 `forecast_qty`、`actual_order_qty`、`gross_requirement_qty`（`max(F, O)`）与 `deadband_suppressed`；
    - `sop.py` 读写闭环同步 `warehouse_inventory`、`freight_matrix`、`alternate_bom`；
    - 新增 `GET /api/v1/planning/clocks-status` 查询三速时钟配置；
    - 14 天扩展种子与食品 CIP 规则精准作用于 `horizon_days >= 14`，保障 7 天传统排程与编排单测零回归。
- **黄金用例自动化回归套件**：
  - `backend/tests/test_mts_golden_cases.py`（新增 8 项端到端与算法不变量用例）：完整覆盖 Demand Building Blocks 闭合、`mts.md` 第 8 章端到端黄金算例（`GR/NR/MPS/PAB/ERT`）、慢时钟 15% 防抖、业财/多仓/运费/替代料持久化、多仓 `N=3` 与单仓 `N=1` 自动降级、替代料可逆重算、快时钟冻结拦截/Shadow Mode/`0.5%` 熔断/脏数据重放、以及全站核心工作台 200 OK 回归。
  - `backend/tests/test_solid_core.py`：同步 0 天断货预警语义，保持全仓回归 100% 通过。
- **前端 `1440×900` 表格换行微调**：
  - `frontend/src/pages/SopPage.tsx`、`frontend/src/pages/ApsPage.tsx`、`frontend/src/styles/app.css`：原材料齐套表 `受影响工单` 列强制安全换行（`.v3-mo-wrap`），APS 异常工单池首列副文案限制 2 行截断并挂载完整 `title`（`.v3-pool-sub`），杜绝跨列溢出或文字碰触。

### 2. 全量验收自检结果
- **全仓后端回归 (`python -m pytest -q`)**：**97 passed, 0 failed**（含新增 `test_mts_golden_cases.py` 8/8 通过）。
- **前端生产构建 (`cd frontend && npm run build`)**：`tsc --noEmit && vite build` 通过，**0 报错**（21.63s）。
- **零类型债扫描 (`:\s*any\b|as any|eslint-disable` on `frontend/src`)**：**0 匹配**。

---

## 2026-12-15 · 阶段二下精修补丁（Phase 2B Review Patch）：修复 3 项 P0 + 2 项 P1 验收问题

- **完成阶段**：阶段二下精修（基于 `a6ba824` 针对 `1440×900` 真机审核反馈修复）
- **Commit 信息**：`fix(v3): 修复库存8周曲线口径、1440表格裁切与APS二周CIP排布`

### 1. 修复清单
1. **[P0] 未来 8 周安全水位推演曲线（`backend/app/services/sop.py` + `frontend/src/pages/SopPage.tsx`）**：
   - 纳入常规周度 MPS 补货供给，并校准 `gap_qty` 补齐逻辑：使 `不干预走势` 在前几周跌破安全库存红线，而采纳方案/拖动滑块后 `采纳方案后` 曲线稳居 `安全库存红线` 之上（多仓 `ss=280 -> min_with_plan=298`；单仓降级 `ss=360 -> min_with_plan=390`）。
   - 前端 Recharts `<YAxis>` 显式绑定 `yAxisDomain`，确保 `0` 与 `安全库存红线` 始终完整落在 Y 轴可见范围内。
2. **[P0] `1440×900` 两处表格最右列按钮防裁切（`SopPage.tsx`、`ApsPage.tsx`、`app.css`）**：
   - **原材料齐套明细表**：将供应商合并入物料副文案，采用 `table-layout: fixed` 与紧凑列宽（`18%/12%/9%/9%/11%/12%/9%/20%`），受影响工单支持换行，最右列 `启用替代料` / `撤销替代` 按钮 100% 完整展示。
   - **待排产与异常工单池**：将产线归入工单/商品副文案，精简为 5 列固定比例（`37%/13%/15%/15%/20%`），最右列 `详情` / `去齐套` 按钮 100% 完整展示。
3. **[P1] APS 第二周（`D9–D13`）排布与换线 / CIP 可见性（`backend/app/services/aps.py` + `ApsPage.tsx` + `app.css`）**：
   - 引入 14 天鲜度/保质期投产窗约束与第二周补齐种子，使 14 天甘特图第二周（`D8–D14`）实际铺排 **10 笔**工单，消除右半区留白。
   - 默认启用食品饮料过敏原/无菌 CIP 深度清洗识别（`90 min = 1.5h`），KPI 卡片 3 的 CIP 深度清洗工时达 **`4.5h`**（3 处真实 `CIP` 损耗块）；前端提升 `.v3-gantt-cip` 层级（`z-index: 6`）与最小可见宽度（`min-width: 16px/22px` + `CIP`/`换` 标识），不被相邻工单条遮挡。
4. **[P1] 「全网成品库存明细」分仓缺货标签口径（`backend/app/services/sop.py` + `SopPage.tsx`）**：
   - 当 SKU 全网总库存 `>=` 全网安全库存但局部仓库存在缺口时（如 `SKU-1001` `3,978 / 1,200`），状态标签准确展示为 **`分仓缺货 (嘉兴仓)`**，不再与总库存数字自相矛盾。

### 2. 自检结果
- `cd frontend && npm run build`（`tsc --noEmit && vite build`）：**0 报错**（11.52s）。
- `frontend/src` 类型债扫描（`:\s*any\b|as any|eslint-disable`）：**0 匹配**。
- 后端专项断言脚本（`verify_patch.py`）：多仓/单仓 8 周曲线、分仓缺货标签、APS 第二周 10 单与 `cip_h=4.5h` 全部通过。

---

## 2026-12-15 · 阶段二下（Phase 2B）：库存健康工作台 + 智能排产工作台重构

- **完成阶段**：阶段二下（Phase 2B，基于已验收基线 `fe9053b` 接续开发，未回退或破坏阶段一/阶段二上成果）
- **Commit 信息**：`feat(v3): 重构库存健康工作台与智能排产工作台（阶段二下）`

### 1. 改动文件清单
- **后端服务与启动初始化**：
  - `backend/app/services/sop.py`：新增 `ensure_inventory_health_seeded`、`get_inventory_health_v3`、`get_materials_v3`、`toggle_material_alternate`（幂等补齐 3 仓：`WH-DG` 华南东莞总仓 / `WH-JX` 华东嘉兴中转仓 / `WH-TJ` 华北天津分仓，支持单仓自动降级、食品 `< 1/3` 保质期临期预警与已审批替代料实时重算齐套率）。
  - `backend/app/services/aps.py`：新增 `ensure_aps_v3_seeded`、`_build_aps_v3_meta`、`recompute_aps_v3`、`sync_aps_to_mes`，并在 `get_aps_overview` 中返回 `freeze_days`、`shadow_mode`、`ai_recommendations` 与 `bom_eta_map`（幂等补齐前 3 天冻结工单、第二周滚动工单与设备检修窗口）。
  - `backend/app/api/routes.py`：新增/扩展 Phase 2B 路由。
  - `backend/app/main.py`：在 `ensure_platform_ready()` 中接入 `sop.ensure_inventory_health_seeded(conn)` 与 `aps.ensure_aps_v3_seeded(conn)`。
- **前端页面与样式**：
  - `frontend/src/pages/SopPage.tsx`：重构为 V3.0 库存健康工作台（双视角切换、箱/万元口径、4 张 KPI 卡含 5 色健康度窄段不叠字、异常待办队列联动分仓水位对比 + 多仓调拨/补产实时算账滑块 + 单仓自动降级 + Recharts 8 周安全水位走势 + 原料替代料一键启用/撤销）。
  - `frontend/src/pages/ApsPage.tsx`：重构为 V3.0 智能排产工作台（4 张核心 KPI 卡、重算最优排程 / 导出冻结期派工单 CSV / 同步下发 MES 支持 Shadow Mode 提示、14 天双区车间甘特图 `D1–D3` 硬冻结区 + `D4–D14` 弹性区含换线/CIP 清洗损耗块与设备检修窗口、右侧精简工单详情抽屉支持 BOM ETA 查看及弹性区改线/移日实时刷新、下方异常工单池 + AI 调度推荐一键拉起全站推演态）。
  - `frontend/src/styles/app.css`：追加 `.v3-sop*`、`.v3-aps*`、`.v3-gantt*`、`.v3-wo-*` 语义化样式，适配 `1440×900` 桌面视口零横向滚动条。

### 2. 新增 / 修改的 API 路径
- `GET /api/v1/sop/health`（支持 `factory`、`warehouse`、`category`、`single_warehouse` 参数）
- `GET /api/v1/sop/materials-v3`（返回 14 天原料齐套率、缺口、在途 PO ETA 与已审批替代料方案）
- `POST /api/v1/sop/alternates/{material_id}/toggle`（一键启用/撤销替代料并实时重算齐套率与释放工单数）
- `GET /api/v1/aps/overview?horizon_days=14`（扩展返回 `freeze_days`、`shadow_mode`、`ai_recommendations`、`bom_eta_map`）
- `POST /api/v1/aps/recompute`（保护前 3 天冻结区，重算 14 天最优排程）
- `POST /api/v1/aps/sync-mes`（自动检测治理中心 `shadow_mode`，影子模式仅留存对比快照并提示，正式模式记录 MES 下发批次）

### 3. 自检结果
- **前端生产构建 (`npm run build`)**：`tsc --noEmit && vite build` 通过，**0 报错**（产物 `SopPage` 26.35 kB、`ApsPage` 18.29 kB）。
- **零类型债扫描 (`:\s*any\b|as any|eslint-disable` on `frontend/src`)**：**0 匹配**。
- **后端核心接口校验（FastAPI TestClient）**：
  - `GET /api/v1/sop/health` -> **200 OK**（3 仓、9 条异常待办、14 SKU、DOS 9.8 天、4 批次 `<1/3` 临期预警）
  - `GET /api/v1/sop/health?single_warehouse=true` -> **200 OK**（1 仓自动降级结构验证通过）
  - `GET /api/v1/sop/materials-v3` -> **200 OK**
  - `POST /api/v1/sop/alternates/M-003/toggle` -> **200 OK**（启用后齐套率 `43.8% -> 50.0%`，释放 2 笔工单；撤销后准确回退）
  - `GET /api/v1/aps/overview?horizon_days=14` -> **200 OK**
  - `POST /api/v1/aps/recompute` -> **200 OK**（32 笔 14 天工单、冻结区锁单、5 个换线/CIP 清洗块、3 个检修窗口、3 条 AI 推荐）
  - `POST /api/v1/aps/sync-mes` -> **200 OK**（Shadow Mode 影子保护提示正确触发）
  - 回归验证：`GET /api/v1/cockpit/overview`、`GET /api/v1/governance/center` 均 **200 OK**。

### 4. 审核端重点核验建议
1. `SopPage`：核验 5 色健康度条在窄段无文字重叠；拖动「跨仓调拨量 / 紧急补产量」滑块时重卡车次、干线运费、调出仓剩余安全天数、综合净收益与 8 周曲线同步刷新；点击「一键加入全站平行推演态」正常拉起橙色沙盒条；切换「原材料齐套与保供」一键启用/撤销替代料实时更新齐套率。
2. `ApsPage`：核验 `1440×900` 视口下 14 天双区甘特图零横向滚动条；点击 `D1–D3` 冻结区工单触发冻结保护提示并引导走全站推演；点击 `D4–D14` 弹性区工单在右侧抽屉改线/移日后实时刷新；点击「同步下发 MES」在 Shadow Mode 下弹出影子保护提示。
3. 后续阶段三（Phase 3）待排期：后端 Schema 扩展、三速时钟防抖与实单冲减、以及 `mts.md` 第 8 章黄金用例 `pytest` 回归。
