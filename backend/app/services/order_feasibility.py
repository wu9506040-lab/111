"""C1: 截图 / PDF / 文本急单 10 秒接单可行性秒答（3仓效期可用库存 SSOT + 多级 BOM 与替代料齐套 + APS 插单 + 销售回复话术）。"""

from __future__ import annotations

import sqlite3
from typing import Any

from backend.app.services import aps, multimodal_parser, planning_policy, sop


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
    """一站式穿透 3 仓效期可用库存、多级 BOM/替代料齐套与 APS 急单插单模拟，10 秒输出可行性账单与销售回复话术（成品单位统一为「箱」）。"""
    extract_mode = "plain_text"
    text = (raw_text or "").strip()
    if content_bytes and filename:
        ext = multimodal_parser.extract_text_from_file(filename, content_bytes, conn=conn, hint_text=text)
        text = ext["text"]
        extract_mode = ext["mode"]

    parsed = multimodal_parser.parse_urgent_order_payload(
        conn, raw_text=text, filename=filename, extract_mode=extract_mode
    )
    sku_id = (sku_id_override or parsed["sku_id"]).strip().upper()
    qty = float(qty_override) if (qty_override and qty_override > 0) else float(parsed["qty"])
    due_date = (due_date_override or parsed["due_date"]).strip()
    customer = parsed["customer"]

    sku_row = conn.execute("SELECT * FROM skus WHERE sku_id = ?", (sku_id,)).fetchone()
    if sku_row is None:
        raise ValueError(f"系统中不存在商品编码 {sku_id}")
    sku_name = str(sku_row["sku_name"])
    main_line = str(sku_row["main_line"] or "")

    policy = planning_policy.get_shared_policy(conn)["policy"]
    acc_ratio = float(policy.get("shelf_life_acceptance_ratio", 0.333))

    # 1. 全网 3 仓效期感知可用现货检查（剔除超商超允收期的临期库存，与库存健康工作台 100% 同源）
    sop.ensure_inventory_health_seeded(conn)
    wh_rows = conn.execute(
        """
        SELECT warehouse_code, on_hand, in_transit, safety_stock, avg_wk_demand,
               min_shelf_life_days, total_shelf_life_days
        FROM warehouse_sku_stock
        WHERE sku_id = ?
        """,
        (sku_id,),
    ).fetchall()

    total_on_hand = 0.0
    usable_on_hand = 0.0
    near_expiry_excluded = 0.0
    total_safety = 0.0
    total_in_transit = 0.0
    avg_wk_dem = 0.0
    for wr in wh_rows:
        oh = float(wr["on_hand"] or 0.0)
        it = float(wr["in_transit"] or 0.0)
        ss = float(wr["safety_stock"] or 0.0)
        rem = int(wr["min_shelf_life_days"] or 90)
        tot = max(30, int(wr["total_shelf_life_days"] or 180))
        total_on_hand += oh
        total_in_transit += it
        total_safety += ss
        avg_wk_dem += float(wr["avg_wk_demand"] or 0.0)
        if (rem / tot) < acc_ratio:
            near_expiry_excluded += oh
        else:
            usable_on_hand += oh

    free_fg = round(max(0.0, usable_on_hand - total_safety), 1)
    from_stock_qty = round(min(qty, free_fg), 1)
    need_produce_qty = round(max(0.0, qty - from_stock_qty), 1)
    dos_days = round(total_on_hand / max(avg_wk_dem / 7.0, 0.1), 1) if avg_wk_dem > 0 else 99.0

    # 2. 多级 BOM + 已审批替代料齐套检查（针对需新生产数量）
    bom_graph = sop._load_bom_graph(conn)
    inv_map = {
        str(r["material_id"]): dict(r)
        for r in conn.execute("SELECT * FROM material_inventory").fetchall()
    }
    alt_map = {
        str(r["material_id"]): dict(r)
        for r in conn.execute("SELECT * FROM material_alternates").fetchall()
    }
    shortage_items: list[dict[str, Any]] = []
    alternate_options: list[dict[str, Any]] = []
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
                alt = alt_map.get(mid)
                alt_cover = 0.0
                if alt:
                    alt_cover = round(float(alt.get("available_qty") or 0.0) * float(alt.get("conversion_ratio") or 1.0), 1)
                    alternate_options.append({
                        "material_id": mid,
                        "alt_material_id": str(alt["alt_material_id"]),
                        "alt_material_name": str(alt["alt_material_name"]),
                        "coverable_qty": alt_cover,
                        "unit": str(alt["unit"]),
                        "is_enabled": bool(int(alt.get("is_enabled") or 0)),
                    })
                    if bool(int(alt.get("is_enabled") or 0)) and alt_cover >= gap:
                        continue
                shortage_items.append({
                    "material_id": mid,
                    "material_name": st["material_name"],
                    "required": req,
                    "available": round(avail, 1),
                    "gap": gap,
                    "unit": st["unit"],
                    "eta_date": eta or "无在途",
                    "supplier": st["supplier"],
                    "has_alternate": alt is not None and alt_cover >= gap,
                })
                if eta and eta > latest_eta:
                    latest_eta = eta

    # 3. APS 急单沙箱插单模拟（不改现排程）
    sim = (
        aps.simulate_urgent_order(conn, sku_id=sku_id, qty=need_produce_qty, due_date=due_date)
        if need_produce_qty > 0
        else None
    )

    # 4. 综合判定与销售回复话术（全量使用「箱」）
    if need_produce_qty <= 0:
        verdict = "可直接接单（成品现货直发）"
        verdict_level = "green"
        reply_script = (
            f"【{customer} 急单回复】{sku_name}（{sku_id}）{qty:,.0f} 箱可以直接接单！"
            f"全网三仓剔除临期与安全库存后，可直发现货 {free_fg:,.0f} 箱，无需插单排产，可按 {due_date} 前正常发运。"
        )
    elif shortage_items:
        verdict = "缺料预警（需协商延交、催料或启用替代料）"
        verdict_level = "red"
        top_short = "、".join(f"{x['material_name']}缺 {x['gap']}{x['unit']}" for x in shortage_items[:2])
        alt_tip = (
            f"；其中已审批替代料可顶替部分缺口"
            if any(x.get("has_alternate") for x in shortage_items)
            else ""
        )
        eta_tip = f"建议交期顺延至在途到料后（预计 {latest_eta} 后 2 天）" if latest_eta else "当前无在途采购，需采购紧急锁料"
        reply_script = (
            f"【{customer} 急单回复】{sku_name}（{sku_id}）{qty:,.0f} 箱（现货可发 {from_stock_qty:,.0f} 箱，需新产 {need_produce_qty:,.0f} 箱）"
            f"目前受物料制约：{top_short}{alt_tip}。{eta_tip}，请销售与客户确认是否先发 {from_stock_qty:,.0f} 箱。"
        )
    else:
        best_opt = (sim.get("options") or [{}])[0] if sim else {}
        extra_cost = float(best_opt.get("cost_impact") or 0.0)
        affected_cnt = len(sim.get("affected_mos") or []) if sim else 0
        if extra_cost <= 2000 and affected_cnt == 0:
            verdict = "可直接接单（物料齐套且产线余量充足）"
            verdict_level = "green"
        else:
            verdict = "有条件接单（需走加班/拆批/分流方案）"
            verdict_level = "amber"
        reply_script = (
            f"【{customer} 急单回复】{sku_name}（{sku_id}）{qty:,.0f} 箱物料齐套，可安排 {due_date} 交付！"
            f"（现货直供 {from_stock_qty:,.0f} 箱 + 需新产 {need_produce_qty:,.0f} 箱，主产线 {main_line}，"
            f"推荐方案：{best_opt.get('name') or best_opt.get('option_name') or 'W1拆批插入'}，"
            f"预计新增成本 ¥{extra_cost:,.0f}，影响现有工单 {affected_cnt} 张，确认利润空间后可走模拟推演下发。）"
        )

    return {
        "parsed": {**parsed, "sku_id": sku_id, "sku_name": sku_name, "main_line": main_line, "qty": qty, "unit": "箱", "due_date": due_date},
        "verdict": verdict,
        "verdict_level": verdict_level,
        "inventory_check": {
            "total_on_hand": round(total_on_hand, 1),
            "in_transit": round(total_in_transit, 1),
            "near_expiry_excluded": round(near_expiry_excluded, 1),
            "usable_on_hand": round(usable_on_hand, 1),
            "safety_stock": round(total_safety, 1),
            "dos_days": dos_days,
            "free_finished_goods": free_fg,
            "from_stock_qty": from_stock_qty,
            "need_produce_qty": need_produce_qty,
        },
        "bom_check": {
            "is_kitted": len(shortage_items) == 0,
            "shortage_count": len(shortage_items),
            "shortages": shortage_items,
            "alternate_options": alternate_options,
        },
        "aps_simulation": sim,
        "reply_script": reply_script,
        "commit_payload": {
            "sku_id": sku_id,
            "qty": need_produce_qty if need_produce_qty > 0 else qty,
            "due_date": due_date,
            "selected_option": ((sim.get("options") or [{}])[0].get("name") if sim else "W1 拆批插入"),
        },
        "whitebox_evidence": [
            f"订单识别：{customer} · {sku_id} {sku_name} × {qty:,.0f} 箱 · 要求交期 {due_date}（主产线 {main_line}）",
            f"全网三仓库存核验：在库 {total_on_hand:,.0f} 箱（剔除临期 {near_expiry_excluded:,.0f} 箱、扣安全库存 {total_safety:,.0f} 箱）→ 现货可直发 {from_stock_qty:,.0f} 箱，需新产 {need_produce_qty:,.0f} 箱",
            f"物料与排程结论：{verdict}（缺料项 {len(shortage_items)} 种）",
        ],
    }
