"""Wave 65 — Wave 3 Complete Regression Gate (D9 + D10: all 41 items).

Verifies structural, CSS, chart, overlay, ergonomics, and UI rationalization invariants
across the entire frontend codebase for Wave 3 (#095-#124, #128-#134, #141-#144).
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
FE = REPO_ROOT / "frontend" / "src"


def test_wave65_css_tokens_zindex_ladder_and_zero_9999():
    app_css = (FE / "styles" / "app.css").read_text(encoding="utf-8")
    gantt_css = (FE / "styles" / "aps-gantt.css").read_text(encoding="utf-8")
    tip_css = (FE / "styles" / "termtip.css").read_text(encoding="utf-8")

    # #095, #096, #097, #105, #107, #115, #120, #122
    for token in (
        ".modal-mask",
        ".pill-err",
        ".pill-info",
        ".btn-xs",
        ".input",
        ".segmented",
        ".v3-shortage-kpis",
        ".v3-matrix-year-row",
        ".is-manual-adj",
        ".v3-table",
        ".data-table",
        "tabular-nums",
        "--z-header:",
        "--z-dropdown:",
        "--z-drawer:",
        "--z-modal:",
        "--z-modal-nested:",
        "--z-tooltip:",
        "--z-toast:",
    ):
        assert token in app_css, f"Missing required CSS token in app.css: {token}"

    # #098: zero hardcoded 9999 z-index & .cc-drawer-mask uses --z-drawer
    assert "z-index: 9999" not in tip_css
    assert "z-index: 9999" not in gantt_css
    assert "z-index: 80;" not in app_css.split(".cc-drawer-mask", 1)[1][:120]

    # #101: mold conflict badge no longer steals padding-right: 46px
    assert "padding-right: 46px" not in gantt_css
    assert "top: -5px;" in gantt_css


def test_wave65_zero_gross_margin_and_dev_prose_leakage():
    # #103, #121: zero remaining 毛利 in user-facing UI components/pages
    for tsx in sorted(FE.rglob("*.tsx")):
        txt = tsx.read_text(encoding="utf-8")
        assert "毛利" not in txt, f"Found forbidden '毛利' in {tsx.relative_to(REPO_ROOT)}"

    exec_drawer = (FE / "components" / "ApsExecutionDrawer.tsx").read_text(encoding="utf-8")
    assert "无独立车间执行页" not in exec_drawer

    inv_wb = (FE / "components" / "InventoryWorkbench.tsx").read_text(encoding="utf-8")
    assert ">min_max 最小最大法<" not in inv_wb
    assert ">rop_qty 再订货点<" not in inv_wb


def test_wave65_overlay_stack_dirty_guard_and_a11y():
    # #109, #110, #119, #120, #122, #123
    assert (FE / "utils" / "overlayStack.ts").exists()
    assert (FE / "hooks" / "useUnsavedGuard.ts").exists()
    assert (FE / "hooks" / "usePersistedFilter.ts").exists()
    assert (FE / "components" / "common" / "AsyncState.tsx").exists()

    for rel in (
        "components/panels/ModalShell.tsx",
        "components/SlideDrawer.tsx",
        "components/AltBomModal.tsx",
        "components/ApsExecutionDrawer.tsx",
    ):
        txt = (FE / rel).read_text(encoding="utf-8")
        assert "isTopOverlay" in txt, f"{rel} missing LIFO overlayStack guard"
        assert ('role="dialog"' in txt or 'ModalShell' in txt or 'SlideDrawer' in txt), f"{rel} missing role=dialog"

    for rel in (
        "components/PlanBranchDiffModal.tsx",
        "components/RollingShadowPkModal.tsx",
        "components/TraceDrawer.tsx",
    ):
        txt = (FE / rel).read_text(encoding="utf-8")
        assert ('role="dialog"' in txt or 'ModalShell' in txt or 'SlideDrawer' in txt), f"{rel} missing role=dialog"

    cfg = (FE / "pages" / "ConfigCenterPage.tsx").read_text(encoding="utf-8")
    assert "useUnsavedGuard" in cfg


def test_wave65_cmdk_topbar_and_ai_context_binding():
    # #100, #102, #108, #116
    assert (FE / "components" / "common" / "CommandPalette.tsx").exists()
    app_tsx = (FE / "App.tsx").read_text(encoding="utf-8")
    assert "<CommandPalette" in app_tsx
    assert "data-user-menu-btn" in app_tsx
    assert "hasActiveOverlay" in app_tsx

    ai_prim = (FE / "components" / "ai" / "AiSidebarPrimitives.tsx").read_text(encoding="utf-8")
    assert "height: 210" in ai_prim
    assert "width={50}" in ai_prim
    assert "暂无可绘制的图表数据" in ai_prim
    assert "AiActiveEntityChip" in ai_prim

    ai_sb = (FE / "components" / "AiSidebar.tsx").read_text(encoding="utf-8")
    assert "<AiActiveEntityChip" in ai_sb
    assert "active_entity" in ai_sb


def test_wave65_chart_integrity_nice_scale_and_load_severity_ssot():
    # #099, #141, #142, #143, #144
    assert (FE / "utils" / "chartScale.ts").exists()
    assert (FE / "utils" / "loadSeverity.ts").exists()
    assert (FE / "components" / "charts" / "SopOverviewChart.tsx").exists()
    assert (FE / "components" / "charts" / "ApsLineLoadOverview.tsx").exists()

    cockpit = (FE / "pages" / "CockpitPage.tsx").read_text(encoding="utf-8")
    assert "calcNiceDomain" in cockpit
    assert "getLoadSeverity" in cockpit

    lines_card = (FE / "components" / "cockpit" / "CockpitLineLoadsCard.tsx").read_text(encoding="utf-8")
    assert "getLoadSeverity" in lines_card

    sop = (FE / "pages" / "SopPage.tsx").read_text(encoding="utf-8")
    assert "height: sopShowBrush ? 276 : 240" in sop
    assert "tickFormatter={formatQtyAxis}" in sop

    sop_bal = (FE / "components" / "sop" / "SopBalancePanel.tsx").read_text(encoding="utf-8")
    assert "<SopOverviewChart" in sop_bal

    demand = (FE / "pages" / "DemandPage.tsx").read_text(encoding="utf-8")
    assert "new Set(['restored', 'yoy', 'delta', 'events'])" in demand
    assert "zeroBaseline" in demand


def test_wave65_six_page_subtraction_and_aps_demand_ergonomics():
    # #111, #112, #113, #114, #115, #117, #118, #128-#134
    dec = (FE / "pages" / "DecisionCenterPage.tsx").read_text(encoding="utf-8")
    assert "decision-autonomy-summary-bar" in dec
    assert "usePersistedFilter" in dec

    inv = (FE / "pages" / "InventoryKittingPage.tsx").read_text(encoding="utf-8")
    assert "inv-single-pane" in inv
    assert "usePersistedFilter" in inv

    hub = (FE / "components" / "OneScreenConfigHub.tsx").read_text(encoding="utf-8")
    assert 'className="btn btn-sm btn-soft" onClick={() => openCardDrawer(card)}' in hub

    mat = (FE / "components" / "demand" / "DemandConsensusMatrix.tsx").read_text(encoding="utf-8")
    assert "onPaste=" in mat
    assert "ArrowRight" in mat
    assert "useUnsavedGuard" in mat

    track = (FE / "components" / "aps" / "ApsGanttTrackBlocks.tsx").read_text(encoding="utf-8")
    assert "0 逾期(安全)" in track

    shell = (FE / "components" / "aps" / "ApsGanttShell.tsx").read_text(encoding="utf-8")
    assert "data-aps-legend-toggle" in shell

    swim = (FE / "components" / "aps" / "ApsGanttSwimlanes.tsx").read_text(encoding="utf-8")
    assert "data-pin-line=" in swim
    assert "<ApsLineLoadOverview" in swim

    aps = (FE / "pages" / "ApsPage.tsx").read_text(encoding="utf-8")
    assert "scrollIntoView(" in aps
    assert "redoStack" in aps
    assert "<ApsBatchActionBar" in aps
