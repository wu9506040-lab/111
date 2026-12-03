# T01 · 项目基础设施与承重墙骨架 · 功能规格

> 按 SDD 阶段①（specify）产出。本规格是 T01 开发的事实源，代码与验证必须与之对齐；规格变更走变更流程，不迁就代码。

---

## 元信息

- 功能编号：T01（施工任务，非 F 域功能；为承重墙 W1/W2/W3 的物理底座）
- 所属域：平台能力 / 数据可信（基础设施）
- 当前里程碑：M1
- 权威源章节：技术架构方案 §12.1（源文件清单）、§4.1–4.4（W1–W3）；架构与编码约定 §3 / §3.7；施工图纸 §1.5 / §3.2
- 状态：待准入
- 版本与日期：v1.0 · 2026-12-03
- 优先级：P0（其余四个任务均依赖本任务）

---

## 一句话目标

一次搭好可部署的项目骨架与承重墙物理底座——让后续 T02–T05 有统一的构建入口、API 入口、知识时间约束与数据库表函数，且 W1/W2/W3 从第一行代码起就是物理强制。

---

## 用户故事

- 作为后端工程师，我希望拿到就能构建、能起服务的骨架，以便直接开始写业务而不必先解决环境。
- 作为算法工程师，我希望 `as_of` 知识时间与取数视图从第一天就在，以便回测不会偷看未来。
- 作为 QA 工程师，我希望 Pydantic 强校验与数据库 CHECK 从第一天就拒绝越界输入，以便承重墙靠构造测试即可验证。
- 作为部署运维，我希望一条命令拉起所需服务、预留目录清晰，以便 M2/M3 激活组件时骨架不返工。

---

## 范围边界

### 做什么

**五步交付，逐条列出：**

1. **项目骨架**：`pyproject.toml`（声明依赖版本，含 fastapi / pydantic / sqlalchemy / pytest / mypy / ruff 等）、`Makefile`（统一 build/test/lint 入口）、`deploy/docker-compose.yml`（PG16 与所需基础服务）。
2. **API 入口**：`backend/app/main.py`（FastAPI app、统一 `{code,data,message}` 响应约定、健康检查）、`frontend/src/main.tsx` + `frontend/src/App.tsx`（React + TS + Vite + MUI 空壳入口）。
3. **承重墙契约**：`backend/app/core/contracts/requests.py`（Pydantic v2 请求模型，`extra=forbid`，`as_of` 必填无默认值）、`backend/app/core/temporal/knowledge_time.py`（`knowledge_time = COALESCE(business_known_at, known_at)` 纯函数 + `as_of` 截断 helper）。
4. **核心 migration**：`001_ods.sql`（原始区表 + 批次号 + SHA-256 指纹）、`002_fact_demand.sql`（三时间字段 + CHECK 约束族）、`005_asof_views_rls.sql`（四个同构 `*_asof` 表函数 + `asof_guard` RLS 策略）。
5. **预留目录（建目录不激活）**：`backend/app/infra/timescale/`、`clickhouse/`、`minio/`、`mlflow_client.py`、`observability/`，按终态目录树建好空目录与占位说明，不写实现、不接服务。

### 不做什么（越界禁令）

- 不执行在线安装：`pyproject.toml` 只声明版本，M1 用环境预装包（联网 pip 索引不通）。
- 不引入 TimescaleDB / ClickHouse / MinIO / MLflow / K8s / 完整 APM 的实际服务——只建目录占位。
- 不写业务逻辑：不做数据接入接口、清洗、预测、解释、评估等 T02–T05 内容。
- 不建权限界面、不做多租户 UI、不建价值台账页面。
- 不实现 `promote()` 状态机、证据等级校验、四层解释（属 T04）。
- 不把 `as_of` 设默认值，不提供任何绕过视图直查基表的路径。
- 不造等价错误码，统一沿用权威错误码表；不在本任务造业务数字或假 ROI。

---

## 行为规格

### 正常路径

1. 克隆骨架 → `make install`（离线跳过在线装包，校验预装包版本）→ `make build` 成功。
2. `make dev` 拉起 PG16 + API + 前端空壳 → 健康检查返回 `{code:"OK",...}`。
3. 依次执行 migration `001 → 002 → 005` → 得到 ODS 原始区表、三时间事实表、四个 `*_asof` 视图与 RLS 策略。
4. 构造请求经 `requests.py` 校验：合法请求通过；用 `knowledge_time.py` 计算的知识时间 ≤ `as_of` 的行可见，之后的不可见。

### 异常路径

- 请求缺 `as_of` → Pydantic 422（错误码 `LEAK_GUARD_VIOLATION`），不给默认值。
- 请求多传字段（如 `tenant_id` 或类别字段）→ `extra=forbid` 返回 422。
- `business_known_at` 晚于 `known_at` → migration CHECK `ck_biz_known_order` 拒写。
- `business_known_at` 非空但缺审批引用或来源 → CHECK `ck_biz_known_approval` / `ck_biz_known_source` 拒写。
- 直连库裸查事实基表 → RLS `asof_guard` 拦截，返回空集或拒绝。
- `docker compose config` 语法错误 → 构建阶段直接失败，不进入运行。

### 边界条件

- 空目录占位：预留目录存在且含占位说明文件，但无服务连接、无 import 实现。
- 依赖缺失：预装包版本不满足声明 → `make` 给出清晰缺失清单，不静默通过；不尝试联网装包。
- 重复执行 migration：脚本幂等（可重复执行不报错、不重复建表）。
- 并发建表：migration 顺序固定，编号连续无冲突。

---

## 数据契约与接口约定

> 本节把五步涉及的字段、视图、模型固定下来，作为构造测试的取样依据。所有时间戳 `timestamptz`（UTC），代码内用 aware datetime，禁止 naive。

### 三时间字段（migration `002`）

| 字段 | 类型 | 硬约束 | 含义 |
|---|---|---|---|
| `occurred_at` | timestamptz NOT NULL | 不许用系统时间回填 | 业务发生日 |
| `known_at` | timestamptz NOT NULL | `known_at >= ingest_at` | 系统首次拿到该值的日子 |
| `business_known_at` | timestamptz（可空） | `≤ known_at`；与来源、审批引用同生共死 | 声明的业务可知日 |
| `business_known_source` | text（可空） | 与 `business_known_at` 同生共死 | 声明来源 |
| `business_known_approval_ref` | text（可空） | 与 `business_known_at` 同生共死 | 审批引用 |
| `batch_id` | text NOT NULL | 批次唯一 | 接入批次号（`001`） |
| `sha256` | text NOT NULL | 字节级指纹 | 原始文件指纹（`001`） |

### 四个同构知识时间视图（migration `005`）

| 视图 | 覆盖数据 | 截断语义 |
|---|---|---|
| `v_fact_asof(p_as_of)` | 需求事实 | 只返回 `knowledge_time ≤ p_as_of` 且该桶最新版本 |
| `v_feature_asof(p_as_of)` | 特征 / 因子物化值 | 同上，为 G06/G07 预留 |
| `v_event_asof(p_as_of)` | 事件 | 同上，事件可知时间复用同一套闸 |
| `v_actual_asof(p_as_of)` | 实际值 | 同上，为 G12–G15 三口径预留 |

- RLS 策略 `asof_guard` 读 `current_setting('app.as_of', true)`；服务层事务内 `SET LOCAL app.as_of`；SQL 网关拦截裸查基表。
- `knowledge_time(row) = COALESCE(business_known_at, known_at)`，`ingest_at` 在任何情况下不得充当知识边界。

### 请求模型（contracts/requests.py）

- Pydantic v2，`extra=forbid`；`as_of` 必填无默认值；`horizons` 非空。
- `tenant_id` 只从依赖注入取，请求体携带即拒绝。
- 响应统一 `{code, data, message}`，错误码沿用权威唯一表，域内不自造。

---

## 验收判据（可证伪）

> 五步每步都有判据；A1–A14 每条都回答"测什么 / 达到多少 / 怎么取样 / 什么算过"。判定只允许 通过 / 不通过 / 证据不足。

### 第一步 · 项目骨架

| # | 指标 | 阈值 | 采样方法 | 判定 |
|---|---|---|---|---|
| A1 | `pyproject.toml` 依赖声明完整率 | 100%（fastapi/pydantic/sqlalchemy/pytest/mypy/ruff 全部声明版本） | 逐项比对声明清单，缺一即不通过 | 通过 / 不通过 / 证据不足 |
| A2 | 离线构建成功率 | 100%（不联网） | 断网环境执行 `make build`，须成功且无在线装包尝试 | 通过 / 不通过 / 证据不足 |
| A3 | `docker compose config` 校验 | 通过 | 执行 `docker compose -f deploy/docker-compose.yml config`，退出码 0 | 通过 / 不通过 / 证据不足 |

### 第二步 · API 入口

| # | 指标 | 阈值 | 采样方法 | 判定 |
|---|---|---|---|---|
| A4 | 健康检查响应合规率 | 100% | 起服务后请求 health 端点 10 次，均返回 `{code,data,message}` 且 code=OK | 通过 / 不通过 / 证据不足 |
| A5 | 前后端入口可构建 | 通过 | `frontend` 执行构建命令成功，`App.tsx` 渲染非空壳报错 | 通过 / 不通过 / 证据不足 |

### 第三步 · 承重墙契约

| # | 指标 | 阈值 | 采样方法 | 判定 |
|---|---|---|---|---|
| A6 | `extra=forbid` 拒绝率 | 100% | 构造 10 条携带额外字段（含 `tenant_id`、类别字段）的请求，全部 422 | 通过 / 不通过 / 证据不足 |
| A7 | 缺 `as_of` 拒绝率 | 100% | 构造 10 条缺 `as_of` 请求，全部 422 且错误码为 `LEAK_GUARD_VIOLATION`，无默认值回填 | 通过 / 不通过 / 证据不足 |
| A8 | `knowledge_time` 纯函数正确性 | 100% | 20 组输入（含 `business_known_at` 空/非空），输出等于 `COALESCE(business_known_at, known_at)`；且对同一输入重复调用结果一致 | 通过 / 不通过 / 证据不足 |
| A9 | 时间截断可见性 | 100% | 构造"发生早、入库晚"行 20 条：取 `as_of` 早于 `known_at` 时不可见，晚于时可见；不可见行混入即不通过 | 通过 / 不通过 / 证据不足 |

### 第四步 · 核心 migration

| # | 指标 | 阈值 | 采样方法 | 判定 |
|---|---|---|---|---|
| A10 | migration 顺序执行成功率 | 100% | 空库按 `001→002→005` 顺序执行，全部成功，表/视图/策略齐全 | 通过 / 不通过 / 证据不足 |
| A11 | 三时间 CHECK 拒绝率 | 100% | 注入 20 条非法数据（业务可知晚于首获知、缺审批引用、缺来源），全部被 CHECK 拒绝 | 通过 / 不通过 / 证据不足 |
| A12 | `as_of` 视图与 RLS 拦截率 | 100% | 20 条时间穿越注入（任意历史原点重捞输入），混入晚于原点的可知数据即不通过 | 通过 / 不通过 / 证据不足 |
| A13 | migration 幂等性 | 重复执行零报错 | 对已初始化的库重复执行三个 migration，无报错、无重复建表 | 通过 / 不通过 / 证据不足 |

### 第五步 · 预留目录

| # | 指标 | 阈值 | 采样方法 | 判定 |
|---|---|---|---|---|
| A14 | 预留目录到位率 | 100%（5 处目录/文件全部存在且含占位说明），且不激活 | 逐项核对目录清单；发现服务实现或激活配置即不通过 | 通过 / 不通过 / 证据不足 |

> Done 门槛：A1–A14 全绿，且 29 项契约测试中本任务对应的 W1/W2/W3 相关项常绿。任一判据不通过，T01 不算完成，T02–T05 不得开工。

---

## 承重墙约束

| 承重墙 | 本任务是否触碰 | 不可砍的表现 | 物理强制落点 |
|---|---|---|---|
| W1 双时间 as_of + 知识边界 | 是 | `as_of` 无默认值、知识时间纯函数、四个同构视图 + RLS 从第一天到位；砍了则回测可偷看未来 | `knowledge_time.py` 纯函数、`002/005` migration 三时间字段 + CHECK、`v_*_asof` 四视图、`asof_guard` RLS |
| W2 Pydantic 强校验 | 是 | 请求模型 `extra=forbid`、`as_of` 必填，缺字段/多字段 100% 422；砍了则错误输入静默通过 | `contracts/requests.py` 的 Pydantic v2 模型 + FastAPI `response_model` |
| W3 PG 物理约束 | 是 | CHECK 约束族 + 列级权限 + RLS，越权写入 100% 被拒；砍了则防护退化成提示词 | `002/005` migration 的 `CHECK`、`GRANT/REVOKE`、RLS 策略 |
| W4–W9 | 否 | 本任务只搭底座，门禁/解释/证据/四本账/协议冻结/三口径由 T04–T05 落地；但目录与字段预留必须为其留位，不堵死 | 预留目录与三时间字段为其提供落点 |

> W1–W9 不参与分阶段，全部在 M1 到位；本任务承担 W1/W2/W3 的**物理底座**，其余承重墙在其对应任务中落地，骨架不因此返工。

---

## 证据等级要求

- 本功能输出涉及的证据等级：本任务不产出业务数值结论，仅产出结构与约束代码；不涉及实证 / 品类默认 / 人工假设的业务判定。
- 标注要求：`_grade` 字段命名规范在 `pyproject`/migration 结构中预留，供 T02 起模拟字段打水印使用；本任务不填具体值。
- 模拟字段水印：`pyproject.toml` 与目录约定须支持 `*_grade=模拟` 标记（命名规范见架构与编码约定 §3.1），本任务不引入具体模拟数据。
- 责任声明：本任务产出的骨架不承诺任何金额，不含 ROI / 净损益字段与输出。

---

## 依赖与挂接

- 前置功能：无（T01 是唯一无前置的施工任务）。
- 后继依赖：T02 数据清洗与治理页、T03 预测引擎与工作台均依赖本任务；T04、T05 间接依赖。
- 挂接能力：无直接 G 能力；为 W1/W2/W3 提供物理底座，为 G06/G07（事件可知时间）预留 `v_event_asof` 同构视图。
- 不触碰的部分：不写 T02–T05 的业务逻辑；不激活预留组件；不改权威文档；不在 `main` 分支直接开发（按 §3.7 开 `feat/` 分支、原子提交、Conventional Commits）。

---

---

## G1 规格准入自检

| 检查项 | 本规格状态 |
|---|---|
| 一句话目标 / 元信息 / 权威源 | 已填，标注施工图纸与技术架构方案章节 |
| 用户故事 | 4 条，覆盖后端 / 算法 / QA / 运维 |
| 范围边界 | 五步做什么 + 8 条越界禁令 |
| 行为规格 | 正常 / 异常 / 边界三类齐全 |
| 可证伪判据 | A1–A14，每条含指标 + 阈值 + 采样 + 判定 |
| 承重墙标注 | W1/W2/W3 逐条标物理落点，W4–W9 标"否"并说明留位 |
| 证据等级 | 明确本任务不产出业务数值结论 |

> 规格结束。工程师按本规格实现，QA 按 A1–A14 逐条取证；判据不过，T01 不 Done。
