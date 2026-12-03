# SDD规格-M2 事件时间治理（事件子闸 3）

> 权威源：《施工图纸-终版》§9（§9.1–§9.9）/ §3.2.3；《技术架构方案》§5.1–§5.4（组件启用由判据驱动，不引入重型组件）；《架构与编码约定》§3；《AGENT.md》。本规格只写事件域落点，时间语义、审批状态机、错误码逐字复用既有权威源，不自造。

## 1. 范围 / 不做清单
- 做：`std.event` 三时间字段 + 四条 CHECK + `derived_category` 生成列 + 三个 IMMUTABLE 判定函数 + `v_event_asof` + RLS；事件可知性纯函数（复用 T01 `knowledge_time`）；审批三字段约束与引用校验；回测每原点断言 + 隔离审计；事件 API router（导出不注册）；事件日历/审批前端组件。
- 不做：不改 `main.py`、不改 T01–T05 源文件、不改三页面、不改 `knowledge_time.py`；不引入 Timescale/ClickHouse/MinIO/MLflow/OTel（§5.3 判据未触发）；不 git commit。

## 2. 数据契约（DDL 以 §9.2.2 / §9.3 为准）
| 对象 | 契约 |
|---|---|
| `std.event` | 表落在 STD 标准事实区，`event_id` uuid PK，`tenant_id` 网关注入；三时间字段 `occurred_at`/`known_at`/`business_known_at` 齐全；`known_at ≥ ingest_at`；`event_end_at ≥ occurred_at`；`0 ≤ impact_strength ≤ 1` |
| 四条 CHECK | `ck_biz_known_order`（biz ≤ known）、`ck_biz_known_approval`（与引用同生共死）、`ck_biz_known_source`（与来源同生共死）、`ck_known_after_ingest`；与 §3.2.3 同名同逻辑 |
| `derived_category` | `text GENERATED ALWAYS AS (CASE WHEN business_known_at IS NOT NULL THEN '已知计划事件' ELSE '事后确认事件' END) STORED`；任何写入路径不可指定 |
| 三个 IMMUTABLE 函数 | `fn_event_known_time`=COALESCE(biz, known)；`fn_event_available_at`（≤origin 为可用）；`fn_event_exclusion_reason`（`EVENT_BIZ_KNOWN_AFTER_ORIGIN` / `EVENT_KNOWN_AFTER_ORIGIN`，否则 NULL） |
| `v_event_asof(p_as_of)` | 无默认值；WHERE `fn_event_known_time(known_at, business_known_at) ≤ p_as_of`；输出 `known_time`/`known_time_source`/`derived_category`/审批引用 |
| RLS | `event_asof_guard`：`fn_event_known_time(...) ≤ current_setting('app.as_of', true)::timestamptz`；未设 as_of 零行可见 |
| 列级权限 | 录入凭据禁写三字段与 known_at/ingest_at；审批凭据唯一可写三字段；app 默认角色无基表 SELECT |
| 幂等 | 008 可重跑：`CREATE TABLE IF NOT EXISTS`、约束/策略条件补建、函数先 DROP 再 CREATE（005 的占位 v_event_asof 返回列不同，必须重建） |

## 3. 核心纯函数契约（backend/app/core/events/）
| 模块 | 契约 |
|---|---|
| `event_categories.py` | IMMUTABLE 纯函数：`event_known_time`、`event_available_at`、`exclusion_reason`、`derived_category`；与 SQL 三函数逐字同口径；复用 `knowledge_time.require_aware`，naive 拒绝；类别只由 biz 是否非空判定，与 event_type / 录入人无关 |
| `event_asof.py` | `is_event_visible(...)` = `knowledge_time ≤ as_of`；`known_time_source` 恒为 `business_declared` / `first_ingest`；as_of 缺失或 naive → `LEAK_GUARD_VIOLATION` |
| `approval.py` | 声明三字段同生共死；`business_known_at ≤ known_at`；引用必须 `APPROVED` 且非空；驳回后仍可录入，类别为事后确认事件；修改需新版本 + 新引用 |
| `isolation_audit.py` | append-only 审计行：事件 ID / 原点 / 可知时间 / 原因码 / 请求来源；失败即写，不许口头说明 |
| `backtest_assert.py` | 每原点遍历 candidate_event_ids，产出 `AssertionResult`；非空返回即失败，抛 `LEAK_GUARD_VIOLATION` 并写审计；`assert_all_origins` 覆盖 12 原点，任一失败即中止 |

## 4. API 契约（backend/app/api/v1/events.py，仅导出 router）
- `POST /v1/events`：`extra=forbid`（类别字段/known_at/ingest_at/tenant_id 入参即 422）；请求体 `event_type`/`entity_keys`/`occurred_at`/`impact_strength`/`source_system` 必填；三字段同生共死；错误码 `EVENT_CATEGORY_READONLY`/`BIZ_KNOWN_TRIO_INCOMPLETE`/`BIZ_KNOWN_ORDER_VIOLATION`/`KNOWN_AT_APPROVAL_MISSING`/`APPROVAL_NOT_GRANTED`。
- `GET /v1/events`：`as_of` 必填无默认，缺参/naive → `LEAK_GUARD_VIOLATION`；带 `origin` 时追加 `availability` 与 `exclusion_reason`；响应 `{code,data,message}`。
- `POST /v1/events/{event_id}/declare-business-known`：仅发起审批，返回 PENDING 引用，不直接放宽边界。
- 本任务不注册进 `main.py`（由总控统一装配）。

## 5. 前端契约（frontend/src/components/events/）
- 事件日历：类别列只读文本（无下拉/勾选/编辑控件），固定提示"类别由时间字段与审批状态自动判定，不接受人工指定"。
- 双时间面板：实线为 `occurred_at`/`known_at`，虚线为经审批的 `business_known_at`（可点开审批引用与来源）；顶部 `as_of` 变化时可用性三态实时重算。
- 审批组件：`business_known_at` 填写后显示来源说明与【发起审批】，批准后回填引用；未声明时明确显示"可知时间 = 首次知道时间"。
- 归因标注固定携带"模型归因，非因果"与可知时间。

## 6. 可证伪判据（§9.8 #8–#10、#13–#16；子闸 3 退出标准）
| # | 判据 | 阈值 | 采样规程 / 判定 |
|---|---|---|---|
| 1 | 12 原点断言 | 100% | 12 个原点逐个执行断言 SQL/Python；带入事件可知时间均 ≤ origin，否则回测中止并记审计 |
| 2 | 隔离审计完整 | 100% | 20 次引入晚于原点事件；100% `LEAK_GUARD_VIOLATION`，审计含事件 ID/原点/原因码/请求来源 |
| 3 | 事后声明拦截 | 100% | 20 次构造请求（无引用/伪造引用/直写库）100% 被拒 |
| 4 | 类别只读 | 100% | 10 次请求体携带类别字段 100% `EVENT_CATEGORY_READONLY`；生成列无法写入 |
| 5 | 保守性 | 100% | 抽取无 biz 事件，`known_time=known_at`、`known_time_source=first_ingest` |
| 6 | 来源/审批可查 | 100% | 事件来源系统、录入人、approval_ref 可展开且内容与审计一致 |
| 7 | CI 常驻 | 每次发版必过 | 事件验收测试 + 29 项常绿契约测试全绿 |
| 8 | migration | 0 报错/0 增量 | 独立临时库执行 008 两次，对象数量不增 |

## 7. 验证命令（真跑贴输出）
`pytest backend/tests/acceptance/test_events_m2.py -q` → 全量 `pytest backend/tests -q` → 独立临时库 008 两次 → `ruff check backend` + `mypy backend/app` → `cd frontend && npm run build`。

## 8. 失败路由
源码未实现 → 工程师；测试预期与规格冲突 → QA；规格与施工图纸冲突 → 架构师先补规格；验证未真跑不得声称通过。
