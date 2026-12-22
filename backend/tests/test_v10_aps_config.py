"""Track C v10 P0/P1 & Arbitrary Date Range Test Suite (A-01, A-02, G-01, G-02)."""
from __future__ import annotations

import sqlite3

from backend.app.services import aps, core_loop, tracing


def test_a01_rate_hours_unity_and_executable_plan_consistency(isolated_app) -> None:
    """A-01: 工单工时、节拍与 executable-plan 拆行产量严格统一，消除 MO-2612-001 自相矛盾。"""
    client, db_path = isolated_app

    # 写入 SKU-1004@L1 = 110.66（对齐真实主数据），验证 MO-2612-001 1160/110.66 = 10.48h 而非 12.0h
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        INSERT OR REPLACE INTO sku_line_rates (sku_id, line_code, net_rate, eff_factor, is_primary, updated_at)
        VALUES ('SKU-1004', 'L1', 110.66, 1.12, 1, '2026-12-07T08:00:00')
        """
    )
    conn.commit()
    conn.close()

    r_ov = client.get("/api/v1/aps/overview?horizon_days=14")
    assert r_ov.status_code == 200
    ov = r_ov.json()["data"]
    items = ov["active_plan"]["items"]

    mo1 = next(x for x in items if x["mo_id"] == "MO-2612-001")
    net_rate = float(mo1["net_rate"])
    plan_qty = float(mo1["plan_qty"])
    plan_hours = float(mo1["plan_hours"])
    assert abs(net_rate - 110.66) < 0.05
    expected_h = round(plan_qty / net_rate, 2)
    assert abs(plan_hours - expected_h) <= 0.02, f"plan_hours={plan_hours} != {plan_qty}/{net_rate}={expected_h}"
    assert abs(plan_hours - 12.0) > 0.5  # 消除历史硬编码 12.0h

    # 验证 executable-plan 拆行产量/工时 ≈ std_rate
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    ep = core_loop.build_executable_plan(conn, factory="all", horizon_days=14)
    conn.close()

    all_mo1_rows = [row for row in ep["rows"] if row["mo_id"] == "MO-2612-001"]
    mo1_rows = [row for row in all_mo1_rows if float(row.get("plan_hours") or row.get("hours") or 0) > 0.5]
    assert len(mo1_rows) >= 1
    for row in mo1_rows:
        implied_rate = float(row["plan_qty"]) / float(row.get("plan_hours") or row.get("hours"))
        assert abs(implied_rate - net_rate) <= 3.0, f"拆行节拍漂移: implied={implied_rate}, net_rate={net_rate}, row={row}"
    assert abs(sum(float(r["plan_qty"]) for r in all_mo1_rows) - plan_qty) <= 2.0


def test_a01_routing_priority_pegging_dedup_alternates_and_exact_cip_cost(isolated_app) -> None:
    """A-01: 真实 routing_operations 优先、Pegging 不重复挂单、动态替代料候选、换线/CIP 成本无截断误差。"""
    client, db_path = isolated_app

    # 为 SKU-1004 显式配置 2 道真实工序，验证 route_operations 优先读取 routing_operations
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("DELETE FROM routing_operations WHERE sku_id = 'SKU-1004'")
    conn.execute(
        """
        INSERT INTO routing_operations (sku_id, op_seq, op_name, line_code, std_rate, wait_after_hours, max_wait_hours, station_count, crew_count, mold_count, aux_resource)
        VALUES ('SKU-1004', 1, '熬糖成型', 'L1', 110.66, 0.5, 4.0, 1, 4, 1, '熬糖锅'),
               ('SKU-1004', 2, '自动装袋', 'L1', 110.66, 0.0, 0.0, 1, 3, 1, '立式包装机')
        """
    )
    conn.commit()
    conn.close()

    ov = client.get("/api/v1/aps/overview?horizon_days=14").json()["data"]
    items = ov["active_plan"]["items"]

    # 1) routing_operations 优先渲染
    mo1 = next(x for x in items if x["mo_id"] == "MO-2612-001")
    ops = mo1.get("route_operations") or []
    assert len(ops) == 2
    assert ops[0]["op_name"] == "熬糖成型" and ops[1]["op_name"] == "自动装袋"

    # 2) Pegging 逐箱切分不重复挂单：同 SKU 多张工单的 order_qty_sum 之和 <= 该 SKU 客户实单总量
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    sku_order_totals = {
        str(r["sku_id"]): float(r["tot"] or 0.0)
        for r in conn.execute(
            "SELECT sku_id, SUM(qty) AS tot FROM sales_orders WHERE status NOT IN ('已取消','已关闭') AND qty > 0 GROUP BY sku_id"
        ).fetchall()
    }
    conn.close()

    pegged_by_sku: dict[str, float] = {}
    for it in items:
        peg = it.get("pegging") or {}
        assert "real_order_ratio_pct" in peg
        sid = str(it["sku_id"])
        pegged_by_sku[sid] = pegged_by_sku.get(sid, 0.0) + float(peg.get("order_qty_sum") or 0.0)
    for sid, pegged_sum in pegged_by_sku.items():
        if sid in sku_order_totals:
            detail = [(it["mo_id"], it["plan_qty"], (it.get("pegging") or {}).get("order_qty_sum"), (it.get("pegging") or {}).get("orders")) for it in items if str(it["sku_id"]) == sid]
            assert pegged_sum <= sku_order_totals[sid] + 1.0, f"{sid} 重复挂单: {pegged_sum} > {sku_order_totals[sid]} | detail={detail}"

    # 3) 动态替代料候选列表下发
    alts = ov.get("material_alternates") or []
    assert len(alts) >= 2
    assert any(a["material_id"] == "M-003" for a in alts)

    # 4) 换线/CIP 成本精确计算（不先截断到 1 位小数再乘单价）
    cb = ov.get("cost_breakdown") or {}
    exact_expected = round((float(cb["setup_hours"]) + float(cb["cip_hours"])) * float(cb["changeover_cost_rate_yuan"]), 0)
    assert abs(float(cb["setup_cip_loss_yuan"]) - exact_expected) <= 1.0


def test_a02_arbitrary_date_range_horizon_and_calendar_scaling(isolated_app) -> None:
    """A-02: 支持自由 start_date ~ end_date（3~60 天）自动换算 horizon_days 并联动刷新甘特与产能工时。"""
    _, db_path = isolated_app
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row

    ov_7 = aps.get_aps_overview(conn, factory="all", start_date="2026-12-07", end_date="2026-12-13")
    ov_21 = aps.get_aps_overview(conn, factory="all", start_date="2026-12-07", end_date="2026-12-27")
    ov_30 = aps.get_aps_overview(conn, factory="all", start_date="2026-12-07", end_date="2027-01-05")
    conn.close()

    assert ov_7["horizon_days"] == 7 and len(ov_7["day_labels"]) == 7
    assert ov_7["end_date"] == "2026-12-13"

    assert ov_21["horizon_days"] == 21 and len(ov_21["day_labels"]) == 21
    assert ov_21["end_date"] == "2026-12-27"

    assert ov_30["horizon_days"] == 30 and len(ov_30["day_labels"]) == 30
    assert ov_30["end_date"] == "2027-01-05"

    # 可用工时随任意视界天数单调递增
    avail_7 = float(ov_7["active_plan"]["available_hours"])
    avail_21 = float(ov_21["active_plan"]["available_hours"])
    avail_30 = float(ov_30["active_plan"]["available_hours"])
    assert avail_30 > avail_21 > avail_7


def test_g01_shifts_calendar_impact_unit_seed_dirty_cleanup_and_crud(isolated_app) -> None:
    """G-01: shifts_calendar 真实影响 APS 排程、多单位预置、脏停机记录清理、非对称换线与客户效期规则 CRUD。"""
    client, db_path = isolated_app

    # 1) 注入一条 reason='测试' 的脏记录并清空 sku_unit_conversions，触发 bootstrap 校验清理与预置
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("DELETE FROM sku_unit_conversions")
    conn.execute(
        "INSERT INTO downtime_events (line_code, start_date, end_date, down_type, impact_h, reason, status) VALUES ('L1', '2026-12-15', '2026-12-15', '故障', 2.0, '测试', 'active')"
    )
    conn.commit()
    conn.close()

    boot = client.get("/api/v1/config-center/bootstrap").json()["data"]
    assert not any(str(d.get("reason") or "").strip() == "测试" for d in boot["master"]["downtime"])

    # 验证多单位换算预置（SKU-1002/1004/1007/1001）
    unit_skus = {str(u["sku_id"]): u for u in boot["units"]}
    for sid, expected_unit in [("SKU-1002", "盒"), ("SKU-1004", "袋"), ("SKU-1007", "瓶"), ("SKU-1001", "板")]:
        assert sid in unit_skus
        aux_names = {str(x["unit_name"]) for x in unit_skus[sid]["conversions"]}
        assert expected_unit in aux_names, f"{sid} 缺少辅助单位 {expected_unit}: {aux_names}"

    # 2) shifts_calendar 真实影响 APS 可用工时：给 L1 新增双班配置，验证 L1 可用工时显著提升
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    before_ov = aps.get_aps_overview(conn, factory="all", horizon_days=14)
    l1_before = next(x for x in before_ov["active_plan"]["line_summary"] if x["line_code"] == "L1")["available_hours"]

    conn.execute(
        """
        INSERT INTO shifts_calendar (item_type, name, scope, time_span, overtime_ok, status, notes)
        VALUES ('班次', 'L1中班(常规双班)', 'L1', '16:00-22:00', '是', '生效', 'L1旺季双班扩产')
        """
    )
    conn.commit()
    after_ov = aps.get_aps_overview(conn, factory="all", horizon_days=14)
    l1_after = next(x for x in after_ov["active_plan"]["line_summary"] if x["line_code"] == "L1")["available_hours"]
    assert l1_after > l1_before + 20.0, f"shifts_calendar 未生效: before={l1_before}, after={l1_after}"
    conn.commit()
    conn.close()

    # 3) 非对称换线矩阵 CRUD（新增 → 查询 → 删除）
    r_add = client.post(
        "/api/v1/config-center/changeover",
        json={
            "kind": "asymmetric",
            "from_tag": "深色测试",
            "to_tag": "浅色测试",
            "line_code": "L1",
            "duration_min": 50,
            "needs_cip": True,
            "notes": "深转浅深度清洗",
            "actor": "排程主管",
        },
    )
    assert r_add.status_code == 200
    boot2 = client.get("/api/v1/config-center/bootstrap").json()["data"]
    asym_hit = [x for x in boot2["master"]["asymmetric_changeover"] if x["from_tag"] == "深色测试" and x["to_tag"] == "浅色测试"]
    assert len(asym_hit) == 1 and float(asym_hit[0]["duration_min"]) == 50.0

    r_del = client.post(
        "/api/v1/config-center/changeover",
        json={
            "kind": "asymmetric",
            "action": "delete",
            "id": asym_hit[0]["id"],
            "from_tag": "深色测试",
            "to_tag": "浅色测试",
            "line_code": "L1",
            "actor": "排程主管",
        },
    )
    assert r_del.status_code == 200
    boot3 = client.get("/api/v1/config-center/bootstrap").json()["data"]
    assert not any(x["from_tag"] == "深色测试" and x["to_tag"] == "浅色测试" for x in boot3["master"]["asymmetric_changeover"])

    # 4) 客户效期规则 CRUD（新增 → 删除）
    r_cr = client.post(
        "/api/v1/config-center/customer-rules",
        json={"customer_name": "山姆测试店", "channel": "KA", "min_accept_pct": 75.0, "qa_hold_hours": 12, "priority": 10, "actor": "品控"},
    )
    assert r_cr.status_code == 200
    rule_id = r_cr.json()["data"]["rule_id"]
    boot4 = client.get("/api/v1/config-center/bootstrap").json()["data"]
    assert any(r["rule_id"] == rule_id for r in boot4["customer_rules"])

    r_cr_del = client.post(
        "/api/v1/config-center/changeover",
        json={"kind": "customer_rule_delete", "rule_id": rule_id, "actor": "品控"},
    )
    assert r_cr_del.status_code == 200
    boot5 = client.get("/api/v1/config-center/bootstrap").json()["data"]
    assert not any(r["rule_id"] == rule_id for r in boot5["customer_rules"])


def test_g02_langfuse_trace_modules_cost_duration_pct_and_feedback(isolated_app) -> None:
    """G-02: Trace 支持 other/动态模块枚举、模型/Token/估算成本、步骤耗时占比与持久化点赞/点踩反馈。"""
    client, db_path = isolated_app
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row

    # 使用 tracing.record_span 写入一条 ai_chat Trace 与一条 other Trace
    tid_ai = "TRC-V10-AI-001"
    tid_other = "TRC-V10-OTHER-001"
    tracing.record_span(
        conn,
        trace_id=tid_ai,
        span_kind="agent",
        name="agent.chat",
        elapsed_ms=1000,
        status="ok",
        attributes={"question": "L1缺料排查", "model": "qwen-plus", "mode": "llm", "tokens_in": 1200, "tokens_out": 400},
    )
    tracing.record_span(
        conn,
        trace_id=tid_ai,
        span_kind="tool",
        name="tool.aps_check",
        elapsed_ms=300,
        status="ok",
        attributes={"input": {"line": "L1"}, "output": {"ok": True}},
    )
    tracing.record_span(
        conn,
        trace_id=tid_ai,
        span_kind="llm",
        name="llm.summarize",
        elapsed_ms=700,
        status="ok",
        attributes={"model": "qwen-plus", "tokens_in": 1200, "tokens_out": 400},
    )
    tracing.record_span(
        conn,
        trace_id=tid_other,
        span_kind="job",
        name="background.sync",
        elapsed_ms=250,
        status="ok",
        attributes={"note": "定时后台任务"},
    )
    conn.commit()

    # 1) 持久化写入业务员反馈
    fb = tracing.save_trace_feedback(conn, tid_ai, rating="up", comment="缺料替代建议准确", actor="王计划")
    conn.commit()
    assert fb["rating"] == "up" and fb["comment"] == "缺料替代建议准确"
    assert tracing.get_trace_feedback(conn, tid_ai)["rating"] == "up"

    # 2) 验证 list_evidence_traces 返回 all_modules（含 other）、model/cost/feedback
    res_all = client.get("/api/v1/traces/evidence?limit=50").json()["data"]
    assert "other" in (res_all.get("all_modules") or {})
    assert "other" in (res_all.get("module_labels") or {})

    res_other = client.get("/api/v1/traces/evidence?module=other&limit=50").json()["data"]
    assert any(it["trace_id"] == tid_other for it in res_other["items"])

    ai_row = next(it for it in res_all["items"] if it["trace_id"] == tid_ai)
    assert ai_row["model"] == "qwen-plus"
    assert ai_row["tokens"]["total"] >= 1600
    assert float(ai_row["estimated_cost_yuan"]) > 0.0
    assert ai_row["feedback"]["rating"] == "up"

    # 3) 验证详情证据链包含每步 duration_pct 与反馈
    ev = client.get(f"/api/v1/traces/{tid_ai}/evidence").json()["data"]
    assert ev["feedback"]["rating"] == "up"
    assert len(ev["steps"]) == 3
    for st in ev["steps"]:
        assert "duration_pct" in st and 0.0 <= float(st["duration_pct"]) <= 100.0
    conn.close()
