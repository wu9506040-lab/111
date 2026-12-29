"""急单插单 CTP 承诺与自证排产验算单（Proof-Carrying Schedule）回归门禁测试。

覆盖：
1. POST /api/v1/aps/urgent/simulate 返回 affected_mos、compatible_alt_lines、proof_pack；
2. POST /api/v1/aps/urgent/commit 在 W1/W2/W3 三种策略下均返回 HTTP 200（修复缺 overview_loader 的 500 崩溃）；
3. W1 拆批返回 second_mo_id，且首批 + 次批数量守恒等于请求 qty；
4. POST /api/v1/aps/work-orders/manage 返回 proof_pack 且通过数量守恒、冻结区守卫、产线无重叠校验；
5. 复合压测场景：L2 突发故障停机（2026-12-08）+ 急单插队全链路通过。
"""

from __future__ import annotations


def _assert_proof_pack_structure(pp: dict) -> None:
    assert isinstance(pp, dict)
    assert pp.get("verdict") in ("feasible_verified", "feasible_with_risk", "infeasible_blocked")
    assert pp.get("verdict_label")
    assert pp.get("summary")
    assert isinstance(pp.get("input_snapshot"), dict)
    assert isinstance(pp.get("before_after_diff"), dict)
    assert isinstance(pp["before_after_diff"].get("kpi_delta"), dict)
    assert isinstance(pp.get("feasibility_certificate"), list)
    assert len(pp["feasibility_certificate"]) == 5
    codes = {c["code"] for c in pp["feasibility_certificate"]}
    assert codes == {
        "qty_conserved",
        "freeze_fence_respected",
        "no_line_time_overlap",
        "no_downtime_collision",
        "kitting_truth_disclosed",
    }
    assert isinstance(pp.get("counterfactuals"), list)
    assert isinstance(pp.get("shadow_price"), dict)


def test_urgent_simulate_and_commit_w1_w2_w3_proof_pack(api_client, admin_headers) -> None:
    sim = api_client.post(
        "/api/v1/aps/urgent/simulate",
        json={"sku_id": "SKU-1001", "qty": 1800, "due_date": "2026-12-12"},
        headers=admin_headers,
    )
    assert sim.status_code == 200, sim.text
    sdata = sim.json()["data"]
    assert "compatible_alt_lines" in sdata
    assert "active_downtimes" in sdata
    if sdata["gap_hours"] > 0:
        assert len(sdata["affected_mos"]) >= 1
    _assert_proof_pack_structure(sdata["proof_pack"])

    # W1 拆批
    c1 = api_client.post(
        "/api/v1/aps/urgent/commit",
        json={"sku_id": "SKU-1001", "qty": 1800, "due_date": "2026-12-12", "option_id": "W1"},
        headers=admin_headers,
    )
    assert c1.status_code == 200, c1.text
    d1 = c1.json()["data"]
    assert d1["mo_id"]
    assert d1["second_mo_id"]
    assert d1["created_mo_ids"] == [d1["mo_id"], d1["second_mo_id"]]
    assert d1["total_qty"] == 1800
    _assert_proof_pack_structure(d1["proof_pack"])
    chk_map_1 = {c["code"]: c for c in d1["proof_pack"]["feasibility_certificate"]}
    assert chk_map_1["qty_conserved"]["passed"] is True
    assert chk_map_1["freeze_fence_respected"]["passed"] is True
    assert chk_map_1["no_line_time_overlap"]["passed"] is True
    assert chk_map_1["no_downtime_collision"]["passed"] is True

    # W2 整单
    c2 = api_client.post(
        "/api/v1/aps/urgent/commit",
        json={"sku_id": "SKU-1003", "qty": 1500, "due_date": "2026-12-13", "option_id": "W2"},
        headers=admin_headers,
    )
    assert c2.status_code == 200, c2.text
    d2 = c2.json()["data"]
    assert d2["mo_id"]
    assert d2["second_mo_id"] == ""
    _assert_proof_pack_structure(d2["proof_pack"])
    chk_map_2 = {c["code"]: c for c in d2["proof_pack"]["feasibility_certificate"]}
    assert chk_map_2["qty_conserved"]["passed"] is True
    assert chk_map_2["freeze_fence_respected"]["passed"] is True
    assert chk_map_2["no_line_time_overlap"]["passed"] is True
    assert chk_map_2["no_downtime_collision"]["passed"] is True

    # W3 外协
    c3 = api_client.post(
        "/api/v1/aps/urgent/commit",
        json={"sku_id": "SKU-1002", "qty": 1200, "due_date": "2026-12-14", "option_id": "W3"},
        headers=admin_headers,
    )
    assert c3.status_code == 200, c3.text
    d3 = c3.json()["data"]
    assert d3["mo_id"]
    _assert_proof_pack_structure(d3["proof_pack"])
    chk_map_3 = {c["code"]: c for c in d3["proof_pack"]["feasibility_certificate"]}
    assert chk_map_3["qty_conserved"]["passed"] is True
    assert chk_map_3["freeze_fence_respected"]["passed"] is True
    assert chk_map_3["no_line_time_overlap"]["passed"] is True
    assert chk_map_3["no_downtime_collision"]["passed"] is True


def test_compound_l2_breakdown_and_managed_wo_proof_pack(api_client, admin_headers) -> None:
    dt = api_client.post(
        "/api/v1/aps/downtime",
        json={
            "line_code": "L2",
            "down_type": "突发故障",
            "event_category": "BD",
            "start_date": "2026-12-08",
            "impact_h": 8.0,
            "reason": "灌装阀传感器异常（测试压测）",
        },
        headers=admin_headers,
    )
    assert dt.status_code == 200, dt.text

    m = api_client.post(
        "/api/v1/aps/work-orders/manage",
        json={
            "sku_id": "SKU-1001",
            "line_code": "L2",
            "qty": 1200,
            "due_date": "2026-12-12",
            "priority": "急",
            "is_urgent_insert": True,
            "pinned_start_date": "",
            "factory": "all",
            "actor": "排程测试",
        },
        headers=admin_headers,
    )
    assert m.status_code == 200, m.text
    md = m.json()["data"]
    assert "proof_pack" in md
    _assert_proof_pack_structure(md["proof_pack"])
    chk_map = {c["code"]: c for c in md["proof_pack"]["feasibility_certificate"]}
    assert chk_map["qty_conserved"]["passed"] is True
    assert chk_map["freeze_fence_respected"]["passed"] is True
    assert chk_map["no_line_time_overlap"]["passed"] is True
    assert chk_map["no_downtime_collision"]["passed"] is True
