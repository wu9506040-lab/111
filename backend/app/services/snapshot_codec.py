"""快照编解码、保留裁剪与列交集安全批量还原公共工具（#032/#033/#059）。"""
from __future__ import annotations

import base64
import gzip
import json
import os
from typing import Any

from backend.app.db.adapter import safe_ident, table_columns

_GZIP_PREFIX = "gzip:"


def encode_json_snapshot(data: Any) -> str:
    raw = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
    if len(raw) < 2048:
        return raw.decode("utf-8")
    return _GZIP_PREFIX + base64.b64encode(gzip.compress(raw, compresslevel=6)).decode("ascii")


def decode_json_snapshot(raw_text: str | None, default: Any) -> Any:
    s = str(raw_text or "")
    if not s:
        return default
    if s.startswith(_GZIP_PREFIX):
        return json.loads(gzip.decompress(base64.b64decode(s[len(_GZIP_PREFIX):].encode("ascii"))).decode("utf-8"))
    return json.loads(s)


def prune_snapshot_table(conn: Any, table: str, id_col: str, env_var: str, default_keep: int) -> None:
    tbl, pk = safe_ident(table), safe_ident(id_col)
    max_keep = max(10, int(os.environ.get(env_var, str(default_keep)) or default_keep))
    rows = conn.execute(f"SELECT {pk} FROM {tbl} ORDER BY created_at DESC, {pk} DESC").fetchall()
    if len(rows) > max_keep:
        ids = [str(r[pk]) for r in rows[max_keep:]]
        ph = ",".join("?" for _ in ids)
        conn.execute(f"DELETE FROM {tbl} WHERE {pk} IN ({ph})", ids)


def restore_rows_batch(conn: Any, table: str, saved_rows: list[dict[str, Any]]) -> None:
    tbl = safe_ident(table)
    conn.execute(f"DELETE FROM {tbl}")
    if not saved_rows:
        return
    live_cols = table_columns(conn, tbl)
    cols = [safe_ident(c) for c in saved_rows[0].keys() if (not live_cols or c in live_cols)]
    if not cols:
        return
    sql_ins = f"INSERT INTO {tbl} ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})"
    batch = [tuple(row.get(c) for c in cols) for row in saved_rows]
    if hasattr(conn, "executemany"):
        conn.executemany(sql_ins, batch)
    else:
        for params in batch:
            conn.execute(sql_ins, params)
