# -*- coding: utf-8 -*-
"""FreshRetailNet-LT 对制造业智能需求预测平台方案的字段适配检查"""
import pyarrow.parquet as pq
import pandas as pd

pf = pq.ParquetFile('FreshRetailNet-LT-train.parquet')

# 抽样多个行组以获得跨门店/SKU 的代表性样本
frames = []
for i in [0, 100, 500, 1000, 2000, 4000, 6000, 7869]:
    frames.append(pf.read_row_group(i).to_pandas())
df = pd.concat(frames, ignore_index=True)

print("=" * 70)
print("FreshRetailNet-LT 字段适配检查（抽样 %d 行）" % len(df))
print("=" * 70)

# 方案标准实体映射
mapping = [
    ("产品实体 product", "product_id", "SKU 编码", "直接映射"),
    ("品类层级 category", "management_group_id / first/second/third_category_id", "四级品类", "直接映射，正好支撑层级协调"),
    ("客户/门店 entity", "store_id + city_id", "客户/仓维度", "映射为客户或仓（语义接近，非制造业经销商）"),
    ("时间 occurred_at", "dt", "业务发生日", "直接映射（日粒度，可上卷到周）"),
    ("销量 measure", "sale_amount", "销量", "直接映射，但已全局归一化（乘过系数）"),
    ("缺货标记", "stock_hour6_22_cnt / hours_stock_status", "缺货日/缺货小时", "★直接映射，方案最核心的缺货还原可验证"),
    ("促销 discount", "discount", "促销折扣", "直接映射，验证促销增量剔除"),
    ("活动标记", "activity_flag", "已知计划事件", "映射为事件日历的已知计划事件"),
    ("节假日", "holiday_flag", "中国法定节假日", "直接映射为事件日历节假日"),
    ("天气因子", "precpt / avg_temperature / avg_humidity / avg_wind_level", "外生因子", "★直接映射，验证因子体系"),
    ("价格", "—", "item_price", "缺失（discount 有折扣率，但无绝对价格）"),
    ("known_at 双时间", "—", "已知时间", "缺失（只有 dt 发生时间，无入库时间）"),
    ("实际值分层", "—", "观测/还原/估算", "需自行构造（可用 stockout 标注反推真值）"),
    ("渠道", "—", "线上/线下", "缺失"),
]

print("\n%-22s %-52s %s" % ("方案标准实体", "数据集字段", "适配结论"))
print("-" * 100)
for entity, field, note, verdict in mapping:
    print("%-22s %-52s %s" % (entity, field[:50], verdict))

print("\n" + "=" * 70)
print("覆盖率统计")
print("=" * 70)
covered = sum(1 for m in mapping if not m[1].startswith("—"))
print("可直接映射的实体: %d / %d (%.0f%%)" % (covered, len(mapping), covered/len(mapping)*100))

print("\n" + "=" * 70)
print("关键因子分布（抽样）")
print("=" * 70)
print("缺货小时>0 的样本占比: %.1f%%" % ((df['stock_hour6_22_cnt'] > 0).mean() * 100))
print("缺货小时数 分布: min=%d, median=%d, max=%d" % (
    df['stock_hour6_22_cnt'].min(), df['stock_hour6_22_cnt'].median(), df['stock_hour6_22_cnt'].max()))
print("有折扣 (discount<1) 占比: %.1f%%" % ((df['discount'] < 1).mean() * 100))
print("折扣力度 范围: %.2f ~ %.2f" % (df['discount'].min(), df['discount'].max()))
print("节假日占比: %.1f%%" % ((df['holiday_flag'] > 0).mean() * 100))
print("活动占比: %.1f%%" % ((df['activity_flag'] > 0).mean() * 100))
print("时间跨度: %s -> %s" % (df['dt'].min(), df['dt'].max()))
print("城市数: %d, 门店数: %d, SKU数: %d" % (
    df['city_id'].nunique(), df['store_id'].nunique(), df['product_id'].nunique()))

print("\n" + "=" * 70)
print("结论：这套数据能验证什么 / 不能验证什么")
print("=" * 70)
print("能验证: 缺货还原(F03)、促销剔除(F04)、事件日历(F10)、因子体系(天气)、")
print("        层级协调(MinT)、回测协议、画像分群、双时间(需构造known_at)")
print("不能验证: 价值台账金额折算(销量归一化)、价格因子()、渠道差异、")
print("          制造业经销商场景、known_at 双时间(数据本身没有)")
