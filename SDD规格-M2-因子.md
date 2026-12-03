# SDD规格-M2-因子 · 因子子闸3（特征集血缘 + as_of 强制 + 群模板批量确认）

权威源：施工图纸 §8.2（DDL）/§8.3（入场券）/§8.4（API）/§8.6（证据门禁）/§8.7（认领）/§8.11（子闸3）/§8.14（群模板）；技术架构方案 §5.2–5.3（判据驱动，不引入 MLflow/Timescale/ClickHouse/MinIO/K8s）；架构与编码约定 §3；AGENT.md §三/§五。

范围白名单：`backend/app/core/features/`、`backend/app/api/v1/features.py`、`backend/db/migrations/007_factor_registry.sql`、`backend/tests/acceptance/test_factor_m2.py`、`frontend/src/components/features/`、`SDD规格-M2-因子.md`。不改 main.py / T01–T05 源文件 / 三个页面；不 git commit。

## G1 入场券 fail-closed（§8.3 / §8.10 #1–#5）
- 判据：20 个缺任一必填字段的注册请求 → 100% HTTP 422 + `FEATURE_ADMISSION_INCOMPLETE`，注册表零新增。
- 判据：10 个 `实证` 无 `evidence_ref` → 100% 422 `EVIDENCE_REF_MISSING`；10 个 `人工假设` 带引用 → 100% 422 `HYPOTHESIS_REF_FORBIDDEN`；10 个 `ingest_at` → 100% 422 `KNOWN_AT_STRATEGY_INVALID`；10 个 `business_declared` 无审批引用 → 100% 422 `KNOWN_AT_APPROVAL_MISSING`。
- 实现：API 层 Pydantic `extra=forbid` + before/after validator；DB 层 007 CHECK 同规则；证据等级与错误码逐字复用 `core/guards/evidence.py`，不自造。

## G2 人工假设物理隔离（§8.6.2 / §8.10 #9 / 决策71）
- 判据：特征集成员中 `人工假设` 或非启用因子 → 0 条进入预测输入；`excluded_members[]` 显式列出被排除项及理由。
- 实现：`evidence_guard.is_prediction_eligible()` 应用层过滤 + SQL 视图 `v_prediction_feature` 物理过滤 + 007 生成列 `prediction_input_eligible`（由 `evidence_grade <> '人工假设' AND status='启用'` 派生，无人工写入通道）。

## G3 强制 as_of（§8.2.4 / §8.10 #12）
- 判据：20 次无 `as_of` 的特征值查询 → 100% HTTP 422 `LEAK_GUARD_VIOLATION`。
- 判据：非特权角色裸查 `feature_value` 且未 `SET LOCAL app.as_of` → 0 行（fail-closed）；`v_feature_asof(as_of, feature_set_id)` 仅返回 `known_at <= as_of` 行。
- 实现：API 层手工校验抛 `ContractViolation(LEAK_GUARD_VIOLATION)`；RLS 策略 `feature_asof_guard` 用 `current_setting('app.as_of', true)`；表函数强制两参数无默认。

## G4 血缘 100% 展开（§8.2.5 / §8.8 / §8.11 子闸3）
- 判据：随机抽 50 个预测点 → 100% 可从 `snapshot_id` 展开到 `feature_set_version` → 成员（因子+版本）→ `feature_claim` → `ods_batch_id + ods_object + ods_field`；任一环缺失即该点判不通过。
- 实现：`lineage.expand_lineage()` 纯函数按快照锚点展开，输出逐点链与 `complete` 标记；DB 层用 004 的 `forecast_point` + 007 的四个表做同口径 SQL 取证。

## G5 群模板批量确认与异类（§8.14.5 / §8.14.7）
- 判据：一次确认覆盖群内全部非异类 SKU（200 群 / 2 万 SKU 场景确认次数 ≤ 群数+异类数）；异类 `deviation_score > threshold(默认2.5)` → `outlier_flag=true` 且不继承；16 指标缺失 → "证据不足"，不继承不判异类。
- 判据：模板版本化 `supersedes_id` 指向旧版，旧版保留 `失效`，历史 `feature_set_id` 不回写；确认三凭据（reason≥8/evidence_ref/audit_ref）缺一 → 422 `CONFIRM_CONTRACT_INCOMPLETE`；证据等级取成员最低档，不升档。
- 实现：`group_template.py` 纯函数 + 007 三张 meta 表、唯一部分索引 `uq_gtemplate_one_active`、CHECK `ck_gtemplate_effective`。

## G6 静态与产物验证
- `pytest backend/tests/acceptance/test_factor_m2.py -v` 全绿；全量 `pytest` 不回归；`004+007` 在独立临时库 `sft_m2_factor_verify` 顺序执行且幂等重跑，跑完 DROP。
- `ruff check` / `mypy` 零错误；`cd frontend && npm run build` 退出 0。

验证命令（逐条贴真实输出）：
```
cd E:/xiangmu && python -m pytest backend/tests/acceptance/test_factor_m2.py -v
cd E:/xiangmu && python -m pytest -q
cd E:/xiangmu && python -m ruff check backend/app/core/features backend/app/api/v1/features.py backend/tests/acceptance/test_factor_m2.py
cd E:/xiangmu && python -m mypy backend/app/core/features backend/app/api/v1/features.py
cd E:/xiangmu/frontend && npm run build
```
