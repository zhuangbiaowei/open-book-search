"""SyncService：批量元数据同步（游标持久化、断点续跑、健康状态维护）。"""

from __future__ import annotations

import logging
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

from obs_adapters.registry import AdapterRegistry
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from obs_api.errors import NotFoundError, OBSException
from obs_api.ingest import IngestService
from obs_api.models import SyncState
from obs_api.repositories import update_source_health

logger = logging.getLogger(__name__)


@dataclass
class SyncStats:
    source_id: str
    batches: int = 0
    records: int = 0
    ingested: int = 0
    created_works: int = 0
    cursor: str | None = None
    done: bool = False
    status: str = "idle"
    error: str | None = None

    def as_dict(self) -> dict:
        return asdict(self)


class SyncService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        registry: AdapterRegistry,
        ingest: IngestService,
        max_run_seconds: float = 120.0,
    ) -> None:
        self.session_factory = session_factory
        self.registry = registry
        self.ingest = ingest
        self.max_run_seconds = max_run_seconds

    async def sync_source(
        self, source_id: str, max_batches: int = 5, max_seconds: float | None = None
    ) -> dict:
        """同步单个数据源。

        健壮性：
        - OAI resumptionToken 过期（badResumptionToken）：清空游标从头重跑一次（幂等）；
        - 单次运行时间上限（默认 120s）：到时优雅停止，状态记为 paused，下一轮凭游标续跑；
        - 任何批次失败：状态记 error + 数据源健康状态（401 → needs_auth），游标保留在最后一次成功位置。
        """
        adapter = self.registry.get(source_id)
        if adapter is None:
            raise NotFoundError("OBS-SRC-001", f"unknown source: {source_id}")
        if not adapter.manifest.supports_bulk_sync:
            raise OBSException("OBS-SRC-002", f"source does not support bulk sync: {source_id}", 400)

        stats = SyncStats(source_id=source_id)
        async with self.session_factory() as session:
            state = await session.get(SyncState, source_id)
            if state is None:
                state = SyncState(source_id=source_id, status="idle")
                session.add(state)
                await session.flush()
            cursor = state.cursor
            state.status = "running"
            state.last_error = None
            await update_source_health(session, source_id, "syncing")
            await session.commit()

        time_budget = self.max_run_seconds if max_seconds is None else max_seconds
        started = time.monotonic()
        batches_done = 0
        reset_attempted = False
        while batches_done < max(1, max_batches):
            if time_budget is not None and (time.monotonic() - started) > time_budget:
                stats.status = "paused"
                logger.info("sync %s paused: time budget %.1fs reached", source_id, time_budget)
                break
            try:
                batch = await adapter.sync_metadata(cursor)
            except Exception as exc:  # noqa: BLE001 - 记录失败状态并安全返回
                error_text = str(exc)[:2000] or type(exc).__name__
                if "badResumptionToken" in error_text and cursor is not None and not reset_attempted:
                    reset_attempted = True
                    logger.warning(
                        "sync %s: resumptionToken expired; restarting from scratch", source_id
                    )
                    cursor = None
                    async with self.session_factory() as session:
                        state = await session.get(SyncState, source_id)
                        if state is not None:
                            state.cursor = None
                            state.last_error = "resumptionToken expired; restarting"
                            await session.commit()
                    continue
                health = "needs_auth" if getattr(exc, "status_code", None) == 401 else "error"
                async with self.session_factory() as session:
                    state = await session.get(SyncState, source_id)
                    if state is not None:
                        state.status = "error"
                        state.last_error = error_text
                        state.checkpoint_at = datetime.now(UTC)
                    await update_source_health(session, source_id, health, error_text)
                    await session.commit()
                stats.status = "error"
                stats.error = error_text
                logger.warning("sync failed for %s: %s", source_id, error_text)
                return stats.as_dict()

            results = await self.ingest.ingest_records(batch.records, actor=f"sync:{source_id}")
            batches_done += 1
            stats.batches += 1
            stats.records += len(batch.records)
            stats.ingested += len(results)
            stats.created_works += sum(1 for result in results if result.created_work)

            cursor = None if batch.done else batch.next_cursor
            stats.cursor = cursor
            stats.done = batch.done

            async with self.session_factory() as session:
                state = await session.get(SyncState, source_id)
                if state is not None:
                    state.cursor = cursor
                    state.status = "running"
                    state.checkpoint_at = datetime.now(UTC)
                    state.last_error = None
                    await session.commit()

            if batch.done or not batch.next_cursor:
                stats.done = True
                break

        if stats.status != "paused":
            stats.status = "idle" if stats.done else "paused"
        async with self.session_factory() as session:
            state = await session.get(SyncState, source_id)
            if state is not None:
                state.status = stats.status
                await session.commit()
            await update_source_health(session, source_id, "ok")
            await session.commit()
        return stats.as_dict()

    async def sync_all(self, max_batches: int = 5) -> list[dict]:
        results: list[dict] = []
        for adapter in self.registry.enabled():
            if not adapter.manifest.supports_bulk_sync:
                continue
            try:
                results.append(await self.sync_source(adapter.source_id, max_batches=max_batches))
            except Exception as exc:  # noqa: BLE001
                logger.exception("sync_all: source %s failed", adapter.source_id)
                results.append({"source_id": adapter.source_id, "status": "error", "error": str(exc)[:500]})
        return results

    async def states(self) -> list[dict]:
        from sqlalchemy import select

        async with self.session_factory() as session:
            rows = (await session.execute(select(SyncState))).scalars().all()
        return [
            {
                "source_id": row.source_id,
                "cursor": row.cursor,
                "status": row.status,
                "last_error": row.last_error,
                "checkpoint_at": row.checkpoint_at.isoformat() if row.checkpoint_at else None,
            }
            for row in rows
        ]
