"""Phase 3 行为测试：受控 AI Agent 工具白名单、禁令拦截、台账留痕与多域 Excel 导出。"""

from __future__ import annotations

import io

import openpyxl
import pytest

from backend.app.agent import registry
from backend.app.db.connection import db_session


def test_agent_whitelist_and_forbidden_writeback_guard(isolated_app):
    _, db_file = isolated_app
    with db_session(db_file) as conn:
        with pytest.raises(PermissionError):
            registry.execute_tool(conn, "confirm_event_direct", {"event_id": "E04"})
        with pytest.raises(PermissionError):
            registry.execute_tool(conn, "raw_sql", {"sql": "DELETE FROM skus"})
        with pytest.raises(ValueError):
            registry.execute_tool(conn, "nonexistent_tool", {})


def test_agent_chat_calls_real_tools_and_records_ledger(isolated_app):
    client, _ = isolated_app

    # 1) 问 S&OP 缺口 -> 必须调真实工具并返回真实 92,600 / 81,909.1 数字
    r1 = client.post("/api/v1/agent/chat", json={"question": "1月产销缺口有多大？哪个方案最好？", "context": {"page": "sop"}})
    assert r1.status_code == 200
    d1 = r1.json()["data"]
    assert d1["plan_id"].startswith("PLAN-")
    assert d1["mode"] == "local_fallback"
    assert any(tc["tool"] == "query_sop_balance" and tc["ok"] for tc in d1["tool_calls"])
    assert "92,600" in d1["answer"]

    # 2) 问 SKU 画像 -> 必须标注 unseen 未人工确认提示
    r2 = client.post("/api/v1/agent/chat", json={"question": "查一下 SKU-1009 的画像档案", "context": {"page": "config"}})
    assert r2.status_code == 200
    d2 = r2.json()["data"]
    assert any(tc["tool"] == "query_sku_profile" for tc in d2["tool_calls"])
    assert "未人工确认" in d2["answer"]

    # 3) 台账必须记录全部运行与动作
    runs = client.get("/api/v1/agent/runs").json()["data"]
    assert len(runs) >= 2
    assert len(runs[0]["actions"]) >= 1


@pytest.mark.parametrize("report_type", ["forecast", "sop", "aps", "execution"])
def test_all_four_excel_exports_are_valid_workbooks(isolated_app, report_type: str):
    client, _ = isolated_app
    resp = client.get(f"/api/v1/ops/exports/{report_type}")
    assert resp.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(resp.content))
    ws = wb.active
    assert ws.max_row >= 5
    wb.close()
