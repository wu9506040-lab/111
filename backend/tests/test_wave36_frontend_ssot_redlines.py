"""Wave 36 — Frontend SSOT, Business Redline & Cleanliness Guard.

Locks four verified invariants across `frontend/src/**/*.{ts,tsx}`:
1. Zero dirty margin/profit relabeling (`.replace(/毛利`, `预测净毛利`, `净利润同向变动`,
   `销售金额率`, `undefined趋势`).
2. Zero stray `console.log(` debugging statements in production frontend source.
3. Zero `usable_onhand ?? m.on_hand` aliasing in CSV exports (never export unadjusted
   on_hand containing QMS-quarantined/expired stock as usable stock).
4. Zero fake FEFO demand fallback (`required_qty ?? 100`) or empty-list `if (!jobs.length) return 100;`
   inflated kitting rate in `InventoryKittingPage.tsx`.
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_SRC = REPO_ROOT / "frontend" / "src"

FORBIDDEN_SSOT_PATTERNS = (
    ".replace(/毛利",
    "预测净毛利",
    "净利润同向变动",
    "销售金额率",
    "undefined趋势",
    "console.log(",
    "usable_onhand ?? m.on_hand",
    "required_qty ?? 100",
    "if (!jobs.length) return 100;",
)


def test_wave36_frontend_ssot_redlines_clean():
    hits: list[str] = []
    for ts_file in sorted(FRONTEND_SRC.rglob("*.ts*")):
        if not ts_file.is_file():
            continue
        text = ts_file.read_text(encoding="utf-8")
        rel = ts_file.relative_to(REPO_ROOT).as_posix()
        for lineno, line in enumerate(text.splitlines(), start=1):
            for pat in FORBIDDEN_SSOT_PATTERNS:
                if pat in line:
                    hits.append(f"{rel}:{lineno}: forbidden '{pat}' -> {line.strip()}")

    assert not hits, (
        f"Found {len(hits)} frontend SSOT / redline violations:\n" + "\n".join(hits)
    )
