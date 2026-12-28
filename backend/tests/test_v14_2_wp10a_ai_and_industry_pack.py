"""WP-10a & WP-09 Foundation verification tests:
1. AI local fallback (<2s, no 'Connection error.') returns structured action_draft and parses L10/L11/L12.
2. Zero stale '3 仓 14 SKU' / '预测净毛利' / 6-line regex strings remain in backend/app/agent/.
3. Industry pack switching to discrete_mfg drives radar keywords, title/subtitle, and offline fallback (never food),
   and industry_intel.py has 0 '毛利率' / '净利润' / 'M-030' hardcoding and fixes the logistics dead branch.
"""

from __future__ import annotations

import re
import shutil
import sqlite3
import time
from pathlib import Path
from unittest.mock import patch

import pytest

from backend.app.agent import llm_client, orchestrator
from backend.app.core import industry_packs
from backend.app.services import industry_intel

REPO_ROOT = Path(__file__).resolve().parents[2]
LIVE_DB = REPO_ROOT / "var" / "platform.db"


@pytest.fixture()
def temp_db_conn(tmp_path: Path):
    """Clone var/platform.db into a temporary path so the live DB is never mutated."""
    dst = tmp_path / "test_platform.db"
    shutil.copy2(LIVE_DB, dst)
    conn = sqlite3.connect(str(dst))
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def test_ai_local_fallback_action_draft_and_fast_latency(temp_db_conn: sqlite3.Connection) -> None:
    """Empty key AND unreachable LLM must fast-fallback <2s and return structured action_draft (never Connection error.)."""
    llm_client.reset_circuit_breaker()
    # 1) Disable / clear LLM key
    temp_db_conn.execute(
        "UPDATE llm_config SET api_key = '', enabled = 0 WHERE id = 1"
    )
    prompt = "将 SKU-1001 下周预测上调 20% 并模拟影响"

    t0 = time.perf_counter()
    res = orchestrator.ask_agent(temp_db_conn, question=prompt, context={"route": "/demand", "factory": "all"})
    elapsed = time.perf_counter() - t0

    assert elapsed < 2.0, f"Empty-key fallback took too long: {elapsed:.2f}s"
    assert "Connection error" not in res["answer"]
    draft = res.get("action_draft")
    assert isinstance(draft, dict), "Expected structured action_draft"
    assert draft["action_type"] == "demand_forecast_adjust"
    assert draft["sku_id"] == "SKU-1001"
    assert draft["delta_pct"] == 20.0
    assert draft["before_preview"]["forecast_qty"] > 0
    assert draft["after_preview"]["forecast_qty"] > draft["before_preview"]["forecast_qty"]
    assert draft["sandbox_payload"]["sku_ids"] == ["SKU-1001"]
    assert draft["apply_payload"]["endpoint"] == "/demand/bulk-adjust"
    assert draft["apply_payload"]["body"]["pct"] == 20.0
    assert draft["summary"]

    # 2) Simulate configured but unreachable LLM endpoint -> fast TCP preflight fallback <2s
    llm_client.reset_circuit_breaker()
    temp_db_conn.execute(
        """
        INSERT INTO llm_config (id, provider_preset, base_url, api_key, model, temperature, enabled, updated_at)
        VALUES (1, 'custom', 'http://127.0.0.1:1/v1', 'sk-unreachable-test', 'test-model', 0.1, 1, '2026-12-22T00:00:00')
        ON CONFLICT(id) DO UPDATE SET
            provider_preset = excluded.provider_preset,
            base_url = excluded.base_url,
            api_key = excluded.api_key,
            model = excluded.model,
            enabled = 1
        """
    )
    t1 = time.perf_counter()
    res_unreach = orchestrator.ask_agent(temp_db_conn, question=prompt, context={"route": "/mps", "factory": "all"})
    elapsed_unreach = time.perf_counter() - t1

    assert elapsed_unreach < 2.0, f"Unreachable LLM fallback took too long: {elapsed_unreach:.2f}s"
    assert "Connection error" not in res_unreach["answer"]
    assert res_unreach["action_draft"]["sku_id"] == "SKU-1001"
    assert res_unreach["action_draft"]["delta_pct"] == 20.0


def test_ai_line_regex_parses_L10_L11_L12(temp_db_conn: sqlite3.Connection) -> None:
    """Line extractor & agent routing must recognize L10, L11, L12 accurately."""
    assert orchestrator._extract_line("查询 L10 产线当前负荷") == "L10"
    assert orchestrator._extract_line("L11产线今天排产如何") == "L11"
    assert orchestrator._extract_line("检查 L12 灌装线状态") == "L12"
    assert orchestrator._extract_lines("对比 L10、L11 和 L12 负荷") == ["L10", "L11", "L12"]

    llm_client.reset_circuit_breaker()
    temp_db_conn.execute("UPDATE llm_config SET api_key = '', enabled = 0 WHERE id = 1")
    res = orchestrator.ask_agent(
        temp_db_conn,
        question="查看 L10、L11 和 L12 产线当前负荷与在排工单情况",
        context={"route": "/aps", "factory": "all"},
    )
    assert "Connection error" not in res["answer"]
    assert "L10" in res["answer"]
    assert "L11" in res["answer"]
    assert "L12" in res["answer"]


def test_no_stale_prompts_in_agent_package() -> None:
    """Ensure no stale '3 仓 14 SKU', 'SKU-1014', '预测净毛利', or 1-9/1-6 line regex remain in backend/app/agent/."""
    agent_dir = REPO_ROOT / "backend" / "app" / "agent"
    forbidden_patterns = [
        r"3\s*仓",
        r"14\s*SKU",
        r"14\s*(?:个|款)",
        r"SKU-1014",
        r"预测净毛利",
        r"L\(\[1-9\]\)",
        r"L\(\[1-6\]\)",
    ]
    for py_file in sorted(agent_dir.glob("*.py")):
        content = py_file.read_text(encoding="utf-8")
        for pat in forbidden_patterns:
            matches = re.findall(pat, content)
            assert not matches, f"Found stale pattern {pat!r} in {py_file.name}: {matches}"


def test_industry_pack_switch_discrete_mfg_intel_radar_and_units(temp_db_conn: sqlite3.Connection) -> None:
    """Switching to discrete_mfg must return discrete/electronics radar items, title, and unit '件' (never food)."""
    # 1) Switch pack and verify unit metadata
    caps = industry_packs.switch_industry_pack(temp_db_conn, pack_id="discrete_mfg", actor="测试员")
    assert caps["active_pack_id"] == "discrete_mfg"
    assert caps["base_unit"] == "件"
    assert caps["uom"]["base_unit"] == "件"
    assert caps["uom"]["base_uom"] == "件"
    assert caps["radar_title"] == "行业情报雷达 · 通用离散 / 3C 电子"

    # 2) Mock RSS with mixed discrete + food articles -> verify pack['intel_keywords'] passes through 859 -> 607
    mixed_rss = [
        {
            "title": "车规 MCU 芯片交期拉长，半导体元器件供应紧缺",
            "link": "https://example.com/chip-1",
            "summary_raw": "受晶圆产能波动影响，核心芯片与 PCB 元器件交期延迟。",
            "pub_date": "2026-12-21 10:00:00",
            "source_name": "电子时报",
        },
        {
            "title": "白砂糖现货报价上涨，糖果糕点烘焙成本承压",
            "link": "https://example.com/sugar-1",
            "summary_raw": "春节年货礼盒备货带动白砂糖和面粉价格波动。",
            "pub_date": "2026-12-21 09:00:00",
            "source_name": "食品网",
        },
    ]
    with patch.object(industry_intel, "_fetch_rss", return_value=mixed_rss):
        feed_live = industry_intel.get_feed(temp_db_conn, force=True)

    assert feed_live["active_pack_id"] == "discrete_mfg"
    assert feed_live["radar_title"] == "行业情报雷达 · 通用离散 / 3C 电子"
    assert feed_live["summary"]["radar_title"] == "行业情报雷达 · 通用离散 / 3C 电子"
    assert len(feed_live["items"]) >= 1
    titles_live = " ".join(it["title"] for it in feed_live["items"])
    assert "芯片" in titles_live or "元器件" in titles_live
    assert "白砂糖" not in titles_live

    # 3) Mock RSS failure -> offline fallback must be discrete_mfg (NOT food!)
    with patch.object(industry_intel, "_fetch_rss", side_effect=industry_intel.IntelFetchError("offline")):
        temp_db_conn.execute("DELETE FROM industry_intel_batches")
        temp_db_conn.execute("DELETE FROM industry_intel_items")
        feed_fb = industry_intel.get_feed(temp_db_conn, force=True)

    assert feed_fb["active_pack_id"] == "discrete_mfg"
    assert feed_fb["radar_title"] == "行业情报雷达 · 通用离散 / 3C 电子"
    assert len(feed_fb["items"]) >= 3
    fb_text = " ".join(f"{it['title']} {it['summary']}" for it in feed_fb["items"])
    assert any(k in fb_text for k in ("芯片", "铜价", "海运", "RoHS"))
    assert "白砂糖" not in fb_text
    assert "寒潮" not in fb_text


def test_industry_intel_cleanliness_and_dead_branch_fix() -> None:
    """Verify 0 '毛利率'/'净利润'/'M-030' hardcoding and fixed logistics classification branch."""
    intel_path = REPO_ROOT / "backend" / "app" / "services" / "industry_intel.py"
    src = intel_path.read_text(encoding="utf-8")
    assert "毛利率" not in src, "Found stale '毛利率' in industry_intel.py"
    assert "净利润" not in src, "Found stale '净利润' in industry_intel.py"
    assert "M-030" not in src, "Found colliding hardcoded 'M-030' in industry_intel.py"

    # Verify previously dead branch for freight/logistics cost now classifies as logistics
    cls = industry_intel._classify("华南干线运费与物流成本上涨", "冷链物流运费上调 8%", pack_id="fmcg_food")
    assert cls["category"] == "冷链物流"


def test_frontend_termtip_and_aisidebar_sanity() -> None:
    """Verify TermTip covers all 13 supply-chain terms and AiSidebar has no stale '预测净毛利'."""
    termtip_src = (REPO_ROOT / "frontend" / "src" / "components" / "TermTip.tsx").read_text(encoding="utf-8")
    required_terms = ["WAPE", "FVA", "OTIF", "DOS", "MOQ", "ATP", "CP-SAT", "MTTR", "Pegging", "RCCP", "WIP", "CIP", "QMS"]
    for t in required_terms:
        assert t in termtip_src, f"Missing glossary term {t} in TermTip.tsx"

    sidebar_src = (
        (REPO_ROOT / "frontend" / "src" / "components" / "AiSidebar.tsx").read_text(encoding="utf-8")
        + "\n"
        + (REPO_ROOT / "frontend" / "src" / "components" / "ai" / "AiSidebarPrimitives.tsx").read_text(encoding="utf-8")
    )
    assert "预测净毛利" not in sidebar_src
    assert "一键入沙箱推演" in sidebar_src
    assert "确认执行生效" in sidebar_src
    assert "/mps" in sidebar_src
    assert "/inventory" in sidebar_src
    assert "/decisions" in sidebar_src
