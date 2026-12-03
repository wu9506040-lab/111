-- SDD-T02 种子数据入口：37,471 行 × 34 列临时输入（真实底座 + 模拟补丁）。
-- 权威源：poC数据/演示数据-字段说明.md；技术架构方案 §8.1；施工图纸 §3.4（批次号+SHA-256）。
-- 声明：这是临时输入，将来整体替换真实企业数据；模拟字段 *_grade=模拟，永不作为实证。
--
-- 文件字节指纹：4eb7654d8c0591476ea921220525a9fc91e2741be62dc4d92c368ede62188f36
-- 稳定批次号：4783d7f5-d55b-507d-84cd-40a2e555f867
-- 导入器：python backend/scripts/import_demo_csv.py --import
--   （37,471 行由导入器逐行写入 ods.raw_snapshot / fact_demand，保持字节哈希一致；
--     不在本文件内联 37,471 条 JSON，避免种子文件膨胀与哈希漂移。）

-- 批次登记哨兵行（row_no=0）：记录文件指纹与真实字段清单，幂等可重放。
INSERT INTO ods.raw_snapshot (
  batch_id, row_no, sha256, payload, evidence_grades, real_fields, ingested_at
) VALUES (
  '4783d7f5-d55b-507d-84cd-40a2e555f867',
  0,
  '4eb7654d8c0591476ea921220525a9fc91e2741be62dc4d92c368ede62188f36',
  '{"seed": true, "source": "PoC演示数据-真实底座加模拟补丁.csv", "row_count": 37471, "columns": 34, "sku_count": 101}'::jsonb,
  '{"known_at_grade":"模拟","price_cost_grade":"模拟","channel_grade":"模拟","business_known_grade":"模拟/不适用"}'::jsonb,
  ARRAY['sale_amount','stock_hour6_22_cnt','discount','holiday_flag','activity_flag','weather']::text[],
  '2026-12-03T00:00:00Z'::timestamptz
)
ON CONFLICT (batch_id, row_no) DO NOTHING;

COMMENT ON COLUMN ods.raw_snapshot.sha256 IS
  'SDD-T02：同文件重导入字节哈希必须一致（施工图纸 §3.4 决策 25）';
