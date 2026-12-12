# 产销一体智能平台

面向制造企业的 **AI 原生供应链计划与排产闭环工作台**：把「需求预测 → 库存齐套 → 智能排产 → 经营复盘」收成一条主线，任何数字都能点开看白盒依据，任何调整都先进入模拟经营看 Diff，再由人确认发布。

当前主线固定为 **4 个页面 + 顶部全局模拟经营 + 右侧 AI 助手**。执行反馈由客户 MES 承担；后台配置、运维回滚、数据鲜度统一收进侧边抽屉，不再占用主路由。

---

## 一、4 页主线

| 页面 | 路径 | 核心内容 |
|---|---|---|
| **经营总览** | `/` | 经营脉搏条、核心 KPI、52 周历史 + 多周期预测主图、主线方案横向对比、工厂/产线负荷热力图、经营沙盘入口 |
| **需求预测** | `/demand` | 52 周季节趋势、多模型滚动回测、自然语言事件草案、非对称备货安全区间、单品「为什么是这个数」白盒抽屉 |
| **库存与齐套** | `/sop` | 成品/原料单表、有效产能与供需平衡、多级 BOM 齐套、缺料/临期快筛、建议补排（仅缺料工单可触发） |
| **智能排产** | `/aps` | 7 天 × 8h 连续甘特、换线清洗块/停机检修块、排产明细表、工单白盒依据抽屉、模拟态拖拽调线、CSV 导出 |

旧地址 `/execution`、`/config`、`/ops` 只做兼容重定向到 `/`，不再是主页面；对应能力分别交给客户 MES、后台「算法与数据」抽屉、「运维与回滚」抽屉。

### 全局模拟经营

顶栏「模拟经营」是跨页面的统一试算入口：

1. 用一句自然语言描述变化（插单、加急、需求冲量、停机等），或直接在 `/aps` 甘特里手工拖拽未锁定工单；
2. 系统先算一版推演结果，顶部模拟条展示需求 / 库存齐套 / 智能排产三侧 Diff 与影响胶囊；
3. 计划员确认「影响范围」后点「发布生效」，才真正落库并生成新版本；旧版本留档可回滚。

纯手工拖拽也会点亮「智能排产」影响胶囊，「发布生效」不再依赖必须先跑一次事件推演。

### AI 助手（Ctrl / ⌘ + K）

- **只读不改数**：不直接调用任何写库接口；所有 `ActionDraft` 与调整建议统一收敛为「带入模拟经营推演 →」。
- 回答内保留真实数字、`ChartSpec` 迷你趋势/柱图、上下游影响链与「步骤 N」白盒计算依据。
- 点击带入后自动关闭侧栏、唤起顶部模拟条，由计划员看 Diff 后统一发布。
- 无 LLM Key 时降级为本地工具编排，仍可查数、解释与生成草案。

### 三层数据鲜度

| 数据线 | 鲜度 | 规则 |
|---|---|---|
| WMS 成品/原料库存 | 准实时 | 客户 WMS 每 15 分钟推一次库存快照；排产只读算齐套，不反向写库存 |
| ERP 销售订单与交期 | 实时监听 | 新订单只进「待评审池」，是否插单由计划员在模拟经营里试算后决定 |
| 需求预测 | 每周定时 + 可立即重算 | 默认每周一凌晨跑三层预测；大促/砍单可在「数据鲜度」抽屉立即重算并生成新版本 |

### 后台抽屉

侧栏底部「后台与算法配置」打开一个宽抽屉，分两个标签：

- **算法与数据**：连接器、算法参数、词表规则、模型配置、SKU 画像与数据中台；
- **运维与回滚**：全链路 Trace、冲突检测、快照回滚与定时自治任务。

---

## 二、快速启动

### 方式 A：本地开发（Windows / PowerShell）

```powershell
python -m venv .venv
.venv\Scripts\pip install -e ".[dev]"
Copy-Item .env.example .env

# 后端：8001
.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8001

# 前端：另开一个终端，Vite 开发服 3001，/api 自动代理到 8001
Set-Location frontend
npm ci
$env:VITE_API_TARGET = 'http://127.0.0.1:8001'
npm run dev -- --port 3001
```

浏览器访问 `http://localhost:3001`。首次启动会自动初始化 `var/platform.db` 并导入标准制造数据。

### 方式 B：构建后单端口运行

```powershell
Set-Location frontend
npm ci
npm run build
Set-Location ..

.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

浏览器访问 `http://localhost:8000`，后端会托管 `frontend/dist` 的静态资源与 SPA 路由。

### 方式 C：Docker 一键部署（PostgreSQL 16）

详见 [DOCKER_DEPLOY_GUIDE.md](DOCKER_DEPLOY_GUIDE.md)：

```powershell
Copy-Item .env.example .env
docker compose up -d --build
# 浏览器访问 http://localhost:8000
```

---

## 三、验收测试

```powershell
# 四支柱 + P0 加固验收（当前基线应为 8 passed）
.venv\Scripts\python.exe -m pytest backend/tests/test_four_pillars.py backend/tests/test_p0_hardening.py -q

# 更完整的后端回归
.venv\Scripts\python.exe -m pytest backend/tests -q

# 前端 TypeScript 类型检查与生产构建
Set-Location frontend
npm run build
```

前端硬约束：新增代码不得出现 `: any`、`as any`、`eslint-disable`；样式优先使用 `app.css` 的语义变量与工具类，避免大面积内联样式。

---

## 四、目录结构

```text
.
├─ AGENT.md                                  # 工程硬约束与质量门禁
├─ README.md                                 # 本文件
├─ DOCKER_DEPLOY_GUIDE.md                    # Docker 部署手册
├─ Dockerfile / docker-compose*.yml          # 生产 PG16 / 轻量 SQLite / 鉴权编排
├─ pyproject.toml / .env.example             # Python 依赖与环境模板
├─ 数据/                                     # 标准制造业务数据集（只读基线）
├─ docs/
│   ├─ PRD.md                                # 产品需求与信息架构规格
│   ├─ ARCHITECTURE.md                       # 技术架构、数据模型与 REST API 清单
│   ├─ FULL_SYSTEM_DESIGN.md                 # 全链路白话设计总方案
│   ├─ PRODUCT_DEMO_PLAYBOOK.md              # 演示脚本与高频 Q&A
│   └─ EXTERNAL_KB_INTEGRATION_CONTRACT.md   # 企业知识库 HTTP/MCP 对接契约
├─ backend/
│   ├─ app/
│   │   ├─ main.py                           # FastAPI 入口、生命周期、静态资源托管
│   │   ├─ db/                               # SQLite WAL / PostgreSQL 16 双引擎与增量迁移
│   │   ├─ services/                         # 导入/清洗/预测/多方案/白盒/通知/S&OP/APS/沙箱/知识库
│   │   ├─ agent/                            # 受控 AI Harness（白名单工具/守卫/台账/验真/降级）
│   │   └─ api/                              # 统一 /api/v1/* REST 路由与写接口 RBAC
│   ├─ scripts/                              # 历史补齐、数据库迁移、在线备份
│   └─ tests/                                # 自动化验收测试
├─ frontend/
│   └─ src/                                  # React 18 + TypeScript + Vite + Recharts
│       ├─ pages/                            # 4 个主页面 + 后台抽屉页面
│       ├─ components/                       # 全局模拟条、AI 助手、抽屉、图表等
│       ├─ store/                            # AppContext：版本、模拟态、发布与刷新
│       └─ utils/                            # CSV 导出等纯函数工具
└─ var/                                      # 运行时数据库、本地密钥与导出报表（gitignored）
```
