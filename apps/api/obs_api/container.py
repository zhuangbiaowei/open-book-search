"""组合根（composition root）：按配置装配引擎、缓存、连接器、索引与各服务。

API 进程、CLI、worker 与测试共用同一装配逻辑。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any

from obs_adapters.config import load_source_configs
from obs_adapters.registry import (
    AdapterRegistry,
    load_builtin_adapters,
    load_entry_point_adapters,
)
from obs_adapters.resilience import InMemoryCircuitBreaker, TokenBucketLimiter
from obs_core.aliases import AliasTable, load_alias_table
from obs_core.config import load_ranking_config, load_resolve_config
from obs_core.rank import RankingConfig
from obs_core.resolver import ResolveConfig
from obs_index.pg_index import PgSearchIndex
from sqlalchemy import text

from obs_api.availability import AvailabilityService
from obs_api.cache import InMemoryCache, RedisCache
from obs_api.db import make_engine, make_session_factory
from obs_api.feedback_service import FeedbackService
from obs_api.indexing import rebuild_index
from obs_api.ingest import IngestService
from obs_api.resilience import RedisCircuitBreaker, RedisRateLimiter
from obs_api.search_service import SearchService
from obs_api.settings import Settings
from obs_api.source_service import SourceService
from obs_api.sync_service import SyncService
from obs_api.work_service import WorkService

logger = logging.getLogger(__name__)


class Container:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings()
        self.engine: Any = None
        self.session_factory: Any = None
        self.redis: Any = None
        self.registry: AdapterRegistry | None = None
        self.index: PgSearchIndex | None = None
        self.cache: Any = None
        self.ingest: IngestService | None = None
        self.search_service: SearchService | None = None
        self.work_service: WorkService | None = None
        self.source_service: SourceService | None = None
        self.sync_service: SyncService | None = None
        self.availability: AvailabilityService | None = None
        self.feedback_service: FeedbackService | None = None
        self.ranking_config: RankingConfig | None = None
        self.resolve_config: ResolveConfig | None = None
        self.alias_table: AliasTable | None = None
        self.started = False

    async def startup(self) -> None:
        if self.started:
            return
        settings = self.settings
        self.engine = make_engine(settings.database_url)
        self.session_factory = make_session_factory(self.engine)

        # Redis 可选：不可用时回退进程内缓存/限流/熔断
        redis_client = None
        try:
            import redis.asyncio as aioredis

            client = aioredis.from_url(
                settings.redis_url,
                decode_responses=True,
                socket_timeout=0.5,
                socket_connect_timeout=0.5,
            )
            await asyncio.wait_for(client.ping(), timeout=1.0)
            redis_client = client
            self.redis = client
        except Exception:  # noqa: BLE001 - Redis 不可用时静默降级
            logger.info("redis unavailable; falling back to in-memory cache/limiter/breaker")

        if redis_client is not None:
            limiter: Any = RedisRateLimiter(redis_client)
            breaker: Any = RedisCircuitBreaker(redis_client)
            self.cache = RedisCache(redis_client)
        else:
            limiter = TokenBucketLimiter()
            breaker = InMemoryCircuitBreaker()
            self.cache = InMemoryCache()

        configs = load_source_configs(settings.sources_config_path)
        self.registry = load_builtin_adapters(configs, limiter=limiter, breaker=breaker)
        load_entry_point_adapters(self.registry, configs, limiter=limiter, breaker=breaker)

        self.ranking_config = load_ranking_config(settings.ranking_config_path)
        self.resolve_config = load_resolve_config(settings.resolve_config_path)
        self.alias_table = load_alias_table(settings.aliases_config_path)

        self.index = PgSearchIndex(self.engine)
        self.ingest = IngestService(
            self.session_factory,
            self.index,
            self.resolve_config,
            self.registry.manifest_map(),
            settings.source_record_ttl_days,
            self.alias_table,
        )
        self.search_service = SearchService(
            settings=settings,
            session_factory=self.session_factory,
            index=self.index,
            registry=self.registry,
            ingest=self.ingest,
            cache=self.cache,
            ranking_config=self.ranking_config,
            resolve_config=self.resolve_config,
            alias_table=self.alias_table,
        )
        self.work_service = WorkService(self.session_factory)
        self.source_service = SourceService(self.session_factory, self.registry)
        self.sync_service = SyncService(self.session_factory, self.registry, self.ingest)
        self.availability = AvailabilityService(
            self.session_factory,
            self.registry,
            ingest=self.ingest,
            stale_hours=settings.availability_stale_hours,
        )
        self.feedback_service = FeedbackService(
            self.session_factory, self.registry, settings
        )
        self.started = True

    async def shutdown(self) -> None:
        if self.registry is not None:
            await self.registry.aclose()
        if self.redis is not None:
            with contextlib.suppress(Exception):
                await self.redis.aclose()
        if self.engine is not None:
            await self.engine.dispose()
        self.started = False

    async def ensure_sources(self) -> None:
        if self.source_service is not None:
            await self.source_service.ensure_registered()

    async def rebuild_index(self) -> dict[str, int]:
        assert self.index is not None
        return await rebuild_index(self.session_factory, self.index, self.alias_table)

    async def health(self) -> dict[str, Any]:
        checks: dict[str, Any] = {}
        db_ok = False
        try:
            async with self.engine.connect() as conn:
                await asyncio.wait_for(conn.execute(text("SELECT 1")), timeout=1.5)
            db_ok = True
            checks["db"] = "ok"
        except Exception as exc:  # noqa: BLE001
            checks["db"] = f"error: {type(exc).__name__}"
        redis_ok = False
        if self.redis is not None:
            try:
                await asyncio.wait_for(self.redis.ping(), timeout=1.0)
                redis_ok = True
                checks["redis"] = "ok"
            except Exception:  # noqa: BLE001
                checks["redis"] = "error"
        else:
            checks["redis"] = "disabled"
        status = "ok" if db_ok else "degraded"
        return {
            "status": status,
            "checks": checks,
            "mode": self.settings.mode,
            "version": "0.1.0",
            "redis_available": redis_ok,
        }
