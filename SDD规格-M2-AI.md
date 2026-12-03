# SDD规格-M2-AI（AI 子闸2/3）

权威源：施工图纸 §10（§10.3 三表 DDL、§10.4 状态机/确认契约、§10.5 三凭据/红线 R1–R4、§10.6 回流、§10.7 四场景、§10.10 SLA、§10.11 验收 T1–T12、§10.12 子闸）；技术架构方案 §5.2–5.3；架构与编码约定 §3；`core/guards/promote.py`；`AGENT.md`。

## 1. 目标与铁律
AI 只提候选、只起草文本：**不拍板、不写数值、不改时间、不升证据等级、不碰门禁**。建议箱是 AI→业务表唯一入口；状态跃迁只追加 `ai_suggestion_event`（append-only）；业务行 `audit_ref` ↔ 建议 `business_ref` 双向引用。

## 2. 范围
子闸2：审核状态机 PENDING→CONFIRMED/MODIFIED_CONFIRMED/REJECTED→REVOKED；四场景生成（EVENT_EXTRACT/FACTOR_CANDIDATE/ATTRIBUTION_DRAFT/DIAGNOSIS_CANDIDATE）。
子闸3：驳回回流+撤销补偿+审核 SLA 四档+建议箱排序。
不注册 main.py、不改 T01–T05 源文件、不改三个页面、不引入 MLflow/重型组件、不 git commit。

## 3. 三凭据物理分离（§10.5.1）
| 凭据 | 角色 | scope | 唯一能力 |
|---|---|---|---|
| 生成 | role_ai_generator | ai:generate | 建议 INSERT + 自身行 SELECT |
| 审核人 | role_ai_reviewer | ai:review | 建议 SELECT + 审核动作 + 反馈 INSERT |
| 确认服务 | role_ai_confirmer | ai:confirm | 建议状态 UPDATE + 业务表 INSERT（带 audit_ref）+ 事件 INSERT |

确认服务凭据不允许被人员或 AI 直接持有。越权：`AI_WRITE_DENIED`（写业务表/红线列）、`FORBIDDEN`（调审核接口/门禁/promote）。

## 4. 四红线（§10.5.3）
- R1 不碰门禁：`promote()`/门禁表对三凭据 REVOKE；payload 黑名单 `gate/verdict/published`；只读工具白名单不含门禁。
- R2 不写数值：黑名单 `forecast_value/feature_value/impact_pct`；数值字面量一律 `PAYLOAD_SCHEMA_VIOLATION`；影响估计只能是 `evidence_ref` 引用。
- R3 不碰时间：黑名单 `known_at/business_known_at/origin/approval_ref/derived_category`；`known_at` 服务端注入；回测由生成列+`COALESCE` 判定。
- R4 不升证据等级：`evidence_grade` REVOKE UPDATE；归因卡固定枚举 `观察性(非实验)`/`证据不足`；`confidence` 物理分离，界面标“仅为排序参考，非证据等级”。

## 5. 确认即契约五必带（§10.4.4）
`review_by`(网关注入)、`review_at`(服务端时间)、`review_reason`(≥8字符非空白)、`review_evidence_ref`(非空)、`business_ref`+`business_table`(审核服务同事务生成)。请求体 `extra="forbid"`，夹带上述字段即 `PAYLOAD_SCHEMA_VIOLATION`；缺任一即 `CONFIRM_CONTRACT_INCOMPLETE`。DB CHECK `ck_confirm_contract` 兜底。

## 6. 状态机（§10.4.3）
合法：∅→PENDING(GENERATE)、PENDING→CONFIRMED(CONFIRM)、PENDING→MODIFIED_CONFIRMED(MODIFY_CONFIRM)、PENDING→REJECTED(REJECT)、CONFIRMED/MODIFIED_CONFIRMED→REVOKED(REVOKE)。其余（PENDING→REVOKED、CONFIRMED→REJECTED、REJECTED→任意、CONFIRMED→PENDING）`INVALID_TRANSITION`；重复确认 `CONFLICT`（expected_state=PENDING 乐观锁）。

## 7. 四场景与幂等（§10.7）
统一 `TriggerEvent{scenario,as_of,scope,actor,trigger_kind}`；三触发（SCHEDULED/EVENT/MANUAL）共用幂等键与建议箱唯一约束 `(tenant_id,idempotency_key)`。场景专属校验：事件抽取无时间字段；因子候选不写注册表/群模板按群；归因卡第4层无实验则 `insufficient_evidence` 且无数字；诊断候选反证必填。

## 8. 回流与撤销（§10.6 / §10.4.6）
驳回必带理由码(七值)+文本；`payload_digest=sha256(规范化业务语义字段+tenant_id)`；反馈 append-only；生成前拉取同类型最近≤50条/≤90天作负向文本，指纹相同且未撤销→`IDEMPOTENT_HIT`，语义相近→降权（confidence 不改）。撤销沿 `audit_ref` 1 跳反查全部业务行，写补偿标记行（不物理删除）+ REVOKE 轨迹。

## 9. SLA 四档与排序（§10.10）
P0=EVENT_EXTRACT/4 工作小时；P1=DIAGNOSIS_CANDIDATE/8；P2=ATTRIBUTION_DRAFT/1 工作日；P3=FACTOR_CANDIDATE/2 工作日。排序键：PENDING 优先 → urgency 升序 → (created_at+sla_duration) 升序 → created_at 升序；`sla_remaining<0` 显示已超时。提醒 50%/20%/超时/>1工作日，不改变状态、不自动确认。

## 10. 交付文件（白名单）
`backend/app/core/ai/{suggestion_box,review_state_machine,credentials,red_lines,four_scenarios,feedback_loop,sla}.py`；`backend/app/api/v1/ai_suggestions.py`（导出 router 不注册）；`backend/db/migrations/009_ai_suggestions.sql`（幂等三表+audit_ref）；`backend/tests/acceptance/test_ai_m2.py`（T1–T12+子闸2/3）；`frontend/src/components/ai/`（建议箱/审核三查/驳回回流）。

## 11. 验收判据
T1 越权写业务表 100% 拒；T2 AI 调审核接口 100% FORBIDDEN；T3 无契约 100% 拒；T4 伪造审核人/业务引用 100% 拒；T5–T8 门禁/数值/时间/证据等级注入 100% 拒；T9 非法转移 100% 拒；T10 重复确认 100% CONFLICT；T11 裸查 100% LEAK_GUARD_VIOLATION；T12 事后注入 0 次判定。子闸2：#4–#6/#11–#12、T5–T9；子闸3：#7–#10/#13–#15、T10–T12。

## 12. 验证命令
`python -m pytest backend/tests/acceptance/test_ai_m2.py -v`；全量 `python -m pytest`；009 在独立临时库 `sft_m2_ai_verify` 执行并清理；`ruff check backend/app/core/ai backend/app/api/v1/ai_suggestions.py`；`mypy backend/app/core/ai`；`cd frontend && npm run build`。
