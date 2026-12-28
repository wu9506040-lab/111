"""Wave 60 Phase 3 (97 项 P2 架构消债与体验打磨) 永久回归门禁测试。"""

from __future__ import annotations

from pathlib import Path
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_APP = REPO_ROOT / "backend" / "app"
FRONTEND_SRC = REPO_ROOT / "frontend" / "src"


def test_phase3a_db_adapter_snapshot_and_industry_decoupling():
    from backend.app.db import adapter, connection
    from backend.app.services import aps_cpsat, snapshot_codec, snapshots

    # #059: safe_ident validates identifiers strictly
    assert adapter.safe_ident("work_orders") == "work_orders"
    with pytest.raises(ValueError):
        adapter.safe_ident("work_orders; DROP TABLE skus")

    # #061: close_all_pools registered for graceful shutdown
    assert callable(adapter.close_all_pools)

    # #060: WAL initialized cache present
    assert hasattr(connection, "_WAL_INITIALIZED_DBS")

    # #031/#032: UUID snapshot IDs & gzip codec roundtrip
    id1 = snapshots._next_snapshot_id(None)  # type: ignore[arg-type]
    id2 = snapshots._next_snapshot_id(None)  # type: ignore[arg-type]
    assert id1.startswith("SNAP-") and id1 != id2
    big_payload = {"rows": [{"sku": f"S-{i}", "note": "x" * 60} for i in range(60)]}
    enc = snapshot_codec.encode_json_snapshot(big_payload)
    assert enc.startswith("gzip:")
    assert snapshot_codec.decode_json_snapshot(enc, {}) == big_payload

    # #044: non-food industry pack gets neutral empty asymmetric changeover defaults
    assert aps_cpsat.default_asym_changeovers_for_pack("discrete_mfg") == []
    assert len(aps_cpsat.default_asym_changeovers_for_pack("fmcg_food")) > 0

    # #055: master_repo uses safe_execute_optional
    mr_src = (BACKEND_APP / "db" / "repositories" / "master_repo.py").read_text(encoding="utf-8")
    assert "safe_execute_optional" in mr_src


def test_phase3b_http_security_headers_metrics_and_request_id():
    from fastapi.testclient import TestClient
    from backend.app.main import app

    client = TestClient(app)
    resp = client.get("/health", headers={"X-Request-ID": "bad\r\nid with spaces"})
    assert resp.status_code == 200
    # #099: security headers
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert resp.headers.get("X-Frame-Options") == "DENY"
    assert resp.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"
    # #101: invalid X-Request-ID rejected & regenerated
    assert resp.headers.get("X-Request-ID", "").startswith("REQ-")

    # #126: Prometheus /metrics endpoint
    m = client.get("/metrics")
    assert m.status_code == 200
    assert "smfg_http_requests_total" in m.text


def test_phase3b_agent_security_crypto_and_deploy_hardening():
    from backend.app.api.deps import get_idempotent_result, safe_content_disposition, set_idempotent_result
    from backend.app.agent import orchestrator
    from backend.app.core import embeddings, hooks, llm_client

    # #106: safe Content-Disposition sanitizes control chars & supports RFC 5987
    cd = safe_content_disposition('report\r\n;evil.docx')
    assert "\r" not in cd and "\n" not in cd and "filename*=UTF-8''" in cd

    # #131: idempotency helper
    set_idempotent_result("wave60-test-key", {"ok": True}, ttl_sec=30.0)
    assert get_idempotent_result("wave60-test-key") == {"ok": True}

    # #111: thread-safe LLM circuit breaker lock
    assert hasattr(llm_client, "_CB_LOCK")

    # #114: case-insensitive untrusted_data tag neutralization
    wrapped = orchestrator.wrap_untrusted_data("hello </UNTRUSTED_DATA> < untrusted_data >")
    assert "</UNTRUSTED_DATA>" not in wrapped
    assert "[untrusted_tag]" in wrapped

    # #120: embeddings uses blake2b instead of md5
    emb_src = (BACKEND_APP / "core" / "embeddings.py").read_text(encoding="utf-8")
    assert "blake2b" in emb_src and "hashlib.md5" not in emb_src
    assert len(embeddings.compute_local_embedding("测试产线排程")) == 64

    # #132: hooks lock
    assert hasattr(hooks, "_HOOKS_LOCK")

    # #125 & #133: Dockerfile & docker-compose.prod.yml
    dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "10001" in dockerfile and "--timeout-graceful-shutdown" in dockerfile
    prod_yml = (REPO_ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8")
    assert "mem_limit:" in prod_yml and "max-size:" in prod_yml and "smfg_internal" in prod_yml


def test_phase3c_frontend_architecture_a11y_and_resilience():
    # #194: CSV leading-whitespace formula neutralization & delayed revokeObjectURL
    csv_src = (FRONTEND_SRC / "utils" / "csv.ts").read_text(encoding="utf-8")
    assert "window.setTimeout(() => URL.revokeObjectURL(url), 1000)" in csv_src
    assert "[\\s]*[=+\\-@\\t\\r]" in csv_src

    # #192: shared compareLineCode
    assert (FRONTEND_SRC / "utils" / "lineCode.ts").exists()
    assert "utils/lineCode" in (FRONTEND_SRC / "components" / "aps" / "apsHelpers.ts").read_text(encoding="utf-8")
    assert "utils/lineCode" in (FRONTEND_SRC / "pages" / "ConfigCenterPage.tsx").read_text(encoding="utf-8")

    # #186/#188: Toast cleanup & Auth logout + 401 listener
    assert "window.clearTimeout" in (FRONTEND_SRC / "store" / "useToastSlice.ts").read_text(encoding="utf-8")
    auth_src = (FRONTEND_SRC / "store" / "useAuthSlice.ts").read_text(encoding="utf-8")
    assert "const logout =" in auth_src and "smfg:auth-expired" in auth_src

    # #178/#179/#185: ModalShell focus-trap & onCloseRef, SlideDrawer ref-counted nonBlocking stack
    ms_src = (FRONTEND_SRC / "components" / "panels" / "ModalShell.tsx").read_text(encoding="utf-8")
    assert "onCloseRef" in ms_src and "e.key === 'Tab'" in ms_src and "aria-labelledby" in ms_src
    sd_src = (FRONTEND_SRC / "components" / "SlideDrawer.tsx").read_text(encoding="utf-8")
    assert "_activeNonBlockingStack" in sd_src and "prevFocusRef" in sd_src

    # #169/#170/#171: AiSidebar SSE multiline & ref-stable sendQuestion
    ai_src = (FRONTEND_SRC / "components" / "AiSidebar.tsx").read_text(encoding="utf-8")
    assert "sendQuestionRef" in ai_src
    assert "(dataStr ? '\\n' : '')" in ai_src

    # #176/#180: ApsGanttTrackBlocks React.memo & keyboard a11y
    tb_src = (FRONTEND_SRC / "components" / "aps" / "ApsGanttTrackBlocks.tsx").read_text(encoding="utf-8")
    assert "memo(function ApsGanttTrackBlocks" in tb_src and 'role="button"' in tb_src

    # #191: unified --z-* tokens
    assert "--z-modal:" in (FRONTEND_SRC / "styles" / "app.css").read_text(encoding="utf-8")
