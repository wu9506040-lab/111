# 智造计划智能体平台

> **评审须知（2026-12-11）**
> 仓库当前处在「7 页收敛为 4 页 + 全局模拟经营」的重构中，分支 `feat/refactor-4page-prototype`（已与 `master` 同步）。
> - 已完成 **Step 1（后端）**：`/api/v1/sim/parse-and-run`、`/api/v1/sim/publish`、库存 `min_shelf_life_days`、排产时间轴 `cleaning_blocks/maint_blocks`、快照版本归档字段。
> - 已完成 **Step 2（前端外壳）**：导航只留 总览/需求预测/库存与齐套/智能排产；执行页、配置页入口移除（旧地址重定向）；顶栏新增「数据鲜度」「模拟经营」；新增 `frontend/src/components/GlobalSimBar.tsx`。
> - **未完成**：四个业务页面本体仍是旧版（Step 3~6）。因此下文仍按旧五页描述，指标口径尚未与排产页对齐，属已知差异。
> - 启动方式：`npm install && npm run build`（在 `frontend/`），后端 `python -m uvicorn backend.app.main:app --port 8001`；本机验证用的是 8002 端口 + 独立数据库副本。
> - 后端自动化测试现状：`89 passed`。

面向制造企业的 **AI 原生供应链计划与排产闭环产品**：以一条清晰主线贯通 **经营总览 → 需求预测 → 产销与齐套 → 智能排产 → 执行反馈**，配套 **经营推演分支**、**全程白盒可解释追溯**、**多方案决策与一键回滚**、**按阈值驱动的异常消息中心** 以及 **受控 AI 副驾驶**，支持单厂私有化开箱部署（SQLite WAL / PostgreSQL 16 无缝切换）。

---

## 一、核心设计理念与能力矩阵

- **主线极简，配置退居幕后**：常规的数据清洗、因子筛选、规则蒸馏与异常巡检在后台按企业规则静默运行；主界面聚焦「预测 → 产销齐套 → 排产 → 执行」核心决策流，所有数字支持 **「点击即看为什么」白盒归因**。
- **多方案选择，一键应用与回滚**：没有所谓“唯一最准”的黑盒答案——系统在主线直接提供多套由确定性求解器算出的可行方案（保交期 / 均衡稳健 / 控成本）及自由推演分支，人工选定后一键生效并自动保留回滚快照。
- **AI 编排 + 确定性求解器硬隔离**：AI 负责杂乱数据接入、制度文档解析、流程编排与白话解释；销量预测、BOM 齐套、有限产能甘特图与成本核算 100% 由确定性算法求解，数字零编造。

| 区域 | 模块 | 核心能力 |
|---|---|---|
| **计划主线** | **经营总览 (`/`)** | 1 行「经营脉搏」条、6 大核心指标、**52 周年度历史 + 4~52 周多周期自由预测主图**（`按月/按周/按年` 与预测跨度双下拉框，自然日历天折算）、**主线三方案横向决策卡（一键应用+撤销）**、工厂/产线负荷热力图（点击直达白盒解释）、**经营推演沙箱**（多组合横向对比、满意一键合并回主线） |
| **计划主线** | **需求预测 (`/demand`)** | 全年 52 周季节趋势 + 多模型滚动回测赛马、按需展开的「预测重算与备货策略推演」、非对称备货安全区间、自然语言事件起草与 ±50% 硬门控、白话策略开关与单品 **「为什么是这个数」白盒抽屉** |
| **计划主线** | **产销与齐套 (`/sop`)** | 有效产能与月度供需平衡、4 套白话应对方案卡（支持展开滑块同步微调加班与外协）、10 层防环多级 BOM 展开（含损耗率与安全库存扣减）、按交期顺序齐套判定、采购催料搜索与缺料/临期快筛、MPS 一键转工单 |
| **计划主线** | **智能排产 (`/aps`)** | 顶部极简 3 入口（`模拟推演` / `+ 新增工单` / `更多 ▾`），明确区分 `已定稿生效` 与 `沙盘推演态`；支持 **`3~90` 天动态周期与任意起始日**、**`产线排布 | 订单交期 | 表格快改`** 三视角（素雅钴蓝按期条 + 跨线/延期语义配色）、`+ 新增工单/新品`、`+ 新增产线`、调单快照撤销与顺手沉淀进「本厂规矩」抽屉、直出派工单与领料单 |
| **计划主线** | **执行反馈 (`/execution`)** | MES 报工实绩 vs 计划对比、产线达成率与 5 大工时损失归因、阻尼式产线节拍自动校准（带快照回滚）与未冻结工单滚动重排 |
| **消息与指挥** | **异常通知中心（顶栏铃铛） & 指挥回滚台 (`/ops`)** | 严格按企业自定义门槛（负荷红线、库存安全天数、预测漂移、缺料/数据异常开关）推送异常通知，一键跳转对应主线页处理；按需进入 `/ops` 进行全链路 5 阶段定时自治、冲突检测、快照一键回滚与 Trace 排查 |
| **后台与规则** | **设置与数据中心 (`/config`)** | AI 杂乱表格自动映射与表头指纹配方、12 步诊断式双轨清洗（支持全量快照还原）、制度文档（Word/PDF/图片/Excel）自动解析提取规则、特征因子工坊、SKU 画像档案室、**异常消息提醒门槛配置**、可视化大模型配置（密钥加密存盘）、ERP/MES Outbox 连接器与企业级总知识库（HTTP/MCP）桥接 |
| **全局副驾驶** | **受控 AI 助手 (`Ctrl+K`)** | 27 个白名单只读/试算/编排工具 + 6 条禁写红线 + 8 项 Agent Harness 护栏（角色裁剪、观测压缩、后置验真、Token 台账与熔断降级）；无 LLM Key 自动降级本地工具推理，全功能可用 |

---

## 二、快速启动

### 方式 A：Docker 一键部署（推荐，跨机开箱即跑 PostgreSQL 16 生产架构）

详见 [DOCKER_DEPLOY_GUIDE.md](file:///E:/new/DOCKER_DEPLOY_GUIDE.md)：

```powershell
Copy-Item .env.example .env
docker compose up -d --build
# 浏览器访问 http://localhost:8000（支持自动无损迁移 var/platform.db 至 PostgreSQL 16）
```

### 方式 B：Windows 本地开发启动

1. **准备环境**（Python 虚拟环境位于 `.venv/`，前端依赖位于 `frontend/node_modules/`）：
   ```powershell
   python -m venv .venv
   .venv\Scripts\pip install -e .
   Set-Location frontend; npm ci; Set-Location ..
   ```
   复制 `.env.example` 为 `.env`（可选填写 `LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL`，或在页面「设置与数据中心」可视化配置）。

2. **启动后端（默认 8000，示例 8001）**：
   首次启动自动初始化 `var/platform.db` 并导入 `E:\new\数据\` 下的标准制造数据。如需一键生成完整 52 周年度季节历史数据：
   ```powershell
   E:\new\.venv\Scripts\python.exe backend\scripts\backfill_yearly_history.py --force
   E:\new\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8001
   ```

3. **启动前端（Vite 开发服，`/api` 自动代理到后端）**：
   ```powershell
   Set-Location E:\new\frontend
   $env:VITE_API_TARGET='http://127.0.0.1:8001'
   npm.cmd run dev -- --port 3001
   ```
   访问 `http://localhost:3001`。

---

## 三、测试与构建验证

```powershell
# 后端全链路自动化行为与数值测试
E:\new\.venv\Scripts\python.exe -m pytest backend/tests -q

# 前端 TypeScript 类型检查与生产构建
Set-Location E:\new\frontend
npm.cmd run build
```

---

## 四、目录与文档结构

```text
E:\new
├─ AGENT.md                                  # 工程硬约束与质量门禁
├─ README.md                                 # 本文件（平台总览与启动说明）
├─ DOCKER_DEPLOY_GUIDE.md                    # 跨机 Docker 一键部署手册
├─ Dockerfile / docker-compose*.yml          # 生产 PG16 / 轻量 SQLite / 鉴权编排
├─ pyproject.toml / .env.example             # Python 依赖与环境模板
├─ 数据/                                     # 8 份标准制造业务数据集（只读基线）
├─ docs/
│   ├─ PRD.md                                # 产品需求与信息架构规格
│   ├─ ARCHITECTURE.md                       # 技术架构、数据模型与 REST API 清单
│   ├─ FULL_SYSTEM_DESIGN.md                 # 全链路白话设计总方案（含示例与工具拆解）
│   ├─ PRODUCT_DEMO_PLAYBOOK.md              # 对外展示演示脚本与客户高频 Q&A
│   └─ EXTERNAL_KB_INTEGRATION_CONTRACT.md   # 企业级总知识库 HTTP/MCP 对接契约
├─ backend/
│   ├─ app/
│   │   ├─ main.py                           # FastAPI 入口、生命周期与后台调度
│   │   ├─ db/                               # SQLite WAL / PostgreSQL 16 双引擎适配（85 张表）与增量迁移
│   │   ├─ services/                         # 导入/清洗/因子/预测/多方案/白盒归因/通知/S&OP/APS/沙箱/执行/知识库/连接器
│   │   ├─ agent/                            # 受控 AI Harness（27 白名单工具/守卫/台账/验真/降级）
│   │   └─ api/                              # 137 个统一 /api/v1/* REST 路由与全量写接口 RBAC 鉴权（含 ALLOW_DEMO_ROLE_SWITCH 生产门禁）
│   ├─ scripts/                              # 52 周历史补齐、SQLite→PG 迁移、在线备份脚本
│   └─ tests/                                # 全链路自动化验收测试套件
├─ frontend/
│   └─ src/                                  # React 18 + TypeScript + Vite + Recharts 工作台
└─ var/                                      # 运行时数据库、本地密钥与导出报表（gitignored）
```
