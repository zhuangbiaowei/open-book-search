"""AvailabilityService：定时探测访问入口可用性，维护状态与最近验证时间。"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from obs_adapters.registry import AdapterRegistry
from obs_core.models import AccessType, AdapterAccessPoint, Format
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from obs_api.models import AccessPoint, Edition, Resource

logger = logging.getLogger(__name__)


class AvailabilityService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        registry: AdapterRegistry,
        *,
        ingest: Any = None,
        stale_hours: int = 24,
        concurrency: int = 8,
        metrics: Any = None,
    ) -> None:
        self.session_factory = session_factory
        self.registry = registry
        self.ingest = ingest
        self.stale_hours = stale_hours
        self.concurrency = concurrency
        self.metrics = metrics

    async def probe_due(self, limit: int = 200, source_id: str | None = None) -> dict[str, int]:
        cutoff = datetime.now(UTC) - timedelta(hours=self.stale_hours)
        stmt = (
            select(
                AccessPoint.id,
                AccessPoint.url,
                AccessPoint.access_type,
                AccessPoint.format,
                Resource.source_id,
                Edition.work_id,
            )
            .join(Resource, AccessPoint.resource_id == Resource.id)
            .join(Edition, Resource.edition_id == Edition.id)
            .where(
                AccessPoint.status != "broken",
                or_(AccessPoint.last_checked_at.is_(None), AccessPoint.last_checked_at < cutoff),
            )
            .order_by(AccessPoint.last_checked_at.asc().nullsfirst())
            .limit(limit)
        )
        if source_id:
            stmt = stmt.where(Resource.source_id == source_id)
        async with self.session_factory() as session:
            rows = [tuple(row) for row in (await session.execute(stmt)).all()]

        return await self._probe_rows(rows)

    async def _probe_rows(self, rows: list[tuple[Any, ...]]) -> dict[str, int]:
        stats: dict[str, int] = {"checked": 0, "valid": 0, "broken": 0, "unverified": 0, "skipped": 0}
        if not rows:
            return stats

        semaphore = asyncio.Semaphore(self.concurrency)

        async def probe(row: tuple[Any, ...]) -> tuple[tuple[Any, ...], Any]:
            ap_id, url, access_type, fmt, src_id, _work_id = row
            adapter = self.registry.get(src_id)
            if adapter is None or not adapter.config.enabled:
                return row, None
            target = AdapterAccessPoint(
                access_type=AccessType(access_type), url=url, format=Format(fmt)
            )
            async with semaphore:
                try:
                    result = await adapter.check_availability(target)
                except Exception:  # noqa: BLE001
                    logger.exception("probe failed for %s", url)
                    return row, None
            return row, result

        outcomes = await asyncio.gather(*(probe(row) for row in rows), return_exceptions=True)

        affected_works: set[str] = set()
        now = datetime.now(UTC)
        async with self.session_factory() as session:
            for outcome in outcomes:
                if isinstance(outcome, BaseException):
                    stats["skipped"] += 1
                    continue
                row, result = outcome
                if result is None:
                    stats["skipped"] += 1
                    continue
                ap_id, _url, _access_type, _fmt, _src_id, work_id = row
                access_point = await session.get(AccessPoint, ap_id)
                if access_point is None:
                    continue
                access_point.status = result.status.value
                access_point.http_status = result.http_status
                access_point.latency_ms = result.latency_ms
                access_point.last_checked_at = now
                stats["checked"] += 1
                stats[result.status.value] = stats.get(result.status.value, 0) + 1
                if self.metrics is not None:
                    self.metrics.inc_counter(
                        "obs_availability_checks_total", {"status": result.status.value}
                    )
                if work_id:
                    affected_works.add(work_id)
            await session.commit()

        if affected_works and self.ingest is not None:
            await self.ingest.reindex_works(sorted(affected_works))
        return stats

    async def probe_work(self, work_id: str, limit: int = 100) -> dict[str, int]:
        """按需重新验证某个 Work 的全部访问入口（包含 broken，便于恢复）。"""
        stmt = (
            select(
                AccessPoint.id,
                AccessPoint.url,
                AccessPoint.access_type,
                AccessPoint.format,
                Resource.source_id,
                Edition.work_id,
            )
            .join(Resource, AccessPoint.resource_id == Resource.id)
            .join(Edition, Resource.edition_id == Edition.id)
            .where(Edition.work_id == work_id)
            .order_by(AccessPoint.last_checked_at.asc().nullsfirst())
            .limit(limit)
        )
        async with self.session_factory() as session:
            rows = [tuple(row) for row in (await session.execute(stmt)).all()]
        return await self._probe_rows(rows)
