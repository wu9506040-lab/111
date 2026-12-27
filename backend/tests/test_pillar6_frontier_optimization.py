"""Wave 6（Pillar 6）前沿工业优化永久门禁测试：
1. 跨工厂总成本最小化（Cost-to-Serve）：净节省 > 0，兼容 PRAGMA query_only=ON；
2. 供应商周产能上限 + 阶梯报价 + 双源分单 MRP：触发双源防断供 & 阶梯降本，兼容 RO；
3. CP-SAT 多级 BOM 半成品先序与转移批搭接硬约束实求解：真正提前开工（overlap）且 0 违规；
4. 500-SKU × 30 产线 × 90 天规模压力基准测试（全 SLA 绿灯 + 守恒误差 ≤ 0.01）；
5. 新增前沿服务零反向依赖（services -> routers）。
"""

from __future__ import annotations

import ast
import math
from datetime import date, timedelta
from pathlib import Path

from backend.app.db.connection import db_read_session
from backend.app.services import aps_cpsat, network_cost_optimizer, supplier_sourcing


def test_pillar6_multi_plant_cost_to_serve_optimizer(isolated_app) -> None:
    client, db_file = isolated_app
    resp = client.get(
        "/api/v1/sop/network/cost-to-serve",
        params={"weeks": 8, "allow_mold_transfer": True},
    )
    assert resp.status_code == 200, resp.text
    d = resp.json()["data"]
    assert d["is_blank"] is False
    assert len(d["factory_loads"]) == 3
    s = d["summary"]
    assert s["optimized_total_cost_yuan"] <= s["baseline_total_cost_yuan"]
    assert s["net_cost_saving_yuan"] > 0

    with db_read_session(db_file) as conn:
        ro = network_cost_optimizer.optimize_multi_plant_network(conn, weeks=8, allow_mold_transfer=True)
    assert ro["summary"]["net_cost_saving_yuan"] == s["net_cost_saving_yuan"]


def test_pillar6_dual_sourcing_and_price_break_mrp(isolated_app) -> None:
    client, db_file = isolated_app
    resp = client.get("/api/v1/mrp/dual-sourcing", params={"factory": "all", "horizon_days": 30})
    assert resp.status_code == 200, resp.text
    d = resp.json()["data"]
    assert d["is_blank"] is False
    s = d["summary"]
    assert s["dual_sourced_count"] >= 1
    assert s["price_break_count"] >= 1
    assert s["price_break_savings_yuan"] > 0

    for it in d["items"]:
        if it["dual_sourced"]:
            assert len(it["allocations"]) >= 2
            tot_alloc = sum(float(a["qty"]) for a in it["allocations"])
            assert tot_alloc >= float(it["first_wave_qty"]) - 0.1

    with db_read_session(db_file) as conn:
        ro = supplier_sourcing.optimize_dual_sourcing_mrp(conn, factory="all", horizon_days=30)
    assert ro["summary"]["dual_sourced_count"] == s["dual_sourced_count"]


def test_pillar6_cpsat_bom_stage_precedence_and_transfer_batch_overlap() -> None:
    wk_start = date(2026, 12, 7)
    line_jobs = {
        "L1": [
            {
                "mo_id": "MO-SEMI-1",
                "sku_id": "SKU-1004",
                "sku_name": "半成品糖芯",
                "line_code": "L1",
                "plan_hours": 10.0,
                "due_date": (wk_start + timedelta(days=5)).isoformat(),
                "plan_qty": 1000.0,
            }
        ],
        "L4": [
            {
                "mo_id": "MO-FG-1",
                "sku_id": "SKU-1002",
                "sku_name": "酥心糖礼盒",
                "line_code": "L4",
                "plan_hours": 8.0,
                "due_date": (wk_start + timedelta(days=5)).isoformat(),
                "plan_qty": 800.0,
            }
        ],
    }
    bom_rules = [
        {
            "fg_sku_id": "SKU-1002",
            "semi_sku_id": "SKU-1004",
            "min_lag_hours": 2.0,
            "max_lag_hours": 48.0,
            "transfer_batch_ratio": 0.35,
        }
    ]
    out, _, meta = aps_cpsat.optimize_cross_line_precedence_cpsat(
        line_jobs,
        routing_map={},
        asym_map={},
        week_start=wk_start,
        hours_per_day_map={"L1": 12.0, "L4": 12.0},
        time_limit_sec=3.0,
        bom_stage_rules=bom_rules,
    )
    assert meta["solver_status"] in ("OPTIMAL", "FEASIBLE")
    assert meta["transfer_batch_overlaps"] == 1
    assert meta["precedence_violations"] == 0

    semi = out["L1"][0]
    fg = out["L4"][0]
    semi_ws = semi["cpsat_start_day"] * 24.0 + semi["cpsat_start_hour"]
    semi_we = semi["cpsat_end_day"] * 24.0 + semi["cpsat_end_hour"]
    fg_ws = fg["cpsat_start_day"] * 24.0 + fg["cpsat_start_hour"]
    fg_we = fg["cpsat_end_day"] * 24.0 + fg["cpsat_end_hour"]

    min_overlap = math.ceil(10.0 * 10 * 0.35) / 10.0
    assert fg_ws >= semi_ws + min_overlap + 2.0 - 0.15
    assert fg_we >= semi_we + 2.0 - 0.15
    # 证明真正实现了转移批搭接（后道在半成品完全完工前已开工）
    assert fg_ws < semi_we + 2.0


def test_pillar6_scale_500sku_stress_benchmark() -> None:
    from backend.scripts.benchmark_scale_500sku import run_benchmark

    ok_all, checks = run_benchmark()
    failed = [c for c in checks if not c["pass"]]
    assert ok_all, f"500-SKU benchmark failed: {failed}"


def test_pillar6_architecture_no_upward_imports() -> None:
    svc_dir = Path(__file__).resolve().parents[1] / "app" / "services"
    for fn in ("network_cost_optimizer.py", "supplier_sourcing.py"):
        tree = ast.parse((svc_dir / fn).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and "api.routers" in node.module:
                raise AssertionError(f"{fn} 不允许反向导入 router: {node.module}")
