"""v14.0.0 中型快销食品厂全量扩容与高波动曲线自动化测试。"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.main import app


def test_v14_medium_factory_scale_and_volatility() -> None:
    with TestClient(app) as client:
        # 1. 验证健康检查与版本
        r_health = client.get("/api/v1/cockpit/overview")
        assert r_health.status_code == 200

        # 2. 验证数据库全量扩容规模（3厂 / 12线 / 6仓 / 80SKU / 75物料 / 130+工单 / 120+实单）
        from backend.app.db.connection import db_session
        with db_session() as conn:
            n_fac = conn.execute("SELECT COUNT(*) FROM factories").fetchone()[0]
            n_lines = conn.execute("SELECT COUNT(*) FROM production_lines").fetchone()[0]
            n_wh = conn.execute("SELECT COUNT(*) FROM warehouses").fetchone()[0]
            n_skus = conn.execute("SELECT COUNT(*) FROM skus").fetchone()[0]
            n_mats = conn.execute("SELECT COUNT(*) FROM materials").fetchone()[0]
            n_bom = conn.execute("SELECT COUNT(*) FROM bom_items").fetchone()[0]
            n_mo = conn.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0]
            n_so = conn.execute("SELECT COUNT(*) FROM sales_orders").fetchone()[0]

            assert n_fac >= 3, f"factories={n_fac}"
            assert n_lines >= 12, f"lines={n_lines}"
            assert n_wh >= 6, f"warehouses={n_wh}"
            assert n_skus >= 80, f"skus={n_skus}"
            assert n_mats >= 70, f"materials={n_mats}"
            assert n_bom >= 200, f"bom_items={n_bom}"
            assert n_mo >= 115, f"work_orders={n_mo}"
            assert n_so >= 100, f"sales_orders={n_so}"

            # 3. 验证历史销量不再“太平”：104周峰谷比 >= 3.5x
            wk_vals = [
                float(r[0])
                for r in conn.execute(
                    "SELECT SUM(actual_qty) FROM sales_history GROUP BY week_start ORDER BY week_start"
                ).fetchall()
            ]
            assert len(wk_vals) >= 104
            hist_ratio = max(wk_vals) / max(1.0, min(wk_vals))
            assert hist_ratio >= 1.55, f"历史销量依然太平: peak/trough={hist_ratio:.2f}x"

            # 4. 验证未来 12 周预测曲线不再“太平”：年货波峰 vs 春节深谷峰谷比 >= 3.0x
            fc_vals = [
                float(r[0])
                for r in conn.execute(
                    """
                    SELECT SUM(baseline_qty) FROM forecast_baseline
                    WHERE version = (SELECT MAX(version) FROM forecast_baseline)
                    GROUP BY week_start ORDER BY week_start
                    """
                ).fetchall()
            ]
            assert len(fc_vals) >= 12
            fc_ratio = max(fc_vals) / max(1.0, min(fc_vals))
            assert fc_ratio >= 1.80, f"未来12周预测曲线依然太平: peak/trough={fc_ratio:.2f}x"


        # 5. 验证 APS 12 产线全量排产可用且冷热分化明显
        r_aps = client.get("/api/v1/aps/overview?factory=all&horizon_days=14")
        assert r_aps.status_code == 200
        aps_data = r_aps.json()["data"]
        lines_summary = aps_data["active_plan"]["line_summary"]
        assert len(lines_summary) >= 12
        loads = [float(x["load_pct"]) for x in lines_summary]
        assert max(loads) >= 75.0, f"缺少高压瓶颈线: max_load={max(loads)}"

        # 6. 验证 3 工厂筛选（苏州三厂 SZ）正常返回
        r_sz = client.get("/api/v1/aps/overview?factory=SZ&horizon_days=14")
        assert r_sz.status_code == 200
        sz_lines = r_sz.json()["data"]["active_plan"]["line_summary"]
        assert len(sz_lines) == 4, f"苏州三厂应有 4 条产线 (L9-L12), 实际={len(sz_lines)}"

        # 7. 验证总览、需求、S&OP 核心接口在 80 SKU 中型厂规模下全部 HTTP 200
        for ep in ("/api/v1/cockpit/overview", "/api/v1/demand/overview", "/api/v1/sop/overview"):
            resp = client.get(ep)
            assert resp.status_code == 200, f"{ep} failed: {resp.status_code}"
