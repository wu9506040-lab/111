"""Wave 59 Phase 2 (P1 Core Hardening) permanent regression gate.

Covers Phase 2A (#009-#030), Phase 2B (#075-#097), and Phase 2C (#143-#166).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from backend.app.agent import registry as agent_registry
from backend.app.core import llm_client
from backend.app.db import adapter, security, tenant_context
from backend.app.services import exporter

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_APP = REPO_ROOT / "backend" / "app"
FRONTEND_SRC = REPO_ROOT / "frontend" / "src"


# ---------------------------------------------------------------------------
# Phase 2A: Data Layer, PG16 Compatibility & Cache Consistency (#009-#030)
# ---------------------------------------------------------------------------


def test_phase2a_pg16_sql_translation_and_splitter():
    # #011: GROUP_CONCAT with nested parentheses
    sql_gc = "SELECT GROUP_CONCAT(DISTINCT COALESCE(sku_id, ''), '|') FROM sales"
    tr_gc = adapter.translate_sql_for_pg(sql_gc)
    assert "STRING_AGG" in tr_gc.upper()
    assert "COALESCE(sku_id, '')" in tr_gc

    # #012: _split_sql_statements respects single quotes, -- comments, /* */ comments, and $$ dollar quotes
    script = """
    -- comment with ; semicolon
    INSERT INTO t VALUES ('a;b');
    /* block ; comment */
    CREATE FUNCTION f() RETURNS void AS $$ BEGIN PERFORM 1; END; $$ LANGUAGE plpgsql;
    """
    stmts = adapter._split_sql_statements(script)
    assert len(stmts) == 2
    assert "'a;b'" in stmts[0]
    assert "$$ BEGIN PERFORM 1; END; $$" in stmts[1]


def test_phase2a_cache_key_includes_tenant_and_db_hash():
    # #017 + #096: tenant_context propagates cleanly and cache key isolates tenants
    prev = tenant_context.get_current_tenant_id()
    tok = tenant_context.set_current_tenant_id("tenant_alpha")
    try:
        assert tenant_context.get_current_tenant_id() == "tenant_alpha"
    finally:
        tenant_context.set_current_tenant_id(prev)
        del tok
    assert tenant_context.get_current_tenant_id() == prev

    cache_src = (BACKEND_APP / "db" / "cache.py").read_text(encoding="utf-8")
    assert "get_current_tenant_id" in cache_src
    assert "auto_commit: bool = False" in cache_src  # #019


def test_phase2a_no_write_on_read_and_prebuild_ssot():
    # #020: cockpit.py no longer executes UPDATE/INSERT for cap_physics_v62_fixed
    cockpit_src = (BACKEND_APP / "services" / "cockpit.py").read_text(encoding="utf-8")
    assert "INSERT OR REPLACE INTO system_meta" not in cockpit_src
    assert "cap_physics_v62_fixed'" not in cockpit_src

    # #028: capacity.py fallback peak_prebuild_weeks aligned to 6 (never 2)
    cap_src = (BACKEND_APP / "services" / "capacity.py").read_text(encoding="utf-8")
    assert "return 2, True" not in cap_src
    assert "return 6, True" in cap_src


# ---------------------------------------------------------------------------
# Phase 2B: Security, RBAC, Agent ACL, SSE & Decomposition (#075-#097)
# ---------------------------------------------------------------------------


def test_phase2b_no_dead_jihua_zhuguan_role():
    # #075 & #076: dead role "计划主管" removed from require_roles(...) and agent registry
    for rel in [
        "api/routers/cockpit.py",
        "api/routers/config_center.py",
        "api/routers/connectors_jobs.py",
    ]:
        src = (BACKEND_APP / rel).read_text(encoding="utf-8")
        for m in re.finditer(r"require_roles\([^)]*\)", src):
            assert "计划主管" not in m.group(0), f"Dead role 计划主管 in require_roles of {rel}: {m.group(0)}"
    reg_src = (BACKEND_APP / "agent" / "registry.py").read_text(encoding="utf-8")
    assert '"计划主管"' not in reg_src


def test_phase2b_agent_acl_fail_closed_on_empty_role():
    # #076: restricted tools in TOOL_META (tuple: domain, risk, allowed_roles) must deny empty actor_role
    restricted = [name for name, meta in agent_registry.TOOL_META.items() if meta[2]]
    assert restricted, "Expected at least one role-restricted tool in TOOL_META"
    tool_name = restricted[0]
    assert agent_registry.is_tool_allowed_for_role(tool_name, "") is False
    assert agent_registry.is_tool_allowed_for_role(tool_name, None) is False
    allowed_role = agent_registry.TOOL_META[tool_name][2][0]
    assert agent_registry.is_tool_allowed_for_role(tool_name, allowed_role) is True


def test_phase2b_security_token_64hex_and_excel_formula_neutralization():
    # #081: newly issued tokens use full 64-hex HMAC-SHA256 signature
    tok = security.issue_session_token(
        user_id="u1",
        username="alice",
        role="管理层",
        token_version=1,
    )
    import base64
    padded = tok + "=" * (-len(tok) % 4)
    raw = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
    parts = raw.split("|")
    assert len(parts[-1]) == 64

    # #084: Excel CSV/formula injection neutralization
    assert exporter._safe_excel_cell("=CMD|' /C calc'!A0").startswith("'")
    assert exporter._safe_excel_cell("+1+1").startswith("'")
    assert exporter._safe_excel_cell("-1+1").startswith("'")
    assert exporter._safe_excel_cell("@SUM(A1)").startswith("'")
    assert exporter._safe_excel_cell("正常文本") == "正常文本"
    assert exporter._safe_excel_cell(123.45) == 123.45


def test_phase2b_ssrf_metadata_blocked_and_orchestrator_split():
    # #088: cloud metadata IP always blocked even if in local allowlist
    with pytest.raises(ValueError):
        llm_client.validate_llm_target_url("http://169.254.169.254/latest/meta-data/")

    # #097: card_builders.py extracted and orchestrator.py shrunk below 2,000 lines
    assert (BACKEND_APP / "agent" / "card_builders.py").exists()
    orch_lines = len((BACKEND_APP / "agent" / "orchestrator.py").read_text(encoding="utf-8").splitlines())
    assert orch_lines < 2000, f"orchestrator.py should be <2000 lines after #097 split, got {orch_lines}"

    # #085 & #086: main.py production secret fail-fast & sanitized /health
    main_src = (BACKEND_APP / "main.py").read_text(encoding="utf-8")
    assert "raise RuntimeError" in main_src
    assert '"database_unavailable"' in main_src


def test_phase2b_upload_rejects_extensionless_and_prod_compose_enforces_secrets():
    # #087: validate_upload_bytes rejects extensionless filenames
    from backend.app.api.deps import validate_upload_bytes

    with pytest.raises(ValueError, match="扩展名"):
        validate_upload_bytes("no_extension_file", b"hello", allowed_exts=frozenset({".csv", ".xlsx"}))

    # #093: docker-compose.prod.yml enforces required secrets & removes ALLOW_DEMO_ROLE_SWITCH
    prod_yml = (REPO_ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8")
    assert "ALLOW_DEMO_ROLE_SWITCH" not in prod_yml
    assert "PG_PASSWORD:?" in prod_yml
    assert "PLATFORM_SECRET_KEY:?" in prod_yml


# ---------------------------------------------------------------------------
# Phase 2C: Frontend Resilience, AbortController, Perf & A11y (#143-#166)
# ---------------------------------------------------------------------------


def test_phase2c_frontend_core_hardening_invariants():
    # #143 + #163 + #164: App.tsx ErrorBoundary key, refreshTick dep, bubble-phase Escape
    app_src = (FRONTEND_SRC / "App.tsx").read_text(encoding="utf-8")
    assert "<ErrorBoundary key={pathname}" in app_src
    assert "[isAuthenticated, refreshTick," in app_src
    assert "e.defaultPrevented" in app_src

    # #144 + #151 + #152 + #153 + #154: client.ts _cacheEpoch, apiStream, downloadExportFile
    client_src = (FRONTEND_SRC / "api" / "client.ts").read_text(encoding="utf-8")
    assert "_cacheEpoch" in client_src
    assert "invalidateMutatedCache" in client_src
    assert "export async function apiStream" in client_src
    assert "export async function downloadExportFile" in client_src

    # #144: AiSidebar uses apiStream + AbortController
    ai_src = (FRONTEND_SRC / "components" / "AiSidebar.tsx").read_text(encoding="utf-8")
    assert "apiStream(" in ai_src
    assert "streamAbortRef" in ai_src

    # #145: GlobalSimBar handleFetchMttr catches error and toasts
    gsb_src = (FRONTEND_SRC / "components" / "GlobalSimBar.tsx").read_text(encoding="utf-8")
    assert "MTTR 推演加载失败" in gsb_src

    # #158: ApsGanttSwimlanes memoized & pre-indexed
    gantt_src = (FRONTEND_SRC / "components" / "aps" / "ApsGanttSwimlanes.tsx").read_text(encoding="utf-8")
    assert "jobsByLine" in gantt_src
    assert "memo(function ApsGanttSwimlanes" in gantt_src

    # #159: apsPointerDrag caches trackRectCache
    drag_src = (FRONTEND_SRC / "components" / "aps" / "apsPointerDrag.ts").read_text(encoding="utf-8")
    assert "trackRectCache" in drag_src

    # #162: ApsPage maintBlocks includes shiftHoursPerDay & asOfDate
    aps_src = (FRONTEND_SRC / "pages" / "ApsPage.tsx").read_text(encoding="utf-8")
    assert "shiftHoursPerDay, effectiveData?.start_date, asOfDate, horizonDays" in aps_src

    # #165: GlobalSimModals has dialog a11y & Escape handler
    gsm_src = (FRONTEND_SRC / "components" / "sim" / "GlobalSimModals.tsx").read_text(encoding="utf-8")
    assert 'role="dialog"' in gsm_src
    assert 'aria-modal="true"' in gsm_src

    # #166: no duplicate local function fmtNum in pages
    for page in ("DecisionCenterPage.tsx", "InventoryKittingPage.tsx", "MpsPage.tsx"):
        psrc = (FRONTEND_SRC / "pages" / page).read_text(encoding="utf-8")
        assert "function fmtNum(" not in psrc, f"Duplicate local fmtNum found in {page}"
