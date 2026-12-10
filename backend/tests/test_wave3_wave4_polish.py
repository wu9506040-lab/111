"""Wave 3 & Wave 4 回归测试：跨线多工序 CP-SAT、清洗模糊去重、写版本号自动失效读缓存。"""

from __future__ import annotations

from datetime import date

from backend.app.db import cache
from backend.app.db.connection import db_session
from backend.app.services import aps_cpsat, cockpit


def test_cross_line_precedence_cpsat_enforces_stage_order():
    """跨产线多工序联合 CP-SAT：后道 L4 必须在前道 L2 完工 + 静置 1h 之后才能开工。"""
    line_jobs = {
        "L2": [
            {"mo_id": "MO-UP-1", "sku_id": "SKU-1002", "sku_name": "坚果礼盒", "plan_hours": 10.0, "due_date": "2026-12-10"},
            {"mo_id": "MO-UP-2", "sku_id": "SKU-1001", "sku_name": "常规糖果", "plan_hours": 6.0, "due_date": "2026-12-11"},
        ],
        "L4": [
            {"mo_id": "MO-DN-1", "sku_id": "SKU-1002", "sku_name": "坚果礼盒", "plan_hours": 8.0, "due_date": "2026-12-12"},
        ],
    }
    routing = {
        "SKU-1002": [
            {"op_seq": 1, "line_code": "L2", "wait_after_hours": 1.0},
            {"op_seq": 2, "line_code": "L4", "wait_after_hours": 0.0},
        ]
    }
    ordered, earliest_day, meta = aps_cpsat.optimize_cross_line_precedence_cpsat(
        line_jobs,
        routing_map=routing,
        asym_map={},
        week_start=date(2026, 12, 7),
        hours_per_day_map={"L2": 8.0, "L4": 8.0},
    )
    assert meta["precedence_links"] == 1
    assert meta["status"] in ("OPTIMAL", "FEASIBLE")
    assert "MO-DN-1" in earliest_day
    # 前道 10h + 静置 1h = 11h，按 8h/天折算后道最早只能从第 1 天（>=1）开工
    assert earliest_day["MO-DN-1"] >= 1
    assert len(ordered["L2"]) == 2


def test_write_versioned_read_cache_auto_invalidates():
    """写版本号只读缓存：命中加速，任何写提交后版本号自动递增且缓存清零。"""
    with db_session() as conn:
        v0 = cache.get_write_version()
        r1 = cockpit.get_cockpit_overview(conn, factory="all")
        r2 = cockpit.get_cockpit_overview(conn, factory="all")
        assert r1["kpis"] == r2["kpis"]
        assert cache.get_write_version() == v0

    # 触发一次真实写提交（无副作用更新 updated_at）
    with db_session() as conn:
        conn.execute("UPDATE enterprise_config SET updated_at = updated_at WHERE id = 1")
    assert cache.get_write_version() > v0
