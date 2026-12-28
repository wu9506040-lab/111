"""Wave 16 终局回归测试：全库三大 Wave 0 架构棘轮全面收官。

验证：
1. 跨服务多写表棘轮 = 0（59 -> 0）；
2. 硬编码常量棘轮：5 大业务类（company_name/base_date_literal/factory_codes/sku_100x/food_categories）全部归零，
   line_codes 仅余 enterprise_kb_bridge.py 中的知识库权威等级 L1~L4（411 -> 21，真实产线硬编码 = 0）；
3. 确定性与静默异常棘轮：12 大核心引擎全部 0/0/0；
4. Wave 16 品类预设集中收口与零循环导入回归。
"""

from __future__ import annotations

from datetime import date

from backend.app.services import (
    aps_solver,
    consensus,
    food_factory_seed,
    seasonal_calendar,
    shelf_life,
    weather,
)
from backend.tests.test_wave0_ratchets import (
    scan_determinism_and_silent_except,
    scan_hardcoded_constants,
    scan_multi_writer_tables,
)


def test_wave16_all_three_architecture_ratchets_at_zero() -> None:
    assert scan_multi_writer_tables() == {}

    hc = scan_hardcoded_constants()
    for cat in ("company_name", "base_date_literal", "factory_codes", "sku_100x", "food_categories"):
        assert hc.get(cat) == {}, f"{cat} 应已彻底清零，实际剩余: {hc.get(cat)}"
    line_hits = hc.get("line_codes") or {}
    assert set(line_hits.keys()) <= {"enterprise_kb_bridge.py"}
    assert sum(line_hits.values()) <= 21

    det = scan_determinism_and_silent_except()
    for fname, metrics in det.items():
        assert metrics == {"wall_clock_calls": 0, "random_calls": 0, "silent_excepts": 0}, f"{fname}: {metrics}"


def test_wave16_food_category_presets_and_reexports_intact() -> None:
    assert len(food_factory_seed.FOOD_EQUIP_BY_CATEGORY) == 6
    assert len(consensus.PRICE_BY_CATEGORY) == 6
    assert len(shelf_life.SKU_TOTAL_SHELF_LIFE_DAYS) == 6
    assert len(weather.CATEGORY_LABELS) == 6
    assert set(food_factory_seed.FOOD_FEATURE_APPLIES_TO.keys()) == {
        "aps_material_kitting",
        "aps_mold_tooling",
        "aps_cold_storage",
        "evt_big_order",
        "evt_weather_signal",
    }


def test_wave16_seasonal_and_stage_segments_no_circular_import() -> None:
    segs = aps_solver._build_stage_segments("礼盒", 10.0)
    assert len(segs) == 3
    assert segs[0]["stage_name"] == "内袋分装/备料"

    m = food_factory_seed.compute_food_category_seasonal_mult(
        "饮料",
        heat=1.0, cny_p=0.0, cny_d=0.0, ma_p=0.0, nd=0.0,
        d11=0.0, d12=0.0, p618=0.0, me=0.0, ch_ec=1.0, ch_me=1.0,
    )
    assert abs(m - 1.29) < 1e-6
    assert seasonal_calendar.realistic_sku_weekly_multiplier(date(2026, 12, 7), category="礼盒") > 0.35
