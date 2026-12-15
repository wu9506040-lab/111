"""V3.0 企业三速时钟防抖与实单冲减核心引擎（慢时钟策略防抖 + 中时钟实单冲减 + 快时钟冻结/熔断）。"""

from __future__ import annotations

import math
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


def evaluate_ss_recalc_deadband(
    old_ss: float,
    new_ss: float,
    *,
    deadband_pct: float = DEFAULT_DEADBAND_PCT,
) -> dict[str, Any]:
    """安全库存重算 15% 防抖死区：变动幅度在 ±deadband_pct 内锁定原值，防计划神经质。"""
    base = max(0.0, float(old_ss))
    cand = max(0.0, float(new_ss))
    if base <= 0:
        return {
            "triggered": cand > 0,
            "effective_ss": round(cand, 1),
            "old_ss": round(base, 1),
            "candidate_ss": round(cand, 1),
            "deviation_pct": 100.0 if cand > 0 else 0.0,
            "deadband_pct": float(deadband_pct),
            "reason": "首次建立安全库存基线" if cand > 0 else "安全库存为 0",
        }
    dev_pct = abs(cand - base) / base * 100.0
    in_deadband = dev_pct <= float(deadband_pct) + 1e-9
    return {
        "triggered": not in_deadband,
        "effective_ss": round(base if in_deadband else cand, 1),
        "old_ss": round(base, 1),
        "candidate_ss": round(cand, 1),
        "deviation_pct": round(dev_pct, 2),
        "deadband_pct": float(deadband_pct),
        "reason": (
            f"变动 {dev_pct:.1f}% 在 ±{deadband_pct:g}% 慢时钟死区内，锁定原安全库存不抖动"
            if in_deadband
            else f"变动 {dev_pct:.1f}% 突破 ±{deadband_pct:g}% 死区阈值，触发安全库存更新"
        ),
    }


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


def compute_time_phased_netting(
    *,
    initial_inventory: float,
    scheduled_receipts: list[float],
    forecasts: list[float],
    actual_orders: list[float],
    safety_stock: float,
    moq: float = 0.0,
    lot_multiple: float = 1.0,
    weekly_cap: float | None = None,
    frozen_weeks: int = 1,
) -> dict[str, Any]:
    """
    mts.md 第 4 / 5 / 8 章端到端时间分桶净需求 + 批量圆整 + 有限产能前向平滑求解：
    - GR_t = max(F_t, O_t)
    - 无约束纯净需求 NR_t = max(0, SS - (PAB_{t-1} + SR_t - GR_t))
    - 可执行 MPS_t：冻结期为 0；非冻结期按 MOQ/M 圆整；若超周产能上限则向前期空闲弹性周平滑提前生产。
    """
    n = min(len(forecasts), len(actual_orders), len(scheduled_receipts))
    gr_list: list[float] = []
    nr_unconstrained: list[float] = []
    pab_unconstrained: list[float] = []

    pab_u = float(initial_inventory)
    for t in range(n):
        net_info = compute_gross_requirement(forecasts[t], actual_orders[t])
        gr = net_info["gross_requirement_qty"]
        gr_list.append(gr)
        bal = pab_u + float(scheduled_receipts[t]) - gr
        nr = max(0.0, round(float(safety_stock) - bal, 2))
        nr_unconstrained.append(nr)
        pab_u = float(safety_stock) if nr > 0 else round(bal, 2)
        pab_unconstrained.append(round(pab_u, 2))

    # 有限产能可执行 MPS 求解（含 MOQ / 批量倍数 / 超载向前平滑）
    mps_list = [0.0] * n
    pab_exec = float(initial_inventory)
    mult = max(1.0, float(lot_multiple))
    for t in range(n):
        bal = pab_exec + float(scheduled_receipts[t]) - gr_list[t]
        if t < frozen_weeks:
            mps_list[t] = 0.0
            pab_exec = round(bal, 2)
            continue
        need = max(0.0, float(safety_stock) - bal)
        if need <= 0:
            mps_list[t] = 0.0
            pab_exec = round(bal, 2)
            continue
        lot = max(float(moq), math.ceil(need / mult) * mult)
        if weekly_cap is not None and lot > float(weekly_cap):
            overflow = round(lot - float(weekly_cap), 2)
            mps_list[t] = float(weekly_cap)
            # 向前期非冻结且有剩余产能的周提前备货平滑（Pre-build）
            for prev_t in range(t - 1, frozen_weeks - 1, -1):
                if overflow <= 0:
                    break
                slack = max(0.0, float(weekly_cap) - mps_list[prev_t])
                shift = min(slack, overflow)
                if shift > 0:
                    mps_list[prev_t] = round(mps_list[prev_t] + shift, 2)
                    overflow = round(overflow - shift, 2)
        else:
            mps_list[t] = round(lot, 2)
        # 按当前已确定的 mps_list 重算截至第 t 周末的 PAB
        pab_exec = float(initial_inventory)
        for k in range(t + 1):
            pab_exec = round(pab_exec + float(scheduled_receipts[k]) + mps_list[k] - gr_list[k], 2)

    # 最终逐周 PAB 轨迹
    pab_final: list[float] = []
    cur = float(initial_inventory)
    for t in range(n):
        cur = round(cur + float(scheduled_receipts[t]) + mps_list[t] - gr_list[t], 2)
        pab_final.append(cur)

    return {
        "gross_requirements": gr_list,
        "unconstrained_net_requirements": nr_unconstrained,
        "total_net_gap": round(sum(nr_unconstrained), 2),
        "mps_plan": mps_list,
        "projected_pab": pab_final,
    }


def compute_ert_fair_share(
    *,
    available_cdc: float,
    rdc_inventories: dict[str, float],
    rdc_demands: dict[str, float],
) -> dict[str, Any]:
    """mts.md 第 6.2 / 8 章等覆盖周期法（ERT Fair-Share）紧缺分配。"""
    total_dem = sum(max(0.0, float(v)) for v in rdc_demands.values())
    total_inv = sum(max(0.0, float(rdc_inventories.get(k, 0.0))) for k in rdc_demands)
    if total_dem <= 0:
        return {"t_star_weeks": 0.0, "allocations": {k: 0.0 for k in rdc_demands}}
    t_star = (float(available_cdc) + total_inv) / total_dem
    raw_alloc = {
        k: max(0.0, t_star * float(d) - float(rdc_inventories.get(k, 0.0)))
        for k, d in rdc_demands.items()
    }
    raw_sum = sum(raw_alloc.values())
    scale = (float(available_cdc) / raw_sum) if raw_sum > 0 else 0.0
    allocations = {k: round(v * scale, 1) for k, v in raw_alloc.items()}
    return {
        "t_star_weeks": round(t_star, 4),
        "allocations": allocations,
    }


# ============================================================================
# 3. 快时钟（执行层）：冻结期硬拦截与 0.5% 账实差异熔断
# ============================================================================


def check_freeze_zone_violation(
    *,
    is_frozen: bool,
    start_day: int | None = None,
    freeze_days: int = DEFAULT_FREEZE_DAYS,
) -> tuple[bool, str]:
    """判定是否触发快时钟冻结期硬拦截。"""
    if is_frozen or (start_day is not None and start_day < freeze_days):
        return True, f"已进入前 {freeze_days} 天硬冻结区（已领料开工），禁止直接改排；如需紧急插单请走全站平行推演"
    return False, ""


def check_recon_breaker(
    diff_pct: float,
    *,
    threshold_pct: float = DEFAULT_RECON_THRESHOLD_PCT,
    enabled: bool = True,
) -> dict[str, Any]:
    """每日账实对账 0.5% 差异熔断判定。"""
    tripped = bool(enabled) and abs(float(diff_pct)) > float(threshold_pct)
    return {
        "tripped": tripped,
        "diff_pct": round(abs(float(diff_pct)), 4),
        "threshold_pct": float(threshold_pct),
        "status": "已熔断锁死下发" if tripped else "账实正常",
    }
