"""V3.0 企业三速时钟防抖与实单冲减核心引擎（慢时钟策略防抖 + 中时钟实单冲减 + 快时钟冻结/熔断）。"""

from __future__ import annotations

import logging
import math
_LOG = logging.getLogger(__name__)
import sqlite3
from typing import Any

from backend.app.db.adapter import safe_execute_optional

DEFAULT_DEADBAND_PCT = 15.0
DEFAULT_FREEZE_DAYS = 3
DEFAULT_RECON_THRESHOLD_PCT = 0.5


def get_clock_policies(conn: sqlite3.Connection) -> dict[str, Any]:
    """统一从治理中心读取三速时钟与熔断参数（无记录时返回标准默认值）。"""
    deadband_pct = DEFAULT_DEADBAND_PCT
    freeze_days = DEFAULT_FREEZE_DAYS
    shadow_mode = False
    recon_breaker_enabled = True

    cur = safe_execute_optional(conn, "SELECT policy_key, value_num FROM gov_policies")
    if cur is not None:
        for r in cur.fetchall():
            k = str(r["policy_key"])
            v = r["value_num"]
            if v is None:
                continue
            if k == "safety_stock_deadband_pct":
                deadband_pct = max(0.0, min(50.0, float(v)))
            elif k == "aps_freeze_days":
                freeze_days = max(1, min(7, int(float(v))))

    fcur = safe_execute_optional(conn, "SELECT flag_key, is_enabled FROM gov_flags")
    if fcur is not None:
        for r in fcur.fetchall():
            k = str(r["flag_key"])
            if k == "shadow_mode":
                shadow_mode = bool(int(r["is_enabled"] or 0))
            elif k == "recon_breaker":
                recon_breaker_enabled = bool(int(r["is_enabled"] or 0))

    return {
        "slow_clock": {
            "safety_stock_deadband_pct": deadband_pct,
            "cadence": "月度/季度评审锁定",
        },
        "medium_clock": {
            "order_netting_formula": "GR_t = max(F_t, O_t)",
            "cadence": "周度 S&OP 锁版",
        },
        "fast_clock": {
            "aps_freeze_days": freeze_days,
            "shadow_mode": shadow_mode,
            "recon_breaker_enabled": recon_breaker_enabled,
            "recon_threshold_pct": DEFAULT_RECON_THRESHOLD_PCT,
            "cadence": "日/周滚动带锁排程",
        },
    }


# ============================================================================
# 1. 慢时钟（策略层）：15% 安全库存死区防抖
# ============================================================================


def evaluate_stock_replenishment_deadband(
    on_hand: float,
    safety_stock: float,
    *,
    deadband_pct: float = DEFAULT_DEADBAND_PCT,
) -> dict[str, Any]:
    """库存水位触发防抖判定：在安全库存 ±15% 死区内的微小波动不触发紧急补产重排报警。"""
    oh = float(on_hand)
    ss = max(0.0, float(safety_stock))
    if ss <= 0:
        return {
            "in_deadband": False,
            "trigger_replenish": oh <= 0,
            "deviation_pct": 0.0,
            "deadband_pct": float(deadband_pct),
            "lower_bound": 0.0,
            "upper_bound": 0.0,
            "reason": "未设置安全库存红线",
        }
    ratio = float(deadband_pct) / 100.0
    lower = round(ss * (1.0 - ratio), 1)
    upper = round(ss * (1.0 + ratio), 1)
    dev_pct = round((oh - ss) / ss * 100.0, 2)
    in_deadband = lower <= oh <= upper
    trigger_replenish = oh < lower
    if trigger_replenish:
        reason = f"库存 {oh:,.0f} 跌破安全线防抖下界 {lower:,.0f}（-{deadband_pct:g}%），触发补产/调拨预警"
    elif in_deadband:
        reason = f"库存 {oh:,.0f} 位于安全线 ±{deadband_pct:g}% 死区（{lower:,.0f}~{upper:,.0f}），静默防抖不触发重排"
    else:
        reason = f"库存 {oh:,.0f} 高于安全线防抖上界 {upper:,.0f}，水位安全"
    return {
        "in_deadband": in_deadband,
        "trigger_replenish": trigger_replenish,
        "deviation_pct": dev_pct,
        "deadband_pct": float(deadband_pct),
        "lower_bound": lower,
        "upper_bound": upper,
        "reason": reason,
    }


# ============================================================================
# 2. 中时钟（计划层）：实单冲减 GR_t = max(F_t, O_t) 与时间分桶净需求 / ERT 分配
# ============================================================================


def compute_gross_requirement(forecast_qty: float, actual_order_qty: float) -> dict[str, Any]:
    """标准实单冲减公式：GR_t = max(F_t, O_t)。"""
    f_val = max(0.0, round(float(forecast_qty), 2))
    o_val = max(0.0, round(float(actual_order_qty), 2))
    gr = round(max(f_val, o_val), 2)
    return {
        "forecast_qty": f_val,
        "actual_order_qty": o_val,
        "gross_requirement_qty": gr,
        "consumption_source": "actual_order" if o_val > f_val else "forecast",
    }


# ============================================================================
# 3. 快时钟（执行层）：冻结期硬拦截与 0.5% 账实差异熔断
# ============================================================================

from datetime import date, timedelta
from backend.app.db.connection import append_audit, now_iso


def check_frozen_time_fence(
    conn: sqlite3.Connection,
    *,
    mo_id: str | None = None,
    target_date: str | None = None,
    is_frozen: bool | None = None,
    is_locked: bool | None = None,
    freeze_days: int | None = None,
    allow_override: bool = False,
    anchor_date: date | None = None,
) -> dict[str, Any]:
    """快时钟冻结期硬拦截：冻结区（默认 3 天）或显式 is_frozen/is_locked 工单禁止未经审批覆盖。"""
    pol = get_clock_policies(conn)
    fd = int(freeze_days if freeze_days is not None else pol["fast_clock"]["aps_freeze_days"])
    today = anchor_date or date.today()
    frozen_flag = bool(is_frozen) if is_frozen is not None else False
    locked_flag = bool(is_locked) if is_locked is not None else False
    tdate_str = str(target_date or "").strip()[:10]
    if mo_id:
        cur = safe_execute_optional(
            conn,
            "SELECT is_frozen, is_locked, due_date, pinned_start_date FROM work_orders WHERE mo_id = ?",
            (str(mo_id),),
        )
        row = cur.fetchone() if cur is not None else None
        if row is not None:
            if is_frozen is None:
                frozen_flag = bool(int(row["is_frozen"] or 0))
            if is_locked is None:
                locked_flag = bool(int(row["is_locked"] or 0))
            if not tdate_str:
                tdate_str = str(row["pinned_start_date"] or row["due_date"] or "").strip()[:10]
    days_ahead: int | None = None
    in_fence = False
    if tdate_str:
        try:
            days_ahead = (date.fromisoformat(tdate_str) - today).days
            in_fence = days_ahead <= fd
        except ValueError:
            days_ahead = None
    blocked = (frozen_flag or locked_flag or in_fence) and (not allow_override)
    reasons: list[str] = []
    if frozen_flag:
        reasons.append("工单处于冻结状态(is_frozen=1)")
    if locked_flag:
        reasons.append("工单已锁定(is_locked=1)")
    if in_fence and days_ahead is not None:
        reasons.append(f"目标日期 {tdate_str} 距基准日仅 {days_ahead} 天 ≤ 冻结期 {fd} 天")
    return {
        "blocked": blocked,
        "in_fence": in_fence,
        "is_frozen": frozen_flag,
        "is_locked": locked_flag,
        "freeze_days": fd,
        "days_ahead": days_ahead,
        "reason": "；".join(reasons) if reasons else "未触发冻结期拦截",
    }


def check_inventory_accuracy_circuit_breaker(
    conn: sqlite3.Connection,
    *,
    item_code: str,
    book_qty: float,
    actual_or_post_qty: float,
    threshold_pct: float | None = None,
    block_negative: bool = True,
) -> dict[str, Any]:
    """快时钟 0.5% 账实差异与负库存熔断器：防止负库存落库或账实偏差超限继续扩散。"""
    pol = get_clock_policies(conn)
    enabled = bool(pol["fast_clock"]["recon_breaker_enabled"])
    thr = float(threshold_pct if threshold_pct is not None else pol["fast_clock"]["recon_threshold_pct"])
    book = float(book_qty or 0.0)
    post = float(actual_or_post_qty or 0.0)
    if block_negative and post < -1e-6:
        return {
            "tripped": True,
            "reason_code": "NEGATIVE_STOCK_BLOCKED",
            "item_code": str(item_code),
            "book_qty": round(book, 3),
            "post_qty": round(post, 3),
            "variance_pct": 100.0,
            "threshold_pct": thr,
            "reason": f"库存熔断：{item_code} 扣减后将出现负库存（账面 {book:g} -> {post:g}），已拦截落库并要求盘点核销",
        }
    denom = max(abs(book), 1e-6)
    var_pct = round(abs(post - book) / denom * 100.0, 3) if book > 0 else (100.0 if abs(post) > 1e-6 else 0.0)
    tripped = enabled and (var_pct > thr)
    return {
        "tripped": tripped,
        "reason_code": "RECON_VARIANCE_EXCEEDED" if tripped else "OK",
        "item_code": str(item_code),
        "book_qty": round(book, 3),
        "post_qty": round(post, 3),
        "variance_pct": var_pct,
        "threshold_pct": thr,
        "reason": (
            f"账实差异熔断：{item_code} 差异率 {var_pct:.2f}% 超过红线 {thr:.2f}%（账面 {book:g} vs 实盘 {post:g}）"
            if tripped
            else f"{item_code} 账实差异 {var_pct:.2f}% 在红线 {thr:.2f}% 内"
        ),
    }


def evaluate_ddmrp_net_flow_alert(
    conn: sqlite3.Connection,
    *,
    sku_id: str,
    warehouse_code: str = "",
    trigger_source: str = "execution",
    actor: str = "系统",
) -> dict[str, Any]:
    """DDMRP 净流位置（在库可用 + 在途 - 冻结/质检隔离）检查：跌破安全库存防抖下界时生成补产/调拨预警。"""
    sid = str(sku_id or "").strip().upper()
    wh = str(warehouse_code or "").strip().upper()
    if wh:
        row = safe_execute_optional(
            conn,
            "SELECT COALESCE(SUM(on_hand),0) AS oh, COALESCE(SUM(in_transit),0) AS tr, COALESCE(SUM(safety_stock),0) AS ss FROM warehouse_sku_stock WHERE sku_id = ? AND warehouse_code = ?",
            (sid, wh),
        )
    else:
        row = safe_execute_optional(
            conn,
            "SELECT COALESCE(SUM(on_hand),0) AS oh, COALESCE(SUM(in_transit),0) AS tr, COALESCE(SUM(safety_stock),0) AS ss FROM warehouse_sku_stock WHERE sku_id = ?",
            (sid,),
        )
    r = row.fetchone() if row is not None else None
    oh = float(r["oh"] or 0.0) if r else 0.0
    tr = float(r["tr"] or 0.0) if r else 0.0
    ss = float(r["ss"] or 0.0) if r else 0.0
    hold_q = 0.0
    hcur = safe_execute_optional(
        conn,
        "SELECT COALESCE(SUM(remaining_qty),0) AS hq FROM finished_goods_batches WHERE sku_id = ? AND status IN ('待检','已冻结')" + (" AND warehouse_code = ?" if wh else ""),
        (sid, wh) if wh else (sid,),
    )
    if hcur is not None:
        hr = hcur.fetchone()
        hold_q = float(hr["hq"] or 0.0) if hr else 0.0
    net_flow = round(max(0.0, oh - hold_q) + tr, 2)
    pol = get_clock_policies(conn)
    ev = evaluate_stock_replenishment_deadband(
        net_flow,
        ss,
        deadband_pct=float(pol["slow_clock"]["safety_stock_deadband_pct"]),
    )
    triggered = bool(ev["trigger_replenish"])
    if triggered:
        append_audit(
            conn,
            actor=actor,
            action_type="DDMRP补货调拨预警",
            target_obj=f"{sid}@{wh or 'ALL'}",
            before_val=f"安全库存 {ss:,.0f}",
            after_val=f"净流位置 {net_flow:,.0f}（可用 {max(0.0, oh - hold_q):,.0f} + 在途 {tr:,.0f}）",
            approval_status="待处置",
            notes=f"触发源={trigger_source}；{ev['reason']}",
        )
    return {
        "sku_id": sid,
        "warehouse_code": wh or "ALL",
        "on_hand": round(oh, 2),
        "qc_or_frozen_hold": round(hold_q, 2),
        "in_transit": round(tr, 2),
        "net_flow": net_flow,
        "safety_stock": round(ss, 2),
        "triggered": triggered,
        "reason": ev["reason"],
    }


def freeze_batch_qc_hold_sync(
    conn: sqlite3.Connection,
    *,
    sku_id: str,
    warehouse_code: str,
    qty: float,
    batch_no: str,
    expiry_date: str = "",
    production_date: str = "",
) -> bool:
    """质检冻结时同步将对应批次记入 inventory_lots(qc_status='qc_hold')，确保 ATP 立即扣减冻结库存。"""
    if qty <= 0:
        return False
    chk = safe_execute_optional(conn, "SELECT 1 FROM inventory_lots LIMIT 1")
    if chk is None:
        return False
    lot_id = f"LOT-FRZ-{batch_no}"
    ts = now_iso()
    conn.execute(
        """
        INSERT INTO inventory_lots
        (lot_id, sku_id, warehouse_code, lot_no, mfg_date, expire_date, qty, qc_status, release_available_at, source_mo, updated_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(lot_id) DO UPDATE SET qty = excluded.qty, qc_status = 'qc_hold', updated_at = excluded.updated_at
        """,
        (
            lot_id,
            str(sku_id),
            str(warehouse_code),
            str(batch_no),
            str(production_date or ts[:10])[:10],
            str(expiry_date or (date.today() + timedelta(days=90)).isoformat())[:10],
            round(float(qty), 2),
            "qc_hold",
            (date.today() + timedelta(days=7)).isoformat(),
            f"FREEZE-{batch_no}",
            ts,
        ),
    )
    return True


def execute_auto_full_plan_atomic(
    conn: sqlite3.Connection,
    *,
    branch_id: str,
    payload: dict[str, Any],
    actor: str,
    apply_notes: list[str],
    apply_cleaning_fn: Any = None,
    review_demand_fn: Any = None,
    commit_mps_fn: Any = None,
    review_aps_fn: Any = None,
) -> str:
    """原子执行 auto_full_plan 四阶段合并（apply_cleaning_draft → demand → MPS → APS），任意阶段失败均 SAVEPOINT 回滚并标记 merge_failed。"""
    from backend.app.db.repositories import platform_ops_repo

    merged_version_id = ""
    sp_name = "sp_auto_full_plan"
    conn.execute(f"SAVEPOINT {sp_name}")
    try:
        cln_id = str(payload.get("cleaning_draft_id") or "")
        if cln_id:
            if not callable(apply_cleaning_fn):
                raise RuntimeError("未注入清洗草案执行器 apply_cleaning_draft")
            apply_cleaning_fn(conn, draft_id=cln_id, decision="approve", actor=actor)
            apply_notes.append(f"清洗草案 {cln_id} 已生效")

        dem_id = str(payload.get("demand_draft_id") or "")
        if dem_id and callable(review_demand_fn):
            res_d = review_demand_fn(conn, draft_id=dem_id, decision="approve", actor=actor)
            pub = res_d.get("published") or {}
            if pub.get("version"):
                merged_version_id = str(pub["version"])
            apply_notes.append(f"预测草案 {dem_id} 已发布 ({merged_version_id})")

        if payload.get("mps_commit") and callable(commit_mps_fn):
            commit_mps_fn(conn, factory=str(payload.get("factory") or "all"), actor=actor)
            apply_notes.append("MPS 建议工单已下发排产池")

        aps_id = str(payload.get("aps_draft_id") or "")
        if aps_id and callable(review_aps_fn):
            review_aps_fn(conn, draft_id=aps_id, decision="approve", actor=actor)
            apply_notes.append(f"APS 排产草案 {aps_id} 已落库")

        conn.execute(f"RELEASE SAVEPOINT {sp_name}")
        return merged_version_id
    except Exception as exc:
        try:
            conn.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
            conn.execute(f"RELEASE SAVEPOINT {sp_name}")
        except Exception as rb_exc:
            _LOG.debug("savepoint rollback cleanup warning: %s", rb_exc)
        platform_ops_repo.update_plan_branch_fields(
            conn,
            branch_id,
            {"status": "merge_failed", "chosen_option": f"合并失败回滚：{str(exc)[:120]}"},
        )
        raise RuntimeError(f"auto_full_plan 原子合并失败并已回滚：{exc}") from exc
