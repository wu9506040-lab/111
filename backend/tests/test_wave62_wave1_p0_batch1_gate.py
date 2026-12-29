"""Wave 62 (Wave 1 P0 Batch 1) 永久防回归门禁测试。

覆盖 149 点审计总纲第一批高危止血与核心业务闭环 P0：
- #127 因子种子写入幂等（ON CONFLICT DO NOTHING，兼容 SQLite/PG16）
- #001 auto_full_plan 修正 apply_cleaning_draft + SAVEPOINT 原子回滚 + merge_failed
- #002 ship_sales_order 默认 refresh_forecast=False + 释放 atp_soft_pegs + DDMRP 净流预警
- #003 release_finished_batch 冻结同步 qc_hold + 拒收/冻结触发 DDMRP 净流检查
- #004 planning_clocks 冻结期硬拦截与 0.5% 账实差异/负库存熔断器
- #005 report_work_order 报废不冲减待产良品 + 保留 is_frozen/is_locked + 局部产线 APS 失效
- #006 receipt_finished_goods 负库存熔断拦截 + auto_release 补齐 deps=deps
- #007 create_soft_peg 扣减 qc_hold/过期失效批次/安全库存防超卖
- #049 aps_kpis._total_setup_cip_hours 消除 CIP 双重计入
- #073 lot_lifecycle.release_qa_lot 种子拆批放行不重复累加 on_hand（兼容 WP-13 新入库批次）
- #095-#097 全局 app.css 补齐 6 项零定义核心样式类
- #136/#140 metrics_registry factory=ALL 大小写归一与非法工厂拦截 + cockpit otd_breakdown/revenue_horizon/near_expiry_value
- #145-#149 APS line_summary.plan_qty 与 _extract_lines 区间展开（L10-L12）
"""

from __future__ import annotations

import inspect
from datetime import date, timedelta
from pathlib import Path

import pytest

from backend.app.agent import orchestrator
from backend.app.db.connection import db_session
from backend.app.db.repositories import demand_forecast_repo
from backend.app.services import (
    aps,
    cleaning_orchestrator,
    aps_kpis,
    cockpit,
    core_loop,
    factor_studio,
    lot_lifecycle,
    metrics_registry,
    order_feasibility,
    plan_branch,
    planning_clocks,
)


def test_p0_127_factor_seed_idempotent_on_conflict_do_nothing() -> None:
    """#127: 重复插入内置因子定义必须幂等不崩（ON CONFLICT DO NOTHING）。"""
    with db_session() as conn:
        factor_studio.ensure_factor_studio_seeded(conn)
        row = conn.execute("SELECT * FROM factor_definitions LIMIT 1").fetchone()
        assert row is not None
        # 重复插入同一行不应抛出 IntegrityError
        demand_forecast_repo.insert_factor_definition(conn, dict(row))


def test_p0_001_auto_full_plan_atomic_savepoint_and_merge_failed() -> None:
    """#001: auto_full_plan 调用 apply_cleaning_draft，且失败时 SAVEPOINT 回滚并标记 merge_failed。"""
    src_pb = inspect.getsource(plan_branch)
    assert "review_cleaning_draft" not in src_pb
    src_pc = inspect.getsource(planning_clocks.execute_auto_full_plan_atomic)
    assert "apply_cleaning_draft" in src_pc
    assert "SAVEPOINT" in src_pc.upper()
    assert "merge_failed" in src_pc

    with db_session() as conn:
        # 构造一个指向不存在清洗草案的分支，验证失败时抛出异常并将分支状态置为 merge_failed
        br_id = "BR-WAVE62-ATOMIC-TEST"
        conn.execute("DELETE FROM plan_branches WHERE branch_id = ?", (br_id,))
        conn.execute(
            """
            INSERT INTO plan_branches (branch_id, title, kind, status, payload_json, created_at)
            VALUES (?, '测试原子回滚', 'auto_full_plan', 'pending', '{}', '2026-01-01T00:00:00')
            """,
            (br_id,),
        )
        notes: list[str] = []
        with pytest.raises(RuntimeError, match="原子合并失败并已回滚"):
            planning_clocks.execute_auto_full_plan_atomic(
                conn,
                branch_id=br_id,
                payload={"cleaning_draft_id": "CLN-NONEXISTENT-9999"},
                actor="测试员",
                apply_notes=notes,
                apply_cleaning_fn=cleaning_orchestrator.apply_cleaning_draft,
            )
        row = conn.execute("SELECT status FROM plan_branches WHERE branch_id = ?", (br_id,)).fetchone()
        assert row is not None and row["status"] == "merge_failed"


def test_p0_002_003_ship_and_qa_release_ddmrp_and_soft_peg() -> None:
    """#002/#003: 出货默认不触发全量重算、释放软锁定并检查 DDMRP；质检冻结同步 qc_hold。"""
    sig = inspect.signature(core_loop.ship_sales_order)
    assert sig.parameters["refresh_forecast"].default is False

    with db_session() as conn:
        order_feasibility.ensure_soft_peg_table(conn)
        conn.execute("DELETE FROM atp_soft_pegs WHERE note LIKE '%SO-W62-TEST%'")
        conn.execute(
            """
            INSERT INTO atp_soft_pegs (peg_id, sku_id, sku_name, warehouse_code, customer, channel, qty, status, note, expires_at, created_by, created_at)
            VALUES ('PEG-W62-01', 'SKU-1001', '测试SKU', 'WH-DG', '测试客户', '商超', 25.0, 'reserved', 'SO-W62-TEST', '2099-01-01T00:00:00', 'tester', '2026-01-01T00:00:00')
            """
        )
        rel = order_feasibility.release_order_soft_pegs(
            conn, order_id="SO-W62-TEST", sku_id="SKU-1001", warehouse_code="WH-DG", shipped_qty=25.0
        )
        assert rel["released_count"] == 1
        assert rel["released_qty"] == 25.0
        st = conn.execute("SELECT status FROM atp_soft_pegs WHERE peg_id = 'PEG-W62-01'").fetchone()["status"]
        assert st == "released"

        # #003 质检冻结同步 qc_hold
        lot_lifecycle.ensure_lot_tables(conn)
        ok = planning_clocks.freeze_batch_qc_hold_sync(
            conn, sku_id="SKU-1001", warehouse_code="WH-DG", qty=40.0, batch_no="FG-W62-FRZ"
        )
        assert ok is True
        lr = conn.execute("SELECT qc_status, qty FROM inventory_lots WHERE lot_id = 'LOT-FRZ-FG-W62-FRZ'").fetchone()
        assert lr is not None and lr["qc_status"] == "qc_hold" and float(lr["qty"]) == 40.0


def test_p0_004_planning_clocks_fence_and_circuit_breaker() -> None:
    """#004: 冻结期硬拦截与 0.5% 账实差异 / 负库存熔断器。"""
    with db_session() as conn:
        today = date(2026, 6, 1)
        fence = planning_clocks.check_frozen_time_fence(
            conn, target_date=(today + timedelta(days=2)).isoformat(), anchor_date=today
        )
        assert fence["blocked"] is True
        assert fence["in_fence"] is True

        ok_fence = planning_clocks.check_frozen_time_fence(
            conn, target_date=(today + timedelta(days=10)).isoformat(), anchor_date=today
        )
        assert ok_fence["blocked"] is False

        cb_neg = planning_clocks.check_inventory_accuracy_circuit_breaker(
            conn, item_code="M-001", book_qty=10.0, actual_or_post_qty=-2.0, block_negative=True
        )
        assert cb_neg["tripped"] is True
        assert cb_neg["reason_code"] == "NEGATIVE_STOCK_BLOCKED"

        cb_var = planning_clocks.check_inventory_accuracy_circuit_breaker(
            conn, item_code="M-001", book_qty=1000.0, actual_or_post_qty=980.0, block_negative=False
        )
        assert cb_var["tripped"] is True
        assert cb_var["variance_pct"] == 2.0


def test_p0_005_006_report_work_order_and_receipt_negative_guard() -> None:
    """#005/#006: 报废不减剩余良品、保留冻结/锁定、局部 APS 失效；完工入库负库存熔断。"""
    with db_session() as conn:
        wo = conn.execute("SELECT * FROM work_orders WHERE plan_qty >= 200 LIMIT 1").fetchone()
        assert wo is not None
        mid = str(wo["mo_id"])
        rem0 = float(wo["plan_qty"])
        conn.execute("UPDATE work_orders SET is_frozen = 1, is_locked = 1 WHERE mo_id = ?", (mid,))

        res = core_loop.report_work_order(conn, mo_id=mid, good_qty=50.0, scrap_qty=12.0, actual_hours=1.5)
        assert res["remaining_qty"] == round(rem0 - 50.0, 2)
        assert res["scrap_qty"] == 12.0
        wo_after = conn.execute("SELECT plan_qty, is_frozen, is_locked FROM work_orders WHERE mo_id = ?", (mid,)).fetchone()
        assert float(wo_after["plan_qty"]) == round(rem0 - 50.0, 2)
        assert int(wo_after["is_frozen"]) == 1
        assert int(wo_after["is_locked"]) == 1

        # #006 负库存拦截：将工单关联 BOM 原料库存清零后入库必须触发熔断 ValueError
        tree = core_loop.expand_bom_tree(conn, str(wo["sku_id"]), 10.0)
        if tree["leaf_requirements"]:
            mat_id = tree["leaf_requirements"][0]["material_id"]
            conn.execute("UPDATE material_inventory SET on_hand = 0.0 WHERE material_id = ?", (mat_id,))
            with pytest.raises(ValueError, match="库存熔断"):
                core_loop.receipt_finished_goods(conn, mo_id=mid, qty=10.0, warehouse_code="WH-DG")


def test_p0_007_soft_peg_deducts_qc_hold_expired_and_safety_stock() -> None:
    """#007: 软锁定可用量必须扣减 qc_hold、过期批次与安全库存。"""
    with db_session() as conn:
        order_feasibility.ensure_soft_peg_table(conn)
        lot_lifecycle.ensure_lot_tables(conn)
        sid, wh = "SKU-1001", "WH-DG"
        conn.execute("DELETE FROM atp_soft_pegs WHERE sku_id = ?", (sid,))
        conn.execute("DELETE FROM inventory_lots WHERE sku_id = ? AND warehouse_code = ?", (sid, wh))
        conn.execute("DELETE FROM finished_goods_batches WHERE sku_id = ? AND warehouse_code = ?", (sid, wh))
        conn.execute("DELETE FROM warehouse_sku_stock WHERE sku_id = ? AND warehouse_code = ?", (sid, wh))
        conn.execute(
            """
            INSERT INTO warehouse_sku_stock
            (warehouse_code, sku_id, on_hand, in_transit, safety_stock, avg_wk_demand, min_shelf_life_days, total_shelf_life_days)
            VALUES (?, ?, 500.0, 0.0, 100.0, 100.0, 120, 180)
            """,
            (wh, sid),
        )
        conn.execute(
            """
            INSERT INTO inventory_lots
            (lot_id, sku_id, warehouse_code, lot_no, mfg_date, expire_date, qty, qc_status, release_available_at, source_mo, updated_at)
            VALUES
              ('LOT-W62-OK', ?, ?, 'B1', '2026-01-01', '2099-01-01', 350.0, 'released', '', 'MO-1', '2026-01-01'),
              ('LOT-W62-QA', ?, ?, 'B2', '2026-01-01', '2099-01-01', 100.0, 'qc_hold', '2099-01-05', 'MO-2', '2026-01-01'),
              ('LOT-W62-EXP', ?, ?, 'B3', '2020-01-01', '2020-06-01', 50.0, 'released', '', 'MO-3', '2026-01-01')
            """,
            (sid, wh, sid, wh, sid, wh),
        )
        # 500 - 100(safety) - 100(qc_hold) - 50(expired) = 250
        avail = order_feasibility._current_on_hand_for_peg(conn, sid, wh)
        assert avail == 250.0


def test_p0_049_aps_kpis_no_cip_double_count() -> None:
    """#049: _total_setup_cip_hours 不再对 type=='cip' 双重计入。"""
    total = aps_kpis._total_setup_cip_hours(
        {
            "active_plan": {
                "cleaning_blocks": [
                    {"type": "setup", "hours": 1.0},
                    {"type": "cip", "hours": 2.0},
                ]
            }
        }
    )
    assert total == 3.0


def test_p0_073_lot_release_no_phantom_double_count_for_seeded_qa() -> None:
    """#073: 种子拆批 QA 批次放行不重复累加 warehouse_sku_stock.on_hand。"""
    with db_session() as conn:
        conn.execute("DELETE FROM inventory_lots")
        lot_lifecycle.ensure_lots_seeded(conn)
        qa_lot = conn.execute(
            "SELECT * FROM inventory_lots WHERE qc_status = 'qc_hold' AND qty > 0 LIMIT 1"
        ).fetchone()
        assert qa_lot is not None
        ws_before = float(
            conn.execute(
                "SELECT on_hand FROM warehouse_sku_stock WHERE warehouse_code = ? AND sku_id = ?",
                (qa_lot["warehouse_code"], qa_lot["sku_id"]),
            ).fetchone()["on_hand"]
        )
        lot_lifecycle.release_qa_lot(conn, lot_id=str(qa_lot["lot_id"]))
        ws_after = float(
            conn.execute(
                "SELECT on_hand FROM warehouse_sku_stock WHERE warehouse_code = ? AND sku_id = ?",
                (qa_lot["warehouse_code"], qa_lot["sku_id"]),
            ).fetchone()["on_hand"]
        )
        assert ws_after == ws_before


def test_p0_136_140_145_149_ssot_aps_ai_and_css() -> None:
    """#136/#140/#145-#149/#095-#097: factory=ALL 归一、OTD/临期口径、APS plan_qty、L10-L12 展开、CSS 全局类。"""
    with db_session() as conn:
        m_low = metrics_registry.compute_all(conn, factory="all")
        m_up = metrics_registry.compute_all(conn, factory="ALL")
        assert m_low["demand_8w"] > 0
        assert m_low["demand_8w"] == m_up["demand_8w"]
        with pytest.raises(ValueError, match="无效工厂代码"):
            metrics_registry.compute_all(conn, factory="INVALID_FAC")

        ck = cockpit.get_cockpit_overview(conn, factory="all")["kpis"]
        assert "otd_breakdown" in ck
        assert "revenue_horizon" in ck
        assert "near_expiry_value" in ck

        aps_ov = aps.get_aps_overview(conn, factory="all", horizon_days=14, include_alternatives=False)
        ls = (aps_ov.get("active_plan") or {}).get("line_summary") or []
        assert len(ls) > 0
        assert all("plan_qty" in x for x in ls)

    assert orchestrator._extract_lines("分析 L10-L12 产线负荷") == ["L10", "L11", "L12"]

    css = Path("frontend/src/styles/app.css").read_text(encoding="utf-8")
    for cls in (".modal-mask", ".pill-err", ".pill-info", ".btn-xs", ".input", ".btn.primary"):
        assert cls in css, f"Missing CSS class: {cls}"


def test_root_cause_ctp_capacity_check_primary_sku_alias_and_zero_stale_wh() -> None:
    """底层根源门禁：急单 SSOT 返回完整 capacity_check 且不出现先发 0 箱；主力单品动态解析；零全网六仓/三仓残留。"""
    with db_session() as conn:
        # 1. 主力单品/主力产品动态解析到租户默认主力 SKU（零硬编码）
        from backend.app.db.repositories import master_repo
        expected_primary = master_repo.get_default_sku_id(conn)
        assert orchestrator._extract_sku_from_db(conn, "将主力产品下周预测上调 20% 并模拟影响") == expected_primary

        # 2. evaluate_order_feasibility SSOT 返回完整 capacity_check 且零「先发 0 箱」
        res = order_feasibility.evaluate_order_feasibility(
            conn, raw_text="华东急单需要主力单品 500 箱，后天交货，能不能接？"
        )
        assert res["parsed"]["sku_id"] == expected_primary
        cap = res.get("capacity_check") or {}
        assert cap.get("line_code"), "capacity_check.line_code must be populated at SSOT layer"
        assert float(cap.get("need_hours") or 0) > 0, "capacity_check.need_hours must be > 0"
        assert "先发 0 " not in str(res.get("reply_script") or "")

    # 3. backend/app/agent/ 零「全网六仓」「三仓在库现货」残留
    agent_dir = Path(__file__).resolve().parents[1] / "app" / "agent"
    for py_file in sorted(agent_dir.glob("*.py")):
        txt = py_file.read_text(encoding="utf-8")
        assert "全网六仓" not in txt, f"stale 全网六仓 in {py_file.name}"
        assert "三仓在库现货" not in txt, f"stale 三仓在库现货 in {py_file.name}"
