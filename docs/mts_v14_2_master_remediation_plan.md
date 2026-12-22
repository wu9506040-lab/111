# MTS 产销一体智能平台（v14.2.0 → v15.0）总整改、重构与验收实施方案

> **使用方式**：本方案是一份**可直接逐项照着施工的工程总蓝图**，将全栈审计报告（[mts_v14_2_full_qa_architecture_audit.md](file:///C:/Users/Administrator/.gemini/antigravity/brain/0d9efe65-30ca-4457-8d95-699fb3c5d06d/mts_v14_2_full_qa_architecture_audit.md)）中全部 60+ 项 QA / 会议痛点 / 业务逻辑 / 安全 / 架构缺陷，拆解为 **4 个阶段、16 个可执行施工工作包（WP-01 ~ WP-16）**。每个工作包均给出**精确文件与行号、施工步骤、可量化验收标准（DoD）**。

---

## 一、施工前的 5 条工程铁律（彻底根治“改完又变回去”）

在动第一行业务代码之前，必须先锁死交付纪律，否则后面改的一切还会被历史脚本覆盖：

1. **废除整文件覆写脚本，清理仓库根目录**：立刻移出或删除仓库根目录全部 16 个 `apply_v*.py` 与 `smart-mfg-plan-agent-docker-bundle.zip`（合计 ~20 MB）。今后所有改动**只允许通过标准 Git 分支 + `git diff` 提交**；若确需迁移脚本，必须内置 `EXPECTED_BASE_COMMIT` 强校验（`HEAD != base` 直接退出）。
2. **先封版提交当前基线**：先在 `feat/v12.5-ui-hierarchy` 上审视当前 19 项未提交修改，按 `WP` 拆小 PR/Commit 推进，禁止把多天多模块堆成一个大提交。
3. **编译产物强制同步**：每次改动 `frontend/src/` 后，必须执行 `cd frontend && npm.cmd run build` 并重启 Uvicorn，严禁拿旧 `frontend/dist` 做验收。
4. **单源真值口径锁（SSOT）**：全站任何指标（销售额、DOS、OTD、Bias、瓶颈线、加班费率）**严禁前端自行手算或正则替换文案**，必须由后端统一 Service 输出。
5. **零跳过质量门禁**：每个 WP 合并前必须满足：`npx.cmd tsc --noEmit` 通过 + 对应新增单测/集成测试通过 + 阶段结束前 `pytest backend/tests` **0 failed**。

---

## 二、总体推进路线图（Roadmap & 里程碑门禁）

```mermaid
flowchart TD
    M0["启动基线: 清理根目录17个历史补丁/zip + 建立独立测试库隔离"] --> P0
    subgraph P0["Phase 0 · 立刻止血 (3-5天) — 阻断安全/崩溃/数据破坏"]
        WP01["WP-01: RBAC全量收口 + 下线免密提权"]
        WP02["WP-02: 7处KB-010硬编码齐套清零"]
        WP03["WP-03: 单厂天气500 + MPS 405 + 跨厂越权"]
        WP04["WP-04: Global-LGBM泄漏 + 断货双重还原 + 清洗护栏"]
        WP05["WP-05: 快照无损回滚 + 单SKU护栏 + 缓存版本戳"]
    end
    P0 --> G0{"门禁 G0: 匿名写全401/403 · 零500/405 · 回滚100%还原"}
    G0 --> P1
    subgraph P1["Phase 1 · 口径对齐与会议痛点闭环 (1-2周) — 对外演示不穿帮"]
        WP06["WP-06: 全站去毛利贴皮清算 + 异常中心去重 + 记分卡真数"]
        WP07["WP-07: v14.2 6仓/APS均衡激活 + 领料累加防超卖 + 导出对齐"]
        WP08["WP-08: 一键少洗线真落库 + D1-D3主管解冻 + 拖拽/压测无损"]
        WP09["WP-09: 6处UI叠字 + 窄屏适配 + SOP操作栏吸底 + 术语InfoTip"]
        WP10["WP-10: AI动作确认闭环 + 行业包修复 + 20项pytest归零"]
    end
    P1 --> G1{"门禁 G1: 会议12项全闭环 · 跨页零打架 · pytest 0 failed"}
    G1 --> P2
    subgraph P2["Phase 2 · 核心算法与主数据重构 (2-3周) — 真实供应链引擎"]
        WP11["WP-11: 真实跨周提前备库(Pre-build) + PAB闭环 + DOS主图"]
        WP12["WP-12: 真OR-Tools CP-SAT接入 + 数学模型纠偏 + 短单工时"]
        WP13["WP-13: 工艺->产线->SKU多对多主数据 + 合并双批号/替代料 + 防超卖"]
    end
    P2 --> G2{"门禁 G2: CP-SAT可求解 · 差异节拍生效 · ATP/配额零超卖"}
    G2 --> P3
    subgraph P3["Phase 3 · 架构解耦与PG生产化 (2-3周) — 企业级上线标准"]
        WP14["WP-14: 拆God Files(routes/aps/ApsPage/app.css) + 消循环依赖"]
        WP15["WP-15: 统一Schema/外键 + 全量PostgreSQL兼容 + 清理启动覆写"]
        WP16["WP-16: 前端组件测试 + Playwright E2E + CI自动化门禁"]
    end
    P3 --> G3{"门禁 G3: PG冒烟全绿 · Playwright全绿 · 准予生产GO"}
```

| 阶段 | 目标定位 | 建议周期 | 可并行分组 | 阶段产出 |
|---|---|---:|---|---|
| **Phase 0** | 立刻止血（安全/崩溃/数据腐化） | 3–5 天 | `(WP-01, WP-03)` 与 `(WP-02, WP-04, WP-05)` 并行 | 杜绝匿名篡改、杜绝 500/405、堵死齐套/预测/回滚底线漏洞 |
| **Phase 1** | 口径自洽与会议痛点全面闭环 | 1–2 周 | `(WP-06, WP-07, WP-08)` 后端并行 + `WP-09` 前端并行 → `WP-10` 收口 | 达到**高质量客户演示标准**，昨日会议痛点全通、`pytest` 0 失败 |
| **Phase 2** | 供应链真算法与主数据正本清源 | 2–3 周 | `WP-11`、`WP-12`、`WP-13` 三线并行 | 真实 Pre-build、真实 CP-SAT、正确多对多工艺/节拍模型、零超卖 |
| **Phase 3** | 高内聚低耦合与生产级部署 | 2–3 周 | `WP-14`、`WP-15` 并行 → `WP-16` 固化 CI | 摆脱 God Files 债务，支持 PostgreSQL + 多 Worker 生产上线 |

---

## 三、全站唯一业务口径字典（SSOT 黄金基准）

> 在动工 Phase 1 前，前后端全员必须严格对齐下表，**彻底禁止各页自创口径**：

| 指标名称 | 唯一权威计算口径 | 单位 | 严禁出现的错误做法 |
|---|---|---|---|
| **预计销售金额 / 涉险销售金额** | `数量(箱) × skus.unit_price_yuan`（营收口径，严禁用毛利/净利） | `元` / `万元` | 严禁把 `net_profit_wan`/`gross_margin_yuan`/`net_profit_delta_yuan` 贴皮改名，严禁 `.replace(/毛利/g, '销售金额')` |
| **净毛利 / 边际贡献** | 若业务保留利润分析，明确叫 `预计毛利` = `营收 − 变动成本` | `元` / `万元` | 严禁打印 `排产营收 − 变动成本 = 排产预计销售金额` |
| **周转天数（DOS）** | `可用成品库存(箱) ÷ (未来4周共识需求 ÷ 28天)` | `天` | 严禁前端按 `× 30` 偷算（造成 `/inventory` 比 `/sop` 虚高 +7.1%） |
| **14 天 OTD 达成率** | `准时且齐套工单数 ÷ 14天排程总工单数`（统一读真实排程结果，经营总览记分卡与 APS 共用同一函数） | `%` | 严禁记分卡查询空表 `active_aps_schedule` 永远输出 `100.0%` |
| **瓶颈产线判定** | 第一排序键 `风险工单数 DESC`，第二排序键 `负荷率 DESC`（`AGENT.md` V7 #5） | 产线编码 | 严禁经营总览按纯负荷率挑 `L3` 而 APS 挑 `L4/L2` |
| **预测偏差（Bias）** | `SUM(pred - actual) ÷ SUM(abs(actual)) × 100%`（基于真实回测窗口） | `%` | 严禁 `(wape - 12) * 0.45` 捏造公式，严禁跨页 3 套口径 |
| **换线 / 停线 / 加班费率** | 全部统一读取 `planning_policy` 表配置项（单一来源） | `元/小时` | 严禁各处散落硬编码 `¥240/h`、`¥380/h`、`¥900/h`、`¥6,800/h` |
| **渠道效期准入门槛** | 统一读取 `channel_shelf_life_rules` 表（如 KA `66.7%`、商超 `50.0%`、电商 `33.3%`） | `%` | 严禁 `shelf_life.py`（67/50/33）与 `lot_lifecycle.py`（66.7/50/33.3）双轨写死 |
| **全站默认数量单位** | 食品快消包全站（含所有导出 `.xlsx`/`.csv`）统一为 `箱`；切换行业包必须按换算系数同步转换或显式提示锁定 | `箱` / `箱/h` | 严禁导出表残余 `件` 或同屏混现 `件` 与 `箱` |

---

## 四、分阶段可执行施工清单（WP-01 ~ WP-16 详细改法与验收标准）

### Phase 0：立刻止血（3–5 天，安全 / 崩溃 / 底线漏洞）

#### `WP-01` RBAC 全量收口与下线免密提权（对应 S-01, S-02, 会议 #12）
- **涉及文件**：
  - [routes.py](file:///e:/new/backend/app/api/routes.py#L2802-L5836)
  - [auth_guard.py](file:///e:/new/backend/app/api/auth_guard.py)
  - [security.py](file:///e:/new/backend/app/db/security.py#L179-L205)
  - [App.tsx](file:///e:/new/frontend/src/App.tsx#L340-L382)
- **施工步骤**：
  1. 在 `routes.py` 建立路由级统一鉴权检查（或全局中间件白名单，仅放行 `/api/v1/health`、`/api/v1/auth/login` 与静态资源），为全部 **59 个未受控写接口**（含 `/versions/publish|rollback`、`/sop/shortage-auto-schedule`、`/aps/alt-bom/apply|unlock`、`/platform/industry-pack|capabilities`、`/sop/lots/{id}/release`、`/ingestion/jobs/{id}/rollback`、`/sandbox/scenarios/{id}` 等）全部显式挂载 `Depends(require_roles(...))`；同时为敏感读接口挂载 `Depends(require_authenticated)`。
  2. 修改 `resolve_request_user`：当无有效 Token 时不再静默放行匿名写操作，非显式开启 `ALLOW_DEMO_AUTH=true` 且处于本地开发时一律返回 `HTTP 401`。
  3. **下线免密提权**：后端 `/api/v1/auth/switch` 仅在 `DEMO_QUICK_SWITCH=true` 且明确标示演示模式时才可用，默认关闭并返回 `403`；前端 `App.tsx` 移除顶栏无密码直接切换 `admin` 的下拉框，统一改为弹窗输入账号密码登录（若需演示快捷切换，仅作为受环境变量控制的受限模式并需二次密码确认或后端开关）。
  4. 清理 `routes.py` 重复注册的 `/config-center/units` 与 `/governance/change-requests/{cr_no}/approve|reject`。
  5. 为 `POST /api/v1/ingestion/jobs/{id}/rollback` 补齐 `try/except ValueError → HTTP 422`，禁止抛未捕获 500。
- **验收标准（DoD）**：
  - [ ] 清除 `localStorage`/Cookie 后，匿名调用上述 6 个高危写接口（`/versions/publish`、`/sop/shortage-auto-schedule`、`/aps/alt-bom/apply`、`/platform/industry-pack`、`/sop/lots/{id}/release`、`/ingestion/jobs/1/rollback`）**100% 返回 `HTTP 401`**。
  - [ ] 使用 `需求计划员` Token 调用 `/platform/industry-pack` 与 `/aps/alt-bom/apply`，**100% 返回 `HTTP 403`**。
  - [ ] 默认配置下调用 `POST /api/v1/auth/switch` 尝试无密码切 `admin`，返回 **`HTTP 403`**；通过正确账号密码调 `/api/v1/auth/login` 正常签发 Token。
  - [ ] 新增 `backend/tests/test_rbac_all_write_routes.py`：反射遍历 FastAPI `app.routes` 中全部 `POST/PUT/PATCH/DELETE` 路由，断言除 `/auth/login` 外全部挂有角色/认证依赖（防止以后新增裸奔路由！）。

#### `WP-02` 彻底清零 7 处 KB-010 硬编码 `'齐套'` 绕过（对应 A-03, 会议 #2/#11）
- **涉及文件**：
  - [sop.py](file:///e:/new/backend/app/services/sop.py#L3739-L3867)
  - [aps_closed_loop.py](file:///e:/new/backend/app/services/aps_closed_loop.py#L486-L665), [L1596-L1597](file:///e:/new/backend/app/services/aps_closed_loop.py#L1596-L1597), [L1723](file:///e:/new/backend/app/services/aps_closed_loop.py#L1723)
  - [alt_bom.py](file:///e:/new/backend/app/services/alt_bom.py#L324-L359)
  - [consensus.py](file:///e:/new/backend/app/services/consensus.py#L2474-L2481)
- **施工步骤**：
  1. 抽离单一权威函数 `evaluate_wo_kitting(conn, sku_id, qty, exclude_mo_id=None, applied_alt_rules=...) -> KittingResult`：按真实 BOM 展算 + 扣减同窗口已有齐套工单累计占用量，得出真实 `kitting_status`（`'齐套'` / `'缺料'`）与具体 `missing_materials`。
  2. 替换全部 7 处硬写 `'齐套'`：v14.2 一键补产、急单插队（`is_urgent_insert=True` 必须如实标 `'缺料'` 并进入催料/替代料队列）、工单拆单、净需求转工单、`alt_bom.apply`（必须校验替代料库存充足且同单无其他缺料）、以及 5 大红灯干预。
  3. 修复 `borrow_shared_material`（[aps_closed_loop.py:518](file:///e:/new/backend/app/services/aps_closed_loop.py#L518)）：**强校验借出单与缺料单存在交集物料 `material_id`**，借出后扣减借出单配额并重新核算双方齐套态（借出单若变缺料必须诚实标 `'缺料'`）。
  4. 修复 `split_or_overtime`（[aps_closed_loop.py:634](file:///e:/new/backend/app/services/aps_closed_loop.py#L634)）：**严禁直接 `UPDATE production_lines SET weekly_hours = ...`** 污染主数据，改为只写入 `line_daily_calendar` 当日临时加班记录。
  5. 修复 [alt_bom.py:348-359](file:///e:/new/backend/app/services/alt_bom.py#L348-L359)：改调公共 `append_audit(conn, ...)` 彻底消除列名错配导致的 100% 审计静默丢失。
- **验收标准（DoD）**：
  - [ ] 对已知缺料 `SKU-1009` 下发急单插队，返回工单 `kitting_status == '缺料'` 且列出缺料 `M-009`/`M-021`，绝不标 `'齐套'`。
  - [ ] 尝试从无共同物料的饮料工单向坚果工单借料，后端返回 `HTTP 422` 明确报错。
  - [ ] 执行加班干预后，`production_lines.weekly_hours` 主数据保持不变，仅当日日历增加加班工时。
  - [ ] 执行替代料应用后，`audit_logs` 表新增 1 条有效审计记录（0 异常被吞）。

#### `WP-03` 修复单厂天气 HTTP 500、MPS 刷新 HTTP 405 与单厂越权跨厂补产（对应 D-03, A-05, v13.6）
- **涉及文件**：
  - [weather.py](file:///e:/new/backend/app/services/weather.py#L1405-L1475)
  - [sop.py](file:///e:/new/backend/app/services/sop.py#L3739-L3867)
  - [MpsPage.tsx](file:///e:/new/frontend/src/pages/MpsPage.tsx) / [routes.py](file:///e:/new/backend/app/api/routes.py)
- **施工步骤**：
  1. 修复 [weather.py:1405-1416](file:///e:/new/backend/app/services/weather.py#L1405-L1416)：所有 `WHERE factory_code = ?` 明确补全表别名（如 `s.factory_code = ?`）；同步修复 [L1467-L1471](file:///e:/new/backend/app/services/weather.py#L1467-L1471) 让分母 `total_base` 也按同一 `factory` 过滤；前端天气中心默认城市随全局 `factory` 自动切换（`DG→东莞`、`FS→佛山`、`SZ→苏州`）。
  2. 修复 `/mps` 页面「↻ 刷新 MPS 计划」按钮的 HTTP 方法/路径不匹配问题（确认调用 `POST /api/v1/mps/...` 或后端补齐对应路由），不再触发 `405 Method Not Allowed`。
  3. 修复 `sop.py:3739` `auto_schedule_shortage_replenishment()`：① 严格按 `factory` 过滤缺口 SKU 与目标产线；② 改用 `UUID`/单调序号生成 `MO-REPL-*` 并改 `INSERT` 防覆写已有工单；③ 补全 `append_audit` + `create_snapshot` + `bump_write_version(conn)`；④ 消除未开工就虚增 `in_transit` 与工单重复计补货（170%）问题；⑤ 把 SQLite 专属 `MAX(0.0, ...)` 改为标准 SQL `CASE WHEN ... > 0 THEN ... ELSE 0 END`；⑥ 前端 [SopPage.tsx:441-466](file:///e:/new/frontend/src/pages/SopPage.tsx#L441-L466) 成功后调用 `refreshAll()` 联动全站。
- **验收标准（DoD）**：
  - [ ] 分别请求 `GET /api/v1/weather/business-context?factory=DG|FS|SZ|all`，**全部返回 `HTTP 200`** 且 `FS` 单厂占比分母严格等于 `FS` 本厂预测总额。
  - [ ] `/mps` 点击「刷新 MPS 计划」返回 `HTTP 200` 并刷新列表，无 405 报错。
  - [ ] 全局切至 `FS 佛山二厂` 后点 `/sop` 批量补产，所有生成工单的 `factory_code` **100% 等于 `'FS'`**，且 `audit_logs` 有留痕。

#### `WP-04` 堵死 Global-LGBM 未来数据泄漏、断货双重还原与清洗毁损原值（对应 D-01, D-02, D-06, D-07）
- **涉及文件**：
  - [forecasting.py](file:///e:/new/backend/app/services/forecasting.py#L783-L799), [L1186-L1225](file:///e:/new/backend/app/services/forecasting.py#L1186-L1225), [L2410-L2515](file:///e:/new/backend/app/services/forecasting.py#L2410-L2515)
  - [cleaning.py](file:///e:/new/backend/app/services/cleaning.py#L89-L154)
  - [cleaning_orchestrator.py](file:///e:/new/backend/app/services/cleaning_orchestrator.py#L82), [L642-L653](file:///e:/new/backend/app/services/cleaning_orchestrator.py#L642-L653), [L821-L921](file:///e:/new/backend/app/services/cleaning_orchestrator.py#L821-L921)
  - [weather.py](file:///e:/new/backend/app/services/weather.py#L1223-L1235)
- **施工步骤**：
  1. **消除未来数据泄漏**：在 `simulate_demand_with_operators()` 中，严禁在滚动回测前用全量 `hist_by_sku` 训练 `global_booster`；改为在每一个滚动折 `fold` 内仅使用 `y[:split_idx]` 截断切片训练折内 `global_booster`，回测折外严禁接触 `y[split_idx:]`。
  2. **消除断货双重还原**：`forecasting.py:1203` 按 `(sku_id, week_start)` 聚合跨渠道 `stockout_days` 时取 `AVG`/`MAX`（绝不 `SUM` 导致 3+3=6 天），且若行已存在 `uncensored_qty`（已被 `cleaning.py` 还原），**严禁再次送入 `_impute_stockout_series()`**！
  3. **修复 `cleaning.py`**：保留原始负值在 `raw_qty`（绝不覆写为 `0`），将负值清洗 `UPDATE` 移回 `if "KB-005" in active:` 块内部；L89 标重后同步更新内存 `r["is_duplicate"] = "是"` 防止污染 3σ。
  4. **修复 `cleaning_orchestrator.py` 与版本过滤**：修正 L642 读取 `profile["findings"]["cop_*"]` 真实键；修正 L874 模糊去重阈值单位（去除多余 `* 100.0`）；红冲改按同 `(sku_id, channel)` 周窗匹配；删除遇 `"箱"` 乘 12 的冲突规则；`forecasting.py:783, 2956` 补全 `WHERE fb.version = ?`；`weather.py:1223` 写入 `factor_contributions` 必须带 `version` 字段，且更正 `forecasting.py:1472` 误导性注释。
- **验收标准（DoD）**：
  - [ ] 新增未来数据泄漏红线单测：将验证折尾部销量乘以 100 倍，断言回测阶段 Global-LGBM 对验证折的预测值**逐点严格相等（差值 `0.0`）**。
  - [ ] 同一批含断货历史数据连续跑 2 次 `run_demand_pipeline()`，还原后需求总量**恒定不膨胀（差值 `0.0`）**。
  - [ ] 停用 `KB-005` 后跑清洗，负值行 `actual_qty` 与 `raw_qty` 均不被清零；启用 `KB-005` 后 `raw_qty` 仍保留原负值。

#### `WP-05` 修复快照无损回滚、单 SKU 共识护栏与多进程缓存失效（对应 D-04, D-05, I-01, v14.2 版本管理）
- **涉及文件**：
  - [snapshots.py](file:///e:/new/backend/app/services/snapshots.py#L87-L295)
  - [consensus.py](file:///e:/new/backend/app/services/consensus.py#L1223-L1292), [L2618-L2722](file:///e:/new/backend/app/services/consensus.py#L2618-L2722)
  - [sop.py](file:///e:/new/backend/app/services/sop.py#L2560), [L2705](file:///e:/new/backend/app/services/sop.py#L2705)
  - [plan_versions.py](file:///e:/new/backend/app/services/plan_versions.py)
  - [DemandPage.tsx](file:///e:/new/frontend/src/pages/DemandPage.tsx#L2570-L2723)
  - [cache.py](file:///e:/new/backend/app/db/cache.py#L41-L65)
- **施工步骤**：
  1. **补全快照全量表备份与真恢复**：
     - `snapshots.py` 扩展 `domain="demand"` 备份/还原 `forecast_baseline`、`sku_model_selection`、`factor_contributions`、`sku_consensus_overrides`、`sop_consensus`；
     - 新增 `domain="sop_inventory"` 备份/还原 `warehouse_sku_stock` 与 `safety_stock_schedules`，并将 `sop.py:2560, 2705` 改用 `domain="sop_inventory"`；
     - 所有 `rollback_snapshot()` 末尾统一调用 `bump_write_version(conn)`（必传 `conn`）。
  2. **守住基线只读底线**：`consensus.py:2618` `update_forecast_config()` 重算模型时，生成新版本号或写入覆盖层/重新跑完整含 `hist_dates`/`future_dates`/`peer_curves` 的预测流水线，不再裸 `UPDATE` 覆盖原 `v1.0` 且必须支持一键真回滚。
  3. **堵死单 SKU 共识编辑 3 重漏洞**：
     - `consensus.py:1223-1292` 对**所有** `sku_id`（含单 SKU 与集团）强制执行冻结周 `confirm_freeze` 与 ±30% `confirm_threshold` 校验（缺确认一律返回 `HTTP 422`）；
     - 停止在单 SKU 保存时执行 `DELETE FROM sop_consensus WHERE sku_id = 'ALL'`（改用独立层叠加或按明确汇总规则计算），且单 SKU 人工调整在集团汇总行计入 `manual_adj_qty` 而非错入 `activity_qty`；
     - 修复 `DemandPage.tsx:2570-2639, 2723`：选中单 SKU 时，矩阵顶部 4 张汇总卡、Diff 行与编辑治理台全部严格绑定**该单 SKU 数值**，禁止混显集团 110 万箱。
  4. **补齐计划版本管理**：`plan_versions.py` 需求快照动态读当前生效版本并包含已采纳事件与共识；MPS/APS 快照与回滚补齐丢失的 7 列（`factory_code`, `setup_hours`, `notes`, `pinned_start_date`, `pinned_start_hour`, `exec_status`, `parent_mo_id`）；对 `status='frozen'` 版本在写入口加后端拦截。
  5. 全局排查所有 `bump_write_version()` 调用，强制签名要求 `conn` 必填（禁止无参调用导致多 Worker 缓存失联）。
- **验收标准（DoD）**：
  - [ ] 修改 `SKU-1001` 模型并执行快照回滚，8 周预测总额从变更值**精确恢复至 `26,448 箱`**。
  - [ ] 修改 `SKU-1027 @ WH-CD` 安全库存 `394 → 600` 后回滚快照，`WH-CD` **精确恢复至 `394`**。
  - [ ] 单 SKU 编辑冻结 W1 或超 ±30% 且未勾二次确认，后端返回 **`HTTP 422`**；选中 `SKU-1001` 时顶部矩阵卡显示 `26,448 箱` 而非 `1,108,114 箱`。
  - [ ] 冻结计划版本后尝试改单/改共识，后端返回 `HTTP 423 / 422` 拦截。

---

### Phase 1：口径清算、会议痛点闭环与 `pytest` 归零（1–2 周）

#### `WP-06` 全站「去毛利贴皮」彻底清算 + 异常去重 + 记分卡真数（对应 v13.6.1, v14.1, 会议 #11）
- **涉及文件**：
  - [GlobalSimBar.tsx](file:///e:/new/frontend/src/components/GlobalSimBar.tsx#L227), [L1471-L1540](file:///e:/new/frontend/src/components/GlobalSimBar.tsx#L1471-L1540)
  - [DemandPage.tsx](file:///e:/new/frontend/src/pages/DemandPage.tsx#L1464), [L3299](file:///e:/new/frontend/src/pages/DemandPage.tsx#L3299)
  - [CockpitPage.tsx](file:///e:/new/frontend/src/pages/CockpitPage.tsx#L1807), [cockpit.py](file:///e:/new/backend/app/services/cockpit.py#L685-L780)
  - [DecisionCenterPage.tsx](file:///e:/new/frontend/src/pages/DecisionCenterPage.tsx#L81-L174)
  - [InventoryKittingPage.tsx](file:///e:/new/frontend/src/pages/InventoryKittingPage.tsx#L116-L145)
  - [accountability.py](file:///e:/new/backend/app/services/accountability.py#L49-L115)
  - [fva_audit.py](file:///e:/new/backend/app/services/fva_audit.py#L110), [consensus.py](file:///e:/new/backend/app/services/consensus.py#L204-L224)
  - [ApsPage.tsx](file:///e:/new/frontend/src/pages/ApsPage.tsx#L607), [aps.py](file:///e:/new/backend/app/services/aps.py#L5089-L5195)
- **施工步骤**：
  1. **彻底清零毛利贴皮**：
     - 沙箱财务白盒弹窗（`GlobalSimBar`）：后端直接输出真实 `sales_revenue_yuan`（数量×单价），若保留成本拆解则明确标为 `排产营收 − 变动成本 = 预计贡献毛利`，严禁把差值叫“预计销售金额”；
     - `/demand` 促销测算：增量销售额严格等于 `增量箱数 × 单价`，单位明确为 `元`（消除 `-17,221 箱` 错单位）；
     - 删除 `CockpitPage.tsx:1807` 与 `DecisionCenterPage.tsx:135` 全部 `.replace(/毛利/g, '销售金额')` 脏代码；
     - 经营总览 Card 1 达成率统一为 `当月预计销售额 ÷ 销售目标`（与 `¥9,708.1万 / ¥8,800万 = 110.3%` 一致）；Card 2 修复 `cockpit.py:685` 读取真实分仓缺货 SKU 唯一集合计数（不再恒为 `80 款`）；Card 3 瓶颈线改按「风险工单优先、负荷率次之」与 `/aps` 100% 一致；
     - 修复经营总览切 `未来 8 周` 出现的 `undefined趋势`；
     - 修复 `ApsPage.tsx:607` 导出列与工单抽屉涉险金额统一为营收口径，修复 `aps.py:5195` 加班费读 `planning_policy`（不再硬编码 `¥240/h`）。
  2. **修复异常决策中心**：[DecisionCenterPage.tsx:162](file:///e:/new/frontend/src/pages/DecisionCenterPage.tsx#L162) 去重正则改为 `^(?:del|kit|con|late|short)-`（或直接按后端返回的 `mo_id` 字段去重）；修复 `L133/L136/L171` 改读真实字段 `level` / `target_route` / `risk_level`（让 `highIntelCount` 与红警着色恢复正常）；移除硬编码 `impact_h * 6800` 与兜底单价 `68`。
  3. **修复记分卡与 FVA/Bias 造假**：
     - `accountability.py:49-68` 改为调用 `aps.get_aps_overview()` 真实排程结果（绝不再查空表 `active_aps_schedule`），L112 改查 `is_planned IN (0, '否')`；
     - `consensus.py:204-224` 去除 `WHERE f.version = 'v1.0'` 硬编码，用真实回测 `SUM(pred-actual)/SUM(|actual|)` 替换 `(wape-12)*0.45` 编造公式，统一全站 3 套 Bias 为 1 套；
     - 修复 `fva_audit.py:110` 去除多余 `* 100`（FVA 恢复合理 `±0~15 pp` 区间），重算并清洗 `SKU-1001` 矛盾的 `fva=+2.0`。
  4. **修复 `/inventory` DOS 口径与截断**：[InventoryKittingPage.tsx:116-145](file:///e:/new/frontend/src/pages/InventoryKittingPage.tsx#L116-L145) 改用 `28 天`（或直接读后端 `dos_days`），展示全量 80 SKU 分页，把 `部分齐套` 单独统计不计作 100% 齐套。
- **验收标准（DoD）**：
  - [ ] 全站源码搜索 `.replace(/毛利`、`预测净毛利`、`净利润同向变动`、`销售金额率`、`"undefined趋势"` 结果数均为 **`0`**。
  - [ ] `/` 记分卡 OTD 与 `/aps` Card 1 OTD **完全一致**（非 100% 假数）；`/` Card 2 缺货 SKU 数与 `/sop` 唯一缺货 SKU 数**完全一致**；`/` Card 3 瓶颈线与 `/aps` Card 2 **完全一致**。
  - [ ] `/decisions` 中 `MO-2612-006`、`MO-2612-013` 各仅出现 **1 次**（汇总涉险额不重复累加）。
  - [ ] `/demand` 指标卡 Bias 与 FVA 横幅 Bias 方向数值一致，FVA 合理无百倍放大；`/inventory` 与 `/sop` 同 SKU DOS 差值 **`≤ 0.1 天`**。

#### `WP-07` 激活 v14.2 6 仓/APS 均衡 + 修复领料单累加超卖与 Excel 导出对齐（对应 A-04, A-06, 会议 #3/#4）
- **涉及文件**：
  - [medium_factory_scale.py](file:///e:/new/backend/app/services/medium_factory_scale.py#L429-L471), [L819](file:///e:/new/backend/app/services/medium_factory_scale.py#L819)
  - [aps_closed_loop.py](file:///e:/new/backend/app/services/aps_closed_loop.py#L2078-L2175)
  - [exporter.py](file:///e:/new/backend/app/services/exporter.py#L71-L171)
  - [ApsPage.tsx](file:///e:/new/frontend/src/pages/ApsPage.tsx#L887-L925)
  - 自然排序修复：`/config` Tab 1 (`config_center.py`)、`capacity.py`、`/aps` KPI2 浮窗 & 派工单、`/inventory`
- **施工步骤**：
  1. **激活 v14.2 死代码**：将 `ensure_v14_2_warehouse_and_aps_balance(conn)` 移至 `v14_medium_factory_scale_v1` 早退判断**之前**并配独立幂等旗标 `v14_2_wh_aps_balance_v1`，同步更新 `downtime_events id=1` 文案为“全厂 12 条产线年度大修”且 `impact_h` 动态取各线当日班次上限（100% 遮挡双班 14h/16h 线）。
  2. **修复车间领料单不累加超卖（P0）**：[aps_closed_loop.py:2164](file:///e:/new/backend/app/services/aps_closed_loop.py#L2164) 改为按 `(start_date, line_code, mo_id)` 顺序维护 `remaining_on_hand[material_id]`，每行领料后实时扣减；当 `remaining < req_qty` 时如实标注 `缺料(缺口 X)` 并扣减替代料余量。
  3. **统一派工单 Sheet 1 与 Sheet 2 冻结区口径**：[aps_closed_loop.py:2078 vs 2138](file:///e:/new/backend/app/services/aps_closed_loop.py#L2078) 统一用同一冻结判定函数（`day_idx <= freeze_days or is_frozen == 1`），消除 54 笔工单在同表内互相打架；修复可执行计划表头重复前缀 `L3 L3`/`L4 L4`。
  4. **修复沙箱派工单与 `exporter.py`**：[ApsPage.tsx:887](file:///e:/new/frontend/src/pages/ApsPage.tsx#L887) 用工厂字典映射 `DG/FS/SZ`（修复 `SZ` 错标东莞），[L921](file:///e:/new/frontend/src/pages/ApsPage.tsx#L921) 沙箱态按沙箱排程生成真实 `picking_rows`；[exporter.py:71, 83, 131](file:///e:/new/backend/app/services/exporter.py#L71) 单位全部改 `箱`、动态取实际月份名、为需求导出补齐 `(箱)` 列标。
  5. 全站 6 处产线列表统一接入自然排序 `key=lambda x: int(re.sub(r'\D', '', x) or 999)`（`L1, L2, ..., L12`）。
- **验收标准（DoD）**：
  - [ ] 重启初始化后 `/sop` 6 仓中至少 3–4 仓呈现健康余量（非 6 仓全红余量 0）；`/aps` 14 天全厂平均负荷达 **68%–85%**，`12-18`（周五）无全厂空线；`12-19` 检修覆盖 L2/L9/L12 全班次 100%。
  - [ ] 下载 `all-all-2026-12-07.xlsx` 用 Python 校验：Sheet 3 任意物料中所有标 `库存充足` 行的 `SUM(需领用量)` **必须 ≤ 该物料在库量**；Sheet 1 与 Sheet 2 冻结区标注 **100% 一致（0 冲突）**。
  - [ ] 全站 8 页及所有弹窗、浮窗、Excel 产线顺序均为 `L1 → L2 → ... → L12`。

#### `WP-08` 修复「一键少洗线排顺」、D1–D3 主管解冻拖拽、空格落位与无损压测还原（对应 A-02, v13.2/v13.3/v13.5, 会议 #5）
- **涉及文件**：
  - [aps.py](file:///e:/new/backend/app/services/aps.py#L4266), [L4805-L4896](file:///e:/new/backend/app/services/aps.py#L4805-L4896)
  - [aps_closed_loop.py](file:///e:/new/backend/app/services/aps_closed_loop.py#L719), [L934](file:///e:/new/backend/app/services/aps_closed_loop.py#L934)
  - [aps_enterprise_constraints.py](file:///e:/new/backend/app/services/aps_enterprise_constraints.py#L672)
  - [ApsPage.tsx](file:///e:/new/frontend/src/pages/ApsPage.tsx#L997), [L2324-L2395](file:///e:/new/frontend/src/pages/ApsPage.tsx#L2324-L2395), [L2606](file:///e:/new/frontend/src/pages/ApsPage.tsx#L2606), [L4117](file:///e:/new/frontend/src/pages/ApsPage.tsx#L4117)
- **施工步骤**：
  1. **让「一键少洗线排顺」真正生效**：`aps.py:4866-4896` 将优化后的同味/无敏→含敏顺序**持久化写入 `work_orders.pinned_start_date` / `seq_order`**，改前改后用**同一套**换线+CIP 口径计算（从 `active_plan["cleaning_blocks"]` 读真实 CIP），使 Toast 宣称的省时与 KPI 卡片严格相等且刷新后保持！
  2. **实现真“提前 3 天锁住、主管解锁可拖”**：在单笔冻结工单抽屉增加「主管授权临时解冻」按钮（仅 `管理层`/`排程主管` 可见，需填原因留痕，调后端真正更新 `is_frozen = 0` 并记审计），解冻后立即可拖拽；同时允许 `freeze_days = 0`（取消 `aps.py:4266` 的 `max(1, ...)`）。
  3. **修复甘特图空格拖拽落位与防重复 POST**：修复 `ApsPage.tsx:2324-2395` 空日格 `onDrop` 事件绑定并加 `e.stopPropagation()` 防双发请求；修复拖拽成功后 Toast 读取真实 `net_rate` 与前后 `plan_hours`。
  4. **修复一键救火 3 方案与压测无损还原**：`ApsPage.tsx:4117` 救火按钮接通真实执行 API（不再仅弹 Toast）；方案 3 改读正确键 `"vendors"`；对缺料工单隐藏无效的“加班抢产”推荐；修复 `aps_enterprise_constraints.py:672` WIP `-DONE` 拆单写入 `exec_status` 列，并确保压测一键还原**完整清理所有压测及 `-DONE` 衍生工单**。
- **验收标准（DoD）**：
  - [ ] 点击「一键少洗线排顺」后，Toast 省时数值 == KPI 卡片改前改后差值，**硬刷新浏览器 (`F5`) 后新顺序与新 KPI 完整保留**。
  - [ ] 管理层对 D2 冻结单执行“授权解冻”后可成功拖至 D5，刷新后停在 D5 且 `audit_logs` 有解冻记录。
  - [ ] 弹性区工单拖拽至完全空白的 D12 格子成功落位（HTTP 200），且网络面板仅发 1 次 POST。
  - [ ] 开启旺季压测 → 执行 WIP 拆单 → 一键还原：还原后工单总数、MO 集合与压测前 **100% 完全一致（无残留 `-DONE`）**。

#### `WP-09` 彻底根除 6 处 UI 文字叠字、窄屏崩溃、`/sop` 操作栏吸底与术语释义（对应 会议 #7/#8/#11）
- **涉及文件**：
  - [app.css](file:///e:/new/frontend/src/styles/app.css)
  - [CockpitPage.tsx](file:///e:/new/frontend/src/pages/CockpitPage.tsx)
  - [DemandPage.tsx](file:///e:/new/frontend/src/pages/DemandPage.tsx)
  - [SopPage.tsx](file:///e:/new/frontend/src/pages/SopPage.tsx#L1633-L1666)
  - [ApsPage.tsx](file:///e:/new/frontend/src/pages/ApsPage.tsx)
- **施工步骤**：
  1. **修复窄屏崩溃**：经营总览主容器移除固定 `height: 100vh; overflow: hidden` 死锁，确保在 `1280×800` 与 `1024×768` 下 4 张 KPI 卡片折行后主图仍保持 `min-height: 360px` 清晰可读。
  2. **修复 `/sop` 决策栏吸底**：为 `.v3-calc-actions` 增加 `position: sticky; bottom: 0; z-index: 20; background: #fff; box-shadow: ...`，保证在 `1280×800` 首屏无需滚动即可触达核心决策按钮。
  3. **根除 6 处实拍叠字与穿透**：
     - `/demand` 净需求缺口抽屉改用规范 `table-layout: fixed` + 合理列宽与 `text-overflow: ellipsis`；
     - `/demand` 共识变更历史弹窗加宽列距 + 原因说明自动换行；`+ 商业活动管理` 弹窗补齐不透明背景 `background: #fff` 与遮罩 `rgba(15,23,42,0.45)`；
     - `/sop` 成品台账 L2 抽屉长批号列独立换行或 `min-width: 0; overflow: hidden; text-overflow: ellipsis` 避免撞数量列；
     - `/aps` 甘特图 `🔧撞模` 徽章改为独立右上角角标不压工单号，沙箱虚影条与故障块分泳道渲染不重叠，窄绿条显示完整简码或悬停提示，可执行计划表 sticky 表头加实底背景 `background: #f8fafc; z-index: 5` 防止滚动文字穿透，沙箱财务白盒弹窗补齐 `margin-top` / `z-index` 不被顶栏裁切；
     - `/aps` 派工单 SKU 名称列加宽防压日计划量。
  4. **专业术语 `InfoTip` 普及**：为 WAPE / FVA / OTIF / DOS / MOQ / ATP / CP-SAT / MTTR / Pegging / RCCP / WIP / CIP / QMS 制作全局共享 `<TermTip term="..." />` 组件并在 6 大页面替换裸缩写。
- **验收标准（DoD）**：
  - [ ] 在 `1600×920`、`1280×800`、`1024×768` 三档分辨率下截图验收 8 大页面 + 上述 6 个抽屉/弹窗：**0 文字重叠、0 顶栏裁切、0 图表压扁**，`/sop` 操作栏在 `1280×800` 首屏可见。

#### `WP-10` AI 助手可确认执行闭环 + 行业包修复 + 20 项 `pytest` 全部清零（对应 I-04, 会议 #9, pytest 门禁）
- **涉及文件**：
  - [AiSidebar.tsx](file:///e:/new/frontend/src/components/AiSidebar.tsx) & `backend/app/agent/*`
  - [industry_intel.py](file:///e:/new/backend/app/services/industry_intel.py#L240-L860) & [industry_packs.py](file:///e:/new/backend/app/core/industry_packs.py)
  - `backend/tests/*`（20 项失败用例）
- **施工步骤**：
  1. **修复 AI 助手闭环**：
     - 在 `AiSidebar.tsx` 真正渲染 `action_draft` 动作确认卡片（展示变更前/后预览 + 「一键入沙箱推演」按钮 + 「确认执行生效」按钮），并在 LLM 不可达时降级为确定性本地意图路由（不再干等 25s 报 `• Connection error.`）；
     - 清除 `AiSidebar` 过期 `预测净毛利` 文案，补齐 `/mps`/`/inventory`/`/decisions` 路由上下文；
     - 清理后端 4 处旧 `"3 仓 14 SKU"` Prompt 硬编码，产线正则改 `r"\bL(\d{1,2})\b"` 覆盖 L10–L12；
     - 接入浏览器原生 `Web Speech API`（`SpeechRecognition`）提供语音输入按钮（不支持的浏览器优雅隐藏提示）。
  2. **修复行业包与情报雷达**：`industry_intel.py:859 → 607` 透传 `pack["intel_keywords"]`，雷达抽屉标题动态读当前行业包名，清除 `industry_intel.py:304-500` 的 9 处 `毛利率/净利润` 与碰撞料 `M-030`、修复 L240/L242 死分支；前端所有硬编码 `箱` 改为读取当前行业包单位（切换行业包时明确提示仅切换行业模板/单位或同步做系数换算，杜绝半页 `件` 半页 `箱`）。
  3. **清零全部 20 项 `pytest` 失败（详见第五章清单）**：在 `conftest.py` 强制为每个测试模块/用例使用 `tmp_path` 独立临时 SQLite（根除 `database is locked` 与测试污染），修复全部真回归 Bug，更新 6 个脆弱旧种子断言。
- **验收标准（DoD）**：
  - [ ] AI 助手输入“将 SKU-1001 下周预测上调 20% 并模拟影响”，3 秒内返回结构化 `action_draft` 卡片，点击「一键推演」进入沙箱、点击「确认应用」落库生效；提问 L10–L12 产线能准确识别。
  - [ ] 切换 `discrete_mfg` 行业包并刷新雷达，标题变为「行业情报雷达 · 通用离散 / 3C 电子」且不再回退食品新闻，页面无混杂 `箱` 单位。
  - [ ] 执行 `E:\new\.venv\Scripts\python.exe -m pytest backend/tests -q` 结果为 **`0 failed`**！

---

### Phase 2：核心供应链算法与主数据建模重构（2–3 周）

#### `WP-11` 真实跨周提前备库（Pre-build）、PAB 自动补货闭环与主图 DOS 曲线（对应 会议 #1/#2）
- **涉及文件**：[capacity.py](file:///e:/new/backend/app/services/capacity.py#L277), [cockpit.py](file:///e:/new/backend/app/services/cockpit.py#L735-L780), [sop.py](file:///e:/new/backend/app/services/sop.py#L2146-L2160), [CockpitPage.tsx](file:///e:/new/frontend/src/pages/CockpitPage.tsx)
- **施工步骤**：
  1. 在 `capacity.py` 真正接入 `planning_policy.peak_prebuild_weeks`：当未来 `W+k` 周需求超出产能上限时，向前追溯 `W+k-1 .. W+k-prebuild_weeks` 的空闲产线工时，生成**提前备库计划量（Pre-build）**并扣减对应前期剩余产能，同时计入成品仓容与效期约束。
  2. 清除 `cockpit.py:735` 伪造的 `sales * 0.97` 历史产出，改读真实历史完工/入库表；W1–W2 实排曲线严格读取 `plan_by_week`；经营总览库存视图新增 **全网及瓶颈仓 DOS（天）趋势折线**。
  3. 清除 `sop.py:2146-2160` 硬编码的 `w_dem * 0.68`（不干预红线）与 `w_dem * 1.02`（采纳绿线），改为基于**真实在途 PO + 真实 APS 排程产出 + 建议补产工单**的逐周 PAB（预计可用库存）滚算，使库存走势真实出现「跌近安全线 → 自动触发补产 → 拐点回升」的闭环形态。
- **验收标准（DoD）**：
  - [ ] 旺季周需求 > 产能时，提前 1–2 周空闲产线负荷自动抬升、库存提前蓄水，旺季周总供给（当周产出 + 期初备库）满足需求。
  - [ ] `/sop` 任意 SKU 的 PAB 曲线每一点均满足恒等式：`期末可用 = 期初可用 + 当周真实排产入库 + 在途到货 − 当周共识需求`（误差 `0.0`）。

#### `WP-12` 接入真实 OR-Tools CP-SAT 求解器 + 修正数学建模与短单工时（对应 A-01, 会议 #6）
- **涉及文件**：[aps_cpsat.py](file:///e:/new/backend/app/services/aps_cpsat.py#L203-L465), [aps.py](file:///e:/new/backend/app/services/aps.py#L3012-L3094), [aps_closed_loop.py](file:///e:/new/backend/app/services/aps_closed_loop.py#L369), [L823](file:///e:/new/backend/app/services/aps_closed_loop.py#L823), [alt_bom.py](file:///e:/new/backend/app/services/alt_bom.py#L398-L411)
- **施工步骤**：
  1. **修正 `aps_cpsat.py` 4 处致命建模错**：
     - L249–255 TOU 电价目标：按各工单时段与峰/平/谷电价表构建分段惩罚变量，删除反向的 `+ starts[i]`；
     - L376–383 跨线工序前置依赖：改为严格按同一 `parent_mo_id` / 同批次配对约束（彻底废除跨周全量笛卡尔积）；
     - L203–219 换线优化：使用 Circuit / Next-order 相邻序列变量替代 `O(n²)` 全对累计，并激活 L395 共享模具 `AddCumulative` 约束；
     - L454–465 时间坐标反算日期：按各产线真实工作日历（跳过休息日/大修日）映射，覆盖全部 L1–L12 产线；INFEASIBLE 与 TIMEOUT 诚实区分上报。
  2. **接入 APS 主工作台**：在 `aps.py` 新增策略开关，默认用 CP-SAT 求解（设置合理 3–5s 时限），仅在真超时时带明显降级标识回退启发式。
  3. **修复短单工时与真峰谷电费**：移除 `aps_closed_loop.py` 5 处 `max(1.5h/2.0h)` 硬下限（改为 `max(0.25h, qty/rate)` 支持单小时内排多张小单）；`alt_bom.py` `compute_tou_energy_bill()` 按每张工单真实排程起止时刻对照峰/平/谷电价表精确核算电费。
- **验收标准（DoD）**：
  - [ ] 12 线 120 单标准数据集下，`aps_cpsat.py` 在 5 秒内返回 `OPTIMAL` 或 `FEASIBLE`（**非 `INFEASIBLE`、非伪装 `timeout_fallback`**），且共享模具冲突数为 `0`、周日/大修日排产工时为 `0`。
  - [ ] 下发 100 箱短单（节拍 200 箱/h），排程工时为 `0.5h`（不再被强行拉长为 `1.5h/2.0h`）。

#### `WP-13` 主数据重构（工艺 → 产线 → SKU 多对多）+ 表合并 + ATP/配额防超卖（对应 I-02, I-03, v14.0/v14.1, 会议 #12）
- **涉及文件**：[v14_1_audit_fix.py](file:///e:/new/backend/app/services/v14_1_audit_fix.py#L176-L183), [aps_closed_loop.py](file:///e:/new/backend/app/services/aps_closed_loop.py#L101-L144), [food_factory_seed.py](file:///e:/new/backend/app/services/food_factory_seed.py#L402-L405), [medium_factory_scale.py](file:///e:/new/backend/app/services/medium_factory_scale.py#L140-L143), [lot_lifecycle.py](file:///e:/new/backend/app/services/lot_lifecycle.py), [order_feasibility.py](file:///e:/new/backend/app/services/order_feasibility.py), [allocation.py](file:///e:/new/backend/app/services/allocation.py), [shelf_life.py](file:///e:/new/backend/app/services/shelf_life.py), [ConfigPage.tsx](file:///e:/new/frontend/src/pages/ConfigPage.tsx)
- **施工步骤**：
  1. **主数据正向建模**：新增 `processes`（工艺模板）、`process_line_compat`（工艺 ↔ 兼容产线多对多）、`sku_line_rates`（`(sku_id, line_code)` 独立节拍/良率/优先级），废除 `v14_1_audit_fix.py:176-183` 按线抹平节拍的脚本与 `aps_closed_loop.py:101-144` 全量 `0.88x` 假笛卡尔积；补全 14 个缺失 SKU 的真实差异化节拍；在 `/config` Tab 1 提供 **`(产线 × SKU)` 矩阵配置表**（支持主/替代线独立编辑节拍与启用开关）。
  2. **解决物料编码碰撞**：将 `medium_factory_scale.py` 新增物料重编号至 `M-035+`（消除与 `food_factory_seed.py` 的 `M-029..M-032` 碰撞），重新校验 80 SKU BOM 合理性。
  3. **合并割裂双表**：以 `inventory_lots` 为唯一成品批次真值表（废弃重复的 `finished_goods_batches` 或建只读兼容 View），QA 放行实时同步成品可用库存并刷 `bump_write_version(conn)`，全局 KPI 聚合在 `LIMIT` 之前执行；统一替代料表为 `material_alternates`（废弃 `alt_bom_rules` 重复数据源）。
  4. **堵死 ATP 与配额无限超卖**：`order_feasibility.py` 原料核算扣减安全库存 + 已有工单占用，成品按批号效期逐批扣减（不因最旧一批作废整仓）；`create_soft_peg()` 加可用库存原子校验防止超卖；`allocation.py` 扣除同渠道已承诺未取消订单，并统一读取 `channel_shelf_life_rules`。
  5. **修复 `importer.py`**：先执行单位换算 `to_base_qty()` 再做 3σ 异常检测，`order_qty` 同步换算，重置函数补全 v7–v14 全部新表并调用 `bump_write_version(conn)`。
- **验收标准（DoD）**：
  - [ ] 实时库查询 `SELECT line_code, COUNT(DISTINCT net_rate) FROM sku_line_rates GROUP BY line_code`：全部 12 条产线均存在合理单品节拍差异（`> 1`），且 80/80 SKU 全部覆盖。
  - [ ] 连续对同一批 500 箱现货发起 3 次 300 箱 `create_soft_peg()`：第 1 次成功、第 2 次明确报错超卖拦截（**0 超卖**）。
  - [ ] 查询 `boms` 中坚果礼盒类 SKU，0 条关联到 PET 瓶/错误碰撞料。

---

### Phase 3：架构解耦、PostgreSQL 生产化与质量门禁（2–3 周）

#### `WP-14` 拆解 God Files、消除 136 个循环依赖与 131 处静默吞错
- **施工步骤**：
  1. 将 `backend/app/api/routes.py`（5,836 行）按领域拆为 10 个独立 `APIRouter`（`auth.py`, `cockpit.py`, `demand.py`, `sop.py`, `mps.py`, `aps.py`, `inventory.py`, `decisions.py`, `config_center.py`, `agent.py`），**禁止路由层直接写 SQL**（迁入 Service/Repository）。
  2. 将 `aps.py`（5,277 行）拆分为 `aps_solver.py`、`aps_calendar_svc.py`、`aps_kpis.py`、`aps_pegging_svc.py`；梳理服务层单向依赖 DAG（`core → db → domain_services → orchestrators → api`），清零 136 个模块循环依赖环与 131 处 `except Exception: pass`（改记结构化警告日志或显式抛业务异常）。
  3. 前端将 `ApsPage.tsx`（5,575 行）、`DemandPage.tsx`（3,519 行）、`SopPage.tsx` 按视图/弹窗拆分为独立子组件（单文件 `≤ 600` 行）并加 `React.memo`；将 `AppContext.tsx`（57 字段）拆为 `AuthContext`、`FilterContext`、`SandboxContext`、`ToastContext` 避免全树重渲染；合并 `simState`/`sandbox` 双轨道；删除 9 个前端死文件（3,597 行）；逐步将 `app.css`（9,530 行）按模块拆出 CSS Modules 并清零 100 处 `!important`；清零全部 `: any`。
- **验收标准（DoD）**：
  - [ ] 单文件行数上限：后端路由单文件 `≤ 600` 行、前端组件单文件 `≤ 800` 行；模块级循环依赖数为 **`0`**；无理由 `except: pass` 为 **`0`**；前端死文件数为 **`0`**、`tsc --noEmit` 0 错误且 `: any` 数为 **`0`**。

#### `WP-15` 统一 Schema / 外键、全量 PostgreSQL 兼容与清理启动覆写
- **施工步骤**：
  1. 引入 **Alembic** 统一托管全部业务表（补齐缺失在 `schema.sql` 中的 60 张动态建表），为关键主外键关系补齐 `FOREIGN KEY` 与高频查询索引；统一 `system_seed_flags` 列名（消除 `done_at`/`applied_at` 冲突）。
  2. 彻底清除启动时无幂等锁篡改数据的 `ensure_v74_integrity()`（**绝对禁止触碰不可变 `audit_logs`**）。
  3. 清理全部 SQLite 专属方言：11 处 `sqlite_master`（改用 `db.adapter` 元数据抽象）、11 处 `rowid`（改用显式主键 `id`）、7 处 `datetime('now')`（改用参数化 `now_iso()`）、61 处 `INSERT OR REPLACE`（改用标准 `INSERT ... ON CONFLICT DO UPDATE`）、4 处 2 参数 `MAX()/MIN()`（改用 `CASE WHEN` / `GREATEST`/`LEAST` 适配器）。
- **验收标准（DoD）**：
  - [ ] 连接真实 PostgreSQL 15+ 空库执行初始化与核心冒烟全链路（8 页查询 + 共识保存 + 补产 + 排程 + 快照回滚），**0 SQL 语法/方言错误**。
  - [ ] 连续重启服务 3 次，`audit_logs` 行数与哈希值、以及 `skus.unit` **零非预期变更**。

#### `WP-16` 自动化测试护城河与 CI 放行流水线
- **施工步骤**：
  1. 前端引入 Vitest + React Testing Library，为 `CockpitPage`、`DemandPage`、`SopPage`、`ApsPage`、`DecisionCenterPage` 补齐核心口径/交互组件单测（目标 ≥ 40 用例）。
  2. 新增 Playwright E2E 冒烟套件（覆盖登录鉴权、8 页无报错、共识保存回滚、一键补产、甘特拖拽、压测还原、Excel 导出校验、`1280×800` 窄屏断言）。
  3. 配置 GitHub Actions CI：每次 PR 自动运行 `tsc --noEmit` + `npm test` + `npm run build` + `pytest backend/tests`（SQLite + PG）+ 路由 RBAC 反射扫描。
- **验收标准（DoD）**：
  - [ ] CI 全绿作为 `feat/* → main` 合并强制门槛，任何一项失败自动阻断合并。

---

## 五、当前 20 项 `pytest` 失败分类清零对照表

| 分类 | 用例列表（共 20 项） | 根因与清零动作 | 归属工作包 |
|---|---|---|---|
| **① 测试库隔离与并发污染（2 项）** | `test_v10_aps_config.py::test_g01_shifts_calendar...`（`database is locked`）<br>`test_v14_medium_factory_scale.py::test_v14_medium_factory_scale_and_volatility`（峰谷比 1.48x < 1.80x） | 全局共享单 SQLite 文件导致写锁冲突与前序用例污染后序数据。**改用 `conftest.py` 每用例独立 `tmp_path` DB**。 | `WP-10` |
| **② 真实业务逻辑回归（7 项）** | `test_v12_8_disruption_engine.py::test_mttr_three_tier_scenarios_endpoint`（替代线负荷 0%）<br>`test_phase6_full_chain_upgrade.py::test_stage2_aps_cross_line...`（`overflow_jobs=8 != 0`）<br>`test_mts_golden_cases.py::test_v3_single_source_of_truth...`（`overstock_top 3835 vs near_expiry 21749`）<br>`test_mts_golden_cases.py::test_v32_six_module_ssot...`（舍入偏差 `185644.0 vs 185643.8`）<br>`test_phase3_agent_and_api.py::test_agent_chat...`（`SKU-1009` 静默标 `reviewed`）<br>`test_phase9_deep_ai_productization.py::test_a1_cleaning_supersession_and_rollback`<br>`test_v74_hardening.py::test_v74_factory_fk_units_and_uncensored_clean` | **真代码回归！** 逐一修复替代线节拍/溢出/库存对账/清洗回滚/Agent 工具边界 Bug，严禁篡改断言掩盖问题。 | `WP-04` / `WP-05` / `WP-06` / `WP-10` |
| **③ v14 80-SKU 扩容致旧断言过期（11 项）** | `test_mts_golden_cases.py`（`test_multi_warehouse...`, `test_v31...`, `test_v4...`, `test_v6...`, `test_v61...`）<br>`test_phase1_demand_and_data.py::test_real_demand_pipeline...`<br>`test_phase2_sop_aps_execution.py::test_sop_capacity_bottleneck...`<br>`test_v10_aps_config.py::test_a01_rate_hours_unity...`<br>`test_v11_seasonality_and_26sku.py`（2 项）<br>`test_v9_config_center.py::test_v9_tooltip_metrics...` | 早期用例硬编码 14/26 SKU、3 仓、6 线数量或旧口径。**核实业务逻辑正确后，改写为基于实际种子规模的相对不变量断言**（不再写死绝对行数）。 | `WP-07` / `WP-10` |

---

## 六、最终发布 Go / No-Go 总验收门禁表

发布前逐项打勾，**任意一项未通过均为 `NO-GO`**：

- [ ] **【安全底线】** 匿名调用全部 59 个写接口返回 `401`，低权限越权返回 `403`，免密提权已关闭。
- [ ] **【数据底线】** Global-LGBM 零未来数据泄漏、断货零双重还原、快照回滚 100% 还原基线与安全库存、7 处 `'齐套'` 硬编码已清零。
- [ ] **【零崩溃底线】** `all`/`DG`/`FS`/`SZ` 四态穿透 8 大页 + 天气 + 雷达 + 刷新 MPS：**0 个 HTTP 405/500**。
- [ ] **【口径自洽底线】** 经营总览 / 需求 / 产销平衡 / MPS / APS / 库存 / 异常中心 7 页同一指标零打架；导出 Excel 领料单累加零超卖、Sheet 1/2 冻结零冲突、无 `件`/`毛利贴皮` 残留。
- [ ] **【体验与会议闭环】** 昨日会议 12 项痛点逐项真机截图复验通过；`1600×920` 与 `1280×800` 下 0 文字重叠、`/sop` 操作栏首屏吸底可见、AI 助手支持动作确认执行。
- [ ] **【质量与工程底线】** 根目录 17 个旧补丁/zip 已清理；`tsc --noEmit` 0 错误；`pytest backend/tests` **0 failed**；PostgreSQL 冒烟与 Playwright E2E 全绿。
