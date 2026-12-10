"""混合检索引擎（Hybrid Retrieval）：BM25 全文检索 + 语义向量余弦相似度 + RRF 倒数排名融合。

覆盖 4 大对象：
1. 知识库生效规则 (knowledge_rules)
2. 长文档 SOP 切片 (kb_chunks，带文件名/章节/页码溯源)
3. 商品画像与跨系统主数据映射别名 (skus / sku_profiles / entity_id_mapping)
4. 统一指标口径字典 (metric_catalog)
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from typing import Any

from backend.app.services import data_hub

# 制造业同义词归并簇：解决“转产↔换线”“交叉污染↔过敏原”“卖断↔断货”等语义召回痛点
_SYNONYM_GROUPS: list[tuple[str, tuple[str, ...]]] = [
    ("换线", ("换线", "转产", "切换", "换产", "洗线", "清线", "cip", "CIP", "深度清洗")),
    ("过敏原", ("过敏原", "交叉污染", "坚果", "花生", "杏仁", "核桃", "乳制品", "奶")),
    ("断货", ("断货", "缺货", "卖断", "售罄", "断供", "缺料", "齐套")),
    ("加班", ("加班", "夜班", "扩能", "延时", "双班", "两班倒")),
    ("外协", ("外协", "代工", "委外", "外包")),
    ("冻结", ("冻结", "锁单", "锁定", "不可重排", "不重排")),
    ("礼盒", ("礼盒", "大红盒", "年货装", "送礼", "组合装")),
    ("退货", ("退货", "红冲", "拒收", "负销量", "逆向")),
    ("预测", ("预测", "基线", "销量", "wape", "fva", "误差", "准确")),
    ("产能", ("产能", "负荷", "节拍", "工时", "瓶颈", "排产", "排程")),
]

_SYNONYM_LOOKUP: dict[str, str] = {}
for _canon, _syns in _SYNONYM_GROUPS:
    for _s in _syns:
        _SYNONYM_LOOKUP[_s.lower()] = _canon


def _tokenize(text: str) -> list[str]:
    """中英混合分词（中文 2-gram + 制造领域同义词归一化 + 英文/数字词元），零外部依赖。"""
    raw = (text or "").strip().lower()
    if not raw:
        return []
    tokens: list[str] = []
    # 1. 领域同义词归并词元（强语义锚点）
    for syn, canon in _SYNONYM_LOOKUP.items():
        if syn in raw:
            tokens.append(f"__syn_{canon}")
    # 2. 英文/编码词元（如 SKU-1002, KD-LH-002, L4, M-001）
    tokens.extend(re.findall(r"[a-z0-9][a-z0-9_-]{1,20}", raw))
    # 3. 中文 2-gram 与单字
    for seg in re.findall(r"[\u4e00-\u9fff]+", raw):
        if len(seg) == 1:
            tokens.append(seg)
        else:
            for i in range(len(seg) - 1):
                tokens.append(seg[i : i + 2])
    return tokens


def compute_local_embedding(text: str, *, dim: int = 64) -> list[float]:
    """确定性轻量语义向量（同义词概念锚点 + 特征哈希投影 + L2 归一化），SQLite/PG 离线可用。"""
    vec = [0.0] * dim
    toks = _tokenize(text)
    if not toks:
        return vec
    for tok in toks:
        weight = 2.5 if tok.startswith("__syn_") else 1.0
        h = int(hashlib.md5(tok.encode("utf-8")).hexdigest()[:8], 16)
        idx = h % dim
        sign = 1.0 if ((h >> 8) & 1) == 0 else -1.0
        vec[idx] += sign * weight
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [round(v / norm, 4) for v in vec]


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    return float(sum(x * y for x, y in zip(a, b)))


def _bm25_scores(query_tokens: list[str], docs_tokens: list[list[str]], *, k1: float = 1.5, b: float = 0.75) -> list[float]:
    n_docs = len(docs_tokens)
    if n_docs == 0 or not query_tokens:
        return [0.0] * n_docs
    avgdl = sum(len(d) for d in docs_tokens) / max(n_docs, 1)
    df: Counter[str] = Counter()
    for d in docs_tokens:
        for t in set(d):
            df[t] += 1
    q_set = list(dict.fromkeys(query_tokens))
    scores: list[float] = []
    for d in docs_tokens:
        tf = Counter(d)
        dl = len(d) or 1
        s = 0.0
        for qt in q_set:
            f = tf.get(qt, 0)
            if f <= 0:
                continue
            idf = math.log((n_docs - df[qt] + 0.5) / (df[qt] + 0.5) + 1.0)
            s += idf * (f * (k1 + 1.0)) / (f + k1 * (1.0 - b + b * dl / max(avgdl, 1.0)))
        scores.append(s)
    return scores


def hybrid_search(
    conn: Any,
    query: str,
    *,
    domains: list[str] | None = None,
    top_k: int = 8,
    enable_federated: bool = True,
    user_role: str = "计划员",
) -> dict[str, Any]:
    """三路混合检索（BM25 全文 + 语义向量余弦 + RRF 融合排序），支持本地低置信时自动联邦兜底检索企业大知识库。"""
    q = (query or "").strip()
    if not q:
        return {"query": "", "hits": [], "total_candidates": 0, "retrieval_mode": "hybrid_bm25_vec_rrf"}

    data_hub.ensure_data_hub_seeded(conn)
    allowed = set(domains) if domains else {"kb_rule", "kb_chunk", "sku_profile", "mdm_entity", "metric"}
    docs: list[dict[str, Any]] = []

    if "kb_rule" in allowed:
        for r in conn.execute("SELECT * FROM knowledge_rules WHERE status = '生效'").fetchall():
            d = dict(r)
            txt = f"{d['rule_id']} {d['category']} {d['description']} {d['condition']} {d['action']} {d.get('notes', '')}"
            docs.append({
                "source_type": "kb_rule",
                "id": str(d["rule_id"]),
                "title": f"{d['rule_id']} · {d['description']}",
                "citation": f"知识库规则 {d['rule_id']}（{d['category']}）",
                "snippet": f"条件：{d['condition']} → 动作：{d['action']}",
                "text": txt,
                "vec": None,
                "meta": {"category": d["category"], "priority": int(d.get("priority") or 50)},
            })

    if "kb_chunk" in allowed:
        try:
            for r in conn.execute("SELECT * FROM kb_chunks").fetchall():
                d = dict(r)
                vec = None
                try:
                    v = json.loads(d.get("embedding_json") or "[]")
                    if isinstance(v, list) and len(v) == 64:
                        vec = v
                except Exception:
                    vec = None
                docs.append({
                    "source_type": "kb_chunk",
                    "id": str(d["chunk_id"]),
                    "title": f"《{d['filename']}》· {d['section_title']}",
                    "citation": f"《{d['filename']}》P{d['page_no']} · {d['section_title']}",
                    "snippet": str(d["content"])[:220],
                    "text": f"{d['filename']} {d['section_title']} {d['content']} {d.get('keywords', '')}",
                    "vec": vec,
                    "meta": {"doc_id": d["doc_id"], "page_no": d["page_no"]},
                })
        except Exception:
            pass

    if "sku_profile" in allowed:
        rows = conn.execute(
            """
            SELECT s.sku_id, s.sku_name, s.category, s.main_line,
                   p.ai_summary, p.tags_json, p.review_status
            FROM skus s
            LEFT JOIN sku_profiles p ON p.sku_id = s.sku_id
            WHERE s.status != '停产'
            """
        ).fetchall()
        seen_sku: set[str] = set()
        for r in rows:
            sid = str(r["sku_id"])
            if sid in seen_sku:
                continue
            seen_sku.add(sid)
            txt = f"{sid} {r['sku_name']} {r['category']} {r['main_line']} {r['ai_summary'] or ''} {r['tags_json'] or ''}"
            docs.append({
                "source_type": "sku_profile",
                "id": sid,
                "title": f"{sid} {r['sku_name']}（{r['category']} · {r['main_line']}）",
                "citation": f"商品画像 {sid}",
                "snippet": str(r["ai_summary"] or f"主产线 {r['main_line']}，品类 {r['category']}")[:200],
                "text": txt,
                "vec": None,
                "meta": {"sku_id": sid, "review_status": r["review_status"] or "unseen"},
            })

    if "mdm_entity" in allowed:
        for r in conn.execute("SELECT * FROM entity_id_mapping").fetchall():
            d = dict(r)
            txt = f"{d['internal_id']} {d['external_system']} {d['external_code']} {d['external_name']}"
            docs.append({
                "source_type": "mdm_entity",
                "id": str(d["mapping_id"]),
                "title": f"{d['external_system']} {d['external_code']} → {d['internal_id']}",
                "citation": f"主数据映射 {d['external_system']}({d['external_code']}→{d['internal_id']})",
                "snippet": f"外部名称：{d['external_name']}（归属内部实体 {d['entity_type']}:{d['internal_id']}）",
                "text": txt,
                "vec": None,
                "meta": {"entity_type": d["entity_type"], "internal_id": d["internal_id"]},
            })

    if "metric" in allowed:
        for r in conn.execute("SELECT * FROM metric_catalog").fetchall():
            d = dict(r)
            txt = f"{d['metric_code']} {d['metric_name']} {d['domain']} {d['formula_text']} {d['source_tables']}"
            docs.append({
                "source_type": "metric",
                "id": str(d["metric_code"]),
                "title": f"{d['metric_name']}（{d['domain']}）",
                "citation": f"指标字典 {d['metric_code']}",
                "snippet": f"口径公式：{d['formula_text']}（来源表：{d['source_tables']}）",
                "text": txt,
                "vec": None,
                "meta": {"metric_code": d["metric_code"], "unit": d["unit"]},
            })

    if not docs:
        return {"query": q, "hits": [], "total_candidates": 0, "retrieval_mode": "hybrid_bm25_vec_rrf"}

    q_tokens = _tokenize(q)
    q_vec = compute_local_embedding(q)
    docs_tokens = [_tokenize(d["text"]) for d in docs]
    bm25_list = _bm25_scores(q_tokens, docs_tokens)

    vec_list: list[float] = []
    for d in docs:
        dv = d["vec"] if d["vec"] is not None else compute_local_embedding(d["text"])
        vec_list.append(_cosine(q_vec, dv))

    # 精确编码直中加分（如用户直接输入 DY-6901002 / KB-014 / SKU-1002）
    q_upper = q.upper()
    bm25_order = sorted(range(len(docs)), key=lambda i: bm25_list[i], reverse=True)
    vec_order = sorted(range(len(docs)), key=lambda i: vec_list[i], reverse=True)
    bm25_rank = {idx: rk + 1 for rk, idx in enumerate(bm25_order)}
    vec_rank = {idx: rk + 1 for rk, idx in enumerate(vec_order)}

    scored: list[tuple[float, int]] = []
    for i, d in enumerate(docs):
        if bm25_list[i] <= 0.0 and vec_list[i] <= 0.12 and q_upper not in d["text"].upper():
            continue
        rrf = (1.0 / (60.0 + bm25_rank[i]) if bm25_list[i] > 0 else 0.0) + (1.0 / (60.0 + vec_rank[i]) if vec_list[i] > 0.12 else 0.0)
        if q_upper in d["text"].upper():
            rrf += 0.05
        scored.append((rrf, i))

    scored.sort(key=lambda x: x[0], reverse=True)
    hits: list[dict[str, Any]] = []
    for sc, i in scored[: max(1, min(top_k, 20))]:
        d = docs[i]
        hits.append({
            "source_type": d["source_type"],
            "id": d["id"],
            "title": d["title"],
            "citation": d["citation"],
            "snippet": d["snippet"],
            "rrf_score": round(sc, 4),
            "bm25_score": round(bm25_list[i], 3),
            "semantic_score": round(vec_list[i], 3),
            "meta": d["meta"],
        })

    federated_used = False
    federated_noise_filtered = 0
    top_local_score = hits[0]["rrf_score"] if hits else 0.0
    if enable_federated and (not hits or top_local_score < 0.032):
        from backend.app.services import enterprise_kb_bridge

        fed = enterprise_kb_bridge.federated_search_external_kb(
            conn, query=q, top_k=3, user_role=user_role
        )
        federated_noise_filtered = int(fed.get("filtered_noise_count") or 0)
        fed_hits = fed.get("hits") or []
        if fed_hits:
            federated_used = True
            seen_ids = {h["id"] for h in hits}
            for fh in fed_hits:
                if fh["id"] not in seen_ids:
                    hits.append(fh)
            hits = hits[: max(1, min(top_k, 20))]

    return {
        "query": q,
        "retrieval_mode": "hybrid_bm25_vec_rrf+federated" if federated_used else "hybrid_bm25_vec_rrf",
        "total_candidates": len(docs),
        "hit_count": len(hits),
        "federated_used": federated_used,
        "federated_noise_filtered": federated_noise_filtered,
        "hits": hits,
    }
