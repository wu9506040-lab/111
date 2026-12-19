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


# ===== P1-3: 渠道效期准入门槛（余期占比）与临期止损核算 =====
CHANNEL_SHELF_LIFE_THRESHOLDS: dict[str, tuple[float, str]] = {
    "KA商超": (0.67, "商超要求≥2/3剩余保质期"),
    "商超": (0.67, "商超要求≥2/3剩余保质期"),
    "大润发": (0.67, "商超要求≥2/3剩余保质期"),
    "山姆": (0.67, "商超要求≥2/3剩余保质期"),
    "电商": (0.50, "电商要求≥1/2剩余保质期"),
    "抖音": (0.50, "电商要求≥1/2剩余保质期"),
    "天猫": (0.50, "电商要求≥1/2剩余保质期"),
    "直播": (0.50, "电商要求≥1/2剩余保质期"),
    "经销": (0.50, "经销渠道要求≥1/2剩余保质期"),
    "批发": (0.33, "特通/批发要求≥1/3剩余保质期"),
    "特通": (0.33, "特通/批发要求≥1/3剩余保质期"),
    "临期折扣": (0.15, "临期折扣渠道底线15%余期"),
}

SKU_TOTAL_SHELF_LIFE_DAYS: dict[str, int] = {
    "礼盒": 90,
    "糕点": 90,
    "饮料": 120,
    "糖果": 270,
    "零食": 180,
    "冲调": 360,
}


def resolve_channel_threshold(main_channel: str | None) -> tuple[float, str]:
    ch = str(main_channel or "").strip()
    for k, v in CHANNEL_SHELF_LIFE_THRESHOLDS.items():
        if k in ch:
            return v
    return (0.50, "默认渠道要求≥1/2剩余保质期")


def evaluate_channel_shelf_life(
    *,
    sku_id: str,
    sku_name: str,
    category: str,
    main_channel: str,
    remaining_days: int,
    on_hand_qty: float,
    unit_price: float,
    unit_cost: float | None = None,
    gross_margin: float | None = None,
) -> dict[str, object]:
    from backend.app.services.finance_math import resolve_sku_economics

    total_days = max(int(SKU_TOTAL_SHELF_LIFE_DAYS.get(category, 180)), int(remaining_days), 1)
    rem_ratio = round(min(1.0, max(0.0, float(remaining_days) / float(total_days))), 3)
    min_ratio, gate_desc = resolve_channel_threshold(main_channel)
    econ = resolve_sku_economics(unit_price, unit_cost, gross_margin)
    real_price = float(econ["unit_price"])
    real_cost = float(econ["unit_cost"])
    price_missing = bool(econ["is_unpriced"])

    # 若最短批次剩余效期跌破主渠道红线，按批次结构拆分老批次拦截量（未建独立批次台账时为模型估算）
    if rem_ratio < min_ratio and on_hand_qty > 0:
        shortfall = min_ratio - rem_ratio
        risk_share = min(0.65, max(0.22, 0.25 + shortfall * 1.1))
        at_risk_qty = round(on_hand_qty * risk_share, 0)
        effective_qty = max(0.0, round(on_hand_qty - at_risk_qty, 0))
        if rem_ratio >= 0.33:
            clearance_ch = "转特通/团购渠道（82折消化）"
            discount = 0.82
        else:
            clearance_ch = "转临期折扣/社区团购（65折清库）"
            discount = 0.65
        clearance_recovery = 0.0 if price_missing else round(at_risk_qty * real_price * discount, 0)
        scrap_loss = 0.0 if price_missing else round(at_risk_qty * real_cost, 0)
        handling_fee = 0.0 if price_missing else round(at_risk_qty * real_cost * 0.12, 0)
        # 较直接报废挽回的现金（非净利润！）与相对成本的真实清仓盈亏（可为负）
        net_saved = 0.0 if price_missing else round(max(0.0, clearance_recovery - handling_fee), 0)
        net_vs_cost = 0.0 if price_missing else round(clearance_recovery - scrap_loss - handling_fee, 0)
        status = "临期拦截"
    elif rem_ratio < min_ratio + 0.12 and on_hand_qty > 0:
        at_risk_qty = round(on_hand_qty * 0.15, 0)
        effective_qty = max(0.0, round(on_hand_qty - at_risk_qty, 0))
        clearance_ch = "优先先发老批次（FEFO）"
        clearance_recovery = 0.0 if price_missing else round(at_risk_qty * real_price * 0.90, 0)
        scrap_loss = 0.0 if price_missing else round(at_risk_qty * real_cost, 0)
        handling_fee = 0.0 if price_missing else round(at_risk_qty * real_price * 0.05, 0)
        net_saved = 0.0 if price_missing else round(max(0.0, clearance_recovery - handling_fee), 0)
        net_vs_cost = 0.0 if price_missing else round(clearance_recovery - scrap_loss - handling_fee, 0)
        status = "临近红线"
    else:
        at_risk_qty = 0.0
        effective_qty = round(on_hand_qty, 0)
        clearance_ch = "正常主渠道发运"
        clearance_recovery = 0.0
        scrap_loss = 0.0
        net_saved = 0.0
        net_vs_cost = 0.0
        status = "效期健康"

    return {
        "sku_id": sku_id,
        "sku_name": sku_name,
        "category": category,
        "main_channel": main_channel or "通用渠道",
        "total_shelf_life_days": total_days,
        "remaining_days": int(remaining_days),
        "remaining_ratio_pct": round(rem_ratio * 100.0, 1),
        "channel_min_ratio_pct": round(min_ratio * 100.0, 1),
        "gate_desc": gate_desc,
        "on_hand_qty": round(on_hand_qty, 0),
        "effective_available_qty": effective_qty,
        "at_risk_expiry_qty": at_risk_qty,
        "status": status,
        "clearance_channel": clearance_ch,
        "clearance_recovery_yuan": clearance_recovery,
        "scrap_loss_yuan": scrap_loss,
        "net_saved_yuan": net_saved,
        "clearance_net_vs_cost_yuan": net_vs_cost,
        "price_missing": price_missing,
    }


def build_expiry_clearance_board(conn: object, *, factory: str = "all") -> dict[str, object]:
    """汇总全厂或指定工厂的渠道效期红线有效库存与临期止损账单。"""
    params: list[object] = []
    where = "WHERE s.status != '停产'"
    if factory and factory != "all":
        where += " AND s.factory_code = ?"
        params.append(factory)
    rows = conn.execute(
        f"""
        SELECT s.sku_id, s.sku_name, s.category, s.main_channel, s.unit_price, s.unit_cost, s.gross_margin,
               COALESCE(SUM(fi.on_hand), 0) AS on_hand_qty,
               MIN(COALESCE(fi.min_shelf_life_days, 0)) AS min_sl
        FROM skus s
        LEFT JOIN finished_goods_inventory fi ON fi.sku_id = s.sku_id
        {where}
        GROUP BY s.sku_id
        ORDER BY s.sku_id
        """,
        params,
    ).fetchall()
    items = []
    for r in rows:
        sid = str(r["sku_id"])
        cat = str(r["category"] or "")
        rem = int(r["min_sl"] or 0)
        if rem <= 0:
            rem = sku_min_shelf_life(sid, cat)
        rec = evaluate_channel_shelf_life(
            sku_id=sid,
            sku_name=str(r["sku_name"] or sid),
            category=cat,
            main_channel=str(r["main_channel"] or "商超"),
            remaining_days=rem,
            on_hand_qty=float(r["on_hand_qty"] or 0.0),
            unit_price=float(r["unit_price"] or 0.0),
            unit_cost=float(r["unit_cost"] or 0.0),
            gross_margin=float(r["gross_margin"]) if r["gross_margin"] is not None else None,
        )
        items.append(rec)
    items.sort(key=lambda x: (-float(x["at_risk_expiry_qty"]), float(x["remaining_ratio_pct"])))
    total_on_hand = sum(float(x["on_hand_qty"]) for x in items)
    total_effective = sum(float(x["effective_available_qty"]) for x in items)
    total_at_risk = sum(float(x["at_risk_expiry_qty"]) for x in items)
    total_scrap_loss = sum(float(x["scrap_loss_yuan"]) for x in items)
    total_recovery = sum(float(x["clearance_recovery_yuan"]) for x in items)
    total_net_vs_cost = sum(float(x["clearance_net_vs_cost_yuan"]) for x in items)
    unpriced_cnt = sum(1 for x in items if x["price_missing"] and float(x["at_risk_expiry_qty"]) > 0)
    at_risk_all = [x for x in items if float(x["at_risk_expiry_qty"]) > 0]
    blocked_skus = [x for x in items if x["status"] == "临期拦截"]
    return {
        "summary": {
            "total_on_hand_qty": round(total_on_hand, 0),
            "effective_available_qty": round(total_effective, 0),
            "at_risk_expiry_qty": round(total_at_risk, 0),
            "effective_ratio_pct": round((total_effective / total_on_hand * 100.0) if total_on_hand > 0 else 100.0, 1),
            "blocked_sku_count": len(blocked_skus),
            "at_risk_sku_count": len(at_risk_all),
            "potential_scrap_loss_wan": round(total_scrap_loss / 10000.0, 2),
            "clearance_recovery_wan": round(total_recovery / 10000.0, 2),
            "clearance_net_vs_cost_wan": round(total_net_vs_cost / 10000.0, 2),
            "unpriced_at_risk_count": unpriced_cnt,
            "formula_note": "较报废少亏 = 清仓回笼现金 − 清货费用（现金止损口径，非净利润；相对成本盈亏单独列示）",
        },
        # 全量返回所有存在效期拦截/风险的 SKU，确保页面明细与 CSV 导出加总 100% 等于顶部汇总
        "items": at_risk_all if at_risk_all else items,
        "at_risk_items": at_risk_all,
    }
