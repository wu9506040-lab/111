"""Wave 3 regression gates: real operation-level routing, zero fake 35/35/30 segments,
overlap_ratio=0.0 persistence, Sunday rest hard constraint, and alt_bom static cost removal.
"""

from __future__ import annotations

import pathlib

from backend.app.db.connection import db_session
from backend.app.services import aps, aps_solver


def test_fake_build_stage_segments_deleted() -> None:
    assert not hasattr(aps_solver, "_build_stage_segments"), (
        "_build_stage_segments must remain deleted from aps_solver.py"
    )
    alt_bom_src = (pathlib.Path(__file__).resolve().parents[1] / "app" / "services" / "alt_bom.py").read_text(encoding="utf-8")
    assert "单盒成本微增 0.35 元" not in alt_bom_src


def test_wave3_sunday_rest_zero_slices_and_pegging_fields() -> None:
    with db_session() as conn:
        ov = aps.get_aps_overview(conn, factory="all", horizon_days=14, include_alternatives=False)
        ap = ov["active_plan"]
        items = ap.get("items") or []
        dcm = ap.get("daily_calendar_matrix") or {}
        assert len(items) > 0

        for it in items:
            # No fake 35/35/30 stage_segments
            segs = it.get("stage_segments") or []
            if len(segs) == 3:
                names = tuple(str(s.get("stage_name") or "") for s in segs)
                assert names != ("前道准备", "主工艺加工", "质检与成品包装"), (
                    f"Fake 35/35/30 stage_segments found on {it.get('mo_id')}"
                )
            # Explicit pegging linkage keys
            assert "root_order_id" in it and str(it["root_order_id"]) != ""
            assert "parent_mo_id" in it
            assert isinstance(it.get("predecessor_op_ids"), list)

            # Sunday / is_off day hard constraint: 0 production hours on is_off days
            lc = str(it.get("line_code") or "")
            cal = {str(c.get("plan_date") or ""): c for c in dcm.get(lc, [])}
            sd = str(it.get("start_date") or "")[:10]
            if sd and sd in cal:
                assert not bool(cal[sd].get("is_off")), f"{it.get('mo_id')} starts on off-day {sd} ({lc})"
            for d_k, hrs in (it.get("day_usage_map") or {}).items():
                if d_k in cal and bool(cal[d_k].get("is_off")):
                    assert float(hrs or 0.0) <= 1e-6, (
                        f"{it.get('mo_id')} scheduled {hrs}h on off-day {d_k} ({lc})"
                    )


def test_wave3_overlap_ratio_zero_persists(tmp_path: pathlib.Path) -> None:
    import sqlite3
    from backend.app.db.connection import db_session

    dst_path = tmp_path / "w3_ov.db"
    dst = sqlite3.connect(str(dst_path))
    dst.row_factory = sqlite3.Row
    with db_session() as src:
        raw_src = getattr(src, "_raw", src)
        raw_src.backup(dst)
    try:
        row = dst.execute("SELECT mo_id FROM work_orders LIMIT 1").fetchone()
        assert row is not None
        mo_id = str(row["mo_id"])
        dst.execute("UPDATE work_orders SET overlap_ratio = 0.0 WHERE mo_id = ?", (mo_id,))
        dst.commit()
        ov = aps.get_aps_overview(dst, factory="all", horizon_days=14, include_alternatives=False)
        matched = [it for it in (ov["active_plan"].get("items") or []) if str(it.get("mo_id")) == mo_id]
        assert len(matched) == 1
        assert float(matched[0].get("overlap_ratio")) == 0.0
    finally:
        dst.close()
