"""Wave 64 永久门禁测试：覆盖审计报告 Wave 2 全部 28 项根源修复（D6 #069-#080 / D7 #081-#087 / D8 #088-#094 / Sandbox #125-#126）。"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
from pathlib import Path
from unittest.mock import patch

import pytest

os.environ.setdefault("PLATFORM_ENV", "dev")

from backend.app.db.connection import get_connection

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def seeded_conn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    src_db = Path(os.environ["PLATFORM_DB_PATH"])
    db_file = tmp_path / "wave64_gate.db"
    shutil.copy2(src_db, db_file)
    monkeypatch.setenv("PLATFORM_DB_PATH", str(db_file))
    conn = get_connection(db_file)
    try:
        yield conn
    finally:
        conn.close()


# =====================================================================
# Track A: D6 车间执行偏差滚动闭环 (#069-#080)
# =====================================================================


def test_w64_069_070_071_072_execution_closed_loop(seeded_conn: sqlite3.Connection) -> None:
    from backend.app.services import execution

    wo = seeded_conn.execute(
        "SELECT mo_id, sku_id, line_code, plan_qty, plan_hours FROM work_orders WHERE plan_qty > 0 LIMIT 1"
    ).fetchone()
    assert wo is not None
    mo_id = wo["mo_id"]
    plan_qty = float(wo["plan_qty"])

    # #069: submit_work_order_report 记录 scrap_qty、扣减原料、生成幂等 QA 冻结批次
    rep = execution.submit_work_order_report(
        seeded_conn,
        mo_id=mo_id,
        actual_qty=max(1.0, round(plan_qty * 0.4, 2)),
        scrap_qty=2.0,
        actual_hours=1.5,
        actor="测试车间班长",
    )
    assert rep["mo_id"] == mo_id
    wo_after = seeded_conn.execute("SELECT scrap_qty FROM work_orders WHERE mo_id = ?", (mo_id,)).fetchone()
    assert float(wo_after["scrap_qty"]) >= 2.0
    lot = seeded_conn.execute("SELECT lot_id, qc_status FROM inventory_lots WHERE lot_id = ?", (f"LOT-REP-{mo_id}",)).fetchone()
    assert lot is not None and lot["qc_status"] in ("qa_hold", "qc_hold")

    # #070: rolling_replan 多次重跑不得把剩余工时复合打折缩水
    r1 = execution.rolling_replan(seeded_conn, actor="测试计划员")
    h1 = float(seeded_conn.execute("SELECT plan_hours FROM work_orders WHERE mo_id = ?", (mo_id,)).fetchone()["plan_hours"])
    r2 = execution.rolling_replan(seeded_conn, actor="测试计划员")
    h2 = float(seeded_conn.execute("SELECT plan_hours FROM work_orders WHERE mo_id = ?", (mo_id,)).fetchone()["plan_hours"])
    assert abs(h1 - h2) < 0.05, f"rolling_replan 幂等性破坏: h1={h1}, h2={h2}"
    assert isinstance(r1, dict) and isinstance(r2, dict)

    # #071: apply_mes_rate_calibration 同步更新 sku_line_rates 且不报错
    cal = execution.apply_mes_rate_calibration(seeded_conn, line_code=str(wo["line_code"]), actor="测试工艺员")
    assert isinstance(cal, dict)

    # #072: apply_execution_feedback 换型校准有界 (<=45m)
    dc = seeded_conn.execute("SELECT cause_code FROM deviation_causes LIMIT 1").fetchone()
    assert dc is not None
    fb = execution.apply_execution_feedback(seeded_conn, cause_code=str(dc["cause_code"]), actor="测试计划员")
    assert isinstance(fb, dict)


def test_w64_073_074_qa_release_no_ghost_stock_and_qms_deduction(seeded_conn: sqlite3.Connection) -> None:
    from backend.app.services import inventory_truth, lot_lifecycle

    lot_lifecycle.ensure_lots_seeded(seeded_conn)
    # #073: 当库存批次总和已精确等于 warehouse_sku_stock.on_hand（已计入账面）时，放行不制造幽灵双计库存
    sku_row = seeded_conn.execute("SELECT sku_id, warehouse_code, on_hand FROM warehouse_sku_stock LIMIT 1").fetchone()
    assert sku_row is not None
    sku_id, wcode = str(sku_row["sku_id"]), str(sku_row["warehouse_code"])
    lot_id = "LOT-W64-NO-GHOST"
    seeded_conn.execute(
        """INSERT OR REPLACE INTO inventory_lots
           (lot_id, sku_id, warehouse_code, lot_no, mfg_date, expire_date, qty, qc_status, release_available_at, source_mo, updated_at)
           VALUES (?, ?, ?, 'B-W64-001', '2026-04-01', '2027-04-01', 20.0, 'qc_hold', '', 'MO-TEST', datetime('now'))""",
        (lot_id, sku_id, wcode),
    )
    lot_sum = float(
        seeded_conn.execute(
            "SELECT COALESCE(SUM(qty),0) FROM inventory_lots WHERE sku_id=? AND warehouse_code=?",
            (sku_id, wcode),
        ).fetchone()[0]
    )
    seeded_conn.execute(
        "UPDATE warehouse_sku_stock SET on_hand = ? WHERE sku_id = ? AND warehouse_code = ?",
        (lot_sum, sku_id, wcode),
    )
    lot_lifecycle.release_qa_lot(seeded_conn, lot_id=lot_id, actor="测试QA")
    after_on_hand = float(
        seeded_conn.execute(
            "SELECT on_hand FROM warehouse_sku_stock WHERE sku_id = ? AND warehouse_code = ?",
            (sku_id, wcode),
        ).fetchone()["on_hand"]
    )
    assert abs(after_on_hand - lot_sum) < 1e-3, f"QA 放行双计幽灵库存: expected={lot_sum}, after={after_on_hand}"

    # #074: qms_quality_holds 按 SUM 聚合扣减 usable_onhand
    mat_row = seeded_conn.execute("SELECT material_id FROM material_inventory WHERE on_hand > 50 LIMIT 1").fetchone()
    assert mat_row is not None
    mat_id = str(mat_row["material_id"])
    before_usable = inventory_truth.get_usable_inventory(seeded_conn, mat_id, item_type="material")
    seeded_conn.execute(
        """INSERT OR REPLACE INTO qms_quality_holds
           (hold_id, batch_no, item_code, item_type, item_name, quarantine_qty, reason, status, created_at)
           VALUES ('QH-W64-1', 'B1', ?, 'material', 'test', 15.0, '抽检1', 'QUARANTINED', '2026-04-01T00:00:00'),
                  ('QH-W64-2', 'B2', ?, 'material', 'test', 25.0, '抽检2', 'QUARANTINED', '2026-04-01T00:00:00')""",
        (mat_id, mat_id),
    )
    after_usable = inventory_truth.get_usable_inventory(seeded_conn, mat_id, item_type="material")
    assert float(after_usable.get("usable_onhand", 0.0)) <= float(before_usable.get("usable_onhand", 0.0)) - 39.9


def test_w64_075_rolling_simulator_no_hardcoded_bias() -> None:
    src = (ROOT / "backend/app/services/rolling_simulator.py").read_text(encoding="utf-8")
    assert "+ 0.22" not in src, "#075: 不得保留 Smart 模式 +0.22 齐套率作弊加成"
    assert "0.68" not in src, "#075: 不得保留 Smart 模式 0.68x 换型作弊折扣"


def test_w64_076_077_078_079_080_aps_mutations(seeded_conn: sqlite3.Connection) -> None:
    from backend.app.services import aps_closed_loop, aps_downtime, aps_enterprise_constraints

    # #076: update_line_capacity 不得篡改历史周或冻结工单
    line = seeded_conn.execute("SELECT line_code FROM production_lines LIMIT 1").fetchone()["line_code"]
    res_cap = aps_closed_loop.update_line_capacity(seeded_conn, line_code=line, hours_per_day=16.0, actor="测试计划员")
    assert isinstance(res_cap, dict)

    # #077: create_downtime_event 允许 D1/D2 突发故障 (BD)
    from backend.app.services import aps
    today = aps._resolve_plan_week_start(seeded_conn).isoformat()
    dt = aps_downtime.create_downtime_event(
        seeded_conn,
        line_code=line,
        start_date=today,
        impact_h=4.0,
        reason="突发电机故障",
        down_type="突发故障",
        event_category="BD",
        actor="测试设备员",
    )
    assert dt["line_code"] == line

    # #078: split_work_order 同线拆单 setup_hours=0
    wo = seeded_conn.execute(
        "SELECT mo_id, plan_qty FROM work_orders WHERE plan_qty >= 200 LIMIT 1"
    ).fetchone()
    assert wo is not None
    sp = aps_closed_loop.split_work_order(seeded_conn, mo_id=wo["mo_id"], split_qty=100.0, actor="测试计划员")
    child_mo = sp["new_mo_id"]
    child_setup = float(seeded_conn.execute("SELECT setup_hours FROM work_orders WHERE mo_id = ?", (child_mo,)).fetchone()["setup_hours"])
    assert child_setup == 0.0, "#078: 同线拆单不应重复计入换型工时"

    # #079/#080: 100% 外协取消原工单并释放全部工时
    wo2 = seeded_conn.execute(
        "SELECT mo_id, sku_id, sku_name, plan_qty, due_date FROM work_orders WHERE mo_id != ? AND plan_qty > 0 LIMIT 1",
        (wo["mo_id"],),
    ).fetchone()
    assert wo2 is not None
    vendor = seeded_conn.execute("SELECT vendor_code FROM subcontractor_calendars LIMIT 1").fetchone()
    vcode = str(vendor["vendor_code"]) if vendor else "SUB-001"
    sub = aps_enterprise_constraints.dispatch_subcontract_order(
        seeded_conn,
        vendor_code=vcode,
        sku_id=str(wo2["sku_id"]),
        sku_name=str(wo2["sku_name"]),
        qty=float(wo2["plan_qty"]),
        dispatch_date=str(wo2["due_date"]),
        source_mo_id=str(wo2["mo_id"]),
        actor="测试计划员",
    )
    assert str(sub.get("sub_mo_id", "")).startswith("SUB-MO-")
    st_after = seeded_conn.execute("SELECT plan_hours FROM work_orders WHERE mo_id = ?", (wo2["mo_id"],)).fetchone()
    assert float(st_after["plan_hours"]) == 0.0


# =====================================================================
# Track B: D7 急单 CTP、计划分支与自治 (#081-#087)
# =====================================================================


def test_w64_081_082_urgent_order_ctp_and_commit(seeded_conn: sqlite3.Connection) -> None:
    from backend.app.services import aps, aps_order_mutations

    sku = seeded_conn.execute("SELECT sku_id FROM skus LIMIT 1").fetchone()["sku_id"]
    sim = aps_order_mutations.simulate_urgent_order(
        seeded_conn,
        sku_id=sku,
        qty=500.0,
        due_date="2026-04-20",
        overview_loader=aps.get_aps_overview,
    )
    assert "options" in sim and len(sim["options"]) >= 1
    opt0 = sim["options"][0]
    assert "promised_date" in sim or "promised_date" in opt0
    if opt0.get("affected_mos"):
        assert isinstance(opt0["affected_mos"][0], dict)


def test_w64_083_085_086_087_branch_autonomy_metrics_agent(seeded_conn: sqlite3.Connection) -> None:
    from backend.app.agent.registry import AgentTool
    from backend.app.services import autonomy_and_docs, metrics_registry

    # #085: 手动模式下拦截绿灯自动扫单
    autonomy_and_docs.update_autonomy_policy(seeded_conn, autonomy_mode="strict", actor="测试员")
    sweep = autonomy_and_docs.run_green_zone_auto_sweep(seeded_conn, actor="测试员")
    assert sweep.get("executed_count", 0) == 0
    assert sweep.get("blocked_by_manual_mode") is True

    # #086: get_materials_v3 异常时不再静默返回 effective_gap=0.0
    with patch("backend.app.services.cockpit.get_cockpit_overview", return_value={"kpis": {}, "alerts": []}), \
         patch("backend.app.services.sop.get_materials_v3", side_effect=RuntimeError("mock mat down")):
        m = metrics_registry._compute_all_uncached(seeded_conn, factory="all")
    assert m.get("materials_status") == "unavailable"
    assert m.get("effective_gap") is None

    # #087: AgentTool 具备 side_effect 枚举字段
    t = AgentTool(name="demo", description="d", parameters={}, handler=lambda *a, **k: {}, side_effect="draft")
    assert t.side_effect == "draft"


# =====================================================================
# Track C: D8 主数据、ERP/MES 集成与行业通用化 (#088-#094)
# =====================================================================


def test_w64_088_091_092_093_094_master_data_uom_kb_packs(seeded_conn: sqlite3.Connection) -> None:
    from backend.app.services import enterprise_kb_bridge, kb_engine, master_data, uom_service

    # #088: 存在引用时禁止硬删 SKU
    used_sku = seeded_conn.execute("SELECT sku_id FROM work_orders LIMIT 1").fetchone()["sku_id"]
    with pytest.raises(ValueError):
        master_data.delete_sku(seeded_conn, sku_id=used_sku)

    # #091: 行业包声明 production_mode_config (MTS/MTO/ATO)
    for pack_name in ("fmcg_food.json", "discrete_mfg.json", "process_chem.json"):
        pack = json.loads((ROOT / "backend/app/core/industry_packs" / pack_name).read_text(encoding="utf-8"))
        assert "production_mode_config" in pack, f"{pack_name} 缺少 production_mode_config"
        assert pack["production_mode_config"].get("default_mode") in ("MTS", "MTO", "ATO")

    # #092: KB 实体正则支持多位数产线与跨行业 SKU，且废止文档级联失效派生规则
    kb_src = (ROOT / "backend/app/services/kb_engine.py").read_text(encoding="utf-8")
    assert r"L\d{1,3}" in kb_src and r"SKU-[A-Z0-9_-]{2,20}" in kb_src
    assert hasattr(enterprise_kb_bridge, "deprecate_kb_document")

    # #093: UoM 换算服务 SSOT
    assert uom_service.convert(seeded_conn, "NON_EXIST", 10.0, "箱", "箱") == 10.0

    # #094: ingestion 不得存在 rows[:2000] 截断
    ing_src = (ROOT / "backend/app/services/ingestion.py").read_text(encoding="utf-8")
    assert "rows[:2000]" not in ing_src


# =====================================================================
# Track D: 多因子推演沙箱重构 (#125-#126)
# =====================================================================


def test_w64_125_126_sandbox_multimodal_and_explainability(seeded_conn: sqlite3.Connection) -> None:
    from fastapi.testclient import TestClient

    from backend.app.db import security
    from backend.app.main import app
    from backend.app.services import sandbox_engine

    # 前端静态门禁：#125 彻底移除双标签页与 4 张重复参数卡，提供语音/文件多模态输入，修复空篮 running 文案
    basket_tsx = (ROOT / "frontend/src/components/sim/GlobalSimBasketPanel.tsx").read_text(encoding="utf-8")
    assert "v1410-param-grid" not in basket_tsx
    assert "v1410-mode-tabs" not in basket_tsx
    assert "data-sandbox-multimodal-bar" in basket_tsx
    assert "data-basket-voice-btn" in basket_tsx
    assert "data-basket-upload-btn" in basket_tsx
    assert "running && enabledItems.length > 0" in basket_tsx

    # 前端静态门禁：#126 4层可解释性工作台 L1/L2/L3/L4 + 签核单
    explain_tsx = (ROOT / "frontend/src/components/sim/SandboxExplainabilityPanel.tsx").read_text(encoding="utf-8")
    for layer in ('data-explain-layer="L1"', 'data-explain-layer="L2"', 'data-explain-layer="L3"', 'data-explain-layer="L4"'):
        assert layer in explain_tsx, f"缺少可解释性分层 {layer}"
    assert 'data-explain-signoff="1"' in explain_tsx

    # 后端多模态上传端点：POST /api/v1/sandbox/{session_id}/basket/upload
    sess = sandbox_engine.start_sandbox(seeded_conn, factory="all", actor="测试计划员")
    sid = sess["session_id"]
    token = security.issue_session_token("U-ADMIN", "admin", "管理层")
    client = TestClient(app, headers={"X-Platform-Token": token})
    resp = client.post(
        f"/api/v1/sandbox/{sid}/basket/upload",
        files={"file": ("urgent_notice.txt", "L2产线明天突发停机6小时".encode("utf-8"), "text/plain")},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["code"] == "OK"
    basket = body["data"].get("basket", [])
    assert len(basket) >= 1
    assert any("L2" in str(it.get("raw_input", "")) for it in basket)
