"""企业知识规则表（knowledge_rules）唯一写入仓储。

Wave 4 限界上下文收口：
将 9 个业务服务（aps / aps_orchestrator / autonomy_and_docs / cleaning_orchestrator /
demand_orchestrator / events / governance / importer / proactive）对 knowledge_rules
的直接 INSERT/UPDATE 全部收口至单一仓储。
"""

from __future__ import annotations

import sqlite3


def increment_hit_count(conn: sqlite3.Connection, rule_id: str) -> int:
    cur = conn.execute(
        "UPDATE knowledge_rules SET hit_count = hit_count + 1 WHERE rule_id = ?",
        (str(rule_id),),
    )
    return int(cur.rowcount or 0)


def set_rule_status(conn: sqlite3.Connection, rule_id: str, status: str) -> int:
    cur = conn.execute(
        "UPDATE knowledge_rules SET status = ? WHERE rule_id = ?",
        (str(status), str(rule_id)),
    )
    return int(cur.rowcount or 0)


def insert_rule(
    conn: sqlite3.Connection,
    *,
    rule_id: str,
    category: str,
    description: str,
    condition: str,
    action: str,
    source: str,
    created_at: str,
    status: str = "生效",
    hit_count: int = 1,
    notes: str = "",
) -> None:
    conn.execute(
        """
        INSERT INTO knowledge_rules
        (rule_id, category, description, condition, action, source, created_at, status, hit_count, notes)
        VALUES (?,?,?,?,?,?,?,?,?,?)
        """,
        (
            str(rule_id),
            str(category),
            str(description),
            str(condition),
            str(action),
            str(source),
            str(created_at),
            str(status),
            int(hit_count),
            str(notes),
        ),
    )


def upsert_rule(
    conn: sqlite3.Connection,
    *,
    rule_id: str,
    category: str,
    description: str,
    condition: str,
    action: str,
    source: str,
    created_at: str,
    status: str = "生效",
    hit_count: int = 1,
    notes: str = "",
) -> None:
    conn.execute(
        """
        INSERT INTO knowledge_rules
        (rule_id, category, description, condition, action, source, created_at, status, hit_count, notes)
        VALUES (?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(rule_id) DO UPDATE SET
            category=excluded.category,
            description=excluded.description,
            condition=excluded.condition,
            action=excluded.action,
            source=excluded.source,
            created_at=excluded.created_at,
            status=excluded.status,
            hit_count=excluded.hit_count,
            notes=excluded.notes
        """,
        (
            str(rule_id),
            str(category),
            str(description),
            str(condition),
            str(action),
            str(source),
            str(created_at),
            str(status),
            int(hit_count),
            str(notes),
        ),
    )


# ── 2. kb_chunks (Wave 12) ───────────────────────────────────────────────────


def delete_kb_chunks_by_doc(conn: sqlite3.Connection, doc_id: str) -> int:
    cur = conn.execute("DELETE FROM kb_chunks WHERE doc_id = ?", (str(doc_id),))
    return int(cur.rowcount or 0)


def insert_kb_chunk(
    conn: sqlite3.Connection,
    *,
    chunk_id: str,
    doc_id: str,
    filename: str,
    section_title: str,
    page_no: int,
    chunk_index: int,
    content: str,
    keywords: str,
    embedding_json: str,
    created_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO kb_chunks
        (chunk_id, doc_id, filename, section_title, page_no, chunk_index, content, keywords, embedding_json, created_at)
        VALUES (?,?,?,?,?,?,?,?,?,?)
        """,
        (
            str(chunk_id), str(doc_id), str(filename), str(section_title), int(page_no),
            int(chunk_index), str(content), str(keywords), str(embedding_json), str(created_at),
        ),
    )


def deactivate_rules_by_source_doc(conn: sqlite3.Connection, doc_id: str) -> int:
    """#092: 作废制度文档时级联停用关联知识规则。"""
    did = str(doc_id or "").strip()
    if not did:
        return 0
    try:
        cur = conn.execute(
            "UPDATE knowledge_rules SET is_active = 0 WHERE source_doc_id = ? OR source_doc = ?",
            (did, did),
        )
        return int(cur.rowcount or 0)
    except sqlite3.OperationalError:
        cur = conn.execute("UPDATE knowledge_rules SET is_active = 0 WHERE source_doc = ?", (did,))
        return int(cur.rowcount or 0)
