"""Wave P3 + 5 大硬编码清零门禁测试（6 组验证）。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from backend.app.db.migrations import ensure_v15_5_platform_extensibility_schema
from backend.app.main import app
from backend.app.services import platform_config_engine, udf_schema

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_mem_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE system_kv (k TEXT PRIMARY KEY, val TEXT, updated_at TEXT DEFAULT '');
        CREATE TABLE planning_policies (policy_key TEXT PRIMARY KEY, payload_json TEXT DEFAULT '{}', updated_at TEXT DEFAULT '');
        CREATE TABLE audit_logs (id INTEGER PRIMARY KEY AUTOINCREMENT, logged_at TEXT, actor TEXT, action_type TEXT, target_obj TEXT, before_val TEXT, after_val TEXT, approval_status TEXT, notes TEXT);
        CREATE TABLE sales_orders (order_id TEXT PRIMARY KEY, sku_id TEXT, due_date TEXT, qty REAL, status TEXT);
        """
    )
    ensure_v15_5_platform_extensibility_schema(conn)
    return conn


def test_case_1_three_layer_inheritance_and_pack_switch_diff():
    conn = _make_mem_db()
    conn.execute("INSERT INTO system_kv (k, val) VALUES ('v126_active_industry_pack', '\"fmcg_food\"')")
    conn.execute("INSERT INTO system_kv (k, val) VALUES ('p3_tenant_config_overrides', ?)", (json.dumps({"freeze_days": 5, "base_uom": "托"}),))
    eff = platform_config_engine.resolve_effective_config(conn)
    assert eff["active_pack_id"] == "fmcg_food"
    assert eff["entries"]["freeze_days"]["provenance"] == "tenant" and eff["entries"]["freeze_days"]["value"] == 5
    assert eff["entries"]["base_uom"]["provenance"] == "tenant" and eff["entries"]["base_uom"]["value"] == "托"
    assert eff["entries"]["has_shelf_life"]["provenance"] == "pack:fmcg_food" and eff["entries"]["has_shelf_life"]["value"] is True

    diff = platform_config_engine.preview_pack_switch_diff(conn, "discrete_mfg")
    assert diff["target_pack_id"] == "discrete_mfg"
    preserved_keys = {x["key"] for x in diff["preserved_tenant_overrides"]}
    assert {"freeze_days", "base_uom"}.issubset(preserved_keys)
    changed_map = {x["key"]: x for x in diff["changed_keys"]}
    assert changed_map["has_shelf_life"]["before"] is True and changed_map["has_shelf_life"]["after"] is False


def test_case_2_unified_constraint_plugin_registry_and_custom_eval():
    conn = _make_mem_db()
    platform_config_engine.register_constraint_plugin(
        "custom_cleanroom_cap",
        "洁净室批次硬限",
        domain="quality",
        default_mode="hard",
        evaluator=lambda it: {"detail": "超过洁净室上限"} if float(it.get("plan_qty") or 0) > 5000 else None,
    )
    try:
        cat = platform_config_engine.list_unified_constraint_plugins(conn)
        assert any(x["key"] == "custom_cleanroom_cap" and x["source"] == "custom" for x in cat["items"])
        ev = platform_config_engine.evaluate_schedule_plugins(
            conn, [{"mo_id": "M1", "plan_qty": 1000}, {"mo_id": "M2", "plan_qty": 8000}]
        )
        assert ev["checked_plugins"] >= 1 and ev["violation_count"] == 1 and ev["hard_block_count"] == 1
        assert ev["violations"][0]["mo_id"] == "M2"
    finally:
        platform_config_engine.unregister_constraint_plugin("custom_cleanroom_cap")


def test_case_3_and_4_udf_validation_and_asymmetric_changeover():
    conn = _make_mem_db()
    udf_schema.upsert_udf_definition(
        conn, {"entity_type": "sku", "attr_key": "clean_grade", "attr_label": "洁净等级", "data_type": "enum", "enum_options": ["A", "B", "C"], "is_changeover_dim": True}
    )
    udf_schema.set_entity_udf_values(conn, "sku", "SKU-A", {"clean_grade": "A"})
    udf_schema.set_entity_udf_values(conn, "sku", "SKU-C", {"clean_grade": "C"})
    with pytest.raises(ValueError, match="不允许|不在允许枚举"):
        udf_schema.set_entity_udf_values(conn, "sku", "SKU-X", {"clean_grade": "Z"})
    with pytest.raises(ValueError, match="未定义"):
        udf_schema.set_entity_udf_values(conn, "sku", "SKU-X", {"no_such_attr": "1"})

    # 非对称换线：C→A 深洗 90 分钟；A→C 轻换 15 分钟
    udf_schema.upsert_attr_changeover_rule(conn, {"attr_key": "clean_grade", "from_val": "C", "to_val": "A", "changeover_min": 90, "requires_clean": True})
    udf_schema.upsert_attr_changeover_rule(conn, {"attr_key": "clean_grade", "from_val": "A", "to_val": "C", "changeover_min": 15, "requires_clean": False})
    r_ca = udf_schema.compute_attribute_changeover(conn, "SKU-C", "SKU-A")
    r_ac = udf_schema.compute_attribute_changeover(conn, "SKU-A", "SKU-C")
    assert r_ca["total_changeover_min"] == 90.0 and r_ca["requires_clean"] is True
    assert r_ac["total_changeover_min"] == 15.0 and r_ac["requires_clean"] is False


def test_case_5_scoped_conditional_policy_specificity():
    conn = _make_mem_db()
    platform_config_engine.upsert_scoped_rule(conn, {"rule_key": "shelf_life_min_pct", "scope": {"category": "糕点"}, "value": 50, "priority": 10})
    platform_config_engine.upsert_scoped_rule(conn, {"rule_key": "shelf_life_min_pct", "scope": {"category": "糕点", "channel": "山姆"}, "value": 75, "priority": 20})
    res_sam = platform_config_engine.resolve_scoped_policy_value(conn, "shelf_life_min_pct", {"category": "糕点", "channel": "山姆"}, fallback_value=33)
    res_oth = platform_config_engine.resolve_scoped_policy_value(conn, "shelf_life_min_pct", {"category": "糕点", "channel": "电商"}, fallback_value=33)
    res_def = platform_config_engine.resolve_scoped_policy_value(conn, "shelf_life_min_pct", {"category": "五金"}, fallback_value=33)
    assert res_sam["value"] == 75 and res_sam["matched"] is True
    assert res_oth["value"] == 50 and res_def["value"] == 33 and res_def["matched"] is False


def test_case_6_dual_mode_demand_rbac_and_zero_food_seed_imports():
    conn = _make_mem_db()
    conn.execute("INSERT INTO sales_orders (order_id, sku_id, due_date, qty, status) VALUES ('PO-1', 'SKU-HW-1', '2027-01-04', 120, '已确认')")
    platform_config_engine.import_rolling_customer_forecasts(
        conn, [{"customer": "大客户A", "sku_id": "SKU-HW-1", "week_start": "2027-01-04", "raw_forecast_qty": 500, "realization_ratio": 0.8}]
    )
    rf = platform_config_engine.compute_debiased_rolling_demand(conn, customer="大客户A")
    assert rf["count"] == 1
    it = rf["items"][0]
    assert it["debiased_qty"] == 400.0 and it["confirmed_po_qty"] == 120.0 and it["open_forecast_qty"] == 280.0 and it["net_demand_qty"] == 400.0

    # P0-3 静态门禁：核心服务零 import food_factory_seed
    for rel in ("backend/app/services/feature_registry.py", "backend/app/services/aps_pegging.py"):
        assert "food_factory_seed" not in (REPO_ROOT / rel).read_text(encoding="utf-8"), f"{rel} 不应再依赖 food_factory_seed"

    # RBAC 401 & 422
    client = TestClient(app)
    assert client.post("/api/v1/platform/scoped-rules", json={"rule_key": "x", "scope": {}, "value": 1}).status_code == 401
    with patch(
        "backend.app.api.auth_guard.resolve_request_user",
        return_value={"user_id": "TEST", "username": "admin", "display_name": "管理员", "role": "管理层", "authenticated": True},
    ):
        assert client.get("/api/v1/platform/constraints").status_code == 200
        assert client.get("/api/v1/platform/effective-config").status_code == 200
        assert client.post("/api/v1/platform/udf/definitions", json={"entity_type": "sku", "attr_key": "BAD-KEY", "attr_label": "X"}).status_code == 422
