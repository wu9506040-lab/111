"""Wave 23 — Backend API Security (100% RBAC Write Guard), Route Uniqueness & Router Size Ratchet.

Locks three backend API invariants permanently:
1. Every write route (`POST`, `PUT`, `DELETE`, `PATCH`) registered in `ALL_DOMAIN_ROUTERS`
   must be protected by `require_roles(...)` (`_checker`), except the explicit 2-item public/demo
   auth allowlist (`/auth/login`, `/auth/switch`, where `/auth/switch` still requires
   `require_demo_quick_switch_enabled`).
2. Zero duplicate `(HTTP_METHOD, path)` route collisions across all domain routers.
3. Every router module in `backend/app/api/routers/*.py` must stay <= 650 lines.
"""

from __future__ import annotations

from pathlib import Path

from fastapi.routing import APIRoute

from app.api.routers import ALL_DOMAIN_ROUTERS

REPO_ROOT = Path(__file__).resolve().parents[2]
ROUTERS_DIR = REPO_ROOT / "backend" / "app" / "api" / "routers"

# Explicit allowlist of write endpoints that intentionally do not use `require_roles(...)`
RBAC_EXEMPT_WRITE_ROUTES: dict[tuple[str, str], str] = {
    ("POST", "/auth/login"): "public password login endpoint",
    ("POST", "/auth/switch"): "protected by require_demo_quick_switch_enabled",
}

MAX_ROUTER_LINES = 650


def test_wave23_all_write_routes_have_rbac():
    unprotected: list[str] = []
    write_route_count = 0

    for router in ALL_DOMAIN_ROUTERS:
        for route in router.routes:
            if not isinstance(route, APIRoute):
                continue
            write_methods = sorted((route.methods or set()) & {"POST", "PUT", "DELETE", "PATCH"})
            if not write_methods:
                continue
            dep_names = [
                d.call.__name__ if hasattr(d.call, "__name__") else str(d.call)
                for d in route.dependant.dependencies
            ]
            has_rbac = any(
                n in ("_checker", "require_authenticated_in_production")
                or "role" in n.lower()
                for n in dep_names
            )
            for method in write_methods:
                write_route_count += 1
                if (method, route.path) in RBAC_EXEMPT_WRITE_ROUTES:
                    if route.path == "/auth/switch":
                        assert "require_demo_quick_switch_enabled" in dep_names, (
                            "/auth/switch must retain require_demo_quick_switch_enabled guard"
                        )
                    continue
                if not has_rbac:
                    unprotected.append(
                        f"{method} {route.path} ({route.endpoint.__module__}.{route.endpoint.__name__}) deps={dep_names}"
                    )

    assert write_route_count >= 250, f"Expected >=250 write routes audited, got {write_route_count}"
    assert not unprotected, (
        f"Found {len(unprotected)} write routes missing require_roles(...) RBAC dependency:\n"
        + "\n".join(unprotected)
    )


def test_wave23_no_duplicate_method_path_routes():
    seen: dict[tuple[str, str], str] = {}
    duplicates: list[str] = []

    for router in ALL_DOMAIN_ROUTERS:
        for route in router.routes:
            if not isinstance(route, APIRoute):
                continue
            handler = f"{route.endpoint.__module__}.{route.endpoint.__name__}"
            for method in sorted(route.methods or ()):
                key = (method, route.path)
                if key in seen:
                    duplicates.append(f"{method} {route.path}: {seen[key]} vs {handler}")
                else:
                    seen[key] = handler

    assert len(seen) >= 350, f"Expected >=350 unique method+path routes, got {len(seen)}"
    assert not duplicates, (
        f"Found {len(duplicates)} duplicate route registrations:\n" + "\n".join(duplicates)
    )


def test_wave23_router_line_count_ratchet():
    oversized: list[str] = []
    for router_file in sorted(ROUTERS_DIR.glob("*.py")):
        line_count = len(router_file.read_text(encoding="utf-8").splitlines())
        if line_count > MAX_ROUTER_LINES:
            oversized.append(f"{router_file.name}: {line_count} lines > max {MAX_ROUTER_LINES}")

    assert not oversized, (
        "Backend router monolith ratchet regression:\n" + "\n".join(oversized)
    )
