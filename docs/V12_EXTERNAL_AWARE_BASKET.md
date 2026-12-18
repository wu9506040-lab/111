# MTS 产销一体智能平台 v12 设计说明：外部环境感知 + 多因子事件篮子沙箱

> 基线：`master` @ `633963e`（v11 验收版）。本版本在不动主界面 5 页签结构的前提下，补齐“天气自动感知、行业情报雷达、多因子组合推演”闭环。

## 1. 旧版问题复盘与补盲

| 问题 | 旧版现状 | v12 处理 |
| --- | --- | --- |
| 天气能力缺失 | 因子池里的「天气」因数据源停更被筛成剔除，预测/排产完全不感知天气 | 接入 Open-Meteo（免费免 Key），自动抓取工厂关联地点未来窗口天气，按品类敏感度规则写入因子贡献层「实时天气修正」并进入真实预测/APS；离线时读缓存或平稳归零并明示状态 |
| 行业情报空白 | 无外部资讯入口 | 后台 RSS 聚合食品饮料/原料/冷链/节令/政策资讯，相关性过滤 + 同源去重 + 红/橙风险分级 + 量化影响测算；只读展示，绝不自动写任何正式计划 |
| 沙箱看不到输入 | `/sandbox/event` 只把最后一次 `event_text` 存在 `event_meta`，提交后输入消失 | 新增持久化「多因子事件篮子」：每条输入保留原文、来源、解析后的结构化标签，可逐条启停/编辑/删除/清空 |
| 只能单事件孤立推演 | 固定 3 套候选方案，无法叠加多条资讯/天气/手输消息 | 事件篮子把多条因子合成为一组真实操作序列，在隔离克隆库上一次性重放并输出基线 vs 组合情景对比与逐条归因 |
| 口径错配 | 需求（8 周）与 APS（14 天）混排展示，易误读 | 对比区明确标注指标窗口：需求/缺口 = 8 周共识口径；负荷/OTD/利润 = 14 天 APS 口径；齐套率 = 当前物料口径；改量后同步调整工单并重排，保证方向与数值闭合 |
| 外部数据风险 | — | 天气/资讯全部带来源、抓取时间、数据性质（实况/预报/历史/气候参考/离线估算）；网络异常不阻断主流程；资讯进入沙箱必须人工勾选并二次点击“综合推演”，转正前再确认 |
| 同源新闻重复 | — | 多关键词抓取后按规范化标题相似度 + 链接 + 来源去重，保留最新一条，批次最多 40 条 |
| 预测流水线冲掉天气因子 | `screen_factors` 会按 `factor_values` 把无历史表的因子标为剔除 | `screen_factors` 明确跳过自动外部因子，天气修正在每次需求流水线发布时重新计算写入 |
| 沙箱转正不可回滚成本因子 | `plan_bundle` 快照未包含 SKU 成本/毛利 | 快照新增 `skus_econ`（unit_cost / gross_margin），成本冲击可随转正一键回滚 |

## 2. 后端能力设计

### 2.1 天气服务 `backend/app/services/weather.py`

- 数据源：Open-Meteo（Geocoding + Forecast + Archive），超时 4s，进程内短缓存 + SQLite 缓存表。
- 时间窗口路由：
  - 过去（早于今天-7 天）：Archive 历史实况接口；
  - 今天-7 天 ~ 今天+15 天：Forecast 接口（含 `past_days`）；
  - 今天+16 天以后：取近 5 年同期（±2 天）历史 Archive 均值，标记为「近 5 年同期气候参考」；
  - 网络不可用：优先返回未过期/过期缓存（标记 `stale_cache`）；无缓存时返回离线季节估算（仅用于展示，标记 `fallback_climate`，不写入正式预测）。
- 城市解析：内置华南/全国重点城市坐标表优先，未命中再调 Open-Meteo Geocoding（中文名去“市”+ countryCode=CN 优先）。
- 新表：
  - `weather_cache(cache_key PK, location_name, latitude, longitude, timezone, start_date, end_date, data_kind, source_status, payload_json, fetched_at, expires_at)`
  - `weather_demand_adjustments(version, sku_id, week_start PK 组合, factory_code, location, week_avg_temp, week_max_temp, week_min_temp, precip_mm, rain_days, category, uplift_pct, delta_qty, rule_note, data_kind, source_status, computed_at)`
- 业务融合规则（透明可解释，写入因子贡献层的「实时天气修正」，因子池标记 `系统自动源·白名单`）：
  - 饮料/冲调：周最高温 ≥28°C 起每 +1°C 上调 0.8%（封顶 +8%）；周最低温 ≤8°C 起每 -1°C 下调 0.6%（下限 -5%）；周内 ≥10mm 降雨天数 ≥3 再 -1.5%。
  - 礼盒/糕点/糖果/零食：周内 ≥10mm 降雨天数 ≥2 或累计降水 ≥35mm，下调 2%~4%；礼盒类遇极端高温（≥35°C）再 -1%。
  - 规则净影响限制在 [-6%, +8%]，只在 `week_start >= as_of_date` 且基线 >0 的 SKU×周生效。
- 流水线融合：`forecasting.run_demand_pipeline` 在基线落库后自动调用 `weather.apply_weather_to_forecast`，同时写 `weather_demand_adjustments` 与 `factor_contributions`；APS `get_aps_overview` 附带 `weather_context` 风险摘要（读取缓存，不阻塞）。
- 接口：
  - `GET /api/v1/weather/current?location=&factory=`
  - `GET /api/v1/weather/query?location=&start_date=&end_date=&factory=`
  - `GET /api/v1/weather/business-context?factory=all`
  - `POST /api/v1/weather/refresh`

### 2.2 行业情报雷达 `backend/app/services/industry_intel.py`

- 抓取：Google News RSS（中文食品/饮料/原料/冷链/政策/年货/竞品 6 组查询），失败时可回退 Bing News RSS；每批最多 40 条，TTL 30 分钟，后台定时刷新；离线保留上次缓存，无缓存写入 5 条离线样例并显式标记 `offline_fallback`。
- 处理：相关性词表打分（<0.25 丢弃）→ 标题规范化 + `difflib` 相似度去重（≥0.82 视为同源）→ 分类（原料价格/冷链物流/消费趋势/政策监管/竞品动态/节令大促）→ 风险等级（red 红色预警 / orange 橙色关注 / yellow 一般 / low 正向）→ 确定性量化影响。
- 量化影响结构：方向、指标、低/高幅度、受影响品类、周期、置信度、估算依据、可编辑的 `sandbox_preset`。
- 新表：`industry_intel_items`、`industry_intel_batches`。
- 接口：
  - `GET /api/v1/intel/feed?force=0`（自动判断过期刷新，返回 items + summary + source_status）
  - `POST /api/v1/intel/refresh`
- 只读红线：情报服务只写 `industry_intel_*` 表，不触碰预测/共识/工单/排程/主数据。

### 2.3 多因子事件篮子沙箱 `backend/app/services/event_basket.py` + `sandbox_engine.py`

- 存储：复用 `sandbox_sessions.event_meta_json`：
  ```json
  {
    "basket": [{
      "id": "B-01", "source_type": "manual|intel|weather",
      "source_label": "手输消息", "raw_input": "原文",
      "source_ref": {"url": "...", "source_name": "...", "published_at": "..."},
      "enabled": true,
      "parsed": {
        "factor_type": "demand|capacity|supply|cost|mixed|unrecognized",
        "factor_label": "需求 +8%", "summary": "饮料 · 未来 2 周 · +8%",
        "params": {"pct": 8, "categories": ["饮料"], "weeks_count": 2, "scope_type": "category"},
        "interpretation_basis": "规则解析：识别到品类「饮料」与幅度 +8%",
        "confidence": 0.86, "warnings": []
      }
    }],
    "basket_dirty": false, "basket_evaluated": true,
    "attribution": [...], "main_drivers": [...]
  }
  ```
- 解析规则（手输文本）：依次识别 产能停机（产线+小时）→ 原料延迟（物料+天数）→ 成本冲击（原料/运费涨价%）→ 需求变化（订单/促销/天气/竞品/客户反馈±%，箱数按基线折算成 %）；未识别仍入篮子，标 `unrecognized` 并提示用户编辑为可量化因子。周数默认 2 周，年货/春节/大促类默认 4 周。
- 一条篮子项可有多个操作（如“冷链受阻”= 包材延迟 + 物流成本冲击）；采集自情报/天气的项直接携带结构化 `params`，原文保留资讯标题/天气摘要。
- 接口：
  - `POST /api/v1/sandbox/basket/parse-preview`（输入预览解析，不落库）
  - `POST /api/v1/sandbox/{sid}/basket/items`（`manual` 传 raw_input；`intel` 传 intel_id；`weather` 传 location/start_date/end_date）
  - `PUT /api/v1/sandbox/{sid}/basket/items/{item_id}`（`enabled` / `raw_input` / `params_patch`）
  - `DELETE /api/v1/sandbox/{sid}/basket/items/{item_id}`
  - `DELETE /api/v1/sandbox/{sid}/basket`（清空）
  - `POST /api/v1/sandbox/{sid}/basket/evaluate`（综合推演）
- 综合推演引擎：
  1. 在内存克隆库/SAVEPOINT 上重放所有启用因子（需求批量调参、停机、物料延迟、成本冲击）；
  2. 计算 8 周需求逐 SKU 差值，生成 `aps_sync_scenario_demand` 同步工单（增量新建/减量收缩非冻结工单，冻结工单不动），再 `aps_regenerate(keep_locked)` 真实重排；
  3. 输出 `comparison.formal / sandbox / delta`、`basket.attribution`（每条因子直接需求变化、成本毛利变化、产能/物料影响说明）、`main_drivers` 摘要、`wo_diff`、`conflict_alerts`；
  4. 新操作类型：`cost_shock_apply`（按原料成本占比 60% 折算 unit_cost/gross_margin）、`aps_sync_scenario_demand`（情景需求同步至工单）。
- 隔离与转正：
  - 篮子增删改/切换只更新 session JSON，不重算、不影响正式库；修改后 `basket_dirty=true`；
  - `evaluate` 仅在克隆库试算；`commit` 前若 `basket_dirty=true` 拒绝并提示先重新推演；
  - `commit` 自动拍 `plan_bundle` 快照（含 `skus_econ`），按序重放操作，签发 CR，支持一键回滚；
  - 兼容旧 `/sandbox/event` 与 `/sandbox/{sid}/op`：旧 3 套候选方案仍可用，单事件会自动落入事件篮子首项；篮子推演时保留用户手工追加的 `origin=manual` 操作。

### 2.4 降级与限流

- 所有出站请求：连接+读取总超时 4s；天气缓存业务窗口 6h、查询缓存 30min~24h；情报 TTL 30min；刷新并发用 `system_kv` 分布式锁，失败自动回退缓存/离线样例并明示来源状态。
- 后台刷新：应用启动后 2s 首次刷新天气+情报，此后每 30 分钟检查一次（pytest 环境跳过，避免干扰隔离测试库）；刷新通过线程化执行并先用 SQLite autocommit 独立连接预热天气/情报缓存，再以短事务写天气调整台账，避免占用事件循环与 SQLite 写锁。

## 3. 前端交互设计（5 页签不变，入口轻量）

1. **顶栏轻量入口**
   - 天气入口：`☀ 天气`，点击打开右侧天气抽屉；宽度克制，hover 显示来源/更新时间与自动天气因子已接入预测/排产说明。
   - 行业雷达入口：`◉ 行业雷达` + 红/橙角标（仅红橙数量），点击打开右侧情报抽屉。
2. **天气抽屉（WeatherCenterDrawer，宽 640）**
   - 当前天气卡（实况温度、最高/最低、降水、风、数据性质与来源状态）。
   - 任意地点 × 任意日期查询：地点输入 + 单日/区间起止 + 快捷“今天/未来7天/历史示例”；温度折线 + 降水柱状图；数据性质徽标（实况/预报/历史/气候参考/离线估算）。
   - 自动业务联动区：未来周天气趋势 + 各品类需求修正（周/箱/百分比）+ 对排产分析的影响说明 + 数据状态。
   - 主按钮「把该天气信号带入推演沙箱」：调用沙箱篮子天气项接口并打开沙箱。
3. **行业情报抽屉（IntelRadarDrawer，宽 640）**
   - 顶部状态条：最近抓取时间、来源状态（实时/缓存/离线样例）、红橙数量。
   - 风险筛选 chips（全部/红色/橙色）与类别筛选；列表卡展示标题（外链）、来源+发布时间、风险徽标、摘要、量化影响（受影响品类、幅度、置信度、估算依据）。
   - 每条可勾选；底部固定操作栏「带入推演沙箱（N）」；不勾选可直接关闭，绝不改写任何正式数据。
4. **多因子事件篮子推演沙箱（GlobalSimBar 重构）**
   - 顶栏状态条：标题「多因子推演沙箱」、启用因子数、正式基线 vs 组合情景关键差值、按钮「展开/收起」「转正落地」「放弃」。
   - 展开主面板两栏（左 44% 事件篮子 / 右 56% 对比结果）：
     - 左栏：输入框 +「加入篮子」+ 示例快捷 chips；条目卡显示来源徽标、原始输入引用、解析标签、可编辑参数（类型/幅度/品类/周数等）、启停 checkbox、编辑/删除；顶部显示“已启用 x / 共 y”与「清空」。
     - 右栏：主按钮「开始综合推演（x 个因子）」；未推演时显示引导空态；结果区先展示 6 张基线与情景对比卡（8 周需求、8 周产销缺口、14 天峰值负荷、齐套率、14 天 OTD、14 天净利），每张卡显示正式值 → 情景值 + 差值；随后「主要变化归因」列表与摘要；工单差异可折叠查看；「转正落地」需在确认框勾选确认后才调用 commit。
   - 旧单事件候选方案（若有）折叠在「参考应对方案」区域，不干扰多因子主流程。