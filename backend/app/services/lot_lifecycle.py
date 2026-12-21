"""v12.6 通用批次生命周期（Lot）、完工放行门禁（Release Gate）与客户/渠道准入规则服务。

设计要点（完全行业无关，通过 Industry Pack 术语词典映射）：
- 食品快消：保质期 FEFO + 微生物 QA 放行 + 渠道允收期（如 KA ≥ 2/3、商超 ≥ 1/2、电商 ≥ 1/3）
- 医药美妆：GMP 批签发 + 效期 FEFO + 医院/药房效期准入
- 3C电子：老化测试/OQC 放行 + 潮敏件/电池库龄准入
- 流程化工：化验固化放行 + 批次活性期管理
"""

from __future__ import annotations

from datetime import date, timedelta
import sqlite3
from typing import Any
import uuid

from backend.app.core.industry_packs import get_platform_capabilities
from backend.app.db.connection import append_audit, now_iso


def ensure_lot_tables(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS inventory_lots (
            lot_id TEXT PRIMARY KEY,
            sku_id TEXT NOT NULL,
            warehouse_code TEXT NOT NULL,
            lot_no TEXT NOT NULL,
            mfg_date TEXT NOT NULL,
            expire_date TEXT NOT NULL,
            qty REAL NOT NULL DEFAULT 0,
            qc_status TEXT NOT NULL DEFAULT 'released',
            release_available_at TEXT NOT NULL DEFAULT '',
            source_mo TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS ix_inventory_lots_sku_wh ON inventory_lots(sku_id, warehouse_code, qc_status, expire_date)"
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS channel_eligibility_rules (
            rule_id TEXT PRIMARY KEY,
            channel_name TEXT NOT NULL UNIQUE,
            min_remaining_ratio REAL NOT NULL DEFAULT 0.333,
            hold_hours_default REAL NOT NULL DEFAULT 48.0,
            description TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT ''
        )
        """
    )

    # 幂等初始化默认渠道准入规则
    rc = int(conn.execute("SELECT COUNT(*) FROM channel_eligibility_rules").fetchone()[0])
    if rc == 0:
        ts = now_iso()
        defaults = [
            ("ELIG-KA", "重点KA/会员店", 0.667, 48.0, "要求剩余生命周期 >= 2/3（如大型会员制商超）", ts),
            ("ELIG-RT", "现代商超", 0.500, 36.0, "要求剩余生命周期 >= 1/2（如全国连锁商超）", ts),
            ("ELIG-EC", "线上电商", 0.333, 24.0, "要求剩余生命周期 >= 1/3（支持快周转消化）", ts),
            ("ELIG-GEN", "通用工业/直供", 0.000, 12.0, "无强制效期门槛，放行即可发运", ts),
        ]
        conn.executemany(
            """
            INSERT OR IGNORE INTO channel_eligibility_rules
            (rule_id, channel_name, min_remaining_ratio, hold_hours_default, description, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            defaults,
        )


def _as_of_date(conn: sqlite3.Connection) -> date:
    try:
        row = conn.execute("SELECT as_of_date FROM enterprise_config WHERE id = 1").fetchone()
        if row and row["as_of_date"]:
            return date.fromisoformat(str(row["as_of_date"])[:10])
    except Exception:
        pass
    return date.today()


def ensure_lots_seeded(conn: sqlite3.Connection) -> None:
    """若批次表为空，基于现有 warehouse_sku_stock 确定性拆分为新鲜/常规/临期/待放行批次（总数量守恒）。"""
    ensure_lot_tables(conn)
    cnt = int(conn.execute("SELECT COUNT(*) FROM inventory_lots").fetchone()[0])
    if cnt > 0:
        return

    # 确保 warehouse_sku_stock 已存在
    has_ws = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='warehouse_sku_stock'").fetchone()
    if not has_ws:
        return

    as_of = _as_of_date(conn)
    ts = now_iso()
    sku_life = {
        str(r["sku_id"]): max(30, int(r["shelf_life_days"] or 180))
        for r in conn.execute("SELECT sku_id, shelf_life_days FROM skus").fetchall()
    }
    rows = conn.execute(
        "SELECT sku_id, warehouse_code, on_hand, min_shelf_life_days, total_shelf_life_days FROM warehouse_sku_stock WHERE on_hand > 0 ORDER BY sku_id, warehouse_code"
    ).fetchall()

    inserts: list[tuple[Any, ...]] = []
    for idx, r in enumerate(rows):
        sid = str(r["sku_id"])
        wcode = str(r["warehouse_code"])
        on_hand = float(r["on_hand"] or 0.0)
        exp_q = min(on_hand, (float(r["on_hand"] or 0.0) * 0.15 if float(r["min_shelf_life_days"] or 90) < float(r["total_shelf_life_days"] or 180) * 0.45 else 0.0))
        life = sku_life.get(sid, 180)
        rem = max(0.0, on_hand - exp_q)

        # 约 10%（每 3 条取 1 条）模拟刚完工入库尚在放行门禁（qc_hold）的新批次
        qa_q = round(rem * 0.12, 0) if (idx % 3 == 0 and rem >= 80) else 0.0
        fresh_q = round((rem - qa_q) * 0.65, 0)
        mid_q = round(max(0.0, rem - qa_q - fresh_q), 0)

        if qa_q > 0:
            mfg = as_of - timedelta(days=1)
            exp = mfg + timedelta(days=life)
            inserts.append((
                f"LOT-{sid}-{wcode}-QA",
                sid,
                wcode,
                f"B{mfg.strftime('%Y%m%d')}-Q",
                mfg.isoformat(),
                exp.isoformat(),
                qa_q,
                "qc_hold",
                (as_of + timedelta(days=2)).isoformat(),
                f"MO-NEW-{idx + 1:03d}",
                ts,
            ))
        if fresh_q > 0:
            mfg = as_of - timedelta(days=max(5, int(life * 0.12)))
            exp = mfg + timedelta(days=life)
            inserts.append((
                f"LOT-{sid}-{wcode}-A",
                sid,
                wcode,
                f"B{mfg.strftime('%Y%m%d')}-A",
                mfg.isoformat(),
                exp.isoformat(),
                fresh_q,
                "released",
                as_of.isoformat(),
                "",
                ts,
            ))
        if mid_q > 0:
            mfg = as_of - timedelta(days=max(15, int(life * 0.42)))
            exp = mfg + timedelta(days=life)
            inserts.append((
                f"LOT-{sid}-{wcode}-B",
                sid,
                wcode,
                f"B{mfg.strftime('%Y%m%d')}-B",
                mfg.isoformat(),
                exp.isoformat(),
                mid_q,
                "released",
                as_of.isoformat(),
                "",
                ts,
            ))
        if exp_q > 0:
            mfg = as_of - timedelta(days=max(20, int(life * 0.78)))
            exp = mfg + timedelta(days=life)
            inserts.append((
                f"LOT-{sid}-{wcode}-C",
                sid,
                wcode,
                f"B{mfg.strftime('%Y%m%d')}-C",
                mfg.isoformat(),
                exp.isoformat(),
                exp_q,
                "released",
                as_of.isoformat(),
                "",
                ts,
            ))

    if inserts:
        conn.executemany(
            """
            INSERT OR IGNORE INTO inventory_lots
            (lot_id, sku_id, warehouse_code, lot_no, mfg_date, expire_date, qty, qc_status, release_available_at, source_mo, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            inserts,
        )


def get_qa_hold_qty_map(conn: sqlite3.Connection, sku_id: str | None = None) -> dict[str, float]:
    """返回各 SKU 当前处于放行门禁（qc_hold）尚未可发的库存数量。"""
    ensure_lots_seeded(conn)
    if sku_id:
        rows = conn.execute(
            "SELECT sku_id, COALESCE(SUM(qty), 0) AS q FROM inventory_lots WHERE qc_status = 'qc_hold' AND sku_id = ? GROUP BY sku_id",
            (sku_id,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT sku_id, COALESCE(SUM(qty), 0) AS q FROM inventory_lots WHERE qc_status = 'qc_hold' GROUP BY sku_id"
        ).fetchall()
    return {str(r["sku_id"]): float(r["q"] or 0.0) for r in rows}


def get_lot_lifecycle_overview(
    conn: sqlite3.Connection,
    *,
    warehouse: str = "all",
    sku_id: str | None = None,
    qc_status: str = "all",
    limit: int = 80,
) -> dict[str, Any]:
    ensure_lots_seeded(conn)
    as_of = _as_of_date(conn)
    pack = get_platform_capabilities(conn)

    sku_map = {
        str(r["sku_id"]): {"sku_name": str(r["sku_name"]), "category": str(r["category"] or ""), "shelf_life_days": max(30, int(r["shelf_life_days"] or 180))}
        for r in conn.execute("SELECT sku_id, sku_name, category, shelf_life_days FROM skus").fetchall()
    }
    wh_map = {}
    if conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='warehouses'").fetchone():
        wh_map = {
            str(r["warehouse_code"]): str(r["warehouse_name"])
            for r in conn.execute("SELECT warehouse_code, warehouse_name FROM warehouses").fetchall()
        }

    rules = [
        dict(r)
        for r in conn.execute("SELECT * FROM channel_eligibility_rules ORDER BY min_remaining_ratio DESC").fetchall()
    ]

    clauses = ["qty > 0"]
    params: list[Any] = []
    if warehouse and warehouse != "all":
        clauses.append("warehouse_code = ?")
        params.append(warehouse)
    if sku_id:
        clauses.append("sku_id = ?")
        params.append(sku_id)
    if qc_status and qc_status != "all":
        clauses.append("qc_status = ?")
        params.append(qc_status)

    where_sql = " AND ".join(clauses)
    rows = conn.execute(
        f"SELECT * FROM inventory_lots WHERE {where_sql} ORDER BY CASE WHEN qc_status='qc_hold' THEN 0 ELSE 1 END, expire_date ASC LIMIT ?",
        (*params, max(1, min(300, limit))),
    ).fetchall()

    items: list[dict[str, Any]] = []
    total_released_qty = 0.0
    total_qa_hold_qty = 0.0
    total_near_expiry_qty = 0.0

    for r in rows:
        sid = str(r["sku_id"])
        sinfo = sku_map.get(sid, {"sku_name": sid, "category": "", "shelf_life_days": 180})
        exp_dt = date.fromisoformat(str(r["expire_date"])[:10])
        rem_days = (exp_dt - as_of).days
        life = sinfo["shelf_life_days"]
        rem_ratio = round(max(0.0, min(1.0, rem_days / max(1, life))), 3)
        qty = float(r["qty"] or 0.0)
        qst = str(r["qc_status"])

        if qst == "qc_hold":
            total_qa_hold_qty += qty
        else:
            total_released_qty += qty
        if rem_ratio < 0.333:
            total_near_expiry_qty += qty

        eligible_channels = [
            str(rule["channel_name"])
            for rule in rules
            if qst == "released" and rem_ratio >= float(rule["min_remaining_ratio"] or 0.0)
        ]
        items.append(
            {
                "lot_id": str(r["lot_id"]),
                "lot_no": str(r["lot_no"]),
                "sku_id": sid,
                "sku_name": sinfo["sku_name"],
                "category": sinfo["category"],
                "warehouse_code": str(r["warehouse_code"]),
                "warehouse_name": wh_map.get(str(r["warehouse_code"]), str(r["warehouse_code"])),
                "mfg_date": str(r["mfg_date"]),
                "expire_date": str(r["expire_date"]),
                "remaining_days": rem_days,
                "remaining_ratio": rem_ratio,
                "remaining_pct": round(rem_ratio * 100, 1),
                "qty": round(qty, 0),
                "qc_status": qst,
                "release_available_at": str(r["release_available_at"] or ""),
                "eligible_channels": eligible_channels,
                "risk_level": "hold" if qst == "qc_hold" else ("risk" if rem_ratio < 0.333 else ("warn" if rem_ratio < 0.5 else "ok")),
            }
        )

    return {
        "enabled": bool(pack["capabilities"].get("cap_lot_lifecycle") or pack["capabilities"].get("cap_release_gate")),
        "release_gate_label": pack["terminology"].get("release_gate", "完工放行门禁"),
        "lot_lifecycle_label": pack["terminology"].get("lot_lifecycle", "批次生命周期"),
        "summary": {
            "total_lots": len(items),
            "released_qty": round(total_released_qty, 0),
            "qa_hold_qty": round(total_qa_hold_qty, 0),
            "qa_hold_lots": sum(1 for x in items if x["qc_status"] == "qc_hold"),
            "near_expiry_qty": round(total_near_expiry_qty, 0),
        },
        "eligibility_rules": rules,
        "lots": items,
    }


def release_qa_lot(conn: sqlite3.Connection, *, lot_id: str, actor: str = "质量放行员") -> dict[str, Any]:
    ensure_lots_seeded(conn)
    row = conn.execute("SELECT * FROM inventory_lots WHERE lot_id = ?", (lot_id,)).fetchone()
    if row is None:
        raise ValueError(f"未找到批次：{lot_id}")
    if str(row["qc_status"]) == "released":
        return {"lot_id": lot_id, "qc_status": "released", "unlocked_qty": 0.0, "message": "该批次已放行，无需重复操作"}

    ts = now_iso()
    conn.execute(
        "UPDATE inventory_lots SET qc_status = 'released', release_available_at = ?, updated_at = ? WHERE lot_id = ?",
        (ts[:10], ts, lot_id),
    )
    qty = float(row["qty"] or 0.0)
    append_audit(
        conn,
        actor=actor,
        action_type="批次放行解锁",
        target_obj=f"{row['sku_id']} / {row['lot_no']}",
        before_val=f"qc_hold ({qty:,.0f})",
        after_val=f"released ({qty:,.0f})",
        approval_status="已生效",
        notes=f"放行门禁通过，已解锁 {qty:,.0f} 进入可承诺库存（ATP）",
    )
    return {
        "lot_id": lot_id,
        "lot_no": str(row["lot_no"]),
        "sku_id": str(row["sku_id"]),
        "qc_status": "released",
        "unlocked_qty": round(qty, 0),
        "message": f"批次 {row['lot_no']} 已放行，解锁 {qty:,.0f} 进入可发 ATP",
    }


def update_eligibility_rule(
    conn: sqlite3.Connection,
    *,
    channel_name: str,
    min_remaining_ratio: float,
    hold_hours_default: float = 48.0,
    description: str = "",
    actor: str = "计划管理员",
) -> dict[str, Any]:
    ensure_lot_tables(conn)
    ratio = max(0.0, min(0.95, float(min_remaining_ratio)))
    hold_h = max(0.0, min(720.0, float(hold_hours_default)))
    ts = now_iso()
    existing = conn.execute("SELECT rule_id FROM channel_eligibility_rules WHERE channel_name = ?", (channel_name,)).fetchone()
    if existing:
        conn.execute(
            """
            UPDATE channel_eligibility_rules
            SET min_remaining_ratio = ?, hold_hours_default = ?, description = ?, updated_at = ?
            WHERE channel_name = ?
            """,
            (ratio, hold_h, description, ts, channel_name),
        )
        rid = str(existing["rule_id"])
    else:
        rid = f"ELIG-{uuid.uuid4().hex[:6].upper()}"
        conn.execute(
            """
            INSERT INTO channel_eligibility_rules
            (rule_id, channel_name, min_remaining_ratio, hold_hours_default, description, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (rid, channel_name, ratio, hold_h, description, ts),
        )
    append_audit(
        conn,
        actor=actor,
        action_type="更新渠道准入规则",
        target_obj=channel_name,
        before_val="",
        after_val=f"剩余寿命>={round(ratio * 100, 1)}% · 放行门禁 {hold_h:.0f}h",
        approval_status="已生效",
        notes=description,
    )
    return {"rule_id": rid, "channel_name": channel_name, "min_remaining_ratio": ratio, "hold_hours_default": hold_h}
