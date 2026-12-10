"""C1: 截图 / PDF / 文本急单 10 秒接单可行性秒答（库存 + 多级 BOM 齐套 + APS 插单 + 销售回复话术）。"""

from __future__ import annotations

import sqlite3
from typing import Any

from backend.app.services import aps, multimodal_parser, sop


def evaluate_order_feasibility(
    conn: sqlite3.Connection,
    *,
    raw_text: str = "",
    filename: str = "",
    content_bytes: bytes | None = None,
    sku_id_override: str | None = None,
    qty_override: float | None = None,
    due_date_override: str | None = None,
) -> dict[str, Any]:
    """一站式穿透成品库存、多级 BOM 物料齐套与 APS 急单插单模拟，10 秒输出可行性账单与回复销售话术。"""
    extract_mode = "plain_text"
    text = (raw_text or "").strip()
    if content_bytes and filename:
        ext = multimodal_parser.extract_text_from_file(filename, content_bytes, conn=conn, hint_text=text)
        text = ext["text"]
        extract_mode = ext["mode"]

    parsed = multimodal_parser.parse_urgent_order_payload(
        conn, raw_text=text, filename=filename, extract_mode=extract_mode
    )
    sku_id = (sku_id_override or parsed["sku_id"]).strip()
    qty = float(qty_override) if (qty_override and qty_override > 0) else float(parsed["qty"])
    due_date = (due_date_override or parsed["due_date"]).strip()
    customer = parsed["customer"]

    sku_row = conn.execute("SELECT * FROM skus WHERE sku_id = ?", (sku_id,)).fetchone()
    sku_name = str(sku_row["sku_name"]) if sku_row else parsed["sku_name"] or sku_id

    # 1. 成品现货可用量检查（现有库存 - 安全库存）
    fg = conn.execute("SELECT on_hand, safety_stock FROM finished_goods_inventory WHERE sku_id = ?", (sku_id,)).fetchone()
    free_fg = max(0.0, float(fg["on_hand"] or 0.0) - float(fg["safety_stock"] or 0.0)) if fg else 0.0
    from_stock_qty = round(min(qty, free_fg), 1)
    need_produce_qty = round(max(0.0, qty - from_stock_qty), 1)

    # 2. 多级 BOM 齐套检查（针对需新生产数量）
    bom_graph = sop._load_bom_graph(conn)
    inv_map = {
        str(r["material_id"]): dict(r)
        for r in conn.execute("SELECT * FROM material_inventory").fetchall()
    }
    shortage_items: list[dict[str, Any]] = []
    latest_eta = ""
    if need_produce_qty > 0:
        for leaf in sop._explode_bom_recursive(bom_graph, sku_id, need_produce_qty):
            mid = leaf["material_id"]
            req = round(float(leaf["req_qty"]), 2)
            st = inv_map.get(mid)
            if not st:
                continue
            avail = float(st["on_hand"] or 0.0)
            eta = str(st["eta_date"] or "")
            if eta and eta <= due_date:
                avail += float(st["in_transit"] or 0.0)
            if avail + 1e-6 < req:
                gap = round(req - avail, 1)
                shortage_items.append({
                    "material_id": mid,
                    "material_name": st["material_name"],
                    "required": req,
                    "available": round(avail, 1),
                    "gap": gap,
                    "unit": st["unit"],
                    "eta_date": eta or "无在途",
                    "supplier": st["supplier"],
                })
                if eta and eta > latest_eta:
                    latest_eta = eta

    # 3. APS 急单沙箱插单模拟（不改现排程）
    sim = (
        aps.simulate_urgent_order(conn, sku_id=sku_id, qty=need_produce_qty, due_date=due_date)
        if need_produce_qty > 0
        else None
    )

    # 4. 综合判定与销售回复话术
    if need_produce_qty <= 0:
        verdict = "可直接接单（成品现货直发）"
        verdict_level = "green"
        reply_script = (
            f"【{customer} 急单回复】{sku_name}({sku_id}) {qty:,.0f} 件可以接单！"
            f"仓库扣除安全库存后有现货 {free_fg:,.0f} 件，无需插单排产，可按 {due_date} 前正常发运。"
        )
    elif shortage_items:
        verdict = f"缺料预警（需协商延交或紧急催料）"
        verdict_level = "red"
        top_short = "、".join(f"{x['material_name']}缺{x['gap']}{x['unit']}" for x in shortage_items[:2])
        eta_tip = f"建议交期顺延至在途到料后（预计 {latest_eta} 后 2 天）" if latest_eta else "当前无在途采购，需采购紧急锁料"
        reply_script = (
            f"【{customer} 急单回复】{sku_name}({sku_id}) {qty:,.0f} 件（现货可发 {from_stock_qty:,.0f} 件，需新产 {need_produce_qty:,.0f} 件）"
            f"目前受物料制约：{top_short}。{eta_tip}，请销售部与客户确认是否接受分批先发 {from_stock_qty:,.0f} 件。"
        )
    else:
        best_opt = (sim.get("options") or [{}])[0] if sim else {}
        extra_cost = float(best_opt.get("cost_impact") or 0.0)
        affected_cnt = len(sim.get("affected_mos") or []) if sim else 0
        if extra_cost <= 2000 and affected_cnt == 0:
            verdict = "可直接接单（物料齐套且产线余量充足）"
            verdict_level = "green"
        else:
            verdict = "有条件接单（需走加班/拆批/外协方案）"
            verdict_level = "amber"
        reply_script = (
            f"【{customer} 急单回复】{sku_name}({sku_id}) {qty:,.0f} 件物料齐套，可安排 {due_date} 交付！"
            f"（现货 {from_stock_qty:,.0f} 件 + 新产 {need_produce_qty:,.0f} 件，推荐方案：{best_opt.get('option_name', 'W1拆批插入')}，"
            f"预计新增成本 ¥{extra_cost:,.0f}，影响原有工单 {affected_cnt} 张，请确认利润空间后立刻下发排产。）"
        )

    return {
        "parsed": {**parsed, "sku_id": sku_id, "sku_name": sku_name, "qty": qty, "due_date": due_date},
        "verdict": verdict,
        "verdict_level": verdict_level,
        "inventory_check": {
            "free_finished_goods": round(free_fg, 1),
            "from_stock_qty": from_stock_qty,
            "need_produce_qty": need_produce_qty,
        },
        "bom_check": {
            "is_kitted": len(shortage_items) == 0,
            "shortage_count": len(shortage_items),
            "shortages": shortage_items,
        },
        "aps_simulation": sim,
        "reply_script": reply_script,
        "commit_payload": {
            "sku_id": sku_id,
            "qty": need_produce_qty if need_produce_qty > 0 else qty,
            "due_date": due_date,
            "selected_option": ((sim.get("options") or [{}])[0].get("option_name") if sim else "W1 拆批插入"),
        },
        "whitebox_evidence": [
            f"订单解析（{extract_mode}）：{customer} · {sku_id} {sku_name} × {qty:,.0f} 件 · 交期 {due_date}",
            f"库存与齐套：现货直供 {from_stock_qty:,.0f} 件 / 需新产 {need_produce_qty:,.0f} 件 / 缺料项 {len(shortage_items)} 种",
            f"综合判定：{verdict}",
        ],
    }
