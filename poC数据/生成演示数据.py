# -*- coding: utf-8 -*-
"""
生成 PoC 演示数据：真实底座 + 模拟补丁
- 真实底座：FreshRetailNet-LT 城市0/门店274，101 SKU，769 天
- 模拟补丁：known_at（入库延迟）、绝对价格、成本/毛利、渠道、business_known_at
- 输出：一份 CSV + 一份字段说明，不写任何系统代码
"""
import pyarrow.parquet as pq
import pyarrow as pa
import pyarrow.compute as pc
import pandas as pd
import numpy as np

np.random.seed(20261202)

print("步骤1: 读取真实底座（城市0/门店274）...")
cols = ['city_id','store_id','management_group_id','first_category_id','second_category_id',
        'third_category_id','product_id','dt','sale_amount','stock_hour6_22_cnt',
        'discount','holiday_flag','activity_flag',
        'precpt','avg_temperature','avg_humidity','avg_wind_level']
# 先用 parquet 统计信息定位命中行组（快），再精确过滤
import pyarrow.compute as pc
pf = pq.ParquetFile('FreshRetailNet-LT-train.parquet')
# 找 city_id 列和 store_id 列的索引
names = [pf.schema_arrow.names.index(c) for c in ['city_id','store_id']]
parts = []
for i in range(pf.metadata.num_row_groups):
    rg = pf.metadata.row_group(i)
    c0 = rg.column(names[0]).statistics
    c1 = rg.column(names[1]).statistics
    # 快速跳过：city 不含0 或 store 不含274 的行组
    if not (c0 and c0.has_min_max and c0.min <= 0 <= c0.max):
        continue
    if not (c1 and c1.has_min_max and c1.min <= 274 <= c1.max):
        continue
    t = pf.read_row_group(i, columns=cols)
    mask = pc.and_(pc.equal(t['city_id'], 0), pc.equal(t['store_id'], 274))
    parts.append(t.filter(pc.fill_null(mask, False)))
df = pa.concat_tables(parts).to_pandas().reset_index(drop=True)
print(f"  真实底座: {len(df)} 行, {df.product_id.nunique()} SKU, {df.dt.min()} ~ {df.dt.max()}")

print("步骤2: 补 occurred_at / 周粒度字段...")
df['occurred_at'] = pd.to_datetime(df['dt'])
df['year_week'] = df['occurred_at'].dt.strftime('%G-W%V')

print("步骤3: 模拟补丁 A — known_at（入库延迟 3-7 天，按记录）...")
# 真实数据只有发生日，模拟"系统第一次拿到"的延迟
# 促销数据入库慢（7天），日常数据快（3天）
delay = np.where(df['discount'] < 1.0,
                 np.random.randint(5, 9, len(df)),   # 促销信息入库慢 5-8 天
                 np.random.randint(2, 5, len(df)))   # 日常数据入库 2-4 天
df['ingest_delay_days'] = delay
df['known_at'] = df['occurred_at'] + pd.to_timedelta(delay, unit='D')
df['known_at'] = df['known_at'].dt.strftime('%Y-%m-%d')
df['occurred_at'] = df['occurred_at'].dt.strftime('%Y-%m-%d')

print("步骤4: 模拟补丁 B — business_known_at（促销方案提前定，需审批）...")
# 对约 30% 的促销记录，模拟"业务上更早已知"（提前 3-10 天），需审批引用
biz_known = pd.Series([None] * len(df), dtype=object)
approval_ref = pd.Series([None] * len(df), dtype=object)
promo_idx = df.index[df['discount'] < 1.0].tolist()
n_biz = int(len(promo_idx) * 0.3)
for i in np.random.choice(promo_idx, n_biz, replace=False):
    biz_known.iloc[i] = (pd.to_datetime(df.loc[i,'occurred_at']) - pd.Timedelta(days=int(np.random.randint(3,11)))).strftime('%Y-%m-%d')
    approval_ref.iloc[i] = 'APPR-' + str(10000 + i)
df['business_known_at'] = biz_known
df['business_known_approval_ref'] = approval_ref

print("步骤5: 模拟补丁 C — 绝对价格/成本/毛利（按品类给合理区间）...")
# 按 first_category_id 给每个品类一个价格基准（生鲜：蔬菜便宜、肉类贵）
cat_price_base = {
    8: 12.0, 9: 25.0, 11: 18.0, 15: 30.0,
    18: 20.0, 19: 15.0, 25: 22.0, 27: 28.0, 28: 16.0
}
# 每个 SKU 在品类基准上有 ±30% 波动
sku_price = {}
for sku in df['product_id'].unique():
    cat = df.loc[df['product_id']==sku, 'first_category_id'].iloc[0]
    base = cat_price_base.get(cat, 20.0)
    sku_price[sku] = round(base * np.random.uniform(0.7, 1.3), 2)
df['list_price'] = df['product_id'].map(sku_price)
# 实际售价 = 挂牌价 × 折扣率（discount 是真实的）
df['actual_price'] = (df['list_price'] * df['discount']).round(2)
# 单位成本（毛利 15%-35%，按 SKU 固定）
sku_margin = {sku: round(np.random.uniform(0.15, 0.35), 3) for sku in df['product_id'].unique()}
df['gross_margin'] = df['product_id'].map(sku_margin)
df['unit_cost'] = (df['list_price'] * (1 - df['gross_margin'])).round(2)

print("步骤6: 模拟补丁 D — 渠道（线上/线下，按 SKU 固定，约 25% 线上）...")
sku_channel = {sku: ('online' if np.random.random() < 0.25 else 'offline')
               for sku in df['product_id'].unique()}
df['sales_channel'] = df['product_id'].map(sku_channel)

print("步骤7: 补缺货标记（真实字段派生，非模拟）...")
df['is_stockout'] = (df['stock_hour6_22_cnt'] > 0).astype(int)
df['is_promo'] = (df['discount'] < 1.0).astype(int)

print("步骤8: 加证据等级标记（关键——模拟字段必须标注）...")
df['known_at_grade'] = '模拟'
df['price_cost_grade'] = '模拟'
df['channel_grade'] = '模拟'
df['business_known_grade'] = np.where(df['business_known_at'].notna(), '模拟+需审批', '不适用')
df['real_fields'] = 'sale_amount/stock_hour6_22_cnt/discount/holiday_flag/activity_flag/weather'

print("步骤9: 输出...")
out_cols = [
    'occurred_at','known_at','business_known_at','business_known_approval_ref','ingest_delay_days',
    'city_id','store_id','management_group_id','first_category_id','second_category_id','third_category_id','product_id',
    'sale_amount','is_stockout','stock_hour6_22_cnt','discount','is_promo','holiday_flag','activity_flag',
    'precpt','avg_temperature','avg_humidity','avg_wind_level',
    'list_price','actual_price','unit_cost','gross_margin','sales_channel','year_week',
    'known_at_grade','price_cost_grade','channel_grade','business_known_grade','real_fields'
]
df_out = df[out_cols].copy()
df_out.to_csv('PoC演示数据-真实底座加模拟补丁.csv', index=False, encoding='utf-8-sig')

print(f"\n完成: PoC演示数据-真实底座加模拟补丁.csv")
print(f"  行数: {len(df_out)}, 列数: {len(out_cols)}")
print(f"  SKU: {df_out.product_id.nunique()}, 时间: {df_out.occurred_at.min()} ~ {df_out.occurred_at.max()}")
print(f"  缺货记录: {df_out.is_stockout.sum()} ({df_out.is_stockout.mean()*100:.1f}%)")
print(f"  促销记录: {df_out.is_promo.sum()} ({df_out.is_promo.mean()*100:.1f}%)")
print(f"  业务可知时间声明: {df_out.business_known_at.notna().sum()} 条（均带审批引用）")
