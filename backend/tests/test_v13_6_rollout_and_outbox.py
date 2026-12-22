"""v13.6.0 自动化测试：5 张标准主数据模板 + 脏数据预检器 + Shadow Run ROI 战报 + ERP/MES Outbox 加固。"""
from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app.db import security
from backend.app.main import app


def _client() -> TestClient:
    return TestClient(app, headers={"X-Platform-Token": security.issue_session_token("U-ADMIN", "admin", "管理层")})


def test_v136_templates_and_dirty_csv_validator() -> None:
    with _client() as client:
        r = client.get("/api/v1/rollout/templates")
        assert r.status_code == 200
        tpls = r.json()["data"]["templates"]
        assert len(tpls) == 5
        keys = [t["key"] for t in tpls]
        assert keys == ["skus", "bom", "lines_calendars", "inventory_batches", "orders_workorders"]

        # 下载每一张标准模板 CSV 并验证 UTF-8 BOM + 真实样表行
        for k in keys:
            dl = client.get(f"/api/v1/rollout/templates/{k}/download")
            assert dl.status_code == 200
            assert "text/csv" in dl.headers.get("content-type", "")
            text = dl.content.decode("utf-8-sig")
            lines = [ln for ln in text.splitlines() if ln.strip()]
            assert len(lines) >= 3

        # 用脏数据样本验证预检器能精准拦截重复主键、负数、不存在产线、孤儿 BOM、自引用、交期倒挂
        for t in tpls:
            vr = client.post(
                "/api/v1/rollout/validate-csv",
                json={"template_key": t["key"], "csv_text": t["dirty_sample_csv"]},
            )
            assert vr.status_code == 200
            vd = vr.json()["data"]
            assert vd["error_count"] >= 2, f"{t['key']} expected >=2 errors, got {vd}"
            assert vd["ready_to_import"] is False

        # 用干净标准模板 CSV 验证 100% 通过
        clean_csv = client.get("/api/v1/rollout/templates/orders_workorders/download").content.decode("utf-8-sig")
        vc = client.post(
            "/api/v1/rollout/validate-csv",
            json={"template_key": "orders_workorders", "csv_text": clean_csv},
        )
        assert vc.status_code == 200
        vcd = vc.json()["data"]
        assert vcd["error_count"] == 0
        assert vcd["ready_to_import"] is True
        assert vcd["pass_rate_pct"] == 100.0


def test_v136_shadow_run_roi_and_snapshot() -> None:
    with _client() as client:
        r = client.get("/api/v1/rollout/shadow-run-report")
        assert r.status_code == 200
        d = r.json()["data"]
        assert d["horizon_days"] == 14
        assert d["otd_gain_pct"] > 0
        assert d["changeover_saved_h"] >= 0
        assert d["protected_sales_yuan"] >= 0
        assert d["annualized_roi_yuan"] > 0
        assert len(d["comparison_rows"]) == 4
        # 严格校验口径：不得出现“毛利”或“净利”字样
        joined = str(d["comparison_rows"])
        assert "毛利" not in joined and "净利" not in joined

        snap = client.post("/api/v1/rollout/shadow-run-snapshot", json={"note": "pytest v13.6 快照"})
        assert snap.status_code == 200
        sd = snap.json()["data"]
        assert sd["snapshot"]["snapshot_code"].startswith("SR-")
        assert len(sd["snapshots"]) >= 1


def test_v136_outbox_retry_and_idempotency() -> None:
    with _client() as client:
        st = client.get("/api/v1/rollout/outbox-status")
        assert st.status_code == 200
        d = st.json()["data"]
        assert d["summary"]["total"] >= 2

        # 测试幂等键防重
        idem = client.post("/api/v1/rollout/outbox/test-idempotency")
        assert idem.status_code == 200
        id_data = idem.json()["data"]
        assert id_data["duplicate_blocked"] is True
        assert id_data["first_outbox_id"] == id_data["second_outbox_id"]

        # 若存在死信记录，验证一键重试/重放成功转为 delivered
        dead = [x for x in d["items"] if x["status"] == "dead_letter"]
        if dead:
            oid = dead[0]["outbox_id"]
            ret = client.post(f"/api/v1/rollout/outbox/{oid}/retry")
            assert ret.status_code == 200
            rd = ret.json()["data"]
            assert rd["item"]["status"] == "delivered"
            assert rd["item"]["last_http_code"] == 200
