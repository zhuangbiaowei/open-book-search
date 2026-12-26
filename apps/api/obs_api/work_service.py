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
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        settings: Any = None,
        swarmholler: Any = None,
    ) -> None:
        self.session_factory = session_factory
        self.settings = settings
        self.swarmholler = swarmholler

    def download_capability(
        self,
        catalog: str,
        md5: str | None = None,
        source_id: str | None = None,
    ) -> tuple[bool, str | None]:
        mode = getattr(self.settings, "mode", "private") if self.settings is not None else "private"
        if mode != "private":
            return False, "private_mode_required"
        if self.swarmholler is None:
            return False, "cli_missing"
        return self.swarmholler.resource_ready(catalog, md5=md5, source_id=source_id)

    async def get_work(self, work_id: str) -> dict[str, Any] | None:
        async with self.session_factory() as session:
            work = await get_work_domain(session, work_id)
            if work is None:
                return None
            sources = await source_rows(session)
            payload = serialize_work_detail(work, sources, self.download_capability)
            if work.id != work_id:
                payload["redirected_from"] = work_id
            return payload

    async def get_edition(self, edition_id: str) -> dict[str, Any] | None:
        async with self.session_factory() as session:
            edition = await get_edition_domain(session, edition_id)
            if edition is None:
                return None
            sources = await source_rows(session)
            return serialize_edition_detail(edition, sources, self.download_capability)

    async def resolve_redirect(self, work_id: str) -> str:
        async with self.session_factory() as session:
            return await resolve_work_merge(session, work_id)
