"""生产级架构重构回归测试：算子插件化、PostgreSQL 双引擎转译、异步任务队列、BOM 环检测、上传限流与 Outbox 幂等。"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from backend.app.api.deps import validate_upload_bytes
from backend.app.db import adapter, cache
from backend.app.db.connection import db_session
from backend.app.services import connectors, job_runner, operator_registry, sop


def test_operator_registry_plugin_pipeline():
    """1. 算子插件注册表：支持声明式注册与按 step_no 顺序 DAG 调度。"""
    reg = operator_registry.OperatorRegistry()

    @reg.register(domain="cleaning", op_id="test_step_2", name="后步", step_no=2)
    def _s2(ctx, params):
        ctx["seq"].append(("s2", params.get("k")))
        return {"ok": True}

    @reg.register(domain="cleaning", op_id="test_step_1", name="前步", step_no=1, default_params={"k": 10})
    def _s1(ctx, params):
        ctx["seq"].append(("s1", params.get("k")))
        return {"ok": True}

    ctx = {"seq": []}
    trace = reg.execute_pipeline("cleaning", {"test_step_1": {}, "test_step_2": {"k": 99}}, ctx)
    assert [t["op_id"] for t in trace] == ["test_step_1", "test_step_2"]
    assert ctx["seq"] == [("s1", 10), ("s2", 99)]


def test_postgres_sql_dialect_translator_and_schema_pg_exists():
    """2. PostgreSQL 方言转译器：占位符、INSERT OR IGNORE、PRAGMA 与 schema_pg.sql 完备性。"""
    assert "%s" in adapter.translate_sql_for_pg("SELECT * FROM skus WHERE sku_id = ? AND name != '?'")
    assert "'?'" in adapter.translate_sql_for_pg("SELECT * FROM skus WHERE sku_id = ? AND name != '?'")
    pg_ins = adapter.translate_sql_for_pg("INSERT OR IGNORE INTO skus (sku_id) VALUES (?)")
    assert "ON CONFLICT DO NOTHING" in pg_ins
    pg_info = adapter.translate_sql_for_pg("PRAGMA table_info(sales_history)")
    assert "information_schema.columns" in pg_info and "sales_history" in pg_info
    repo_root = Path(__file__).resolve().parents[2]
    assert (repo_root / "backend" / "app" / "db" / "schema_pg.sql").is_file()


def test_bom_cycle_detection_and_safe_explosion():
    """3. 多级 BOM 环检测：遇到脏数据循环引用 A -> B -> A 绝不栈溢出，并精准报出环路。"""
    cyclic_bom = {
        "SKU-X": [{"material_id": "SEMI-A", "material_name": "半成品A", "usage_per_unit": 1.0, "child_type": "semi_finished"}],
        "SEMI-A": [
            {"material_id": "SEMI-B", "material_name": "半成品B", "usage_per_unit": 2.0, "child_type": "semi_finished"},
            {"material_id": "RAW-1", "material_name": "原料1", "usage_per_unit": 3.0, "child_type": "raw"},
        ],
        "SEMI-B": [{"material_id": "SEMI-A", "material_name": "半成品A", "usage_per_unit": 1.0, "child_type": "semi_finished"}],
    }
    cycles = sop.detect_bom_cycles(cyclic_bom)
    assert len(cycles) >= 1
    assert any("SEMI-A" in c and "SEMI-B" in c for c in cycles)

    leaves = sop._explode_bom_recursive(cyclic_bom, "SKU-X", 10.0)
    assert any(l["material_id"] == "RAW-1" and l["req_qty"] == 30.0 for l in leaves)


def test_upload_guard_blocks_oversize_and_fake_magic():
    """4. 文件上传硬限流与魔数校验：拦截空文件、超大文件、非法后缀与伪造 PDF。"""
    with pytest.raises(ValueError, match="为空"):
        validate_upload_bytes("a.csv", b"")
    with pytest.raises(ValueError, match="超出体积上限"):
        validate_upload_bytes("big.csv", b"x" * (2 * 1024 * 1024), max_mb=1)
    with pytest.raises(ValueError, match="不支持的文件类型"):
        validate_upload_bytes("evil.exe", b"MZ1234")
    with pytest.raises(ValueError, match="文件头|内容头"):
        validate_upload_bytes("fake.pdf", b"NOT_A_REAL_PDF_HEADER")
    # 合法 CSV 与合法 PDF 头通过
    validate_upload_bytes("ok.csv", b"sku_id,qty\nSKU-1001,10\n")
    validate_upload_bytes("ok.pdf", b"%PDF-1.7\n...")


def test_async_job_runner_end_to_end():
    """5. 异步重算任务引擎：入队 -> 后台执行更新进度 -> 落库可查 done 与结果。"""
    def _worker(report):
        report(50, "模拟重算中")
        return {"skus_processed": 1200}

    meta = job_runner.submit_job(
        job_type="test_recompute",
        title="千级 SKU 异步压测",
        actor="测试员",
        payload={"n": 1200},
        worker_fn=_worker,
    )
    jid = meta["job_id"]
    deadline = time.time() + 5.0
    final = None
    while time.time() < deadline:
        with db_session() as conn:
            final = job_runner.get_job(conn, jid)
        if final and final["status"] in ("done", "failed"):
            break
        time.sleep(0.05)
    assert final is not None
    assert final["status"] == "done"
    assert final["progress_pct"] == 100
    assert final["result"]["skus_processed"] == 1200


def test_connector_outbox_idempotency_and_backoff():
    """6. ERP/MES Outbox 发件箱：相同幂等键不重复入队，失败自动记录指数退避重试。"""
    with db_session() as conn:
        k = f"IDEM-TEST-{int(time.time() * 1000)}"
        oid1 = connectors.enqueue_outbox(conn, connector_id="CONN-MES-PUSH", idempotency_key=k, payload={"a": 1})
        oid2 = connectors.enqueue_outbox(conn, connector_id="CONN-MES-PUSH", idempotency_key=k, payload={"a": 1})
        assert oid1 == oid2

        connectors._mark_outbox_result(conn, outbox_id=oid1, ok_flag=False, http_code=503, err_msg="ERP maintenance")
        row = conn.execute("SELECT status, retry_count, next_retry_at FROM connector_outbox WHERE outbox_id = ?", (oid1,)).fetchone()
        assert row["status"] == "pending"
        assert int(row["retry_count"]) == 1
        assert bool(row["next_retry_at"])


def test_cross_worker_db_write_version_and_distributed_lock():
    """7. 多 Worker 跨进程写版本同步与分布式租约锁。"""
    with db_session() as conn:
        v1 = cache.bump_write_version(conn)
        v2 = cache.get_write_version(conn)
        assert v2 >= v1
        assert adapter.acquire_distributed_lock(conn, f"test_lock_{int(time.time())}", ttl_seconds=30) is True
