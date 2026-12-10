# 智造计划智能体平台

面向制造企业的 AI 计划与排产闭环平台：**数据中台接入与清洗 → 需求预测（事件驱动）→ S&OP 产销协同 → APS 智能排产与插单 → 工单执行闭环 → 异常审核与规则知识库**，配备受控 AI 智能体进行跨模块分析、工具编排与决策辅助。

---

## 一、核心能力

| 模块 | 能力 |
|---|---|
| **驾驶舱** | 历史实际 / 统计基线 / 当前预测 / 可用产能四线趋势、交付/产能/齐套/准确率核心 KPI、工厂与产线负荷热力图、Top 风险与 AI 今日行动建议 |
| **需求预测** | 7 类清洗规则、12 因子相关性/VIF 自动筛选、8 模型池按 SKU 滚动回测择优、三层需求结构（只读基线 + 因子贡献 + 已采纳人工事件）、自然语言提交事件 → AI 推算各周建议 → 人工采纳、FVA 与版本发布 |
| **产销协同 (S&OP)** | 产线周历与停机保养 → 有效产能计算、月度与品类供需缺口、S0–S3 场景对比试算、BOM 展开物料需求与按交期顺序的齐套判定、成品库存覆盖天数 |
| **智能排产 (APS)** | 有限产能约束求解（冻结期、缺料不排、换线矩阵、加班上限、交期/换线/成本权重）、方案 A/B/C 并排对比、交互式产线甘特图（支持微调重算）、急单插单 What-if（拆批/整单/外协）实时评估 |
| **执行闭环** | 工单报工实绩 vs 计划对比、产线达成率、设备/物料/工艺工时偏差归因、一键反写工艺/日历参数并触发未冻结工单滚动重排 |
| **企业配置 · 数据中台与知识库** | 企业档案与行业模板、产线日历、工艺换线、约束与权重、因子池与模型池、**SKU 画像档案室**（`unseen/seen/verified/rejected` + 人工修订留痕）、**规则知识库（KB-*）**、数据源与 Excel 导入导出、变更审计 |
| **平台运维 · 审核中心** | 统一异常审核待办（需求事件/数据质量/模型降级/产能超载/事件拦截）、人工采纳/驳回/修正并自动回流规则知识库、8 步流水线与批次运行日志 |
| **全局 AI 计划助手** | 受控 OpenAI 兼容 Function Calling Agent，自动注入页面/工厂/版本/SKU 上下文，白名单调用真实查询与试算工具，全动作留痕，数字零编造；无 Key 自动降级本地智能引擎 |

---

## 二、快速启动（Windows）

### 1. 环境准备

Python 虚拟环境已位于 `.venv/`，前端依赖位于 `frontend/node_modules/`。如需全新安装：

```powershell
python -m venv .venv
.venv\Scripts\pip install -e .
cd frontend; npm ci; cd ..
```

复制 `.env.example` 为 `.env`，可选配置外部大模型（不配置则自动使用本地智能推理降级模式）：

```env
LLM_API_KEY=
LLM_BASE_URL=https://api.openai.com/v1
LLM_MODEL=gpt-4o-mini
```

### 2. 启动后端（端口 8000）

首次启动会自动初始化 `var/platform.db` 并导入 `E:\new\数据\` 下的 8 份标准制造数据：

```powershell
E:\new\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

### 3. 启动前端（端口 3000，`/api` 自动代理到 8000）

```powershell
cd frontend
npm run dev
```

访问 `http://127.0.0.1:3000`。

---

## 三、测试与构建验证

```powershell
# 后端核心行为与数值测试
E:\new\.venv\Scripts\python.exe -m pytest backend/tests -q

# 前端类型检查与生产构建
cd frontend
npm run build
```

---

## 四、目录结构

```text
E:\new
├─ AGENT.md                 # 精简开发约束与行为门禁
├─ README.md                # 本文件
├─ pyproject.toml           # Python 项目与依赖配置
├─ .env.example             # 环境变量示例
├─ 数据/                     # 8 份标准制造业务数据集（00~07 Excel）
├─ docs/
│   ├─ PRD.md               # 目标态产品规格
│   └─ ARCHITECTURE.md      # 技术架构、数据模型与接口设计
├─ backend/
│   ├─ app/
│   │   ├─ main.py          # FastAPI 入口与生命周期初始化
│   │   ├─ config.py        # 环境与路径配置
│   │   ├─ db/              # SQLite 数据中台 schema、连接与仓储
│   │   ├─ services/        # 导入/清洗/因子/预测/事件/画像/S&OP/APS/执行/审核/导出
│   │   ├─ agent/           # 受控 AI Agent（工具注册表/守卫/台账/LLM编排/降级）
│   │   └─ api/             # REST API 路由（/api/v1/*）
│   └─ tests/               # 行为与数值正确性测试
├─ frontend/
│   └─ src/                 # 现代 React + TypeScript 制造驾驶舱 UI
└─ var/                     # 运行时 SQLite 库与导出文件（忽略提交）
```
