"""Wave P4 对抗式门禁测试：多租户隔离、ERP 适配配方、动态多维层级守恒分摊、RBAC 与静态解耦。"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from backend.app.db.connection import db_session, init_db
from backend.app.db.tenant_context import resolve_tenant_sqlite_path, tenant_scope, validate_tenant_slug
from backend.app.main import app
from backend.app.services import erp_recipes, hierarchy_engine, tenant_manager

_REPO_ROOT = Path(__file__).resolve().parents[2]
_ADMIN_USER = {
    "user_id": "TEST-ADMIN",
    "username": "admin",
    "display_name": "测试管理员",
    "role": "管理层",
    "authenticated": True,
}


def test_wave_p4_tenant_isolation_and_slug_security(tmp_path: Path) -> None:
    base_db = tmp_path / "platform.db"
    init_db(base_db)

    # 非法租户标识（路径穿越、SQL 注入、保留字、大写）必须拦截
    for bad in ("../escape", "a; DROP TABLE skus", "default", "UPPER", "1bad", ""):
        with pytest.raises(ValueError):
            validate_tenant_slug(bad)

    with db_session(base_db) as conn:
        t_alpha = tenant_manager.create_tenant(conn, "plant_alpha", "阿尔法工厂", "discrete_mfg", base_db_path=base_db)
        t_beta = tenant_manager.create_tenant(conn, "plant_beta", "贝塔工厂", "process_chem", base_db_path=base_db)
        assert t_alpha["tenant_slug"] == "plant_alpha"
        assert t_beta["tenant_slug"] == "plant_beta"

    alpha_db = resolve_tenant_sqlite_path(base_db, "plant_alpha")
    beta_db = resolve_tenant_sqlite_path(base_db, "plant_beta")

    with db_session(alpha_db) as conn:
        conn.execute(
            "INSERT INTO skus (sku_id, sku_name, category, main_line, factory_code) VALUES (?, ?, ?, ?, ?)",
            ("ALPHA-SKU-001", "阿尔法伺服模组", "机电", "LINE-A", "FA"),
        )
    with db_session(beta_db) as conn:
        conn.execute(
            "INSERT INTO skus (sku_id, sku_name, category, main_line, factory_code) VALUES (?, ?, ?, ?, ?)",
            ("BETA-SKU-002", "贝塔树脂原料", "化工", "LINE-B", "FB"),
        )

    # 通过 settings.db_path + tenant_scope 验证读写完全物理隔离
    with patch("backend.app.config.get_settings") as mock_settings:
        mock_settings.return_value.db_path = base_db
        mock_settings.return_value.database_url = ""

        with tenant_scope("plant_alpha"), db_session() as conn:
            ids = {r["sku_id"] for r in conn.execute("SELECT sku_id FROM skus").fetchall()}
            assert "ALPHA-SKU-001" in ids
            assert "BETA-SKU-002" not in ids

        with tenant_scope("plant_beta"), db_session() as conn:
            ids = {r["sku_id"] for r in conn.execute("SELECT sku_id FROM skus").fetchall()}
            assert "BETA-SKU-002" in ids
            assert "ALPHA-SKU-001" not in ids

        with tenant_scope(None), db_session() as conn:
            ids = {r["sku_id"] for r in conn.execute("SELECT sku_id FROM skus").fetchall()}
            assert "ALPHA-SKU-001" not in ids
            assert "BETA-SKU-002" not in ids

    # HTTP 中间件对非法 X-Tenant-Id 返回 422
    client = TestClient(app)
    resp = client.get("/health", headers={"X-Tenant-Id": "../etc"})
    assert resp.status_code == 422


def test_wave_p4_tenant_clone_and_delete_lifecycle(tmp_path: Path) -> None:
    base_db = tmp_path / "platform.db"
    init_db(base_db)

    with db_session(base_db) as conn:
        tenant_manager.create_tenant(conn, "plant_src", "源工厂", "discrete_mfg", base_db_path=base_db)

    src_db = resolve_tenant_sqlite_path(base_db, "plant_src")
    with db_session(src_db) as conn:
        conn.execute(
            "INSERT INTO skus (sku_id, sku_name, category, main_line, factory_code) VALUES (?, ?, ?, ?, ?)",
            ("SRC-SKU-1", "源商品", "装配", "LINE-S", "FS"),
        )

    with db_session(base_db) as conn:
        cloned = tenant_manager.clone_tenant_sandbox(conn, "plant_src", "plant_src_sim", base_db_path=base_db)
        assert cloned["tenant_type"] == "sandbox"
        assert cloned["parent_tenant"] == "plant_src"

    sim_db = resolve_tenant_sqlite_path(base_db, "plant_src_sim")
    with db_session(sim_db) as conn:
        assert conn.execute("SELECT 1 FROM skus WHERE sku_id = 'SRC-SKU-1'").fetchone() is not None
        conn.execute("UPDATE skus SET sku_name = '沙盘改动' WHERE sku_id = 'SRC-SKU-1'")

    with db_session(src_db) as conn:
        row = conn.execute("SELECT sku_name FROM skus WHERE sku_id = 'SRC-SKU-1'").fetchone()
        assert row["sku_name"] == "源商品"

    with db_session(base_db) as conn:
        with pytest.raises(ValueError):
            tenant_manager.delete_tenant(conn, "default", base_db_path=base_db)
        res = tenant_manager.delete_tenant(conn, "plant_src_sim", base_db_path=base_db)
        assert res["deleted"] == "plant_src_sim"
        assert not sim_db.exists()


def test_wave_p4_erp_adapter_recipes_preview_mapping() -> None:
    recipes = erp_recipes.list_erp_recipes()
    ids = {r["recipe_id"] for r in recipes}
    assert {"kingdee_k3cloud", "yonyou_u8", "sap_s4hana"}.issubset(ids)

    kd_res = erp_recipes.preview_erp_record_mapping(
        "kingdee_k3cloud",
        "sku",
        [{"FNumber": "M01", "FName": "电机", "FRefCost": "120.5", "UNKNOWN_COL": "x"}],
    )
    assert kd_res["mapped_rows"][0]["sku_id"] == "M01"
    assert kd_res["mapped_rows"][0]["unit_cost"] == 120.5
    assert "UNKNOWN_COL" in kd_res["unmapped_source_fields"]

    yy_res = erp_recipes.preview_erp_record_mapping(
        "yonyou_u8",
        "inventory",
        [{"cInvCode": "I01", "cWhCode": "WH1", "iQuantity": "350", "cFree1": "extra"}],
    )
    assert yy_res["mapped_rows"][0]["on_hand_qty"] == 350.0
    assert "cFree1" in yy_res["unmapped_source_fields"]

    sap_res = erp_recipes.preview_erp_record_mapping(
        "sap_s4hana",
        "sales_order",
        [{"VBELN": "SO-9", "MATNR": "P01", "KWMENG": "80", "EDATU": "2027-01-10", "ZZ_NOTE": "n"}],
    )
    assert sap_res["mapped_rows"][0]["order_id"] == "SO-9"
    assert sap_res["mapped_rows"][0]["qty"] == 80.0
    assert "ZZ_NOTE" in sap_res["unmapped_source_fields"]

    outbox = erp_recipes.render_outbox_payload(
        "kingdee_k3cloud",
        "mo_release",
        {"mo_id": "MO-1", "sku_id": "M01", "plan_qty": 100, "factory_code": "F1", "due_date": "2027-01-15"},
    )
    assert outbox["payload"]["formid"] == "PRD_MO"


def test_wave_p4_hierarchy_cycle_rollup_and_disaggregation(tmp_path: Path) -> None:
    db_path = tmp_path / "hier.db"
    init_db(db_path)
    with db_session(db_path) as conn:
        hierarchy_engine.upsert_hierarchy_node(conn, {"dim": "org", "node_id": "HQ", "node_name": "总部", "weight": 1})
        hierarchy_engine.upsert_hierarchy_node(conn, {"dim": "org", "node_id": "EAST", "node_name": "华东", "parent_id": "HQ", "weight": 2})
        hierarchy_engine.upsert_hierarchy_node(conn, {"dim": "org", "node_id": "SOUTH", "node_name": "华南", "parent_id": "HQ", "weight": 1})
        hierarchy_engine.upsert_hierarchy_node(conn, {"dim": "org", "node_id": "SH", "node_name": "上海", "parent_id": "EAST", "weight": 3})
        hierarchy_engine.upsert_hierarchy_node(conn, {"dim": "org", "node_id": "HZ", "node_name": "杭州", "parent_id": "EAST", "weight": 2})
        hierarchy_engine.upsert_hierarchy_node(conn, {"dim": "org", "node_id": "SZ", "node_name": "深圳", "parent_id": "SOUTH", "weight": 1})

        # 防环检测
        with pytest.raises(ValueError, match="循环引用"):
            hierarchy_engine.upsert_hierarchy_node(conn, {"dim": "org", "node_id": "HQ", "node_name": "总部", "parent_id": "SH"})

        # 防误删非叶子节点
        with pytest.raises(ValueError, match="子节点"):
            hierarchy_engine.delete_hierarchy_node(conn, "org", "EAST")

        # 自底向上精确聚合
        rolled = hierarchy_engine.rollup_metrics(conn, "org", {"SH": 120, "HZ": 80, "SZ": 50})
        assert rolled["totals_by_node"]["EAST"] == 200.0
        assert rolled["totals_by_node"]["SOUTH"] == 50.0
        assert rolled["totals_by_node"]["HQ"] == 250.0
        assert rolled["grand_total"] == 250.0

        # 自顶向下守恒分摊（锁定 SH=300，总量 1000）
        disagg = hierarchy_engine.disaggregate_top_down(
            conn, "org", "HQ", 1000.0, mode="weight", locked_values={"SH": 300.0}
        )
        by_leaf = {x["node_id"]: x["allocated_qty"] for x in disagg["leaves"]}
        assert by_leaf["SH"] == 300.0
        assert abs(sum(by_leaf.values()) - 1000.0) < 1e-6

        # 锁定合计超出总量必须报错
        with pytest.raises(ValueError, match="超出目标总量"):
            hierarchy_engine.disaggregate_top_down(conn, "org", "HQ", 500.0, locked_values={"SH": 600.0})


def test_wave_p4_http_rbac_and_api_integration() -> None:
    client = TestClient(app)
    with patch("backend.app.api.auth_guard.resolve_request_user", return_value={"authenticated": False}):
        r1 = client.post("/api/v1/platform/tenants", json={"tenant_slug": "unauth_t", "display_name": "X"})
        assert r1.status_code in (401, 403)
        r2 = client.post("/api/v1/platform/hierarchy/org/nodes", json={"node_id": "N1", "node_name": "N1"})
        assert r2.status_code in (401, 403)

    with patch("backend.app.api.auth_guard.resolve_request_user", return_value=_ADMIN_USER):
        r_recipes = client.get("/api/v1/platform/erp-recipes")
        assert r_recipes.status_code == 200
        assert r_recipes.json()["data"]["total"] >= 3

        r_prev = client.post(
            "/api/v1/platform/erp-recipes/sap_s4hana/preview-map",
            json={"entity_type": "sku", "sample_rows": [{"MATNR": "S-1", "MAKTX": "测试品"}]},
        )
        assert r_prev.status_code == 200
        assert r_prev.json()["data"]["mapped_rows"][0]["sku_id"] == "S-1"


def test_wave_p4_zero_food_seed_imports_in_core_services() -> None:
    forbidden = "food_factory" + "_seed"
    for rel in (
        "backend/app/services/aps.py",
        "backend/app/services/aps_solver.py",
        "backend/app/services/aps_cpsat.py",
        "backend/app/services/aps_timeline_and_eta.py",
        "backend/app/services/sandbox_engine.py",
        "backend/app/services/feature_registry.py",
        "backend/app/services/aps_pegging.py",
        "backend/app/services/alt_bom.py",
        "backend/app/services/sop.py",
        "backend/app/services/shelf_life.py",
        "backend/app/services/network_cost_optimizer.py",
    ):
        text = (_REPO_ROOT / rel).read_text(encoding="utf-8")
        assert forbidden not in text, f"{rel} still references {forbidden}"


def test_wave_p4_sensitive_attr_taxonomy_isolated_per_pack() -> None:
    from backend.app.core import industry_packs

    food_kws = set(industry_packs.INDUSTRY_PACKS["fmcg_food"]["deep_clean_keywords"])
    disc_kws = set(industry_packs.INDUSTRY_PACKS["discrete_mfg"]["deep_clean_keywords"])
    chem_kws = set(industry_packs.INDUSTRY_PACKS["process_chem"]["deep_clean_keywords"])
    assert "花生" in food_kws
    for tok in ("坚果", "花生", "乳酸菌", "奶", "芝士", "蛋"):
        assert tok not in disc_kws
        assert tok not in chem_kws


def test_wave_p4_blank_tenant_has_full_p1_to_p4_schema(tmp_path: Path) -> None:
    """回归门禁：新建空白租户库必须通过迁移链自动建齐 Wave P1-P4 全套表。"""
    base_db = tmp_path / "platform.db"
    init_db(base_db)
    with db_session(base_db) as conn:
        tenant_manager.create_tenant(conn, "blank_check", "空白校验厂", "discrete_mfg", base_db_path=base_db)
    t_db = resolve_tenant_sqlite_path(base_db, "blank_check")
    with db_session(t_db) as conn:
        tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        for required in (
            "bom_outputs",
            "entity_custom_attributes",
            "attr_changeover_rules",
            "scoped_policy_rules",
            "rolling_customer_forecasts",
            "hierarchy_nodes",
        ):
            assert required in tbls, f"空白租户库缺少表 {required}"
