"""Wave 66 — Wave 4 Residual D1–D5 Root-Cause Closure Gate.

Closes remaining unfixed audit items verified directly against the codebase:
- #017 cleaning.restored_demand_qty restores full-week stockouts via fallback_median.
- #018 factor_studio never fabricates fake est_delta when no real item-level delta exists.
- #024 forecasting_simulation uses latest channel_inv instead of historical MAX(channel_inv).
- #037 sop_drp_workbench scopes DRP-P proposal IDs with period dimension when available.
- #045 mrp_engine respects pack_size order multiple rounding when configured.
- #047 mrp_engine aps_blocked_mats filters strictly to materials actually short of net demand.
- #057 aps_cpsat uses adaptive deterministic time budget without stale 0.02 reference.
- #065 aps_pegging_svc filters out disabled/inactive/zero-rate alternative lines.
"""

from __future__ import annotations

from pathlib import Path

from backend.app.services.cleaning import restored_demand_qty

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_wave66_017_full_week_stockout_restoration():
    # Partial week stockout (1..6 days) scales up capped at 1.85x
    assert restored_demand_qty(100, 3) > 100.0
    assert restored_demand_qty(100, 6) == 185.0
    # Full week stockout (so >= 7 or val == 0 with so > 0) restores using historical median
    assert restored_demand_qty(0, 7, fallback_median=420.0) == 420.0
    assert restored_demand_qty(0, 4, fallback_median=350.0) == 350.0
    # Without stockout, returns actual untouched
    assert restored_demand_qty(210, 0, fallback_median=420.0) == 210.0


def test_wave66_018_factor_studio_no_fake_est_delta():
    src = (REPO_ROOT / "backend/app/services/factor_studio.py").read_text(encoding="utf-8")
    assert 'est_delta = round(max(12.0, backtest["wape_gain_pct"] * 25.0), 1)' not in src
    assert 'real_delta = round(_avg_base * (raw_gain / 100.0), 1)' in src


def test_wave66_024_forecasting_uses_latest_channel_inv():
    src = (REPO_ROOT / "backend/app/services/forecasting_simulation.py").read_text(encoding="utf-8")
    assert "MAX(channel_inv)" not in src
    assert "latest_inv" in src


def test_wave66_037_drp_proposal_id_period_scoped():
    src = (REPO_ROOT / "backend/app/services/sop_drp_workbench.py").read_text(encoding="utf-8")
    assert 'f"DRP-P-{sid}-{_wk_tag}"' in src


def test_wave66_045_047_mrp_engine_pack_size_and_true_shortage_filter():
    src = (REPO_ROOT / "backend/app/services/mrp_engine.py").read_text(encoding="utf-8")
    assert "pack_size" in src
    assert "JOIN material_inventory mi ON mi.material_id = b.material_id" in src
    assert "b.usage_per_unit * COALESCE(w.plan_qty, 0) + COALESCE(mi.safety_stock, 0)" in src


def test_wave66_057_065_aps_cpsat_and_pegging_guards():
    cpsat = (REPO_ROOT / "backend/app/services/aps_cpsat.py").read_text(encoding="utf-8")
    assert "max_deterministic_time=0.02" not in cpsat
    assert "max_deterministic_time = max(0.05" in cpsat

    peg = (REPO_ROOT / "backend/app/services/aps_pegging_svc.py").read_text(encoding="utf-8")
    assert "COALESCE(slr.net_rate, 0) > 0" in peg
    assert "NOT IN ('停用', '禁用', 'inactive', 'disabled')" in peg
