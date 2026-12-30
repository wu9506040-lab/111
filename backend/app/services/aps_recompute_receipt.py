"""APS 重排结果回执单与自动版本留痕（Wave 5）。"""

from __future__ import annotations

import logging
import sqlite3
from typing import Any

_LOG = logging.getLogger(__name__)


def _extract_kpis(ov: dict[str, Any]) -> dict[str, Any]:
    ap = ov.get("active_plan") or {}
    lines = ap.get("line_summary") or []
    bn = max(lines, key=lambda x: float(x.get("load_pct") or 0.0)) if lines else {}
    return {
        "otd_pct": round(float(ap.get("otd_pct") or 0.0), 1),
        "load_pct": round(float(ap.get("load_pct") or 0.0), 1),
        "setup_cip_hours": round(float(ap.get("setup_hours") or 0.0) + float(ap.get("cip_hours") or 0.0), 1),
        "bottleneck_line": str(bn.get("line_code") or "—"),
        "bottleneck_load_pct": round(float(bn.get("load_pct") or 0.0), 1),
        "late_jobs": int(ap.get("late_jobs") or 0),
        "risk_jobs": int(ap.get("late_jobs") or 0) + int(ap.get("overflow_jobs") or 0),
    }


def build_recompute_receipt(
    before_ov: dict[str, Any],
    after_ov: dict[str, Any],
    *,
    mode: str,
    mode_label: str,
    cleared_manual_pins: int,
    synced_new_orders: int,
    snapshot_id: str,
    version_tag: str = "",
    manual_mo_ids: set[str] | None = None,
) -> dict[str, Any]:
    before_kpi = _extract_kpis(before_ov)
    after_kpi = _extract_kpis(after_ov)
    b_items = {str(it["mo_id"]): it for it in ((before_ov.get("active_plan") or {}).get("items") or []) if it.get("mo_id")}
    a_items = {str(it["mo_id"]): it for it in ((after_ov.get("active_plan") or {}).get("items") or []) if it.get("mo_id")}

    moved_mos: list[dict[str, Any]] = []
    frozen_preserved_count = 0
    manual_set = set(manual_mo_ids or ())
    manual_preserved_mos: list[str] = []
    manual_adjusted_mos: list[str] = []

    for mo_id, a_it in a_items.items():
        b_it = b_items.get(mo_id)
        if bool(a_it.get("is_frozen")):
            frozen_preserved_count += 1
        if b_it is None:
            moved_mos.append({
                "mo_id": mo_id,
                "sku_id": str(a_it.get("sku_id") or ""),
                "sku_name": str(a_it.get("sku_name") or ""),
                "before_line": "新增",
                "after_line": str(a_it.get("line_code") or ""),
                "before_start": "",
                "after_start": str(a_it.get("start_date") or ""),
                "shift_hours": 0.0,
            })
            continue
        b_lc = str(b_it.get("line_code") or "")
        a_lc = str(a_it.get("line_code") or "")
        b_sd = str(b_it.get("start_date") or "")[:10]
        a_sd = str(a_it.get("start_date") or "")[:10]
        b_ah = float(b_it.get("axis_start_hour") or 0.0)
        a_ah = float(a_it.get("axis_start_hour") or 0.0)
        changed = (b_lc != a_lc) or (b_sd != a_sd) or (abs(a_ah - b_ah) >= 0.25)
        if changed:
            moved_mos.append({
                "mo_id": mo_id,
                "sku_id": str(a_it.get("sku_id") or ""),
                "sku_name": str(a_it.get("sku_name") or ""),
                "before_line": b_lc,
                "after_line": a_lc,
                "before_start": b_sd,
                "after_start": a_sd,
                "shift_hours": round(a_ah - b_ah, 1),
            })
            if mo_id in manual_set:
                manual_adjusted_mos.append(mo_id)
        elif mo_id in manual_set:
            manual_preserved_mos.append(mo_id)

    changed_count = len(moved_mos)
    no_change = changed_count == 0 and synced_new_orders == 0 and cleared_manual_pins == 0
    if no_change:
        headline = (
            f"已按最新实况重算完成：当前排程仍为最优解，0 张工单发生移动"
            f"（冻结区 {frozen_preserved_count} 张零扰动）"
        )
    else:
        headline = (
            f"重排完成：{changed_count} 张工单调整 · "
            f"准时率 {before_kpi['otd_pct']}% → {after_kpi['otd_pct']}% · "
            f"换线 {before_kpi['setup_cip_hours']}h → {after_kpi['setup_cip_hours']}h"
        )

    return {
        "mode": mode,
        "mode_label": mode_label,
        "cleared_manual_pins": cleared_manual_pins,
        "synced_new_orders": synced_new_orders,
        "otd_before": before_kpi["otd_pct"],
        "otd_after": after_kpi["otd_pct"],
        "load_before": before_kpi["load_pct"],
        "load_after": after_kpi["load_pct"],
        "before_kpi": before_kpi,
        "after_kpi": after_kpi,
        "changed_count": changed_count,
        "no_change": no_change,
        "moved_mos": moved_mos[:60],
        "moved_mo_ids": [m["mo_id"] for m in moved_mos],
        "frozen_preserved_count": frozen_preserved_count,
        "manual_preserved_mos": manual_preserved_mos,
        "manual_adjusted_mos": manual_adjusted_mos,
        "snapshot_id": snapshot_id,
        "version_tag": version_tag,
        "headline": headline,
    }


def record_recompute_version(
    conn: sqlite3.Connection,
    *,
    actor: str,
    mode_label: str,
    changed_count: int,
) -> str:
    """正式重排后自动在版本台账追加一条未冻结重排记录（可对比、可回滚）。"""
    try:
        from backend.app.services import plan_versions

        ver = plan_versions.publish_version(
            conn,
            domain="aps",
            version_tag=None,
            freeze=False,
            notes=f"重排记录（{mode_label} · 变动 {changed_count} 单）",
            actor=actor,
        )
        return str(ver.get("version_tag") or "")
    except Exception as exc:
        _LOG.warning("record_recompute_version skipped: %s", exc)
        return ""
