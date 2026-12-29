"""Cold-start bootstrap & zero-broken-lazy-import permanent gate.

Prevents regressions where a cached golden SQLite DB masks a broken lazy import
inside bootstrap/seed/cleaning pipelines (e.g., `get_table_columns` vs `table_columns`).
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

from backend.app.db.connection import get_connection
from backend.app.services import cleaning

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_APP = REPO_ROOT / "backend" / "app"


def test_zero_broken_intra_project_imports_in_backend_app():
    broken: list[str] = []
    for py in sorted(BACKEND_APP.rglob("*.py")):
        tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.ImportFrom)
                and node.module
                and (node.module.startswith("backend.app") or node.module.startswith("app."))
            ):
                mod_name = node.module
                try:
                    mod = importlib.import_module(mod_name)
                except Exception as exc:
                    broken.append(f"{py.relative_to(REPO_ROOT)}:{node.lineno} -> {mod_name}: {exc}")
                    continue
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    if not hasattr(mod, alias.name):
                        try:
                            importlib.import_module(f"{mod_name}.{alias.name}")
                        except Exception:
                            broken.append(
                                f"{py.relative_to(REPO_ROOT)}:{node.lineno} -> "
                                f"cannot import '{alias.name}' from '{mod_name}'"
                            )
    assert not broken, "Broken intra-project imports detected:\n" + "\n".join(broken)


def test_backfill_uncensored_qty_executes_without_import_error():
    with get_connection() as conn:
        changed = cleaning.backfill_uncensored_qty(conn)
        assert isinstance(changed, int) and changed >= 0
