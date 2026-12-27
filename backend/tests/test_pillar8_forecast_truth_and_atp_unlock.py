"""Pillar 8 核心深挖回归门禁测试：
1) 清除无实绩重叠的虚假恒定 +3.60 pp FVA 行，fva_audit 诚实输出 AI vs Naive 真实回测增益；
2) feature_registry 的 evt_weather_signal 默认开启，且关闭后即时剔除预测中的「实时天气修正」（真插拔）；
3) 营销/促销因子与已采纳正向商业事件同周重叠时自动去重，杜绝双计放大；
4) APS 动态在途物料时间窗（op_dynamic_atp_window）仅解锁 eta<=due 且在排程窗内齐套的工单，
   严守 start_date >= material_eta_date，并对晚到/无在途的真缺料（MO-2612-006/013）保持 KB-010 硬拦截。
"""

from __future__ import annotations

from backend.app.db import migrations
from backend.app.db.connection import get_connection
from backend.app.services import aps, feature_registry, forecasting, fva_audit


def test_pillar8_fva_truth_no_fabricated_constant():
    with get_connection() as conn:
        migrations.repair_forecast_truth_tables(conn)
        conn.commit()
        non_null_ev = conn.execute(
            "SELECT COUNT(*) FROM sku_model_selection WHERE wape_with_events IS NOT NULL"
        ).fetchone()[0]
        assert non_null_ev == 0, f"无未来出库实绩重叠时 wape_with_events 应诚实留空，实际={non_null_ev}"

        rep = fva_audit.get_fva_audit_report(conn)
        sm = rep["summary"]
        assert sm["event_fva_realized"] is False
        assert sm["measured_sku_count"] == 0
        assert float(sm["avg_ai_wape"]) > 0.0
        assert float(sm["model_vs_naive_gain_pp"]) > 0.0
        assert "54 款正向" not in str(sm["headline"])
        assert "Naive" in str(sm["headline"])


def test_pillar8_weather_feature_switch_truly_gates_forecast():
    with get_connection() as conn:
        migrations.repair_forecast_truth_tables(conn)
        ff = feature_registry.get_active_feature_flags(conn)
        wx_flag = ff.get("evt_weather_signal")
        assert wx_flag is not None and bool(wx_flag["enabled"]) is True
        assert str(wx_flag["effective_mode"]) != "off"

        # 注入一条确定性天气因子，验证开关开启计入 / 关闭即刻剔除（强制回滚，严禁污染共享库）
        try:
            ent = conn.execute("SELECT active_version FROM enterprise_config WHERE id = 1").fetchone()
            ver = str(ent["active_version"]) if ent else "v1.0"
            sample = conn.execute(
                "SELECT sku_id, sku_name, week_start FROM forecast_baseline WHERE version = ? LIMIT 1",
                (ver,),
            ).fetchone()
            assert sample is not None
            sid, ws = str(sample["sku_id"]), str(sample["week_start"])
            conn.execute(
                """
                INSERT INTO factor_pool (factor_name, factor_type, is_whitelisted, verdict, correlation, notes)
                VALUES ('实时天气修正', '外部环境', 1, '入池', 0.42, 'test')
                ON CONFLICT(factor_name) DO UPDATE SET is_whitelisted = 1, verdict = '入池'
                """
            )
            conn.execute("DELETE FROM factor_contributions WHERE sku_id = ? AND week_start = ? AND factor_name = '实时天气修正'", (sid, ws))
            conn.execute(
                "INSERT INTO factor_contributions (version, week_start, sku_id, sku_name, factor_name, factor_type, delta_qty, direction, notes) VALUES (?,?,?,?,?,?,?,?,?)",
                (ver, ws, sid, str(sample["sku_name"]), "实时天气修正", "外部环境", 120.0, "正向", "p8 test"),
            )
            rows_on = forecasting._get_three_layer_weekly_rows_uncached(conn, version=ver, sku_id=sid)
            r_on = next(x for x in rows_on if x["week_start"] == ws)

            conn.execute("UPDATE planning_feature_registry SET enabled = 0, mode = 'off' WHERE feature_key = 'evt_weather_signal'")
            rows_off = forecasting._get_three_layer_weekly_rows_uncached(conn, version=ver, sku_id=sid)
            r_off = next(x for x in rows_off if x["week_start"] == ws)

            assert float(r_on["base_factor_qty"]) != float(r_off["base_factor_qty"]), "关闭 evt_weather_signal 必须即时剔除天气因子贡献"
        finally:
            conn.rollback()


def test_pillar8_promo_factor_deduplicated_against_adopted_events():
    with get_connection() as conn:
        rows = forecasting._get_three_layer_weekly_rows_uncached(conn)
        dedup_rows = [r for r in rows if float(r.get("promo_dedup_qty") or 0.0) > 0.0]
        assert len(dedup_rows) > 0, "当周同时存在已采纳正向事件与营销因子时应自动去重"
        for r in dedup_rows:
            assert float(r["event_qty"]) > 0.0
            assert float(r["current_qty"]) >= 0.0
            expected = max(0.0, round(float(r["baseline_qty"]) + float(r["factor_qty"]) + float(r["event_qty"]) + float(r["manual_adj_qty"]), 1))
            assert abs(float(r["current_qty"]) - expected) <= 0.2


def test_pillar8_aps_dynamic_atp_unlock_respects_eta_and_kb010():
    with get_connection() as conn:
        migrations.repair_forecast_truth_tables(conn)
        op_row = conn.execute(
            "SELECT is_enabled FROM aps_orchestration_operators WHERE op_id = 'op_dynamic_atp_window'"
        ).fetchone()
        assert op_row is not None and int(op_row["is_enabled"] or 0) == 1

        # 注入 1 笔确定性在途物料齐套（eta=2026-12-12 <= due=2026-12-16）的缺料单，验证任意干净库均能精准解锁
        try:
            conn.execute(
                """
                INSERT OR REPLACE INTO work_orders
                (mo_id, sku_id, sku_name, factory_code, line_code, plan_qty, plan_hours, due_date, priority,
                 kitting_status, shortage_detail, is_frozen, is_locked, material_eta_date, material_usable_date)
                SELECT 'MO-P8-ATP-TEST', sku_id, sku_name, factory_code, main_line, 200.0, 2.0, '2026-12-16', '高',
                       '缺料', '在途PO校验单', 0, 0, '2026-12-12', '2026-12-12'
                FROM skus WHERE sku_id = 'SKU-1002' LIMIT 1
                """
            )
            # 确保 SKU-1002 关联物料存在真实 in_transit > 0 与 eta_date
            conn.execute(
                "UPDATE material_inventory SET in_transit = CASE WHEN in_transit > 0 THEN in_transit ELSE 1000.0 END, eta_date = CASE WHEN COALESCE(eta_date,'') != '' THEN eta_date ELSE '2026-12-12' END WHERE material_id IN (SELECT material_id FROM bom_items WHERE sku_id = 'SKU-1002')"
            )

            res = aps._get_aps_overview_uncached(conn, horizon_days=14, solver_mode="cpsat")
            ap = res["active_plan"]
            items = ap["items"]

            unlocked = [it for it in items if it.get("atp_unlocked")]
            assert int(ap["atp_unlocked_jobs"]) >= 1, f"预期至少解锁 1 笔在途齐套<=交期的工单，实际={ap['atp_unlocked_jobs']}"
            assert len(unlocked) == int(ap["atp_unlocked_jobs"])
            p8_item = next((it for it in items if it["mo_id"] == "MO-P8-ATP-TEST"), None)
            assert p8_item is not None and p8_item.get("atp_unlocked") is True
            assert "在途物料" in str(p8_item.get("reason") or "")
            for it in unlocked:
                eta = str(it.get("material_eta_date") or "")
                st = str(it.get("start_date") or "")
                due = str(it.get("due_date") or "")
                assert eta != "" and eta <= due, f"解锁工单 ETA 不应晚于交期: {it['mo_id']} eta={eta} due={due}"
                if st:
                    assert st >= eta, f"解锁工单开工日不得早于到料日: {it['mo_id']} start={st} eta={eta}"

            # 到料晚于交期的真缺料必须继续被 KB-010 硬拦截
            still_short_ids = {str(it["mo_id"]) for it in items if it["status"] == "缺料待排"}
            assert "MO-2612-006" in still_short_ids
            assert "MO-2612-013" in still_short_ids
        finally:
            conn.rollback()
