# P0-9b/9c/9d/9e 前端参考值呈现 + 看板同步 · 实现说明

## 1. 需求依据

权威源：`产品体验问题与改造方案.md` 第 458–528 行（第九节 P0 打回）。
五条验收标准见第 510–527 行"真正的验收标准（不是'测试全绿'）"。

后端 P0-9a 已就绪：B 档 `points[].point` 有真实值、`evidence_grade=人工假设`、`reason`、`upgrade_condition`、`references[].range_label`；C 档 `min_history_rejected=true` 且 `point=null`；A 档正式区间不变。顶层 `evidence_grade` 保持 `"模拟"`，未触碰。

## 2. 改动范围（严格白名单）

| 文件 | 改动 |
|---|---|
| `frontend/src/components/forecast/ForecastFanChart.tsx` | FanPoint/FanReference 增加后端字段；B 档判档只认 `evidence_grade`，不再用 `point===null` 反推；浅色虚线圆点 + "参考值"标注 + 橙色"证据不足"Chip；图例用后端 `range_label`；展示 reason + upgrade_condition；C 档明说"不出图不出参考值" |
| `frontend/src/pages/ForecastWorkbench.tsx` | 点预测列 B 档显示"参考值 XX"；判定列加橙色"证据不足"Chip；表下警示显示后端 reason + upgrade_condition；C 档拒绝文案；快捷日期改为演示数据末日并标注"演示数据截至 2025-07-13" |
| `frontend/src/components/board/index.ts` | BoardData 增加 `referenceTier/referenceReason/referenceUpgradeCondition/referenceRange`；B 档不再判"算不出"；风险文案改为"N 个参考值待升级"；抽屉 number/range/risk 显示 reason + upgrade_condition；BoardForecastPoint 带 evidence_grade |
| `frontend/src/pages/Board.tsx` | 总量显示"参考值 XX"+橙色"证据不足"Chip+可信度说明+升级条件；③风险清单文案改"N 个参考值待升级" |
| `frontend/src/components/board/BoardRangeChart.tsx` | B 档画浅色虚线参考点 + "参考值"/"证据不足"标注，不再空白或说"算不出" |
| `E:/xiangmu/P0-9bcde实现说明.md` | 本文档 |

**未改**：后端、core/、App.tsx、其他页面、未执行 git commit。

## 3. 实现要点

- 判档只读后端标记：B 档 = `points[].evidence_grade === '人工假设'` 或 `references[]` 非空；C 档 = `min_history_rejected`；A 档 = 有 P10/P90 且 coverage 通过。前端不反推周数、不写死 reason/upgrade 文案。
- 图例：A 档才写"80% 预测区间（基于历史残差共形校准）"；B 档使用后端 `references[].range_label`（"参考范围（非统计区间）"），不冒充统计区间。
- P0-9d：`DEMO_DATA_LAST_DATE = '2025-07-13'`（取自 `poC数据/PoC演示数据-业务闭环扩展版.csv` 末行），按钮点此日期，旁注数据截止日。原先用系统当前日期，会落到数据范围外。

## 4. 真正的验收（逐条打开页面读文字）

验证环境：项目原有 8000 后端为旧进程（未 reload，返回 P0-9a 之前的 `point=null` 数据），
另起 8001 全新后端 + 临时 vite 配置代理到 8001（端口 3001），全程真浏览器打开页面读取文字。
截图目录：`e:/.workbuddy/spaces/2026_12_01_16-36-42/p09_shots/`

### ① B 档（17 周，n=101）
截图：`p09_shots/01_B_tier_forecast.png`

页面原文：
- 表格：`h=1周　参考值 20.000　证据不足　证据不足　证据不足　不可判定`；h=2/4/8 同样为"参考值 XX"
- 图上标注：`参考值`；警示 Chip：`证据不足`；说明：`此数为参考值，不作统计承诺；攒够门槛后自动升级。`
- 图例：`参考范围（非统计区间）` / `实线=历史　浅色虚线+圆点=参考值（非统计区间）　橙色标=证据不足　灰色竖线=预测起点`
- 原因：`历史仅 17 周，不足 52 周门槛；覆盖率样本 n=101 < 400，实测覆盖率不可判定。此数为参考，不作承诺。`
- 升级条件：`攒够 52 周历史 + 400 样本后升为正式区间`

判定：PASS（点预测不是"—"；浅色虚线点+标注+橙色警示齐备；原因与升级条件均为后端真实字段原文）

### ② C 档（3 周）
截图：`p09_shots/02_C_tier_reject.png`

页面原文：
- `不出图不出参考值`
- `这张图不画：历史仅 3 周，不足 1 个月最低门槛（4 周），请补充历史数据后重试`
- 表格点预测列：`h=1周 —`、`h=2周 —`、`h=4周 —`、`h=8周 —`（无数字位）

判定：PASS

### ③ A 档（61 周，n=414，coverage=0.797）
截图：`p09_shots/03_A_tier_formal.png`

页面原文：
- 图例：`80% 预测区间（基于历史残差共形校准）`
- 表格：`h=1周 19.470 14.942 19.470 27.944 0.797 通过`（h=2/4/8 同类）
- 无"参考"标注，无"证据不足"Chip，无 B 档警示

判定：PASS

### ④ 端到端：B 档预测 → "在看板查看"
截图：`p09_shots/04_B_tier_board.png`、`p09_shots/04_B_tier_board_drawer.png`

看板页面原文：
- `① 当前范围预计总量` / `参考值 18` / `件` / Chip `证据不足`
- `可信度说明：历史仅 17 周，不足 52 周门槛；覆盖率样本 n=101 < 400，实测覆盖率不可判定。此数为参考，不作承诺。`
- `升级条件：攒够 52 周历史 + 400 样本后升为正式区间`
- `③ 风险清单` / `1 个参考值待升级` / `· 222：参考值，证据不足，待升级（点开看详情）`
- 抽屉：`这条风险是什么意思` / `历史仅 17 周…此数为参考，不作承诺。 升级条件：攒够 52 周历史 + 400 样本后升为正式区间` / `建议：按参考值谨慎使用，等数据攒够后自动升级。`

判定：PASS（不是"算不出"；小窗口抽屉含 reason + upgrade_condition）

### ⑤ 快捷日期
截图：`p09_shots/05_quick_date.png`

页面原文：
- `演示数据截至 2025-07-13，此按钮取数据范围内可用日期`
- 点击"用昨天的日期"后输入框值：`2025-07-13`
- 点"生成预测"后出现 `预测已生成`，表格含 `h=1周`

判定：PASS

## 5. 工程验证

- `npm run build`（tsc --noEmit && vite build）通过。
- `git status --short` 仅显示 5 个白名单前端文件被修改；未改后端/core/App.tsx/其他页面；未执行 git commit。

**IS_PASS: YES**
