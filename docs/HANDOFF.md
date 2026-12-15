# MTS 智能产销决策平台 V3.0 — 研发交接日志（HANDOFF）

> 唯一开发分支：`feat/refactor-4page-prototype`  
> 演示企业：`东莞智造食品有限公司`（食品饮料行业）

---

## 2026-12-15 · 阶段二下（Phase 2B）：库存健康工作台 + 智能排产工作台重构

- **完成阶段**：阶段二下（Phase 2B，基于已验收基线 `fe9053b` 接续开发，未回退或破坏阶段一/阶段二上成果）
- **Commit 信息**：`feat(v3): 重构库存健康工作台与智能排产工作台（阶段二下）`

### 1. 改动文件清单
- **后端服务与启动初始化**：
  - `backend/app/services/sop.py`：新增 `ensure_inventory_health_seeded`、`get_inventory_health_v3`、`get_materials_v3`、`toggle_material_alternate`（幂等补齐 3 仓：`WH-DG` 华南东莞总仓 / `WH-JX` 华东嘉兴中转仓 / `WH-TJ` 华北天津分仓，支持单仓自动降级、食品 `< 1/3` 保质期临期预警与已审批替代料实时重算齐套率）。
  - `backend/app/services/aps.py`：新增 `ensure_aps_v3_seeded`、`_build_aps_v3_meta`、`recompute_aps_v3`、`sync_aps_to_mes`，并在 `get_aps_overview` 中返回 `freeze_days`、`shadow_mode`、`ai_recommendations` 与 `bom_eta_map`（幂等补齐前 3 天冻结工单、第二周滚动工单与设备检修窗口）。
  - `backend/app/api/routes.py`：新增/扩展 Phase 2B 路由。
  - `backend/app/main.py`：在 `ensure_platform_ready()` 中接入 `sop.ensure_inventory_health_seeded(conn)` 与 `aps.ensure_aps_v3_seeded(conn)`。
- **前端页面与样式**：
  - `frontend/src/pages/SopPage.tsx`：重构为 V3.0 库存健康工作台（双视角切换、箱/万元口径、4 张 KPI 卡含 5 色健康度窄段不叠字、异常待办队列联动分仓水位对比 + 多仓调拨/补产实时算账滑块 + 单仓自动降级 + Recharts 8 周安全水位走势 + 原料替代料一键启用/撤销）。
  - `frontend/src/pages/ApsPage.tsx`：重构为 V3.0 智能排产工作台（4 张核心 KPI 卡、重算最优排程 / 导出冻结期派工单 CSV / 同步下发 MES 支持 Shadow Mode 提示、14 天双区车间甘特图 `D1–D3` 硬冻结区 + `D4–D14` 弹性区含换线/CIP 清洗损耗块与设备检修窗口、右侧精简工单详情抽屉支持 BOM ETA 查看及弹性区改线/移日实时刷新、下方异常工单池 + AI 调度推荐一键拉起全站推演态）。
  - `frontend/src/styles/app.css`：追加 `.v3-sop*`、`.v3-aps*`、`.v3-gantt*`、`.v3-wo-*` 语义化样式，适配 `1440×900` 桌面视口零横向滚动条。

### 2. 新增 / 修改的 API 路径
- `GET /api/v1/sop/health`（支持 `factory`、`warehouse`、`category`、`single_warehouse` 参数）
- `GET /api/v1/sop/materials-v3`（返回 14 天原料齐套率、缺口、在途 PO ETA 与已审批替代料方案）
- `POST /api/v1/sop/alternates/{material_id}/toggle`（一键启用/撤销替代料并实时重算齐套率与释放工单数）
- `GET /api/v1/aps/overview?horizon_days=14`（扩展返回 `freeze_days`、`shadow_mode`、`ai_recommendations`、`bom_eta_map`）
- `POST /api/v1/aps/recompute`（保护前 3 天冻结区，重算 14 天最优排程）
- `POST /api/v1/aps/sync-mes`（自动检测治理中心 `shadow_mode`，影子模式仅留存对比快照并提示，正式模式记录 MES 下发批次）

### 3. 自检结果
- **前端生产构建 (`npm run build`)**：`tsc --noEmit && vite build` 通过，**0 报错**（产物 `SopPage` 26.35 kB、`ApsPage` 18.29 kB）。
- **零类型债扫描 (`:\s*any\b|as any|eslint-disable` on `frontend/src`)**：**0 匹配**。
- **后端核心接口校验（FastAPI TestClient）**：
  - `GET /api/v1/sop/health` -> **200 OK**（3 仓、9 条异常待办、14 SKU、DOS 9.8 天、4 批次 `<1/3` 临期预警）
  - `GET /api/v1/sop/health?single_warehouse=true` -> **200 OK**（1 仓自动降级结构验证通过）
  - `GET /api/v1/sop/materials-v3` -> **200 OK**
  - `POST /api/v1/sop/alternates/M-003/toggle` -> **200 OK**（启用后齐套率 `43.8% -> 50.0%`，释放 2 笔工单；撤销后准确回退）
  - `GET /api/v1/aps/overview?horizon_days=14` -> **200 OK**
  - `POST /api/v1/aps/recompute` -> **200 OK**（32 笔 14 天工单、冻结区锁单、5 个换线/CIP 清洗块、3 个检修窗口、3 条 AI 推荐）
  - `POST /api/v1/aps/sync-mes` -> **200 OK**（Shadow Mode 影子保护提示正确触发）
  - 回归验证：`GET /api/v1/cockpit/overview`、`GET /api/v1/governance/center` 均 **200 OK**。

### 4. 审核端重点核验建议
1. `SopPage`：核验 5 色健康度条在窄段无文字重叠；拖动「跨仓调拨量 / 紧急补产量」滑块时重卡车次、干线运费、调出仓剩余安全天数、综合净收益与 8 周曲线同步刷新；点击「一键加入全站平行推演态」正常拉起橙色沙盒条；切换「原材料齐套与保供」一键启用/撤销替代料实时更新齐套率。
2. `ApsPage`：核验 `1440×900` 视口下 14 天双区甘特图零横向滚动条；点击 `D1–D3` 冻结区工单触发冻结保护提示并引导走全站推演；点击 `D4–D14` 弹性区工单在右侧抽屉改线/移日后实时刷新；点击「同步下发 MES」在 Shadow Mode 下弹出影子保护提示。
3. 后续阶段三（Phase 3）待排期：后端 Schema 扩展、三速时钟防抖与实单冲减、以及 `mts.md` 第 8 章黄金用例 `pytest` 回归。
