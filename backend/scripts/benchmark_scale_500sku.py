"""500-SKU × 30 产线 × 90 天规模压力基准测试（隔离临时库，零污染生产/演示库）。

验证核心工业引擎在中型集团规模下的真实延迟与数值/守恒正确性：
  1. rate_resolver.load_effective_rates (SLA < 500ms)
  2. mrp_engine.compute_time_phased_mrp (90d, SLA < 4,000ms)
  3. supplier_sourcing.optimize_dual_sourcing_mrp (90d, SLA < 5,000ms)
  4. network_cost_optimizer.optimize_multi_plant_network (8w, SLA < 3,000ms)
  5. rolling_simulator.run_rolling_horizon_pk (8w, SLA < 4,000ms & drift <= 0.01)
  6. aps_cpsat.optimize_cross_line_precedence_cpsat (120 jobs, 10 lines, SLA < 5,000ms & 0 violations)
"""

from __future__ import annotations

import random
import sqlite3
import sys
import tempfile
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.services import (
    aps_cpsat,
    mrp_engine,
    network_cost_optimizer,
    rate_resolver,
    rolling_simulator,
    supplier_sourcing,
)


def _build_500sku_db(db_path: Path) -> sqlite3.Connection:
    from backend.app.db import connection, migrations

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    connection.init_schema(conn) if hasattr(connection, "init_schema") else conn.executescript((ROOT / "backend" / "app" / "db" / "schema.sql").read_text(encoding="utf-8"))
    migrations.ensure_v4_schema_columns(conn)
    migrations.ensure_stage3_schema(conn) if hasattr(migrations, "ensure_stage3_schema") else None
    migrations.ensure_v15_2_industrial_schema(conn)
    # Ensure unit_price/unit_cost/moq exist even on minimal schema.sql
    for ddl in (
        "ALTER TABLE skus ADD COLUMN unit_price REAL DEFAULT 60.0",
        "ALTER TABLE skus ADD COLUMN unit_cost REAL DEFAULT 38.0",
        "ALTER TABLE material_inventory ADD COLUMN moq REAL DEFAULT 500.0",
        "ALTER TABLE warehouses ADD COLUMN freight_per_truck REAL DEFAULT 10500.0",
        "ALTER TABLE warehouses ADD COLUMN cases_per_truck REAL DEFAULT 1500.0",
        "ALTER TABLE work_orders ADD COLUMN exec_status TEXT DEFAULT '未开工'",
        "ALTER TABLE work_orders ADD COLUMN kitting_status TEXT DEFAULT '齐套'",
        "ALTER TABLE work_orders ADD COLUMN completed_qty REAL DEFAULT 0.0",
        "ALTER TABLE work_orders ADD COLUMN is_frozen INTEGER DEFAULT 0",
        "ALTER TABLE work_orders ADD COLUMN is_locked INTEGER DEFAULT 0",
        "ALTER TABLE bom_stage_precedence ADD COLUMN transfer_batch_ratio REAL DEFAULT 0.0",
    ):
        try:
            conn.execute(ddl)
        except sqlite3.OperationalError:
            pass

    rng = random.Random(2026)
    base_dt = date(2026, 12, 7)
    facs = [("F1", "华南一厂", "东莞"), ("F2", "华南二厂", "佛山"), ("F3", "华东三厂", "苏州"), ("F4", "华北四厂", "天津"), ("F5", "西南五厂", "成都")]
    conn.executemany(
        "INSERT OR REPLACE INTO factories (factory_code, factory_name, location, status) VALUES (?,?,?,'启用')",
        facs,
    )
    whs = [
        (f"WH-{i}", f"分仓{i}", "CDC" if i == 1 else "RDC", ["华南", "华东", "华北", "东北", "西南", "华中"][i % 6], 120000.0, 0.0 if i == 1 else 10800.0, 1500.0, 1)
        for i in range(1, 11)
    ]
    conn.executemany(
        "INSERT OR REPLACE INTO warehouses (warehouse_code, warehouse_name, role, region, capacity_cases, freight_per_truck, cases_per_truck, is_active) VALUES (?,?,?,?,?,?,?,?)",
        whs,
    )

    # 30 production lines across 5 factories
    lines = []
    for i in range(1, 31):
        fc = facs[(i - 1) % 5][0]
        cat = ["糕点", "饮料", "糖果", "零食", "礼盒"][(i - 1) % 5]
        lines.append((f"L{i}", f"L{i} {cat}线", fc, cat, 6, 12.0, 72.0, 220.0, 0.9, 198.0, 20.0, "启用"))
    conn.executemany(
        "INSERT OR REPLACE INTO production_lines (line_code, line_name, factory_code, category, workdays_per_wk, hours_per_day, weekly_hours, std_rate, eff_ratio, net_rate, changeover_min, status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        lines,
    )

    # 5 processes
    procs = [(f"P{i}", f"工艺{i}", ["糕点", "饮料", "糖果", "零食", "礼盒"][i - 1], 210.0, 1.0) for i in range(1, 6)]
    conn.executemany(
        "INSERT OR REPLACE INTO processes (process_code, process_name, category, default_rate, process_eff_factor) VALUES (?,?,?,?,?)",
        procs,
    )

    # 500 SKUs + 1,000 sku_line_rates + warehouse stock
    sku_rows = []
    rate_rows = []
    stock_rows = []
    for i in range(1, 501):
        sid = f"SKU-{i:04d}"
        fc = facs[(i - 1) % 5][0]
        cat = ["糕点", "饮料", "糖果", "零食", "礼盒"][(i - 1) % 5]
        prim_lc = f"L{((i - 1) % 30) + 1}"
        alt_lc = f"L{((i + 4) % 30) + 1}"
        pcode = f"P{((i - 1) % 5) + 1}"
        price = round(rng.uniform(45.0, 160.0), 1)
        cost = round(price * rng.uniform(0.55, 0.68), 1)
        sl = rng.choice([30, 45, 90, 120, 180])
        sku_rows.append((sid, f"测试品{i:04d}", "品牌A", cat, "KA商超", prim_lc, fc, "箱", sl, price, cost, "启用"))
        rate_rows.append((sid, prim_lc, round(rng.uniform(160.0, 260.0), 1), 1.0, 1, 1, pcode, 1.0, 0))
        rate_rows.append((sid, alt_lc, round(rng.uniform(140.0, 230.0), 1), 0.95, 0, 1, pcode, 0.98, 0))
        wk_d = round(rng.uniform(250.0, 900.0), 1)
        for w_idx in (0, 1, 2):
            wc = whs[(i + w_idx) % 10][0]
            stock_rows.append((wc, sid, round(wk_d * rng.uniform(0.8, 2.2), 1), round(wk_d * rng.uniform(0.0, 0.4), 1), round(wk_d * 0.5, 1), round(wk_d / 3.0, 1)))

    conn.executemany(
        "INSERT OR REPLACE INTO skus (sku_id, sku_name, brand, category, main_channel, main_line, factory_code, unit, shelf_life_days, unit_price, unit_cost, status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        sku_rows,
    )
    conn.executemany(
        "INSERT OR REPLACE INTO sku_line_rates (sku_id, line_code, net_rate, eff_factor, is_primary, is_enabled, process_code, sku_maturity_factor, manual_rate_override) VALUES (?,?,?,?,?,?,?,?,?)",
        rate_rows,
    )
    conn.executemany(
        "INSERT OR REPLACE INTO warehouse_sku_stock (warehouse_code, sku_id, on_hand, in_transit, safety_stock, avg_wk_demand) VALUES (?,?,?,?,?,?)",
        stock_rows,
    )

    # 200 materials + 1,200 BOM items
    mat_rows = []
    for i in range(1, 201):
        mid = f"M-{i:04d}"
        moq = float(rng.choice([500, 1000, 2000, 5000]))
        mat_rows.append((mid, f"物料{i:04d}", "原料" if i % 2 else "包材", "kg" if i % 2 else "个", round(rng.uniform(500.0, 8000.0), 1), round(rng.uniform(800.0, 3000.0), 1), round(rng.uniform(0.0, 1500.0), 1), "", rng.randint(4, 12), f"供应商{(i % 20) + 1}", moq))
    conn.executemany(
        "INSERT OR REPLACE INTO material_inventory (material_id, material_name, material_type, unit, on_hand, safety_stock, in_transit, eta_date, lead_time_days, supplier, moq) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        mat_rows,
    )

    bom_rows = []
    for i in range(1, 501):
        sid = f"SKU-{i:04d}"
        for k in range(3):
            mid = f"M-{((i * 3 + k) % 200) + 1:04d}"
            bom_rows.append((sid, f"测试品{i:04d}", mid, f"物料{mid[2:]}", "kg", round(rng.uniform(0.2, 2.5), 2), 0.015))
    conn.executemany(
        "INSERT INTO bom_items (sku_id, sku_name, material_id, material_name, unit, usage_per_unit, scrap_rate) VALUES (?,?,?,?,?,?,?)",
        bom_rows,
    )

    # 450 open work orders across 30 lines
    wo_rows = []
    for i in range(1, 451):
        sid = f"SKU-{i:04d}"
        fc = facs[(i - 1) % 5][0]
        lc = f"L{((i - 1) % 30) + 1}"
        due = (base_dt + timedelta(days=rng.randint(2, 45))).isoformat()
        qty = round(rng.uniform(400.0, 1800.0), 0)
        rate = 198.0
        wo_rows.append((f"MO-B-{i:04d}", sid, f"测试品{i:04d}", lc, fc, qty, round(qty / rate, 2), rate, due, "未开工", "齐套"))
    conn.executemany(
        "INSERT OR REPLACE INTO work_orders (mo_id, sku_id, sku_name, line_code, factory_code, plan_qty, plan_hours, net_rate, due_date, exec_status, kitting_status) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        wo_rows,
    )

    # 20 BOM stage precedence rules
    prec_rows = [(f"SKU-{i:04d}", f"SKU-{i + 20:04d}", 2.0, 36.0, "转移批搭接测试", 0.35) for i in range(1, 21)]
    conn.executemany(
        "INSERT INTO bom_stage_precedence (fg_sku_id, semi_sku_id, min_lag_hours, max_lag_hours, stage_note, transfer_batch_ratio) VALUES (?,?,?,?,?,?)",
        prec_rows,
    )
    return conn


def run_benchmark() -> tuple[bool, list[dict[str, Any]]]:
    checks: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        db_file = Path(tmp) / "scale_500.db"
        conn = _build_500sku_db(db_file)
        try:
            conn.commit()
        finally:
            conn.close()
        ro = sqlite3.connect(str(db_file))
        ro.row_factory = sqlite3.Row
        ro.execute("PRAGMA query_only = ON")

        def _bench(name: str, sla_ms: float, fn: Any) -> Any:
            t0 = time.perf_counter()
            out = fn()
            ms = (time.perf_counter() - t0) * 1000.0
            passed = ms <= sla_ms
            checks.append({"name": name, "elapsed_ms": round(ms, 1), "sla_ms": sla_ms, "pass": passed})
            return out

        _bench("rate_resolver (500 SKU / 1000 pairs)", 500.0, lambda: rate_resolver.load_effective_rates(ro, factory="all"))
        _bench("mrp_engine (90d / 450 MO / 200 mat)", 4000.0, lambda: mrp_engine.compute_time_phased_mrp(ro, factory="all", horizon_days=90))
        _bench("supplier_sourcing (dual-source + tier)", 5000.0, lambda: supplier_sourcing.optimize_dual_sourcing_mrp(ro, factory="all", horizon_days=90))
        _bench("network_cost_optimizer (5 plant × 10 wh)", 3000.0, lambda: network_cost_optimizer.optimize_multi_plant_network(ro, weeks=8, allow_mold_transfer=True))
        sim = _bench("rolling_simulator (500 SKU × 8w PK)", 4000.0, lambda: rolling_simulator.run_rolling_horizon_pk(ro, factory="all", weeks=8, seed=42))
        checks.append({
            "name": "rolling_simulator mass conservation",
            "elapsed_ms": round(float(sim["max_conservation_drift"]), 6),
            "sla_ms": 0.01,
            "pass": bool(sim["conservation_verified"]),
        })

        # CP-SAT 120 jobs across 10 lines + BOM stage precedence
        line_jobs: dict[str, list[dict[str, Any]]] = {}
        for i in range(1, 121):
            lc = f"L{((i - 1) % 10) + 1}"
            sid = f"SKU-{((i - 1) % 40) + 1:04d}"
            line_jobs.setdefault(lc, []).append({
                "mo_id": f"MO-C-{i:03d}",
                "sku_id": sid,
                "sku_name": f"品{sid}",
                "line_code": lc,
                "plan_hours": 4.0 + (i % 5),
                "due_date": (date(2026, 12, 7) + timedelta(days=3 + (i % 10))).isoformat(),
                "plan_qty": 800.0,
            })
        hpd = {f"L{k}": 12.0 for k in range(1, 11)}
        _, _, meta = _bench(
            "aps_cpsat (120 jobs / 10 lines / BOM prec)",
            5000.0,
            lambda: aps_cpsat.optimize_cross_line_precedence_cpsat(
                line_jobs,
                routing_map={},
                asym_map={},
                week_start=date(2026, 12, 7),
                hours_per_day_map=hpd,
                time_limit_sec=2.5,
                conn=ro,
            ),
        )
        checks.append({
            "name": f"aps_cpsat precedence_violations ({meta.get('solver_status')})",
            "elapsed_ms": float(meta.get("precedence_violations", 0)),
            "sla_ms": 0.0,
            "pass": int(meta.get("precedence_violations", 0)) == 0,
        })
        ro.close()

    all_ok = all(c["pass"] for c in checks)
    return all_ok, checks


def main() -> int:
    ok_all, checks = run_benchmark()
    print("=== 500-SKU × 30 Lines × 90 Days Enterprise Scale Benchmark ===")
    for c in checks:
        flag = "PASS" if c["pass"] else "FAIL"
        print(f"  [{flag}] {c['name']:<44} {c['elapsed_ms']:>8} / SLA {c['sla_ms']}")
    print(f"OVERALL: {'PASS' if ok_all else 'FAIL'}")
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
