"""Wave 17 — Frontend Engineering Ratchet & Full-Stack API Contract Guard.

Locks three invariants across the frontend codebase:
1. Zero TypeScript `any` regressions (`: any`, `as any`, `<any>`) across `frontend/src/**/*.ts(x)`.
2. 100% Frontend-to-Backend API contract match: every `apiGet/apiPost/apiPut/apiDelete/apiPatch`
   endpoint called in `frontend/src/` must match a registered FastAPI route in `ALL_DOMAIN_ROUTERS`
   (or `/api/v1` app routes), preventing silent live 404 bugs.
3. Monolith page line-count ratchet: no page in `frontend/src/pages/*.tsx` may exceed its
   recorded baseline ceiling in `baselines/wave17_frontend_ratchet_baseline.json`.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi.routing import APIRoute

from app.api.routers import ALL_DOMAIN_ROUTERS

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_SRC = REPO_ROOT / "frontend" / "src"
FRONTEND_PAGES = FRONTEND_SRC / "pages"
FRONTEND_COMPONENTS = FRONTEND_SRC / "components"
BASELINE_PATH = Path(__file__).resolve().parent / "baselines" / "wave17_frontend_ratchet_baseline.json"

# Matches `: any`, `as any`, `<any>` (word boundary after `any` so `anything` is excluded)
TS_ANY_PATTERN = re.compile(r"(?::\s*any\b|\bas\s+any\b|<any>)")

# Matches apiGet/apiPost/apiPut/apiDelete/apiPatch call site start
API_CALL_START_PATTERN = re.compile(r"\bapi(Get|Post|Put|Delete|Patch)\b")
FIRST_ARG_STR_PATTERN = re.compile(r"\s*\(\s*(['\"`])([^'\"`]+)\1")

# Template interpolation `${...}` -> `{p}`
TEMPLATE_VAR_PATTERN = re.compile(r"\$\{[^}]+\}")
PARAM_SEGMENT_PATTERN = re.compile(r"\{[^}]+\}")


def _load_baseline() -> dict:
    return json.loads(BASELINE_PATH.read_text(encoding="utf-8"))


def _strip_ts_comments(source: str) -> str:
    no_block = re.sub(r"/\*[\s\S]*?\*/", "", source)
    return re.sub(r"//[^\n]*", "", no_block)


def _extract_api_calls(text: str) -> list[tuple[str, str]]:
    """Extract (HTTP_METHOD, raw_url) pairs handling arbitrarily nested TS generics."""
    method_map = {
        "Get": "GET",
        "Post": "POST",
        "Put": "PUT",
        "Delete": "DELETE",
        "Patch": "PATCH",
    }
    results: list[tuple[str, str]] = []
    n = len(text)
    for m in API_CALL_START_PATTERN.finditer(text):
        method = method_map[m.group(1)]
        idx = m.end()
        while idx < n and text[idx].isspace():
            idx += 1
        # Skip optional balanced TypeScript generic type arguments `<...>`
        if idx < n and text[idx] == "<":
            depth = 0
            while idx < n:
                ch = text[idx]
                if ch == "<":
                    depth += 1
                elif ch == ">":
                    # Avoid treating `=>` arrow as closing angle bracket
                    if idx > 0 and text[idx - 1] == "=":
                        idx += 1
                        continue
                    depth -= 1
                    if depth == 0:
                        idx += 1
                        break
                elif ch == ";":
                    break
                idx += 1
        arg_m = FIRST_ARG_STR_PATTERN.match(text, idx)
        if arg_m:
            results.append((method, arg_m.group(2)))
    return results


def _normalize_backend_route(path: str) -> str:
    p = path.strip()
    if p.startswith("/api/v1"):
        p = p[len("/api/v1"):]
    p = p.rstrip("/") or "/"
    return PARAM_SEGMENT_PATTERN.sub("{p}", p)


def _normalize_frontend_endpoint(raw: str) -> str:
    p = raw.strip()
    if "?" in p:
        p = p.split("?", 1)[0]
    if p.startswith("/api/v1"):
        p = p[len("/api/v1"):]
    p = TEMPLATE_VAR_PATTERN.sub("{p}", p)
    p = p.rstrip("/") or "/"
    return p


def _collect_backend_routes() -> dict[str, set[str]]:
    """Return mapping: HTTP_METHOD -> set of normalized route templates."""
    routes: dict[str, set[str]] = {m: set() for m in ("GET", "POST", "PUT", "DELETE", "PATCH")}
    for router in ALL_DOMAIN_ROUTERS:
        for route in router.routes:
            if not isinstance(route, APIRoute):
                continue
            norm = _normalize_backend_route(route.path)
            for method in route.methods or ():
                if method in routes:
                    routes[method].add(norm)
    return routes


def _matches_backend_route(fe_norm: str, backend_routes: set[str]) -> bool:
    if fe_norm in backend_routes:
        return True
    fe_parts = fe_norm.strip("/").split("/")
    for be in backend_routes:
        be_parts = be.strip("/").split("/")
        if len(fe_parts) != len(be_parts):
            continue
        if all(
            fp == bp or fp == "{p}" or bp == "{p}"
            for fp, bp in zip(fe_parts, be_parts)
        ):
            return True
    return False


def test_wave17_zero_typescript_any():
    baseline = _load_baseline()
    max_allowed = int(baseline.get("max_ts_any_hits", 0))
    hits: list[str] = []

    for ts_file in sorted(FRONTEND_SRC.rglob("*.ts*")):
        if not ts_file.is_file():
            continue
        cleaned = _strip_ts_comments(ts_file.read_text(encoding="utf-8"))
        for lineno, line in enumerate(cleaned.splitlines(), start=1):
            if TS_ANY_PATTERN.search(line):
                rel = ts_file.relative_to(REPO_ROOT).as_posix()
                hits.append(f"{rel}:{lineno}: {line.strip()}")

    assert len(hits) <= max_allowed, (
        f"Found {len(hits)} TypeScript `any` violations (ceiling={max_allowed}):\n"
        + "\n".join(hits[:20])
    )


def test_wave17_frontend_backend_api_contract():
    baseline = _load_baseline()
    max_unmatched = int(baseline.get("max_unmatched_api_endpoints", 0))
    backend_by_method = _collect_backend_routes()

    unmatched: list[str] = []
    checked_count = 0

    for ts_file in sorted(FRONTEND_SRC.rglob("*.ts*")):
        if not ts_file.is_file():
            continue
        text = ts_file.read_text(encoding="utf-8")
        rel = ts_file.relative_to(REPO_ROOT).as_posix()
        for http_method, raw_url in _extract_api_calls(text):
            if not raw_url.startswith("/"):
                continue
            fe_norm = _normalize_frontend_endpoint(raw_url)
            checked_count += 1
            if not _matches_backend_route(fe_norm, backend_by_method[http_method]):
                unmatched.append(f"{rel}: {http_method} {raw_url} (norm={fe_norm})")

    assert checked_count >= 200, f"Expected >=200 frontend API calls scanned, got {checked_count}"
    assert len(unmatched) <= max_unmatched, (
        f"Found {len(unmatched)} frontend API calls with NO matching backend route:\n"
        + "\n".join(unmatched)
    )


def test_wave17_frontend_page_line_count_ratchet():
    baseline = _load_baseline()
    ceilings: dict[str, int] = baseline["page_line_ceilings"]
    new_page_cap = int(baseline.get("new_page_max_lines", 1200))

    violations: list[str] = []
    for page_file in sorted(FRONTEND_PAGES.glob("*.tsx")):
        line_count = len(page_file.read_text(encoding="utf-8").splitlines())
        cap = ceilings.get(page_file.name, new_page_cap)
        if line_count > cap:
            violations.append(f"{page_file.name}: {line_count} lines > ceiling {cap}")

    assert not violations, (
        "Frontend page monolith ratchet regression:\n" + "\n".join(violations)
    )


def test_wave17_frontend_component_line_count_ratchet():
    baseline = _load_baseline()
    ceilings: dict[str, int] = baseline.get("component_line_ceilings", {})
    new_comp_cap = int(baseline.get("new_component_max_lines", 900))

    violations: list[str] = []
    for comp_file in sorted(FRONTEND_COMPONENTS.glob("*.tsx")):
        line_count = len(comp_file.read_text(encoding="utf-8").splitlines())
        cap = ceilings.get(comp_file.name, new_comp_cap)
        if line_count > cap:
            violations.append(f"{comp_file.name}: {line_count} lines > ceiling {cap}")

    assert not violations, (
        "Frontend component monolith ratchet regression:\n" + "\n".join(violations)
    )
