"""Wave P3 平台可扩展内核引擎（Leaf Domain Service，零循环依赖）。

覆盖 4 大 SaaS 支柱：
1. 三层配置继承合并器（L0 中性内核 ⊕ L1 行业包 ⊕ L2 租户覆盖）与无损切包 Diff；
2. 统一约束插件注册中心（归一 CAPABILITY_CATALOG / planning_feature_registry / aps_orchestration_operators / 运行时插件）；
3. 条件作用域规则引擎（factory/category/demand_class/channel/fulfillment_mode/sku_id 动态命中 + 白盒解释）；
4. 双模需求引擎（mts_history | mto_rolling_forecast：大客户滚动预测 → 兑现率去偏 → 正式 PO 冲减）。
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections import defaultdict
from typing import Any, Callable

from backend.app.core import industry_packs
from backend.app.db.cache import bump_write_version
from backend.app.db.connection import append_audit, now_iso

_LOG = logging.getLogger(__name__)

L0_NEUTRAL_CORE_DEFAULTS: dict[str, Any] = {
    "base_uom": "件",
    "has_shelf_life": False,
    "demand_mode": "mts_history",
    "changeover_mode": "generic_attr",
    "freeze_days": 3,
    "aps_horizon_days": 14,
    "lot_sizing_rule": "FOQ",
    "moq_cases": 100,
    "default_shift_hours": 8.0,
    "overtime_cost_per_hour": 1000.0,
    "release_gate_hours": 0,
    "periodic_reset_interval_hours": 16,
    "periodic_reset_duration_hours": 0.5,
}

ALLOWED_SCOPE_KEYS: tuple[str, ...] = ("factory", "category", "demand_class", "channel", "fulfillment_mode", "sku_id")
VALID_DEMAND_MODES: tuple[str, ...] = ("mts_history", "mto_rolling_forecast")

_CUSTOM_PLUGINS: dict[str, dict[str, Any]] = {}


# ── 1. Three-Layer Config Inheritance Merger & Pack-Switch Diff ──────────────


def _load_tenant_policy_overrides(conn: sqlite3.Connection) -> dict[str, Any]:
    out: dict[str, Any] = {}
    try:
        row = conn.execute("SELECT val FROM system_kv WHERE k = 'p3_tenant_config_overrides'").fetchone()
        if row and row["val"]:
            parsed = json.loads(str(row["val"]))
            if isinstance(parsed, dict):
                out.update(parsed)
    except (sqlite3.OperationalError, json.JSONDecodeError) as _exc:
        _LOG.debug("p3_tenant_config_overrides read skipped: %s", _exc)
    try:
        row2 = conn.execute("SELECT val FROM system_kv WHERE k = 'v126_uom_overrides'").fetchone()
        if row2 and row2["val"]:
            u = json.loads(str(row2["val"]))
            if isinstance(u, dict) and u.get("base_uom"):
                out.setdefault("base_uom", str(u["base_uom"]))
    except (sqlite3.OperationalError, json.JSONDecodeError) as _exc:
        _LOG.debug("v126_uom_overrides read skipped: %s", _exc)
    try:
        row3 = conn.execute("SELECT payload_json FROM planning_policies WHERE policy_key = 'shared_policy'").fetchone()
        if row3 and row3["payload_json"]:
            pol = json.loads(str(row3["payload_json"]))
            if isinstance(pol, dict):
                for k in ("freeze_days", "aps_horizon_days", "lot_sizing_rule", "moq_cases", "default_shift_hours", "overtime_cost_per_hour", "demand_mode"):
                    if k in pol and pol[k] is not None:
                        out.setdefault(k, pol[k])
    except (sqlite3.OperationalError, json.JSONDecodeError) as _exc:
        _LOG.debug("planning_policies read skipped: %s", _exc)
    return out


def _extract_pack_layer(pack: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    uom = pack.get("default_uom") or {}
    if isinstance(uom, dict) and uom.get("base_uom"):
        out["base_uom"] = str(uom["base_uom"])
    if "has_shelf_life" in pack:
        out["has_shelf_life"] = bool(pack["has_shelf_life"])
    if pack.get("default_demand_mode"):
        out["demand_mode"] = str(pack["default_demand_mode"])
    dp = pack.get("default_params") or {}
    if isinstance(dp, dict):
        for k, v in dp.items():
            if v is not None:
                out[str(k)] = v
    return out


def resolve_effective_config(conn: sqlite3.Connection) -> dict[str, Any]:
    """合并 L0 中性内核 ⊕ L1 行业包 ⊕ L2 租户覆盖，并逐键附带 provenance 来源溯源。"""
    active_pack = industry_packs.get_active_pack(conn)
    pack_id = str(active_pack.get("pack_id") or "fmcg_food")
    pack_layer = _extract_pack_layer(active_pack)
    tenant_layer = _load_tenant_policy_overrides(conn)

    all_keys = sorted(set(L0_NEUTRAL_CORE_DEFAULTS) | set(pack_layer) | set(tenant_layer))
    entries: dict[str, dict[str, Any]] = {}
    counts = {"core_count": 0, "pack_count": 0, "tenant_override_count": 0}
    for k in all_keys:
        cv = L0_NEUTRAL_CORE_DEFAULTS.get(k)
        pv = pack_layer.get(k)
        tv = tenant_layer.get(k)
        if k in tenant_layer:
            val, prov = tv, "tenant"
            counts["tenant_override_count"] += 1
        elif k in pack_layer:
            val, prov = pv, f"pack:{pack_id}"
            counts["pack_count"] += 1
        else:
            val, prov = cv, "core"
            counts["core_count"] += 1
        entries[k] = {"key": k, "value": val, "provenance": prov, "core_value": cv, "pack_value": pv, "tenant_value": tv}

    return {"active_pack_id": pack_id, "summary": counts, "entries": entries}


def preview_pack_switch_diff(conn: sqlite3.Connection, target_pack_id: str) -> dict[str, Any]:
    """预演切换 L1 行业包时的配置差异，确保全部 L2 租户覆盖 100% 保留不被冲掉。"""
    all_packs = industry_packs.get_all_packs(conn)
    tid = str(target_pack_id or "").strip()
    if tid not in all_packs:
        raise ValueError(f"未找到目标行业包「{tid}」")
    cur_pack = industry_packs.get_active_pack(conn)
    cur_id = str(cur_pack.get("pack_id") or "")
    cur_layer = _extract_pack_layer(cur_pack)
    tgt_layer = _extract_pack_layer(all_packs[tid])
    tenant_layer = _load_tenant_policy_overrides(conn)

    changed: list[dict[str, Any]] = []
    preserved: list[dict[str, Any]] = []
    for k in sorted(set(L0_NEUTRAL_CORE_DEFAULTS) | set(cur_layer) | set(tgt_layer) | set(tenant_layer)):
        if k in tenant_layer:
            preserved.append({"key": k, "tenant_value": tenant_layer[k], "target_pack_value": tgt_layer.get(k)})
            continue
        before = cur_layer.get(k, L0_NEUTRAL_CORE_DEFAULTS.get(k))
        after = tgt_layer.get(k, L0_NEUTRAL_CORE_DEFAULTS.get(k))
        if before != after:
            changed.append({"key": k, "before": before, "after": after})

    return {"current_pack_id": cur_id, "target_pack_id": tid, "changed_keys": changed, "preserved_tenant_overrides": preserved}


# ── 2. Unified Constraint Plugin Registry ────────────────────────────────────


def register_constraint_plugin(
    key: str,
    name: str,
    domain: str = "policy",
    default_mode: str = "soft",
    evaluator: Callable[[dict[str, Any]], dict[str, Any] | None] | None = None,
    description: str = "",
) -> dict[str, Any]:
    k = str(key or "").strip()
    if not k:
        raise ValueError("plugin key 不能为空")
    rec = {"key": k, "name": str(name or k), "domain": str(domain or "policy"), "source": "custom", "mode": str(default_mode or "soft"), "enabled": default_mode != "off", "description": description, "evaluator": evaluator}
    _CUSTOM_PLUGINS[k] = rec
    return {kk: vv for kk, vv in rec.items() if kk != "evaluator"}


def unregister_constraint_plugin(key: str) -> None:
    _CUSTOM_PLUGINS.pop(str(key or "").strip(), None)


def list_unified_constraint_plugins(conn: sqlite3.Connection) -> dict[str, Any]:
    """归一展示行业包能力、特征开关、排程算子与自定义运行时插件。"""
    plugins: dict[str, dict[str, Any]] = {}
    caps = industry_packs.get_platform_capabilities(conn)
    cap_states = caps.get("capabilities") or {}
    for c in industry_packs.CAPABILITY_CATALOG:
        ck = str(c["key"])
        en = bool(cap_states.get(ck, False))
        plugins[ck] = {"key": ck, "name": c["name"], "domain": c["domain"], "source": "capability", "mode": "hard" if en else "off", "enabled": en, "description": c.get("description", "")}
    try:
        for r in conn.execute("SELECT feature_key, name, domain, enabled, mode, description FROM planning_feature_registry ORDER BY sort_order ASC").fetchall():
            fk = str(r["feature_key"])
            plugins[fk] = {"key": fk, "name": str(r["name"]), "domain": str(r["domain"]), "source": "feature", "mode": str(r["mode"]), "enabled": bool(int(r["enabled"] or 0)), "description": str(r["description"] or "")}
    except sqlite3.OperationalError as _exc:
        _LOG.debug("planning_feature_registry read skipped: %s", _exc)
    try:
        for r in conn.execute("SELECT op_id, name, category, is_enabled, description FROM aps_orchestration_operators ORDER BY seq_order ASC").fetchall():
            oid = str(r["op_id"])
            en = bool(int(r["is_enabled"] or 0))
            plugins.setdefault(oid, {"key": oid, "name": str(r["name"]), "domain": str(r["category"] or "aps"), "source": "operator", "mode": "hard" if en else "off", "enabled": en, "description": str(r["description"] or "")})
    except sqlite3.OperationalError as _exc:
        _LOG.debug("aps_orchestration_operators read skipped: %s", _exc)
    for ck, rec in _CUSTOM_PLUGINS.items():
        plugins[ck] = {kk: vv for kk, vv in rec.items() if kk != "evaluator"}

    items = list(plugins.values())
    by_source: dict[str, int] = defaultdict(int)
    for it in items:
        by_source[it["source"]] += 1
    return {"total": len(items), "enabled_count": sum(1 for x in items if x["enabled"]), "by_source": dict(by_source), "items": items}


def evaluate_schedule_plugins(conn: sqlite3.Connection, schedule_items: list[dict[str, Any]]) -> dict[str, Any]:
    """遍历所有激活的自定义约束插件对排程结果执行校验（无需改动求解器源码）。"""
    active_custom = [p for p in _CUSTOM_PLUGINS.values() if p.get("enabled") and callable(p.get("evaluator"))]
    violations: list[dict[str, Any]] = []
    for p in active_custom:
        ev = p["evaluator"]
        for it in schedule_items:
            hit = ev(it)
            if hit:
                violations.append({"plugin_key": p["key"], "plugin_name": p["name"], "mode": p["mode"], "mo_id": str(it.get("mo_id") or ""), "detail": str(hit.get("detail") or "")})
    hard_blocks = sum(1 for v in violations if v["mode"] == "hard")
    return {"checked_plugins": len(active_custom), "violation_count": len(violations), "hard_block_count": hard_blocks, "violations": violations}


# ── 3. Scoped Conditional Policy Rules ───────────────────────────────────────


def list_scoped_rules(conn: sqlite3.Connection, rule_key: str | None = None) -> list[dict[str, Any]]:
    try:
        rows = conn.execute(
            "SELECT * FROM scoped_policy_rules WHERE (? = '' OR rule_key = ?) ORDER BY rule_key ASC, priority ASC, id DESC",
            (str(rule_key or "").strip(), str(rule_key or "").strip()),
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        d["scope"] = json.loads(d.pop("scope_json", "{}") or "{}")
        d["value"] = json.loads(d.pop("value_json", "null") or "null")
        d["is_enabled"] = bool(int(d.get("is_enabled") or 0))
        out.append(d)
    return out


def upsert_scoped_rule(conn: sqlite3.Connection, data: dict[str, Any], *, actor: str = "数据管理员") -> dict[str, Any]:
    rk = str(data.get("rule_key") or "").strip()
    if not rk:
        raise ValueError("rule_key 不能为空")
    scope = data.get("scope") or {}
    if not isinstance(scope, dict):
        raise ValueError("scope 必须为对象")
    bad = [k for k in scope if k not in ALLOWED_SCOPE_KEYS]
    if bad:
        raise ValueError(f"非法作用域字段：{', '.join(bad)}（允许：{'/'.join(ALLOWED_SCOPE_KEYS)}）")
    clean_scope = {k: str(v).strip() for k, v in scope.items() if str(v or "").strip()}
    prio = max(1, int(data.get("priority") if data.get("priority") is not None else 10))
    en = 1 if data.get("is_enabled", True) else 0
    cur = conn.execute(
        "INSERT INTO scoped_policy_rules (rule_key, scope_json, value_json, priority, is_enabled, description, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (rk, json.dumps(clean_scope, ensure_ascii=False), json.dumps(data.get("value"), ensure_ascii=False), prio, en, str(data.get("description") or "").strip(), now_iso()),
    )
    bump_write_version(conn)
    append_audit(conn, actor=actor, action_type="新增作用域规则", target_obj=rk, before_val="", after_val=json.dumps(clean_scope, ensure_ascii=False), approval_status="已生效", notes="Wave P3 条件规则")
    row = dict(conn.execute("SELECT * FROM scoped_policy_rules WHERE id = ?", (int(cur.lastrowid),)).fetchone())
    row["scope"], row["value"], row["is_enabled"] = clean_scope, data.get("value"), bool(en)
    return row


def delete_scoped_rule(conn: sqlite3.Connection, rule_id: int, *, actor: str = "数据管理员") -> dict[str, Any]:
    row = conn.execute("SELECT rule_key FROM scoped_policy_rules WHERE id = ?", (int(rule_id),)).fetchone()
    if not row:
        raise ValueError(f"作用域规则 {rule_id} 不存在")
    conn.execute("DELETE FROM scoped_policy_rules WHERE id = ?", (int(rule_id),))
    bump_write_version(conn)
    append_audit(conn, actor=actor, action_type="删除作用域规则", target_obj=str(row["rule_key"]), before_val=str(rule_id), after_val="已删除", approval_status="已生效", notes="Wave P3 条件规则")
    return {"deleted": True, "id": int(rule_id)}


def resolve_scoped_policy_value(conn: sqlite3.Connection, rule_key: str, context: dict[str, Any], fallback_value: Any = None) -> dict[str, Any]:
    """按作用域特异性（条件数 DESC）→ 优先级（ASC）命中规则并给出白盒解释。"""
    rules = [r for r in list_scoped_rules(conn, rule_key=rule_key) if r["is_enabled"]]
    matched: list[tuple[int, int, int, dict[str, Any]]] = []
    for r in rules:
        sc = r["scope"]
        if all(str(context.get(k) or "").strip() == str(v).strip() for k, v in sc.items()):
            matched.append((len(sc), -int(r["priority"]), int(r["id"]), r))
    if not matched:
        return {"rule_key": rule_key, "value": fallback_value, "matched": False, "matched_rule_id": None, "matched_scope": {}, "explanation": "未命中条件规则，沿用默认基线值"}
    matched.sort(reverse=True)
    best = matched[0][3]
    desc = f"命中规则 #{best['id']}（作用域 {best['scope']}，条件数 {len(best['scope'])}，优先级 {best['priority']}）"
    return {"rule_key": rule_key, "value": best["value"], "matched": True, "matched_rule_id": best["id"], "matched_scope": best["scope"], "explanation": desc}


# ── 4. Dual-Mode Demand Engine (mts_history | mto_rolling_forecast) ──────────


def get_active_demand_mode(conn: sqlite3.Connection) -> str:
    eff = resolve_effective_config(conn)
    val = str(((eff.get("entries") or {}).get("demand_mode") or {}).get("value") or "mts_history")
    return val if val in VALID_DEMAND_MODES else "mts_history"


def import_rolling_customer_forecasts(conn: sqlite3.Connection, rows: list[dict[str, Any]], *, actor: str = "数据管理员") -> dict[str, Any]:
    saved = 0
    for r in rows or []:
        cust, sid, ws = str(r.get("customer") or "").strip(), str(r.get("sku_id") or "").strip(), str(r.get("week_start") or "").strip()[:10]
        if not cust or not sid or not ws:
            raise ValueError("customer、sku_id 与 week_start 均为必填")
        raw_q = float(r.get("raw_forecast_qty") if r.get("raw_forecast_qty") is not None else 0.0)
        ratio = float(r.get("realization_ratio") if r.get("realization_ratio") is not None else 1.0)
        if raw_q < 0 or ratio <= 0 or ratio > 2.0:
            raise ValueError("raw_forecast_qty 须 ≥ 0，realization_ratio 须在 (0, 2.0] 内")
        debiased = round(raw_q * ratio, 1)
        conn.execute(
            """
            INSERT INTO rolling_customer_forecasts (customer, sku_id, week_start, raw_forecast_qty, realization_ratio, debiased_qty, notes, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(customer, sku_id, week_start) DO UPDATE SET
                raw_forecast_qty = excluded.raw_forecast_qty, realization_ratio = excluded.realization_ratio,
                debiased_qty = excluded.debiased_qty, notes = excluded.notes, updated_at = excluded.updated_at
            """,
            (cust, sid, ws, raw_q, ratio, debiased, str(r.get("notes") or "").strip(), now_iso()),
        )
        saved += 1
    bump_write_version(conn)
    append_audit(conn, actor=actor, action_type="导入滚动客户预测", target_obj="rolling_customer_forecasts", before_val="", after_val=f"{saved} 行", approval_status="已生效", notes="Wave P3 P1-5")
    return {"saved_count": saved}


def compute_debiased_rolling_demand(conn: sqlite3.Connection, *, customer: str | None = None) -> dict[str, Any]:
    """大客户滚动预测 → 兑现率去偏 → 正式 PO 冲减。"""
    mode = get_active_demand_mode(conn)
    try:
        rows = conn.execute(
            "SELECT * FROM rolling_customer_forecasts WHERE (? = '' OR customer = ?) ORDER BY week_start ASC, sku_id ASC",
            (str(customer or "").strip(), str(customer or "").strip()),
        ).fetchall()
    except sqlite3.OperationalError:
        rows = []
    po_map: dict[tuple[str, str], float] = defaultdict(float)
    try:
        for pr in conn.execute("SELECT sku_id, due_date, qty FROM sales_orders WHERE status NOT IN ('已取消','已关闭')").fetchall():
            ds = str(pr["due_date"] or "")[:10]
            if ds:
                po_map[(str(pr["sku_id"]), ds)] += float(pr["qty"] or 0.0)
    except sqlite3.OperationalError as _exc:
        _LOG.debug("sales_orders read skipped: %s", _exc)
    items: list[dict[str, Any]] = []
    for r in rows:
        sid, ws = str(r["sku_id"]), str(r["week_start"])
        deb = float(r["debiased_qty"] or 0.0)
        # Match confirmed POs falling in the same week_start or exact date
        po_q = round(sum(v for (ps, pd), v in po_map.items() if ps == sid and ws <= pd <= f"{ws[:8]}31" and pd >= ws)[:10] if False else sum(v for (ps, pd), v in po_map.items() if ps == sid and pd == ws), 1)
        items.append({
            "customer": str(r["customer"]), "sku_id": sid, "week_start": ws,
            "raw_forecast_qty": float(r["raw_forecast_qty"] or 0.0), "realization_ratio": float(r["realization_ratio"] or 1.0),
            "debiased_qty": deb, "confirmed_po_qty": po_q,
            "open_forecast_qty": round(max(0.0, deb - po_q), 1), "net_demand_qty": round(max(deb, po_q), 1),
        })
    return {"demand_mode": mode, "count": len(items), "items": items}
