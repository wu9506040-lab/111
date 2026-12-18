"""v12 外部环境感知（天气 + 行业情报）与多因子事件篮子沙箱测试。

覆盖：
1. 天气任意地点 × 历史/实时预报/远期气候参考查询、当前天气、断网平稳降级；
2. 天气因子真实进入需求预测贡献层、APS 天气摘要与白名单因子池；
3. 行业情报 RSS 抓取（mock）相关性/去重/红橙分级/量化影响、只读隔离与离线回退；
4. 事件篮子多源入篮（手输/情报/天气）、原文与解析标签、启停/编辑/删除/清空；
5. 多因子综合推演正负方向闭合、试算隔离、URL 转正落地与回滚；
6. 旧版 /sandbox/event 三候选兼容。
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any

import pytest

from backend.app.db.connection import db_session
from backend.app.services import forecasting, industry_intel, snapshots, weather


def _days(start: date, end: date, *, kind: str = "forecast", tmax: float = 31.0, tmin: float = 26.0) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    n = (end - start).days + 1
    for i in range(n):
        d = start + timedelta(days=i)
        out.append(
            {
                "date": d.isoformat(),
                "tmax": tmax,
                "tmin": tmin,
                "tmean": round((tmax + tmin) / 2, 2),
                "precip": 0.0,
                "wind_max": 10.0,
                "weather_code": 1,
                "weather_label": "晴",
                "data_kind": kind,
            }
        )
    return out


def _table_count(conn: Any, table: str) -> int:
    try:
        return int(conn.execute(f"SELECT COUNT(*) AS c FROM {table}").fetchone()["c"])
    except Exception:
        return 0


def _formal_snapshot(conn: Any) -> dict[str, Any]:
    ver = str(conn.execute("SELECT active_version FROM enterprise_config WHERE id = 1").fetchone()["active_version"])
    rows = forecasting.get_three_layer_weekly_rows(conn, version=ver, factory="all")
    demand_total = round(sum(float(r.get("current_qty") or 0.0) for r in rows), 1)
    return {
        "demand_total": demand_total,
        "forecast_rows": _table_count(conn, "forecast_baseline"),
        "overrides": _table_count(conn, "sku_consensus_overrides"),
        "work_orders": _table_count(conn, "work_orders"),
        "active_schedule": _table_count(conn, "active_aps_schedule"),
        "costs": [tuple(r) for r in conn.execute("SELECT sku_id, unit_cost, gross_margin FROM skus ORDER BY sku_id").fetchall()],
    }


def _fake_hot_query(conn: Any, *, location: str = "", start_date: Any = None, end_date: Any = None, factory: str | None = None, force: bool = False) -> dict[str, Any]:
    sd = start_date if isinstance(start_date, date) else date.fromisoformat(str(start_date)[:10])
    ed = end_date if isinstance(end_date, date) else date.fromisoformat(str(end_date)[:10])
    days = _days(sd, ed, kind="forecast", tmax=31.0, tmin=26.0)
    loc_name = str(location or "东莞市")
    return {
        "location": {"name": loc_name, "display_name": loc_name, "latitude": 23.02, "longitude": 113.75, "timezone": "Asia/Shanghai"},
        "start_date": sd.isoformat(),
        "end_date": ed.isoformat(),
        "days": days,
        "summary": weather._summarize_days(days),
        "data_kind": "forecast",
        "data_kind_label": "未来逐日预报",
        "is_forecast": True,
        "source": {"name": "Open-Meteo", "status": "live", "message": "mock live"},
    }


def test_v12_weather_query_current_and_degrade_api(isolated_app, monkeypatch: pytest.MonkeyPatch):
    client, _ = isolated_app
    today = weather._today_cst()

    monkeypatch.setattr(
        weather,
        "_archive_segment",
        lambda conn, loc, start, end, force=False: (_days(start, end, kind="history", tmax=20, tmin=12), {"status": "live", "message": "mock archive"}),
    )
    monkeypatch.setattr(
        weather,
        "_forecast_segment",
        lambda conn, loc, start, end, force=False: (_days(start, end, kind="forecast", tmax=26, tmin=18), {"status": "live", "message": "mock forecast"}),
    )
    monkeypatch.setattr(
        weather,
        "_climate_reference_segment",
        lambda conn, loc, start, end, force=False: (_days(start, end, kind="climate_reference", tmax=24, tmin=16), {"status": "live", "message": "mock climate"}),
    )
    monkeypatch.setattr(
        weather,
        "_http_json",
        lambda url, timeout=weather.HTTP_TIMEOUT_SEC: {
            "timezone": "Asia/Shanghai",
            "current": {"temperature_2m": 22.5, "apparent_temperature": 23.0, "relative_humidity_2m": 65, "precipitation": 0.0, "weather_code": 1, "wind_speed_10m": 8.0, "time": "2026-12-18T15:00"},
            "daily": {"weather_code": [1], "temperature_2m_max": [25.0], "temperature_2m_min": [18.0]},
        },
    )

    cur = client.get("/api/v1/weather/current", params={"location": "东莞"}).json()
    assert cur["code"] == "OK"
    assert cur["data"]["current"]["temperature"] == 22.5
    assert cur["data"]["current"]["tmax"] == 25.0
    assert cur["data"]["source"]["status"] in ("live", "cached")

    past = client.get("/api/v1/weather/query", params={"location": "北京", "start_date": (today - timedelta(days=30)).isoformat(), "end_date": (today - timedelta(days=27)).isoformat()}).json()
    assert past["code"] == "OK" and past["data"]["data_kind"] == "history"
    assert len(past["data"]["days"]) == 4 and past["data"]["source"]["status"] == "live"

    near = client.get("/api/v1/weather/query", params={"location": "上海", "start_date": today.isoformat(), "end_date": (today + timedelta(days=3)).isoformat()}).json()
    assert near["code"] == "OK" and near["data"]["data_kind"] == "forecast"

    far = client.get("/api/v1/weather/query", params={"location": "广州", "start_date": (today + timedelta(days=20)).isoformat(), "end_date": (today + timedelta(days=22)).isoformat()}).json()
    assert far["code"] == "OK" and far["data"]["data_kind"] == "climate_reference"
    assert "气候" in far["data"]["data_kind_label"] or "同期" in far["data"]["data_kind_label"]
    # 非法日期跨度仍返回可读校验错误而非 500
    bad = client.get("/api/v1/weather/query", params={"location": "上海", "start_date": today.isoformat(), "end_date": (today - timedelta(days=2)).isoformat()})
    assert bad.status_code == 422

    # 外部源全部离线：远期/任意日期查询平稳降级为离线估算，绝不抛 500
    monkeypatch.setattr(weather, "_archive_segment", lambda conn, loc, start, end, force=False: ([], {"status": "offline", "message": "mock down"}))
    monkeypatch.setattr(weather, "_forecast_segment", lambda conn, loc, start, end, force=False: ([], {"status": "offline", "message": "mock down"}))
    monkeypatch.setattr(weather, "_climate_reference_segment", lambda conn, loc, start, end, force=False: ([], {"status": "offline", "message": "mock down"}))
    down = client.get("/api/v1/weather/query", params={"location": "深圳", "start_date": (today + timedelta(days=25)).isoformat(), "end_date": (today + timedelta(days=26)).isoformat()}).json()
    assert down["code"] == "OK"
    assert down["data"]["data_kind"] == "fallback_climate"
    assert down["data"]["source"]["status"] in ("degraded", "offline")
    assert len(down["data"]["days"]) == 2 and down["data"]["days"][0]["weather_label"].endswith("（离线估算）")


def test_v12_weather_factor_enters_forecast_aps_and_business_context(isolated_app, monkeypatch: pytest.MonkeyPatch):
    client, _ = isolated_app
    monkeypatch.setattr(weather, "query_weather", _fake_hot_query)

    with db_session() as conn:
        ver = str(conn.execute("SELECT active_version FROM enterprise_config WHERE id = 1").fetchone()["active_version"])
        applied = weather.apply_weather_to_forecast(conn)
        assert applied["applied"] is True
        assert applied["version"] == ver
        assert applied["source_status"] == "live"
        assert applied["affected_sku_count"] > 0
        assert applied["total_delta_qty"] > 0

        adj_n = _table_count(conn, "weather_demand_adjustments")
        assert adj_n >= 25 * 12, f"25 个在售 SKU × 12 周都应有天气修正台账，实际 {adj_n}"
        wp = conn.execute("SELECT * FROM factor_pool WHERE factor_name = ?", (weather.WEATHER_FACTOR_NAME,)).fetchone()
        assert wp is not None and int(wp["is_whitelisted"]) == 1 and str(wp["verdict"]) == "入池"
        fc_weather = conn.execute(
            "SELECT COUNT(*) c, SUM(delta_qty) s FROM factor_contributions WHERE factor_name = ?",
            (weather.WEATHER_FACTOR_NAME,),
        ).fetchone()
        assert int(fc_weather["c"]) > 0 and float(fc_weather["s"] or 0) > 0
        # 饮料在 31°C 高温下应上修；逐行核对三层闭合公式
        bev = conn.execute(
            "SELECT sku_id, week_start, delta_qty FROM factor_contributions WHERE factor_name = ? AND sku_id LIKE 'SKU-10%' ORDER BY delta_qty DESC LIMIT 1",
            (weather.WEATHER_FACTOR_NAME,),
        ).fetchone()
        assert bev is not None and float(bev["delta_qty"]) > 0
        rows = forecasting.get_three_layer_weekly_rows(conn, version=ver, factory="all")
        sample = next(r for r in rows if r["sku_id"] == bev["sku_id"] and r["week_start"] == bev["week_start"])
        assert float(sample["factor_qty"]) >= float(bev["delta_qty"]) - 0.2
        assert sample["current_qty"] == max(0.0, round(sample["baseline_qty"] + sample["factor_qty"] + sample["event_qty"], 1))
        # 不同周因子贡献不能双写翻倍：同一 SKU×周只保留一条实时天气修正
        dup = conn.execute(
            "SELECT COUNT(*) c FROM factor_contributions WHERE factor_name = ? GROUP BY sku_id, week_start HAVING COUNT(*) > 1 LIMIT 1",
            (weather.WEATHER_FACTOR_NAME,),
        ).fetchone()
        assert dup is None

        ctx = weather.get_business_context(conn, factory="all", force=True)
        assert ctx["factories"] and all(f["weekly"] for f in ctx["factories"])
        assert ctx["totals"]["total_delta_qty"] > 0
        assert ctx["category_impacts"] and any(c["delta_qty"] > 0 for c in ctx["category_impacts"])

        aps_ctx = weather.get_aps_weather_analysis(conn, factory="all", start_date="2026-12-07", horizon_days=14)
        assert aps_ctx["available"] is True
        assert aps_ctx["source_status"] == "live"
        assert aps_ctx["notes"]

    resp = client.get("/api/v1/weather/business-context", params={"factory": "all"}).json()
    assert resp["code"] == "OK"
    assert resp["data"]["totals"]["total_delta_qty"] > 0

    # APS 概览接口附带天气上下文
    aps = client.get("/api/v1/aps/overview", params={"factory": "all", "horizon_days": 14}).json()
    assert aps["code"] == "OK"
    assert "weather_context" in aps["data"]


def test_v12_weather_business_context_chunks_long_range(isolated_app, monkeypatch: pytest.MonkeyPatch):
    _client, _ = isolated_app
    calls: list[tuple[date, date]] = []

    def limited_query(conn, *, location="", start_date=None, end_date=None, factory=None, force=False):
        sd = start_date if isinstance(start_date, date) else date.fromisoformat(str(start_date)[:10])
        ed = end_date if isinstance(end_date, date) else date.fromisoformat(str(end_date)[:10])
        assert (ed - sd).days <= 30, f"query_weather 单次跨度不得超过 31 天，实际 {sd}~{ed}"
        calls.append((sd, ed))
        return _fake_hot_query(conn, location=location, start_date=sd, end_date=ed, force=force)

    monkeypatch.setattr(weather, "query_weather", limited_query)
    with db_session() as conn:
        ctx = weather.get_business_context(conn, factory="all", force=True)
        assert ctx["factories"] and all(f["weekly"] for f in ctx["factories"])
        assert ctx["weeks"] and len(calls) >= 6, "12 周区间 × 2 个工厂应按 28 天分片查询，不能被 31 天上限卡住"


def test_v12_weather_factor_degrades_offline_without_polluting_forecast(isolated_app, monkeypatch: pytest.MonkeyPatch):
    _client, _ = isolated_app

    def offline_query(conn, *, location="", start_date=None, end_date=None, factory=None, force=False):
        sd = start_date if isinstance(start_date, date) else date.fromisoformat(str(start_date)[:10])
        ed = end_date if isinstance(end_date, date) else date.fromisoformat(str(end_date)[:10])
        return {
            "location": {"name": "东莞市", "display_name": "东莞市"},
            "start_date": sd.isoformat(),
            "end_date": ed.isoformat(),
            "days": _days(sd, ed, kind="fallback_climate", tmax=30, tmin=24),
            "data_kind": "fallback_climate",
            "data_kind_label": "离线季节估算",
            "source": {"name": "Open-Meteo", "status": "offline", "message": "mock offline"},
        }

    monkeypatch.setattr(weather, "query_weather", offline_query)
    with db_session() as conn:
        ver = str(conn.execute("SELECT active_version FROM enterprise_config WHERE id = 1").fetchone()["active_version"])
        applied = weather.apply_weather_to_forecast(conn)
        assert applied["source_status"] == "degraded"
        assert applied["total_delta_qty"] == 0.0
        assert applied["affected_sku_count"] == 0
        assert _table_count(conn, "weather_demand_adjustments") >= 25 * 12
        zero = conn.execute(
            "SELECT COUNT(*) c FROM factor_contributions WHERE factor_name = ?",
            (weather.WEATHER_FACTOR_NAME,),
        ).fetchone()
        assert int(zero["c"]) == 0
        # 核心预测仍可正常读取，不被离线天气污染
        rows = forecasting.get_three_layer_weekly_rows(conn, version=ver, factory="all")
        assert len(rows) >= 26 * 12


def test_v12_intel_feed_dedupe_impact_readonly_and_offline_fallback(isolated_app, monkeypatch: pytest.MonkeyPatch):
    client, _ = isolated_app
    now = industry_intel._fmt_dt()

    def fake_rss(query: str, *, provider: str = "google") -> list[dict[str, Any]]:
        return [
            {
                "title": "台风预警：华东冷链运输大面积停运，食品到货延迟",
                "link": "https://example.com/news/a1",
                "summary_raw": "受台风影响，华东冷链线路大面积停运，乳制品与烘焙食品配送延迟。",
                "pub_date": now,
                "source_name": "测试财经",
            },
            {
                "title": "多家糖企发布调价函，白砂糖现货报价周环比上涨",
                "link": "https://example.com/news/b1",
                "summary_raw": "白砂糖现货价格连续上涨，糖果糕点企业成本承压。",
                "pub_date": now,
                "source_name": "测试原料网",
            },
            {
                "title": "多家糖企发布调价函 白砂糖现货报价周环比上涨",
                "link": "https://example.com/news/b2",
                "summary_raw": "白砂糖现货价格连续上涨，糖果糕点企业成本承压。",
                "pub_date": now,
                "source_name": "测试转载",
            },
            {
                "title": "春节年货消费趋势观察：礼盒与糖果动销分化",
                "link": "https://example.com/news/c1",
                "summary_raw": "年货节临近，礼盒、糖果、零食渠道备货节奏出现分化。",
                "pub_date": now,
                "source_name": "测试消费",
            },
        ]

    monkeypatch.setattr(industry_intel, "_fetch_rss", fake_rss)
    with db_session() as conn:
        before = _formal_snapshot(conn)
        res = industry_intel.refresh_intel(conn, force=True)
        assert res["source_status"] == "live"
        feed = industry_intel.get_feed(conn, force=False)
        # 重复刷新 / 浏览不得改写任何正式计划表
        industry_intel.refresh_intel(conn, force=True)
        industry_intel.get_feed(conn, force=False)
        after = _formal_snapshot(conn)
        assert before == after, "情报刷新或浏览绝不应触碰正式预测与排产表"

    s = feed["summary"]
    assert s["readonly"] is True and s["is_live"] is True
    assert s["red_count"] >= 1 and s["orange_count"] >= 1
    titles = [it["title"] for it in feed["items"]]
    assert sum(1 for t in titles if "白砂糖" in t) == 1, f"同源近似标题必须去重，实际 {titles}"
    red = next(it for it in feed["items"] if it["risk_level"] == "red")
    assert red["category"] == "冷链物流" and red["source_name"] and red["published_at"]
    assert red["quant_impact"].get("profit_impact_note") or red["quant_impact"].get("direction_label")
    assert red["sandbox_preset"].get("factor_type") in ("supply", "demand", "capacity", "cost", "weather", "promo")
    assert red["id"] == red["item_id"]

    api = client.get("/api/v1/intel/feed", params={"risk": "red"}).json()
    assert api["code"] == "OK" and api["data"]["items"] and all(i["risk_level"] == "red" for i in api["data"]["items"])

    # 外部源不可达：无旧缓存时回退内置离线样例，仍然只读且带红/橙提示
    def offline_rss(*_a, **_k):
        raise industry_intel.IntelFetchError("mock rss down")

    monkeypatch.setattr(industry_intel, "_fetch_rss", offline_rss)
    with db_session() as conn:
        before2 = _formal_snapshot(conn)
        fb = industry_intel.refresh_intel(conn, force=True)
        # 因为已有旧 live 缓存，应保留旧缓存并置 stale_cache
        assert fb["source_status"] == "stale_cache"
        stale_feed = industry_intel.get_feed(conn, force=False)
        assert stale_feed["summary"]["source_status"] == "stale_cache"
        assert len(stale_feed["items"]) >= 3
        assert before2 == _formal_snapshot(conn)


def test_v12_intel_offline_fallback_without_previous_cache(isolated_app, monkeypatch: pytest.MonkeyPatch):
    client, _ = isolated_app
    monkeypatch.setattr(industry_intel, "_fetch_rss", lambda *_a, **_k: (_ for _ in ()).throw(industry_intel.IntelFetchError("mock down")))
    with db_session() as conn:
        before = _formal_snapshot(conn)
    r = client.post("/api/v1/intel/refresh").json()
    assert r["code"] == "OK"
    s = r["data"]["summary"]
    assert s["source_status"] == "offline_fallback" and s["is_live"] is False
    assert s["red_count"] >= 1 and s["orange_count"] >= 1
    assert all(it["is_fallback"] for it in r["data"]["items"])
    with db_session() as conn:
        assert before == _formal_snapshot(conn)


def test_v12_basket_multisource_edit_toggle_clear_and_evaluate(isolated_app, monkeypatch: pytest.MonkeyPatch):
    client, _ = isolated_app
    now = industry_intel._fmt_dt()

    def fake_rss(query: str, *, provider: str = "google") -> list[dict[str, Any]]:
        return [
            {
                "title": "寒潮预警：未来一周华南最低温跌破 8°C，饮料动销承压",
                "link": "https://example.com/news/w1",
                "summary_raw": "寒潮南下，华南地区气温骤降，饮料与冲调消费短期承压。",
                "pub_date": now,
                "source_name": "测试气象",
            },
            {
                "title": "白砂糖价格周环比上涨，糖果糕点成本压力加大",
                "link": "https://example.com/news/w2",
                "summary_raw": "白砂糖价格上涨，糖果糕点企业原料成本承压。",
                "pub_date": now,
                "source_name": "测试原料网",
            },
        ]

    monkeypatch.setattr(industry_intel, "_fetch_rss", fake_rss)
    monkeypatch.setattr(weather, "query_weather", _fake_hot_query)

    # 预览解析
    pv = client.post("/api/v1/sandbox/basket/parse-preview", json={"raw_input": "经销商反馈年货礼盒订单比预期多30%"}).json()["data"]
    assert pv["parsed"]["factor_type"] == "demand"
    assert pv["parsed"]["params"]["pct"] == 30.0 and pv["parsed"]["params"]["categories"] == ["礼盒"]

    # 竞品抢单必须识别为负向风险
    pv2 = client.post("/api/v1/sandbox/basket/parse-preview", json={"raw_input": "竞品大促可能抢走我们10%的订单"}).json()["data"]
    assert pv2["parsed"]["factor_type"] == "demand" and pv2["parsed"]["params"]["pct"] == -10.0

    # 箱数折算
    pv3 = client.post("/api/v1/sandbox/basket/parse-preview", json={"raw_input": "经销商要追加500箱礼盒"}).json()["data"]
    assert pv3["parsed"]["params"]["pct"] > 0 and "折算" in " ".join(pv3["parsed"]["warnings"])

    # 原料采购价上涨必须识别为成本冲击，不能被当成需求上涨（如 白砂糖采购价上涨 10%）
    pv_cost = client.post("/api/v1/sandbox/basket/parse-preview", json={"raw_input": "白砂糖采购价上涨 10%"}).json()["data"]
    assert pv_cost["parsed"]["factor_type"] == "cost"
    assert pv_cost["parsed"]["params"]["cost_shock_pct"] == 10.0
    assert "糖果" in pv_cost["parsed"]["params"]["categories"]

    sb = client.post("/api/v1/sandbox/start", json={"factory": "all", "actor": "测试计划员"}).json()["data"]
    sid = sb["session_id"]
    assert sb["basket"] == [] and sb["basket_dirty"] is False

    def post_item(payload: dict[str, Any]) -> dict[str, Any]:
        r = client.post(f"/api/v1/sandbox/{sid}/basket/items", json=payload)
        assert r.status_code == 200, r.text
        return r.json()["data"]

    d1 = post_item({"raw_input": "全品类需求增长10%", "source_type": "manual"})
    assert len(d1["basket"]) == 1 and d1["basket_dirty"] is True
    it1 = d1["basket"][0]
    assert it1["id"].startswith("B-") and it1["raw_input"] == "全品类需求增长10%" and it1["enabled"] is True
    assert it1["parsed"]["factor_label"]

    d2 = post_item({"raw_input": "白砂糖涨价10%", "source_type": "manual"})
    d3 = post_item({"raw_input": "L4产线周四停机4小时", "source_type": "manual"})
    d4 = post_item({"raw_input": "礼盒内托到货延迟3天", "source_type": "manual"})
    assert len(d4["basket"]) == 4
    assert {it["parsed"]["factor_type"] for it in d4["basket"]} == {"demand", "cost", "capacity", "supply"}

    # 情报 + 天气 + 手输 批量带入
    feed = client.get("/api/v1/intel/feed", params={"force": "true"}).json()["data"]
    intel_id = feed["items"][0]["item_id"]
    imp = client.post(
        f"/api/v1/sandbox/{sid}/basket/import",
        json={
            "items": [
                {"source_type": "intel", "intel_id": intel_id},
                {"source_type": "weather", "location": "广州", "start_date": "2026-12-21", "end_date": "2026-12-27"},
                {"source_type": "manual", "raw_input": "下周降温到5度，饮料可能卖不动"},
            ]
        },
    ).json()["data"]
    assert len(imp["basket"]) == 7 and imp["added_ids"]
    intel_item = next(it for it in imp["basket"] if it["source_type"] == "intel")
    weather_item = next(it for it in imp["basket"] if it["source_type"] == "weather")
    assert intel_item["raw_input"] and intel_item["source_ref"].get("intel_id") == intel_id
    assert intel_item["parsed"]["factor_label"]
    # 情报预设文案中的点估计百分比必须与结构化参数一致（避免标签 -4.0% / 参数 -3.4% 的口径错配）
    for fi in feed["items"]:
        preset = fi.get("sandbox_preset") or {}
        fp = preset.get("params") or {}
        if preset.get("factor_type") in ("demand", "weather", "promo") and fp.get("pct") is not None:
            pct_text = f"{float(fp['pct']):+.1f}%"
            assert pct_text in str(preset.get("factor_label") or ""), (fi["title"], preset)
            assert pct_text in str(preset.get("summary") or ""), (fi["title"], preset)
    assert "天气信号" in weather_item["raw_input"] and weather_item["parsed"]["params"]["pct"] > 0

    # 编辑：改幅度 / 停用 / 删除
    up = client.put(f"/api/v1/sandbox/{sid}/basket/items/{it1['id']}", json={"params_patch": {"pct": 15}}).json()["data"]
    assert up["basket"][0]["parsed"]["params"]["pct"] == 15.0 and up["basket_dirty"] is True
    up2 = client.put(f"/api/v1/sandbox/{sid}/basket/items/{intel_item['id']}", json={"enabled": False}).json()["data"]
    assert next(it for it in up2["basket"] if it["id"] == intel_item["id"])["enabled"] is False
    rm = client.delete(f"/api/v1/sandbox/{sid}/basket/items/{weather_item['id']}").json()["data"]
    assert len(rm["basket"]) == 6 and all(it["id"] != weather_item["id"] for it in rm["basket"])

    # 当前正式库快照（隔离校验）
    with db_session() as conn:
        before = _formal_snapshot(conn)

    ev = client.post(f"/api/v1/sandbox/{sid}/basket/evaluate", json={"actor": "测试计划员"}).json()
    assert ev["code"] == "OK", ev
    data = ev["data"]
    assert data["basket_dirty"] is False and data["basket_evaluated"] is True
    cmp = data["comparison"]
    assert set(cmp.keys()) >= {"formal", "sandbox", "delta"}
    delta = cmp["delta"]
    for k in ("otd_pct", "max_line_load_pct", "kitting_delta_pct", "net_profit_delta_wan", "demand_total_qty_delta"):
        assert k in delta
    assert delta["demand_total_qty_delta"] > 0, "全品类 +15% 叠加正向需求，总需求不应反降"
    assert data["attribution"] and len(data["attribution"]) == 5  # B-05 已停用、B-06 已删除，剩 5 个启用项中可量化项
    assert data["main_drivers"] and len(data["main_drivers"]) >= 4
    assert any(o["origin"] == "basket" and o["op_type"] == "aps_regenerate" for o in data["ops"])
    assert any(o["op_type"] == "aps_sync_scenario_demand" for o in data["ops"])
    cost_attr = next(a for a in data["attribution"] if a["factor_type"] == "cost")
    assert cost_attr["gross_margin_delta_pt"] < 0
    assert data["evaluation_summary"]

    with db_session() as conn:
        after = _formal_snapshot(conn)
        assert before == after, "综合推演必须完全隔离在克隆库中，正式库零变化"
        # 关闭成本项后成本相关毛利率不应变化（在下一轮推演验证）

    # 清空篮子 → 清空 ops 与评估状态
    cl = client.delete(f"/api/v1/sandbox/{sid}/basket").json()["data"]
    assert cl["basket"] == [] and cl["basket_dirty"] is False and cl["basket_evaluated"] is False
    assert cl["ops_count"] == 0


def test_v12_basket_evaluate_commit_rollback_and_dirty_guard(isolated_app, monkeypatch: pytest.MonkeyPatch):
    client, _ = isolated_app
    monkeypatch.setattr(weather, "query_weather", _fake_hot_query)

    # 1) 纯正向因子：需求方向闭合（加量不得反变负增长）
    sb = client.post("/api/v1/sandbox/start", json={"factory": "all", "actor": "计划员"}).json()["data"]
    sid = sb["session_id"]
    client.post(f"/api/v1/sandbox/{sid}/basket/items", json={"raw_input": "全品类需求增长10%", "source_type": "manual"})
    with db_session() as conn:
        before = _formal_snapshot(conn)
    ev = client.post(f"/api/v1/sandbox/{sid}/basket/evaluate", json={"actor": "计划员"}).json()["data"]
    d = ev["comparison"]["delta"]
    assert d["demand_total_qty_delta"] > 0 and d["demand_total_pct"] > 0
    assert ev["comparison"]["sandbox"]["demand_total_qty"] > ev["comparison"]["formal"]["demand_total_qty"]
    with db_session() as conn:
        assert before == _formal_snapshot(conn)

    # 2) 推演后修改篮子但未重算 → 禁止转正
    client.post(f"/api/v1/sandbox/{sid}/basket/items", json={"raw_input": "礼盒需求增长20%", "source_type": "manual"})
    guard = client.post(f"/api/v1/sandbox/{sid}/commit", json={"actor": "计划员", "note": "未重算"})
    assert guard.status_code == 422 and "重新综合推演" in guard.text
    with db_session() as conn:
        assert before == _formal_snapshot(conn)

    # 3) 重新综合推演 → 一键转正 → 正式需求/工单更新 → 回滚还原
    ev2 = client.post(f"/api/v1/sandbox/{sid}/basket/evaluate", json={"actor": "计划员"}).json()["data"]
    assert len(ev2["attribution"]) == 2
    commit = client.post(f"/api/v1/sandbox/{sid}/commit", json={"actor": "厂长", "note": "v12 多因子落地验收"})
    assert commit.status_code == 200, commit.text
    cm = commit.json()["data"]
    assert cm["committed"] is True and cm["applied_ops_count"] >= 2
    assert cm["rollback_snapshot_id"]
    with db_session() as conn:
        after_commit = _formal_snapshot(conn)
        assert after_commit["overrides"] > before["overrides"], "转正后正式共识调整应落库"
        assert after_commit["demand_total"] > before["demand_total"]
        rb = snapshots.rollback_snapshot(conn, snapshot_id=cm["rollback_snapshot_id"], actor="审计员")
        assert rb.get("rolled_back") is True or rb.get("snapshot_id") or rb.get("ok") is True or rb
        restored = _formal_snapshot(conn)
        assert restored["overrides"] == before["overrides"]
        assert restored["work_orders"] == before["work_orders"]
        assert abs(restored["demand_total"] - before["demand_total"]) < 1.0

    # 4) 旧 /sandbox/event 三候选兼容
    legacy = client.post("/api/v1/sandbox/event", json={"event_text": "客户急单 酥心糖礼盒 500箱 下周三要", "factory": "all", "actor": "排程主管"})
    assert legacy.status_code == 200, legacy.text
    ld = legacy.json()["data"]
    assert len(ld["candidates"]) == 3
    assert len(ld["basket"]) == 1 and ld["event_meta"]["basket_mode"] == "legacy_candidates"
    assert ld["basket"][0]["raw_input"]