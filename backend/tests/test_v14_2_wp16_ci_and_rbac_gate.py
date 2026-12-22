"""WP-16 Release Gate: GitHub Actions CI validation, Playwright/Frontend test moat & FastAPI RBAC reflection scan."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterator

import yaml
from fastapi.routing import APIRoute

from backend.app.main import app

REPO_ROOT = Path(__file__).resolve().parents[2]
CI_WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"
FRONTEND_DIR = REPO_ROOT / "frontend"

WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
PUBLIC_WRITE_ALLOWLIST = {"/api/v1/auth/login", "/api/v1/auth/logout"}
DEMO_GUARDED_PATHS = {"/api/v1/auth/switch"}
SKIP_PREFIXES = ("/health", "/assets", "/docs", "/redoc", "/openapi.json", "/{")


def _iter_router_nodes(obj: Any) -> Iterator[Any]:
    if isinstance(obj, (list, tuple)):
        for item in obj:
            yield from _iter_router_nodes(item)
        return
    original = getattr(obj, "original_router", None)
    if original is not None:
        yield from _iter_router_nodes(original.routes)
        return
    for attr in ("routes", "router"):
        nested = getattr(obj, attr, None)
        if nested is not None:
            yield from _iter_router_nodes(nested)
            return
    yield obj


def _collect_api_routes() -> list[APIRoute]:
    return [node for node in _iter_router_nodes(app.routes) if isinstance(node, APIRoute)]


def _normalize_path(path: str) -> str:
    if any(path.startswith(prefix) for prefix in SKIP_PREFIXES):
        return path
    if not path.startswith("/api/v1"):
        return f"/api/v1{path}"
    return path


def _dep_call_names(route: APIRoute) -> set[str]:
    names: set[str] = set()
    for dep in route.dependant.dependencies:
        call = getattr(dep, "call", None)
        if call is not None:
            names.add(getattr(call, "__name__", ""))
    return names


def test_ci_workflow_valid_yaml_and_contains_all_release_gates():
    """Verify .github/workflows/ci.yml parses cleanly and enforces all 4 Phase 3 release gates."""
    assert CI_WORKFLOW_PATH.exists(), f"Missing CI workflow: {CI_WORKFLOW_PATH}"
    raw_text = CI_WORKFLOW_PATH.read_text(encoding="utf-8")
    parsed = yaml.safe_load(raw_text)
    assert isinstance(parsed, dict), "CI workflow YAML must parse to a dict"

    jobs = parsed.get("jobs") or {}
    for required_job in ("frontend-gate", "backend-sqlite-gate", "backend-postgres-gate", "e2e-smoke-gate"):
        assert required_job in jobs, f"Missing required CI job: {required_job}"

    for required_token in (
        "tsc --noEmit",
        "npm test",
        "npm run build",
        "pytest",
        "postgres:15",
        "playwright",
    ):
        assert required_token in raw_text, f"CI workflow missing required gate command/service: {required_token}"


def test_playwright_and_frontend_test_moat_files_exist():
    """Verify Playwright config, Vitest config, modular frontend tests, and all 8 E2E scenarios exist."""
    pw_config = FRONTEND_DIR / "playwright.config.ts"
    vitest_config = FRONTEND_DIR / "vitest.config.ts"
    smoke_spec = FRONTEND_DIR / "e2e" / "smoke.spec.ts"
    tests_dir = FRONTEND_DIR / "tests"

    assert pw_config.exists(), "Missing frontend/playwright.config.ts"
    assert vitest_config.exists(), "Missing frontend/vitest.config.ts"
    assert smoke_spec.exists(), "Missing frontend/e2e/smoke.spec.ts"

    pw_text = pw_config.read_text(encoding="utf-8")
    assert "1600" in pw_text and "1280" in pw_text, "Playwright config must define desktop 1600x920 and narrow 1280x800 projects"
    assert "E2E_BASE_URL" in pw_text

    smoke_text = smoke_spec.read_text(encoding="utf-8")
    expected_scenarios = [
        "/api/v1/auth/me",
        "/demand",
        "/sop",
        ".v3-calc-actions",
        "/aps",
        "/api/v1/aps/dispatch-sheet/export",
        "boundingBox",
        "300",
    ]
    for marker in expected_scenarios:
        assert marker in smoke_text, f"smoke.spec.ts missing required E2E assertion marker: {marker}"

    expected_suites = [
        "cockpit_metrics.test.mjs",
        "demand_consensus.test.mjs",
        "sop_inventory.test.mjs",
        "aps_closed_loop.test.mjs",
        "termtip_and_ui_invariants.test.mjs",
    ]
    for suite in expected_suites:
        assert (tests_dir / suite).exists(), f"Missing frontend test suite: frontend/tests/{suite}"


def test_fastapi_mutating_routes_rbac_reflection_scan():
    """Automated FastAPI route reflection scan confirming every mutating /api/v1 route is RBAC protected."""
    routes = _collect_api_routes()
    assert len(routes) >= 200, f"Unexpectedly few FastAPI routes discovered: {len(routes)}"

    unprotected: list[str] = []
    mutating_count = 0

    for route in routes:
        methods = (route.methods or set()) & WRITE_METHODS
        if not methods:
            continue
        norm_path = _normalize_path(route.path)
        if not norm_path.startswith("/api/v1"):
            continue
        mutating_count += len(methods)

        if norm_path in PUBLIC_WRITE_ALLOWLIST:
            continue

        dep_names = _dep_call_names(route)
        if norm_path in DEMO_GUARDED_PATHS:
            if "require_demo_quick_switch_enabled" not in dep_names:
                unprotected.append(f"{sorted(methods)} {norm_path} missing demo switch guard")
            continue

        has_auth_guard = any(
            name in dep_names
            for name in ("_checker", "require_authenticated_user", "get_current_user", "require_roles")
        )
        if not has_auth_guard:
            unprotected.append(f"{sorted(methods)} {norm_path} missing RBAC/auth dependency (deps={sorted(dep_names)})")

    assert mutating_count > 0, "Expected at least one mutating /api/v1 route"
    assert unprotected == [], f"Unprotected mutating routes detected: {unprotected}"
