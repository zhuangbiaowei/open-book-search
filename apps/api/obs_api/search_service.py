"""SearchService：查询编排（本地索引 + 联邦并行 → 归一/入库 → 归并 → 排序 → 分页）。"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from obs_adapters.base import AdapterError
from obs_adapters.registry import AdapterRegistry
from obs_core.models import AdapterRecord, ParsedQuery, Query
from obs_core.planner import QueryPlanner
from obs_core.rank import Ranker, RankingConfig
from obs_core.resolver import ResolveConfig
from obs_index.pg_index import PgSearchIndex
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from obs_api.ingest import IngestResult, IngestService
from obs_api.repositories import load_work_candidates
from obs_api.serializers import serialize_search_item
from obs_api.settings import Settings

logger = logging.getLogger(__name__)


def _ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


@dataclass
class FederationResult:
    records: list[AdapterRecord] = field(default_factory=list)
    failed_sources: list[str] = field(default_factory=list)
    per_source_ms: dict[str, int] = field(default_factory=dict)


class SearchService:
    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: async_sessionmaker[AsyncSession],
        index: PgSearchIndex,
        registry: AdapterRegistry,
        ingest: IngestService,
        cache: Any = None,
        ranking_config: RankingConfig | None = None,
        resolve_config: ResolveConfig | None = None,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.index = index
        self.registry = registry
        self.ingest = ingest
        self.cache = cache
        self.planner = QueryPlanner()
        self.ranker = Ranker(ranking_config or RankingConfig())
        self.resolve_config = resolve_config or ResolveConfig()

    # -- 入口 --------------------------------------------------------------

    async def search(self, query: Query, *, explain: bool = False) -> dict[str, Any]:
        total_started = time.perf_counter()
        parse_started = time.perf_counter()
        parsed = self.planner.parse(query)
        manifests = self.registry.enabled_manifests()
        plan = self.planner.plan(parsed, manifests)
        plan.budget_ms = self.settings.request_budget_ms
        timings: dict[str, int] = {"parse": _ms(parse_started)}

        cache_key = self._cache_key(parsed, plan)
        if not explain and self.cache is not None:
            cached = await self.cache.get(cache_key)
            if isinstance(cached, dict):
                cached_response = dict(cached)
                cached_response["cache"] = "hit"
                return cached_response

        index_task = asyncio.create_task(self._index_search(parsed))
        federation_task = asyncio.create_task(self._federate(parsed, plan))

        index_hits, index_ms = await index_task
        timings["index"] = index_ms
        federation, federation_ms = await federation_task
        timings["federation"] = federation_ms

        ingest_started = time.perf_counter()
        ingested: list[IngestResult] = []
        if federation.records and not self.settings.is_readonly:
            try:
                ingested = await self.ingest.ingest_records(federation.records, actor="live")
            except Exception:  # noqa: BLE001 - 入库失败不阻断搜索
                logger.exception("live ingest failed")
        timings["ingest"] = _ms(ingest_started)

        work_ids: list[str] = []
        seen_ids: set[str] = set()
        for hit in index_hits:
            if hit.work_id not in seen_ids:
                seen_ids.add(hit.work_id)
                work_ids.append(hit.work_id)
        for result in ingested:
            if result.work_id and result.work_id not in seen_ids:
                seen_ids.add(result.work_id)
                work_ids.append(result.work_id)

        candidates_started = time.perf_counter()
        async with self.session_factory() as session:
            candidates = await load_work_candidates(session, work_ids)
        self._mark_matched_edition(candidates, parsed)
        timings["candidates"] = _ms(candidates_started)

        rank_started = time.perf_counter()
        ranked = self.ranker.rank(candidates, parsed)
        timings["rank"] = _ms(rank_started)

        page = parsed.page
        page_size = parsed.page_size
        start = (page - 1) * page_size
        page_items = ranked[start : start + page_size]
        results = [
            serialize_search_item(
                item.candidate,
                score=item.score.as_dict(self.ranker.config.config_version) if explain else None,
            )
            for item in page_items
        ]
        partial = bool(federation.failed_sources)
        timings["total"] = _ms(total_started)

        response: dict[str, Any] = {
            "results": results,
            "page": {"page": page, "page_size": page_size},
            "total": None,
            "has_more": len(ranked) > start + page_size,
            "partial": partial,
            "failed_sources": federation.failed_sources,
            "timings_ms": timings,
            "rank_config_version": self.ranker.config.config_version,
            "cache": "miss",
        }
        if plan.live_sources:
            response["queried_sources"] = list(plan.live_sources)

        if not explain and self.cache is not None and results:
            # 降级响应（partial）只做短缓存，避免持续放大慢数据源的压力
            ttl = (
                self.settings.query_cache_ttl_seconds
                if not partial
                else min(15, self.settings.query_cache_ttl_seconds)
            )
            await self.cache.set(cache_key, response, ttl)
        return response

    # -- 内部步骤 ----------------------------------------------------------

    async def _index_search(self, parsed: ParsedQuery) -> tuple[list[Any], int]:
        started = time.perf_counter()
        try:
            hits = await asyncio.wait_for(
                self.index.search(parsed, limit=self.settings.search_candidate_limit),
                timeout=0.5,
            )
        except Exception:  # noqa: BLE001 - 索引异常降级为联邦结果
            logger.exception("index search failed")
            hits = []
        return hits, _ms(started)

    async def _federate(self, parsed: ParsedQuery, plan: Any) -> tuple[FederationResult, int]:
        started = time.perf_counter()
        adapters = []
        for source_id in plan.live_sources:
            adapter = self.registry.get(source_id)
            if (
                adapter is not None
                and adapter.config.enabled
                and adapter.manifest.supports_live_search
            ):
                adapters.append(adapter)
        if not adapters:
            return FederationResult(), _ms(started)

        timeout_s = max(0.2, plan.budget_ms / 1000.0)
        adapter_query = parsed.to_adapter_query()
        wanted_identifiers: set[str] = set()
        if parsed.isbn13:
            wanted_identifiers.add(f"isbn13:{parsed.isbn13}")
        if parsed.isbn10:
            wanted_identifiers.add(f"isbn10:{parsed.isbn10}")
        if parsed.doi:
            wanted_identifiers.add(f"doi:{parsed.doi.lower()}")

        async def run(adapter: Any) -> tuple[str, Any, int, str | None]:
            source_started = time.perf_counter()
            try:
                result = await asyncio.wait_for(adapter.search(adapter_query), timeout=timeout_s)
                return adapter.source_id, result, _ms(source_started), None
            except TimeoutError:
                return adapter.source_id, None, _ms(source_started), "timeout"
            except AdapterError as exc:
                return adapter.source_id, None, _ms(source_started), f"{type(exc).__name__}: {exc}"[:200]
            except Exception as exc:  # noqa: BLE001
                logger.exception("adapter %s search failed", adapter.source_id)
                return adapter.source_id, None, _ms(source_started), f"error:{type(exc).__name__}"

        outcomes = await asyncio.gather(*(run(adapter) for adapter in adapters))
        result = FederationResult()
        for source_id, search_result, elapsed, error in outcomes:
            result.per_source_ms[source_id] = elapsed
            if error is not None or search_result is None:
                result.failed_sources.append(source_id)
                logger.info("source %s failed: %s", source_id, error)
                continue
            accepted = 0
            for record in search_result.records:
                if accepted >= self.settings.live_records_per_source:
                    break
                if not record.title or not record.title.strip():
                    continue
                if wanted_identifiers:
                    record_ids = {i.lower() for i in record.identifiers()}
                    if not record_ids or not (record_ids & wanted_identifiers):
                        continue
                result.records.append(record)
                accepted += 1
        return result, _ms(started)

    @staticmethod
    def _mark_matched_edition(candidates: list[Any], parsed: ParsedQuery) -> None:
        wanted_isbn = parsed.isbn13
        wanted_doi = parsed.doi.lower() if parsed.doi else None
        for candidate in candidates:
            if wanted_isbn:
                for edition in candidate.editions:
                    if edition.isbn13 == wanted_isbn:
                        candidate.matched_edition_id = edition.edition_id
                        break
            if wanted_doi and f"doi:{wanted_doi}" in candidate.identifiers:
                candidate.matched_edition_id = candidate.matched_edition_id or (
                    candidate.editions[0].edition_id if candidate.editions else None
                )

    @staticmethod
    def _cache_key(parsed: ParsedQuery, plan: Any) -> str:
        parts = [
            parsed.raw_text,
            parsed.title or "",
            parsed.author or "",
            parsed.isbn13 or "",
            parsed.isbn10 or "",
            parsed.doi or "",
            parsed.publisher or "",
            parsed.year_from or "",
            parsed.year_to or "",
            parsed.lang or "",
            parsed.access_type.value if parsed.access_type else "",
            parsed.format.value if parsed.format else "",
            parsed.sort,
            parsed.page,
            parsed.page_size,
            ",".join(sorted(plan.live_sources)),
            plan.budget_ms,
        ]
        return hashlib.sha1("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()
