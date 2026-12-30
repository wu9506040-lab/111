# 可组合工业 SaaS 平台架构蓝图与演进路线图

> **定位**：本文档为 `smart-mfg-plan-agent` 从「单行业演示/定制底座」演进为「元数据驱动的可组合工业计划 SaaS 平台（Metadata-Driven Composable APS/IBP Platform）」的长期北极星架构文档。  
> **记录日期**：2026-12-30  
> **基线提交**：`ac8527d`（SQLite/PG16 双兼容，163 张数据表，110+ 后端服务，57/57 前端单测）

---

## 一、10 维度 SaaS 成熟度实测体检表

基于当前代码库实测（`163` 张表、`0` 张表含 `tenant_id`、7+ 核心服务直接 import `food_factory_seed`、`3` 套重叠开关体系、`17` 个前端文件接入 `platformCaps` / `useTerminology`）：

| # | 专业维度 | 成熟度 | 已建成资产 | 核心卡点 / 短板 |
| :-: | :--- | :-: | :--- | :--- |
| 1 | **规范工业本体**<br>Canonical Domain Model | **65%** | 163 张表覆盖厂/仓/线/SKU/多级 BOM/批次/工单/副资源/委外/DRP；支持 `blank` 空账套启动 | `0` 张表含 `tenant_id`（目前一客一库）；缺联产/副产与 `fulfillment_mode`；存在历史并存配置表 |
| 2 | **反腐层与双向连接器**<br>ACL & Connector Contract | **80% ★** | `ingestion.py`（指纹映射+品名提换算+隔离带+回滚）、`connectors.py`（CIDR 白名单+防 SSRF）、`connector_outbox` 幂等重放 | 缺标准化金蝶/用友/SAP 插件式映射配方与状态回写契约包 |
| 3 | **元数据驱动架构**<br>Metadata-Driven | **55%** | `backend/app/core/industry_packs/*.json` + 运行时动态注册自定义行业包 | 多个核心服务仍直接 import `food_factory_seed`，含 `if pack_id == "fmcg_food"` 分支；缺租户自定义属性（UDF Schema） |
| 4 | **工艺路线与多资源模型**<br>Routing & Multi-Resource | **60%** | `processes` + `process_line_compat` + `sku_line_rates` + `rate_resolver.py` 三层联动节拍 + `secondary_resources` | `skus` 缺 `primary_process_code`、`routing_operations` 缺 `process_code` 且绑死 `line_code`；多处仍用商业品类 `category` 充当工艺 |
| 5 | **可插拔约束插件体系**<br>Constraint Registry | **65%** | `feature_registry.py`（4 态开关）+ CP-SAT 支持模具并发/TOU 电价/周期重置/换线聚团 | `CAPABILITY_CATALOG` / `planning_feature_registry` / `aps_orchestration_operators` 三套开关重叠；新增约束需改求解器源码 |
| 6 | **生产与履约原型策略**<br>MTS / MTO / ATO / 委外 | **35% ⚠️** | 成熟的 MTS 预测备库 + 急单 CTP + 局部 `subcontract_orders` | **最大业务盲区**：`skus` 缺 `fulfillment_mode` 与解耦点（Decoupling Point），无法同厂混跑 MTS/MTO/ATO |
| 7 | **多维计划层级与聚合**<br>Multi-Dimensional Hierarchy | **55%** | 厂/线、品类/SKU、6 仓 DRP、周/月/季聚合、`sku_unit_conversions` | 层级为固定列，不支持集团→事业部→车间→工作中心任意树形层级与自定义权重反摊 |
| 8 | **外置规则与目标函数**<br>Externalized Rules & Weights | **75% ★** | `planning_policy.py` 外置 80+ 项计划/批量/成本/选线权重/自治阈值参数 | 仅支持全局/单厂扁平参数，缺条件作用域规则引擎（`IF 条件 THEN 策略`） |
| 9 | **三层配置继承架构**<br>Core → Pack → Tenant | **60%** | JSON 行业包 + `system_kv` 覆盖 + L0/L1/L2 分层意识已建立 | `DEFAULT_POLICY` 仍带食品默认语义；配置散落在 5 张表，缺统一三层继承合并器与升级 Diff 保护 |
| 10 | **能力驱动自适应界面**<br>Capability-Driven UI | **65%** | `platformCaps` + `useTerminology()` 覆盖 17 个核心前端文件 | 页面列、表单与筛选仍以 JSX 写死，不支持按租户 UDF Schema 自动渲染扩展列/换线维度 |

---

## 二、四波 SaaS 化演进深度设计

### Wave P1：制造内核彻底解耦（当前落地波次）

#### 1. 目标 ER 拓扑
```text
skus (商业属性 category + 主工艺 primary_process_code)
  │ 1 : N
  ▼
routing_operations (op_seq 1..N, process_code, 可选首选 line_code, wait_after_hours)
  │ N : 1
  ▼
processes (process_code, process_name, default_rate, process_eff_factor)
  │ N : M  (一道工艺可跑多线；一条柔性产线可兼任多工艺)
  ▼
process_line_compat (process_code, line_code, priority, eff_factor, is_enabled)
  │ N : 1
  ▼
production_lines (factory_code, 班次/工时/周日休/检修日历)
  │
  └─► sku_line_rates (SKU × 产线 × 工艺 精细化层: sku_maturity_factor, manual_rate_override)
```

#### 2. 唯一权威节拍公式
$$\text{effective\_rate} = \begin{cases} \text{manual\_rate}, & \text{manual\_rate\_override} = 1 \\ \text{process\_base\_rate} \times \text{process\_eff\_factor} \times \text{line\_eff\_factor} \times \text{sku\_maturity\_factor}, & \text{otherwise} \end{cases}$$

#### 3. 核心原则
- **商业品类（`category`）与制造工艺（`process_code`）彻底分离**：预测/经营分析按品类，排产/跨线/合批/工时按工艺。
- **零漂移幂等迁移**：`skus.primary_process_code` 与 `routing_operations.process_code` 回填不覆盖已有非空值，不修改任何既有 `net_rate` 或 `std_rate`。
- **一机多能展示规范**：甘特图「按工艺族分组」每条物理产线仅渲染 1 条泳道（归入 `priority=1` 主工艺族），兼任工艺以紧凑标签呈现。
- **严格外键 422 校验**：主数据写入非法 `process_code` 或 `line_code` 一律返回 HTTP `422`。

---

### Wave P2：混合生产与履约原型（MTS / MTO / ATO / ETO）

#### 1. 核心数据模型扩展
- `skus` 新增：
  - `fulfillment_mode TEXT NOT NULL DEFAULT 'MTS'`（`MTS | MTO | ATO | ETO`）
  - `is_decoupling_point INTEGER NOT NULL DEFAULT 0`（半成品解耦点标记，如通用面坯/白胚/公共 PCB）
- 新增 `bom_outputs` 表支持 **联产品 / 副产品（Co-product / By-product）**：
  - `(bom_id, output_sku_id, output_type, yield_ratio, cost_alloc_ratio)`，解决流程化工/食品/冶金「一炉产出多规格 SKU」的库存与成本分摊。
- `routing_operations` 扩展 `routing_group_id` 与 `is_subcontract`（`vendor_code`, `subcontract_lead_days`, `unit_fee`），支持 **替代工艺路线（Alternative Routing）** 与 **工序外协路由**。

#### 2. 端到端拉动 vs 推动规则
| 模式 | 预测输入 | 安全库存 | MRP 净需求 | APS 工单关联 |
| :--- | :--- | :--- | :--- | :--- |
| **MTS** | 强依赖预测 + 实单冲销 | 启用 DDMRP 红黄绿带 | 预测 + 补库 − 可用现货 | 预测补位 + 实单 Pegging |
| **MTO** | 零预测驱动 | 强制 0（按单采购/按单排产） | 仅 `sales_orders` 实单 | 1:1 强绑定客户订单与交期 |
| **ATO** | 半成品按预测、成品按实单 | 半成品设缓冲，成品 0 | 半成品走 MTS，总装走 MTO | 前道入解耦仓，后道按实单触发组装 |
| **ETO** | 无历史预测 | 0 | 项目 WBS / 工程清单驱动 | 里程碑关键路径约束 |

---

### Wave P3：统一约束插件中心、三层配置继承与租户 UDF Schema

#### 1. 单一约束插件注册中心（Constraint Plugin Registry）
合并现有的 3 套重叠体系：
- `backend/app/core/industry_packs` 的 `CAPABILITY_CATALOG`
- `planning_feature_registry`（`feature_registry.py`）
- `aps_orchestration_operators`（`aps_orchestrator.py`）

统一抽象为标准接口：
```python
class ConstraintPlugin(Protocol):
    key: str
    domain: str  # material | resource | storage | policy | energy | quality
    def apply_to_cpsat(self, model, ctx, mode: Literal["hard", "soft", "monitor"]) -> None: ...
    def validate_schedule(self, schedule, ctx) -> list[ConstraintViolation]: ...
```

#### 2. 三层配置继承合并器（带来源溯源）
```text
effective_config = merge(L0_platform_core, L1_industry_pack, L2_tenant_override)
```
每项生效参数附带 `provenance: "core" | "pack:<id>" | "tenant"`。升级 `L0` 内核时永不覆盖 `L2` 租户定制，并可自动输出升级前后配置 Diff。

#### 3. 租户自定义属性（UDF Schema）
新增 `entity_custom_attributes` 与 `custom_attribute_values`（或 JSONB `attrs` 列）：
- 允许企业动态定义 1–10 个关键工程属性（如：化工的`色号`/`酸碱性`/`闪点`、五金的`材质`/`表面处理`/`模具号`、食品的`过敏原`/`温层`）。
- **换线矩阵泛化**：由硬编码口味/过敏原改为绑定租户选定的 `changeover_attr_keys`，自动计算序列相关换型耗时（A→B 与 B→A 非对称）。
- **前端自适应渲染**：表格列、筛选器、甘特图卡片与导出模板自动读取 UDF Schema 生成。

---

### Wave P4：商业多租户 SaaS 与 ERP 连接器生态

#### 1. PG16 多租户隔离选型决策矩阵
| 维度 | Schema-per-Tenant（推荐） | Row-level `tenant_id` (RLS) |
| :--- | :--- | :--- |
| 数据隔离强度 | 物理 Schema 隔离，满足制造业客户审计红线 | 逻辑行级隔离，依赖策略零遗漏 |
| 163 张表改造成本 | **极低**（连接池 `SET search_path` 即可，零改业务 SQL） | 极高（全部 163 张表加列、建索引、改唯一键） |
| 沙箱克隆 / 导出回灌 | 天然支持单租户 Schema 快照与恢复 | 需逐表按 `tenant_id` 过滤导出 |
| 超大租户数量上限 | 适用中大型 B2B（数百~数千家工厂） | 适用超海量小微（万级以上） |

#### 2. ERP / MES 标准连接器契约包
将金蝶云星空、用友 U8+、SAP S/4HANA 的字段指纹映射、增量拉取窗口、单位换算规则与 Outbox 状态回写沉淀为独立 JSON Recipe 包，接入现有 `ingestion.py` 与 `connector_outbox`。

#### 3. 多维计划层级与 Top-Down 拆解
将固定列（`factory_code`、`category`、`main_channel`）升级为可配置维度树表 `hierarchy_nodes(dim, node_id, parent_id, level)`，支持按历史占比/预测权重/人工权重进行任意层级间的 Roll-up 汇总与 Disaggregation 拆解。
