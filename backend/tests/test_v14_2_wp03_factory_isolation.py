"""WP-03 回归测试：单厂天气 business-context 不 500、MPS 刷新不 405、断货一键补产按工厂隔离并留痕去重。"""
from __future__ import annotations

from backend.app.db.connection import db_session


def test_wp03_weather_business_context_each_factory_200(isolated_app) -> None:
    """DG / FS / SZ / all 四个工厂口径调用天气业务上下文必须全部 200，不抛 ambiguous column 500。"""
    client, _ = isolated_app
    payloads: dict[str, dict] = {}
    for fac in ("DG", "FS", "SZ", "all"):
        r = client.get("/api/v1/weather/business-context", params={"factory": fac})
        assert r.status_code == 200, f"factory={fac} -> {r.status_code} {r.text}"
        data = r.json()["data"]
        assert "totals" in data
        assert str(data["factory_scope"]) == fac
        payloads[fac] = data

    # FS 单厂占比分母必须严格等于 FS 本厂预测基线总额（而非全集团总额）
    fs_data = payloads["FS"]
    ver = str(fs_data["version"])
    weeks = list(fs_data.get("weeks") or [])
    assert weeks, "天气业务上下文应返回预测周列表"
    ph = ",".join("?" for _ in weeks)
    with db_session() as conn:
        fs_base = float(
            conn.execute(
                f"SELECT COALESCE(SUM(b.baseline_qty),0) AS q FROM forecast_baseline b "
                f"JOIN skus s ON s.sku_id = b.sku_id "
                f"WHERE b.version = ? AND s.factory_code = 'FS' AND b.week_start IN ({ph})",
                (ver, *weeks),
            ).fetchone()["q"]
        )
        all_base = float(
            conn.execute(
                f"SELECT COALESCE(SUM(baseline_qty),0) AS q FROM forecast_baseline "
                f"WHERE version = ? AND week_start IN ({ph})",
                (ver, *weeks),
            ).fetchone()["q"]
        )
    assert fs_base > 0 and all_base > fs_base, "测试库应存在 FS 与其余工厂预测基线"
    total_delta = float(fs_data["totals"]["total_delta_qty"] or 0.0)
    expected_net_pct = round(total_delta / fs_base * 100.0, 2) if fs_base > 0 else 0.0
    assert float(fs_data["totals"]["net_pct"] or 0.0) == expected_net_pct, (
        f"FS 占比分母未按单厂过滤：net_pct={fs_data['totals']['net_pct']} expected={expected_net_pct} "
        f"(fs_base={fs_base}, all_base={all_base})"
    )


def test_wp03_mps_refresh_recompute_returns_200(isolated_app) -> None:
    """「↻ 刷新 MPS 计划」按钮对齐后端已注册的 POST /aps/recompute，不得再触发 405。"""
    client, _ = isolated_app
    r = client.post(
        "/api/v1/aps/recompute",
        json={"factory": "all", "horizon_days": 14, "mode": "keep_locked"},
    )
    assert r.status_code == 200, f"MPS 刷新 -> {r.status_code} {r.text}"
    data = r.json()["data"]
    assert "active_plan" in data or "comparison" in data


def test_wp03_shortage_auto_schedule_fs_isolated_audited_and_dedup(isolated_app) -> None:
    """全局切 FS 后批量补产：工单 factory_code 100% 为 FS、审计留痕、二次调用不重复 170% 补货。"""
    client, _ = isolated_app

    with db_session() as conn:
        audit_before = int(conn.execute("SELECT COUNT(*) AS c FROM audit_logs").fetchone()["c"])

    r = client.post(
        "/api/v1/sop/shortage-auto-schedule",
        json={"factory": "FS", "top_n": 5},
    )
    assert r.status_code == 200, f"FS 补产 -> {r.status_code} {r.text}"
    data = r.json()["data"]
    orders = data["created_orders"]
    assert orders, "FS 工厂应生成至少一张补产工单"

    mo_ids = [o["mo_id"] for o in orders]
    for o in orders:
        assert o["factory_code"] == "FS", f"跨厂越权工单: {o}"
        assert o["kitting_status"] in ("齐套", "缺料"), f"齐套态非法: {o}"
        assert isinstance(o["missing_materials"], list)

    with db_session() as conn:
        audit_after = int(conn.execute("SELECT COUNT(*) AS c FROM audit_logs").fetchone()["c"])
        assert audit_after >= audit_before + len(orders), "补产工单未逐条写入审计日志"
        rows = conn.execute(
            "SELECT factory_code, kitting_status, mat_demand_total, mat_gap_total FROM work_orders WHERE mo_id IN ({})".format(
                ",".join("?" for _ in mo_ids)
            ),
            mo_ids,
        ).fetchall()
        assert len(rows) == len(mo_ids)
        for row in rows:
            assert row["factory_code"] == "FS"
            assert row["kitting_status"] in ("齐套", "缺料")
            assert float(row["mat_demand_total"]) >= 0.0
            assert float(row["mat_gap_total"]) >= 0.0

    # 二次调用：已有在制 MO-REPL 工单须先扣减缺口，不得重复生成 170% 补货
    r2 = client.post(
        "/api/v1/sop/shortage-auto-schedule",
        json={"factory": "FS", "top_n": 5},
    )
    assert r2.status_code == 200, f"二次补产 -> {r2.status_code} {r2.text}"
    assert r2.json()["data"]["created_count"] == 0, "二次调用仍重复补货，未扣减在制工单"

    with db_session() as conn:
        repl = conn.execute(
            "SELECT sku_id, SUM(plan_qty) AS q FROM work_orders WHERE mo_id LIKE 'MO-REPL-%' GROUP BY sku_id"
        ).fetchall()
        for row in repl:
            assert str(row["sku_id"]) in {o["sku_id"] for o in orders}
