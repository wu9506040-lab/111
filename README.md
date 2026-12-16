# MTS 智能产销决策平台（V5.0）

面向食品快消（FMCG）备货型（MTS）制造企业的 **商用级 AI 原生供应链计划与排产闭环工作台**（演示企业：**东莞智造食品有限公司**）。核心打通 **「需求预测与实单冲销 → 效期感知净需求与多级 BOM 建议工单 → 有限产能精细排产（APS）与人机共驾活排产 → 4 表车间派工/领料/催料单下发 & ATP 完工期回传供需」** 完整闭环。

当前系统采用 **4 页计划主线 + 双层治理与策略中心 + 顶部统一事件推演沙箱 + 右侧可信赖流式 AI 决策助手**，全站成品计量单位统一为 **「箱」**，单一真相源（SSOT）误差为 `0`。

---

## 一、核心页面与能力总览

| 页面 / 入口 | 路径 | 核心能力 |
|---|---|---|
| **经营总览** | `/` | 经营脉搏与 4 大核心 KPI（8 周预测净毛利、14 天交付率、全网总库存与可售天数、8 周产销缺口）、历史/预测无缝切分供需主图（`设计最大产能` 青绿点线 vs `推演对比需求` 橙虚线清晰区分）、产线负荷与 Top 风险一键拉起推演 |
| **销售预测** | `/demand` | 三层预测（统计基线 + 白名单因子 + 人工事件）、实单冲销与三段时界、效期感知逐期净需求、**多级 BOM 关键半成品建议工单池**、**APS 预计完工期（ATP）自动回写**、多 SKU 批量促销测算与白盒抽屉 |
| **库存健康** | `/sop` | 成品库存 5 色健康度与三仓仓容（东莞总仓 / 嘉兴中转仓 / 天津分仓）、商超保质期允收红线与 FEFO 临期预警、跨仓调拨（DRP）经济账、多级防环 BOM 齐套校验与已审批替代料一键启用/撤销 |
| **智能排产（APS）** | `/aps` | **14 天双层可展开甘特图**（产线 ▸ 多 SKU 子行，含多工序流水重叠条 `前道 ▸ 质检静置 ▸ 包装`）、班次小时槽精细拖拽吸附、单品×产线独立节拍级联重算、D1–D3 硬冻结保护、**V5.0 四大人机共驾活排产**、**4 表车间派工/领料/催料单与 4-Sheet 真 Excel 导出** |
| **治理与策略中心** | `/governance` | **统一计划策略中心（L1 通用制造内核 + L2 食品快消行业配置包 + 3 套开箱模板）**、数据对账与 0.5% 熔断风控、全量快照一键回滚、ERP/MES Outbox 连接器、Trace 瀑布与大模型配置 |

### V5.0 人机共驾 · 真实工厂活排产（系统给初稿 + 人工拍板改写 + 完整 Undo + 隔离沙箱）

1. **「人休机不停」单线独立班制日历**：每条产线独立配置 `7 天连轴倒班（人休机不停）` 或单线错峰轮休日（如周三休、周日照开）与并发工位数，仅作用于所选产线，不搞全厂一刀切放假。
2. **「同线多 SKU 并发 & 多工序流水重叠」**：展开 SKU 子行直观展示前道加工 ▸ 冷却/质检静置 ▸ 灌装/包装三段重叠条；支持点击 `+并排SKU` 在同线同日直接并排添加多 SKU（`工位2/3`），并在工单抽屉微调前后道流水重叠比例（`0%~80%`）。
3. **「安全库存蓄水池」动态借用 + 自动淡日回补**：直连全站 SSOT 现货与安全库存，系统识别高负荷工单给出借库初稿，人工逐 SKU 改写借用箱数/回补日期/备注，确认后当期释放工时零加班，并自动在未来淡日生成关联回补工单（`MO-REPL-...`）。
4. **「人工分批交付（首批先发 + 尾批滚结）」**：缺口或急单场景下，人工指定首批保发箱数与尾批补发交期，自动拆分首批与 `-BO` 尾批欠单并留痕审计。

### 统一事件推演沙箱（单轨真引擎 · 零污染正式库）

点击顶栏 **「事件推演沙箱」** 一步直达突发事件输入框与 4 个预设场景（急单插单、产线停机、大促加量、原料延迟）：
1. 后端在数据库持久化隔离快照上调用真实确定性求解器，演算 **3 套可执行新工单候选方案（A/B/C）**，并排展示交付率、峰值负荷、额外成本、逐单 Diff 与真实瓶颈冲突告警；
2. 选中任一方案后，排产员可在甘特图与需求页进行全维度二次微调（拖拽、改量、锁单、单线连轴、并排加 SKU、借安全库存、启替代料），每次微调实时重排重算，彻底告别写死常量假 KPI；
3. 支持多步撤销、一键 **转正下发车间**（自动生成 `CR-...` 变更单与回滚快照）及一键回滚还原。

### 可信赖流式 AI 决策助手（`Ctrl / ⌘ + K`）

- **确定性算账与 AI 严格分工**：全量透传活跃商品与实时台账（零截断漏品），全部算账与排产由确定性引擎完成，AI 专注诊断排障、排产前脏数据排雷、隐性约束挖掘与 3 方案沙箱预览；
- **结构化模板 + SSE 流式 + 点击溯源**：流式展示中文查数进度与结构化结论卡/对比表/内联迷你图，每条结论附带可点击直达定位的来源徽章与默认折叠的白盒算式；首轮发消息后底部推荐问题自动折叠为单行紧凑胶囊条；
- **双模式零崩溃 + 严守红线**：接入真实大模型（支持阿里百炼/DeepSeek/OpenAI/本地 Ollama）或无 Key 离线降级均与页面真值 100% 一致；严格拦截 D1–D3 冻结区删改并诚实拒答不存在实体。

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

## 三、验收测试与质量门禁

```powershell
# 全量后端回归（当前基线：106 passed, 0 failed）
.venv\Scripts\python.exe -m pytest backend/tests/ -q

# 仓库根目录或 backend/ 目录下均可无 PYTHONPATH 直接运行架构单测
Set-Location backend
..\.venv\Scripts\python.exe -m pytest tests/test_prod_architecture.py -q
Set-Location ..

# 前端 TypeScript 严格校验 + Vite 生产构建（0 报错）
Set-Location frontend
npm run build
```

工程红线：
- 前端技术栈固定 `React 18 + TypeScript + Vite + Recharts`（禁 ECharts），`frontend/src` 零 `: any` / `as any` / `eslint-disable`；
- 全量写/删/发布/沙箱接口强制 RBAC 权限拦截（未认证返回 `401`，越权角色返回 `403`）；
- `1440×900` 标准桌面视口零横向溢出、零弹窗/提示条遮挡、零控制台/HTTP 异常。

---

## 四、目录结构

```text
.
├─ AGENT.md                                  # 工程硬约束与质量门禁
├─ README.md                                 # 本文件
├─ DOCKER_DEPLOY_GUIDE.md                    # Docker / PG16 部署手册
├─ Dockerfile / docker-compose*.yml          # 生产 PG16 / 轻量 SQLite 编排
├─ pyproject.toml / .env.example             # Python 依赖与环境模板
├─ 数据/                                     # 标准制造业务数据集（只读基线）
├─ docs/
│   ├─ HANDOFF.md                            # 研发交接日志（含 V3/V4/V5 完整验收记录）
│   ├─ PRD.md                                # 产品需求与信息架构规格（V5.0）
│   ├─ ARCHITECTURE.md                       # 技术架构、数据模型与 REST API 清单（V5.0）
│   ├─ PRODUCT_DEMO_PLAYBOOK.md              # 现场演示脚本与高频 Q&A（V5.0）
│   ├─ FULL_SYSTEM_DESIGN.md                 # 全链路设计参考
│   └─ EXTERNAL_KB_INTEGRATION_CONTRACT.md   # 企业知识库 HTTP/MCP 对接契约
├─ backend/
│   ├─ app/
│   │   ├─ main.py                           # FastAPI 入口、启动自检、静态资源托管
│   │   ├─ db/                               # SQLite WAL / PG16 双引擎、幂等增量迁移与安全审计
│   │   ├─ services/                         # SSOT/L1L2策略/预测/BOM/APS/人机共驾/统一沙箱/快照回滚
│   │   ├─ agent/                            # 受控 AI Harness（全量工具/SSE流式/结构化模板/离线兜底）
│   │   └─ api/                              # 统一 /api/v1/* REST 路由与严格 RBAC 守卫
│   ├─ scripts/                              # 历史补齐、数据库迁移、在线备份
│   └─ tests/                                # 106 项自动化验收回归测试
├─ frontend/
│   └─ src/                                  # React 18 + TypeScript + Vite + Recharts
│       ├─ pages/                            # 4 个主页面 + 治理与策略中心
│       ├─ components/                       # 统一事件沙箱条、流式 AI 助手、L1/L2 策略中心、V5 干预弹窗
│       ├─ store/                            # AppContext：鉴权、统一沙箱状态与跨页联动刷新
│       └─ utils/                            # CSV/格式工具与周次切分
└─ var/                                      # 运行时数据库、本地密钥与导出报表（gitignored）
```
