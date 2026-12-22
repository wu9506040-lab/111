"""v12.8 通用物理扰动引擎与 APS 故障穿透冻结区重排回归测试。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.app.db import security
from backend.app.main import app


@pytest.fixture(scope="module")
def client() -> TestClient:
    with TestClient(app, headers={"X-Platform-Token": security.issue_session_token("U-ADMIN", "admin", "管理层")}) as c:
        yield c


def test_bug1_2_3_pastry_line_thursday_unknown_mttr(client: TestClient) -> None:
    """截图1原句：'糕点线周四坏了，不知道坏多久' -> L2、2026-12-10、未知MTTR三档、无重复告警。"""
    resp = client.post(
        "/api/v1/sandbox/basket/parse-preview",
        json={"raw_input": "糕点线周四坏了，不知道坏多久", "factory": "all"},
    )
    assert resp.status_code == 200
    parsed = resp.json()["data"]["parsed"]
    assert parsed["factor_type"] == "capacity"
    params = parsed["params"]
    assert params["line_code"] == "L2", f"Expected L2, got {params}"
    assert params["start_date"] == "2026-12-10", f"Expected Thursday 2026-12-10, got {params}"
    assert params["unknown_duration"] is True
    assert float(params["hours"]) == 8.0
    assert len(params.get("mttr_tiers") or []) == 3
    warnings = parsed.get("warnings") or []
    assert not any("未识别具体产线" in w for w in warnings), f"Unexpected line warning: {warnings}"
    assert len(warnings) == len(set(warnings)), f"Duplicate warnings found: {warnings}"


def test_bug1_2_4_giftbox_now_breakdown_moves_frozen_mos(client: TestClient) -> None:
    """截图2原句：'现在礼盒线故障了' -> L4、D1(2026-12-07)、穿透冻结区真实右移工单、甘特图停机切片可见。"""
    start_resp = client.post("/api/v1/sandbox/start", json={"factory": "all", "actor": "张厂长"})
    assert start_resp.status_code == 200
    session_id = start_resp.json()["data"]["session_id"]

    add_resp = client.post(
        f"/api/v1/sandbox/{session_id}/basket/items",
        json={"raw_input": "现在礼盒线故障了"},
    )
    assert add_resp.status_code == 200
    add_data = add_resp.json()["data"]
    basket_items = add_data["basket"] if isinstance(add_data["basket"], list) else add_data["basket"]["items"]
    assert len(basket_items) == 1
    it = basket_items[0]
    parsed = it.get("parsed") or it
    params = parsed.get("params") or {}
    assert (parsed.get("factor_type") or params.get("factor_type")) == "capacity"
    assert params["line_code"] == "L4"
    assert params["start_date"] == "2026-12-07", f"Expected D1 2026-12-07, got {params}"
    assert params["unknown_duration"] is True
    assert not any("未识别具体产线" in w for w in (parsed.get("warnings") or []))

    eval_resp = client.post(
        f"/api/v1/sandbox/{session_id}/basket/evaluate",
        json={"actor": "张厂长"},
    )
    assert eval_resp.status_code == 200
    ev = eval_resp.json()["data"]
    sb_ov = ev["aps_overview"]
    sb_plan = sb_ov.get("active_plan") or {}
    l4_items = [x for x in (sb_plan.get("items") or []) if x.get("line_code") == "L4"]
    freeze_broken = [x for x in l4_items if x.get("freeze_broken_by_downtime")]
    assert len(freeze_broken) >= 1, (
        f"Expected at least 1 L4 frozen MO broken by downtime, got L4 items: "
        f"{[(x.get('mo_id'), x.get('start_date'), x.get('is_frozen'), x.get('freeze_broken_by_downtime')) for x in l4_items]}"
    )

    # 确认 L4 停机块已写入 active_plan.downtime_blocks
    l4_blocks = [b for b in (sb_plan.get("downtime_blocks") or []) if b.get("line_code") == "L4" and b.get("start_date") == "2026-12-07"]
    assert len(l4_blocks) >= 1, f"Expected downtime block on L4 D1, got {sb_plan.get('downtime_blocks')}"

    # 确认逐单 Diff 非空且真实跨天挪单
    wo_diff = ev.get("wo_diff") or {}
    modified = wo_diff.get("modified") or []
    assert len(modified) >= 3, f"Expected cascading MO movement in wo_diff, got {wo_diff}"
    assert any(m["before_start"] != m["after_start"] for m in modified), f"Expected real date shift, got {modified}"

    client.delete(f"/api/v1/sandbox/{session_id}")


def test_mttr_three_tier_scenarios_endpoint(client: TestClient) -> None:
    """测试未知修复时长三档 MTTR 情景接口（4h / 8h / 24h）及替补产线建议。"""
    resp = client.post(
        "/api/v1/sandbox/mttr-scenarios",
        json={"line_code": "L4", "start_date": "2026-12-07", "factory": "all"},
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["line_code"] == "L4"
    tiers = data["tiers"]
    assert len(tiers) == 3
    hrs_list = [float(t["hours"]) for t in tiers]
    assert hrs_list[0] < hrs_list[1] < hrs_list[2], f"MTTR tiers must be strictly ascending: {hrs_list}"
    assert data.get("mttr_profile", {}).get("sample_count", 0) >= 1
    assert all(t["freeze_broken_count"] >= 1 for t in tiers), f"Unexpected tiers: {tiers}"
    assert all(t["moved_mo_count"] >= 2 for t in tiers), f"Unexpected tiers: {tiers}"
    assert len(data["alternative_lines"]) >= 1
    assert all(float(al["load_pct"]) > 0 for al in data["alternative_lines"])


@pytest.mark.parametrize(
    "raw_input,expected_factor,check_fn",
    [
        (
            "饮料线今天带病降速运行，效率降 30%",
            "capacity",
            lambda p: p["line_code"] == "L3" and p["start_date"] == "2026-12-07" and int(p["degraded_speed_pct"]) == 70 and p.get("down_type") == "带病降速",
        ),
        (
            "明天全厂限电停产 4 小时",
            "utility_outage",
            lambda p: p["start_date"] == "2026-12-08" and float(p["hours"]) == 4.0 and len(p.get("affected_lines") or []) >= 2,
        ),
        (
            "糖果线今天夜班缺人减班 4 小时",
            "capacity",
            lambda p: p["line_code"] == "L1" and p["start_date"] == "2026-12-07" and float(p["hours"]) == 4.0 and p.get("down_type") == "班组减班",
        ),
        (
            "零食线今天抽检不合格需返工 4 小时",
            "capacity",
            lambda p: p["line_code"] == "L5" and p["start_date"] == "2026-12-07" and float(p["hours"]) == 4.0 and p.get("down_type") == "质检返工占线",
        ),
        (
            "礼盒内托来料检验不合格全部退货，补货延迟 4 天",
            "supply",
            lambda p: int(p["delay_days"]) == 4 and p.get("material_id") == "M-021",
        ),
        (
            "明天冷库爆仓，全厂产线限产降速 25%",
            "warehouse_env_limit",
            lambda p: p["start_date"] == "2026-12-08" and int(p["degraded_speed_pct"]) == 75 and len(p.get("affected_lines") or []) >= 2,
        ),
    ],
)
def test_universal_disruption_categories_parse(
    client: TestClient,
    raw_input: str,
    expected_factor: str,
    check_fn,
) -> None:
    """验证 8 大类通用物理扰动自然语言解析与结构化参数提取。"""
    resp = client.post(
        "/api/v1/sandbox/basket/parse-preview",
        json={"raw_input": raw_input, "factory": "all"},
    )
    assert resp.status_code == 200
    parsed = resp.json()["data"]["parsed"]
    assert parsed["factor_type"] == expected_factor, f"Input={raw_input!r}, got={parsed}"
    assert check_fn(parsed["params"]), f"Param check failed for {raw_input!r}: {parsed['params']}"
