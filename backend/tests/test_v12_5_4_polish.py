"""v12.5.4 产品打磨与工程规范回归测试：
1. /health 真实数据库探针 + 统一 APP_VERSION
2. GZipMiddleware 大响应压缩（> 65% 压缩率）
3. 严格参数校验：倒置日期、非法日期、不存在工厂/仓库返回 422
4. S&OP 预测曲线与预警卡片无技术周编号（W+N）残留
5. 新增 7 个高频复合索引已创建
6. now_iso 固定使用 Asia/Shanghai (+08:00) 时区
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re

from fastapi.testclient import TestClient

from backend.app.config import APP_VERSION
from backend.app.db.connection import db_session, now_iso
from backend.app.main import app


client = TestClient(app)


def test_health_db_probe_and_version():
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["code"] == "OK"
    data = body["data"]
    assert data["status"] == "ok"
    assert data["db_ok"] is True
    assert data["version"] == APP_VERSION
    assert app.version == APP_VERSION


def test_gzip_compression_on_large_payload():
    r_plain = client.get(
        "/api/v1/cockpit/overview",
        params={"horizon": "1y"},
        headers={"Accept-Encoding": "identity"},
    )
    assert r_plain.status_code == 200
    plain_len = len(r_plain.content)
    assert plain_len > 2048

    r_gz = client.get(
        "/api/v1/cockpit/overview",
        params={"horizon": "1y"},
        headers={"Accept-Encoding": "gzip"},
    )
    assert r_gz.status_code == 200
    assert r_gz.headers.get("content-encoding") == "gzip"
    cl = r_gz.headers.get("content-length")
    if cl is not None:
        assert int(cl) < plain_len * 0.35


def test_strict_validation_returns_422():
    # Inverted date range
    r1 = client.get(
        "/api/v1/cockpit/overview",
        params={"start_date": "2026-12-31", "end_date": "2026-01-01"},
    )
    assert r1.status_code == 422
    assert r1.json()["code"] == "INVALID_DATE_RANGE"

    # Malformed date
    r2 = client.get(
        "/api/v1/demand/consensus",
        params={"start_date": "2026-99-99", "end_date": "2026-12-31"},
    )
    assert r2.status_code == 422
    assert r2.json()["code"] == "INVALID_DATE_FORMAT"

    # Nonexistent factory
    r3 = client.get("/api/v1/cockpit/overview", params={"factory": "FAKE_FAC_999"})
    assert r3.status_code == 422
    assert r3.json()["code"] == "INVALID_FACTORY"

    # Nonexistent warehouse
    r4 = client.get("/api/v1/sop/health", params={"warehouse": "FAKE_WH_999"})
    assert r4.status_code == 422
    assert r4.json()["code"] == "INVALID_WAREHOUSE"


def test_sop_health_v3_no_w_plus_n_labels():
    r = client.get("/api/v1/sop/health")
    assert r.status_code == 200
    data = r.json()["data"]
    w_plus_re = re.compile(r"\bW\+\d+\b")
    for alert in data.get("alerts", []):
        assert not w_plus_re.search(str(alert.get("crossing_label") or ""))
        for pt in alert.get("projection_8w", []):
            assert not w_plus_re.search(str(pt.get("week") or ""))


def test_composite_indexes_created():
    expected = {
        "ix_sales_history_cat_wk",
        "ix_forecast_baseline_ver_cat_wk",
        "ix_work_orders_fac_line_due",
        "ix_active_aps_fac_line_start",
        "ix_sales_orders_sku_due_status",
        "ix_audit_logs_time",
        "ix_audit_logs_action_time",
    }
    with db_session() as conn:
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
        existing = {str(r["name"]) for r in rows}
    missing = expected - existing
    assert not missing, f"Missing indexes: {missing}"


def test_now_iso_explicit_shanghai_timezone():
    ts = now_iso()
    parsed = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")
    expected_cn = datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None)
    assert abs((expected_cn - parsed).total_seconds()) < 10
