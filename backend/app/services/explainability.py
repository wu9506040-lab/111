"""统一白盒归因服务：表层极简、里层全透明，随时解释预测、排产与建议的完整因果证据链。"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from backend.app.db.repositories import master_repo
from backend.app.services import aps, forecasting, sop


def _safe_json(raw: Any, default: Any) -> Any:
    if not raw:
        return default
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(str(raw))
    except Exception:
        return default


def explain_forecast(
    conn: sqlite3.Connection,
    *,
    sku_id: str | None = None,
    category: str | None = None,
    week_start: str | None = None,
    version: str | None = None,
    factory: str = "all",
) -> dict[str, Any]:
    """白盒拆解预测结果的来源：历史基线 + 业务事件 + 断货还原 + 备货区间 + 幕后清洗与适用规则。"""
    ver = version or master_repo.get_active_version(conn)
    rows = forecasting.get_three_layer_weekly_rows(conn, version=ver, factory=factory)

    target_rows = rows
    title = "全公司未来需求预测归因"
    scope_type = "company"
    if sku_id:
        target_rows = [r for r in rows if str(r["sku_id"]) == str(sku_id)]
        sku_name = str(target_rows[0]["sku_name"]) if target_rows else sku_id
        title = f"{sku_name} · 需求预测归因"
        scope_type = "sku"
    elif category and category != "all":
        target_rows = [r for r in rows if str(r["category"]) == str(category)]
        title = f"{category}品类 · 需求预测归因"
        scope_type = "category"

    if week_start:
        wk_filtered = [r for r in target_rows if str(r["week_start"]) == str(week_start)]
        if wk_filtered:
            target_rows = wk_filtered
            title += f"（{week_start} 当周）"

    base_total = round(sum(float(r.get("baseline_qty") or 0.0) for r in target_rows), 1)
    cur_total = round(sum(float(r.get("current_qty") or 0.0) for r in target_rows), 1)
    event_delta = round(cur_total - base_total, 1)
    p10_total = round(sum(float(r.get("ci_lower") or 0.0) for r in target_rows), 1)
    p90_total = round(sum(float(r.get("ci_upper") or 0.0) for r in target_rows), 1)
    weeks_cnt = len({str(r["week_start"]) for r in target_rows})

    # 1. 生效业务事件明细
    ev_params: list[Any] = []
    ev_where = ["ewi.status = '已确认'"]
    if sku_id:
        ev_where.append("ewi.sku_id = ?")
        ev_params.append(sku_id)
    elif category and category != "all":
        ev_where.append("ewi.sku_id IN (SELECT sku_id FROM skus WHERE category = ?)")
        ev_params.append(category)
    if week_start:
        ev_where.append("ewi.week_start = ?")
        ev_params.append(week_start)

    ev_rows = conn.execute(
        f"""
        SELECT de.event_type, de.reason, SUM(ewi.delta_qty) AS delta_sum, COUNT(*) AS wk_cnt
        FROM event_weekly_impacts ewi
        LEFT JOIN demand_events de ON de.event_id = ewi.event_id
        WHERE {' AND '.join(ev_where)}
        GROUP BY de.event_type, de.reason
        ORDER BY ABS(SUM(ewi.delta_qty)) DESC
        LIMIT 6
        """,
        tuple(ev_params),
    ).fetchall()
    event_items = [
        {
            "label": str(r["reason"] or r["event_type"] or "业务调整"),
            "type": str(r["event_type"] or "业务事件"),
            "delta_qty": round(float(r["delta_sum"] or 0.0), 1),
            "weeks": int(r["wk_cnt"] or 1),
        }
        for r in ev_rows
    ]

    # 2. 后台数据清洗与异常修复溯源
    clean_params: list[Any] = []
    clean_where = ["1=1"]
    if sku_id:
        clean_where.append("sku_id = ?")
        clean_params.append(sku_id)
    elif category and category != "all":
        clean_where.append("sku_id IN (SELECT sku_id FROM skus WHERE category = ?)")
        clean_params.append(category)

    dup_cnt = int(
        conn.execute(
            f"SELECT COUNT(*) AS c FROM sales_history WHERE is_duplicate = '是' AND {' AND '.join(clean_where)}",
            tuple(clean_params),
        ).fetchone()["c"]
    )
    so_cnt = int(
        conn.execute(
            f"SELECT COUNT(*) AS c FROM sales_history WHERE is_duplicate = '否' AND stockout_days >= 1 AND {' AND '.join(clean_where)}",
            tuple(clean_params),
        ).fetchone()["c"]
    )
    uncensored_cnt = int(
        conn.execute(
            f"SELECT COUNT(*) AS c FROM sales_history WHERE is_duplicate = '否' AND uncensored_qty IS NOT NULL AND uncensored_qty > actual_qty AND {' AND '.join(clean_where)}",
            tuple(clean_params),
        ).fetchone()["c"]
    )

    cleaning_evidence: list[str] = []
    if dup_cnt > 0:
        cleaning_evidence.append(f"后台已自动识别并剔除 {dup_cnt} 条重复回传销量记录，避免高估基线。")
    if uncensored_cnt > 0:
        cleaning_evidence.append(f"针对 {uncensored_cnt} 周历史断货期执行了真实需求还原，防止畅销品备货偏低。")
    elif so_cnt > 0:
        cleaning_evidence.append(f"检测到 {so_cnt} 周存在历史缺货天数的记录，已在波动区间中体现上行备货余量。")
    if not cleaning_evidence:
        cleaning_evidence.append("所选范围历史销量数据完整无重复异常，已通过后台自动化数据清洗校验。")

    # 3. 驱动因子与商品画像（优先读真实 factor_contributions + factor_pool）
    drivers: list[str] = []
    if sku_id:
        prof = conn.execute(
            "SELECT ai_summary, manual_notes, tags_json FROM sku_profiles WHERE sku_id = ?",
            (sku_id,),
        ).fetchone()
        if prof:
            if prof["ai_summary"]:
                drivers.append(str(prof["ai_summary"]))
            tags = _safe_json(prof["tags_json"], [])
            if tags:
                drivers.append(f"已识别商品特征：{'、'.join(str(t) for t in tags[:5])}")
            if prof["manual_notes"]:
                drivers.append(f"业务经验补充：{prof['manual_notes']}")

    fc_where = ["1=1"]
    fc_params: list[Any] = []
    if sku_id:
        fc_where.append("sku_id = ?")
        fc_params.append(sku_id)
    elif category and category != "all":
        fc_where.append("sku_id IN (SELECT sku_id FROM skus WHERE category = ?)")
        fc_params.append(category)
    if week_start:
        fc_where.append("week_start = ?")
        fc_params.append(week_start)
    contrib_rows = conn.execute(
        f"""
        SELECT factor_name, SUM(delta_qty) AS total_delta
        FROM factor_contributions
        WHERE {' AND '.join(fc_where)}
        GROUP BY factor_name
        ORDER BY ABS(SUM(delta_qty)) DESC
        LIMIT 5
        """,
        tuple(fc_params),
    ).fetchall()
    if contrib_rows:
        parts = [f"{r['factor_name']}（{float(r['total_delta'] or 0):+,.0f} 箱）" for r in contrib_rows]
        drivers.append(f"主要量化驱动因子贡献：{'、'.join(parts)}。")
    else:
        pool_rows = conn.execute(
            "SELECT factor_name FROM factor_pool WHERE verdict IN ('准入', '白名单') OR is_whitelisted = 1 ORDER BY factor_name LIMIT 6"
        ).fetchall()
        if pool_rows:
            names = "、".join(str(r["factor_name"]) for r in pool_rows)
            drivers.append(f"模型已自动纳入企业准入特征因子：{names}。")

    # 4. 适用业务规则
    rules_rows = conn.execute(
        "SELECT category, description, action FROM knowledge_rules WHERE status = '生效' ORDER BY priority DESC, hit_count DESC LIMIT 4"
    ).fetchall()
    applied_rules = [
        {
            "name": str(r["category"] or "业务规则"),
            "detail": str(r["description"] or r["action"] or ""),
        }
        for r in rules_rows
    ]

    hist_span = conn.execute(
        f"SELECT COUNT(DISTINCT week_start) AS wks, COUNT(DISTINCT substr(week_start, 1, 7)) AS mos FROM sales_history WHERE is_duplicate = '否' AND {' AND '.join(clean_where)}",
        tuple(clean_params),
    ).fetchone()
    hist_wks = int(hist_span["wks"] or 0) if hist_span else 0
    hist_mos = int(hist_span["mos"] or 0) if hist_span else 0
    if hist_wks >= 40:
        drivers.insert(0, f"历史数据覆盖 {hist_wks} 周（{hist_mos} 个自然月），已自动启用年度季节性与淡旺季周期建模。")
    elif hist_wks > 0:
        drivers.insert(0, f"当前可用历史数据为 {hist_wks} 周（{hist_mos} 个月），暂按短周期趋势外推；补齐至 12 个月可进一步提升同比季节准度。")

    breakdown = [
        {"step": "历史规律基线", "value": f"{base_total:,.0f} 箱", "note": f"基于清洗后历史销量与季节趋势推算（共 {weeks_cnt} 周）"},
        {
            "step": "已确认业务事件叠加",
            "value": f"{event_delta:+,.0f} 箱",
            "note": f"汇总 {len(event_items)} 项已生效业务调整（未确认事件不计入）" if event_items else "当前无额外事件叠加",
        },
        {"step": "最终生效预测", "value": f"{cur_total:,.0f} 箱", "note": "用于下游产能核对、物料齐套与排产的统一口径"},
        {
            "step": "风险备货参考区间",
            "value": f"{p10_total:,.0f} ~ {p90_total:,.0f} 箱",
            "note": "基于非对称历史残差与事件不确定度算出的保守~峰值备货区间",
        },
    ]

    summary = (
        f"{title}：当前生效预测 {cur_total:,.0f} 箱"
        f"（历史基线 {base_total:,.0f} 箱，已确认事件调整 {event_delta:+,.0f} 箱），"
        f"建议备货参考区间为 {p10_total:,.0f} ~ {p90_total:,.0f} 箱。"
    )

    return {
        "kind": "forecast",
        "scope_type": scope_type,
        "title": title,
        "summary": summary,
        "breakdown": breakdown,
        "events": event_items,
        "drivers": drivers,
        "cleaning_evidence": cleaning_evidence,
        "applied_rules": applied_rules,
        "deep_links": [
            {"label": "查看数据清洗与因子设置", "route": "/config"},
            {"label": "在需求工作台微调事件", "route": "/demand"},
        ],
    }


def explain_schedule(
    conn: sqlite3.Connection,
    *,
    mo_id: str | None = None,
    line_code: str | None = None,
    factory: str = "all",
) -> dict[str, Any]:
    """白盒解释某张工单或某条产线为何这样排产：交期、负荷、换线、物料齐套与约束规则一目了然。"""
    aps_ov = aps.get_aps_overview(conn, factory=factory)
    active = aps_ov["active_plan"]
    items = active.get("items") or []
    line_summaries = active.get("line_summary") or []

    breakdown: list[dict[str, str]] = []
    drivers: list[str] = []
    cleaning_evidence: list[str] = []

    if mo_id:
        wo = next((x for x in items if str(x.get("mo_id")) == str(mo_id)), None)
        if not wo:
            raise ValueError("未在当前生效排程中找到对应工单")
        title = f"{wo['sku_name']} · 排产因果说明"
        status = str(wo.get("status") or "")
        line_name = str(wo.get("line_name") or wo.get("line_code") or "")
        breakdown = [
            {"step": "当前排程状态", "value": status, "note": f"安排在 {line_name}，计划数量 {float(wo.get('plan_qty') or 0):,.0f} 箱（约 {float(wo.get('plan_hours') or 0):.1f}h）"},
            {"step": "交期与起止时间", "value": f"交期 {wo.get('due_date') or '—'}", "note": f"计划起止：{wo.get('start_date') or '待排'} ~ {wo.get('end_date') or '待排'}（{'按期交付' if wo.get('on_time') else '存在延期或待排风险'}）"},
            {"step": "换线与清洗耗时", "value": f"{float(wo.get('setup_hours') or 0):.2f} 小时", "note": str(wo.get("setup_type") or "同品类连续排产，无需额外大换线")},
            {"step": "物料齐套核验", "value": str(wo.get("kitting_status") or "待校验"), "note": str(wo.get("missing_material") or ("所需主辅料库存满足开工条件" if wo.get("kitting_status") == "齐套" else "物料齐套状态待进一步校验"))},
        ]
        if wo.get("is_frozen"):
            drivers.append("该工单处于车间冻结窗口内，系统已强制锁定原位，不被后续重排挤压。")
        if wo.get("rerouted_from"):
            drivers.append(f"原主产线负荷已满，系统自动将其跨线分流至 {line_name} 消化。")
        if wo.get("atp_unlocked"):
            drivers.append(f"依据在途采购预计到料日（{wo.get('material_eta_date') or '近期'}），已自动顺延至到料后开工。")
        if status == "缺料待排":
            drivers.append("触发硬护栏「缺料不排产」：在关键物料齐套前禁止虚排进车间，避免现场停工待料。")
        elif status == "排不下":
            drivers.append("产线在当前班制与加班上限内已满载，需要通过增开夜班、外协或顺延交期来化解。")
        if not drivers:
            drivers.append("按交期优先级与换线合并原则综合排入，当前无约束冲突。")
        summary = f"「{wo['sku_name']}」当前状态为「{status}」，分配至 {line_name}，交期 {wo.get('due_date') or '—'}。"
    elif line_code:
        ls = next((x for x in line_summaries if str(x.get("line_code")) == str(line_code)), None)
        if not ls:
            raise ValueError("未找到指定产线排程数据")
        line_wos = [x for x in items if str(x.get("line_code")) == str(line_code)]
        short_n = sum(1 for x in line_wos if x.get("status") == "缺料待排")
        ov_n = sum(1 for x in line_wos if x.get("status") == "排不下")
        title = f"{ls['line_name']} · 产能负荷归因"
        breakdown = [
            {"step": "当前负荷率", "value": f"{ls['load_pct']}%", "note": f"已排 {ls['scheduled_hours']}h / 可用 {ls['available_hours']}h"},
            {"step": "工单分布", "value": f"共 {len(line_wos)} 单", "note": f"正常排入 {len(line_wos) - short_n - ov_n} 单，缺料待排 {short_n} 单，排不下 {ov_n} 单"},
            {"step": "所属品类", "value": str(ls.get("category") or "通用"), "note": "基于产线日历可用工时与实测节拍实时测算"},
        ]
        if float(ls["load_pct"]) >= 95:
            drivers.append(f"{ls['line_name']}已进入高负荷瓶颈区间，建议在主线多方案卡片中对比「增开夜班 / 跨线分流 / 外协减负」。")
        else:
            drivers.append(f"{ls['line_name']}当前尚有富余产能，可承接同工艺跨线分流或提前备货。")
        summary = f"{ls['line_name']} 当前负荷率 {ls['load_pct']}%（已排 {ls['scheduled_hours']}h / 可用 {ls['available_hours']}h）。"
    else:
        title = "全厂排产与交付归因"
        bn = max(line_summaries, key=lambda x: float(x["load_pct"])) if line_summaries else None
        breakdown = [
            {"step": "整体准时交付率", "value": f"{active['otd_pct']}%", "note": f"共排入 {active['scheduled_hours']}h / 总可用 {active['available_hours']}h"},
            {"step": "换线总耗时", "value": f"{active['setup_hours']} 小时", "note": "系统已自动合并同系列批次以减少换型清洗损失"},
            {"step": "阻塞工单", "value": f"缺料 {active['shortage_jobs']} 单 · 溢出 {active['overflow_jobs']} 单", "note": "缺料单受硬护栏保护不虚排，溢出单需通过扩能/外协化解"},
        ]
        if bn:
            drivers.append(f"当前最紧产线为「{bn['line_name']}」（负荷 {bn['load_pct']}%），是全厂交付能力的主要瓶颈。")
        summary = f"全厂当前排程准时率 {active['otd_pct']}%，平均负荷 {active['load_pct']}%，缺料待排 {active['shortage_jobs']} 单、溢出 {active['overflow_jobs']} 单。"

    # 生效约束与规则
    c_rows = conn.execute(
        "SELECT item_name, value_num, unit, description FROM aps_constraints WHERE is_enabled = 1 ORDER BY item_name LIMIT 6"
    ).fetchall()
    applied_rules = [
        {
            "name": f"{r['item_name']}（{r['value_num']}{r['unit']}）" if r["value_num"] is not None else str(r["item_name"]),
            "detail": str(r["description"] or ""),
        }
        for r in c_rows
    ]
    mat_ov = sop.get_materials_and_kitting(conn, factory=factory)
    shortage_mats = [m for m in mat_ov.get("materials", []) if m.get("status") == "缺料"]
    if shortage_mats:
        names = "、".join(str(m.get("material_name") or m.get("material_code")) for m in shortage_mats[:4])
        cleaning_evidence.append(f"实时物料齐套扫描发现 {len(shortage_mats)} 种紧缺物料：{names}。")
    else:
        cleaning_evidence.append("实时物料齐套扫描通过：当前排产窗口内主要原料库存充足。")

    return {
        "kind": "schedule",
        "title": title,
        "summary": summary,
        "breakdown": breakdown,
        "events": [],
        "drivers": drivers,
        "cleaning_evidence": cleaning_evidence,
        "applied_rules": applied_rules,
        "deep_links": [
            {"label": "前往产能与排产工作台细调", "route": "/aps"},
            {"label": "调整排产约束与加班规则", "route": "/config"},
        ],
    }
