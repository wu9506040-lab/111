"""Wave 35 — Zero Silent `except ...: pass` & Bare `except:` Guard.

Prevents regressions of the 101 silent exception swallowing issues eliminated in Wave 35
(97 `except ...: pass` blocks across 48 modules + 4 silent unlogged fallback returns/continues
in core/db helpers).
"""

from __future__ import annotations

import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
APP_ROOT = REPO_ROOT / "backend" / "app"


def test_wave35_zero_bare_except_and_except_pass():
    bare_excepts: list[str] = []
    except_passes: list[str] = []

    for py_file in sorted(APP_ROOT.rglob("*.py")):
        if "__pycache__" in py_file.parts:
            continue
        rel = py_file.relative_to(APP_ROOT).as_posix()
        src = py_file.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(py_file))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ExceptHandler):
                continue
            if node.type is None:
                bare_excepts.append(f"{rel}:{node.lineno}")
            if len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
                except_passes.append(f"{rel}:{node.lineno}")

    assert not bare_excepts, (
        f"Found {len(bare_excepts)} bare `except:` clauses in backend/app:\n"
        + "\n".join(bare_excepts)
    )
    assert not except_passes, (
        f"Found {len(except_passes)} silent `except ...: pass` clauses in backend/app:\n"
        + "\n".join(except_passes)
    )


def test_wave35_core_and_security_no_silent_broad_except():
    guarded_files = (
        "core/industry_packs/__init__.py",
        "core/utils.py",
        "db/security.py",
    )
    silent_hits: list[str] = []
    for rel in guarded_files:
        py_file = APP_ROOT / rel
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.ExceptHandler)
                and isinstance(node.type, ast.Name)
                and node.type.id == "Exception"
                and len(node.body) == 1
                and isinstance(node.body[0], (ast.Return, ast.Continue, ast.Pass))
            ):
                silent_hits.append(f"{rel}:{node.lineno}")

    assert not silent_hits, (
        "Found silent unlogged `except Exception: return/continue/pass` in core/security helpers:\n"
        + "\n".join(silent_hits)
    )
