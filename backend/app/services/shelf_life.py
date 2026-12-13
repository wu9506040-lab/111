"""库存最短剩余保质期基线：按品类/物料属性给出真实差异化天数，替代全员 fallback 90 天。

设计原则：
1. 成品以「临期出货压力」为主：礼盒/糕点等短保品类 18~60 天，糖果/冲调等长保品类 120~180 天；
2. 原料以「可存储性」为主：鲜果馅料/发酵液 14~30 天，面粉/坚果 60~120 天，包材/内托 270~365 天；
3. 显式覆盖表用于锁定需要「临期预警样本」的少量 SKU/物料，其余按品类/类型兜底。
"""

from __future__ import annotations

SKU_SHELF_LIFE_BY_CATEGORY: dict[str, int] = {
    "礼盒": 30,
    "糕点": 45,
    "饮料": 45,
    "糖果": 120,
    "零食": 90,
    "冲调": 180,
}

# 少量样例锁定为 ≤30 天，保证「临期预警」不是空场景
SKU_SHELF_LIFE_OVERRIDES: dict[str, int] = {
    "SKU-1002": 28,  # 酥心糖礼盒 500g（礼盒短保）
    "SKU-1006": 18,  # 巧克力派 6枚（糕点短保）
    "SKU-1009": 32,  # 坚果礼盒 1kg（礼盒偏短保）
    "SKU-1003": 60,  # 凤梨酥 320g
    "SKU-1007": 45,  # 乳酸菌饮品 330ml
    "SKU-1008": 40,  # 冰糖雪梨 500ml
    "SKU-1012": 150,  # 喜糖散装 5kg
    "SKU-1004": 120,  # 果汁软糖 200g
    "SKU-1005": 90,  # 花生酥 250g
    "SKU-1010": 180,  # 芝麻糊 600g
    "SKU-1011": 120,  # 牛肉粒 100g
    "SKU-1013": 90,  # 停产 SKU
    "SKU-1014": 90,  # 长尾间歇
    "SKU-1001": 45,  # 沙琪玛 480g
}

MATERIAL_SHELF_LIFE_BY_TYPE: dict[str, int] = {
    "包材": 360,
    "包装": 360,
    "辅料": 180,
    "原料": 90,
}

MATERIAL_SHELF_LIFE_OVERRIDES: dict[str, int] = {
    "M-001": 60,  # 面粉
    "M-002": 120,  # 酥心糖基料
    "M-003": 21,  # 凤梨馅（鲜馅，≤30 天临期样本）
    "M-004": 21,  # 果汁基料
    "M-005": 90,  # 花生仁
    "M-006": 180,  # 可可粉
    "M-007": 14,  # 乳酸菌发酵液
    "M-008": 30,  # 雪梨浓缩汁
    "M-009": 120,  # 坚果混合料
    "M-010": 180,  # 黑芝麻
    "M-011": 360,  # 包装袋
    "M-012": 360,  # 包装盒
    "M-013": 270,  # 瓶坯
    "M-014": 60,  # 牛肉（冷冻）
    "M-015": 180,  # 奶粉
    "M-016": 120,  # 黄油
    "M-021": 365,  # 礼盒内托
}

DEFAULT_SKU_SHELF_LIFE = 90
DEFAULT_MATERIAL_SHELF_LIFE = 90


def sku_min_shelf_life(sku_id: str | None, category: str | None) -> int:
    """成品最短剩余保质期（天）：先命中显式样本，再按品类兜底。"""
    sid = str(sku_id or "").strip()
    if sid in SKU_SHELF_LIFE_OVERRIDES:
        return SKU_SHELF_LIFE_OVERRIDES[sid]
    cat = str(category or "").strip()
    return int(SKU_SHELF_LIFE_BY_CATEGORY.get(cat, DEFAULT_SKU_SHELF_LIFE))


def material_min_shelf_life(material_id: str | None, material_type: str | None) -> int:
    """原料最短剩余保质期（天）：先命中显式样本，再按物料类型兜底。"""
    mid = str(material_id or "").strip()
    if mid in MATERIAL_SHELF_LIFE_OVERRIDES:
        return MATERIAL_SHELF_LIFE_OVERRIDES[mid]
    mtype = str(material_type or "").strip()
    return int(MATERIAL_SHELF_LIFE_BY_TYPE.get(mtype, DEFAULT_MATERIAL_SHELF_LIFE))
