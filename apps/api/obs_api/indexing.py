"""索引重建：由数据库事实数据重建派生索引（架构文档 §5.4）。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from obs_index.build import build_work_doc
from obs_index.pg_index import PgSearchIndex
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from obs_api.models import Work
from obs_api.repositories import load_work_domains

BATCH_SIZE = 200


def _chunks(items: Sequence[str], size: int = BATCH_SIZE) -> list[list[str]]:
    return [list(items[i : i + size]) for i in range(0, len(items), size)]


async def rebuild_index(
    session_factory: async_sessionmaker[AsyncSession],
    index: PgSearchIndex,
    alias_table: Any = None,
) -> dict[str, int]:
    async with session_factory() as session:
        all_ids = [str(work_id) for work_id in (await session.execute(select(Work.id))).scalars().all()]

    indexed = 0
    for chunk in _chunks(all_ids):
        async with session_factory() as session:
            works = await load_work_domains(session, chunk)
        docs = [build_work_doc(work, alias_table) for work in works]
        if docs:
            await index.index(docs)
            indexed += len(docs)

    db_ids = set(all_ids)
    index_ids = await index.list_work_ids()
    orphan_ids = sorted(index_ids - db_ids)
    if orphan_ids:
        await index.delete(orphan_ids)

    return {"works": len(all_ids), "indexed": indexed, "orphans_removed": len(orphan_ids)}
