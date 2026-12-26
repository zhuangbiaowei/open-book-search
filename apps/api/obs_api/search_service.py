"""SearchService：查询编排（本地索引 + 联邦并行 → 归一/入库 → 归并 → 排序 → 分页）。"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from obs_adapters.base import AdapterError
from obs_adapters.registry import AdapterRegistry
from obs_core.aliases import AliasTable
from obs_core.models import AdapterRecord, ParsedQuery, Query, SearchPlan
from obs_core.planner import QueryPlanner
from obs_core.rank import Ranker, RankingConfig, candidate_from_record
from obs_core.resolver import ResolveConfig
from obs_index.pg_index import PgSearchIndex
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from obs_api.ingest import IngestResult, IngestService
from obs_api.models import Source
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
    # source_id -> (health_status, detail)：ok / timeout / quota / needs_auth / circuit_open / error
    source_status: dict[str, tuple[str, str | None]] = field(default_factory=dict)
    # 处于故障冷却期、本次被自动跳过的数据源（如配额受限/熔断/连续超时）
    skipped_sources: list[str] = field(default_factory=list)
    # 是否可能有下一页（任一实时源返回满页 / 超过单源采纳上限 / 索引命中达到候选上限）
    has_more: bool = False


# 失败后的冷却时长（秒）：冷却期内该源被自动跳过，不再请求、不计入 failed_sources
_FAILURE_COOLDOWNS: dict[str, float] = {
    "quota": 1800.0,
    "needs_auth": 1800.0,
    "circuit_open": 60.0,
    "timeout": 120.0,
    "error": 60.0,
}


def classify_failure(error: str | None, status_code: int | None) -> str:
    if status_code == 429 or (error and "rate limited" in error):
        return "quota"
    if status_code == 401:
        return "needs_auth"
    if error and "timeout" in error.lower():
        return "timeout"
    if error and "CircuitOpen" in error:
        return "circuit_open"
    return "error"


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
        alias_table: AliasTable | None = None,
        metrics: Any = None,
        translation_lookup: Any = None,
        discovery: Any = None,
        swarmholler: Any = None,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.index = index
        self.registry = registry
        self.ingest = ingest
        self.cache = cache
        self.aliases = alias_table
        self.planner = QueryPlanner(alias_table)
        self.ranker = Ranker(ranking_config or RankingConfig(), alias_table)
        self.resolve_config = resolve_config or ResolveConfig()
        self.metrics = metrics
        self.translation = translation_lookup
        self.discovery = discovery
        self.swarmholler = swarmholler
        self._background_tasks: set[asyncio.Task[Any]] = set()
        # source_id -> (失败类型, 冷却截止 monotonic 时间)：瞬时故障源自动冷却跳过
        self._source_cooldown: dict[str, tuple[str, float]] = {}

    # -- 入口 --------------------------------------------------------------

    async def search(self, query: Query, *, explain: bool = False) -> dict[str, Any]:
        parse_started = time.perf_counter()
        parsed = self.planner.parse(query)
        manifests = self.registry.enabled_manifests()
        plan = self.planner.plan(parsed, manifests)
        plan.budget_ms = self.settings.request_budget_ms
        parse_ms = _ms(parse_started)

        response = await self._execute(parsed, plan, explain=explain, parse_ms=parse_ms)

        # 自动跨语言解析（Wikidata）：不依赖手工别名表。
        # 当零结果，或结果存在但都没有可用获取入口时，自动解析多语言书名/作者并重试一次。
        if self.translation is not None and not parsed.has_identifier():
            text = (parsed.title or parsed.raw_text or "").strip()
            needs_lookup = (
                not response["results"]
                or not self._response_has_usable_access(response)
            )
            # 别名表已经命中时跳过 Wikidata，避免重复网络请求（手工表只是快速路径）
            alias_hit = len(parsed.title_variants) > 1
            if needs_lookup and not alias_hit and 1 <= len(text) <= 40:
                lookup_started = time.perf_counter()
                author_hint = parsed.author
                if author_hint is None:
                    # 自由文本查询形如 "宫部美雪 圣彼得的葬礼" 时尝试把其余词作为作者提示
                    parts = text.split()
                    if len(parts) > 1:
                        author_hint = " ".join(parts[:-1])
                info = None
                if hasattr(self.translation, "lookup"):
                    info = await self.translation.lookup(
                        text, language=parsed.lang_hint, author=author_hint
                    )
                if (
                    (info is None or not getattr(info, "title_variants", None))
                    and not hasattr(self.translation, "lookup")
                ):
                    legacy = await self.translation.translate_title(
                        text, language=parsed.lang_hint
                    )
                    from obs_api.translation import TranslationInfo

                    info = TranslationInfo(title_variants=list(legacy))
                lookup_ms = _ms(lookup_started)
                translated = list(getattr(info, "title_variants", []) or [])
                qid = getattr(info, "qid", None)
                new_variants = [
                    variant
                    for variant in translated
                    if variant and variant not in parsed.title_variants
                ]
                response["timings_ms"]["translation_lookup"] = lookup_ms
                response["translation_status"] = getattr(info, "status", "ok" if (new_variants or qid) else "empty")
                if getattr(info, "error", None):
                    response["translation_error"] = info.error
                if new_variants or qid:
                    # 已有命中作品时，先把 Wikidata QID 记到首选 Work 上，
                    # 重试召回的其它语言记录携带同一 QID 即可自动归并到该 Work。
                    if qid and response["results"]:
                        target_work_id = response["results"][0].get("work_id")
                        if target_work_id:
                            try:
                                await self.ingest.attach_work_identifier(
                                    target_work_id, "wikidata", str(qid)
                                )
                            except Exception:  # noqa: BLE001 - 标识补充失败不阻断搜索
                                logger.exception("failed to attach wikidata qid to %s", target_work_id)
                    if new_variants:
                        parsed.title_variants.extend(new_variants)
                    retry = await self._execute(
                        parsed,
                        plan,
                        explain=explain,
                        parse_ms=parse_ms,
                        identity_qid=str(qid) if qid else None,
                        identity_title_variants=set(new_variants),
                    )
                    retry["timings_ms"]["translation_lookup"] = lookup_ms
                    retry["timings_ms"]["total"] = retry["timings_ms"].get("total", 0) + lookup_ms
                    retry["translation_status"] = getattr(info, "status", "ok")
                    if getattr(info, "error", None):
                        retry["translation_error"] = info.error
                    if new_variants:
                        retry["translated_variants"] = new_variants
                    if qid:
                        retry["wikidata_qid"] = qid
                    return retry
        return response

    def download_capability(
        self,
        catalog: str,
        md5: str | None = None,
        source_id: str | None = None,
    ) -> tuple[bool, str | None]:
        """统一下载能力判定：仅本地/私有模式，且 CLI/目录/具体资源映射就绪。"""
        if self.settings.mode != "private":
            return False, "private_mode_required"
        if self.swarmholler is None:
            return False, "cli_missing"
        return self.swarmholler.resource_ready(catalog, md5=md5, source_id=source_id)

    @staticmethod
    def _response_has_usable_access(response: dict[str, Any]) -> bool:
        for item in response.get("results") or []:
            for point in item.get("access_points") or []:
                if point.get("status") == "broken":
                    continue
                if point.get("access_type") != "metadata_only":
                    return True
        return False

    async def _execute(
        self,
        parsed: ParsedQuery,
        plan: SearchPlan,
        *,
        explain: bool,
        parse_ms: int,
        identity_qid: str | None = None,
        identity_title_variants: set[str] | None = None,
    ) -> dict[str, Any]:
        total_started = time.perf_counter()
        timings: dict[str, int] = {"parse": parse_ms}

        cache_key = self._cache_key(parsed, plan)
        if not explain and self.cache is not None:
            cached = await self.cache.get(cache_key)
            if isinstance(cached, dict):
                cached_response = dict(cached)
                cached_response["cache"] = "hit"
                if self.metrics is not None:
                    self.metrics.inc_counter("obs_search_cache_hits_total")
                return cached_response

        index_task = asyncio.create_task(self._index_search(parsed))
        federation_task = asyncio.create_task(self._federate(parsed, plan))

        index_hits, index_ms = await index_task
        timings["index"] = index_ms
        index_has_more = len(index_hits) >= self.settings.search_candidate_limit
        federation, federation_ms = await federation_task
        timings["federation"] = federation_ms
        await self._update_source_health(federation, plan.live_sources)

        ingest_started = time.perf_counter()
        if identity_qid:
            # 仅给与自动解析出的其它语言书名匹配的联邦记录打上 QID，防止无关结果误合并
            from obs_core.normalize import normalize_title, title_similarity

            variants = {normalize_title(v) for v in (identity_title_variants or set()) if v}
            for record in federation.records:
                rec_title = normalize_title(record.title)
                if not rec_title:
                    continue
                if rec_title in variants or any(
                    title_similarity(record.title, v) >= 0.9 for v in (identity_title_variants or set())
                ):
                    record.extra["wikidata_qid"] = identity_qid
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
        if parsed.downloadable:
            ranked = [
                item
                for item in ranked
                if any(
                    self.download_capability(
                        download.catalog,
                        download.md5,
                        download.download_source_id,
                    )[0]
                    for download in getattr(item.candidate, "downloads", []) or []
                )
            ]
        timings["rank"] = _ms(rank_started)

        page = parsed.page
        page_size = parsed.page_size
        start = (page - 1) * page_size
        page_items = ranked[start : start + page_size]
        results = [
            serialize_search_item(
                item.candidate,
                score=item.score.as_dict(self.ranker.config.config_version) if explain else None,
                download_capability=self.download_capability,
            )
            for item in page_items
        ]
        partial = bool(federation.failed_sources)
        timings["total"] = parse_ms + _ms(total_started)

        response: dict[str, Any] = {
            "results": results,
            "page": {"page": page, "page_size": page_size},
            "total": None,
            "has_more": (
                len(ranked) > start + page_size
                or federation.has_more
                or (index_has_more and len(ranked) >= start + page_size)
            ),
            "partial": partial,
            "failed_sources": federation.failed_sources,
            "skipped_sources": federation.skipped_sources,
            "timings_ms": timings,
            "rank_config_version": self.ranker.config.config_version,
            "cache": "miss",
        }
        if plan.live_sources:
            response["queried_sources"] = list(plan.live_sources)

        # 搜索命中后异步补全缺失的获取入口（不等待、不阻塞响应）
        discovery_scheduled = self.schedule_discovery_for_candidates(
            [item.candidate for item in page_items]
        )
        if discovery_scheduled:
            response["discovery_scheduled"] = discovery_scheduled

        if self.metrics is not None:
            self.metrics.inc_counter(
                "obs_search_requests_total", {"outcome": "ok", "partial": "true" if partial else "false"}
            )
            for stage, elapsed_ms in timings.items():
                self.metrics.observe_histogram(
                    "obs_search_duration_seconds", elapsed_ms / 1000.0, {"stage": stage}
                )

        if (
            not explain
            and self.cache is not None
            and results
            and not partial
            and not federation.skipped_sources
        ):
            await self.cache.set(cache_key, response, self.settings.query_cache_ttl_seconds)
        return response

    # -- 内部步骤 ----------------------------------------------------------

    def schedule_discovery_for_candidates(self, candidates: Sequence[Any]) -> int:
        """为缺少可用获取入口的作品安排后台资源发现（不阻塞搜索响应）。"""
        if (
            not self.settings.enable_resource_discovery
            or self.discovery is None
            or self.settings.is_readonly
        ):
            return 0
        scheduled = 0
        for candidate in candidates:
            if not candidate.work_id or not self._candidate_needs_discovery(candidate):
                continue
            task = asyncio.create_task(self._run_discovery(candidate.work_id))
            self._background_tasks.add(task)
            task.add_done_callback(self._background_tasks.discard)
            scheduled += 1
        return scheduled

    @staticmethod
    def _candidate_needs_discovery(candidate: Any) -> bool:
        for point in candidate.access_points:
            if point.status.value == "broken":
                continue
            if point.access_type.value != "metadata_only":
                return False
        return True

    async def _run_discovery(self, work_id: str) -> None:
        try:
            await self.discovery.discover_for_work(work_id)
        except Exception:  # noqa: BLE001 - 后台发现失败不影响搜索
            logger.exception("background resource discovery failed for %s", work_id)

    async def wait_for_background(self) -> None:
        """测试/优雅关闭用：等待所有后台资源发现任务完成。"""
        tasks = list(self._background_tasks)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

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
        skipped: list[str] = []
        now_mono = time.monotonic()
        for source_id in plan.live_sources:
            adapter = self.registry.get(source_id)
            if not (
                adapter is not None
                and adapter.config.enabled
                and adapter.manifest.supports_live_search
            ):
                continue
            cooldown = self._source_cooldown.get(source_id)
            if cooldown is not None and cooldown[1] > now_mono:
                skipped.append(source_id)
                continue
            adapters.append(adapter)
        if not adapters:
            return FederationResult(skipped_sources=skipped), _ms(started)

        timeout_s = max(0.2, plan.budget_ms / 1000.0)
        adapter_query = parsed.to_adapter_query()
        # 宽泛查询（如「罗马」）单源只取 8 条会导致结果极少；至少按请求页大小取一页
        per_source_limit = max(1, self.settings.live_records_per_source, parsed.page_size)

        async def run(adapter: Any) -> tuple[str, Any, int, str | None, int | None]:
            source_started = time.perf_counter()
            try:
                result = await asyncio.wait_for(adapter.search(adapter_query), timeout=timeout_s)
                return adapter.source_id, result, _ms(source_started), None, None
            except TimeoutError:
                return adapter.source_id, None, _ms(source_started), "timeout", None
            except AdapterError as exc:
                return (
                    adapter.source_id,
                    None,
                    _ms(source_started),
                    f"{type(exc).__name__}: {exc}"[:200],
                    exc.status_code,
                )
            except Exception as exc:  # noqa: BLE001
                logger.exception("adapter %s search failed", adapter.source_id)
                return adapter.source_id, None, _ms(source_started), f"error:{type(exc).__name__}", None

        outcomes = await asyncio.gather(*(run(adapter) for adapter in adapters))
        result = FederationResult(skipped_sources=skipped)
        for source_id, search_result, elapsed, error, status_code in outcomes:
            result.per_source_ms[source_id] = elapsed
            if error is not None or search_result is None:
                result.failed_sources.append(source_id)
                failure_status = classify_failure(error, status_code)
                result.source_status[source_id] = (failure_status, error)
                cooldown_seconds = _FAILURE_COOLDOWNS.get(failure_status)
                if cooldown_seconds:
                    self._source_cooldown[source_id] = (
                        failure_status,
                        time.monotonic() + cooldown_seconds,
                    )
                logger.info("source %s failed: %s", source_id, error)
                if self.metrics is not None:
                    self.metrics.inc_counter(
                        "obs_source_requests_total", {"source_id": source_id, "outcome": failure_status}
                    )
                    self.metrics.observe_histogram(
                        "obs_source_duration_seconds", elapsed / 1000.0, {"source_id": source_id}
                    )
                continue
            result.source_status[source_id] = ("ok", None)
            self._source_cooldown.pop(source_id, None)
            if self.metrics is not None:
                self.metrics.inc_counter(
                    "obs_source_requests_total", {"source_id": source_id, "outcome": "ok"}
                )
                self.metrics.observe_histogram(
                    "obs_source_duration_seconds", elapsed / 1000.0, {"source_id": source_id}
                )
            accepted = 0
            relevant_count = 0
            for record in search_result.records:
                if not record.title or not record.title.strip():
                    continue
                # 相关性门控：与查询无关的源结果既不展示也不写入索引（避免污染本地索引）
                if not self.ranker.matches_query(candidate_from_record(record), parsed):
                    continue
                relevant_count += 1
                if accepted >= per_source_limit:
                    result.has_more = True
                    continue
                result.records.append(record)
                accepted += 1
            if len(search_result.records) >= adapter_query.page_size:
                result.has_more = True
        return result, _ms(started)

    async def _update_source_health(
        self, federation: FederationResult, source_ids: Sequence[str]
    ) -> None:
        """把本次联邦结果写入 source 健康状态（ok / timeout / quota / needs_auth / circuit_open / error）。"""
        if not source_ids or not federation.source_status:
            return
        try:
            async with self.session_factory() as session:
                rows = {
                    row.id: row
                    for row in (
                        await session.execute(select(Source).where(Source.id.in_(list(source_ids))))
                    ).scalars().all()
                }
                now = datetime.now(UTC)
                changed = False
                for source_id in source_ids:
                    status, detail = federation.source_status.get(source_id, (None, None))
                    if status is None:
                        continue
                    row = rows.get(source_id)
                    if row is None:
                        continue
                    stale = row.last_health_at is None or (now - row.last_health_at) > timedelta(minutes=10)
                    same_error = (row.last_error or None) == ((detail or "")[:2000] or None)
                    if row.health_status == status and same_error and not stale:
                        continue
                    row.health_status = status
                    row.last_health_at = now
                    row.last_error = (detail or "")[:2000] or None
                    changed = True
                if changed:
                    await session.commit()
        except Exception:  # noqa: BLE001 - 健康记录失败不影响搜索
            logger.exception("failed to record source health")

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
            "1" if parsed.downloadable else "0",
            parsed.page,
            parsed.page_size,
            "|".join(parsed.title_variants),
            "|".join(parsed.author_variants),
            ",".join(sorted(plan.live_sources)),
            plan.budget_ms,
        ]
        return hashlib.sha1("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()
