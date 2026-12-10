"""四大支柱综合测试：知识库切片与冲突检测、数据中台 MDM 与指标字典、BM25+向量+RRF 混合检索、全链路 Trace 瀑布树。"""

from __future__ import annotations

from backend.app.agent import orchestrator
from backend.app.db.connection import db_session
from backend.app.services import data_hub, kb_engine, retrieval, tracing


def test_kb_chunking_citation_and_rule_conflict_detector():
    """1. 知识库：长 SOP 文档按章节切片落库 + 生效规则冲突自动检测。"""
    with db_session() as conn:
        doc_text = (
            "第一章 换线与过敏原清洗规范\n"
            "凡含坚果、花生成分的产品转产至常规糖果时，必须执行 55 分钟 CIP 深度清洗并留存检验记录。\n\n"
            "第二章 旺季加班与外协审批\n"
            "L4 礼盒包装线在春节前两周可由厂长审批增开夜班，外协比例上限不超过 30%。"
        )
        chunks = kb_engine.chunk_and_index_document(
            conn, doc_id="DOC-SOP-TEST", filename="工厂工艺SOP手册.pdf", raw_text=doc_text
        )
        assert len(chunks) >= 2
        assert chunks[0]["page_no"] >= 1
        assert "第一章" in chunks[0]["section_title"] or "换线" in chunks[0]["section_title"]

        # 插入一对刻意互相打架的临时规则验证冲突检测，随后清理
        conn.execute(
            "INSERT OR REPLACE INTO knowledge_rules (rule_id, category, description, condition, action, source, created_at, status, hit_count, notes, priority) "
            "VALUES ('KB-T91','排产','L4 禁止加班','任何情况','L4 线严禁加班','测试','2026-12-09','生效',1,'',80)"
        )
        conn.execute(
            "INSERT OR REPLACE INTO knowledge_rules (rule_id, category, description, condition, action, source, created_at, status, hit_count, notes, priority) "
            "VALUES ('KB-T92','排产','L4 允许加班','旺季高峰','L4 线开启加班 2h','测试','2026-12-09','生效',1,'',40)"
        )
        conflicts = kb_engine.detect_rule_conflicts(conn)
        assert any(
            {c["rule_a"]["rule_id"], c["rule_b"]["rule_id"]} == {"KB-T91", "KB-T92"}
            and c["recommended_winner"] == "KB-T91"
            for c in conflicts
        )
        conn.execute("DELETE FROM knowledge_rules WHERE rule_id IN ('KB-T91', 'KB-T92')")


def test_data_hub_mdm_mapping_and_metric_catalog():
    """2. 数据中台：跨系统主数据编码映射（抖音OMS/金蝶ERP → 内部SKU）与统一指标字典。"""
    with db_session() as conn:
        ov = data_hub.get_data_hub_overview(conn)
        assert ov["mdm_count"] >= 5
        assert ov["metric_count"] >= 6

        hit = data_hub.resolve_external_code(conn, "DY-6901002", entity_type="sku")
        assert hit is not None
        assert hit["internal_id"] == "SKU-1002"


def test_hybrid_retrieval_bm25_semantic_synonym_and_rrf():
    """3. 混合检索：同义词“交叉污染/转产”召回过敏原与换线条款，外部编码“DY-6901002”召回 SKU-1002，指标口径召回 WAPE。"""
    with db_session() as conn:
        # 同义词语义召回
        r1 = retrieval.hybrid_search(conn, "交叉污染转产洗线规定")
        assert r1["hit_count"] >= 1
        assert any(h["source_type"] in ("kb_chunk", "kb_rule") for h in r1["hits"])

        # 外部编码别名召回
        r2 = retrieval.hybrid_search(conn, "DY-6901002 过年坚果大红礼盒")
        assert any(h["source_type"] == "mdm_entity" and h["meta"].get("internal_id") == "SKU-1002" for h in r2["hits"])

        # 指标口径字典召回
        r3 = retrieval.hybrid_search(conn, "有效产能 计算公式 口径")
        assert any(h["source_type"] == "metric" and h["id"] == "M_EFF_CAP" for h in r3["hits"])


def test_unified_trace_spans_across_agent_tool_and_verifier():
    """4. 全链路 Trace：一次 Agent 提问自动生成 trace_id 与 agent -> tool -> verifier 父子 Span 瀑布树。"""
    tid, t_tok, s_tok = tracing.bind_trace("TRC-TEST-PILLAR")
    try:
        with db_session() as conn:
            out = orchestrator.ask_agent(conn, question="有效产能的口径公式怎么算？", context={"role": "管理层"})
            assert out["trace_id"] == tid
            called = [t["tool"] for t in out["tool_calls"]]
            assert "hybrid_search_knowledge" in called

        with db_session() as conn:
            wf = tracing.get_trace_waterfall(conn, tid)
            assert wf is not None
            kinds = {s["span_kind"] for s in wf["spans"]}
            assert {"agent", "tool", "verifier"}.issubset(kinds)
            assert wf["span_count"] >= 3
    finally:
        tracing.unbind_trace(t_tok, s_tok)


def test_external_enterprise_kb_bridge_gatekeeper_distill_and_federated_search():
    """5. 企业大知识库双协议桥接：AI 安检去噪(拦HR/行政/草稿/作废) + 热规则自动蒸馏 + 联邦检索重排 + MCP/HTTP 切换。"""
    from backend.app.services import enterprise_kb_bridge

    with db_session() as conn:
        # 1) 验证协议可无缝在 mcp_http / http_api / mock_sandbox 间切换
        upd = enterprise_kb_bridge.update_external_kb_source(
            conn, source_id="EKB-DEFAULT", protocol="mcp_http", mcp_search_tool="kb_search", min_authority="L2"
        )
        assert upd["protocol"] == "mcp_http"
        enterprise_kb_bridge.update_external_kb_source(conn, source_id="EKB-DEFAULT", protocol="mock_sandbox")

        # 2) 运行 AI 安检与自动蒸馏管道（6 篇大杂烩中仅放行 2 篇高权威供应链文档，拦掉 3 篇噪音，清理 1 篇作废旧版）
        res = enterprise_kb_bridge.sync_and_distill_external_kb(conn, source_id="EKB-DEFAULT")
        assert res["scanned_count"] == 6
        assert res["admitted_count"] == 2
        assert res["dropped_noise_count"] == 3
        assert res["invalidated_count"] == 1
        assert res["chunks_indexed"] >= 2
        assert len(res["distilled_imports"]) == 2
        admitted_ids = {d["doc_id"] for d in res["admitted_docs"]}
        assert admitted_ids == {"EKB-DOC-SOP-2026", "EKB-DOC-CUST-SAM"}

        # 3) 验证联邦检索自动去噪 + 透传用户角色 + 召回山姆违约金条款
        fed = enterprise_kb_bridge.federated_search_external_kb(
            conn, query="山姆延迟交货违约金比例", user_role="需求计划员"
        )
        assert fed["user_role_forwarded"] == "需求计划员"
        assert fed["filtered_noise_count"] >= 4
        assert any(h["id"] == "EKB-DOC-CUST-SAM" for h in fed["hits"])
        assert not any("HR" in h["id"] or "ADM" in h["id"] or "OLD" in h["id"] for h in fed["hits"])
