"""Wave 4 regression gates: industry decoupling zero-out in agent & frontend APS."""

from __future__ import annotations

import pathlib

from backend.app.agent import card_builders, orchestrator
from backend.app.db.connection import db_session


def test_orchestrator_sanitize_preserves_non_food_units() -> None:
    sample = "标准产能 120 件/h，合 240 件/小时，单价 18 元/件，预计交付 500 件。"
    # Default (non-food / unspecified) must NOT rewrite 件 -> 箱
    out_default = orchestrator._sanitize_business_language(sample)
    assert "120 件/h" in out_default
    assert "240 件/小时" in out_default
    assert "18 元/件" in out_default
    assert "箱/h" not in out_default

    # Explicit food base_uom="箱" still normalizes cleanly
    out_food = orchestrator._sanitize_business_language(sample, base_uom="箱")
    assert "120 箱/h" in out_food
    assert "18 元/箱" in out_food


def test_card_builders_non_food_pack_has_no_food_hardcoding(monkeypatch) -> None:
    from backend.app.core import industry_packs

    def _fake_discrete_pack(_conn):
        return {
            "pack_id": "discrete_mfg",
            "label": "离散制造",
            "uom": {"base_uom": "件", "rate_uom": "件/h"},
            "terminology": {
                "changeover_label": "换模/调机切换策略",
                "changeover_short_label": "换线/换模",
            },
        }

    monkeypatch.setattr(industry_packs, "get_active_pack", _fake_discrete_pack)
    with db_session() as conn:
        card = card_builders.build_structured_card(
            conn,
            question="请问排程规则和冻结期标准是什么？",
            tool_traces=[],
            tool_outputs=[],
            freeze_guard={},
            missing_entities={},
            missing_premise={},
            _get_scale_summary=lambda _c: {"sku_count": 10},
            _extract_sku_from_db=lambda _c, _q: None,
            _cites_for_tool=lambda *_a, **_kw: [],
        )
        blob = str(card)
        assert "CIP" not in blob
        assert "过敏原" not in blob
        assert "食品效期" not in blob
        assert "商超允收" not in blob
        assert "东莞总仓" not in blob


def test_frontend_aps_components_have_no_hardcoded_food_labels() -> None:
    root = pathlib.Path(__file__).resolve().parents[2] / "frontend" / "src" / "components" / "aps"
    cap_modals = (root / "ApsCapacityModals.tsx").read_text(encoding="utf-8")
    kpi_ribbon = (root / "ApsCompactKpiRibbon.tsx").read_text(encoding="utf-8")
    swimlanes = (root / "ApsGanttSwimlanes.tsx").read_text(encoding="utf-8")

    assert "箱/h" not in cap_modals
    assert "箱 / 小时" not in cap_modals
    assert "换线/清洗" not in kpi_ribbon
    assert "isFoodPack ? 'h洗' : 'h换'" in swimlanes
    assert "isFoodPack ? '免洗' : '免换'" in swimlanes
