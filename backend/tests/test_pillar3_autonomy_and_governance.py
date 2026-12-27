"""Pillar 3 永久不变式测试（自治三区真值 + 历史复盘去重）。"""

from __future__ import annotations

from backend.app.db.connection import db_session


def test_pillar3_autonomy_zone_summary_reads_real_qms_and_bd(isolated_app) -> None:
    """/autonomy/zone-summary 必须真实读取 qms_quality_holds(QUARANTINED) 与 downtime_events(impact_h)。"""
    client, db_file = isolated_app

    r1 = client.get("/api/v1/autonomy/zone-summary")
    assert r1.status_code == 200, r1.text
    d1 = r1.json()["data"]
    assert d1["red"]["qms_hold_count"] >= 1, f"应真实读出 qms_quality_holds 隔离记录: {d1['red']}"
    assert any("质检隔离" in str(it.get("label") or "") for it in d1["red"]["items"])

    # 插入一条真实 BD 故障停机（使用 impact_h 列），验证红区计数即时 +1 且无静默异常
    base_bd = int(d1["red"]["bd_downtime_count"])
    with db_session(db_file) as conn:
        conn.execute(
            """
            INSERT INTO downtime_events
            (line_code, down_type, start_date, end_date, impact_h, reason, is_planned, event_category, status)
            VALUES ('L2', '突发故障', '2026-12-08', '2026-12-08', 4.0, '主电机轴承过热', 0, 'BD', 'active')
            """
        )
    r2 = client.get("/api/v1/autonomy/zone-summary")
    assert r2.status_code == 200, r2.text
    d2 = r2.json()["data"]
    assert int(d2["red"]["bd_downtime_count"]) == base_bd + 1
    assert any("突发故障" in str(it.get("label") or "") for it in d2["red"]["items"])


def test_pillar3_autonomy_trust_outcomes_deduped(isolated_app) -> None:
    """/autonomy/trust recent_outcomes 不得出现重复的 (branch_id, action) 记录。"""
    client, _ = isolated_app
    resp = client.get("/api/v1/autonomy/trust")
    assert resp.status_code == 200, resp.text
    outcomes = resp.json()["data"].get("recent_outcomes") or []
    seen = set()
    for oc in outcomes:
        key = (str(oc.get("branch_id") or oc.get("outcome_id") or ""), str(oc.get("action") or ""))
        assert key not in seen, f"recent_outcomes 存在重复记录: {key}"
        seen.add(key)
