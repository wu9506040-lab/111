"""Wave 6 架构演进回归：需求与预测三表（sales_history / forecast_baseline / factor_pool）与 SKU 主数据（skus）仓储收口。

验证：
1. sales_history / skus / forecast_baseline / factor_pool 在 backend/app/services/ 下均已 0 多写；
2. sku_repo 的新品建档、CRUD 合并、导入保值合并、字段白名单校验及单价/成本/毛利率更新均严格成立；
3. demand_forecast_repo 对历史销量清洗/红冲/出货回写/快照还原、预测基线缩放/清零/补种与因子池全生命周期均严格成立。
"""

from __future__ import annotations

import sqlite3

import pytest

from backend.app.db.repositories import demand_forecast_repo, sku_repo
from backend.tests.test_wave0_ratchets import scan_multi_writer_tables


def _make_memory_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE skus (
            sku_id TEXT PRIMARY KEY,
            sku_name TEXT,
            brand TEXT DEFAULT '',
            category TEXT DEFAULT '',
            main_channel TEXT DEFAULT '',
            second_channel TEXT DEFAULT '',
            main_channel_share REAL DEFAULT 1.0,
            main_line TEXT DEFAULT '',
            factory_code TEXT DEFAULT 'DG',
            unit TEXT DEFAULT '箱',
            shelf_life_days INTEGER DEFAULT 180,
            launch_date TEXT DEFAULT '',
            demand_class TEXT DEFAULT 'B-Y',
            owner TEXT DEFAULT '',
            status TEXT DEFAULT '在售',
            seasonality_amp REAL DEFAULT 0.15,
            confidence_band REAL DEFAULT 0.25,
            notes TEXT DEFAULT '',
            unit_price REAL DEFAULT 0.0,
            unit_cost REAL DEFAULT 0.0,
            gross_margin REAL DEFAULT 0.0
        );
        CREATE TABLE sales_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            week_start TEXT,
            week_end TEXT,
            sku_id TEXT,
            sku_name TEXT,
            category TEXT,
            channel TEXT,
            order_qty REAL,
            raw_qty REAL,
            clean_adj REAL DEFAULT 0.0,
            actual_qty REAL,
            stockout_days INTEGER DEFAULT 0,
            is_duplicate TEXT DEFAULT '否',
            quality_flag TEXT DEFAULT '正常',
            anomaly_note TEXT DEFAULT '',
            uncensored_qty REAL,
            clean_batch_id TEXT DEFAULT '',
            unit_price REAL DEFAULT 0.0
        );
        CREATE TABLE forecast_baseline (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            version TEXT NOT NULL,
            week_start TEXT NOT NULL,
            week_end TEXT,
            month_key TEXT,
            sku_id TEXT NOT NULL,
            sku_name TEXT,
            category TEXT,
            main_channel TEXT,
            baseline_qty REAL,
            ci_lower REAL,
            ci_upper REAL,
            ci_level TEXT,
            selected_model TEXT,
            history_weeks INTEGER,
            backtest_wape REAL,
            notes TEXT,
            UNIQUE(version, sku_id, week_start)
        );
        CREATE TABLE factor_pool (
            factor_name TEXT PRIMARY KEY,
            factor_type TEXT,
            is_whitelisted INTEGER DEFAULT 0,
            correlation REAL,
            vif REAL,
            verdict TEXT,
            verdict_reason TEXT,
            verdict_date TEXT,
            owner TEXT,
            affected_models TEXT DEFAULT '',
            notes TEXT DEFAULT ''
        );
        """
    )
    return conn


def test_wave6_demand_and_sku_tables_zero_multi_writer_in_services() -> None:
    mw = scan_multi_writer_tables()
    for tbl in ("sales_history", "skus", "forecast_baseline", "factor_pool"):
        assert tbl not in mw, f"{tbl} 仍存在多服务直写: {mw.get(tbl)}"


def test_sku_repo_crud_ingestion_preserve_and_whitelist() -> None:
    conn = _make_memory_db()
    sku_repo.insert_new_product_sku(
        conn,
        sku_id="SKU-9001",
        sku_name="新品曲奇",
        brand="鼎峰",
        category="糕点",
        main_channel="电商",
        main_line="L1",
        factory_code="DG",
        unit="箱",
        shelf_life_days=180,
        launch_date="2026-12-07",
        owner="测试员",
        notes="快速建档",
    )
    sku_repo.update_sku_price_cost(conn, "SKU-9001", 100.0, 60.0)
    sku_repo.update_sku_cost_margin(conn, "SKU-9001", 62.0, 0.38)

    # 导入 upsert 时若新价为 0，应保留原有单价与成本
    sku_repo.upsert_sku_from_ingestion(
        conn,
        sku_id="SKU-9001",
        sku_name="新品曲奇升级版",
        category="",
        main_line="",
        factory_code="DG",
        main_channel="",
        unit="盒",
        shelf_life_days=240,
        status="",
        demand_class="A-X",
        unit_price=0.0,
        unit_cost=0.0,
        gross_margin=0.0,
    )
    row = conn.execute("SELECT * FROM skus WHERE sku_id = 'SKU-9001'").fetchone()
    assert row["sku_name"] == "新品曲奇升级版"
    assert row["category"] == "糕点"
    assert row["unit"] == "盒"
    assert float(row["unit_price"]) == pytest.approx(100.0)
    assert float(row["unit_cost"]) == pytest.approx(62.0)
    assert float(row["gross_margin"]) == pytest.approx(0.38)

    sku_repo.update_sku_unit(conn, "SKU-9001", "箱")
    assert conn.execute("SELECT unit FROM skus WHERE sku_id = 'SKU-9001'").fetchone()["unit"] == "箱"

    with pytest.raises(ValueError, match="非法更新列"):
        sku_repo.update_sku_fields(conn, "SKU-9001", {"nonexistent_col": 1})

    sku_repo.delete_sku(conn, "SKU-9001")
    assert conn.execute("SELECT COUNT(*) FROM skus WHERE sku_id = 'SKU-9001'").fetchone()[0] == 0


def test_demand_forecast_repo_sales_history_lifecycle_and_restore() -> None:
    conn = _make_memory_db()
    sku_repo.upsert_sku_master(
        conn,
        sku_id="SKU-1001",
        sku_name="酥心糖",
        brand="鼎峰",
        category="糖果",
        main_channel="电商",
        main_line="L1",
        factory_code="DG",
        unit="箱",
        shelf_life_days=365,
        demand_class="A-X",
        status="在售",
        unit_price=88.0,
        unit_cost=45.0,
        gross_margin=0.4886,
        owner="计划员",
    )

    rid1 = demand_forecast_repo.insert_sales_history_row(
        conn,
        week_start="2026-11-30",
        week_end="2026-12-06",
        sku_id="SKU-1001",
        sku_name="酥心糖",
        category="糖果",
        channel="电商",
        order_qty=-10.0,
        raw_qty=-10.0,
        clean_adj=0.0,
        actual_qty=-10.0,
    )
    demand_forecast_repo.zero_out_negative_sales_row(
        conn, rid1, clean_adj=10.0, anomaly_note="KB-005 负值归零清洗"
    )
    r1 = conn.execute("SELECT * FROM sales_history WHERE id = ?", (rid1,)).fetchone()
    assert float(r1["actual_qty"]) == 0.0
    assert float(r1["order_qty"]) == 0.0
    assert float(r1["raw_qty"]) == -10.0  # 原值留痕

    rid2 = demand_forecast_repo.insert_sales_history_row(
        conn,
        week_start="2026-12-07",
        week_end="2026-12-13",
        sku_id="SKU-1001",
        sku_name="酥心糖",
        category="糖果",
        channel="电商",
        order_qty=100.0,
        raw_qty=100.0,
        clean_adj=0.0,
        actual_qty=100.0,
    )
    demand_forecast_repo.deduct_sales_history_redflush(
        conn, rid2, new_actual_qty=80.0, deduct_qty=20.0, batch_id="B01"
    )
    demand_forecast_repo.accumulate_shipment_writeback(
        conn, rid2, new_qty=120.0, anomaly_note="出货回写"
    )
    demand_forecast_repo.backfill_missing_unit_prices_from_skus(conn)
    r2 = conn.execute("SELECT * FROM sales_history WHERE id = ?", (rid2,)).fetchone()
    assert float(r2["actual_qty"]) == 120.0
    assert float(r2["raw_qty"]) == 120.0
    assert float(r2["unit_price"]) == pytest.approx(88.0)

    with pytest.raises(ValueError, match="非法更新列"):
        demand_forecast_repo.update_sales_history_by_id(conn, rid2, {"bad_col": 1})

    # 快照精确还原：先拍快照，再新增一行并改旧行，最后恢复
    snap = [dict(r) for r in conn.execute("SELECT * FROM sales_history ORDER BY id").fetchall()]
    demand_forecast_repo.insert_sales_history_row(
        conn,
        week_start="2026-12-14",
        week_end="2026-12-20",
        sku_id="SKU-1001",
        sku_name="酥心糖",
        category="糖果",
        channel="电商",
        order_qty=50.0,
        raw_qty=50.0,
        actual_qty=50.0,
    )
    demand_forecast_repo.update_sales_history_by_id(conn, rid2, {"actual_qty": 999.0})
    extra_cnt, reinserted = demand_forecast_repo.restore_sales_history_rows(conn, snap)
    assert extra_cnt == 1
    assert reinserted == 0
    assert float(conn.execute("SELECT actual_qty FROM sales_history WHERE id = ?", (rid2,)).fetchone()["actual_qty"]) == 120.0


def test_demand_forecast_repo_baseline_and_factor_pool() -> None:
    conn = _make_memory_db()
    sku_repo.upsert_sku_master(
        conn,
        sku_id="SKU-1001",
        sku_name="酥心糖",
        brand="鼎峰",
        category="糖果",
        main_channel="电商",
        main_line="L1",
        factory_code="DG",
        unit="箱",
        shelf_life_days=365,
        demand_class="A-X",
        status="在售",
        unit_price=88.0,
        unit_cost=45.0,
        gross_margin=0.4886,
        owner="计划员",
    )
    demand_forecast_repo.upsert_forecast_baseline_row(
        conn,
        version="v1.0",
        week_start="2026-12-07",
        week_end="2026-12-13",
        month_key="2026-12",
        sku_id="SKU-1001",
        sku_name="酥心糖",
        category="糖果",
        main_channel="电商",
        baseline_qty=1000.0,
        ci_lower=850.0,
        ci_upper=1150.0,
        ci_level="80%",
        selected_model="LightGBM",
        history_weeks=52,
        backtest_wape=0.08,
        notes="测试",
    )
    demand_forecast_repo.seed_v09_from_v10(conn)
    v09 = conn.execute("SELECT baseline_qty FROM forecast_baseline WHERE version='v0.9'").fetchone()
    assert float(v09["baseline_qty"]) == pytest.approx(965.0)

    demand_forecast_repo.scale_forecast_baseline(conn, 1.1, version="v1.0", factory="DG", category="糖果")
    v10 = conn.execute("SELECT id, baseline_qty FROM forecast_baseline WHERE version='v1.0'").fetchone()
    assert float(v10["baseline_qty"]) == pytest.approx(1100.0)

    demand_forecast_repo.zero_forecast_baseline_for_sku(conn, "SKU-1001")
    assert float(conn.execute("SELECT baseline_qty FROM forecast_baseline WHERE id=?", (v10["id"],)).fetchone()["baseline_qty"]) == 0.0

    # factor_pool
    assert demand_forecast_repo.insert_factor_if_absent(
        conn,
        factor_name="大促指数",
        factor_type="商业事件",
        is_whitelisted=0,
        verdict="待检验",
        verdict_reason="初始化",
        verdict_date="2026-12-07",
        owner="计划员",
        notes="",
    ) is True
    assert demand_forecast_repo.insert_factor_if_absent(
        conn,
        factor_name="大促指数",
        factor_type="商业事件",
        is_whitelisted=0,
        verdict="待检验",
        verdict_reason="重复",
        verdict_date="2026-12-07",
        owner="计划员",
        notes="",
    ) is False

    demand_forecast_repo.publish_factor_to_pool(conn, "大促指数", "2026-12-08")
    fp = conn.execute("SELECT is_whitelisted, verdict FROM factor_pool WHERE factor_name='大促指数'").fetchone()
    assert int(fp["is_whitelisted"]) == 1
    assert fp["verdict"] == "已入池"

    demand_forecast_repo.delete_factor(conn, "大促指数")
    assert conn.execute("SELECT COUNT(*) FROM factor_pool WHERE factor_name='大促指数'").fetchone()[0] == 0
