"""Alembic migration environment supporting both PostgreSQL 15+ (DATABASE_URL) and SQLite (PLATFORM_DB_PATH)."""

from __future__ import annotations

import os
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = None


def resolve_database_url() -> str:
    """Resolve SQLAlchemy URL from DATABASE_URL or PLATFORM_DB_PATH (falling back to var/platform.db)."""
    db_url = os.environ.get("DATABASE_URL", "").strip()
    if db_url:
        if db_url.startswith("postgres://"):
            return db_url.replace("postgres://", "postgresql+psycopg://", 1)
        if db_url.startswith("postgresql://") and "+psycopg" not in db_url:
            return db_url.replace("postgresql://", "postgresql+psycopg://", 1)
        return db_url

    db_path = os.environ.get("PLATFORM_DB_PATH", "").strip()
    if db_path:
        resolved = Path(db_path).resolve()
    else:
        repo_root = Path(__file__).resolve().parents[2]
        resolved = (repo_root / "var" / "platform.db").resolve()
    return f"sqlite:///{resolved.as_posix()}"


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    url = resolve_database_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""
    section = config.get_section(config.config_ini_section) or {}
    section["sqlalchemy.url"] = resolve_database_url()
    connectable = engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
