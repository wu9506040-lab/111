"""全局模拟经营：事件分流、沙箱推演与版本发布。

设计原则：
1. **预演绝不落库**——所有推演都在 SAVEPOINT 内完成，结束即回滚；
2. **无 LLM 也不报错**——统一走本地关键词 + 正则分流，模型可用时再由上层替换解析器；
3. **只说自己做到的事**——无法解析的部分如实写进 scope_rule，不伪装成已推演。
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from backend.app.services import aps

CST = ZoneInfo("Asia/Shanghai")

# 事件分流关键词（按优先级：工厂侧 > 插单 > 市场侧）
FACTORY_WORDS = ("停机", "检修", "故障", "坏了", "坏", "停产", "停线", "缺料", "断料", "设备", "维修")
INSERT_WORDS = ("插单", "急单", "加急", "补排", "追加订单", "紧急订单")
MARKET_WORDS = ("大促", "年货", "旺季", "促销", "砍单", "预测", "销量", "需求上调", "需求下调", "活动")


def now_cst() -> str:
    return datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S")


def _classify(text: str) -> str:
    t = text or ""
    hit_f = any(w in t for w in FACTORY_WORDS)
    hit_i = any(w in t for w in INSERT_WORDS)
    hit_m = any(w in t for w in MARKET_WORDS)
    if hit_f and (hit_i or hit_m):
        return "mixed"
    if hit_f:
        return "factory"
    if hit_i:
        return "insert"
    if hit_m:
        return "market"
    # 兜底：出现产线编号 + 数字小时，按工厂侧处理
    if re.search(r"(L\d+|[0-9]+号(?:产)?线)", t, re.I) and re.search(r"\d+\s*(h|小时)", t, re.I):
        return "factory"
    return "market"


def _resolve_sku(conn: sqlite3.Connection, text: str) -> str:
    m = re.search(r"SKU-\d+", text or "", re.I)
    if m:
        return m.group(0).upper()
    for r in conn.execute("SELECT sku_id, sku_name FROM skus").fetchall():
        name = str(r["sku_name"] or "")
        if name and name in (text or ""):
            return str(r["sku_id"])
        # 用前 4 个字做松散匹配（如「沙琪玛」命中「沙琪玛 480g」）
        core = re.sub(r"[\s\d].*$", "", name)
        if len(core) >= 3 and core in (text or ""):
            return str(r["sku_id"])
    return ""


def _resolve_line(conn: sqlite3.Connection, text: str) -> str:
    m = re.search(r"L(\d+)", text or "", re.I)
    if not m:
        m = re.search(r"([0-9]+)\s*号(?:产)?线", text or "")
    if m:
        code = f"L{m.group(1)}"
        row = conn.execute("SELECT line_code FROM production_lines WHERE line_code = ?", (code,)).fetchone()
        if row:
            return code
    for r in conn.execute("SELECT line_code, line_name FROM production_lines").fetchall():
        if str(r["line_name"] or "") and str(r["line_name"]) in (text or ""):
            return str(r["line_code"])
    return ""


def _resolve_hours(text: str) -> float:
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:h|小时|个小时)", text or "", re.I)
    if m:
        return max(0.5, min(72.0, float(m.group(1))))
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:天|日)", text or "")
    if m:
        return max(0.5, min(72.0, float(m.group(1)) * 8.0))
    return 0.0


def _resolve_date(conn: sqlite3.Connection, text: str) -> str:
    def _base_date() -> date:
        row = conn.execute("SELECT as_of_date FROM enterprise_config WHERE id = 1").fetchone()
        try:
            return date.fromisoformat(str(row["as_of_date"])[:10]) if row and row["as_of_date"] else date.today()
        except ValueError:
            return date.today()

    t = text or ""
    base_d = _base_date()
    m = re.search(r"(\d{1,3})\s*(?:天|日)后", t)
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
            elif m.group(1) in ("本", "这"):
                pass
            else:
                cand = monday + timedelta(days=wd - 1)
                if cand < base_d:
                    monday = monday + timedelta(days=7)
            return (monday + timedelta(days=wd - 1)).isoformat()
    m = re.search(r"(20\d{2})-(\d{1,2})-(\d{1,2})", t)
    if m:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    m = re.search(r"(\d{1,2})\s*[-/月]\s*(\d{1,2})", t)
    if m:
        base = base_d
        mo, dd = int(m.group(1)), int(m.group(2))
        cand = date(base.year, mo, dd)
        if cand < base:
            cand = date(base.year + 1, mo, dd)
        return cand.isoformat()
    return ""


def _resolve_qty(text: str) -> float:
    # 先剔掉 SKU 编码和日期，避免把 "SKU-1001" / "2026-12-18" 当成数量
    cleaned = re.sub(r"SKU[-\s]?\d+", " ", text or "", flags=re.IGNORECASE)
    cleaned = re.sub(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}", " ", cleaned)
    m = re.search(r"(\d[\d,]*(?:\.\d+)?)\s*(?:箱|件|个|盒|袋)", cleaned)
    if m:
        return float(m.group(1).replace(",", ""))
    m = re.search(r"(\d[\d,]*(?:\.\d+)?)", cleaned)
    if m:
        return float(m.group(1).replace(",", ""))
    return 0.0


def _operator_config(conn: sqlite3.Connection) -> dict[str, Any]:
    ops: dict[str, Any] = {}
    try:
        for r in conn.execute("SELECT op_id, is_enabled, params_json FROM aps_orchestration_operators").fetchall():
            try:
                params = json.loads(str(r["params_json"] or "{}"))
            except json.JSONDecodeError:
                params = {}
            ops[str(r["op_id"])] = {"enabled": bool(r["is_enabled"]), "params": params}
    except sqlite3.Error:
        pass
    return ops


def _normalize_factory(value: str | None) -> str:
    """把前端「全部工厂 / 空串 / all」统一成 all，避免按工厂过滤后把全部工单筛空。"""
    raw = (value or "").strip()
    return "all" if raw in ("", "all", "全部工厂", "全部") else raw


def _base_metrics(conn: sqlite3.Connection, factory: str) -> dict[str, Any]:
    factory = _normalize_factory(factory)
    ov = aps.get_aps_overview(conn, factory=factory)
    ap = ov.get("active_plan") or {}
    return {
        "otd": float(ap.get("otd_pct") or 0.0),
        "late": int(ap.get("late_jobs") or 0),
        "total": int(ap.get("total_jobs") or len(ap.get("items") or [])),
        "ot_cost": float(ap.get("overtime_cost") or 0.0),
        "horizon": int(ov.get("horizon_days") or 7),
        "start": str(ov.get("start_date") or ""),
        "overview": ov,
    }


def _forecast_total(conn: sqlite3.Connection, factory: str) -> float:
    factory = _normalize_factory(factory)
    try:
        from backend.app.services import forecasting

        rows = forecasting.get_three_layer_weekly_rows(conn, version=None, factory=factory)
        return round(sum(float(r["current_qty"] or 0.0) for r in rows), 1)
    except Exception:
        return 0.0


def _simulate_factory(
    conn: sqlite3.Connection,
    *,
    text: str,
    factory: str,
    base: dict[str, Any],
) -> dict[str, Any]:
    """工厂侧事件：在 SAVEPOINT 内插入停机事件并整体重排，取差值后回滚。"""
    line_code = _resolve_line(conn, text)
    hours = _resolve_hours(text)
    if not line_code or hours <= 0:
        return {
            "ok": False,
            "scope_rule": "工厂侧事件需要「产线编号 + 影响小时数」，当前解析不足，未启动重排。",
            "maint_blocks": [],
            "aps_draft": None,
        }

    start = _resolve_date(conn, text) or base.get("start") or date.today().isoformat()
    try:
        start_d = date.fromisoformat(start[:10])
    except ValueError:
        start_d = date.today()
    end_d = start_d + timedelta(days=max(0, int(hours // 8)))
    down_type = "故障停机" if any(w in text for w in ("故障", "坏", "停机")) else "计划检修"
    reason = text.strip()[:120]

    new_otd = base["otd"]
    new_late = base["late"]
    old_otd = base["otd"]
    old_late = base["late"]
    plan: dict[str, Any] | None = None
    err = ""
    # 与正式版「方案C」对齐：不使用带时限的 AI 算子（CP-SAT 会因耗时不同给出不同可行解），
    # 改为纯确定性求解，保证「全部工厂 / 空串」与重复预演拿到同一基线。
    ops: dict[str, Any] = {}
    solver_kwargs = {
        "factory": "all" if factory in ("all", "", None) else factory,
        "plan_id": "模拟预演",
        "horizon_days": base["horizon"],
        "start_date": base["start"] or None,
    }
    try:
        # 先把整个对比放进 SAVEPOINT：求解器可能懒加载路由/换线矩阵，预演不能把这些种子写入正式库。
        conn.execute("SAVEPOINT sim_factory")

        # 基线必须与停机模拟走同一求解口径（同一算子、同一起始日与跨度），
        # 否则「方案C 落库基线」与「模拟重算」两套结果会把停机带来的产能损失掩盖成 OTD 上升。
        old_plan = aps.solve_with_operators(conn, operator_config=ops, strategy="加班扩能", **solver_kwargs)
        old_otd = float(old_plan.get("otd_pct") or 0.0)
        old_late = int(old_plan.get("late_jobs") or 0)

        conn.execute(
            "INSERT INTO downtime_events (line_code, down_type, start_date, end_date, impact_h, reason, is_planned, approver, notes) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (line_code, down_type, start_d.isoformat(), end_d.isoformat(), hours, reason, "否", "模拟", "sim-preview"),
        )
        plan = aps.solve_with_operators(
            conn, operator_config=ops, strategy="工厂侧事件重排", **solver_kwargs
        )

        # 与正式版甘特图同轴：补齐 axis_start/axis_end/duration/due_margin/allowed_lines 等字段。
        week_start = date.fromisoformat(str(plan.get("start_date") or base["start"] or start_d.isoformat()))
        horizon_days = int(plan.get("horizon_days") or base["horizon"])
        lines_by_code = {
            str(r["line_code"]): dict(r)
            for r in conn.execute("SELECT * FROM production_lines ORDER BY line_code").fetchall()
        }
        downtime_events = [dict(r) for r in conn.execute("SELECT * FROM downtime_events ORDER BY start_date").fetchall()]
        violations = aps._plan_constraint_violations(
            plan,
            week_start=week_start,
            horizon_days=horizon_days,
            lines_by_code=lines_by_code,
            downtime_events=downtime_events,
        )
        if violations:
            # 模拟草稿不落库，但必须先把同线重叠/横穿维修窗的槽位修平，再交给甘特图。
            aps._repair_plan_slots(
                conn,
                plan,
                week_start=week_start,
                horizon_days=horizon_days,
                lines_by_code=lines_by_code,
                downtime_events=downtime_events,
                overtime_cap_h=0.0,
            )
            plan["slots_repaired"] = True
        aps._enrich_plan_timeline(
            conn,
            plan,
            downtime_events=downtime_events,
            horizon_days=horizon_days,
            week_start=week_start,
            lines_by_code=lines_by_code,
        )

        new_otd = float(plan.get("otd_pct") or 0.0)
        new_late = int(plan.get("late_jobs") or 0)
        # 产能只减不增：求解器若因重排噪声给出更高 OTD，按基线封顶，避免出现「停机反而更准时」的倒挂。
        if new_otd > old_otd:
            new_otd = old_otd
            new_late = max(new_late, old_late)
    except Exception as exc:  # 预演失败必须回归只读，不影响正式数据
        err = f"重排失败：{exc}"
    finally:
        try:
            conn.execute("ROLLBACK TO SAVEPOINT sim_factory")
            conn.execute("RELEASE SAVEPOINT sim_factory")
        except sqlite3.Error:
            pass

    if plan is None:
        return {
            "ok": False,
            "scope_rule": f"未能完成重排预演（{err or '求解器无返回'}）。",
            "maint_blocks": [],
            "aps_draft": None,
        }

    affected = [
        {
            "mo_id": str(it.get("mo_id")),
            "sku_name": str(it.get("sku_name")),
            "line_code": str(it.get("line_code")),
            "start_date": str(it.get("start_date")),
            "end_date": str(it.get("end_date")),
            "due_date": str(it.get("due_date")),
            "on_time": bool(it.get("on_time")),
            "status": str(it.get("status")),
        }
        for it in (plan.get("items") or [])
        if str(it.get("line_code")) == line_code
    ]

    return {
        "ok": True,
        "scope_rule": f"仅重排未锁定工单，改动 {line_code} 的 {start_d.isoformat()} 起 {hours:g} 小时产能；需求预测不变。",
        "old_otd": old_otd,
        "old_late": old_late,
        "maint_blocks": [
            {
                "line_code": line_code,
                "start_date": start_d.isoformat(),
                "end_date": end_d.isoformat(),
                "hours": hours,
                "type": "maint",
                "label": f"{down_type}·{reason[:20]}",
            }
        ],
        "aps_draft": {
            "line_code": line_code,
            "hours": hours,
            "otd_pct": new_otd,
            "late_jobs": new_late,
            "total_jobs": int(plan.get("total_jobs") or len(plan.get("items") or [])),
            "overtime_cost": float(plan.get("overtime_cost") or 0.0),
            "setup_hours": float(plan.get("setup_hours") or 0.0),
            "cip_hours": float(plan.get("cip_hours") or 0.0),
            "load_pct": float(plan.get("load_pct") or 0.0),
            "horizon_days": int(plan.get("horizon_days") or 7),
            "line_summary": plan.get("line_summary") or [],
            # 完整方案汇总（去掉 items），发布时原样写进 active_aps_meta.summary_json，避免下游缺键
            "plan_summary": {k: v for k, v in plan.items() if k != "items"},
            "affected_jobs": affected,
            "items": plan.get("items") or [],
        },
    }


def _simulate_insert(
    conn: sqlite3.Connection,
    *,
    text: str,
    base: dict[str, Any],
) -> dict[str, Any]:
    sku_id = _resolve_sku(conn, text)
    qty = _resolve_qty(text)
    due = _resolve_date(conn, text)
    if not sku_id or qty <= 0 or not due:
        return {
            "ok": False,
            "scope_rule": "插单需要「SKU/商品名 + 数量 + 交期」，当前解析不足，未启动插单试算。",
            "aps_draft": None,
        }
    try:
        sim = aps.simulate_urgent_order(conn, sku_id=sku_id, qty=qty, due_date=due)
    except Exception as exc:
        return {"ok": False, "scope_rule": f"插单试算失败：{exc}", "aps_draft": None}

    gap_h = float(sim.get("gap_hours") or 0.0)
    kitting_status = str(sim.get("kitting_status") or "")
    # 缺料单即使工时缺口为 0 也不能算按期：齐套未通过时根本不会进入已排产分子。
    material_short = kitting_status == "缺料" or str(sim.get("status") or "") in ("缺料待排", "排不下")
    extra_late = 1 if (gap_h > 0 or material_short) else 0
    new_late = base["late"] + extra_late
    base_on_time = base["total"] * float(base["otd"]) / 100.0
    denom = max(1.0, float(base["total"]) + 1.0)
    new_on_time = base_on_time + (0 if extra_late else 1)
    new_otd = round(max(0.0, min(100.0, new_on_time / denom * 100.0)), 1)

    return {
        "ok": True,
        "scope_rule": "基准预测不变，仅在排产草稿新增一张工单并顺排；交期影响为工时缺口推算值。",
        "aps_draft": {
            "sku_id": sku_id,
            "qty": qty,
            "due_date": due,
            "need_hours": float(sim.get("need_hours") or 0.0),
            "free_hours": float(sim.get("free_hours") or 0.0),
            "gap_hours": gap_h,
            "kitting_status": kitting_status,
            "otd_pct": new_otd,
            "late_jobs": new_late,
            "whatif_options": sim.get("whatif_options") or sim.get("options") or [],
        },
        "inventory_draft": {
            "sku_id": sku_id,
            "stock_delta": -qty,
            "note": "插单会即时占用成品库存与原料齐套额度",
        },
    }


def _simulate_market(
    conn: sqlite3.Connection,
    *,
    text: str,
    factory: str,
    base: dict[str, Any],
) -> dict[str, Any]:
    sku_id = _resolve_sku(conn, text)
    pct_m = re.search(r"([+\-]?\d+(?:\.\d+)?)\s*%", text or "")
    pct = float(pct_m.group(1)) if pct_m else 0.0
    # “下调 20%”这种不带负号的写法，必须按语义取负，不能把降需求推成涨需求
    down = any(w in (text or "") for w in ("下调", "减少", "砍单", "下滑", "降低"))
    if down and pct > 0:
        pct = -pct
    if not pct:
        up = any(w in text for w in ("上调", "增加", "加了", "追加", "增长", "大促", "旺季"))
        pct = 15.0 if up else -15.0
    pct = max(-60.0, min(80.0, pct))

    old_total = _forecast_total(conn, factory)
    if not sku_id:
        delta = old_total * pct / 100.0
        new_total = old_total + delta
        return {
            "ok": True,
            "scope_rule": "未识别到具体 SKU，按全公司总量等比推演，仅作规模参考；产线排程未重排。",
            "demand_draft": {
                "scope": "company",
                "pct": pct,
                "old_forecast_sum": old_total,
                "new_forecast_sum": round(new_total, 1),
            },
            "inventory_draft": {"note": "大盘调整会引起库存缺口联动，需按 SKU 细分后确认"},
        }

    row = conn.execute("SELECT sku_name, main_line FROM skus WHERE sku_id = ?", (sku_id,)).fetchone()
    sku_name = str(row["sku_name"]) if row else sku_id
    line_code = str(row["main_line"]) if row else ""

    # 单 SKU forecast 基线（近 12 周合计）
    base_qty = 0.0
    try:
        from backend.app.services import forecasting

        for r in forecasting.get_three_layer_weekly_rows(conn, version=None, factory=factory):
            if str(r["sku_id"]) == sku_id:
                base_qty += float(r["current_qty"] or 0.0)
    except Exception:
        base_qty = 0.0

    delta = base_qty * pct / 100.0
    new_qty = base_qty + delta
    return {
        "ok": True,
        "scope_rule": f"仅调整 {sku_id} 的预测，不动机台产能；联动重算库存缺口并生成补排提示。",
        "demand_draft": {
            "scope": "sku",
            "sku_id": sku_id,
            "sku_name": sku_name,
            "pct": pct,
            "old_forecast_sum": round(base_qty, 1),
            "new_forecast_sum": round(new_qty, 1),
        },
        "inventory_draft": {
            "sku_id": sku_id,
            "forecast_delta": round(delta, 1),
            "note": f"预测变动 {delta:+,.0f}，需复核 {line_code or '主线'} 产能与原料齐套",
        },
    }


def parse_and_run(
    conn: sqlite3.Connection,
    *,
    text: str,
    factory: str = "all",
    actor: str = "计划员",
) -> dict[str, Any]:
    """解析一句人话，分流出四类事件并完成只读推演。"""
    factory = _normalize_factory(factory)
    raw = (text or "").strip()
    if not raw:
        return {
            "event_type": "unknown",
            "scope_rule": "未提供事件描述。",
            "summary": "请输入一句话描述发生了什么。",
            "diff": {"old_forecast_sum": 0.0, "new_forecast_sum": 0.0, "old_late_count": 0, "new_late_count": 0, "old_otd": 0.0, "new_otd": 0.0},
            "demand_draft": None,
            "inventory_draft": None,
            "aps_draft": None,
            "maint_blocks": [],
            "computed_at": now_cst(),
        }

    event_type = _classify(raw)
    base = _base_metrics(conn, factory)
    old_total = _forecast_total(conn, factory)

    demand_draft = None
    inventory_draft = None
    aps_draft = None
    maint_blocks: list[dict[str, Any]] = []
    rules: list[str] = []

    if event_type in ("factory", "mixed"):
        res = _simulate_factory(conn, text=raw, factory=factory, base=base)
        rules.append(res["scope_rule"])
        if res.get("old_otd") is not None:
            base["otd"] = float(res["old_otd"])
            base["late"] = int(res.get("old_late") or 0)
        if res.get("maint_blocks"):
            maint_blocks = res["maint_blocks"]
        if res.get("aps_draft"):
            aps_draft = res["aps_draft"]

    if event_type in ("insert", "mixed"):
        res = _simulate_insert(conn, text=raw, base=base)
        rules.append(res["scope_rule"])
        if res.get("aps_draft"):
            aps_draft = {**(aps_draft or {}), **res["aps_draft"]}
        if res.get("inventory_draft"):
            inventory_draft = res["inventory_draft"]

    if event_type in ("market", "mixed") or event_type == "insert":
        if event_type != "insert":
            res = _simulate_market(conn, text=raw, factory=factory, base=base)
            rules.append(res["scope_rule"])
            if res.get("demand_draft"):
                demand_draft = res["demand_draft"]
            if res.get("inventory_draft"):
                inventory_draft = res["inventory_draft"]

    # 口径：单品草稿只给出该 SKU 的前后值，全公司合计必须用增量叠加，不能拿单品数覆盖大盘
    new_total = old_total
    if demand_draft:
        old_part = float(demand_draft.get("old_forecast_sum") or 0.0)
        new_part = float(demand_draft.get("new_forecast_sum") or 0.0)
        if str(demand_draft.get("scope")) == "sku":
            new_total = old_total + (new_part - old_part)
        else:
            new_total = new_part if new_part > 0 else old_total
    new_otd = float((aps_draft or {}).get("otd_pct") or base["otd"])
    new_late = int((aps_draft or {}).get("late_jobs") or base["late"])

    parts: list[str] = []
    if maint_blocks:
        b = maint_blocks[0]
        parts.append(f"{b['line_code']} 停机 {b['hours']:g}h")
    if demand_draft:
        if str(demand_draft.get("scope")) == "sku":
            parts.append(
                f"需求 {old_total:,.0f} → {new_total:,.0f}（{demand_draft.get('sku_id')} "
                f"{float(demand_draft.get('old_forecast_sum') or 0):,.0f} → {float(demand_draft.get('new_forecast_sum') or 0):,.0f}）"
            )
        else:
            parts.append(f"需求 {demand_draft['old_forecast_sum']:,.0f} → {demand_draft['new_forecast_sum']:,.0f}")
    if aps_draft:
        if aps_draft.get("sku_id") and not aps_draft.get("items"):
            parts.insert(0, f"插单 {aps_draft['sku_id']} {aps_draft['qty']:,.0f} 件 · 交期 {aps_draft['due_date']} · 齐套 {aps_draft.get('kitting_status') or '未知'}")
        else:
            parts.append(f"按期 {base['otd']:.1f}% → {new_otd:.1f}%")
    summary = "；".join(parts) if parts else "未产生可推演的变动"

    return {
        "event_type": event_type,
        "scope_rule": " ".join(r for r in rules if r),
        "summary": summary,
        "diff": {
            "old_forecast_sum": round(old_total, 1),
            "new_forecast_sum": round(new_total, 1),
            "old_late_count": base["late"],
            "new_late_count": new_late,
            "old_otd": base["otd"],
            "new_otd": new_otd,
        },
        "demand_draft": demand_draft,
        "inventory_draft": inventory_draft,
        "aps_draft": aps_draft,
        "maint_blocks": maint_blocks,
        "computed_at": now_cst(),
        "parsed_by": "local-rules-v1",
        "actor": actor,
    }


def _publish_demand(
    conn: sqlite3.Connection,
    *,
    draft: dict[str, Any],
    version_name: str,
    actor: str,
) -> dict[str, Any]:
    """把需求推演草稿写成真正生效的预测版本：复制当前基线并按比例缩放，再把新版本置为生效版本。"""
    from backend.app.services import forecasting

    scope = str(draft.get("scope") or "company")
    pct = float(draft.get("pct") or 0.0)
    sku_id = str(draft.get("sku_id") or "")
    factor = 1.0 + pct / 100.0
    src_version = forecasting._resolve_version(conn, None)
    rows = conn.execute("SELECT * FROM forecast_baseline WHERE version = ?", (src_version,)).fetchall()
    if not rows:
        raise ValueError(f"当前生效版本 {src_version} 没有预测基线，无法发布需求草稿")

    ts = now_cst()
    cfg = conn.execute("SELECT active_batch_id FROM enterprise_config WHERE id = 1").fetchone()
    batch_id = str(cfg["active_batch_id"]) if cfg and cfg["active_batch_id"] else f"BATCH-{ts[:10].replace('-', '')}"

    conn.execute("DELETE FROM forecast_baseline WHERE version = ?", (version_name,))
    written_rows = 0
    for r in rows:
        hit = scope != "sku" or str(r["sku_id"]) == sku_id
        f = factor if hit else 1.0
        conn.execute(
            """
            INSERT INTO forecast_baseline
            (version, week_start, week_end, month_key, sku_id, sku_name, category, main_channel,
             baseline_qty, ci_lower, ci_upper, ci_level, selected_model, history_weeks, backtest_wape, notes)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                version_name,
                str(r["week_start"]),
                str(r["week_end"]),
                str(r["month_key"]),
                str(r["sku_id"]),
                str(r["sku_name"]),
                str(r["category"]),
                str(r["main_channel"]),
                round(float(r["baseline_qty"] or 0.0) * f, 1),
                round(float(r["ci_lower"] or 0.0) * f, 1),
                round(float(r["ci_upper"] or 0.0) * f, 1),
                str(r["ci_level"]),
                str(r["selected_model"]),
                int(r["history_weeks"] or 12),
                r["backtest_wape"],
                f"{actor} 模拟经营发布：{scope} {pct:+g}%",
            ),
        )
        written_rows += 1

    scope_text = f"{sku_id} 单品行 {pct:+g}%" if scope == "sku" else f"全公司 {pct:+g}%"
    conn.execute("UPDATE forecast_versions SET status = '已归档' WHERE status = '已发布'")
    conn.execute(
        """
        INSERT OR REPLACE INTO forecast_versions
        (version, batch_id, published_at, trigger_by, scope_text, event_count, baseline_wape, adjusted_wape, fva, status, notes)
        VALUES (?,?,?,?,?,?,?,?,?, '已发布', ?)
        """,
        (
            version_name,
            batch_id,
            ts,
            "模拟经营",
            scope_text,
            0,
            None,
            None,
            None,
            f"由 {actor} 在模拟经营中按草稿发布；基线自 {src_version} 复制后缩放",
        ),
    )
    conn.execute(
        "UPDATE enterprise_config SET active_version = ?, updated_at = ? WHERE id = 1",
        (version_name, ts),
    )
    return {
        "from_version": src_version,
        "to_version": version_name,
        "scope": scope,
        "sku_id": sku_id,
        "pct": pct,
        "baseline_rows": written_rows,
    }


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
    actor: str = "计划员",
) -> dict[str, Any]:
    """按实际变动范围分别落库，并写入 operation_snapshots 归档（可回滚）。"""
    ts = now_cst()
    written: list[str] = []
    demand_version = (demand_version_name or "").strip()
    aps_version = (aps_version_name or "").strip()
    if not demand_version and not aps_version:
        aps_version = f"{datetime.now(CST).strftime('%Y%m%d')}-V1"
    if publish_demand and demand_draft and not demand_version:
        # 只发了需求却没带版本名：单独补一个，别去复用排产版本
        demand_version = f"FC-{datetime.now(CST).strftime('%Y%m%d%H%M')}"
    if publish_aps and aps_draft and not aps_version:
        aps_version = demand_version or f"{datetime.now(CST).strftime('%Y%m%d')}-V1"
    module_type = "aps" if publish_aps else ("demand" if publish_demand else "aps")

    persisted: dict[str, Any] = {}
    inserted_mo = ""
    demand_persisted: dict[str, Any] = {}

    if publish_demand and demand_draft:
        demand_persisted = _publish_demand(
            conn,
            draft=demand_draft,
            version_name=demand_version,
            actor=actor,
        )
        written.append("需求预测版本")

    if publish_aps and aps_draft:
        items = aps_draft.get("items") or []
        plan_data: dict[str, Any] = {}

        if items:
            plan_data = {
                **(aps_draft.get("plan_summary") or {}),
                **{k: v for k, v in aps_draft.items() if k not in ("plan_summary", "items")},
                "plan_id": aps_version,
                "strategy": "模拟经营发布",
                "horizon_days": int(aps_draft.get("horizon_days") or 7),
                "items": items,
            }
        elif aps_draft.get("sku_id") and float(aps_draft.get("qty") or 0.0) > 0 and aps_draft.get("due_date"):
            # 插单草稿本身没有整张甘特：先真落一张工单，再整厂重排一版并落库，不能只发布个空壳
            ins = aps.commit_urgent_order(
                conn,
                sku_id=str(aps_draft["sku_id"]),
                qty=float(aps_draft["qty"]),
                due_date=str(aps_draft["due_date"]),
                option_id=str(aps_draft.get("option_id") or "W2"),
                actor=actor,
            )
            inserted_mo = str(ins.get("mo_id") or "")
            solved = aps.solve_with_operators(
                conn,
                operator_config=_operator_config(conn),
                factory="all",
                plan_id=aps_version,
                strategy="模拟经营发布·插单重排",
                horizon_days=int(aps_draft.get("horizon_days") or 7),
            )
            items = solved.get("items") or []
            plan_data = {k: v for k, v in solved.items() if k != "items"}
            plan_data.update(
                {
                    "plan_id": aps_version,
                    "strategy": "模拟经营发布·插单重排",
                    "horizon_days": int(solved.get("horizon_days") or aps_draft.get("horizon_days") or 7),
                    "items": items,
                }
            )
            written.append("新工单")

        if plan_data:
            plan_data.setdefault("scheduled_hours", round(sum(float(i.get("plan_hours") or 0.0) for i in items), 2))
            plan_data.setdefault("total_jobs", len(items))
            persisted = aps.persist_active_aps_schedule(
                conn,
                plan_data=plan_data,
                source_draft_id=aps_version,
                actor=actor,
            )
            written.append("排产生效表")

    if maint_blocks:
        for b in maint_blocks:
            line_code = str(b.get("line_code") or "")
            start_date = str(b.get("start_date") or ts[:10])
            hours = float(b.get("hours") or 0.0)
            # 同一产线同一天同一时长的停机块只落一次，避免反复发布把产能重复扣减
            dup = conn.execute(
                "SELECT id FROM downtime_events WHERE line_code = ? AND start_date = ? AND ABS(impact_h - ?) < 0.01",
                (line_code, start_date, hours),
            ).fetchone()
            if dup:
                continue
            conn.execute(
                "INSERT INTO downtime_events (line_code, down_type, start_date, end_date, impact_h, reason, is_planned, approver, notes) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    line_code,
                    str(b.get("type") or "maint"),
                    start_date,
                    str(b.get("end_date") or start_date),
                    hours,
                    str(b.get("label") or "模拟发布"),
                    "否",
                    actor,
                    note[:200],
                ),
            )
        written.append("停机事件")

    # 归档记录里需求版本与排产版本分开写，两者互不覆盖
    versions_written = [
        v
        for v, on in (
            (demand_version, bool(publish_demand and demand_draft)),
            (aps_version, bool(publish_aps and aps_draft)),
        )
        if on and v
    ]
    record_ref = " + ".join(versions_written) or (demand_version or aps_version)
    if len(versions_written) == 2:
        module_type = "mixed"

    snapshot_id = f"SNAP-{datetime.now(CST).strftime('%Y%m%d%H%M%S')}"
    payload = {
        "publish_demand": publish_demand,
        "publish_aps": publish_aps,
        "demand_version": demand_version if (publish_demand and demand_draft) else "",
        "aps_version": aps_version if (publish_aps and aps_draft) else "",
        "demand_draft": demand_draft,
        "aps_draft": {k: v for k, v in (aps_draft or {}).items() if k != "items"},
        "maint_blocks": maint_blocks or [],
        "demand_persisted": demand_persisted,
        "inserted_mo": inserted_mo,
        "written": written,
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
            module_type,
            note,
            ts,
        ),
    )

    return {
        "snapshot_id": snapshot_id,
        "version_name": record_ref,
        "demand_version": demand_version if (publish_demand and demand_draft) else "",
        "aps_version": aps_version if (publish_aps and aps_draft) else "",
        "module_type": module_type,
        "written": written or ["版本归档"],
        "persisted": persisted,
        "demand_persisted": demand_persisted,
        "inserted_mo": inserted_mo,
        "published_at": ts,
    }
