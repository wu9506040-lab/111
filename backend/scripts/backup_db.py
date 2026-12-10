"""数据库在线自动备份与轮转脚本（同时支持 SQLite 在线 .backup() 与 PostgreSQL pg_dump）。

用法：
    python backend/scripts/backup_db.py --keep 14
"""

from __future__ import annotations

import argparse
import gzip
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.config import get_settings
from backend.app.db.adapter import is_pg_dsn


def backup_sqlite(src: Path, out_dir: Path) -> Path:
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    raw_dst = out_dir / f"platform_{ts}.db"
    gz_dst = out_dir / f"platform_{ts}.db.gz"
    src_conn = sqlite3.connect(str(src))
    dst_conn = sqlite3.connect(str(raw_dst))
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()
    with raw_dst.open("rb") as f_in, gzip.open(gz_dst, "wb") as f_out:
        shutil.copyfileobj(f_in, f_out)
    raw_dst.unlink(missing_ok=True)
    return gz_dst


def backup_postgres(dsn: str, out_dir: Path) -> Path:
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    gz_dst = out_dir / f"platform_pg_{ts}.sql.gz"
    proc = subprocess.run(["pg_dump", dsn], capture_output=True, check=True)
    with gzip.open(gz_dst, "wb") as f_out:
        f_out.write(proc.stdout)
    return gz_dst


def rotate_backups(out_dir: Path, keep: int) -> int:
    files = sorted(out_dir.glob("platform_*.gz"), key=lambda p: p.stat().st_mtime, reverse=True)
    removed = 0
    for old in files[keep:]:
        old.unlink(missing_ok=True)
        removed += 1
    return removed


def main() -> None:
    parser = argparse.ArgumentParser(description="Automated online database backup & rotation")
    parser.add_argument("--keep", type=int, default=14, help="Keep latest N backups")
    args = parser.parse_args()

    settings = get_settings()
    out_dir = settings.var_dir / "backups"
    out_dir.mkdir(parents=True, exist_ok=True)

    if is_pg_dsn(settings.database_url):
        dst = backup_postgres(settings.database_url, out_dir)
    else:
        dst = backup_sqlite(settings.db_path, out_dir)
    removed = rotate_backups(out_dir, max(1, args.keep))
    print(f"备份完成：{dst}（清理旧备份 {removed} 份）")


if __name__ == "__main__":
    main()
