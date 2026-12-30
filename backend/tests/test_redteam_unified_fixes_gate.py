"""红队实测统一修复回归门禁测试（DEF-01 ~ DEF-15）。

锁住本轮全交互表面对抗性实测抓出的真实缺陷，杜绝回归：
1. DEF-02: POST /api/v1/aps/smart-batching/apply 返回 HTTP 200（不再因 _ensure_plan_version_writable 缺参 500）；
2. DEF-03: agno_harness 使用 registry.is_tool_allowed_for_role（不再 NameError）；
3. DEF-05: 急单 CTP 自然语言解析 "12月18日前交付" 为 2026-12-18，且早于目标交期时文案不再倒挂写"建议协商顺延"；
4. DEF-06: 多因子沙箱 event_basket 精准解析 "2026-12-08" 且高置信识别 "紧急插单 ..."；
5. DEF-11: 新增产线负数节拍(-5) 与 物控安全垫负数(-10%) 均严格返回 4xx 拦截（不再静默钳位落库）。
"""

from __future__ import annotations

import inspect


def test_def02_smart_batching_apply_no_500(api_client, admin_headers) -> None:
    resp = api_client.post(
        "/api/v1/aps/smart-batching/apply",
        json={
            "factory": "all",
            "horizon_days": 14,
            "apply_absorptions": False,
            "apply_splits": False,
            "apply_campaigns": False,
        },
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text


def test_def03_agno_harness_uses_registry_role_guard() -> None:
    from backend.app.agent import agno_harness

    src = inspect.getsource(agno_harness)
    assert "registry.is_tool_allowed_for_role(" in src
    assert "\n        if \"hybrid_search_knowledge\" not in allowed_names and is_tool_allowed_for_role(" not in src


def test_def05_ctp_natural_date_and_recommendation_direction(api_client, admin_headers) -> None:
    resp = api_client.post(
        "/api/v1/aps/urgent/feasibility-check",
        json={"raw_text": "沃尔玛急加 3000 箱 SKU-1002，12月18日前交付"},
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["parsed"]["due_date"] == "2026-12-18", data["parsed"]
    fv = data.get("financial_verdict") or {}
    earliest = str(fv.get("earliest_promise_date") or "")
    rec_text = str(fv.get("recommendation_text") or "")
    if earliest and earliest <= "2026-12-18":
        assert "建议协商顺延至" not in rec_text, rec_text


def test_def06_event_basket_full_date_and_urgent_insert() -> None:
    from backend.app.db.connection import db_read_session
    from backend.app.services import event_basket

    with db_read_session() as conn:
        bd = event_basket.parse_manual_input(conn, "L2 糕点线 2026-12-08 突发故障停机 8 小时")
        assert bd["params"]["factor_type"] == "capacity", bd
        assert bd["params"]["start_date"] == "2026-12-08", bd

        urg = event_basket.parse_manual_input(conn, "紧急插单 SKU-1001 沙琪玛 480g 1800箱，交期 2026-12-12")
        assert urg["params"]["factor_type"] != "unrecognized", urg
        assert urg["actionable"] is True, urg
        assert urg["confidence"] >= 0.6, urg


def test_def11_negative_line_rate_and_safety_override_rejected(api_client, admin_headers) -> None:
    r_line = api_client.post(
        "/api/v1/config-center/lines",
        json={"line_name": "测试负节拍拦截", "factory_code": "DG", "net_rate": -5},
        headers=admin_headers,
    )
    assert r_line.status_code in (400, 422), r_line.text

    r_mat = api_client.post(
        "/api/v1/sop/materials/safety-override",
        json={"material_id": "M-021", "relax_safety_pct": -10, "reason": "红队负数拦截测试"},
        headers=admin_headers,
    )
    assert r_mat.status_code in (400, 422), r_mat.text
