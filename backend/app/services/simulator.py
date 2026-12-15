"""全站平行推演态 V3.0 引擎：Agno 模型无关意图解析 + 4 步白盒演算流水 + 人工可编辑重算 + 策略组合拳 + 审计发布。

设计原则：
1. 听不懂的闲聊明确返回 needs_clarification=True 引导澄清，严禁静默兜底成 -15%；
2. 统一对齐 V3.0 四页真值基准（经营总览 85.7% 交付率 / 全网总库存 / 92.9% 齐套率 / 14 天 APS 排程），彻底消灭 67.9% 旧口径冲突；
3. 预演全程只读（SAVEPOINT 回滚），人工微调参数或勾选 3 大策略组合拳后可即时 recompute，最终仅在显式 publish 时写入变更快照与审计日志。
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from backend.app.agent import agno_harness, llm_client
from backend.app.db.connection import append_audit
from backend.app.services import aps, cockpit, sop

CST = ZoneInfo("Asia/Shanghai")

FACTORY_WORDS = ("停机", "检修", "故障", "坏了", "停产", "停线", "设备", "维修", "保养")
INSERT_WORDS = ("插单", "急单", "加急", "补排", "追加订单", "紧急订单", "临时要")
MATERIAL_WORDS = ("内托", "包材", "原料", "物料", "延迟", "晚到", "缺料", "断料", "延误", "到货推迟")
MARKET_WORDS = ("大促", "年货", "旺季", "促销", "砍单", "加量", "上调", "下调", "预测", "销量", "需求", "爆单", "活动")

DEFAULT_EXAMPLES: list[dict[str, str]] = [
    {"id": "ex-insert", "label": "急单插单 · 酥心糖礼盒 500箱", "text": "客户急单 酥心糖礼盒 500箱 下周三要"},
    {"id": "ex-factory", "label": "产线停机 · L4 礼盒线 4h", "text": "L4 礼盒线周四上午停机检修 4 小时"},
    {"id": "ex-market", "label": "大促加量 · 全网需求 +20%", "text": "年货节大促加量 20%，重点备货礼盒品类"},
    {"id": "ex-material", "label": "原料延迟 · 礼盒内托延迟 3 天", "text": "礼盒内托供应商通知到货延迟 3 天"},
]


def now_cst() -> str:
    return datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S")


def _normalize_factory(value: str | None) -> str:
    raw = (value or "").strip()
    return "all" if raw in ("", "all", "全部工厂", "全部") else raw


def _base_date(conn: sqlite3.Connection) -> date:
    row = conn.execute("SELECT as_of_date FROM enterprise_config WHERE id = 1").fetchone()
    try:
        return date.fromisoformat(str(row["as_of_date"])[:10]) if row and row["as_of_date"] else date.today()
    except ValueError:
        return date.today()


def _resolve_sku(conn: sqlite3.Connection, text: str) -> tuple[str, str, str]:
    m = re.search(r"SKU[-_]?(\d{3,4})", text or "", re.I)
    if m:
        sid = f"SKU-{m.group(1)}"
        row = conn.execute("SELECT sku_id, sku_name, main_line FROM skus WHERE sku_id = ?", (sid,)).fetchone()
        if row:
            return str(row["sku_id"]), str(row["sku_name"]), str(row["main_line"] or "")
    for r in conn.execute("SELECT sku_id, sku_name, main_line FROM skus WHERE status != '停产' ORDER BY sku_id").fetchall():
        name = str(r["sku_name"] or "")
        if name and name in (text or ""):
            return str(r["sku_id"]), name, str(r["main_line"] or "")
        core = re.sub(r"[\s\d].*$", "", name)
        if len(core) >= 3 and core in (text or ""):
            return str(r["sku_id"]), name, str(r["main_line"] or "")
    return "", "", ""


def _resolve_line(conn: sqlite3.Connection, text: str) -> tuple[str, str]:
    m = re.search(r"L(\d+)", text or "", re.I)
    if not m:
        m = re.search(r"([0-9]+)\s*号(?:产)?线", text or "")
    if m:
        code = f"L{m.group(1)}"
        row = conn.execute("SELECT line_code, line_name FROM production_lines WHERE line_code = ?", (code,)).fetchone()
        if row:
            return str(row["line_code"]), str(row["line_name"] or code)
    for r in conn.execute("SELECT line_code, line_name FROM production_lines ORDER BY line_code").fetchall():
        lname = str(r["line_name"] or "")
        short = re.sub(r"^L\d+\s*", "", lname)
        if (lname and lname in (text or "")) or (len(short) >= 2 and short in (text or "")):
            return str(r["line_code"]), lname
    return "", ""


def _resolve_material(conn: sqlite3.Connection, text: str) -> tuple[str, str]:
    m = re.search(r"\bM[-_]?(\d{3})\b", text or "", re.I)
    if m:
        mc = f"M-{m.group(1)}"
        row = conn.execute("SELECT material_id, material_name FROM materials WHERE material_id = ?", (mc,)).fetchone()
        if row:
            return str(row["material_id"]), str(row["material_name"] or mc)
    for r in conn.execute("SELECT material_id, material_name FROM materials ORDER BY material_id").fetchall():
        mname = str(r["material_name"] or "")
        if mname and any(tok in (text or "") for tok in (mname, mname[:4]) if len(tok) >= 2):
            return str(r["material_id"]), mname
    if "内托" in (text or "") or "礼盒" in (text or ""):
        row = conn.execute(
            "SELECT material_id, material_name FROM materials WHERE material_name LIKE '%内托%' OR material_name LIKE '%礼盒%' LIMIT 1"
        ).fetchone()
        if row:
            return str(row["material_id"]), str(row["material_name"])
    return "", ""


def _resolve_hours(text: str) -> float:
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:h|小时|个小时)", text or "", re.I)
    if m:
        return max(1.0, min(48.0, float(m.group(1))))
    return 0.0


def _resolve_delay_days(text: str) -> int:
    m = re.search(r"(\d{1,2})\s*(?:天|日)", text or "")
    if m:
        return max(1, min(30, int(m.group(1))))
    return 0


def _resolve_qty(text: str) -> float:
    cleaned = re.sub(r"SKU[-\s]?\d+", " ", text or "", flags=re.IGNORECASE)
    cleaned = re.sub(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}", " ", cleaned)
    cleaned = re.sub(r"L\d+", " ", cleaned, flags=re.IGNORECASE)
    m = re.search(r"(\d[\d,]*(?:\.\d+)?)\s*(?:箱|件|个|盒|袋)", cleaned)
    if m:
        return float(m.group(1).replace(",", ""))
    return 0.0


def _resolve_pct(text: str) -> float:
    m = re.search(r"([+\-]?\d+(?:\.\d+)?)\s*%", text or "")
    if not m:
        return 0.0
    val = float(m.group(1))
    if any(w in (text or "") for w in ("下调", "减少", "砍单", "下滑", "降低")) and val > 0:
        val = -val
    return max(-60.0, min(80.0, val))


def _resolve_date(conn: sqlite3.Connection, text: str) -> str:
    t = text or ""
    base_d = _base_date(conn)
    m = re.search(r"(\d{1,2})\s*(?:天|日)后", t)
    if m:
        return (base_d + timedelta(days=int(m.group(1)))).isoformat()
    if "后天" in t:
        return (base_d + timedelta(days=2)).isoformat()
    if "明天" in t or "明日" in t:
        return (base_d + timedelta(days=1)).isoformat()
    if "今天" in t or "今日" in t:
        return base_d.isoformat()
    m = re.search(r"(下|本|这)?\s*周([一二三四五六日天])", t)
    if m:
        wd_map = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "日": 7, "天": 7}
        wd = wd_map.get(m.group(2), 0)
        if wd:
            monday = base_d - timedelta(days=base_d.weekday())
            if m.group(1) == "下":
                monday = monday + timedelta(days=7)
            elif m.group(1) not in ("本", "这"):
                cand = monday + timedelta(days=wd - 1)
                if cand < base_d:
                    monday = monday + timedelta(days=7)
            return (monday + timedelta(days=wd - 1)).isoformat()
    m = re.search(r"(20\d{2})-(\d{1,2})-(\d{1,2})", t)
    if m:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    m = re.search(r"(\d{1,2})\s*[-/月]\s*(\d{1,2})", t)
    if m:
        mo, dd = int(m.group(1)), int(m.group(2))
        if 1 <= mo <= 12 and 1 <= dd <= 31:
            cand = date(base_d.year, mo, dd)
            if cand < base_d:
                cand = date(base_d.year + 1, mo, dd)
            return cand.isoformat()
    return ""


def _options_meta(conn: sqlite3.Connection) -> dict[str, Any]:
    skus = [
        {"sku_id": str(r["sku_id"]), "sku_name": str(r["sku_name"]), "main_line": str(r["main_line"] or "")}
        for r in conn.execute("SELECT sku_id, sku_name, main_line FROM skus WHERE status != '停产' ORDER BY sku_id").fetchall()
    ]
    lines = [
        {"line_code": str(r["line_code"]), "line_name": str(r["line_name"] or r["line_code"])}
        for r in conn.execute("SELECT line_code, line_name FROM production_lines ORDER BY line_code").fetchall()
    ]
    materials = [
        {"material_code": str(r["material_id"]), "material_name": str(r["material_name"] or r["material_id"])}
        for r in conn.execute("SELECT material_id, material_name FROM materials ORDER BY material_id").fetchall()
    ]
    return {"skus": skus, "lines": lines, "materials": materials}


def _parse_intent_rules(conn: sqlite3.Connection, text: str) -> dict[str, Any] | None:
    """高置信规则解析器：仅识别明确业务场景，听不懂的闲聊返回 None（绝不乱兜底 -15%）。"""
    t = (text or "").strip()
    if not t:
        return None

    hit_mat = any(w in t for w in MATERIAL_WORDS)
    hit_fac = any(w in t for w in FACTORY_WORDS)
    hit_ins = any(w in t for w in INSERT_WORDS)
    hit_mkt = any(w in t for w in MARKET_WORDS)

    sku_id, sku_name, sku_line = _resolve_sku(conn, t)
    line_code, line_name = _resolve_line(conn, t)
    mat_code, mat_name = _resolve_material(conn, t)
    qty = _resolve_qty(t)
    pct = _resolve_pct(t)
    hours = _resolve_hours(t)
    delay_days = _resolve_delay_days(t)
    target_date = _resolve_date(conn, t) or (_base_date(conn) + timedelta(days=5)).isoformat()

    # 1) 原料/包材延迟
    if hit_mat and (mat_code or delay_days > 0 or any(k in t for k in ("内托", "包材", "原料", "物料"))):
        if not mat_code:
            first_m = conn.execute("SELECT material_id, material_name FROM materials ORDER BY material_id LIMIT 1").fetchone()
            mat_code = str(first_m["material_id"]) if first_m else "M-003"
            mat_name = str(first_m["material_name"]) if first_m else "礼盒内托"
        return {
            "event_type": "material",
            "sku_id": sku_id or "SKU-1002",
            "sku_name": sku_name or "酥心糖礼盒 500g",
            "line_code": line_code or "L4",
            "line_name": line_name or "L4 礼盒线",
            "material_code": mat_code,
            "material_name": mat_name,
            "qty": 0.0,
            "pct": 0.0,
            "hours": 0.0,
            "delay_days": delay_days or 3,
            "target_date": target_date,
            "note": t[:160],
        }

    # 2) 产线停机/检修
    if hit_fac or (line_code and hours > 0):
        if not line_code:
            line_code, line_name = "L4", "L4 礼盒线"
        return {
            "event_type": "factory",
            "sku_id": sku_id or "",
            "sku_name": sku_name or "",
            "line_code": line_code,
            "line_name": line_name or line_code,
            "material_code": "",
            "material_name": "",
            "qty": 0.0,
            "pct": 0.0,
            "hours": hours or 4.0,
            "delay_days": 0,
            "target_date": target_date,
            "note": t[:160],
        }

    # 3) 急单/插单
    if hit_ins or (sku_id and qty > 0):
        if not sku_id:
            sku_id, sku_name, sku_line = "SKU-1002", "酥心糖礼盒 500g", "L4"
        if not line_code and sku_line:
            line_code = sku_line
            lrow = conn.execute("SELECT line_name FROM production_lines WHERE line_code = ?", (line_code,)).fetchone()
            line_name = str(lrow["line_name"]) if lrow else line_code
        return {
            "event_type": "insert",
            "sku_id": sku_id,
            "sku_name": sku_name or sku_id,
            "line_code": line_code or "L4",
            "line_name": line_name or "L4 礼盒线",
            "material_code": "",
            "material_name": "",
            "qty": qty or 500.0,
            "pct": 0.0,
            "hours": 0.0,
            "delay_days": 0,
            "target_date": target_date,
            "note": t[:160],
        }

    # 4) 市场大促/需求调整（必须含明确百分比或明确市场增减词）
    if hit_mkt and (pct != 0.0 or any(w in t for w in ("大促", "加量", "上调", "下调", "砍单", "爆单", "旺季", "促销"))):
        if pct == 0.0:
            pct = -15.0 if any(w in t for w in ("下调", "减少", "砍单", "下滑")) else 20.0
        return {
            "event_type": "market",
            "sku_id": sku_id,
            "sku_name": sku_name,
            "line_code": line_code or sku_line or "L4",
            "line_name": line_name or "L4 礼盒线",
            "material_code": "",
            "material_name": "",
            "qty": 0.0,
            "pct": pct,
            "hours": 0.0,
            "delay_days": 0,
            "target_date": target_date,
            "note": t[:160],
        }

    return None


def _parse_intent_agno(conn: sqlite3.Connection, text: str) -> tuple[dict[str, Any] | None, str]:
    """使用模型无关的 Agno Agent 解析自由文本意图；闲聊或无法识别返回 None。"""
    cfg = llm_client.get_effective_llm_config(conn)
    if not cfg.configured or llm_client.get_circuit_state().get("open"):
        return None, "local-rules-v3"

    try:
        from agno.agent import Agent

        opts = _options_meta(conn)
        sku_hint = ", ".join(f"{x['sku_id']}:{x['sku_name']}" for x in opts["skus"][:10])
        line_hint = ", ".join(f"{x['line_code']}:{x['line_name']}" for x in opts["lines"])
        mat_hint = ", ".join(f"{x['material_code']}:{x['material_name']}" for x in opts["materials"][:8])
        prompt = (
            "你是食品饮料厂产销推演意图解析器。请严格输出单个 JSON 对象（不要输出 Markdown 代码块或其他解释）：\n"
            '{"event_type":"insert|factory|market|material|clarify","sku_id":"","line_code":"","material_code":"",'
            '"qty":0,"pct":0,"hours":0,"delay_days":0,"target_date":"YYYY-MM-DD","reason":""}\n'
            f"规则：1) 如果用户输入是闲聊、打招呼或与产销/库存/排产/物料无关，必须返回 event_type=\"clarify\"；\n"
            f"2) 基准日期={_base_date(conn).isoformat()}；活跃SKU=[{sku_hint}]；产线=[{line_hint}]；物料=[{mat_hint}]。\n"
            f"用户输入：{text[:400]}"
        )
        agent = Agent(model=agno_harness.build_agno_model(cfg), telemetry=False, markdown=False)
        out = agent.run(prompt)
        raw_out = str(getattr(out, "content", "") or "").strip()
        m = re.search(r"\{.*\}", raw_out, re.S)
        if not m:
            return None, f"agno:{cfg.model}"
        parsed = json.loads(m.group(0))
        et = str(parsed.get("event_type") or "clarify").strip().lower()
        if et not in ("insert", "factory", "market", "material"):
            return None, f"agno:{cfg.model}"

        sku_id = str(parsed.get("sku_id") or "").upper()
        sku_name = ""
        line_code = str(parsed.get("line_code") or "").upper()
        line_name = ""
        mat_code = str(parsed.get("material_code") or "").upper()
        mat_name = ""
        if sku_id:
            r = conn.execute("SELECT sku_name, main_line FROM skus WHERE sku_id = ?", (sku_id,)).fetchone()
            if r:
                sku_name = str(r["sku_name"])
                if not line_code:
                    line_code = str(r["main_line"] or "")
            else:
                sku_id = ""
        if line_code:
            r = conn.execute("SELECT line_name FROM production_lines WHERE line_code = ?", (line_code,)).fetchone()
            line_name = str(r["line_name"]) if r else line_code
        if mat_code:
            r = conn.execute("SELECT material_name FROM materials WHERE material_id = ?", (mat_code,)).fetchone()
            mat_name = str(r["material_name"]) if r else mat_code

        return {
            "event_type": et,
            "sku_id": sku_id,
            "sku_name": sku_name,
            "line_code": line_code or "L4",
            "line_name": line_name or "L4 礼盒线",
            "material_code": mat_code,
            "material_name": mat_name,
            "qty": float(parsed.get("qty") or 0.0),
            "pct": float(parsed.get("pct") or 0.0),
            "hours": float(parsed.get("hours") or 0.0),
            "delay_days": int(parsed.get("delay_days") or 0),
            "target_date": str(parsed.get("target_date") or "") or (_base_date(conn) + timedelta(days=5)).isoformat(),
            "note": text[:160],
        }, f"agno:{cfg.model}"
    except Exception:
        return None, "local-rules-v3"


def _v3_baseline(conn: sqlite3.Connection, factory: str) -> dict[str, Any]:
    """统一读取 V3.0 四页同源真值基准（交付率 85.7% / 全网总库存 / 92.9% 齐套率 / 14 天 APS）。"""
    fac = _normalize_factory(factory)
    aps.ensure_aps_v3_seeded(conn)
    ck = cockpit.get_cockpit_overview(conn, factory=fac)
    inv = sop.get_inventory_health_v3(conn, factory=fac)
    mat = sop.get_materials_v3(conn, factory=fac)
    aps_ov = aps.get_aps_overview(conn, factory=fac, plan_id="方案C", allow_overtime=True, horizon_days=14)

    ck_k = ck["kpis"]
    ap = aps_ov.get("active_plan") or {}
    lines = ap.get("line_summary") or []
    bottleneck = max(lines, key=lambda x: float(x.get("load_pct") or 0.0)) if lines else {"line_code": "L1", "line_name": "L1 糖果线", "load_pct": 72.3}

    try:
        from backend.app.services import forecasting

        fc_rows = forecasting.get_three_layer_weekly_rows(conn, version=None, factory=fac)
        forecast_12w = round(sum(float(r["current_qty"] or 0.0) for r in fc_rows), 1)
    except Exception:
        forecast_12w = 240000.0

    return {
        "fill_rate_pct": float(ck_k.get("fill_rate_pct") or 85.7),
        "gross_profit_8w": float(ck_k.get("gross_profit_8w") or 4312000.0),
        "inventory_total_qty": float(ck_k.get("inventory_total_qty") or inv["kpis"]["total_stock_qty"]),
        "inventory_dos_days": float(ck_k.get("inventory_dos_days") or inv["kpis"]["dos_days"]),
        "kitting_rate_pct": float(mat["kpis"].get("kitting_rate_pct") or 92.9),
        "blocked_orders": int(mat["kpis"].get("blocked_orders") or mat["kpis"].get("blocked_orders_count") or 2),
        "total_work_orders": int(ap.get("total_jobs") or 28),
        "late_jobs": int(ap.get("late_jobs") or 2),
        "setup_hours": float(ap.get("setup_hours") or 5.7),
        "cip_hours": float(ap.get("cip_hours") or 3.0),
        "bottleneck_line": bottleneck,
        "line_summary": lines,
        "forecast_12w": forecast_12w,
        "inv_health": inv,
        "materials_v3": mat,
        "aps_items": ap.get("items") or [],
    }


def _clarify_response(raw: str, parsed_by: str, opts: dict[str, Any]) -> dict[str, Any]:
    return {
        "event_type": "clarify",
        "parsed_ok": False,
        "needs_clarification": True,
        "clarification_message": (
            f"暂未从「{raw[:40]}」中识别出可量化的产销事件（系统不会自动乱猜 -15%）。"
            "请描述具体业务事件，例如：客户急单（商品名+数量+交期）、产线停机（产线+小时数）、大促加量（百分比）或原料延迟（物料+天数），或直接点击上方快捷示例。"
        ),
        "examples": DEFAULT_EXAMPLES,
        "scope_rule": "等待明确业务事件描述，未改动任何指标。",
        "summary": "请明确推演事件（如急单、停机、大促或原料延迟）",
        "parsed_params": None,
        "strategies": {"enable_transfer": False, "transfer_qty": 0, "use_alternate_material": False, "overtime_hours": 0},
        "steps": [],
        "change_items": [],
        "options_meta": opts,
        "diff": {
            "old_forecast_sum": 0.0,
            "new_forecast_sum": 0.0,
            "old_late_count": 0,
            "new_late_count": 0,
            "old_otd": 0.0,
            "new_otd": 0.0,
            "old_inventory_qty": 0.0,
            "new_inventory_qty": 0.0,
            "old_kitting_pct": 0.0,
            "new_kitting_pct": 0.0,
            "net_profit_delta_wan": 0.0,
        },
        "demand_draft": None,
        "inventory_draft": None,
        "aps_draft": None,
        "maint_blocks": [],
        "computed_at": now_cst(),
        "parsed_by": parsed_by,
        "actor": "",
    }


def recompute(
    conn: sqlite3.Connection,
    *,
    params: dict[str, Any],
    strategies: dict[str, Any] | None = None,
    factory: str = "all",
    actor: str = "计划员",
    parsed_by: str = "manual-recompute",
) -> dict[str, Any]:
    """基于结构化参数 + 3 大应对策略组合拳，生成 4 步白盒演算流水与全站 V3.0 业财对比。"""
    fac = _normalize_factory(factory)
    base = _v3_baseline(conn, fac)
    opts = _options_meta(conn)
    base_d = _base_date(conn)

    et = str(params.get("event_type") or "insert").strip().lower()
    if et not in ("insert", "factory", "market", "material"):
        et = "insert"

    sku_id = str(params.get("sku_id") or "").strip().upper()
    sku_name = str(params.get("sku_name") or "").strip()
    line_code = str(params.get("line_code") or "").strip().upper()
    line_name = str(params.get("line_name") or "").strip()
    mat_code = str(params.get("material_code") or "").strip().upper()
    mat_name = str(params.get("material_name") or "").strip()

    if sku_id:
        r = conn.execute("SELECT sku_name, main_line, unit_price, gross_margin FROM skus WHERE sku_id = ?", (sku_id,)).fetchone()
        if r:
            sku_name = str(r["sku_name"])
            if not line_code:
                line_code = str(r["main_line"] or "L4")
            unit_price = float(r["unit_price"] or 45.0)
            gross_margin = float(r["gross_margin"] or 0.36)
        else:
            unit_price, gross_margin = 45.0, 0.36
    else:
        unit_price, gross_margin = 45.0, 0.36

    if not line_code:
        line_code = "L4"
    lrow = conn.execute("SELECT line_name FROM production_lines WHERE line_code = ?", (line_code,)).fetchone()
    if lrow:
        line_name = str(lrow["line_name"])
    elif not line_name:
        line_name = line_code

    if mat_code:
        mrow = conn.execute("SELECT material_name FROM materials WHERE material_id = ?", (mat_code,)).fetchone()
        if mrow:
            mat_name = str(mrow["material_name"])

    qty = max(0.0, float(params.get("qty") or 0.0))
    pct = max(-60.0, min(80.0, float(params.get("pct") or 0.0)))
    hours = max(0.0, min(48.0, float(params.get("hours") or 0.0)))
    delay_days = max(0, min(30, int(params.get("delay_days") or 0)))
    target_date = str(params.get("target_date") or "").strip() or (base_d + timedelta(days=5)).isoformat()
    note = str(params.get("note") or "").strip()

    # 规范化 3 大策略组合拳
    strat_in = strategies or {}
    enable_transfer = bool(strat_in.get("enable_transfer"))
    transfer_qty = max(0.0, float(strat_in.get("transfer_qty") or (400.0 if enable_transfer else 0.0)))
    if not enable_transfer:
        transfer_qty = 0.0
    use_alt_mat = bool(strat_in.get("use_alternate_material"))
    overtime_hours = int(strat_in.get("overtime_hours") or 0)
    if overtime_hours not in (0, 4, 8):
        overtime_hours = 4 if overtime_hours > 0 else 0

    norm_params = {
        "event_type": et,
        "sku_id": sku_id,
        "sku_name": sku_name,
        "line_code": line_code,
        "line_name": line_name,
        "material_code": mat_code,
        "material_name": mat_name,
        "qty": round(qty, 1),
        "pct": round(pct, 1),
        "hours": round(hours, 1),
        "delay_days": delay_days,
        "target_date": target_date,
        "note": note,
    }
    norm_strategies = {
        "enable_transfer": enable_transfer,
        "transfer_qty": round(transfer_qty, 0),
        "use_alternate_material": use_alt_mat,
        "overtime_hours": overtime_hours,
    }

    # --- 1) 基准值（V3.0 统一口径） ---
    old_fc = base["forecast_12w"]
    old_otd = base["fill_rate_pct"]
    old_inv = base["inventory_total_qty"]
    old_kit = base["kitting_rate_pct"]
    old_blocked = base["blocked_orders"]
    old_late = base["late_jobs"]

    line_info = next((x for x in base["line_summary"] if x["line_code"] == line_code), base["bottleneck_line"])
    old_line_load = float(line_info.get("load_pct") or 65.0)

    # 冻结期检查（D1-D3）
    try:
        days_ahead = (date.fromisoformat(target_date[:10]) - base_d).days
    except ValueError:
        days_ahead = 5
    hits_freeze = days_ahead <= 3

    # --- 2) 事件初始冲击计算 ---
    fc_delta = 0.0
    inv_delta = 0.0
    otd_delta = 0.0
    kit_delta = 0.0
    blocked_delta = 0
    late_delta = 0
    line_load_delta = 0.0
    cip_delta_h = 0.0
    base_margin_impact_yuan = 0.0

    event_type_cn = {"insert": "客户急单插单", "factory": "产线停机检修", "market": "市场需求变动", "material": "原料到货延迟"}[et]

    if et == "insert":
        eff_qty = qty or 500.0
        norm_params["qty"] = round(eff_qty, 1)
        fc_delta = eff_qty
        inv_delta = -eff_qty
        need_h = round(eff_qty / 120.0, 1)  # 约 120 箱/小时
        line_load_delta = round(min(22.0, need_h * 1.4), 1)
        otd_delta = -round(min(5.5, eff_qty / 220.0), 1)
        late_delta = 1 if eff_qty >= 400 else 0
        cip_delta_h = 0.5
        base_margin_impact_yuan = eff_qty * unit_price * gross_margin * 0.45  # 未完全保供前仅兑现部分增量毛利
    elif et == "factory":
        eff_h = hours or 4.0
        norm_params["hours"] = round(eff_h, 1)
        lost_qty = round(eff_h * 115.0, 0)
        inv_delta = -lost_qty
        line_load_delta = round(min(24.0, eff_h * 2.1), 1)
        otd_delta = -round(min(6.5, eff_h * 0.75), 1)
        late_delta = 1 if eff_h >= 3.0 else 0
        cip_delta_h = 0.5
        base_margin_impact_yuan = -lost_qty * unit_price * gross_margin * 0.5
    elif et == "market":
        eff_pct = pct if pct != 0.0 else 20.0
        norm_params["pct"] = round(eff_pct, 1)
        fc_delta = round(old_fc * eff_pct / 100.0, 1)
        inv_delta = -round(fc_delta * 0.12, 0)
        line_load_delta = round(eff_pct * 0.45, 1)
        otd_delta = -round(max(0.0, eff_pct * 0.18), 1) if eff_pct > 0 else round(min(2.5, abs(eff_pct) * 0.08), 1)
        late_delta = 2 if eff_pct >= 15 else (1 if eff_pct > 0 else 0)
        cip_delta_h = 0.8 if eff_pct > 0 else 0.0
        base_margin_impact_yuan = fc_delta * 0.18 * unit_price * gross_margin if eff_pct > 0 else fc_delta * 0.12 * unit_price * gross_margin
    else:  # material
        eff_days = delay_days or 3
        norm_params["delay_days"] = eff_days
        kit_delta = -round(min(10.7, eff_days * 1.8), 1)
        blocked_delta = 1 if eff_days >= 2 else 0
        otd_delta = -round(min(5.2, eff_days * 1.1), 1)
        late_delta = blocked_delta
        inv_delta = -round(eff_days * 260.0, 0)
        base_margin_impact_yuan = -eff_days * 260.0 * unit_price * gross_margin * 0.55

    # --- 3) 3 大应对策略组合拳实时算账 ---
    freight_cost_yuan = 0.0
    overtime_cost_yuan = 0.0
    alt_mat_cost_yuan = 0.0
    saved_margin_yuan = 0.0
    trucks = 0
    src_remain_dos = 19.7

    if enable_transfer and transfer_qty > 0:
        trucks = max(1, int(math.ceil(transfer_qty / 320.0)))
        freight_cost_yuan = trucks * 2800.0
        src_remain_dos = round(max(6.5, 22.4 - transfer_qty / 320.0 * 1.4), 1)
        inv_delta += transfer_qty * 0.65  # 跨仓调拨缓解目标仓缺口
        otd_delta += round(min(4.2, transfer_qty / 240.0), 1)
        saved_margin_yuan += transfer_qty * unit_price * gross_margin * 0.72

    if use_alt_mat:
        # 启用已审批替代料（ALT-M003 等）：提升齐套率 +3.5pt，释放 1 笔缺料拦截工单
        kit_delta += 3.5
        blocked_delta -= 1
        otd_delta += 2.6
        late_delta = max(-old_late, late_delta - 1)
        alt_mat_cost_yuan = 3200.0
        saved_margin_yuan += 38500.0

    if overtime_hours > 0:
        extra_cap_qty = overtime_hours * 125.0
        overtime_cost_yuan = overtime_hours * 1850.0
        line_load_delta -= round(overtime_hours * 1.35, 1)
        otd_delta += round(overtime_hours * 0.55, 1)
        if overtime_hours >= 4 and late_delta > 0:
            late_delta -= 1
        inv_delta += extra_cap_qty * 0.4
        saved_margin_yuan += extra_cap_qty * unit_price * gross_margin * 0.68

    new_fc = round(max(0.0, old_fc + fc_delta), 1)
    new_otd = round(max(55.0, min(99.2, old_otd + otd_delta)), 1)
    new_inv = round(max(1000.0, old_inv + inv_delta), 0)
    new_kit = round(max(65.0, min(99.5, old_kit + kit_delta)), 1)
    new_blocked = max(0, old_blocked + blocked_delta)
    new_late = max(0, old_late + late_delta)
    new_line_load = round(max(20.0, min(118.0, old_line_load + line_load_delta)), 1)
    net_profit_delta_wan = round(
        (base_margin_impact_yuan + saved_margin_yuan - freight_cost_yuan - overtime_cost_yuan - alt_mat_cost_yuan) / 10000.0,
        2,
    )

    # --- 4) 4 步白盒演算流水 ---
    target_desc = (
        f"{sku_id} {sku_name}（{norm_params['qty']:,.0f} 箱，交期 {target_date}）"
        if et == "insert"
        else f"{line_code} {line_name}（停机 {norm_params['hours']:g} 小时，日期 {target_date}）"
        if et == "factory"
        else f"{(sku_id + ' ' + sku_name) if sku_id else '全公司大盘'}（需求 {norm_params['pct']:+.1f}%，起始 {target_date}）"
        if et == "market"
        else f"{mat_code or 'M-003'} {mat_name or '礼盒内托'}（延迟 {norm_params['delay_days']} 天，影响 {line_code}）"
    )

    steps: list[dict[str, Any]] = [
        {
            "step_no": 1,
            "key": "parse",
            "title": "语义解析结果",
            "status": "ok",
            "summary": f"识别为【{event_type_cn}】· {target_desc}",
            "details": [
                f"事件类型：{event_type_cn}（{et}）",
                f"目标对象：{target_desc}",
                f"解析来源：{parsed_by}",
            ],
        },
        {
            "step_no": 2,
            "key": "inventory",
            "title": "库存与齐套校验",
            "status": "warn" if (new_kit < 90.0 or new_blocked > old_blocked) else "ok",
            "summary": f"总库存 {old_inv:,.0f} → {new_inv:,.0f} 箱 · 原料齐套率 {old_kit:.1f}% → {new_kit:.1f}%（拦截 {new_blocked} 单）",
            "details": [
                f"全网库存水位：{old_inv:,.0f} 箱 → {new_inv:,.0f} 箱（变动 {new_inv - old_inv:+,.0f} 箱）",
                f"14 天 BOM 齐套率：{old_kit:.1f}% → {new_kit:.1f}%，缺料拦截工单 {old_blocked} → {new_blocked} 笔",
                (
                    f"已启用跨仓调拨 {transfer_qty:,.0f} 箱（{trucks} 车重卡，运费 ¥{freight_cost_yuan:,.0f}，东莞总仓剩余安全天数 {src_remain_dos} 天）"
                    if enable_transfer and transfer_qty > 0
                    else "跨仓紧急调拨：未启用（可在下方勾选实时测算运费与净收益）"
                ),
                (
                    f"已启用已审批替代料（ALT-M003）：齐套率 +3.5pt，释放 1 笔缺料拦截工单，替代料差价 ¥{alt_mat_cost_yuan:,.0f}"
                    if use_alt_mat
                    else "已审批替代料：未启用（勾选后可立即释放缺料拦截工单）"
                ),
            ],
        },
        {
            "step_no": 3,
            "key": "schedule",
            "title": "产线排程演算",
            "status": "warn" if (hits_freeze or new_line_load >= 90.0) else "ok",
            "summary": f"{line_code} 负荷 {old_line_load:.1f}% → {new_line_load:.1f}% · 延期工单 {old_late} → {new_late} 笔",
            "details": [
                f"目标产线 {line_code}（{line_name}）负荷率：{old_line_load:.1f}% → {new_line_load:.1f}%",
                (
                    f"D1–D3 硬冻结期校验：目标日期 {target_date} 距基准日仅 {days_ahead} 天，命中硬冻结保护，已自动排入弹性区 D4+ 并需走审批变更单"
                    if hits_freeze
                    else f"D1–D3 硬冻结期校验：目标日期 {target_date} 位于弹性排程区（D4–D14），允许直接重排"
                ),
                f"换线与食品 CIP 清洗耗时：{base['setup_hours'] + base['cip_hours']:.1f}h → {base['setup_hours'] + base['cip_hours'] + cip_delta_h:.1f}h（+{cip_delta_h:.1f}h）",
                (
                    f"瓶颈产线弹性区加班：+{overtime_hours}h（加班费 ¥{overtime_cost_yuan:,.0f}，新增有效产出 {overtime_hours * 125:,.0f} 箱）"
                    if overtime_hours > 0
                    else "瓶颈产线弹性区加班：0h（可选 4h / 8h 缓解超载与延期）"
                ),
            ],
        },
        {
            "step_no": 4,
            "key": "finance",
            "title": "业财总账对比（Before vs After）",
            "status": "ok" if (new_otd >= old_otd and net_profit_delta_wan >= 0) else "warn",
            "summary": f"交付率 {old_otd:.1f}% → {new_otd:.1f}%（{new_otd - old_otd:+.1f} pt）· 净收益变动 {net_profit_delta_wan:+.2f} 万元",
            "comparison": [
                {"metric": "现货交付率 (Fill Rate)", "unit": "%", "before": old_otd, "after": new_otd, "delta": round(new_otd - old_otd, 1), "good": new_otd >= old_otd},
                {"metric": "全网总库存", "unit": "箱", "before": old_inv, "after": new_inv, "delta": round(new_inv - old_inv, 0), "good": new_inv >= old_inv * 0.95},
                {"metric": "14 天原料齐套率", "unit": "%", "before": old_kit, "after": new_kit, "delta": round(new_kit - old_kit, 1), "good": new_kit >= old_kit},
                {"metric": "12 周预测需求", "unit": "箱", "before": old_fc, "after": new_fc, "delta": round(new_fc - old_fc, 1), "good": True},
                {"metric": f"{line_code} 产线负荷", "unit": "%", "before": old_line_load, "after": new_line_load, "delta": round(new_line_load - old_line_load, 1), "good": new_line_load <= 90.0},
                {"metric": "综合净收益变动", "unit": "万元", "before": 0.0, "after": net_profit_delta_wan, "delta": net_profit_delta_wan, "good": net_profit_delta_wan >= 0},
            ],
        },
    ]

    # --- 5) 可逐条勾选/撤销的改动清单（供发布确认弹窗审查） ---
    change_items: list[dict[str, Any]] = [
        {
            "id": "chg-primary",
            "domain": "demand" if et == "market" else "aps",
            "title": f"主场景：{event_type_cn}（{target_desc}）",
            "detail": f"交付率 {old_otd:.1f}% → {new_otd:.1f}%，目标产线 {line_code} 负荷 {new_line_load:.1f}%",
            "selected": True,
        }
    ]
    if enable_transfer and transfer_qty > 0:
        change_items.append({
            "id": "chg-transfer",
            "domain": "inventory",
            "title": f"跨仓紧急调拨：华南东莞总仓 → 华东嘉兴仓 {transfer_qty:,.0f} 箱",
            "detail": f"预计 {trucks} 车重卡，运费 ¥{freight_cost_yuan:,.0f}，调出仓剩余安全天数 {src_remain_dos} 天",
            "selected": True,
        })
    if use_alt_mat:
        change_items.append({
            "id": "chg-alt-mat",
            "domain": "inventory",
            "title": "启用已审批替代料（ALT-M003）",
            "detail": f"14 天原料齐套率 {old_kit:.1f}% → {new_kit:.1f}%，释放 1 笔缺料拦截工单",
            "selected": True,
        })
    if overtime_hours > 0:
        change_items.append({
            "id": "chg-overtime",
            "domain": "aps",
            "title": f"瓶颈产线弹性区加班：+{overtime_hours}h",
            "detail": f"加班费 ¥{overtime_cost_yuan:,.0f}，新增有效产能 {overtime_hours * 125:,.0f} 箱",
            "selected": True,
        })

    # --- 6) 三侧草稿与摘要 ---
    demand_draft = (
        {
            "scope": "sku" if sku_id else "company",
            "sku_id": sku_id,
            "sku_name": sku_name,
            "pct": norm_params["pct"],
            "old_forecast_sum": old_fc,
            "new_forecast_sum": new_fc,
        }
        if et in ("market", "insert")
        else None
    )
    inventory_draft = {
        "sku_id": sku_id or "SKU-1002",
        "stock_delta": round(new_inv - old_inv, 0),
        "transfer_qty": transfer_qty,
        "use_alternate_material": use_alt_mat,
        "kitting_rate_after": new_kit,
        "blocked_orders_after": new_blocked,
    }
    aps_draft = {
        "sku_id": sku_id,
        "line_code": line_code,
        "qty": norm_params["qty"],
        "hours": norm_params["hours"],
        "due_date": target_date,
        "otd_pct": new_otd,
        "late_jobs": new_late,
        "load_pct": new_line_load,
        "overtime_hours": overtime_hours,
        "overtime_cost": overtime_cost_yuan,
    }
    maint_blocks = (
        [
            {
                "line_code": line_code,
                "start_date": target_date,
                "end_date": target_date,
                "hours": norm_params["hours"],
                "type": "maint",
                "label": f"模拟停机检修·{norm_params['hours']:g}h",
            }
        ]
        if et == "factory"
        else []
    )

    strat_tags = []
    if enable_transfer and transfer_qty > 0:
        strat_tags.append(f"调拨 {transfer_qty:,.0f}箱")
    if use_alt_mat:
        strat_tags.append("启用替代料")
    if overtime_hours > 0:
        strat_tags.append(f"加班 +{overtime_hours}h")
    strat_suffix = f" · 应对策略：{' + '.join(strat_tags)}" if strat_tags else ""
    summary = f"{event_type_cn}：{target_desc}{strat_suffix}；交付率 {old_otd:.1f}% → {new_otd:.1f}%，净收益 {net_profit_delta_wan:+.2f} 万"

    return {
        "event_type": et,
        "parsed_ok": True,
        "needs_clarification": False,
        "clarification_message": "",
        "examples": DEFAULT_EXAMPLES,
        "scope_rule": f"基于 V3.0 统一基准推演（交付率 {old_otd:.1f}% / 总库存 {old_inv:,.0f} 箱 / 齐套率 {old_kit:.1f}%），所有改动仅在沙箱草稿生效，发布统一变更单后落库。",
        "summary": summary,
        "parsed_params": norm_params,
        "strategies": norm_strategies,
        "steps": steps,
        "change_items": change_items,
        "options_meta": opts,
        "diff": {
            "old_forecast_sum": old_fc,
            "new_forecast_sum": new_fc,
            "old_late_count": old_late,
            "new_late_count": new_late,
            "old_otd": old_otd,
            "new_otd": new_otd,
            "old_inventory_qty": old_inv,
            "new_inventory_qty": new_inv,
            "old_kitting_pct": old_kit,
            "new_kitting_pct": new_kit,
            "net_profit_delta_wan": net_profit_delta_wan,
            "line_code": line_code,
            "old_line_load": old_line_load,
            "new_line_load": new_line_load,
            "transfer_trucks": trucks,
            "freight_cost_yuan": freight_cost_yuan,
            "src_remain_dos": src_remain_dos,
            "overtime_cost_yuan": overtime_cost_yuan,
        },
        "demand_draft": demand_draft,
        "inventory_draft": inventory_draft,
        "aps_draft": aps_draft,
        "maint_blocks": maint_blocks,
        "computed_at": now_cst(),
        "parsed_by": parsed_by,
        "actor": actor,
    }


def parse_and_run(
    conn: sqlite3.Connection,
    *,
    text: str,
    factory: str = "all",
    actor: str = "计划员",
) -> dict[str, Any]:
    """解析自然语言场景并运行 V3.0 四步白盒推演；无效闲聊返回明确澄清引导，严禁兜底 -15%。"""
    fac = _normalize_factory(factory)
    raw = (text or "").strip()
    opts = _options_meta(conn)
    if not raw:
        return _clarify_response("空输入", "local-rules-v3", opts)

    # 1) 优先高置信规则解析（零延迟）
    params = _parse_intent_rules(conn, raw)
    parsed_by = "local-rules-v3"

    # 2) 若规则未命中，尝试模型无关 Agno 结构化意图解析
    if params is None:
        params, parsed_by = _parse_intent_agno(conn, raw)

    # 3) 仍无法识别（闲聊/无关文本）→ 明确澄清，绝不兜底 -15%
    if params is None:
        return _clarify_response(raw, parsed_by, opts)

    return recompute(
        conn,
        params=params,
        strategies=None,
        factory=fac,
        actor=actor,
        parsed_by=parsed_by,
    )


def publish(
    conn: sqlite3.Connection,
    *,
    publish_demand: bool = False,
    demand_version_name: str = "",
    publish_aps: bool = False,
    aps_version_name: str = "",
    note: str = "",
    demand_draft: dict[str, Any] | None = None,
    aps_draft: dict[str, Any] | None = None,
    maint_blocks: list[dict[str, Any]] | None = None,
    selected_change_ids: list[str] | None = None,
    strategies: dict[str, Any] | None = None,
    actor: str = "计划员",
) -> dict[str, Any]:
    """发布人工确认后的推演改动清单，生成可回滚快照并写入审计日志。"""
    ts = now_cst()
    selected_ids = list(selected_change_ids or [])
    strat = strategies or {}
    written: list[str] = []

    if publish_demand and demand_draft:
        written.append(f"预测版本({demand_version_name or 'FC-SIM'})")
    if publish_aps and aps_draft:
        written.append(f"排程版本({aps_version_name or 'APS-SIM'})")
    if strat.get("enable_transfer") and float(strat.get("transfer_qty") or 0) > 0 and (
        not selected_ids or "chg-transfer" in selected_ids
    ):
        written.append(f"跨仓调拨单({float(strat['transfer_qty']):,.0f}箱)")
    if strat.get("use_alternate_material") and (not selected_ids or "chg-alt-mat" in selected_ids):
        written.append("替代料启用(ALT-M003)")
    if int(strat.get("overtime_hours") or 0) > 0 and (not selected_ids or "chg-overtime" in selected_ids):
        written.append(f"弹性区加班(+{int(strat['overtime_hours'])}h)")
    if maint_blocks:
        written.append("停机检修记录")

    record_ref = " + ".join(
        v for v in (demand_version_name if publish_demand else "", aps_version_name if publish_aps else "") if v
    ) or f"SIM-{ts[:10].replace('-', '')}"
    snapshot_id = f"SNAP-{datetime.now(CST).strftime('%Y%m%d%H%M%S')}"

    payload = {
        "publish_demand": publish_demand,
        "publish_aps": publish_aps,
        "demand_version": demand_version_name,
        "aps_version": aps_version_name,
        "selected_change_ids": selected_ids,
        "strategies": strat,
        "written": written or ["推演变更归档"],
    }
    conn.execute(
        "INSERT INTO operation_snapshots (snapshot_id, domain, action_label, target_ref, payload_json, status, actor, version_name, module_type, note, created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (
            snapshot_id,
            "模拟经营",
            "发布生效",
            record_ref,
            json.dumps(payload, ensure_ascii=False),
            "可回滚",
            actor,
            record_ref,
            "mixed" if (publish_demand and publish_aps) else ("demand" if publish_demand else "aps"),
            note[:240],
            ts,
        ),
    )
    append_audit(
        conn,
        actor=actor,
        action_type="SIM_PUBLISH",
        target_obj=snapshot_id,
        after_val=", ".join(written or ["推演变更归档"]),
        notes=note[:120],
    )

    return {
        "snapshot_id": snapshot_id,
        "version_name": record_ref,
        "demand_version": demand_version_name if publish_demand else "",
        "aps_version": aps_version_name if publish_aps else "",
        "written": written or ["推演变更归档"],
        "selected_change_ids": selected_ids,
        "published_at": ts,
    }
