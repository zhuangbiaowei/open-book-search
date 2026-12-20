"""WorkService / EditionService：详情查询（读库，不依赖外部源）。"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from obs_api.repositories import (
    get_edition_domain,
    get_work_domain,
    resolve_work_merge,
    source_rows,
)
from obs_api.serializers import serialize_edition_detail, serialize_work_detail


class WorkService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self.session_factory = session_factory

    async def get_work(self, work_id: str) -> dict[str, Any] | None:
        async with self.session_factory() as session:
            work = await get_work_domain(session, work_id)
            if work is None:
                return None
            sources = await source_rows(session)
            payload = serialize_work_detail(work, sources)
            if work.id != work_id:
                payload["redirected_from"] = work_id
            return payload

    async def get_edition(self, edition_id: str) -> dict[str, Any] | None:
        async with self.session_factory() as session:
            edition = await get_edition_domain(session, edition_id)
            if edition is None:
                return None
            sources = await source_rows(session)
            return serialize_edition_detail(edition, sources)

    async def resolve_redirect(self, work_id: str) -> str:
        async with self.session_factory() as session:
            return await resolve_work_merge(session, work_id)
