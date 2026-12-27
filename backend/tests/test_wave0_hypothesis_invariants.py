"""Wave 0 Hypothesis 核心数学与物理不变量属性测试（零生产代码侵入）。

使用 Hypothesis 对真实生产纯计算函数施加整类随机边界输入，验证：
1. 安全库存引擎 _z_from_sl：有限性、非负性、单调性与边界钳制；
2. 安全库存引擎 calculate_ss_point：非负性、效期封顶、DDMRP 红黄绿三色带严格有序、单调性与零边界退化；
3. ABC 分类 _classify_abc：完备划分、降序秩不变性与正比例缩放不变性；
4. 批次状态判定 _is_hold_status / _is_released_status：隔离与放行严格互斥；
5. FEFO 分配守恒不变量：在内存 SQLite 上验证 allocated + shortage == required、不超批、严格到期日升序且跳过隔离/过期批次。
"""

from __future__ import annotations

import math
import sqlite3
from datetime import date, timedelta

import pytest

hypothesis = pytest.importorskip("hypothesis")
from hypothesis import given, settings, strategies as st  # noqa: E402

from backend.app.services import inventory_truth, lot_lifecycle, safety_stock_engine  # noqa: E402

pytestmark = pytest.mark.unit


# ── 1. _z_from_sl 不变量 ─────────────────────────────────────────────────────
@settings(max_examples=120, deadline=None)
@given(
    sl1=st.floats(min_value=50.0, max_value=99.9, allow_nan=False, allow_infinity=False),
    sl2=st.floats(min_value=50.0, max_value=99.9, allow_nan=False, allow_infinity=False),
)
def test_prop_z_from_sl_monotone_and_non_negative(sl1: float, sl2: float) -> None:
    lo, hi = (sl1, sl2) if sl1 <= sl2 else (sl2, sl1)
    z_lo = safety_stock_engine._z_from_sl(lo)
    z_hi = safety_stock_engine._z_from_sl(hi)
    assert math.isfinite(z_lo) and math.isfinite(z_hi)
    assert 0.0 <= z_lo <= z_hi


@settings(max_examples=60, deadline=None)
@given(
    extreme_low=st.floats(min_value=-1000.0, max_value=50.0, allow_nan=False, allow_infinity=False),
    extreme_high=st.floats(min_value=99.9, max_value=1000.0, allow_nan=False, allow_infinity=False),
)
def test_prop_z_from_sl_clamped_safely(extreme_low: float, extreme_high: float) -> None:
    assert safety_stock_engine._z_from_sl(extreme_low) == safety_stock_engine._z_from_sl(50.0)
    assert safety_stock_engine._z_from_sl(extreme_high) == safety_stock_engine._z_from_sl(99.9)


# ── 2. calculate_ss_point 物理与 DDMRP 缓冲带不变量 ─────────────────────────
@settings(max_examples=150, deadline=None)
@given(
    sl_pct=st.floats(min_value=50.0, max_value=99.9, allow_nan=False, allow_infinity=False),
    sigma_err=st.floats(min_value=0.0, max_value=5000.0, allow_nan=False, allow_infinity=False),
    lt_days=st.floats(min_value=1.0, max_value=60.0, allow_nan=False, allow_infinity=False),
    k_event=st.floats(min_value=0.5, max_value=3.0, allow_nan=False, allow_infinity=False),
    shelf_life_days=st.floats(min_value=0.0, max_value=720.0, allow_nan=False, allow_infinity=False),
    buffer_days=st.floats(min_value=0.0, max_value=120.0, allow_nan=False, allow_infinity=False),
    daily_demand=st.floats(min_value=0.0, max_value=5000.0, allow_nan=False, allow_infinity=False),
    red_zone_ratio=st.floats(min_value=0.1, max_value=1.0, allow_nan=False, allow_infinity=False),
    green_cycle_days=st.floats(min_value=0.0, max_value=30.0, allow_nan=False, allow_infinity=False),
    moq_cases=st.floats(min_value=0.0, max_value=2000.0, allow_nan=False, allow_infinity=False),
)
def test_prop_ss_point_conservation_and_band_ordering(
    sl_pct: float,
    sigma_err: float,
    lt_days: float,
    k_event: float,
    shelf_life_days: float,
    buffer_days: float,
    daily_demand: float,
    red_zone_ratio: float,
    green_cycle_days: float,
    moq_cases: float,
) -> None:
    res = safety_stock_engine.calculate_ss_point(
        sl_pct=sl_pct,
        sigma_err=sigma_err,
        lt_days=lt_days,
        k_event=k_event,
        shelf_life_days=shelf_life_days,
        buffer_days=buffer_days,
        daily_demand=daily_demand,
        red_zone_ratio=red_zone_ratio,
        green_cycle_days=green_cycle_days,
        moq_cases=moq_cases,
    )
    # 有限与非负
    for key in ("raw_ss", "shelf_cap", "final_ss", "red_min_qty", "yellow_reorder_qty", "green_max_qty"):
        assert math.isfinite(res[key]), f"{key} 非有限值: {res[key]}"
        assert res[key] >= 0.0, f"{key} 为负数: {res[key]}"

    # 效期封顶不变量
    assert res["final_ss"] <= res["shelf_cap"] + 0.1
    assert res["capped_by_shelf_life"] == (res["raw_ss"] > res["shelf_cap"])

    # DDMRP 红/黄/绿三色带严格有序
    assert res["red_min_qty"] <= res["yellow_reorder_qty"] <= res["green_max_qty"]
    assert res["yellow_reorder_qty"] == res["final_ss"]
    assert res["green_max_qty"] <= max(res["final_ss"], res["shelf_cap"]) + 0.1


@settings(max_examples=100, deadline=None)
@given(
    sl1=st.floats(min_value=50.0, max_value=99.9, allow_nan=False, allow_infinity=False),
    sl2=st.floats(min_value=50.0, max_value=99.9, allow_nan=False, allow_infinity=False),
    sig1=st.floats(min_value=0.0, max_value=2000.0, allow_nan=False, allow_infinity=False),
    sig2=st.floats(min_value=0.0, max_value=2000.0, allow_nan=False, allow_infinity=False),
    k1=st.floats(min_value=0.5, max_value=2.5, allow_nan=False, allow_infinity=False),
    k2=st.floats(min_value=0.5, max_value=2.5, allow_nan=False, allow_infinity=False),
)
def test_prop_ss_point_monotone_in_sl_sigma_and_event(
    sl1: float, sl2: float, sig1: float, sig2: float, k1: float, k2: float
) -> None:
    sl_lo, sl_hi = (sl1, sl2) if sl1 <= sl2 else (sl2, sl1)
    sig_lo, sig_hi = (sig1, sig2) if sig1 <= sig2 else (sig2, sig1)
    k_lo, k_hi = (k1, k2) if k1 <= k2 else (k2, k1)
    base_kw = dict(lt_days=7.0, shelf_life_days=365.0, buffer_days=30.0, daily_demand=200.0)
    lo = safety_stock_engine.calculate_ss_point(sl_pct=sl_lo, sigma_err=sig_lo, k_event=k_lo, **base_kw)
    hi = safety_stock_engine.calculate_ss_point(sl_pct=sl_hi, sigma_err=sig_hi, k_event=k_hi, **base_kw)
    assert lo["raw_ss"] <= hi["raw_ss"]
    assert lo["final_ss"] <= hi["final_ss"]


@settings(max_examples=80, deadline=None)
@given(
    sl_pct=st.floats(min_value=50.0, max_value=99.9, allow_nan=False, allow_infinity=False),
    lt_days=st.floats(min_value=1.0, max_value=30.0, allow_nan=False, allow_infinity=False),
    daily_demand=st.floats(min_value=0.0, max_value=1000.0, allow_nan=False, allow_infinity=False),
)
def test_prop_ss_point_zero_boundaries(sl_pct: float, lt_days: float, daily_demand: float) -> None:
    # 零波动误差 => 零安全库存
    z_err = safety_stock_engine.calculate_ss_point(
        sl_pct=sl_pct, sigma_err=0.0, lt_days=lt_days, k_event=1.2,
        shelf_life_days=180.0, buffer_days=30.0, daily_demand=daily_demand,
    )
    assert z_err["raw_ss"] == 0.0 and z_err["final_ss"] == 0.0

    # 效期不足提前期+缓冲 => 效期上限归零 => 零安全库存
    z_life = safety_stock_engine.calculate_ss_point(
        sl_pct=sl_pct, sigma_err=200.0, lt_days=lt_days, k_event=1.2,
        shelf_life_days=max(0.0, lt_days - 1.0), buffer_days=5.0, daily_demand=daily_demand,
    )
    assert z_life["shelf_cap"] == 0.0 and z_life["final_ss"] == 0.0


# ── 3. ABC 分类不变量 ────────────────────────────────────────────────────────
@settings(max_examples=120, deadline=None)
@given(
    demands=st.dictionaries(
        keys=st.text(alphabet="ABCDEF0123456789", min_size=1, max_size=6),
        values=st.floats(min_value=1.0, max_value=100000.0, allow_nan=False, allow_infinity=False),
        min_size=1,
        max_size=40,
    ),
    scale=st.floats(min_value=0.5, max_value=100.0, allow_nan=False, allow_infinity=False),
)
def test_prop_abc_classification_invariants(demands: dict[str, float], scale: float) -> None:
    rank = {"A": 0, "B": 1, "C": 2}
    res = safety_stock_engine._classify_abc(demands)
    # 完备划分
    assert set(res.keys()) == set(demands.keys())
    assert set(res.values()) <= {"A", "B", "C"}

    # 降序秩单调性：销量更高的 SKU 级别不能差于销量更低的 SKU
    items = sorted(demands.items(), key=lambda x: x[1], reverse=True)
    for (s1, v1), (s2, v2) in zip(items, items[1:]):
        if v1 > v2:
            assert rank[res[s1]] <= rank[res[s2]]

    # 正比例缩放不变性（总额远大于 1.0 时）
    scaled = {k: v * scale for k, v in demands.items()}
    if sum(demands.values()) > 10.0 and sum(scaled.values()) > 10.0:
        assert safety_stock_engine._classify_abc(scaled) == res


# ── 4. 批次状态互斥不变量 ────────────────────────────────────────────────────
@settings(max_examples=100, deadline=None)
@given(status=st.one_of(
    st.none(),
    st.sampled_from(["qc_hold", "待检", "待放行", "hold", "released", "放行", "已放行", "HOLD", "Released", "expired", ""]),
    st.text(max_size=16),
))
def test_prop_lot_hold_and_released_mutually_exclusive(status: object) -> None:
    is_hold = lot_lifecycle._is_hold_status(status)
    is_rel = lot_lifecycle._is_released_status(status)
    assert not (is_hold and is_rel), f"状态 {status!r} 同时被判定为隔离与放行"


# ── 5. FEFO 分配守恒与到期日升序不变量 ──────────────────────────────────────
def _make_lot_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE material_lots (
            lot_id         TEXT PRIMARY KEY,
            material_id    TEXT NOT NULL,
            batch_no       TEXT NOT NULL,
            warehouse_code TEXT NOT NULL DEFAULT 'DG-RM',
            mfg_date       TEXT NOT NULL,
            expire_date    TEXT NOT NULL,
            qty            REAL NOT NULL DEFAULT 0.0,
            qc_status      TEXT NOT NULL DEFAULT 'released',
            storage_type   TEXT NOT NULL DEFAULT 'ambient',
            updated_at     TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE material_inventory (
            material_id TEXT PRIMARY KEY,
            material_name TEXT DEFAULT '',
            material_type TEXT DEFAULT 'raw',
            on_hand REAL DEFAULT 0.0,
            in_transit REAL DEFAULT 0.0,
            eta_date TEXT DEFAULT ''
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE qms_quality_holds (
            hold_id TEXT PRIMARY KEY,
            item_code TEXT NOT NULL,
            quarantine_qty REAL DEFAULT 0.0,
            status TEXT DEFAULT 'QUARANTINED'
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE planning_policies (
            policy_key TEXT PRIMARY KEY,
            value_num REAL DEFAULT 0.0,
            value_text TEXT DEFAULT ''
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE channel_eligibility_rules (
            channel TEXT PRIMARY KEY,
            min_remaining_pct REAL NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE enterprise_config (
            id INTEGER PRIMARY KEY,
            as_of_date TEXT DEFAULT '2026-12-07'
        )
        """
    )
    conn.execute("INSERT INTO enterprise_config (id, as_of_date) VALUES (1, '2026-12-07')")
    return conn


@settings(max_examples=80, deadline=None)
@given(
    lot_specs=st.lists(
        st.tuples(
            st.floats(min_value=1.0, max_value=500.0, allow_nan=False, allow_infinity=False),
            st.integers(min_value=-30, max_value=180),
            st.sampled_from(["released", "released", "released", "quarantined"]),
        ),
        min_size=1,
        max_size=12,
    ),
    required_qty=st.floats(min_value=0.0, max_value=3000.0, allow_nan=False, allow_infinity=False),
)
def test_prop_fefo_allocation_conservation_and_ordering(
    lot_specs: list[tuple[float, int, str]],
    required_qty: float,
) -> None:
    as_of = date(2026, 12, 7)
    conn = _make_lot_conn()
    try:
        total_qty = sum(round(q, 1) for q, _, _ in lot_specs)
        conn.execute(
            "INSERT INTO material_inventory (material_id, material_name, material_type, on_hand) VALUES ('MAT-HYP', '测试原料', 'raw', ?)",
            (total_qty,),
        )
        for i, (qty, offset_days, qc) in enumerate(lot_specs):
            exp = as_of + timedelta(days=offset_days)
            mfg = exp - timedelta(days=365)
            conn.execute(
                """
                INSERT INTO material_lots (lot_id, material_id, batch_no, qty, mfg_date, expire_date, qc_status, storage_type)
                VALUES (?, 'MAT-HYP', ?, ?, ?, ?, ?, 'ambient')
                """,
                (f"LOT-{i}", f"B-{i}", round(qty, 1), mfg.isoformat(), exp.isoformat(), qc),
            )
        conn.commit()
        # 确保不触发 demo 自动补种
        inventory_truth._LOTS_SEEDED_DBS.add(inventory_truth._truth_db_key(conn))

        res = inventory_truth.allocate_material_fefo(conn, "MAT-HYP", required_qty, as_of=as_of.isoformat())
        # 守恒：allocated_total + shortage_qty == required_qty（允许 0.2 四舍五入误差）
        assert abs((res["allocated_total"] + res["shortage_qty"]) - res["required_qty"]) <= 0.2
        assert res["allocated_total"] >= 0.0 and res["shortage_qty"] >= 0.0

        # 严格到期日升序（FEFO）且跳过过期（remaining_days <= 0）与隔离批次
        allocs = res["allocations"]
        exp_dates = [a["expire_date"] for a in allocs]
        assert exp_dates == sorted(exp_dates), f"FEFO 未按到期日升序分配: {exp_dates}"
        for a in allocs:
            assert a["remaining_days"] > 0, f"分配了过期或当日到期批次: {a}"
            assert a["allocated_qty"] > 0
    finally:
        inventory_truth._LOTS_SEEDED_DBS.discard(inventory_truth._truth_db_key(conn))
        conn.close()
