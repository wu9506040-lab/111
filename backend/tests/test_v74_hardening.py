"""V7.4 生产级接入与安全收口验收：脏数据隔离/幂等、主数据导入、外键与单位、画像/生单/对账幂等、SSRF 与参数上下限。"""

from __future__ import annotations

import io
import re

from backend.app.db.connection import db_session


def _hdr(client):
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "123456"})
    token = (resp.json().get("data") or {}).get("token")
    assert token, f"管理员密码登录未返回 token: {resp.status_code} {resp.text}"
    return {"X-Platform-Token": token}


MIXED_CSV = (
    "sku_id,week_start,actual_qty,channel\n"
    "SKU-1001,2026-12-07,800,商超\n"
    "SKU-1001,2026-12-07,800,商超\n"
    "SKU-1002,2026-12-07,-500,电商\n"
    "SKU-1003,2026-12-07,999999,商超\n"
    "SKU-FAKE-999,2026-12-07,100,电商\n"
    "SKU-1004,bad-date,100,商超\n"
    "SKU-1005,2026-12-07,300,商超\n"
)


def _count(conn, table: str) -> int:
    return int(conn.execute(f"SELECT COUNT(*) AS c FROM {table}").fetchone()["c"])


def test_v74_ops_upload_validate_quarantine_idempotent_and_uncensored(isolated_app):
    client, db_file = isolated_app
    hdr = _hdr(client)
    with db_session(db_file) as conn:
        before = _count(conn, "sales_history")

    body = MIXED_CSV.encode("utf-8")
    r1 = client.post("/api/v1/ops/import/upload", files={"file": ("mixed_erp.csv", io.BytesIO(body), "text/csv")}, headers=hdr)
    assert r1.status_code == 200, r1.text
    d1 = r1.json()["data"]
    assert d1["total_rows"] == 7
    assert d1["inserted_rows"] == 2 and d1["updated_rows"] == 0
    assert d1["quarantined_rows"] == 5
    assert d1["cleaning_summary"]["negative_qty"] == 1
    assert d1["cleaning_summary"]["extreme_spike"] == 1
    assert d1["cleaning_summary"]["unknown_sku"] == 1
    assert d1["cleaning_summary"]["invalid_date"] == 1
    assert d1["cleaning_summary"]["duplicate_row"] == 1
    assert d1["uncensored_written"] == 2

    with db_session(db_file) as conn:
        assert _count(conn, "sales_history") == before + 2
        rows = {
            r["sku_id"]: dict(r)
            for r in conn.execute(
                "SELECT sku_id, actual_qty, quality_flag, uncensored_qty, is_duplicate FROM sales_history WHERE week_start='2026-12-07' AND sku_id IN ('SKU-1001','SKU-1005')"
            ).fetchall()
        }
        assert rows["SKU-1001"]["actual_qty"] == 800.0 and rows["SKU-1001"]["quality_flag"] == "正常"
        assert rows["SKU-1005"]["actual_qty"] == 300.0
        assert rows["SKU-1001"]["uncensored_qty"] is not None and rows["SKU-1005"]["uncensored_qty"] is not None
        null_unc = conn.execute("SELECT COUNT(*) AS c FROM sales_history WHERE uncensored_qty IS NULL").fetchone()["c"]
        assert null_unc == 0, "缺货还原需求值必须全表落库非空"
        q_items = conn.execute("SELECT item_id, issue FROM gov_quarantine WHERE source_system='ERP/CSV上传'").fetchall()
        assert len(q_items) >= 5
        q_count_first = len(q_items)

    # 同一文件连续第二次上传：零新增、零翻倍、隔离记录幂等稳定
    r2 = client.post("/api/v1/ops/import/upload", files={"file": ("mixed_erp.csv", io.BytesIO(body), "text/csv")}, headers=hdr)
    assert r2.status_code == 200, r2.text
    d2 = r2.json()["data"]
    assert d2["inserted_rows"] == 0 and d2["updated_rows"] == 2
    with db_session(db_file) as conn:
        assert _count(conn, "sales_history") == before + 2
        assert _count(conn, "gov_quarantine") >= q_count_first
        assert conn.execute("SELECT COUNT(*) AS c FROM gov_quarantine WHERE source_system='ERP/CSV上传'").fetchone()["c"] == q_count_first


def test_v74_ingestion_english_columns_master_data_and_idempotency(isolated_app):
    client, db_file = isolated_app
    hdr = _hdr(client)
    body = MIXED_CSV.encode("utf-8")
    with db_session(db_file) as conn:
        before = _count(conn, "sales_history")

    p1 = client.post("/api/v1/ingestion/preview", files={"file": ("mixed_erp.csv", io.BytesIO(body), "text/csv")}, headers=hdr).json()["data"]
    assert p1["detected_table"] == "sales_history"
    assert any(c["target_field"] == "actual_qty" for c in p1["auto_mapped"])
    assert p1["row_stats"]["anomaly_rows"] >= 4
    c1 = client.post("/api/v1/ingestion/commit", json={"job_id": p1["job_id"], "save_recipe": True}, headers=hdr).json()["data"]
    assert c1["inserted_rows"] + c1["updated_rows"] == 2
    assert c1["quarantined_rows"] >= 5
    with db_session(db_file) as conn:
        after1 = _count(conn, "sales_history")
        assert after1 == before + 2

    # 第二次预览+提交同一文件（命中配方）：不新增任何行
    p2 = client.post("/api/v1/ingestion/preview", files={"file": ("mixed_erp.csv", io.BytesIO(body), "text/csv")}, headers=hdr).json()["data"]
    assert p2["recipe_matched"] is True
    c2 = client.post("/api/v1/ingestion/commit", json={"job_id": p2["job_id"], "save_recipe": True}, headers=hdr).json()["data"]
    assert c2["inserted_rows"] == 0 and c2["updated_rows"] == 2
    with db_session(db_file) as conn:
        assert _count(conn, "sales_history") == after1

    # SKU 主数据统一导入：非法工厂 F1 行被隔离，合法行入库且不产生悬空外键
    sku_csv = (
        "sku_id,sku_name,category,main_line,factory_code,main_channel,unit,status\n"
        "SKU-NEW-01,新品曲奇 200g,糕点,L2,DG,商超,箱,在售\n"
        "SKU-NEW-02,脏工厂糕点,糕点,L2,F1,商超,件,在售\n"
    ).encode("utf-8")
    sp = client.post("/api/v1/ingestion/preview", files={"file": ("sku_master.csv", io.BytesIO(sku_csv), "text/csv")}, headers=hdr).json()["data"]
    assert sp["detected_table"] == "skus"
    sc = client.post("/api/v1/ingestion/commit", json={"job_id": sp["job_id"], "save_recipe": True}, headers=hdr).json()["data"]
    assert sc["inserted_rows"] + sc["updated_rows"] == 1
    assert sc["quarantined_rows"] == 1 and sc["validation_summary"].get("invalid_factory") == 1
    with db_session(db_file) as conn:
        assert conn.execute("SELECT COUNT(*) AS c FROM skus WHERE sku_id='SKU-NEW-01'").fetchone()["c"] == 1
        assert conn.execute("SELECT COUNT(*) AS c FROM skus WHERE sku_id='SKU-NEW-02'").fetchone()["c"] == 0
        assert conn.execute("SELECT COUNT(*) AS c FROM skus WHERE factory_code NOT IN (SELECT factory_code FROM factories)").fetchone()["c"] == 0
        assert conn.execute("SELECT unit FROM skus WHERE sku_id='SKU-NEW-01'").fetchone()["unit"] == "箱"

    # 分仓库存与原料库存统一导入：未知 SKU / 负库存隔离，合法行 Upsert
    wh_csv = (
        "sku_id,warehouse_code,on_hand,in_transit,safety_stock,min_shelf_life_days,total_shelf_life_days\n"
        "SKU-1001,WH-DG,500,20,80,120,180\n"
        "SKU-FAKE-999,WH-DG,10,0,0,120,180\n"
    ).encode("utf-8")
    wp = client.post("/api/v1/ingestion/preview", files={"file": ("wh_stock.csv", io.BytesIO(wh_csv), "text/csv")}, headers=hdr).json()["data"]
    assert wp["detected_table"] == "warehouse_sku_stock"
    wc = client.post("/api/v1/ingestion/commit", json={"job_id": wp["job_id"], "save_recipe": True}, headers=hdr).json()["data"]
    assert wc["updated_rows"] + wc["inserted_rows"] == 1 and wc["quarantined_rows"] == 1

    mat_csv = (
        "material_id,material_name,unit,on_hand,safety_stock,eta_date,lead_time_days,supplier\n"
        "M-990,测试原料 A,kg,1200,200,2026-12-20,5,测试供应商\n"
        "M-991,负库存原料,kg,-8,0,2026-12-20,5,测试供应商\n"
    ).encode("utf-8")
    mp = client.post("/api/v1/ingestion/preview", files={"file": ("mat_stock.csv", io.BytesIO(mat_csv), "text/csv")}, headers=hdr).json()["data"]
    assert mp["detected_table"] == "material_inventory"
    mc = client.post("/api/v1/ingestion/commit", json={"job_id": mp["job_id"], "save_recipe": True}, headers=hdr).json()["data"]
    assert mc["updated_rows"] + mc["inserted_rows"] == 1 and mc["quarantined_rows"] == 1
    with db_session(db_file) as conn:
        assert conn.execute("SELECT on_hand FROM material_inventory WHERE material_id='M-990'").fetchone()["on_hand"] == 1200.0
        assert conn.execute("SELECT COUNT(*) AS c FROM material_inventory WHERE material_id='M-991'").fetchone()["c"] == 0

    # BOM 与工单统一导入：未知 SKU 隔离，合法行外键闭合（工单工厂继承产线真实工厂，不写 F1）
    bom_csv = (
        "sku_id,material_id,material_name,unit,qty_per_unit\n"
        "SKU-1001,M-990,测试原料 A,kg,0.25\n"
        "SKU-FAKE-999,M-990,测试原料 A,kg,0.3\n"
    ).encode("utf-8")
    bp = client.post("/api/v1/ingestion/preview", files={"file": ("bom.csv", io.BytesIO(bom_csv), "text/csv")}, headers=hdr).json()["data"]
    assert bp["detected_table"] == "bom_items"
    bc = client.post("/api/v1/ingestion/commit", json={"job_id": bp["job_id"], "save_recipe": True}, headers=hdr).json()["data"]
    assert bc["inserted_rows"] + bc["updated_rows"] == 1 and bc["quarantined_rows"] == 1

    wo_csv = (
        "mo_id,sku_id,plan_qty,due_date,line_code\n"
        "MO-V74-001,SKU-1001,500,2026-12-20,L1\n"
        "MO-V74-002,SKU-FAKE-999,100,2026-12-20,L1\n"
    ).encode("utf-8")
    op = client.post("/api/v1/ingestion/preview", files={"file": ("wo.csv", io.BytesIO(wo_csv), "text/csv")}, headers=hdr).json()["data"]
    assert op["detected_table"] == "work_orders"
    oc = client.post("/api/v1/ingestion/commit", json={"job_id": op["job_id"], "save_recipe": True}, headers=hdr).json()["data"]
    assert oc["inserted_rows"] + oc["updated_rows"] == 1 and oc["quarantined_rows"] == 1
    with db_session(db_file) as conn:
        assert conn.execute("SELECT factory_code FROM work_orders WHERE mo_id='MO-V74-001'").fetchone()["factory_code"] == "DG"
        assert conn.execute("SELECT COUNT(*) AS c FROM work_orders WHERE mo_id='MO-V74-002'").fetchone()["c"] == 0


def test_v74_pipeline_idempotency_profiles_workorders_reconciliation(isolated_app):
    client, db_file = isolated_app
    hdr = _hdr(client)

    # 1) 画像生成连续两次：记录数恒定等于全量 SKU 数，不翻倍
    with db_session(db_file) as conn:
        sku_total = _count(conn, "skus")
        assert sku_total >= 26
        assert _count(conn, "sku_profiles") == sku_total
    r1 = client.post("/api/v1/profiles/generate", headers=hdr).json()["data"]
    r2 = client.post("/api/v1/profiles/generate", headers=hdr).json()["data"]
    assert r1["generated_profiles"] == sku_total and r2["generated_profiles"] == sku_total
    with db_session(db_file) as conn:
        assert _count(conn, "sku_profiles") == sku_total
        assert conn.execute("SELECT COUNT(DISTINCT sku_id) AS c FROM sku_profiles").fetchone()["c"] == sku_total
        vers = conn.execute("SELECT profile_version FROM sku_profiles WHERE sku_id='SKU-1001'").fetchall()
        assert len(vers) == 1 and int(vers[0]["profile_version"]) >= 3

    # 2) 净需求生单连续两次：pending_work_orders 与 work_orders 记录数稳定
    client.post("/api/v1/demand/generate-work-orders", json={"factory": "all", "safety_stock_days": 7, "transit_lead_days": 2}, headers=hdr)
    with db_session(db_file) as conn:
        w1 = _count(conn, "work_orders")
        p1 = _count(conn, "pending_work_orders")
    client.post("/api/v1/demand/generate-work-orders", json={"factory": "all", "safety_stock_days": 7, "transit_lead_days": 2}, headers=hdr)
    with db_session(db_file) as conn:
        assert _count(conn, "work_orders") == w1
        assert _count(conn, "pending_work_orders") == p1

    # 3) 账实对账连续两次：首次落库当日快照，之后幂等不翻倍（V9 不再预种假历史）
    a = client.post("/api/v1/governance/reconciliation/run", headers=hdr)
    with db_session(db_file) as conn:
        r_before = _count(conn, "gov_recon_daily")
    assert r_before == 1
    b = client.post("/api/v1/governance/reconciliation/run", headers=hdr)
    assert a.status_code == 200 and b.status_code == 200
    with db_session(db_file) as conn:
        assert _count(conn, "gov_recon_daily") == r_before == 1


def test_v74_factory_fk_units_and_uncensored_clean(isolated_app):
    client, db_file = isolated_app
    hdr = _hdr(client)

    # 注入 F1 脏数据后走幂等收口：自动映射到真实工厂，分厂筛选严格闭合
    with db_session(db_file) as conn:
        conn.execute("UPDATE work_orders SET factory_code='F1' WHERE mo_id=(SELECT mo_id FROM work_orders WHERE line_code='L1' ORDER BY mo_id LIMIT 1)")
        conn.execute("UPDATE line_weekly_calendar SET factory_code='F1' WHERE line_code='L1'")
        from backend.app.services import data_foundation

        fixed = data_foundation.ensure_v74_integrity(conn)
        assert fixed["factory_fixed"].get("work_orders") == 1
        assert fixed["factory_fixed"].get("line_weekly_calendar", 0) >= 1
        bad = 0
        for t in ("work_orders", "line_weekly_calendar", "skus", "production_lines"):
            bad += conn.execute(f"SELECT COUNT(*) AS c FROM {t} WHERE factory_code NOT IN (SELECT factory_code FROM factories)").fetchone()["c"]
        assert bad == 0
        assert _count(conn, "sales_history") > 0
        assert conn.execute("SELECT COUNT(*) AS c FROM sales_history WHERE uncensored_qty IS NULL").fetchone()["c"] == 0

    all_ov = client.get("/api/v1/aps/overview?factory=all&horizon_days=14", headers=hdr).json()["data"]
    dg_ov = client.get("/api/v1/aps/overview?factory=DG&horizon_days=14", headers=hdr).json()["data"]
    fs_ov = client.get("/api/v1/aps/overview?factory=FS&horizon_days=14", headers=hdr).json()["data"]
    n_all = len(all_ov["active_plan"]["items"])
    sz_ov = client.get("/api/v1/aps/overview?factory=SZ&horizon_days=14", headers=hdr).json()["data"]
    n_sum = len(dg_ov["active_plan"]["items"]) + len(fs_ov["active_plan"]["items"]) + len(sz_ov["active_plan"]["items"])
    assert n_all == n_sum and n_all > 0, f"分厂筛选漏单: all={n_all} dg+fs+sz={n_sum}"

    # 全库底表无「数字+件」残留，活动 E17 与 BOM 备注均为「箱」
    with db_session(db_file) as conn:
        pat = re.compile(r"\d[\d,.]*\s*件")
        hits = []
        for t in [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]:
            for c in conn.execute(f"PRAGMA table_info({t})").fetchall():
                col = c[1]
                try:
                    for (v,) in conn.execute(f"SELECT {col} FROM {t} WHERE CAST({col} AS TEXT) LIKE '%件%'"):
                        if v and pat.search(str(v)):
                            hits.append((t, col, str(v)[:60]))
                except Exception:
                    continue
        assert hits == [], f"底表仍残留件单位: {hits[:5]}"
        e17 = conn.execute("SELECT reason FROM demand_events WHERE event_id='E17'").fetchone()["reason"]
        assert "200 箱" in e17 and "件" not in e17
        assert conn.execute("SELECT COUNT(*) AS c FROM bom_items WHERE notes LIKE '%件%'").fetchone()["c"] == 0


def test_v74_connectors_ssrf_auth_encryption_and_param_bounds(isolated_app):
    client, db_file = isolated_app
    hdr = _hdr(client)

    bad_urls = [
        "http://169.254.169.254/latest/meta-data",
        "http://127.0.0.1:8000/health",
        "http://localhost/admin",
        "http://10.0.0.8/api",
        "http://192.168.1.10/api",
        "http://[::1]/api",
        "http://metadata.google.internal/computeMetadata/v1",
        "ftp://erp.example.com/sync",
        "http://2130706433/x",
    ]
    for idx, url in enumerate(bad_urls):
        resp = client.post(
            "/api/v1/connectors",
            json={"name": f"SSRF-{idx}", "endpoint_url": url, "auth_header": "sk-x", "target_table": "procurement_requisitions"},
            headers=hdr,
        )
        assert resp.status_code == 422, f"SSRF URL 未被拦截: {url} -> {resp.status_code} {resp.text}"

    good = client.post(
        "/api/v1/connectors",
        json={
            "name": "合法ERP连接器",
            "system_type": "金蝶ERP",
            "direction": "push",
            "endpoint_url": "https://erp.example.com/sync",
            "auth_header": "sk-secret-token-v74",
            "target_table": "procurement_requisitions",
        },
        headers=hdr,
    )
    assert good.status_code == 200, good.text
    created = good.json()["data"]
    assert created["has_auth"] is True
    assert created.get("auth_header_masked")
    assert "auth_header_enc" not in created
    assert "sk-secret-token-v74" not in good.text
    with db_session(db_file) as conn:
        row = conn.execute("SELECT auth_header_enc FROM external_connectors WHERE connector_id=?", (created["connector_id"],)).fetchone()
        stored = str(row["auth_header_enc"] or "")
        assert stored.startswith("enc:v1:") and "sk-secret-token-v74" not in stored
        from backend.app.db import security

        assert security.decrypt_secret(stored) == "sk-secret-token-v74"

    # 超范围业务参数：100 亿箱 MOQ / 超大库容天数 / 负保底天数一律 422 拦截
    r_moq = client.put("/api/v1/sop/workbench/params/SKU-1001", json={"moq_qty": 10000000000}, headers=hdr)
    assert r_moq.status_code == 422, r_moq.text
    r_days = client.put("/api/v1/sop/workbench/params/SKU-1001", json={"max_stock_days": 99999}, headers=hdr)
    assert r_days.status_code == 422, r_days.text
    r_floor = client.put("/api/v1/sop/workbench/params/SKU-1001", json={"transfer_floor_days": -3}, headers=hdr)
    assert r_floor.status_code == 422, r_floor.text
    ok_resp = client.put(
        "/api/v1/sop/workbench/params/SKU-1001",
        json={"reorder_mode": "rop_qty", "moq_qty": 200, "max_stock_days": 30, "transfer_floor_days": 12},
        headers=hdr,
    )
    assert ok_resp.status_code == 200, ok_resp.text
    # 安全库存同样设上限
    r_ss = client.put(
        "/api/v1/sop/safety-stock",
        json={"sku_id": "SKU-1001", "warehouse_code": "WH-DG", "safety_stock_qty": 50000000},
        headers=hdr,
    )
    assert r_ss.status_code in (400, 422), r_ss.text
