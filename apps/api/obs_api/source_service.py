"""SourceService：数据源清单与健康状态（/api/v1/sources）。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from obs_adapters.registry import AdapterRegistry
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from obs_api.models import SyncState
from obs_api.repositories import ensure_sources, source_rows


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


class SourceService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        registry: AdapterRegistry,
    ) -> None:
        self.session_factory = session_factory
        self.registry = registry

    async def ensure_registered(self) -> None:
        async with self.session_factory() as session:
            await ensure_sources(session, self.registry.manifests())
            await session.commit()

    async def list_sources(self) -> list[dict[str, Any]]:
        async with self.session_factory() as session:
            await ensure_sources(session, self.registry.manifests())
            await session.commit()
            rows = await source_rows(session)
            sync_rows = {
                row.source_id: row
                for row in (await session.execute(select(SyncState))).scalars().all()
            }

        result: list[dict[str, Any]] = []
        for adapter in self.registry.all():
            manifest = adapter.manifest
            row = rows.get(manifest.id)
            result.append(
                {
                    "id": manifest.id,
                    "name": manifest.name,
                    "kind": manifest.kind.value,
                    "description": manifest.description,
                    "homepage": manifest.homepage,
                    "languages": list(manifest.languages),
                    "book_types": list(manifest.book_types),
                    "search_fields": list(manifest.search_fields),
                    "supports_bulk_sync": manifest.supports_bulk_sync,
                    "supports_live_search": manifest.supports_live_search,
                    "requires_auth": manifest.requires_auth,
                    "rate_limit": {
                        "requests_per_minute": manifest.rate_limit.requests_per_minute,
                        "burst": manifest.rate_limit.burst,
                    },
                    "metadata_license": manifest.metadata_license,
                    "access_types": [a.value for a in manifest.access_types],
                    "version": manifest.version,
                    "enabled": adapter.config.enabled,
                    "health": {
                        "status": row.health_status if row else "unknown",
                        "last_health_at": _iso(row.last_health_at) if row else None,
                        "last_error": row.last_error if row else None,
                    },
                    "sync": (
                        {
                            "status": sync_row.status,
                            "cursor": sync_row.cursor,
                            "checkpoint_at": _iso(sync_row.checkpoint_at),
                            "last_error": sync_row.last_error,
                        }
                        if (sync_row := sync_rows.get(manifest.id)) is not None
                        else None
                    ),
                }
            )
        return result
