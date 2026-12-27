"""Pillar 7 核心深挖回归门禁测试：
1) model_pool 与 sku_model_selection 真实胜出一致、FVA 算术严格自洽、PRAGMA query_only=ON 可安全叠加；
2) factor_pool 无冲突天气行，供应侧「产能约束」严禁入白名单且 0 贡献污染；
3) 三层预测明细真实产生同类促销蚕食（cannibal_qty < 0）、促后回落与边际因子 ±35% 护栏，且 0 负预测；
4) 天气因子按分仓需求份额多区域消费地加权，get_business_context 支持 PRAGMA query_only=ON；
5) APS 自动跨线救火消除可救延期/溢出，明确给出 delay_reason，热求解稳定无 fallback 且 0 模具冲突；
6) aps_pegging 工序节拍联动三层 rate_resolver 倍率且非食品行业包 0 处「食品」文案泄漏。
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.db import migrations
from backend.app.db.connection import db_read_session, get_connection
from backend.app.services import aps, aps_pegging, forecasting, weather


def test_pillar7_model_pool_fva_and_factor_pool_hygiene():
    with get_connection() as conn:
        migrations.repair_forecast_truth_tables(conn)
        conn.commit()

        # 1) FVA 算术不变量
        mismatches = conn.execute(
            """
            SELECT sku_id, wape_baseline, wape_with_events, fva
            FROM sku_model_selection
            WHERE wape_with_events IS NOT NULL
              AND ABS(COALESCE(fva, 0.0) - (COALESCE(wape_baseline, 0.0) - wape_with_events)) > 0.15
            """
        ).fetchall()
        assert len(mismatches) == 0, f"发现矛盾 FVA 行: {[dict(r) for r in mismatches[:5]]}"

        # 2) model_pool 头名与真实胜出模型一致
        top_win = conn.execute(
            """
            SELECT m.selected_model, COUNT(*) AS c
            FROM sku_model_selection m
            JOIN skus s ON s.sku_id = m.sku_id
            WHERE COALESCE(s.status, '在售') != '停产'
            GROUP BY m.selected_model
            ORDER BY c DESC
            LIMIT 1
            """
        ).fetchone()
        assert top_win is not None
        selected_rows = conn.execute("SELECT model_name, notes FROM model_pool WHERE status = '选中'").fetchall()
        assert len(selected_rows) == 1
        assert str(selected_rows[0]["model_name"]) == str(top_win["selected_model"])
        assert "胜出" in str(selected_rows[0]["notes"])
        assert not conn.execute("SELECT 1 FROM model_pool WHERE status = '超时降级'").fetchone()

        # 3) factor_pool 无冲突天气行，供应侧「产能约束」严禁进入白名单
        wx_rows = conn.execute(
            "SELECT factor_name, is_whitelisted FROM factor_pool WHERE factor_name IN ('天气', '实时天气修正')"
        ).fetchall()
        assert len(wx_rows) == 1, f"factor_pool 存在重复/冲突天气行: {[dict(r) for r in wx_rows]}"
        cap_row = conn.execute(
            "SELECT is_whitelisted, verdict FROM factor_pool WHERE factor_name = '产能约束'"
        ).fetchone()
        if cap_row is not None:
            assert int(cap_row["is_whitelisted"] or 0) == 0
            assert "供应" in str(cap_row["verdict"] or "")
        assert conn.execute("SELECT COUNT(*) FROM factor_contributions WHERE factor_name = '产能约束'").fetchone()[0] == 0

    # 4) 只读连接 PRAGMA query_only=ON 叠加 model_pool 安全
    with db_read_session() as rconn:
        raw_models = [dict(r) for r in rconn.execute("SELECT * FROM model_pool").fetchall()]
        overlaid = forecasting.overlay_model_pool_live(rconn, raw_models)
        assert len(overlaid) == len(raw_models)
        assert overlaid[0]["status"] == "选中"
        assert int(overlaid[0]["win_count"]) >= 1


def test_pillar7_cannibalization_pantry_dip_and_factor_guardrail():
    with get_connection() as conn:
        rows = forecasting._get_three_layer_weekly_rows_uncached(conn)
        assert len(rows) > 0
        cann_nz = [r for r in rows if float(r.get("cannibal_qty") or 0.0) < 0.0]
        capped_rows = [r for r in rows if bool(r.get("factor_capped"))]
        neg_cur = [r for r in rows if float(r.get("current_qty") or 0.0) < 0.0]
        assert len(cann_nz) > 0, "启用促销蚕食后应存在真实负向 cannibal_qty"
        assert len(neg_cur) == 0, "最终预测值绝不应出现负数"
        # 验证边际因子叠加护栏：启用截断的行必须满足 |base_factor_qty| <= 0.35 * baseline_qty + 0.2
        for r in capped_rows:
            base = float(r.get("baseline_qty") or 0.0)
            bf = float(r.get("base_factor_qty") or 0.0)
            if base > 0:
                assert abs(bf) <= base * 0.35 + 0.2, f"因子护栏失效: {r}"


def test_pillar7_multi_region_weather_and_readonly_context(monkeypatch):
    with get_connection() as conn:
        has_wh = conn.execute(
            "SELECT COUNT(*) FROM warehouse_sku_stock WHERE COALESCE(avg_wk_demand, 0) > 0"
        ).fetchone()[0]
        assert has_wh > 0
        # 离线确定性注入：华南高温(32°C) vs 华东阴雨低温(6°C, 20mm)，验证按分仓需求份额加权而非仅取东莞工厂城市
        def _fake_chunked(_conn, *, location, start_date, end_date, force=False):
            from datetime import timedelta

            loc = str(location)
            if "东莞" in loc or "华南" in loc:
                tmax, tmin, precip = 32.0, 24.0, 0.0
            elif "上海" in loc or "嘉兴" in loc or "华东" in loc:
                tmax, tmin, precip = 10.0, 4.0, 18.0
            else:
                tmax, tmin, precip = 20.0, 14.0, 0.0
            days = []
            cur = start_date
            while cur <= end_date:
                days.append({
                    "date": cur.isoformat(),
                    "temp_mean": (tmax + tmin) / 2.0,
                    "temp_max": tmax,
                    "temp_min": tmin,
                    "precip_mm": precip,
                    "weather_code": 63 if precip >= 10 else 0,
                    "data_kind": "forecast",
                    "source_status": "live",
                })
                cur += timedelta(days=1)
            return {"location": {"name": loc, "display_name": loc}, "days": days, "data_kind": "forecast", "source": {"status": "live", "message": "mock"}}

        monkeypatch.setattr(weather, "_query_weather_chunked", _fake_chunked)
        weather.compute_business_weather(conn, force=False)
        weighted_rows = conn.execute(
            "SELECT sku_id, location, rule_note FROM weather_demand_adjustments WHERE rule_note LIKE '%消费地加权%' LIMIT 5"
        ).fetchall()
        assert len(weighted_rows) > 0, "应存在按分仓消费地需求权重加权的天气修正记录"
        assert "华南" in str(weighted_rows[0]["rule_note"]) and "华东" in str(weighted_rows[0]["rule_note"])

    with db_read_session() as rconn:
        ctx = weather.get_business_context(rconn)
        assert isinstance(ctx, dict)
        assert "totals" in ctx


def test_pillar7_aps_auto_rescue_speed_and_delay_reason():
    with get_connection() as conn:
        # 首次调用预热 OR-Tools，第二次测定热求解耗时
        aps._get_aps_overview_uncached(conn, horizon_days=14, solver_mode="cpsat")
        aps._APS_SOLVE_CACHE.clear()
        t0 = time.perf_counter()
        res = aps._get_aps_overview_uncached(conn, horizon_days=14, solver_mode="cpsat")
        wall_ms = (time.perf_counter() - t0) * 1000.0
        ap = res["active_plan"]
        sm = ap["solver_meta"]
        items = ap["items"]

        assert sm["solver_fallback"] is False, f"CP-SAT 不应降级: {sm}"
        assert sm["mold_conflicts"] == 0
        assert int(sm["solve_time_ms"]) < 7500, f"热求解耗时偏高: {sm['solve_time_ms']}ms (wall={wall_ms:.0f}ms)"
        assert int(ap["late_jobs"]) == 0, f"可救延期单未清零: late={ap['late_jobs']}"
        assert int(ap["rerouted_jobs"]) >= 1, "应至少自动跨线救火 1 笔工单"

        rescued_list = [it for it in items if str(it.get("rerouted_from") or "").strip()]
        assert len(rescued_list) >= 1, "应至少存在 1 笔带 rerouted_from 追溯标记的跨线救火工单"
        assert all(it["rerouted_from"] != it["line_code"] for it in rescued_list)
        mo2 = next((it for it in items if it["mo_id"] == "MO-2612-002"), None)
        assert mo2 is not None and mo2["on_time"] is True

        for it in items:
            if it["status"] in ("延期", "排不下") or (it["status"] == "已排产" and not it["on_time"]):
                assert str(it.get("delay_reason") or "").strip() != "", f"风险工单缺少明确 delay_reason: {it['mo_id']}"


def test_pillar7_pegging_three_tier_rate_and_discrete_pack_neutral(tmp_path: Path):
    db_file = tmp_path / "p7_discrete.db"
    conn = sqlite3.connect(str(db_file))
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(
            """
            CREATE TABLE enterprise_config (id INTEGER PRIMARY KEY, industry_tpl TEXT);
            INSERT INTO enterprise_config VALUES (1, 'discrete_mfg');
            CREATE TABLE system_kv (k TEXT PRIMARY KEY, val TEXT);
            INSERT INTO system_kv VALUES ('v126_active_industry_pack', '"discrete_mfg"');
            CREATE TABLE skus (sku_id TEXT PRIMARY KEY, sku_name TEXT, category TEXT, factory_code TEXT);
            INSERT INTO skus VALUES ('HW-01', '精密支架', '冲压件', 'F1');
            CREATE TABLE production_lines (line_code TEXT PRIMARY KEY, line_name TEXT, net_rate REAL, parallel_stations INTEGER, factory_code TEXT, status TEXT);
            INSERT INTO production_lines VALUES ('L1', '冲压一线', 100.0, 1, 'F1', '启用');
            CREATE TABLE processes (process_code TEXT PRIMARY KEY, default_rate REAL, process_eff_factor REAL);
            INSERT INTO processes VALUES ('STAMP', 100.0, 1.25);
            CREATE TABLE process_line_compat (process_code TEXT, line_code TEXT, priority INTEGER, is_enabled INTEGER);
            INSERT INTO process_line_compat VALUES ('STAMP', 'L1', 1, 1);
            CREATE TABLE sku_line_rates (
                sku_id TEXT, line_code TEXT, net_rate REAL, eff_factor REAL, is_primary INTEGER,
                is_enabled INTEGER, process_code TEXT, sku_maturity_factor REAL, manual_rate_override INTEGER
            );
            INSERT INTO sku_line_rates VALUES ('HW-01', 'L1', 100.0, 1.0, 1, 1, 'STAMP', 0.8, 0);
            CREATE TABLE routing_operations (
                sku_id TEXT, op_seq INTEGER, op_name TEXT, line_code TEXT, std_rate REAL,
                wait_after_hours REAL, max_wait_hours REAL, aux_resource TEXT, station_count INTEGER,
                crew_count INTEGER, mold_count INTEGER, process_code TEXT, notes TEXT
            );
            INSERT INTO routing_operations VALUES ('HW-01', 1, '高速冲压', 'L1', 100.0, 0.0, 0.0, '冲床', 1, 2, 1, 'STAMP', '');
            CREATE TABLE bom_items (id INTEGER PRIMARY KEY, sku_id TEXT, material_id TEXT, material_name TEXT, unit TEXT, usage_per_unit REAL, scrap_rate REAL);
            CREATE TABLE material_inventory (material_id TEXT PRIMARY KEY, material_name TEXT, on_hand REAL, in_transit REAL, eta_date TEXT, supplier TEXT);
            CREATE TABLE sales_orders (order_id TEXT PRIMARY KEY, customer TEXT, channel TEXT, sku_id TEXT, qty REAL, due_date TEXT, priority TEXT, status TEXT, linked_mo TEXT);
            """
        )
        # 1) 验证有 routing_operations 时联动三层节拍（100 * 1.25 * 1.0 * 0.8 = 100 -> 若改为 1.5 则 120）
        conn.execute("UPDATE processes SET process_eff_factor = 1.5 WHERE process_code = 'STAMP'")
        plan = {
            "items": [
                {
                    "mo_id": "MO-HW-1",
                    "sku_id": "HW-01",
                    "sku_name": "精密支架",
                    "category": "冲压件",
                    "line_code": "L1",
                    "plan_qty": 240.0,
                    "plan_hours": 2.4,
                    "net_rate": 120.0,
                    "due_date": "2027-01-10",
                    "status": "已排产",
                    "on_time": True,
                }
            ]
        }
        aps_pegging._enrich_food_pegging(conn, plan)
        op0 = plan["items"][0]["route_operations"][0]
        assert abs(float(op0["std_rate"]) - 120.0) < 0.01
        assert abs(float(op0["duration_hours"]) - 2.0) < 0.01
        assert "食品" not in str(plan["items"][0]["equipment"])

        # 2) 验证无 routing_operations 时回退模板文案不含「食品」
        conn.execute("DELETE FROM routing_operations")
        plan2 = {"items": [dict(plan["items"][0], route_operations=None)]}
        aps_pegging._enrich_food_pegging(conn, plan2)
        assert "食品" not in str(plan2["items"][0]["route_source"])
        assert "食品" not in str(plan2["items"][0]["equipment"])
    finally:
        conn.close()
