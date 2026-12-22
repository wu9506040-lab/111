"""v12.4 数据与财务口径安全加固 + 审验问题清零对抗性测试套件。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.db import security
from backend.app.db.connection import db_session, init_db
from backend.app.main import app
from backend.app.services import alt_bom, event_basket, finance_math, ingestion, sandbox_engine, shelf_life


def _boot_db(tmp_path: Path, monkeypatch) -> TestClient:
    from backend.app.db import connection as conn_mod

    db_file = tmp_path / "v12_4_audit.db"
    monkeypatch.setenv("SMART_MFG_DB", str(db_file))
    if hasattr(conn_mod, "DB_PATH"):
        monkeypatch.setattr(conn_mod, "DB_PATH", db_file)
    init_db()
    return TestClient(app, headers={"X-Platform-Token": security.issue_session_token("U-ADMIN", "admin", "管理层")})


def test_v12_4_strict_number_parsing_no_truncation_or_zero_loss() -> None:
    """严禁把 '1.2万箱' 截断成 1.2、把 '1.5e4' 截断成 1.5、把外币或未知单位静默入库。"""
    v1, e1, n1 = finance_math.parse_strict_number("1.2万箱")
    assert e1 is None and v1 == 12000.0 and n1 is not None

    v2, e2, _ = finance_math.parse_strict_number("1.5e4")
    assert e2 is None and v2 == 15000.0

    v3, e3, _ = finance_math.parse_strict_number("¥120.5")
    assert e3 is None and v3 == 120.5

    v4, e4, _ = finance_math.parse_strict_number("36.5%", allow_percent=True, percent_as_ratio=True)
    assert e4 is None and abs(v4 - 0.365) < 1e-6

    # 外币、未求值公式、未配置换算的重量/个单位必须拦截
    _, err_usd, _ = finance_math.parse_strict_number("$120")
    assert err_usd is not None and "外币" in err_usd

    _, err_ton, _ = finance_math.parse_strict_number("50吨")
    assert err_ton is not None

    _, err_formula, _ = finance_math.parse_strict_number("=SUM(A1:A10)")
    assert err_formula is not None and "公式" in err_formula


def test_v12_4_never_turn_loss_into_profit_or_fabricate_price(tmp_path: Path, monkeypatch) -> None:
    """绝不把亏损算成盈利、绝不给 0 元赠品或未定价 SKU 捏造 ¥45/36% 利润。"""
    _boot_db(tmp_path, monkeypatch)

    # 1. 亏损商品（成本 > 售价）必须输出真实负毛利
    loss_ec = finance_math.resolve_sku_economics(unit_price=100.0, unit_cost=120.0, gross_margin=0.36)
    assert loss_ec["is_loss_making"] is True
    assert loss_ec["unit_profit"] == -20.0
    assert loss_ec["gross_margin"] == -0.2

    # 2. 0 元赠品（有成本无收入）必须为负利润
    freebie_ec = finance_math.resolve_sku_economics(unit_price=0.0, unit_cost=15.0)
    assert freebie_ec["is_loss_making"] is True
    assert freebie_ec["unit_profit"] == -15.0

    # 3. 未维护财务主数据（单价=0，成本=0）绝不捏造 ¥45 / 36%
    unpriced_ec = finance_math.resolve_sku_economics(unit_price=0.0, unit_cost=0.0, gross_margin=0.0)
    assert unpriced_ec["is_unpriced"] is True
    assert unpriced_ec["unit_profit"] == 0.0
    assert unpriced_ec["unit_price"] == 0.0

    # 4. 沙箱成本冲击：成本暴涨导致亏损时，gross_margin 必须为负，严禁 max(0.02, ...)
    with db_session() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO skus (sku_id, sku_name, category, main_line, factory_code, unit_price, unit_cost, gross_margin, status) "
            "VALUES ('SKU-LOSS-TEST', '亏损测试品', '糖果', 'L1', 'DG', 50.0, 48.0, 0.04, '在售')"
        )
        sandbox_engine._apply_cost_shock(conn, {"cost_shock_pct": 80.0, "categories": ["糖果"]})
        row = conn.execute("SELECT unit_cost, gross_margin FROM skus WHERE sku_id = 'SKU-LOSS-TEST'").fetchone()
        assert float(row["unit_cost"]) > 50.0
        assert float(row["gross_margin"]) < 0.0, f"亏损被错误保底为正毛利: {row['gross_margin']}"


def test_v12_4_ingestion_unit_guard_reconciliation_and_rollback(tmp_path: Path, monkeypatch) -> None:
    """验证 SKU 导入单位防呆（拒绝把'个'直接当'箱'）、财务字段入库、对账单生成与一键回滚。"""
    client = _boot_db(tmp_path, monkeypatch)

    csv_content = (
        "SKU编码,商品名称,品类,主产线,工厂编码,单位,单价,成本\n"
        "SKU-REAL-01,实测亏损糖果,糖果,L1,DG,箱,¥50,¥60\n"
        "SKU-BAD-UNIT,无箱规个装商品,糖果,L1,DG,个,¥10,¥6\n"
    ).encode("utf-8-sig")

    with db_session() as conn:
        before_cnt = int(conn.execute("SELECT COUNT(*) c FROM skus").fetchone()["c"])
        prev = ingestion.preview_heterogeneous_file(conn, filename="skus_test.csv", content=csv_content)
        rec = prev.get("reconciliation_summary") or {}
        assert rec.get("negative_margin_count", 0) >= 1
        assert any("非箱单位" in w for w in (rec.get("warnings") or []))

        job_id = prev["job_id"]
        commit_res = ingestion.commit_ingestion_job(conn, job_id=job_id, target_table="skus")
        assert commit_res["inserted_rows"] == 1
        assert commit_res["quarantined_rows"] == 1

        # 确认亏损商品真实负毛利入库，且无箱规'个'单位被拦截未入库
        r_ok = conn.execute("SELECT unit_price, unit_cost, gross_margin FROM skus WHERE sku_id = 'SKU-REAL-01'").fetchone()
        assert r_ok is not None
        assert float(r_ok["unit_price"]) == 50.0
        assert float(r_ok["unit_cost"]) == 60.0
        assert float(r_ok["gross_margin"]) == -0.2
        assert conn.execute("SELECT 1 FROM skus WHERE sku_id = 'SKU-BAD-UNIT'").fetchone() is None

    # 通过 API 一键回滚并验证恢复至导入前行数
    rb = client.post(f"/api/v1/ingestion/jobs/{job_id}/rollback")
    assert rb.status_code == 200
    assert rb.json()["data"]["rolled_back"] is True
    with db_session() as conn:
        after_rb_cnt = int(conn.execute("SELECT COUNT(*) c FROM skus").fetchone()["c"])
        assert after_rb_cnt == before_cnt
        assert conn.execute("SELECT 1 FROM skus WHERE sku_id = 'SKU-REAL-01'").fetchone() is None


def test_v12_4_alt_bom_idempotent_factory_isolation_and_beijing_time(tmp_path: Path, monkeypatch) -> None:
    """验证替代料解锁重复提交幂等、分厂过滤零穿透、审批时间为北京时间。"""
    client = _boot_db(tmp_path, monkeypatch)
    with db_session() as conn:
        alt_bom._ensure_alt_bom_table(conn)
        conn.execute("DELETE FROM alt_bom_approvals WHERE mo_id = 'MO-2612-006'")

    r1 = client.post(
        "/api/v1/aps/alt-bom/apply",
        json={"mo_id": "MO-2612-006", "primary_material_id": "M-003", "actor": "张厂长"},
    )
    assert r1.status_code == 200
    d1 = r1.json()["data"]
    assert d1["unlocked"] is True and d1["already_applied"] is False

    # 校验北京时间（与 UTC+8 偏差 <= 120 秒）
    bj_now = datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None)
    ts = datetime.strptime(d1["applied_at"], "%Y-%m-%d %H:%M:%S")
    assert abs((bj_now - ts).total_seconds()) <= 120

    # 重复提交必须幂等，不写入第二条记录
    r2 = client.post(
        "/api/v1/aps/alt-bom/apply",
        json={"mo_id": "MO-2612-006", "primary_material_id": "M-003", "actor": "审计员"},
    )
    assert r2.status_code == 200
    assert r2.json()["data"]["already_applied"] is True

    with db_session() as conn:
        cnt = int(conn.execute("SELECT COUNT(*) c FROM alt_bom_approvals WHERE mo_id = 'MO-2612-006'").fetchone()["c"])
        assert cnt == 1
        mo_fac = str(conn.execute("SELECT factory_code FROM work_orders WHERE mo_id = 'MO-2612-006'").fetchone()["factory_code"])

    other_fac = "FS" if mo_fac != "FS" else "DG"
    r_other = client.get(f"/api/v1/aps/food-economics?factory={other_fac}")
    assert r_other.status_code == 200
    other_approvals = r_other.json()["data"]["alt_bom"]["applied_approvals"]
    assert all(a["mo_id"] != "MO-2612-006" for a in other_approvals)


def test_v12_4_shelf_life_no_truncation_exact_reconciliation(tmp_path: Path, monkeypatch) -> None:
    """验证效期拦截明细列表全量返回，明细箱数加总 100% 等于顶部汇总（不再截断为 15 条）。"""
    _boot_db(tmp_path, monkeypatch)
    with db_session() as conn:
        board = shelf_life.build_expiry_clearance_board(conn, factory="all")
    summary = board["summary"]
    items = board["items"]
    assert len(items) == summary["at_risk_sku_count"]
    assert len(items) >= 18
    assert round(sum(float(x["at_risk_expiry_qty"]) for x in items), 0) == summary["at_risk_expiry_qty"]


def test_v12_4_chinese_percent_negative_and_positive_parsing(tmp_path: Path, monkeypatch) -> None:
    """验证 '跌百分之二十' 与 '饮料估计涨25%' 均能准确识别正负方向。"""
    _boot_db(tmp_path, monkeypatch)
    assert event_basket._extract_pct("饮料可能跌百分之二十") == -20.0
    with db_session() as conn:
        r_pos = event_basket.parse_manual_input(conn, "下周气温飙升，饮料估计涨25%", factory="all")
        params_pos = r_pos.get("params") or {}
        assert float(params_pos.get("pct") or 0) == 25.0
