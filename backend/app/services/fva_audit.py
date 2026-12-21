"""
v12.7 FVA（Forecast Value Added，预测价值增值）与人工干预偏差审计服务
- 严守原则：绝不向前端外显原始统计基线预测曲线/数值，仅输出各环节精度改善百分点（pp）与偏差方向
- 数据来源：sku_model_selection、forecast_versions、sku_consensus_overrides
- 联动：计算结果自动回流至 accountability.py 跨部门权责记分卡
"""
from __future__ import annotations

import sqlite3
from typing import Any


def get_fva_audit_report(conn: sqlite3.Connection, *, factory: str = "all") -> dict[str, Any]:
    """统计“统计预测 -> 事件修正 -> 人工共识覆盖”各环节的预测价值增值（FVA）与偏差归因。"""
    sku_filter = ""
    params: list[Any] = []
    if factory and factory != "all":
        sku_filter = " WHERE s.factory_code = ?"
        params.append(factory)

    rows = [
        dict(r)
        for r in conn.execute(
            f"""
            SELECT
                m.sku_id,
                COALESCE(m.sku_name, s.sku_name, m.sku_id) AS sku_name,
                COALESCE(s.category, '') AS category,
                COALESCE(s.main_channel, '') AS main_channel,
                COALESCE(m.selected_model, '') AS selected_model,
                COALESCE(m.wape_baseline, 0.0) AS wape_baseline,
                COALESCE(m.wape_with_events, 0.0) AS wape_with_events,
                COALESCE(m.fva, 0.0) AS fva_raw,
                COALESCE(m.bias_baseline, 0.0) AS bias_baseline,
                COALESCE(m.bias_with_events, 0.0) AS bias_with_events
            FROM sku_model_selection m
            LEFT JOIN skus s ON s.sku_id = m.sku_id
            {sku_filter}
            """,
            params,
        ).fetchall()
    ]

    # 统计人工共识覆盖次数（不暴露基线原始值，只统计覆盖频次与方向）
    override_counts: dict[str, int] = {}
    try:
        for r in conn.execute(
            "SELECT sku_id, COUNT(*) AS cnt FROM sku_consensus_overrides GROUP BY sku_id"
        ).fetchall():
            override_counts[str(r["sku_id"])] = int(r["cnt"] or 0)
    except Exception:
        pass

    sku_items: list[dict[str, Any]] = []
    fva_vals: list[float] = []
    bias_vals: list[float] = []

    for r in rows:
        wb = float(r["wape_baseline"] or 0.0)
        we = float(r["wape_with_events"] or 0.0)
        # 兼容小数(0.12)与百分数(12.0)两种存储尺度
        scale = 100.0 if max(abs(wb), abs(we)) <= 1.5 else 1.0
        fva_pp = round((wb - we) * scale, 2)
        if fva_pp == 0.0 and float(r["fva_raw"] or 0.0) != 0.0:
            raw_fva = float(r["fva_raw"])
            fva_pp = round(raw_fva * (100.0 if abs(raw_fva) <= 1.5 else 1.0), 2)

        bias_raw = float(r["bias_with_events"] or r["bias_baseline"] or 0.0)
        bias_pct = round(bias_raw * (100.0 if abs(bias_raw) <= 1.5 else 1.0), 2)
        fva_vals.append(fva_pp)
        bias_vals.append(bias_pct)

        if fva_pp >= 0.5:
            verdict = "正向增值"
        elif fva_pp <= -0.5:
            verdict = "负向噪音"
        else:
            verdict = "中性持平"

        sku_items.append(
            {
                "sku_id": str(r["sku_id"]),
                "sku_name": str(r["sku_name"]),
                "category": str(r["category"]),
                "main_channel": str(r["main_channel"]),
                "selected_model": str(r["selected_model"]),
                "fva_pp": fva_pp,
                "bias_pct": bias_pct,
                "bias_label": "偏乐观(高估)" if bias_pct > 2.0 else ("偏保守(低估)" if bias_pct < -2.0 else "均衡无偏"),
                "override_count": override_counts.get(str(r["sku_id"]), 0),
                "verdict": verdict,
            }
        )

    avg_fva_pp = round(sum(fva_vals) / len(fva_vals), 2) if fva_vals else 0.0
    avg_bias_pct = round(sum(bias_vals) / len(bias_vals), 2) if bias_vals else 0.0
    pos_cnt = sum(1 for x in sku_items if x["fva_pp"] >= 0.5)
    neg_cnt = sum(1 for x in sku_items if x["fva_pp"] <= -0.5)
    neutral_cnt = len(sku_items) - pos_cnt - neg_cnt

    # 版本趋势（仅返回版本名、事件数与 FVA 改善幅度，不返回基线预测值）
    version_trend: list[dict[str, Any]] = []
    try:
        vrows = conn.execute(
            "SELECT version, published_at, event_count, fva, status "
            "FROM forecast_versions ORDER BY published_at DESC LIMIT 6"
        ).fetchall()
        for vr in reversed(vrows):
            vf = float(vr["fva"] or 0.0)
            vf_pp = round(vf * (100.0 if abs(vf) <= 1.5 else 1.0), 2)
            version_trend.append(
                {
                    "version": str(vr["version"]),
                    "published_at": str(vr["published_at"] or "")[:10],
                    "event_count": int(vr["event_count"] or 0),
                    "fva_pp": vf_pp,
                    "status": str(vr["status"] or ""),
                }
            )
    except Exception:
        pass

    # FVA 综合分（0-100，用于回流 accountability 记分卡）
    # 基准 78 分，正向 FVA 加分，负向噪音 SKU 占比过高与显著高估偏差扣分
    neg_ratio = (neg_cnt / len(sku_items)) if sku_items else 0.0
    fva_score = round(
        max(35.0, min(100.0, 78.0 + avg_fva_pp * 3.0 - neg_ratio * 25.0 - max(0.0, abs(avg_bias_pct) - 3.0) * 1.2)),
        1,
    )

    negative_top = sorted([x for x in sku_items if x["fva_pp"] < 0], key=lambda x: x["fva_pp"])[:5]
    positive_top = sorted([x for x in sku_items if x["fva_pp"] > 0], key=lambda x: -x["fva_pp"])[:5]

    if avg_bias_pct > 2.5:
        bias_direction = f"整体偏乐观（系统性高估 +{avg_bias_pct:.1f}%）"
    elif avg_bias_pct < -2.5:
        bias_direction = f"整体偏保守（系统性低估 {avg_bias_pct:.1f}%）"
    else:
        bias_direction = f"预测偏差均衡（{avg_bias_pct:+.1f}%）"

    return {
        "factory": factory,
        "summary": {
            "total_skus": len(sku_items),
            "avg_fva_pp": avg_fva_pp,
            "avg_bias_pct": avg_bias_pct,
            "bias_direction": bias_direction,
            "value_adding_count": pos_cnt,
            "value_destroying_count": neg_cnt,
            "neutral_count": neutral_cnt,
            "total_manual_overrides": sum(override_counts.values()),
            "fva_score": fva_score,
            "headline": (
                f"人工事件与共识干预平均带来 {avg_fva_pp:+.2f} pp 精度改善"
                f"（{pos_cnt} 个 SKU 正向增值 / {neg_cnt} 个 SKU 产生负向噪音）"
            ),
        },
        "negative_fva_skus": negative_top,
        "positive_fva_skus": positive_top,
        "version_trend": version_trend,
    }
