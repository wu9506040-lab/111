"""
v12.7 缺货保供与客户/渠道配额服务（Allocation Engine）
- 复用已有 shortage_allocations 表，提供按全局("*")或指定 SKU 的渠道优先级与保供比例配置
- 支持缺货场景按优先级+比例分货试算（simulate_shortage_allocation）
- 被 order_feasibility.py（ATP 交期答复）在 cap_allocation 开启时实时调用
"""
from __future__ import annotations

import sqlite3
from typing import Any

from backend.app.core.industry_packs import is_capability_enabled
from backend.app.db.cache import bump_write_version
from backend.app.db.connection import append_audit, now_iso


def _ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS shortage_allocations (
            sku_id TEXT NOT NULL,
            channel_name TEXT NOT NULL,
            priority_rank INTEGER NOT NULL DEFAULT 1,
            share_pct REAL NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (sku_id, channel_name)
        )
        """
    )


def ensure_allocation_rules_seeded(conn: sqlite3.Connection) -> None:
    """若 shortage_allocations 为空，根据现有 channels 表动态预置一套通用全局默认配额（总和 100%）。"""
    _ensure_table(conn)
    cnt = conn.execute("SELECT COUNT(*) FROM shortage_allocations").fetchone()[0]
    if cnt > 0:
        return
    channels = [
        str(r["channel_name"])
        for r in conn.execute("SELECT channel_name FROM channels ORDER BY rowid ASC").fetchall()
        if r["channel_name"]
    ]
    if not channels:
        channels = ["KA大客户", "电商直营", "区域经销", "其他渠道"]
    weights = [40.0, 30.0, 20.0, 10.0]
    n = len(channels)
    if n <= len(weights):
        raw = weights[:n]
        total = sum(raw)
        shares = [round(w * 100.0 / total, 1) for w in raw]
    else:
        base = round(100.0 / n, 1)
        shares = [base] * n
    # 保证总和精确为 100.0
    diff = round(100.0 - sum(shares), 1)
    shares[0] = round(shares[0] + diff, 1)
    ts = now_iso()
    for idx, (ch, pct) in enumerate(zip(channels, shares), start=1):
        conn.execute(
            "INSERT OR REPLACE INTO shortage_allocations (sku_id, channel_name, priority_rank, share_pct, updated_at) "
            "VALUES (?, ?, ?, ?, ?)",
            ("*", ch, idx, pct, ts),
        )


def list_allocation_rules(conn: sqlite3.Connection, *, sku_id: str | None = None) -> dict[str, Any]:
    ensure_allocation_rules_seeded(conn)
    enabled = is_capability_enabled(conn, "cap_allocation")
    target_sku = (sku_id or "*").strip() or "*"

    rows = [
        dict(r)
        for r in conn.execute(
            "SELECT sku_id, channel_name, priority_rank, share_pct, updated_at "
            "FROM shortage_allocations WHERE sku_id = ? ORDER BY priority_rank ASC, share_pct DESC",
            (target_sku,),
        ).fetchall()
    ]
    is_inherited = False
    if not rows and target_sku != "*":
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT sku_id, channel_name, priority_rank, share_pct, updated_at "
                "FROM shortage_allocations WHERE sku_id = '*' ORDER BY priority_rank ASC, share_pct DESC"
            ).fetchall()
        ]
        is_inherited = True

    all_channels = [
        str(r["channel_name"])
        for r in conn.execute("SELECT channel_name FROM channels ORDER BY rowid ASC").fetchall()
        if r["channel_name"]
    ]
    sku_overrides = [
        str(r["sku_id"])
        for r in conn.execute(
            "SELECT DISTINCT sku_id FROM shortage_allocations WHERE sku_id != '*' ORDER BY sku_id"
        ).fetchall()
    ]
    return {
        "enabled": enabled,
        "sku_id": target_sku,
        "is_inherited_global": is_inherited,
        "rules": rows,
        "total_share_pct": round(sum(float(r["share_pct"]) for r in rows), 1),
        "available_channels": all_channels,
        "sku_overrides": sku_overrides,
    }


def upsert_allocation_rules(
    conn: sqlite3.Connection,
    *,
    sku_id: str = "*",
    rules: list[dict[str, Any]],
    actor: str = "S&OP计划员",
) -> dict[str, Any]:
    ensure_allocation_rules_seeded(conn)
    target_sku = (sku_id or "*").strip() or "*"
    if not rules:
        raise ValueError("配额规则不能为空")

    cleaned: list[tuple[str, int, float]] = []
    seen: set[str] = set()
    for idx, item in enumerate(rules, start=1):
        ch = str(item.get("channel_name") or "").strip()
        if not ch or ch in seen:
            continue
        seen.add(ch)
        rank = max(1, int(item.get("priority_rank") or idx))
        pct = max(0.0, float(item.get("share_pct") or 0.0))
        cleaned.append((ch, rank, round(pct, 1)))

    if not cleaned:
        raise ValueError("未提供有效的渠道配额规则")
    total_pct = round(sum(x[2] for x in cleaned), 1)
    if abs(total_pct - 100.0) > 0.5:
        raise ValueError(f"各渠道配额比例之和必须为 100%（当前为 {total_pct}%）")

    ts = now_iso()
    conn.execute("DELETE FROM shortage_allocations WHERE sku_id = ?", (target_sku,))
    for ch, rank, pct in cleaned:
        conn.execute(
            "INSERT INTO shortage_allocations (sku_id, channel_name, priority_rank, share_pct, updated_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (target_sku, ch, rank, pct, ts),
        )

    bump_write_version(conn)
    append_audit(
        conn,
        actor=actor,
        action_type="更新缺货保供配额",
        target_obj=f"SKU={target_sku}",
        before_val="原配额策略",
        after_val=" / ".join(f"P{rk} {ch}:{pct}%" for ch, rk, pct in cleaned),
        approval_status="已生效",
        notes="v12.7 缺货配额 Allocation 规则更新",
    )
    return list_allocation_rules(conn, sku_id=target_sku)


def simulate_shortage_allocation(
    conn: sqlite3.Connection,
    *,
    sku_id: str,
    total_available_qty: float,
    channel_demands: dict[str, float] | None = None,
) -> dict[str, Any]:
    """
    缺货分货试算：
    1) 先按保供比例给各渠道分配受保护配额 min(demand, available * share_pct / 100)
    2) 若高占比渠道需求不足产生富余，将剩余可用量按 priority_rank 从高到低二次调剂
    """
    rule_data = list_allocation_rules(conn, sku_id=sku_id)
    rules = rule_data["rules"]
    avail = max(0.0, float(total_available_qty))

    # 若调用方未提供各渠道需求，则从 sales_orders 聚合或按 1.35 倍缺口模拟
    demands: dict[str, float] = {}
    if channel_demands:
        for k, v in channel_demands.items():
            demands[str(k)] = max(0.0, float(v or 0.0))
    else:
        rows = conn.execute(
            "SELECT channel, SUM(qty) AS q FROM sales_orders WHERE sku_id = ? GROUP BY channel",
            (sku_id,),
        ).fetchall()
        for r in rows:
            if r["channel"]:
                demands[str(r["channel"])] = float(r["q"] or 0.0)
        if not demands:
            # 用 1.35x 可用量构造典型紧产能缺货试算场景
            sim_total = max(1000.0, avail * 1.35)
            for r in rules:
                demands[str(r["channel_name"])] = round(sim_total * float(r["share_pct"]) / 100.0, 0)

    alloc_map: dict[str, float] = {str(r["channel_name"]): 0.0 for r in rules}
    remaining = avail

    # 第一轮：按受保护配额上限分配
    for r in rules:
        ch = str(r["channel_name"])
        cap = avail * float(r["share_pct"]) / 100.0
        dem = demands.get(ch, 0.0)
        give = min(dem, cap, remaining)
        alloc_map[ch] = round(give, 1)
        remaining = max(0.0, remaining - give)

    # 第二轮：将未用完的富余配额按优先级（priority_rank 升序）调剂给仍有缺口的渠道
    if remaining > 0.01:
        for r in rules:
            ch = str(r["channel_name"])
            unmet = max(0.0, demands.get(ch, 0.0) - alloc_map[ch])
            if unmet <= 0.01 or remaining <= 0.01:
                continue
            extra = min(unmet, remaining)
            alloc_map[ch] = round(alloc_map[ch] + extra, 1)
            remaining = max(0.0, remaining - extra)

    items = []
    total_demand = 0.0
    total_allocated = 0.0
    for r in rules:
        ch = str(r["channel_name"])
        dem = round(demands.get(ch, 0.0), 1)
        got = round(alloc_map.get(ch, 0.0), 1)
        unmet = round(max(0.0, dem - got), 1)
        protected_cap = round(avail * float(r["share_pct"]) / 100.0, 1)
        fill_pct = round(got * 100.0 / dem, 1) if dem > 0 else 100.0
        total_demand += dem
        total_allocated += got
        items.append(
            {
                "channel_name": ch,
                "priority_rank": int(r["priority_rank"]),
                "share_pct": float(r["share_pct"]),
                "protected_cap_qty": protected_cap,
                "demand_qty": dem,
                "allocated_qty": got,
                "unmet_qty": unmet,
                "fill_rate_pct": fill_pct,
                "status": "足额保障" if unmet <= 0.01 else ("按配额截断" if got >= protected_cap - 0.5 else "缺口受限"),
            }
        )

    return {
        "sku_id": sku_id,
        "enabled": rule_data["enabled"],
        "total_available_qty": round(avail, 1),
        "total_demand_qty": round(total_demand, 1),
        "total_allocated_qty": round(total_allocated, 1),
        "overall_fill_rate_pct": round(total_allocated * 100.0 / total_demand, 1) if total_demand > 0 else 100.0,
        "unallocated_surplus_qty": round(remaining, 1),
        "items": items,
    }


def get_channel_allocation_cap(
    conn: sqlite3.Connection,
    *,
    sku_id: str,
    channel_name: str,
    total_net_available: float,
) -> dict[str, Any]:
    """供 order_feasibility.py 调用：计算指定 SKU 在指定渠道下的配额承诺上限。"""
    enabled = is_capability_enabled(conn, "cap_allocation")
    if not enabled:
        return {
            "enabled": False,
            "channel": channel_name,
            "allocated_cap_qty": round(max(0.0, float(total_net_available)), 1),
            "capped": False,
        }
    rule_data = list_allocation_rules(conn, sku_id=sku_id)
    rules = rule_data["rules"]
    matched = None
    ch_norm = (channel_name or "").strip().lower()
    for r in rules:
        rn = str(r["channel_name"]).strip().lower()
        if rn == ch_norm or (ch_norm and (ch_norm in rn or rn in ch_norm)):
            matched = r
            break
    if not matched and rules:
        matched = rules[-1]

    share_pct = float(matched["share_pct"]) if matched else 100.0
    rank = int(matched["priority_rank"]) if matched else 99
    cap_qty = round(max(0.0, float(total_net_available)) * share_pct / 100.0, 1)
    return {
        "enabled": True,
        "channel": str(matched["channel_name"]) if matched else channel_name,
        "priority_rank": rank,
        "share_pct": share_pct,
        "allocated_cap_qty": cap_qty,
        "total_net_available": round(max(0.0, float(total_net_available)), 1),
        "borrow_suggestion": (
            f"当前渠道（P{rank}，配额 {share_pct:.0f}%）受保护配额上限为 {cap_qty:,.0f}；"
            f"如需超配额接单，可发起跨渠道配额借调审批。"
        ),
    }
