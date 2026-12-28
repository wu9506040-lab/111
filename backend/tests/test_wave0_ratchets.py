"""Wave 0 架构棘轮守卫测试（零生产代码侵入）。

覆盖三大棘轮：
1. 多写者棘轮（Bounded Context Multi-Writer Ratchet）：禁止任意数据库表的写入服务数超过基线；
2. 硬编码棘轮（Hardcoded Demo/Food Constants Ratchet）：禁止核心引擎新增硬编码 SKU / 工厂 / 产线 / 食品品类 / 基准日 / 企业名；
3. 确定性与静默异常棘轮（Determinism & Silent-Except Ratchet）：禁止核心引擎新增 now/today/time、random.* 或静默吞异常（except ...: pass/continue/return {}|[]）。

原则：数字只允许持平或下降，不允许上涨；整改下降后可同步收紧 baselines/wave0_ratchet_baseline.json。
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SERVICES_DIR = PROJECT_ROOT / "backend" / "app" / "services"
BASELINE_PATH = Path(__file__).resolve().parent / "baselines" / "wave0_ratchet_baseline.json"

SEED_AND_DEMO_FILES = frozenset({
    "food_factory_seed.py",
    "demo_pack.py",
    "medium_factory_scale.py",
    "v14_1_audit_fix.py",
    "data_foundation.py",
    "migrations.py",
    "connection.py",
})

HARDCODE_EXCLUDED_FILES = SEED_AND_DEMO_FILES | frozenset({
    "industry_intel.py",
    "onboarding_wizard.py",
})

CORE_DETERMINISM_ENGINES = (
    "aps.py",
    "aps_cpsat.py",
    "aps_solver.py",
    "consensus.py",
    "forecasting.py",
    "sop.py",
    "mrp_engine.py",
    "inventory_truth.py",
    "lot_lifecycle.py",
    "safety_stock_engine.py",
    "cockpit.py",
    "ingestion.py",
)

WRITE_SQL_PAT = re.compile(
    r"\b(?:INSERT\s+(?:OR\s+\w+\s+)?INTO|UPDATE|DELETE\s+FROM)\s+([a-zA-Z_][a-zA-Z0-9_]*)",
    re.I,
)
SQL_NOISE_TOKENS = frozenset({"set", "values", "select", "where", "from", "into"})

HARDCODE_PATTERNS: dict[str, re.Pattern[str]] = {
    "sku_100x": re.compile(r"SKU-10\d\d"),
    "company_name": re.compile(r"东莞鼎峰|鼎峰"),
    "food_categories": re.compile(r"['\"](?:礼盒|糕点|糖果|饮料|零食|冲调|酥心糖|沙琪玛|坚果礼盒)['\"]"),
    "factory_codes": re.compile(r"['\"](?:DG|FS|SZ)['\"]"),
    "line_codes": re.compile(r"['\"]L(?:[1-9]|1[0-2])['\"]"),
    "base_date_literal": re.compile(r"2026-12-07"),
}

NOW_PAT = re.compile(r"datetime\.now\(|date\.today\(|time\.time\(")
RANDOM_PAT = re.compile(r"\brandom\.")
SILENT_EXCEPT_PAT = re.compile(
    r"except\s+(?:Exception)?\s*:\s*\n\s*(?:pass|continue|return\s+\{\}|return\s+\[\])"
)


def scan_multi_writer_tables() -> dict[str, list[str]]:
    writers: dict[str, set[str]] = defaultdict(set)
    for py in sorted(SERVICES_DIR.glob("*.py")):
        if py.name in SEED_AND_DEMO_FILES:
            continue
        txt = py.read_text(encoding="utf-8", errors="ignore")
        for m in WRITE_SQL_PAT.finditer(txt):
            tbl = m.group(1).lower()
            if tbl not in SQL_NOISE_TOKENS:
                writers[tbl].add(py.name)
    return {
        tbl: sorted(svcs)
        for tbl, svcs in sorted(writers.items())
        if len(svcs) >= 2
    }


def scan_hardcoded_constants() -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for category, pat in HARDCODE_PATTERNS.items():
        hits: dict[str, int] = {}
        for py in sorted(SERVICES_DIR.glob("*.py")):
            if py.name in HARDCODE_EXCLUDED_FILES:
                continue
            txt = py.read_text(encoding="utf-8", errors="ignore")
            cnt = len(pat.findall(txt))
            if cnt > 0:
                hits[py.name] = cnt
        out[category] = hits
    return out


def scan_determinism_and_silent_except() -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for name in CORE_DETERMINISM_ENGINES:
        p = SERVICES_DIR / name
        if not p.exists():
            continue
        txt = p.read_text(encoding="utf-8", errors="ignore")
        out[name] = {
            "wall_clock_calls": len(NOW_PAT.findall(txt)),
            "random_calls": len(RANDOM_PAT.findall(txt)),
            "silent_excepts": len(SILENT_EXCEPT_PAT.findall(txt)),
        }
    return out


def build_snapshot() -> dict[str, Any]:
    mw = scan_multi_writer_tables()
    return {
        "multi_writer_counts": {tbl: len(svcs) for tbl, svcs in mw.items()},
        "hardcoded_constants": scan_hardcoded_constants(),
        "determinism_and_silent_except": scan_determinism_and_silent_except(),
    }


def _load_baseline() -> dict[str, Any]:
    assert BASELINE_PATH.exists(), f"缺少 Wave 0 基线文件：{BASELINE_PATH}"
    return json.loads(BASELINE_PATH.read_text(encoding="utf-8"))


def test_ratchet_multi_writer_tables_do_not_increase() -> None:
    """多写者棘轮：任何核心表写入服务数不得高于基线（允许持平或减少）。"""
    baseline_counts: dict[str, int] = _load_baseline()["multi_writer_counts"]
    current = scan_multi_writer_tables()
    regressions: list[str] = []
    for tbl, svcs in current.items():
        cur_cnt = len(svcs)
        base_cnt = baseline_counts.get(tbl, 1)
        if cur_cnt > base_cnt:
            regressions.append(
                f"  - 表 `{tbl}` 写入服务数上涨：{base_cnt} -> {cur_cnt}（当前写入方：{', '.join(svcs)}）"
            )
    assert not regressions, (
        "检测到新的多写者扩散（违反 Bounded Context 棘轮）：\n" + "\n".join(regressions)
    )


def test_ratchet_hardcoded_constants_do_not_increase() -> None:
    """硬编码棘轮：核心服务中硬编码 SKU/工厂/产线/品类/基准日/企业名不得高于基线。"""
    baseline_hc: dict[str, dict[str, int]] = _load_baseline()["hardcoded_constants"]
    current = scan_hardcoded_constants()
    regressions: list[str] = []
    for category, file_hits in current.items():
        base_files = baseline_hc.get(category, {})
        for fname, cur_cnt in file_hits.items():
            base_cnt = base_files.get(fname, 0)
            if cur_cnt > base_cnt:
                regressions.append(
                    f"  - [{category}] `{fname}` 硬编码计数上涨：{base_cnt} -> {cur_cnt}"
                )
    assert not regressions, (
        "检测到新增硬编码业务常量（违反去演示化棘轮）：\n" + "\n".join(regressions)
    )


def test_ratchet_determinism_and_silent_excepts_do_not_increase() -> None:
    """确定性与静默异常棘轮：核心引擎不得新增系统时钟调用、random 调用或静默吞异常。"""
    baseline_det: dict[str, dict[str, int]] = _load_baseline()["determinism_and_silent_except"]
    current = scan_determinism_and_silent_except()
    regressions: list[str] = []
    for fname, metrics in current.items():
        base_m = baseline_det.get(fname, {"wall_clock_calls": 0, "random_calls": 0, "silent_excepts": 0})
        if metrics["random_calls"] > 0:
            regressions.append(
                f"  - `{fname}` 禁止使用 random.*（当前 {metrics['random_calls']} 处）"
            )
        for key in ("wall_clock_calls", "silent_excepts"):
            if metrics[key] > base_m.get(key, 0):
                regressions.append(
                    f"  - `{fname}` {key} 上涨：{base_m.get(key, 0)} -> {metrics[key]}"
                )
    assert not regressions, (
        "检测到确定性或静默异常退化（违反工程可靠性棘轮）：\n" + "\n".join(regressions)
    )


def test_ratchet_baseline_schema_completeness() -> None:
    """确保基线文件包含全部三大棘轮分区且无空基线。"""
    base = _load_baseline()
    assert isinstance(base["multi_writer_counts"], dict), "multi_writer_counts 基线缺失或非字典"
    assert set(HARDCODE_PATTERNS.keys()) <= set(base["hardcoded_constants"].keys())
    assert len(base["determinism_and_silent_except"]) >= 10
