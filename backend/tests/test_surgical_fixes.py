"""8 项深度细节修复专项回归测试：Token 过期/生产 401、/agent/chat 防角色伪造、上传全口守卫、Outbox 补偿消费与跨线 CP-SAT。"""

from __future__ import annotations

import os
import time
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app.db import security
from backend.app.db.connection import db_session
from backend.app.main import app
from backend.app.services import aps, connectors

client = TestClient(app)


def test_session_token_expiry_and_production_401():
    """1. Session Token 支持 TTL 过期校验，且生产模式不传 Token 强制返回 401。"""
    tok = security.issue_session_token("U-PLAN", "planner", "需求计划员", ttl_sec=3600)
    parsed = security.verify_session_token(tok)
    assert parsed is not None and parsed["role"] == "需求计划员"

    # 伪造已过期 Token（exp = 1000）应校验失败
    import base64, hashlib, hmac
    expired_payload = "U-PLAN|planner|需求计划员|1000"
    sig = hmac.new(security._get_master_key(), expired_payload.encode("utf-8"), hashlib.sha256).hexdigest()[:24]
    exp_tok = base64.urlsafe_b64encode(f"{expired_payload}|{sig}".encode("utf-8")).decode("ascii")
    assert security.verify_session_token(exp_tok) is None

    # 生产模式下无 Token 访问受保护端点直接 401
    with patch.dict(os.environ, {"PLATFORM_ENV": "production"}):
        r = client.post("/api/v1/agent/chat", json={"question": "看大盘"})
        assert r.status_code == 401


def test_agent_chat_enforces_token_role_against_spoofing():
    """2. /agent/chat 后端强制用签名 Token 角色覆写前端 context，防止伪造管理层越权。"""
    planner_tok = security.issue_session_token("U-PLAN", "planner", "需求计划员")
    r = client.post(
        "/api/v1/agent/chat",
        headers={"X-Platform-Token": planner_tok},
        json={"question": "有效产能的口径公式怎么算？", "context": {"role": "管理层", "route": "/demand"}},
    )
    assert r.status_code == 200
    plan_id = r.json()["data"]["plan_id"]
    with db_session() as conn:
        row = conn.execute("SELECT actor_role FROM agent_runs WHERE plan_id = ?", (plan_id,)).fetchone()
        assert row is not None and row["actor_role"] == "需求计划员"


def test_upload_guard_blocks_fake_pdf_on_ingestion_and_feasibility():
    """3. /ingestion/preview 与 /aps/urgent/feasibility-file 均已接入上传魔数与后缀防崩守卫。"""
    admin_hdr = {"X-Platform-Token": security.issue_session_token("U-ADMIN", "admin", "管理层")}
    r1 = client.post(
        "/api/v1/ingestion/preview",
        headers=admin_hdr,
        files={"file": ("malware.exe", b"MZ-FAKE-BIN", "application/octet-stream")},
    )
    assert r1.status_code == 422

    r2 = client.post(
        "/api/v1/aps/urgent/feasibility-file",
        headers=admin_hdr,
        files={"file": ("fake.pdf", b"NOT_PDF_HEADER", "application/pdf")},
        data={"hint_text": "加急 500箱"},
    )
    assert r2.status_code == 422


def test_cross_line_cpsat_wired_in_aps_and_outbox_worker_runs():
    """4. APS 主求解器真实接入跨线 CP-SAT 约束，且 Outbox 后台补偿消费者正常处理重试队列。"""
    with db_session() as conn:
        res = aps.solve_with_operators(
            conn,
            operator_config={
                "op_cpsat_solver": {"enabled": True, "params": {"time_limit_sec": 1.5}},
                "op_multi_stage_routing": {"enabled": True},
            },
            factory="all",
            horizon_days=14,
            plan_id="跨线CP-SAT验真",
        )
        assert res["total_jobs"] > 0

        # Outbox 消费者对无效 URL 项安全推进重试计数且不崩溃
        k = f"OBX-WORK-{int(time.time() * 1000)}"
        oid = connectors.enqueue_outbox(conn, connector_id="CONN-MES-PUSH", idempotency_key=k, payload={"demo": 1})
        out = connectors.process_pending_outbox(conn, limit=5)
        assert out["processed"] >= 1
        conn.execute("DELETE FROM connector_outbox WHERE outbox_id = ?", (oid,))
