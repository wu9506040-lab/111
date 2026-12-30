"""Phase 2B regression gates: cross-page SSOT, out-of-sample backtest PoV, and sandbox speedup."""

from __future__ import annotations

import time

from backend.app.db.connection import db_session
from backend.app.services import (
    aps,
    cockpit,
    forecasting,
    sandbox_engine,
    sop_materials_kitting,
)


def test_cockpit_alt_mat_count_and_changeover_match_aps() -> None:
    with db_session() as conn:
        ck = cockpit.get_cockpit_overview(conn, factory="all")
        ap = aps.get_aps_overview(conn, factory="all", horizon_days=14, include_alternatives=False)["active_plan"]

        ck_setup = float((ck.get("kpis") or {}).get("aps_setup_cip_hours") or 0.0)
        ap_setup = round(float(ap.get("setup_hours") or 0.0) + float(ap.get("cip_hours") or 0.0), 1)
        assert ck_setup == ap_setup, f"Changeover mismatch: cockpit={ck_setup} vs aps={ap_setup}"

        alerts = {str(a.get("id")): a for a in (ck.get("alerts") or [])}
        if "ALT-INV" in alerts:
            inv_title = str(alerts["ALT-INV"].get("title") or "")
            assert "物理临期" in inv_title or "1/3" in inv_title, f"ALT-INV missing expiry scope: {inv_title}"

        if "ALT-MAT" in alerts:
            mat_title = str(alerts["ALT-MAT"].get("title") or "")
            assert "张工单待解" in mat_title or "张工单缺料" in mat_title


def test_materials_v3_no_duplicates_and_mrp_no_past_dates() -> None:
    with db_session() as conn:
        mats = sop_materials_kitting.get_materials_v3(conn, factory="all").get("materials") or []
        ids = [str(m.get("material_id")) for m in mats]
        assert len(ids) == len(set(ids)), "Duplicate material_id found in get_materials_v3"

        mrp = sop_materials_kitting.generate_procurement_requisitions(conn, factory="all")
        as_of = str(mrp.get("as_of_date") or "")
        for item in mrp.get("items") or []:
            lod = str(item.get("latest_order_date") or "")
            assert lod >= as_of, f"MRP {item.get('material_id')} has past latest_order_date={lod} < {as_of}"


def test_demand_overview_real_out_of_sample_benchmark() -> None:
    with db_session() as conn:
        ov = forecasting.get_demand_overview(conn, factory="all")
        bm = ov.get("benchmark")
        assert isinstance(bm, dict), "Missing benchmark in get_demand_overview"
        assert bm.get("has_backtest") is True
        assert int(bm.get("sku_count") or 0) > 0
        m_w = float(bm["model_wape_pct"])
        n_w = float(bm["naive_wape_pct"])
        assert 0.0 <= m_w <= 200.0
        assert 0.0 <= n_w <= 200.0
        assert bm.get("improvement_pp") == round(n_w - m_w, 1)


def test_sandbox_power_rationing_basket_fast_and_real_delta() -> None:
    with db_session() as conn:
        t_start = time.perf_counter()
        sess = sandbox_engine.start_sandbox(conn, factory="all", actor="pytest_2b")
        sid = str(sess["session_id"])
        try:
            sandbox_engine.add_basket_item(
                conn,
                session_id=sid,
                raw_input="夏季高温限电，广东工厂未来3天每天停电4小时",
                source_type="manual",
                actor="pytest_2b",
            )
            t_eval = time.perf_counter()
            res = sandbox_engine.evaluate_basket_session(conn, session_id=sid, actor="pytest_2b")
            eval_sec = time.perf_counter() - t_eval
            assert eval_sec < 12.0, f"evaluate_basket_session too slow: {eval_sec:.2f}s"
            delta = (res.get("comparison") or {}).get("delta") or {}
            assert float(delta.get("breakdown_hours_delta") or 0.0) > 0.0
            assert float(delta.get("downtime_loss_yuan_delta") or 0.0) > 0.0
            attr = res.get("attribution") or []
            assert any(str(a.get("factor_type")) == "utility_outage" for a in attr)
            assert (time.perf_counter() - t_start) < 20.0
        finally:
            sandbox_engine.discard_sandbox(conn, session_id=sid)
