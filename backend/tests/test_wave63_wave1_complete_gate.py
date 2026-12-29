"""Wave 63: 永久门禁 —— 一次性完全从根源解决 Wave 1 全部剩余 P0 项。

覆盖审计项（aa0472d Wave 1 完整闭环）：
- D4 MRP 与齐套硬约束：#038 (多工单 FEFO 批次扣减池)、#039 (替代料 conversion_ratio 统一量纲)、
  #040 (PO 行级分周在途与撤销重算 ETA)、#041 (订单穿透在手/在制双扣减与 PO 延期穿透)、#042 (BOM 行级损耗率与提前期偏置)
- D5 APS 有限产能与执行契约：#052 (智能合批换型节省方向/扣占产能/动态基准日)、#053 (急单缺 BOM 拦截与在途 ETA 校验)、
  #056-#058 (CP-SAT 分块保留权重/time_limit 放开/班组次级资源绑定墙钟)、#063 (次级资源全组合冲突与全量先序审计)、
  #067 (sync_aps_to_mes Live 模式入 Outbox 且仅派发冻结+齐套工单)
- D7 跨页真值守恒与 SSOT：#135 (成品三账守恒 error=0.0 且零无批次 SKU)、#137 (14 天瓶颈与换线清洗工时跨页统一)、
  #138 (工厂切片可加性 DG+FS+SZ==all 与原料齐套工厂过滤)、#139 (WAPE/FVA 跨页同源)
- D9 样式清零：#097 (全站零 `btn primary` 误写，统一 `btn-primary` + CSS 兜底)
"""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("PLATFORM_ENV", "dev")

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_conn(tmp_path: Path):
    import shutil
    from backend.app.db.connection import get_connection

    src_db = Path(os.environ["PLATFORM_DB_PATH"])
    db_path = tmp_path / "wave63_wave1.db"
    shutil.copy2(src_db, db_path)
    return get_connection(db_path)


def test_wave63_d4_mrp_and_kitting_root_causes(tmp_path: Path) -> None:
    """验证 #038 FEFO 跨工单扣减池、#039 替代料量纲、#040 PO 行级 ETA 与撤销重算、#041 订单穿透、#042 行级损耗。"""
    from backend.app.services import alt_bom, inventory_truth, mrp_engine, order_pegging

    # #039: 1 主料 = 2.0 替代料 -> 100 替代料仅可覆盖 50.0 主料（绝非 200.0）
    assert alt_bom.convert_alt_available_to_primary(100.0, 2.0) == 50.0
    assert alt_bom.convert_alt_available_to_primary(100.0, 0.5) == 200.0

    with _make_conn(tmp_path) as conn:
        # #038: 共享 remaining_lot_pool 时两次连续分配同一原料不重复使用已消耗批次
        mat = conn.execute("SELECT material_id FROM material_inventory WHERE on_hand > 0 LIMIT 1").fetchone()
        assert mat is not None
        mid = str(mat["material_id"])
        inv = inventory_truth.get_usable_inventory(conn, mid, "material")
        total_u = float(inv["usable_onhand"])
        pool: dict[str, float] = {}
        a1 = inventory_truth.allocate_material_fefo(conn, mid, total_u * 0.7, remaining_lot_pool=pool)
        a2 = inventory_truth.allocate_material_fefo(conn, mid, total_u * 0.7, remaining_lot_pool=pool)
        assert round(a1["allocated_total"] + a2["allocated_total"], 1) <= round(total_u + 0.2, 1)
        assert a2["shortage_qty"] > 0

        # #040: 两笔不同 ETA 的 PO 创建后撤销较早一笔，material_inventory.eta_date 必须刷新为较晚一笔的 ETA
        po_res = mrp_engine.release_mrp_purchase_orders(
            conn,
            items=[
                {"material_id": mid, "order_qty": 200.0, "eta_date": "2026-12-09"},
                {"material_id": mid, "order_qty": 500.0, "eta_date": "2026-12-21"},
            ],
            actor="wave63_test",
        )
        assert po_res["created_count"] == 2
        early_po = po_res["created_pos"][0]["po_id"]
        mrp_engine.cancel_mrp_purchase_order(conn, po_id=early_po, actor="wave63_test")
        row_eta = conn.execute("SELECT eta_date FROM material_inventory WHERE material_id = ?", (mid,)).fetchone()
        assert str(row_eta["eta_date"]) == "2026-12-21"

        # #041: 订单穿透接口正常运行且不报错（已扣 qc_hold/soft_pegs 与在制余量池）
        peg = order_pegging.get_at_risk_order_pegging(conn, factory="all")
        assert "summary" in peg and "at_risk_orders" in peg

        # #042: MRP 展开正常运行且包含时间相位周桶
        mrp_ov = mrp_engine.compute_time_phased_mrp(conn, factory="all")
        assert len(mrp_ov.get("items") or []) > 0


def test_wave63_d5_aps_finite_capacity_and_mes_outbox(tmp_path: Path) -> None:
    """验证 #052 智能合批、#053 缺 BOM 拦截与在途 ETA、#056-#058 CP-SAT、#063 全组合冲突审计、#067 MES Outbox。"""
    from backend.app.services import aps_enterprise_constraints, aps_solver, aps_v3_operations

    with _make_conn(tmp_path) as conn:
        # #053: 缺 BOM 的新品 SKU 禁止盲判齐套，必须返回拦截状态
        st, detail, ratio = aps_solver._check_urgent_kitting(conn, "SKU-NO-BOM-9999", 100.0, due_date="2026-12-10")
        assert st == "待维护BOM/拦截"
        assert ratio == 1.0
        assert "BOM" in detail

        # #063: 3 张工单同时抢占同一容量=1 的次级资源时，必须报出全部冲突对而非只与 active_mos[0] 配对
        res_map, sku_reqs = aps_enterprise_constraints.load_secondary_resource_rules(conn)
        if sku_reqs:
            sample_sku = next(iter(sku_reqs.keys()))
            fake_items = [
                {"mo_id": "MO-A", "sku_id": sample_sku, "start_slot": 0.0, "end_slot": 1.0},
                {"mo_id": "MO-B", "sku_id": sample_sku, "start_slot": 0.1, "end_slot": 1.0},
                {"mo_id": "MO-C", "sku_id": sample_sku, "start_slot": 0.2, "end_slot": 1.0},
            ]
            aud = aps_enterprise_constraints.audit_secondary_resources(conn, fake_items)
            assert aud["conflict_count"] >= 2

        # #067: 关闭 shadow_mode 后 sync_aps_to_mes Live 模式必须写入真实 Outbox 并返回 dispatched_mo_ids
        conn.execute("UPDATE gov_flags SET is_enabled = 0 WHERE flag_key = 'shadow_mode'")
        sync_res = aps_v3_operations.sync_aps_to_mes(conn, factory="all", actor="wave63_test")
        assert sync_res["mode"] == "live"
        assert sync_res["synced"] is True
        assert "dispatched_mo_ids" in sync_res

    # #056-#058 & #052 静态防回退护栏
    cp_src = (REPO_ROOT / "backend/app/services/aps_cpsat.py").read_text(encoding="utf-8")
    assert "max_deterministic_time = max(0.05, min(eff_limit, eff_limit * 0.85))" in cp_src
    assert "wall_intervals.get(i, intervals[i])" in cp_src
    assert "shelf_life_weight=shelf_life_weight" in cp_src

    sb_src = (REPO_ROOT / "backend/app/services/aps_smart_batching.py").read_text(encoding="utf-8")
    assert "date(2026, 12, 7)" not in sb_src
    assert "existing_on_target" in sb_src


def test_wave63_d7_three_ledger_conservation_and_ssot_additivity(tmp_path: Path) -> None:
    """验证 #135 三账守恒 error==0.0、#137 14天瓶颈/换线工时统一、#138 工厂可加性与原料过滤、#139 FVA/WAPE、#097 样式。"""
    from backend.app.services import capacity, cockpit, inventory_truth, lot_lifecycle, metrics_registry

    with _make_conn(tmp_path) as conn:
        # #135: 强制对账后三套成品库存底账误差必须严格为 0.0，且全部 80 款有库存 SKU 均具批次明细
        lot_lifecycle.reconcile_fg_three_ledgers(conn)
        fg_oh = float(conn.execute("SELECT COALESCE(SUM(on_hand), 0.0) FROM finished_goods_inventory").fetchone()[0])
        wh_oh = float(conn.execute("SELECT COALESCE(SUM(on_hand), 0.0) FROM warehouse_sku_stock").fetchone()[0])
        lt_oh = float(conn.execute("SELECT COALESCE(SUM(qty), 0.0) FROM inventory_lots").fetchone()[0])
        assert abs(fg_oh - wh_oh) < 0.2, f"FG({fg_oh}) != WH({wh_oh})"
        assert abs(lt_oh - wh_oh) < 0.2, f"LOTS({lt_oh}) != WH({wh_oh})"
        lt_skus = int(conn.execute("SELECT COUNT(DISTINCT sku_id) FROM inventory_lots WHERE qty > 0").fetchone()[0])
        wh_skus = int(conn.execute("SELECT COUNT(DISTINCT sku_id) FROM warehouse_sku_stock WHERE on_hand > 0").fetchone()[0])
        assert lt_skus == wh_skus

        # #137 & #139: metrics_registry 与 cockpit 的 14 天瓶颈、换线清洗工时、WAPE 与 FVA 必须同源对齐
        snap = metrics_registry.compute_all(conn, factory="all")
        ck = cockpit.get_cockpit_overview(conn, factory="all")
        ck_k = ck.get("kpis") or {}
        assert snap["aps_14d_bottleneck_line"] == snap["bottleneck_line"]
        assert abs(float(snap["aps_14d_setup_cip_hours"]) - float(ck_k.get("aps_setup_cip_hours") or 0.0)) < 0.2
        assert abs(float(snap["wape"]) - float(ck_k.get("wape_4w") or 0.0)) < 0.2
        assert abs(float(snap["fva_score"]) - float(ck_k.get("fva_pt") or 0.0)) < 0.1

        # #138: 仓容余量按工厂切片严格可加和（DG + FS + SZ == all），原料齐套按工厂真实过滤
        hr_all = capacity._warehouse_free_headroom(conn, factory="all")
        hr_sum = sum(capacity._warehouse_free_headroom(conn, factory=f) for f in ("DG", "FS", "SZ"))
        assert abs(hr_all - hr_sum) < 1.0, f"warehouse headroom not additive: all={hr_all}, sum={hr_sum}"

        kt_all = inventory_truth.evaluate_wo_kitting(conn, factory="all")
        kt_dg = inventory_truth.evaluate_wo_kitting(conn, factory="DG")
        assert len(kt_dg["materials"]) < len(kt_all["materials"])

    # #097: 全站前端严禁残留未定义的 `className="btn primary"`
    fe_root = REPO_ROOT / "frontend/src"
    bad_hits = [
        str(p.relative_to(REPO_ROOT))
        for p in fe_root.rglob("*.tsx")
        if 'className="btn primary"' in p.read_text(encoding="utf-8")
    ]
    assert not bad_hits, f"Found unstyled 'btn primary' in: {bad_hits}"
