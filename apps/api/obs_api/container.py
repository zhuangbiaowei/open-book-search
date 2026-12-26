"""组合根（composition root）：按配置装配引擎、缓存、连接器、索引与各服务。

API 进程、CLI、worker 与测试共用同一装配逻辑。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from datetime import UTC, datetime
from pathlib import Path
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
from obs_api.discovery import ResourceDiscoveryService
from obs_api.feedback_service import FeedbackService
from obs_api.indexing import rebuild_index
from obs_api.ingest import IngestService
from obs_api.metrics import Metrics
from obs_api.resilience import RedisCircuitBreaker, RedisRateLimiter
from obs_api.search_service import SearchService
from obs_api.settings import Settings
from obs_api.source_service import SourceService
from obs_api.swarmholler_service import SwarmhollerService
from obs_api.sync_service import SyncService
from obs_api.translation import TranslationLookup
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
        self.discovery: ResourceDiscoveryService | None = None
        self.swarmholler: SwarmhollerService | None = None
        self._background_tasks: set[Any] = set()
        self.translation_lookup: TranslationLookup | None = None
        self.ranking_config: RankingConfig | None = None
        self.resolve_config: ResolveConfig | None = None
        self.alias_table: AliasTable | None = None
        self.started = False
        self.metrics = Metrics()
        self._describe_metrics()

    def _describe_metrics(self) -> None:
        m = self.metrics
        m.describe("obs_search_requests_total", "Search requests by outcome/partial", "counter")
        m.describe("obs_search_cache_hits_total", "Search responses served from cache", "counter")
        m.describe("obs_search_duration_seconds", "Search duration by stage (parse/index/federation/...)", "histogram")
        m.describe("obs_source_requests_total", "Live source requests by outcome", "counter")
        m.describe("obs_source_duration_seconds", "Live source latency per source", "histogram")
        m.describe("obs_availability_checks_total", "Availability probe results by status", "counter")
        m.describe("obs_discovery_requests_total", "Resource discovery requests by outcome", "counter")
        m.describe("obs_discovery_duration_seconds", "Resource discovery latency by outcome", "histogram")
        m.describe("obs_index_docs_total", "Indexed work documents", "gauge")
        m.describe("obs_source_health", "Source health status (1 = current status)", "gauge")
        m.describe("obs_source_circuit_state", "Source circuit breaker state (1 = open)", "gauge")
        m.describe("obs_sync_lag_seconds", "Seconds since last sync checkpoint", "gauge")
        m.describe("obs_access_points_total", "Access points by status", "gauge")
        m.describe("obs_index_rebuild_duration_seconds", "Index rebuild duration", "histogram")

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
        self._limiter = limiter
        self.registry = load_builtin_adapters(configs, limiter=limiter, breaker=breaker)
        load_entry_point_adapters(self.registry, configs, limiter=limiter, breaker=breaker)

        swarm_adapter = self.registry.get("swarmholler")
        swarm_options = swarm_adapter.config.options if swarm_adapter is not None else {}
        env_catalog = swarm_options.get("catalog_dir_env")
        swarm_catalog_dir = (
            os.environ.get(str(env_catalog))
            if env_catalog and os.environ.get(str(env_catalog))
            else swarm_options.get("catalog_dir", "/home/zhuangbiaowei/Projects/swarmholler")
        )
        cli_option = swarm_options.get("cli_path")
        cli_path = (
            Path(str(cli_option))
            if cli_option
            else Path(str(swarm_catalog_dir)) / "swarmholler"
        )
        download_option = swarm_options.get("download_dir")
        download_dir = (
            Path(str(download_option))
            if download_option
            else Path(str(swarm_catalog_dir)) / "downloads"
        )
        self.swarmholler = SwarmhollerService(
            catalog_dir=str(swarm_catalog_dir),
            cli_path=cli_path,
            download_dir=download_dir,
            download_enabled=bool(swarm_options.get("download_enabled", True)),
            search_timeout_seconds=float(swarm_options.get("search_timeout_seconds", 30.0)),
            stall_timeout_seconds=float(swarm_options.get("stall_timeout_seconds", 180.0)),
        )

        self.ranking_config = load_ranking_config(settings.ranking_config_path)
        self.resolve_config = load_resolve_config(settings.resolve_config_path)
        self.alias_table = load_alias_table(settings.aliases_config_path)
        self.translation_lookup = TranslationLookup(
            enabled=settings.enable_translation_lookup,
            timeout_seconds=settings.translation_timeout_seconds,
        )

        self.index = PgSearchIndex(self.engine)
        self.ingest = IngestService(
            self.session_factory,
            self.index,
            self.resolve_config,
            self.registry.manifest_map(),
            settings.source_record_ttl_days,
            self.alias_table,
        )
        self.discovery = ResourceDiscoveryService(
            self.session_factory,
            self.registry,
            self.ingest,
            self.alias_table,
            self.resolve_config,
            settings,
            metrics=self.metrics,
            translation_lookup=self.translation_lookup,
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
            metrics=self.metrics,
            translation_lookup=self.translation_lookup,
            discovery=self.discovery,
            swarmholler=self.swarmholler,
        )
        self.work_service = WorkService(
            self.session_factory, settings=settings, swarmholler=self.swarmholler
        )
        self.source_service = SourceService(self.session_factory, self.registry)
        self.sync_service = SyncService(self.session_factory, self.registry, self.ingest)
        self.availability = AvailabilityService(
            self.session_factory,
            self.registry,
            ingest=self.ingest,
            stale_hours=settings.availability_stale_hours,
            metrics=self.metrics,
        )
        self.feedback_service = FeedbackService(
            self.session_factory, self.registry, settings
        )
        self.started = True

    async def shutdown(self) -> None:
        for task in list(self._background_tasks):
            task.cancel()
        if self._background_tasks:
            await asyncio.gather(*self._background_tasks, return_exceptions=True)
            self._background_tasks.clear()
        if self.swarmholler is not None:
            await self.swarmholler.shutdown()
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

    def config_mtimes(self) -> dict[str, float]:
        paths = (
            self.settings.sources_config_path,
            self.settings.ranking_config_path,
            self.settings.resolve_config_path,
            self.settings.aliases_config_path,
        )
        return {str(path): path.stat().st_mtime if path.exists() else 0.0 for path in paths}

    async def reload_config(self) -> dict[str, Any]:
        """热加载配置（不重启）：sources.yaml / ranking.yaml / resolve.yaml / aliases.yaml。

        - 数据源：更新 enabled / timeout_ms / rate_limit / options / base_url / 凭据引用，并重配限流器；
        - 排序与归并参数：替换 SearchService/Ranker/IngestService 使用的配置对象；
        - 别名表：替换 planner / ranker / ingest 的别名表引用。
        """
        from obs_api.repositories import ensure_sources

        settings = self.settings
        source_changes: dict[str, bool] = {}
        configs = load_source_configs(settings.sources_config_path)
        limiter = getattr(self, "_limiter", None)
        if self.registry is None:
            raise RuntimeError("container not started")
        # 发现新安装的第三方连接器（entry point 组 obs.adapters；已注册的 id 会跳过）
        try:
            load_entry_point_adapters(
                self.registry, configs, limiter=limiter, breaker=getattr(self, "_breaker", None)
            )
        except Exception:  # noqa: BLE001 - 单个连接器加载失败不影响整体重载
            logger.exception("entry point adapter discovery failed during reload")
        for adapter in self.registry.all():
            new = configs.get(adapter.source_id)
            if new is None:
                continue
            old_enabled = adapter.config.enabled
            adapter.config.enabled = new.enabled
            source_changes[adapter.source_id] = new.enabled
            if new.timeout_ms:
                adapter.config.timeout_ms = new.timeout_ms
                adapter._timeout_s = new.timeout_ms / 1000.0
            if new.rate_limit_rpm:
                adapter.config.rate_limit_rpm = new.rate_limit_rpm
            if new.burst:
                adapter.config.burst = new.burst
            adapter.config.options = dict(new.options)
            adapter.config.base_url = new.base_url
            adapter.config.api_key = new.api_key
            adapter.config.username = new.username
            adapter.config.password = new.password
            if limiter is not None and hasattr(limiter, "configure"):
                limiter.configure(
                    adapter.source_id,
                    adapter.config.rate_limit_rpm or adapter.manifest.rate_limit.requests_per_minute,
                    adapter.config.burst or adapter.manifest.rate_limit.burst,
                )
            logger.info(
                "reload source %s: enabled %s -> %s", adapter.source_id, old_enabled, adapter.config.enabled
            )

        self.ranking_config = load_ranking_config(settings.ranking_config_path)
        self.resolve_config = load_resolve_config(settings.resolve_config_path)
        self.alias_table = load_alias_table(settings.aliases_config_path)
        self.translation_lookup = TranslationLookup(
            enabled=settings.enable_translation_lookup,
            timeout_seconds=settings.translation_timeout_seconds,
        )
        if self.search_service is not None:
            self.search_service.ranker.config = self.ranking_config
            self.search_service.ranker.aliases = self.alias_table
            self.search_service.planner.aliases = self.alias_table
            self.search_service.aliases = self.alias_table
            self.search_service.resolve_config = self.resolve_config
        if self.ingest is not None:
            self.ingest.resolve_config = self.resolve_config
            self.ingest.alias_table = self.alias_table
        if self.discovery is not None:
            self.discovery.alias_table = self.alias_table
            self.discovery.resolve_config = self.resolve_config
            self.discovery.translation = self.translation_lookup
        if self.swarmholler is not None:
            swarm_adapter = self.registry.get("swarmholler")
            if swarm_adapter is not None:
                opts = swarm_adapter.config.options
                env_catalog = opts.get("catalog_dir_env")
                catalog_dir = (
                    os.environ.get(str(env_catalog))
                    if env_catalog and os.environ.get(str(env_catalog))
                    else opts.get("catalog_dir")
                )
                if catalog_dir:
                    self.swarmholler.catalog_dir = Path(str(catalog_dir))
                if opts.get("cli_path"):
                    self.swarmholler.cli_path = Path(str(opts["cli_path"]))
                if opts.get("download_dir"):
                    self.swarmholler.download_dir = Path(str(opts["download_dir"]))
                self.swarmholler.download_enabled = bool(opts.get("download_enabled", True))
                self.swarmholler.stall_timeout_seconds = float(
                    opts.get("stall_timeout_seconds", 180.0)
                )
        if self.registry is not None:
            try:
                async with self.session_factory() as session:
                    await ensure_sources(session, self.registry.manifests())
                    await session.commit()
            except Exception:  # noqa: BLE001 - 数据库不可用时仍允许内存配置重载
                logger.exception("ensure_sources failed during reload")
        return {
            "reloaded_at": datetime.now(UTC).isoformat(),
            "sources": source_changes,
            "ranking_version": self.ranking_config.config_version,
            "min_title_match": self.ranking_config.min_title_match,
            "resolve_merge_threshold": self.resolve_config.merge_threshold,
            "alias_groups": {
                "titles": len(self.alias_table.titles.groups),
                "authors": len(self.alias_table.authors.groups),
            },
        }

    async def rebuild_index(self) -> dict[str, int]:
        assert self.index is not None
        import time as _time

        started = _time.perf_counter()
        stats = await rebuild_index(self.session_factory, self.index, self.alias_table)
        self.metrics.observe_histogram(
            "obs_index_rebuild_duration_seconds", _time.perf_counter() - started
        )
        self.metrics.set_gauge("obs_index_docs_total", float(stats.get("works", 0)))
        return stats

    async def metrics_text(self) -> str:
        """采集数据库/熔断器当前状态到指标并渲染为 Prometheus 文本。"""
        import time as _time

        from sqlalchemy import text as sql_text

        metrics = self.metrics
        try:
            async with self.session_factory() as session:
                docs = (await session.execute(sql_text("SELECT count(*) FROM index_doc"))).scalar_one()
                metrics.set_gauge("obs_index_docs_total", float(docs))

                source_rows = (
                    await session.execute(sql_text("SELECT id, health_status FROM source"))
                ).all()
                seen_sources = getattr(self, "_metric_source_status", {})
                current_sources: dict[str, str] = {}
                for source_id, status in source_rows:
                    current_sources[str(source_id)] = str(status)
                    if seen_sources.get(str(source_id)) not in (None, str(status)):
                        metrics.set_gauge(
                            "obs_source_health",
                            0.0,
                            {"source_id": str(source_id), "status": seen_sources[str(source_id)]},
                        )
                    metrics.set_gauge(
                        "obs_source_health", 1.0, {"source_id": str(source_id), "status": str(status)}
                    )
                self._metric_source_status = current_sources

                ap_rows = (
                    await session.execute(
                        sql_text("SELECT status, count(*) FROM access_point GROUP BY status")
                    )
                ).all()
                seen_ap: set[str] = getattr(self, "_metric_ap_statuses", set())
                current_ap = {str(status) for status, _ in ap_rows}
                for stale_status in seen_ap - current_ap:
                    metrics.set_gauge("obs_access_points_total", 0.0, {"status": stale_status})
                for status, count in ap_rows:
                    metrics.set_gauge("obs_access_points_total", float(count), {"status": str(status)})
                self._metric_ap_statuses = current_ap

                sync_rows = (
                    await session.execute(sql_text("SELECT source_id, checkpoint_at FROM sync_state"))
                ).all()
                now = datetime.now(UTC)
                for source_id, checkpoint_at in sync_rows:
                    if checkpoint_at is None:
                        continue
                    lag = max(0.0, (now - checkpoint_at).total_seconds())
                    metrics.set_gauge("obs_sync_lag_seconds", lag, {"source_id": str(source_id)})
        except Exception:  # noqa: BLE001 - 指标采集失败不应影响 /metrics 响应
            logger.exception("failed to collect database metrics")

        # 熔断状态（内存熔断器 / Redis 熔断键）
        if self.registry is not None:
            for adapter in self.registry.all():
                breaker = adapter.breaker
                state_open = False
                if breaker is not None:
                    try:
                        if hasattr(breaker, "state"):
                            state_open = breaker.state(adapter.source_id) == "open"
                        elif self.redis is not None:
                            open_until = await self.redis.get(f"obs:cb:{adapter.source_id}:open_until")
                            state_open = bool(open_until and float(open_until) > _time.time())
                    except Exception:  # noqa: BLE001
                        state_open = False
                metrics.set_gauge(
                    "obs_source_circuit_state", 1.0 if state_open else 0.0, {"source_id": adapter.source_id}
                )
        return metrics.render()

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
