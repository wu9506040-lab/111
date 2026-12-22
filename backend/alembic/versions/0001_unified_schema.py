"""Unified schema baseline covering all v1-v14.2 business tables (SQLite & PostgreSQL 15+).

Revision ID: 0001_unified_schema
Revises: None
Create Date: 2026-12-22 20:00:00
"""

from __future__ import annotations

from pathlib import Path

from alembic import op
import sqlalchemy as sa

revision = "0001_unified_schema"
down_revision = None
branch_labels = None
depends_on = None


def _split_sql_statements(sql_text: str) -> list[str]:
    """Split DDL script into individual statements, stripping full-line SQL comments."""
    lines = [ln for ln in sql_text.splitlines() if not ln.strip().startswith("--")]
    cleaned = "\n".join(lines)
    return [stmt.strip() for stmt in cleaned.split(";") if stmt.strip()]


def upgrade() -> None:
    bind = op.get_bind()
    dialect_name = bind.dialect.name if bind is not None else "sqlite"
    db_dir = Path(__file__).resolve().parents[2] / "app" / "db"
    schema_file = db_dir / ("schema_pg.sql" if dialect_name == "postgresql" else "schema.sql")
    sql_text = schema_file.read_text(encoding="utf-8")
    for stmt in _split_sql_statements(sql_text):
        op.execute(sa.text(stmt))


def downgrade() -> None:
    # Non-destructive baseline migration: do not drop production business tables on downgrade.
    pass
