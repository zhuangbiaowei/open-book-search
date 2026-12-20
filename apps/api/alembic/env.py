"""Alembic 环境：从 OBS_DATABASE_URL 读取连接串，异步迁移。"""

from __future__ import annotations

import asyncio
from logging.config import fileConfig

from alembic import context
from obs_api.models import Base
from obs_api.settings import Settings
from obs_index.pg_index import index_metadata
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import async_engine_from_config

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _database_url() -> str:
    return Settings().database_url


def run_migrations_offline() -> None:
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    section = config.get_section(config.config_ini_section) or {}
    section["sqlalchemy.url"] = _database_url()
    connectable = async_engine_from_config(
        section, prefix="sqlalchemy.", poolclass=pool.NullPool
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


# 附带索引表 metadata，便于 autogenerate 时可见（实际建表由 0001 迁移完成）
_ = index_metadata

if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
