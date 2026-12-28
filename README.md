# MTS 智能产销决策平台

面向食品快消（FMCG）备货型（MTS）制造企业的 **商用级 AI 原生供应链计划与排产闭环工作台**（演示企业：**东莞鼎峰食品有限公司**，3 工厂 `DG / FS / SZ`、12 条产线 `L1–L12`、统一 `12h/天` 标准班制 `08:00–20:00`、`peak_prebuild_weeks = 6`）。核心打通 **「需求预测与实单冲销 → 效期感知净需求与多级 BOM 建议工单 → 有限产能精细排产（APS）与人机共驾活排产 → 4 表车间派工/领料/催料单下发 & ATP 完工期回传供需」** 完整闭环。

当前系统采用 **5 个顶栏核心工作台（经营总览 / 销售预测 / 库存健康 / 智能排产 / 系统设置）+ 独立决策中心/MPS/齐套/新厂引导视图 + 顶部轻量天气中心与行业情报雷达入口 + 多因子事件篮子推演沙箱 + 右侧可信赖流式 AI 决策助手**，全站成品计量单位统一为 **「箱」**，单一真相源（SSOT）PAB 守恒误差为 `0.0`。

---

## 当前演进状态（Wave 0–57 全栈工程治理与架构棘轮收官）

在完成 V7–V15 业务闭环的基础上，主干 `main` 已完成 **Wave 0–57** 全栈工程化重构与自动化架构棘轮收官封版（前置提交基线 `8dc5cfb`）：

- **严格四层后端架构与零循环依赖（Wave 0–16，`66b9962`）**：
  - 建立 `L0 core (5) → L1 db/repositories (11) → L2/L3 services (114) → api/routers (22 领域路由 + 4 schema 模块)` 单向分层依赖守卫（`test_v14_2_wp14_architecture_guard.py`），零反向导入、零 `A <-> B` 循环依赖；
  - 彻底清零 3 项 Wave 0 后端技术债棘轮（`wave0_ratchet_baseline.json`）：**0** 张多写者数据表（从 59 降至 0）、**0** 处企业名/日期/工厂/SKU/品类/产线业务常量硬编码（仅保留知识库权威分级 `L1~L4`）、12 个核心计划与排程服务 **0** 处墙钟调用 / `random` / 静默 `except`。
- **前端契约零 404 与大页面/大组件系统性瘦身（Wave 17–56）**：
  - 修复前端 4 处失效 API 契约并纳入静态棘轮（`wave17_frontend_ratchet_baseline.json`）：全站 `0` 个 `: any` / `as any` / `<any>`、`0` 处未匹配后端路由的前端 API 调用；
  - 9 个页面中 8 个已 `< 2,000` 行，`ApsPage.tsx` 经 `ApsGanttShell` / `ApsGanttSwimlanes` / `ApsGanttTrackBlocks` / `apsPointerDrag` 连续抽离降至 **2,968 行**（原 5,311 行）；
  - 全站 10 个受控顶层组件全部收敛至 **`< 850` 行**（`GlobalSimBar.tsx` 2,035 → 835、`AutonomyBranchPanel.tsx` 942 → 795、`AiSidebar.tsx` 1,132 → 783、`ApsEnterpriseConstraintsPanel.tsx` 915 → 760、`ApsInterventionModals.tsx` 2,069 → 14 行 barrel），锁定新建页面 `≤ 1,200` 行、新建组件 `≤ 900` 行。
- **后端 API 安全守卫与路由全面模块化（Wave 23–50）**：
  - 拆分 `enterprise.py`（1,190 → 488 行）并抽离 `aps_ops_schemas` / `sop_schemas` / `config_center_schemas` / `inventory_schemas`，全后端 22 个领域路由全部收敛至 **`≤ 548` 行**（棘轮上限 `≤ 650` 行）；
  - 建立 `test_wave23_backend_api_security_and_router_ratchet.py`：100% 写接口强制 `Depends(require_roles(...))`、0 重复路由、0 超长路由文件。
- **后端核心服务全量收敛至 `< 1,800` 行与 SSOT/异常红线加固（Wave 24–53）**：
  - 建立服务行数棘轮（`wave24_backend_service_ratchet_baseline.json`，新建服务 `≤ 1,800` 行），全部 114 个服务模块已 100% 收敛至 **`< 1,800` 行**（当前最大：`cockpit.py` 1,780、`sandbox_engine.py` 1,765、`aps.py` 1,754、`weather.py` 1,734、`food_factory_seed.py` 1,729）；
  - Wave 34–36 新增三道硬红线守卫：清零全站硬编码 `'齐套'` 兜底（`test_wave34_no_hardcoded_kitting_fallback.py`）、清零全后端 103 处静默 `except: pass` 并移除前端伪造 `on_hand` 兜底（`test_wave35_no_silent_except_pass.py`）、修复 4 处前端 SSOT P0 兜底并上线守卫（`test_wave36_frontend_ssot_redlines.py`）。

### 历史核心业务里程碑（V7–V12 摘要）

- **V7.0–V9.1 企业级闭环与工时级精排**：104 周跨年数据底盘与混合季节分解模型；总览/共识/库存/APS 四页统一 `classify_work_order_bucket` 分类器与标准工时硬通货；`/config` 四页签扁平配置中心（`planning_policies` 单一数据源 + 数据隔离区 + 变更单/快照回滚 + AI 证据链 Trace）；共识草稿试算审计与分时段安全库存。
- **V11 26 SKU 底座与节令波形**：扩至 26 SKU（6 品类各 ≥ 3 品），引入农历节令/月末冲量/反季互补波形（`seasonal_calendar.py`、`food_factory_seed.py`），统一 8 周需求推演口径并消除共识矩阵尾差。
- **V12 外部环境感知与多因子事件篮子**：顶栏集成 Open-Meteo 天气中心（30 分钟自动同步工厂天气并降级兜底）、公开 RSS 食品行业情报雷达（只读分级评估，不污染正式计划）与两栏「多因子事件篮子推演沙箱」（克隆库组合推演、工单 Diff、冲突告警、一键转正生成 `CR-...` 变更单及回滚快照）。

---

## 一、核心页面与能力总览

| 页面 / 入口 | 路径 | 核心能力 |
|---|---|---|
| **经营总览** | `/` | 经营脉搏与 4 大核心 KPI（8 周预测销售金额、14 天交付率、全网总库存与可售天数、8 周产销缺口）、历史/预测无缝切分供需主图（`设计最大产能` vs `推演对比需求`）、产线负荷与 Top 风险一键拉起推演 |
| **销售预测** | `/demand` | 三层预测（统计基线 + 白名单因子 + 人工事件）、实单冲销与三段时界、效期感知逐期净需求、**多级 BOM 关键半成品建议工单池**、**APS 预计完工期（ATP）自动回写**、多 SKU 批量促销测算与白盒抽屉 |
| **库存健康** | `/sop`、`/inventory` | 成品库存 5 色健康度与三仓仓容（东莞总仓 / 嘉兴中转仓 / 天津分仓）、商超保质期允收红线与 FEFO 临期预警、跨仓调拨（DRP）经济账、与 `/api/v1/sop/materials-v3` 1:1 对齐的多级防环 BOM 齐套校验与替代料一键启用/撤销 |
| **智能排产（APS）** | `/aps`、`/mps` | **14 天双层可展开甘特图**（产线 ▸ 多 SKU 子行，含多工序流水重叠条 `前道 ▸ 质检静置 ▸ 包装`）、班次小时槽精细拖拽吸附、单品×产线独立节拍级联重算、可配置冻结策略、**人机共驾活排产**、**4 表车间派工/领料/催料单与 4-Sheet 真 Excel 导出** |
| **决策中心与引导** | `/decisions`、`/onboarding` | 异常决策聚合闭环与多工厂/新企业冷启动配置向导 |
| **配置与治理中心** | `/config`、`/governance` | **L0/L1/L2 统一计划策略中心（`planning_policies` 单一数据源 + 5 套跨行业开箱模板）**、基础主数据、数据接入与隔离治理、全量快照一键回滚、ERP/MES Outbox 连接器、AI 证据链 Trace 与大模型配置 |

### 人机共驾 · 真实工厂活排产（系统给初稿 + 人工拍板改写 + 完整 Undo + 隔离沙箱）

1. **「人休机不停」单线独立班制日历**：每条产线独立配置 `7 天连轴倒班（人休机不停）` 或单线错峰轮休日与并发工位数，仅作用于所选产线。
2. **「同线多 SKU 并发 & 多工序流水重叠」**：展开 SKU 子行直观展示前道加工 ▸ 冷却/质检静置 ▸ 灌装/包装三段重叠条；支持同线同日并排添加多 SKU（`工位2/3`），并在工单抽屉微调前后道流水重叠比例（`0%~80%`）。
3. **「安全库存蓄水池」动态借用 + 自动淡日回补**：直连全站 SSOT 现货与安全库存，人工逐 SKU 改写借用箱数/回补日期，确认后当期释放工时零加班，并自动在未来淡日生成关联回补工单（`MO-REPL-...`）。
4. **「人工分批交付（首批先发 + 尾批滚结）」**：缺口或急单场景下指定首批保发箱数与尾批补发交期，自动拆分首批与 `-BO` 尾批欠单并留痕审计。

### 多因子事件篮子推演沙箱与可信赖流式 AI 决策助手（`Ctrl / ⌘ + K`）

- **多因子事件篮子**：同时装入外部行业情报、天气信号与手输消息/客户反馈，在隔离克隆库上调用真实确定性预测与 APS 求解器输出「正式基线 vs 组合推演」对比、逐条归因、工单 Diff 与冲突告警；确认落地生成 `CR-...` 变更单与回滚快照，支持一键回滚。
- **受控流式 AI 决策助手**：确定性引擎负责 100% 数值算账与排产，AI 专注业务诊断、排产前脏数据排雷、隐性约束挖掘与沙箱方案预览；SSE 流式输出结构化卡片与可点击溯源徽章，无 API Key 时自动离线降级并保持与页面真值 100% 一致。

---

## 二、快速启动

### 方式 A：单端口生产模式运行（推荐）

```powershell
# 1. 安装后端依赖
python -m venv .venv
.venv\Scripts\pip install -e ".[dev]"
Copy-Item .env.example .env

# 2. 构建前端生产包
Set-Location frontend
npm ci
npm run build
Set-Location ..

# 3. 启动统一服务（托管 API + 前端 SPA）
.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

浏览器访问 `http://127.0.0.1:8000`。首次启动会自动执行增量迁移并初始化演示数据。

### 方式 B：前后端热更新开发模式

```powershell
# 终端 1：后端（8001）
.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8001 --reload

# 终端 2：前端（3001，/api 自动代理到 8001）
Set-Location frontend
$env:VITE_API_TARGET = 'http://127.0.0.1:8001'
npm run dev -- --port 3001
```

### 方式 C：Docker 一键部署（PostgreSQL 16）

详见 [DOCKER_DEPLOY_GUIDE.md](DOCKER_DEPLOY_GUIDE.md)：

```powershell
Copy-Item .env.example .env
docker compose up -d --build
# 浏览器访问 http://localhost:8000
```

---

## 三、验收测试与自动化工程棘轮门禁

```powershell
# 全量后端回归与自动化架构棘轮（当前基线：274 passed, 0 failed，57 个测试文件）
.venv\Scripts\python.exe -m pytest backend/tests/ -q

# 前端 TypeScript 严格校验 + Vite 生产构建（0 报错）
Set-Location frontend
npm run build
```

自动化架构与工程棘轮守卫（`backend/tests/`）：
- `test_v14_2_wp14_architecture_guard.py`：严格四层依赖守卫（`core → db.repositories → services → api`），零反向导入与零循环依赖；
- `test_wave0_ratchets.py` & `test_wave16_all_ratchets_finale.py`：单写者表归属（`0` 多写者）、业务常量零硬编码、12 核心计划服务零墙钟/`random`/静默异常；
- `test_wave17_frontend_engineering_ratchet.py`：前端 `0` `: any`/`as any`/`<any>`、`0` 未匹配 API 契约、页面与组件行数天花板棘轮；
- `test_wave23_backend_api_security_and_router_ratchet.py`：全量写接口 100% RBAC 权限拦截（`401/403`）、0 重复路由、22 个领域路由全部 `≤ 548` 行（上限 `≤ 650` 行）；
- `test_wave24_backend_service_size_ratchet.py`：后端核心服务体积上限棘轮（全站 114 个服务 `< 1,800` 行且只降不升）；
- `test_wave34_no_hardcoded_kitting_fallback.py`：严禁缺省/异常分支硬编码 `'齐套'`；
- `test_wave35_no_silent_except_pass.py`：全后端零静默 `except: pass` 吞异常；
- `test_wave36_frontend_ssot_redlines.py`：前端 SSOT P0 红线守卫（零伪造 `on_hand` / 零脏口径毛利改名）。

工程红线：
- 前端技术栈固定 `React 18 + TypeScript + Vite + Recharts`（禁 ECharts），`1440×900` 标准视口零横向溢出、零遮挡、零控制台异常；
- SSOT 零脏口径改名：严禁前端/文案对销售金额做毛利伪装（禁 `预测净毛利`、`销售金额率`、`undefined趋势`），严禁硬编码 `'齐套'`。

---

## 四、目录结构

```text
.
├─ AGENT.md                                  # 工程硬约束、业务底线与自动化棘轮规范
├─ README.md                                 # 本文件
├─ DOCKER_DEPLOY_GUIDE.md                    # Docker / PG16 部署手册
├─ Dockerfile / docker-compose*.yml          # 生产 PG16 / 轻量 SQLite 编排
├─ pyproject.toml / .env.example             # Python 依赖与环境模板
├─ 数据/                                     # 标准制造业务数据集（只读基线）
├─ docs/
│   ├─ HANDOFF.md                            # 研发交接日志（含 Wave 0–57 与历史验收记录）
│   ├─ ARCHITECTURE.md                       # 四层技术架构、棘轮守卫与 REST API 清单
│   ├─ PRD.md                                # 产品需求与信息架构规格
│   ├─ PRODUCT_DEMO_PLAYBOOK.md              # 现场演示脚本与高频 Q&A
│   ├─ V12_EXTERNAL_AWARE_BASKET.md          # V12 外部环境感知与多因子事件篮子设计说明
│   ├─ FULL_SYSTEM_DESIGN.md                 # 全链路设计参考
│   └─ EXTERNAL_KB_INTEGRATION_CONTRACT.md   # 企业知识库 HTTP/MCP 对接契约
├─ backend/
│   ├─ app/
│   │   ├─ main.py                           # FastAPI 入口、启动自检、静态资源托管
│   │   ├─ core/                             # L0 核心基础设施（5 模块）
│   │   ├─ db/
│   │   │   ├─ adapter.py / migrations.py    # SQLite WAL / PG16 双引擎与幂等增量迁移
│   │   │   └─ repositories/                 # L1 单写者仓储层（11 个领域仓储）
│   │   ├─ services/                         # L2/L3 业务与纯计算内核（114 模块，全量 < 1,800 行）
│   │   ├─ agent/                            # 受控 AI Harness（白名单工具/SSE流式/结构化模板/离线兜底）
│   │   └─ api/
│   │       └─ routers/                      # 22 个领域路由 + 4 个 schema 模块 + _common.py（全量 ≤548 行 + 100% 写接口 RBAC）
│   ├─ scripts/                              # 历史补齐、数据库迁移、在线备份
│   └─ tests/                                # 57 个测试文件 / 274 项验收与棘轮测试
│       └─ baselines/                        # 3 份自动化棘轮基线 JSON（wave0 / wave17 / wave24）
├─ frontend/
│   └─ src/                                  # React 18 + TypeScript + Vite + Recharts
│       ├─ pages/                            # 9 个页面（总览/预测/库存/齐套/APS/MPS/决策中心/引导/配置治理）
│       ├─ components/                       # 81 个模块化业务与抽屉/弹窗组件（10 个受控顶层组件全量 < 850 行）
│       ├─ store/                            # AppContext：鉴权、统一沙箱状态与跨页联动刷新
│       └─ utils/                            # CSV/格式工具与周次切分
└─ var/                                      # 运行时数据库、本地密钥与导出报表（gitignored）
```
