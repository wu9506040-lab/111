"""Wave 34 — SSOT Guard: No Hardcoded `'齐套'` Fallback in Frontend or Backend Services.

Ensures missing/unknown `kitting_status` values never silently default to `'齐套'` / `'已齐套'`.
Instead, unknown status must surface truthfully as `'待校验'`.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_SRC = REPO_ROOT / "frontend" / "src"
BACKEND_SERVICES = REPO_ROOT / "backend" / "app" / "services"

FE_FALLBACK_RE = re.compile(r"(?:\|\||\?\?)\s*['\"](?:齐套|已齐套)['\"]")
BE_FALLBACK_RE = re.compile(r"\bor\s+['\"](?:齐套|已齐套)['\"]")


def test_wave34_frontend_no_hardcoded_kitting_fallback():
    hits: list[str] = []
    for path in sorted(FRONTEND_SRC.rglob("*.ts*")):
        if not path.is_file():
            continue
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if FE_FALLBACK_RE.search(line):
                rel = path.relative_to(REPO_ROOT).as_posix()
                hits.append(f"{rel}:{lineno}: {line.strip()}")

    assert not hits, (
        "Found hardcoded '齐套'/'已齐套' fallback in frontend (must use '待校验'):\n"
        + "\n".join(hits)
    )


def test_wave34_backend_services_no_hardcoded_kitting_fallback():
    hits: list[str] = []
    for path in sorted(BACKEND_SERVICES.rglob("*.py")):
        if not path.is_file():
            continue
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if "kitting_status" in line and BE_FALLBACK_RE.search(line):
                rel = path.relative_to(REPO_ROOT).as_posix()
                hits.append(f"{rel}:{lineno}: {line.strip()}")

    assert not hits, (
        "Found hardcoded kitting_status `or '齐套'` fallback in backend services (must use '待校验'):\n"
        + "\n".join(hits)
    )
