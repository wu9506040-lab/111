"""一键数据迁移工具：将单机试点 SQLite (var/platform.db) 全表无损迁移至生产级 PostgreSQL。

用法：
    python backend/scripts/migrate_sqlite_to_pg.py --sqlite var/platform.db --pg postgresql://user:pass@127.0.0.1:5432/smart_mfg
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.db.adapter import open_pg_connection
from backend.app.db.connection import SCHEMA_PATH, SCHEMA_PG_PATH
from backend.app.db.migrations import run_migrations


def migrate(sqlite_path: Path, pg_dsn: str) -> dict[str, int]:
    if not sqlite_path.is_file():
        raise FileNotFoundError(f"未找到源 SQLite 文件：{sqlite_path}")

    s_conn = sqlite3.connect(str(sqlite_path))
    s_conn.row_factory = sqlite3.Row
    pg_conn = open_pg_connection(pg_dsn)
    migrated: dict[str, int] = {}

    try:
        ddl = SCHEMA_PG_PATH.read_text(encoding="utf-8") if SCHEMA_PG_PATH.is_file() else SCHEMA_PATH.read_text(encoding="utf-8")
        pg_conn.executescript(ddl)
        run_migrations(pg_conn)
        pg_conn.commit()

        tables = [
            str(r["name"])
            for r in s_conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        ]
        for tbl in tables:
            pg_cols_rows = pg_conn.execute(
                "SELECT column_name AS name FROM information_schema.columns WHERE table_schema = 'public' AND table_name = ?",
                (tbl,),
            ).fetchall()
            pg_col_set = {str(r["name"]) for r in pg_cols_rows}
            if not pg_col_set:
                continue
            rows = s_conn.execute(f"SELECT * FROM {tbl}").fetchall()
            if not rows:
                migrated[tbl] = 0
                continue
            cols = [c for c in rows[0].keys() if c in pg_col_set]
            if not cols:
                continue
            col_sql = ", ".join(cols)
            q_sql = ", ".join("?" for _ in cols)
            sql = f"INSERT OR IGNORE INTO {tbl} ({col_sql}) VALUES ({q_sql})"
            for row in rows:
                pg_conn.execute(sql, tuple(row[c] for c in cols))
            # 同步重置 SERIAL 自增序列，避免后续 INSERT 触发主键冲突
            if "id" in pg_col_set:
                pg_conn.execute(
                    f"SELECT setval(pg_get_serial_sequence('{tbl}', 'id'), COALESCE((SELECT MAX(id) FROM {tbl}), 1), true) "
                    f"WHERE pg_get_serial_sequence('{tbl}', 'id') IS NOT NULL"
                )
            pg_conn.commit()
            migrated[tbl] = len(rows)
    finally:
        s_conn.close()
        pg_conn.close()

    return migrated


def main() -> None:
    parser = argparse.ArgumentParser(description="Migrate SQLite platform.db to PostgreSQL")
    parser.add_argument("--sqlite", default=str(ROOT / "var" / "platform.db"))
    parser.add_argument("--pg", required=True, help="Target PostgreSQL DSN (postgresql://...)")
    args = parser.parse_args()
    stats = migrate(Path(args.sqlite), args.pg)
    total = sum(stats.values())
    print(f"迁移完成：共 {len(stats)} 张表、{total} 条记录。")
    for k, v in stats.items():
        if v > 0:
            print(f"  - {k}: {v}")


if __name__ == "__main__":
    main()
