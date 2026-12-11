"""C2: AI 每周 S&OP 产销协同会前简报自动生成 + 零依赖标准 .docx Word 文档导出。"""

from __future__ import annotations

import io
import sqlite3
import zipfile
from html import escape as xml_escape
from typing import Any

from backend.app.config import BRAND_NAME
from backend.app.db.cache import cached_read
from backend.app.db.connection import now_iso
from backend.app.services import aps, cockpit, forecasting, sop


def generate_sop_briefing(
    conn: sqlite3.Connection,
    *,
    factory: str = "all",
    focus_month: str | None = None,
) -> dict[str, Any]:
    """汇总全链路真实数据生成每周 S&OP 产销协同会前决策简报（零幻觉、结构化 6 大板块 + 拍板议题）。"""
    return cached_read(
        conn,
        "sop_briefing",
        (factory or "all", focus_month or "auto"),
        lambda: _compute_sop_briefing(conn, factory=factory, focus_month=focus_month),
    )


def _compute_sop_briefing(
    conn: sqlite3.Connection,
    *,
    factory: str = "all",
    focus_month: str | None = None,
) -> dict[str, Any]:
    ck = cockpit.get_cockpit_overview(conn, factory=factory)
    sop_ov = sop.get_sop_overview(conn, factory=factory, focus_month=focus_month)
    focus_month = str(sop_ov.get("focus_month") or focus_month or "")
    mat_ov = sop.get_materials_and_kitting(conn, factory=factory)
    proc_ov = sop.generate_procurement_requisitions(conn, factory=factory)
    aps_ov = aps.get_aps_overview(conn, factory=factory)
    fva = forecasting.compute_fva_attribution(conn, factory=factory)

    ent = conn.execute("SELECT enterprise_name, as_of_date, active_version FROM enterprise_config WHERE id = 1").fetchone()
    ent_name = str(ent["enterprise_name"]) if ent else BRAND_NAME
    as_of = str(ent["as_of_date"]) if ent else now_iso()[:10]
    ver = str(ent["active_version"]) if ent else "v1.0"

    urgent_procs = [r for r in (proc_ov.get("requisitions") or []) if r.get("urgency") in ("紧急催料", "本周必下")]
    fefo_risks = [f for f in (mat_ov.get("finished_goods") or []) if f.get("fefo_status") == "临期风险"]
    low_fg = [f for f in (mat_ov.get("finished_goods") or []) if f.get("status") == "不足1周"]
    active_plan = aps_ov["active_plan"]

    # 自动提炼 3~4 条需要本次产销会拍板的明确议题
    decision_topics: list[dict[str, Any]] = []
    best_scene = min(
        sop_ov.get("scenarios") or [],
        key=lambda s: abs(float(s.get("gap_qty") or 0.0)),
        default=None,
    )
    if best_scene:
        sc_cost = float(best_scene.get("extra_cost_wan") or 0.0)
        sc_otd = float(best_scene.get("est_otd_pct") or 0.0)
        decision_topics.append({
            "topic_no": 1,
            "title": f"{focus_month} 产销平衡方案拍板（推荐：{best_scene['scenario_name']}）",
            "owner": "S&OP 经理 / 厂长",
            "fact": f"焦点月需求 {sop_ov['kpis']['focus_demand']:,.0f} 件 vs 有效产能 {sop_ov['kpis']['focus_capacity']:,.0f} 件，缺口 {sop_ov['kpis']['focus_gap']:,.0f} 件。",
            "recommendation": f"采用 {best_scene['scenario_name']}（预计额外成本 {sc_cost:.2f} 万元，OTD 升至 {sc_otd:.1f}%）。",
        })
    if urgent_procs:
        top_p = urgent_procs[0]
        decision_topics.append({
            "topic_no": len(decision_topics) + 1,
            "title": f"紧急采购锁料审批（共 {len(urgent_procs)} 项急料）",
            "owner": "采购主管 / 物控",
            "fact": f"首项急料 {top_p['material_name']} 缺口 {top_p['net_shortage']}{top_p['unit']}，建议按 MOQ 下单 {top_p['order_qty']}{top_p['unit']}（供应商：{top_p['supplier']}）。",
            "recommendation": top_p["advice"],
        })
    if low_fg or fefo_risks:
        decision_topics.append({
            "topic_no": len(decision_topics) + 1,
            "title": f"库存两极分化治理（低库存断货 {len(low_fg)} 款 / 临期 {len(fefo_risks)} 款）",
            "owner": "需求计划员 / 销售部",
            "fact": f"低于 1 周库存覆盖品 {len(low_fg)} 款需优先排产；保质期占用 ≥60% 临期风险品 {len(fefo_risks)} 款需促销去化。",
            "recommendation": "对低库存爆品开启 APS 低库存提权，对临期品在电商/商超安排清仓活动。",
        })
    if active_plan.get("overflow_jobs", 0) > 0 or active_plan.get("shortage_jobs", 0) > 0:
        decision_topics.append({
            "topic_no": len(decision_topics) + 1,
            "title": f"APS 排程异常疏通（溢出 {active_plan['overflow_jobs']} 单 / 缺料 {active_plan['shortage_jobs']} 单）",
            "owner": "PMC 排程主管",
            "fact": f"当前生效方案 {active_plan['plan_id']} 准时率 {active_plan['otd_pct']}%，换线 {active_plan['setup_hours']}h。",
            "recommendation": "建议开启跨线自动分流 + ATP 在途到料解锁，力保重点大客户交期。",
        })

    acc_pct = ck["kpis"].get("backtest_accuracy_pct", 0.0)
    ach_pct = ck["kpis"].get("plan_achieve_pct", 0.0)
    otd_pct = ck["kpis"].get("aps_otd_pct", active_plan.get("otd_pct", 0.0))
    fva_sum = fva.get("summary") or {}
    naive_w = fva_sum.get("naive_wape", 0.0)
    adj_w = fva_sum.get("with_events_wape", fva_sum.get("adjusted_wape", 0.0))
    fva_gain = fva_sum.get("total_fva_vs_naive", fva_sum.get("total_fva_gain", 0.0))

    sections = [
        {
            "title": "一、经营与预测准度复盘",
            "bullets": [
                f"当前预测版本 {ver}：历史回测准度 {acc_pct}%，计划达成率 {ach_pct}%，排程准时率 {otd_pct}%。",
                f"FVA 预测价值追踪：朴素基线 WAPE {naive_w}% → 当前调整版 {adj_w}%（净降误差 {fva_gain:+.1f}%）。",
            ],
        },
        {
            "title": f"二、{focus_month} 产销平衡与 S0–S3 场景对比",
            "bullets": [
                f"焦点月总需求 {sop_ov['kpis']['focus_demand']:,.0f} 件，有效产能 {sop_ov['kpis']['focus_capacity']:,.0f} 件，产销缺口 {sop_ov['kpis']['focus_gap']:,.0f} 件。",
                *[
                    f"{sc['scenario_name']}：缺口 {sc['gap_qty']:,.0f} 件 / 增量成本 {float(sc.get('extra_cost_wan') or 0.0):.2f} 万元 / 预计 OTD {float(sc.get('est_otd_pct') or 0.0):.1f}%"
                    for sc in (sop_ov.get("scenarios") or [])
                ],
            ],
        },
        {
            "title": "三、多级 BOM 紧急采购与效期预警",
            "bullets": [
                f"本周紧急催料/必下采购共 {len(urgent_procs)} 项，成品临期风险 {len(fefo_risks)} 款，库存不足 1 周 {len(low_fg)} 款。",
                *[
                    f"【{p['urgency']}】{p['material_name']}：建议买 {p['order_qty']}{p['unit']}（最晚下单 {p['latest_order_date']} · {p['supplier']}）"
                    for p in urgent_procs[:5]
                ],
            ],
        },
        {
            "title": "四、14 天有限产能排程现状",
            "bullets": [
                f"生效方案：{active_plan['plan_id']}，准时率 {active_plan['otd_pct']}%，平均负荷 {active_plan['load_pct']}%，换线 {active_plan['setup_hours']}h，加班成本 ¥{active_plan['overtime_cost']:,.0f}。",
                f"排程冲突：溢出 {active_plan['overflow_jobs']} 单，缺料待排 {active_plan['shortage_jobs']} 单。",
            ],
        },
    ]

    return {
        "title": f"{ent_name} · 每周产销协同（S&OP）会前决策简报",
        "generated_at": now_iso(),
        "as_of_date": as_of,
        "factory": factory,
        "focus_month": focus_month,
        "version": ver,
        "executive_summary": (
            f"截至基准日 {as_of}，全厂预测准度 {acc_pct}%、排程准时率 {active_plan['otd_pct']}%。"
            f"{focus_month} 产销缺口 {sop_ov['kpis']['focus_gap']:,.0f} 件，需重点拍板 {len(decision_topics)} 项议题"
            f"（含 {len(urgent_procs)} 项紧急采购锁料）。"
        ),
        "sections": sections,
        "decision_topics": decision_topics,
        "download_docx_url": f"/api/v1/sop/briefing/export?factory={factory}&focus_month={focus_month}",
    }


def build_briefing_docx_bytes(briefing: dict[str, Any]) -> bytes:
    """零第三方依赖生成标准 OOXML (.docx) Word 文档，Microsoft Word / WPS 直接打开排版整洁。"""
    paragraphs: list[tuple[str, bool, int]] = [
        (briefing["title"], True, 32),
        (f"生成时间：{briefing['generated_at']}  |  基准日：{briefing['as_of_date']}  |  焦点月：{briefing['focus_month']}  |  版本：{briefing['version']}", False, 18),
        ("【高管一分钟摘要】", True, 24),
        (briefing["executive_summary"], False, 21),
    ]
    for sec in briefing.get("sections") or []:
        paragraphs.append((sec["title"], True, 24))
        for b in sec.get("bullets") or []:
            paragraphs.append((f"• {b}", False, 20))
    paragraphs.append(("五、本次产销会待拍板议题清单", True, 24))
    for t in briefing.get("decision_topics") or []:
        paragraphs.append((f"{t['topic_no']}. {t['title']}（责任人：{t['owner']}）", True, 21))
        paragraphs.append((f"   事实：{t['fact']}", False, 20))
        paragraphs.append((f"   建议：{t['recommendation']}", False, 20))

    body_xml = []
    for text, bold, sz in paragraphs:
        b_tag = "<w:b/>" if bold else ""
        body_xml.append(
            f'<w:p><w:r><w:rPr>{b_tag}<w:sz w:val="{sz}"/><w:rFonts w:eastAsia="微软雅黑"/></w:rPr>'
            f"<w:t>{xml_escape(str(text))}</w:t></w:r></w:p>"
        )

    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{''.join(body_xml)}<w:sectPr/></w:body></w:document>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        "</Relationships>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", doc_xml)
    return buf.getvalue()
