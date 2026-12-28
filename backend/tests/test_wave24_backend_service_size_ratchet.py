"""Wave 24 — Backend Service Monolith Size Ratchet & Solver Kernel DAG Isolation Guard.

Locks two backend service architecture invariants:
1. No service module in `backend/app/services/*.py` may exceed its recorded line ceiling
   in `baselines/wave24_backend_service_ratchet_baseline.json` (and any new service must
   stay <= `new_service_max_lines`).
2. `aps_solver_kernel.py` must remain a pure 1-way DAG computation module:
   - zero imports of `aps` (no circular dependency)
   - zero SQL write statements (`INSERT`/`UPDATE`/`DELETE`/`REPLACE`) to preserve 0 multi-writer tables.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SERVICES_DIR = REPO_ROOT / "backend" / "app" / "services"
BASELINE_PATH = Path(__file__).resolve().parent / "baselines" / "wave24_backend_service_ratchet_baseline.json"
SQL_WRITE_PATTERN = re.compile(r"\b(INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM|REPLACE\s+INTO)\b", re.I)


def _load_baseline() -> dict:
    return json.loads(BASELINE_PATH.read_text(encoding="utf-8"))


def test_wave24_backend_service_line_count_ratchet():
    baseline = _load_baseline()
    ceilings: dict[str, int] = baseline["service_line_ceilings"]
    new_cap = int(baseline.get("new_service_max_lines", 1800))

    violations: list[str] = []
    for svc_file in sorted(SERVICES_DIR.glob("*.py")):
        line_count = len(svc_file.read_text(encoding="utf-8").splitlines())
        cap = ceilings.get(svc_file.name, new_cap)
        if line_count > cap:
            violations.append(f"{svc_file.name}: {line_count} lines > ceiling {cap}")

    assert not violations, (
        "Backend service monolith ratchet regression:\n" + "\n".join(violations)
    )


def test_wave24_aps_solver_kernel_is_pure_and_acyclic():
    kernel_path = SERVICES_DIR / "aps_solver_kernel.py"
    src = kernel_path.read_text(encoding="utf-8")

    # 1. Zero SQL writes inside solver kernel
    write_hits = SQL_WRITE_PATTERN.findall(src)
    assert not write_hits, f"aps_solver_kernel.py must be read/compute-only, found SQL writes: {write_hits}"

    # 2. Zero upward/cyclic imports of `aps.py`
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            assert node.module != "backend.app.services.aps" and node.module != "app.services.aps", (
                f"Cyclic import of aps.py detected in aps_solver_kernel.py: from {node.module}"
            )
            if node.module in ("backend.app.services", "app.services"):
                for alias in node.names:
                    assert alias.name != "aps", "Cyclic `from ...services import aps` in aps_solver_kernel.py"
        elif isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name not in ("backend.app.services.aps", "app.services.aps"), (
                    f"Cyclic import of aps.py detected: import {alias.name}"
                )
