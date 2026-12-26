"""ResourceDiscoveryService：为缺少获取入口的 Work 补全资源详情页与获取入口。

策略（需求单 §二.1）：
1. 优先使用 Edition 的 ISBN-13 / ISBN-10 做精确查找（调用声明支持 isbn 的连接器）；
2. 再用书名（含译本/别名）+ 作者 + 语言组合检索；
3. 只接受现有连接器显式返回的资源详情页与实际获取入口，**不根据书名/ISBN 猜测 URL**；
4. 通过 EntityResolver（仅同一作品译名别名）确认候选确实属于该 Work，避免同系列误合并；
5. 通过 `IngestService.attach_record_to_work(..., reuse_edition=True)` 关联到正确 Edition
   （ISBN 精确命中或同语言同标题；繁体/原文版保持独立 Edition）；
6. 结果写入进程内 TTL 缓存（成功/失败分别缓存，支持 force 重试），超时/失败降级不影响原有搜索。
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any

from obs_adapters.base import AdapterError
from obs_adapters.registry import AdapterRegistry
from obs_core.aliases import AliasTable
from obs_core.models import (
    AccessStatus,
    AccessType,
    AdapterQuery,
    AdapterRecord,
    Work,
)
from obs_core.normalize import author_similarity, normalize_isbn, title_similarity
from obs_core.resolver import DecisionType, ResolveConfig, WorkRef, decide
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from obs_api.ingest import IngestService
from obs_api.repositories import get_work_domain
from obs_api.settings import Settings

logger = logging.getLogger(__name__)

_USABLE_ACCESS_TYPES = {
    AccessType.FREE_DOWNLOAD,
    AccessType.FREE_ONLINE_READ,
    AccessType.LIBRARY_BORROW,
    AccessType.INSTITUTIONAL_SUBSCRIPTION,
    AccessType.PURCHASE,
    AccessType.UNKNOWN_ENTITLEMENT,
}


@dataclass
class _CacheEntry:
    expires_at: float
    payload: dict[str, Any]


def needs_discovery(work: Work) -> bool:
    """Work 是否缺少可用获取入口（只有 metadata_only / broken / 无入口时需要发现）。"""
    for edition in work.editions:
        for resource in edition.resources:
            for point in resource.access_points:
                if point.status is AccessStatus.BROKEN:
                    continue
                if point.access_type in _USABLE_ACCESS_TYPES:
                    return False
    return True


def _work_ref(work: Work) -> WorkRef:
    identifiers = {i.lower() for i in (work.identifiers or [])}
    for edition in work.editions:
        for value in (edition.isbn13, edition.isbn10):
            if not value:
                continue
            isbn10, isbn13 = normalize_isbn(value)
            if isbn10:
                identifiers.add(f"isbn10:{isbn10.lower()}")
            if isbn13:
                identifiers.add(f"isbn13:{isbn13.lower()}")
    editions_with_year = [e.published_year for e in work.editions if e.published_year]
    publisher = next((e.publisher for e in work.editions if e.publisher), None)
    language = next((e.language for e in work.editions if e.language), None) or (
        work.languages[0] if work.languages else None
    )
    return WorkRef(
        work_id=work.id,
        title=work.title,
        original_title=work.original_title,
        authors=list(work.authors or []),
        language=language,
        publisher=publisher,
        year=min(editions_with_year) if editions_with_year else work.first_published_year,
        identifiers=identifiers,
    )


class ResourceDiscoveryService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        registry: AdapterRegistry,
        ingest: IngestService,
        alias_table: AliasTable | None,
        resolve_config: ResolveConfig | None,
        settings: Settings,
        metrics: Any = None,
        translation_lookup: Any = None,
    ) -> None:
        self.session_factory = session_factory
        self.registry = registry
        self.ingest = ingest
        self.alias_table = alias_table
        self.resolve_config = resolve_config or ResolveConfig()
        self.settings = settings
        self.metrics = metrics
        self.translation = translation_lookup
        self._cache: dict[str, _CacheEntry] = {}

    # -- 对外入口 ----------------------------------------------------------

    async def discover_for_work(self, work_id: str, *, force: bool = False) -> dict[str, Any]:
        started = time.perf_counter()
        now = time.monotonic()
        if not force:
            cached = self._cache.get(work_id)
            if cached is not None and cached.expires_at > now:
                payload = dict(cached.payload)
                payload["cached"] = True
                return payload

        async with self.session_factory() as session:
            work = await get_work_domain(session, work_id)
        if work is None:
            return {"work_id": work_id, "found": False, "error": "work_not_found"}

        if not force and not needs_discovery(work):
            payload = {
                "work_id": work.id,
                "found": True,
                "skipped": True,
                "reason": "already_has_access_points",
                "discovered": 0,
                "attached": 0,
                "failed_sources": [],
                "timings_ms": {},
                "cached": False,
            }
            return payload

        try:
            payload = await self._discover(work, force=force)
        except Exception as exc:  # noqa: BLE001 - 发现失败不影响搜索/详情
            logger.exception("resource discovery failed for work %s", work_id)
            payload = {
                "work_id": work_id,
                "found": True,
                "discovered": 0,
                "attached": 0,
                "failed_sources": [],
                "error": f"{type(exc).__name__}: {exc}"[:200],
                "timings_ms": {},
                "cached": False,
            }

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        payload["timings_ms"] = {**payload.get("timings_ms", {}), "total": elapsed_ms}
        payload["cached"] = False
        ttl = (
            self.settings.discovery_cache_ttl_seconds
            if payload.get("attached")
            else self.settings.discovery_failure_ttl_seconds
        )
        self._cache[work_id] = _CacheEntry(expires_at=now + max(1, ttl), payload=payload)
        if self.metrics is not None:
            outcome = "discovered" if payload.get("attached") else "no_result"
            self.metrics.inc_counter("obs_discovery_requests_total", {"outcome": outcome})
            self.metrics.observe_histogram(
                "obs_discovery_duration_seconds", elapsed_ms / 1000.0, {"outcome": outcome}
            )
        return payload

    async def discover_many(self, work_ids: list[str], *, force: bool = False) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for work_id in work_ids:
            results.append(await self.discover_for_work(work_id, force=force))
        return results

    def invalidate(self, work_id: str | None = None) -> None:
        if work_id is None:
            self._cache.clear()
        else:
            self._cache.pop(work_id, None)

    # -- 内部实现 ----------------------------------------------------------

    def _discovery_adapters(self) -> list[Any]:
        adapters = []
        for adapter in self.registry.enabled():
            manifest = adapter.manifest
            if not manifest.supports_live_search:
                continue
            if not manifest.search_fields:
                continue
            if not any(access in _USABLE_ACCESS_TYPES for access in manifest.access_types):
                continue
            adapters.append(adapter)
        return adapters

    def _titles_for_work(self, work: Work, extra_titles: list[str] | None = None) -> list[str]:
        raw: list[str] = [work.title]
        if work.original_title:
            raw.append(work.original_title)
        for edition in work.editions:
            if edition.title and edition.title not in raw:
                raw.append(edition.title)
        for title in extra_titles or []:
            if title and title not in raw:
                raw.append(title)
        expanded: list[str] = []
        for title in raw:
            candidates = (
                self.alias_table.expand_title_identity(title)
                if self.alias_table is not None
                else [title]
            )
            for value in [title, *candidates]:
                text = str(value or "").strip()
                if text and text not in expanded:
                    expanded.append(text)
        # 主标题优先，限制查询变体数量
        return expanded[:12]

    def _authors_for_work(self, work: Work, extra_authors: list[str] | None = None) -> list[str]:
        raw = list(work.authors or [])
        for author in extra_authors or []:
            if author and author not in raw:
                raw.append(author)
        expanded: list[str] = []
        for author in raw:
            candidates = (
                self.alias_table.expand_author(author)
                if self.alias_table is not None
                else [author]
            )
            for value in [author, *candidates]:
                text = str(value or "").strip()
                if text and text not in expanded:
                    expanded.append(text)
        return expanded[:10]

    def _build_queries(
        self,
        work: Work,
        extra_titles: list[str] | None = None,
        extra_authors: list[str] | None = None,
    ) -> list[tuple[str, AdapterQuery]]:
        """构造资源发现查询（ISBN 优先，其次标题/作者/语言组合，含自动解析的译名）。"""
        titles = self._titles_for_work(work, extra_titles)
        authors = self._authors_for_work(work, extra_authors)
        primary_author = authors[0] if authors else None
        primary_lang = next((e.language for e in work.editions if e.language), None) or (
            work.languages[0] if work.languages else None
        )
        primary_title = titles[0] if titles else work.title

        queries: list[tuple[str, AdapterQuery]] = []
        seen_isbns: set[str] = set()
        for edition in work.editions:
            for raw in (edition.isbn13, edition.isbn10):
                if not raw:
                    continue
                isbn10, isbn13 = normalize_isbn(raw)
                key = isbn13 or isbn10
                if not key or key in seen_isbns:
                    continue
                seen_isbns.add(key)
                queries.append(
                    (
                        "isbn",
                        AdapterQuery(
                            isbn13=isbn13,
                            isbn10=isbn10,
                            page=1,
                            page_size=5,
                            lang=primary_lang,
                        ),
                    )
                )
                if len(seen_isbns) >= 4:
                    break
            if len(seen_isbns) >= 4:
                break

        # 标题查询：主标题 + 原文/其它版本标题各发一次（不使用 alternatives 的连接器也能命中）
        query_titles: list[str] = []
        for candidate in [
            work.title,
            work.original_title,
            *[e.title for e in work.editions],
            *(extra_titles or []),
        ]:
            text = str(candidate or "").strip()
            if text and text not in query_titles:
                query_titles.append(text)
        if not query_titles:
            query_titles = [primary_title]
        for title in query_titles[:3]:
            title_alternatives = tuple(
                t for t in titles if t != title and t not in {title}
            )[:8]
            queries.append(
                (
                    "title",
                    AdapterQuery(
                        text=title,
                        title=title,
                        author=primary_author,
                        lang=primary_lang,
                        page=1,
                        page_size=5,
                        alternatives=title_alternatives,
                    ),
                )
            )
        return queries

    @staticmethod
    def _supports_query(manifest: Any, kind: str, query: AdapterQuery) -> bool:
        fields = set(manifest.search_fields)
        if kind == "isbn":
            return "isbn" in fields and bool(query.isbn13 or query.isbn10)
        if kind == "title":
            return bool(fields & {"title", "keyword"}) and bool(query.title or query.text)
        return bool(fields & {"keyword", "title", "author"})

    async def _run_queries(
        self,
        work: Work,
        extra_titles: list[str] | None = None,
        extra_authors: list[str] | None = None,
    ) -> tuple[list[tuple[str, AdapterRecord]], list[str], dict[str, int]]:
        adapters = self._discovery_adapters()
        if not adapters:
            return [], [], {}
        queries = self._build_queries(work, extra_titles, extra_authors)
        per_source_timeout = max(0.2, self.settings.discovery_source_timeout_seconds)
        tasks: list[tuple[str, Any, asyncio.Task[Any]]] = []
        for source_id, query in queries:
            for adapter in adapters:
                if not self._supports_query(adapter.manifest, source_id, query):
                    continue
                tasks.append((adapter.source_id, adapter, asyncio.create_task(adapter.search(query))))

        if not tasks:
            return [], [], {}
        results = await asyncio.gather(
            *(asyncio.wait_for(task, timeout=per_source_timeout) for _, _, task in tasks),
            return_exceptions=True,
        )
        candidates: list[tuple[str, AdapterRecord]] = []
        failed: set[str] = set()
        source_ms: dict[str, int] = {}
        for (source_id, _adapter, _task), outcome in zip(tasks, results, strict=False):
            if isinstance(outcome, BaseException):
                failed.add(source_id)
                if not isinstance(outcome, (TimeoutError, AdapterError)):
                    logger.info("discovery source %s failed: %s", source_id, outcome)
                continue
            for record in getattr(outcome, "records", []) or []:
                candidates.append((source_id, record))
        return candidates, sorted(failed), source_ms

    async def _translation_variants(
        self, work: Work
    ) -> tuple[str | None, list[str], list[str]]:
        """自动从 Wikidata 获取多语言书名/作者（不依赖手工别名表）。"""
        if self.translation is None or not hasattr(self.translation, "lookup"):
            return None, [], []
        language = next((e.language for e in work.editions if e.language), None) or (
            work.languages[0] if work.languages else None
        )
        author = work.authors[0] if work.authors else None
        try:
            info = await self.translation.lookup(
                work.title, language=language, author=author
            )
        except Exception:  # noqa: BLE001 - 自动翻译失败不阻断发现
            return None, [], []
        qid = getattr(info, "qid", None)
        titles = list(getattr(info, "title_variants", []) or [])
        authors = list(getattr(info, "author_variants", []) or [])
        if not titles and work.original_title:
            try:
                alt = await self.translation.lookup(
                    work.original_title, language="en", author=author
                )
                titles = list(getattr(alt, "title_variants", []) or [])
                authors.extend(
                    a for a in getattr(alt, "author_variants", []) or [] if a not in authors
                )
                qid = qid or getattr(alt, "qid", None)
            except Exception:  # noqa: BLE001
                pass
        return qid, titles, authors

    @staticmethod
    def _record_matches_via_variants(
        record: AdapterRecord,
        work: Work,
        variant_titles: list[str],
        variant_authors: list[str],
    ) -> bool:
        target_titles = [work.title, work.original_title or "", *variant_titles]
        candidate_titles = [record.title, record.original_title or ""]
        title_score = max(
            (
                title_similarity(candidate, target)
                for candidate in candidate_titles
                for target in target_titles
                if candidate and target
            ),
            default=0.0,
        )
        if title_score < 0.9:
            return False
        target_authors = [*work.authors, *variant_authors]
        if not record.authors or not target_authors:
            return title_score >= 0.95
        return author_similarity(record.authors, target_authors, None) >= 0.5

    async def _discover(self, work: Work, *, force: bool) -> dict[str, Any]:
        started = time.perf_counter()
        qid, variant_titles, variant_authors = await self._translation_variants(work)
        if qid:
            try:
                await self.ingest.attach_work_identifier(work.id, "wikidata", qid)
            except Exception:  # noqa: BLE001
                logger.exception("failed to attach wikidata qid during discovery")
        candidates, failed_sources, _ = await self._run_queries(
            work, extra_titles=variant_titles, extra_authors=variant_authors
        )
        timings = {"query": int((time.perf_counter() - started) * 1000)}

        existing_urls: set[tuple[str, str]] = set()
        for edition in work.editions:
            for resource in edition.resources:
                for point in resource.access_points:
                    existing_urls.add((point.url, point.access_type.value))

        ref = _work_ref(work)
        seen_candidates: set[tuple[str, str]] = set()
        seen_urls: set[tuple[str, str]] = set()
        accepted: list[AdapterRecord] = []
        attempted = 0
        for _source_id, record in candidates:
            key = (record.source_id, record.source_record_id)
            if key in seen_candidates:
                continue
            seen_candidates.add(key)
            usable_points = [
                point
                for point in record.access_points
                if point.url.startswith(("http://", "https://"))
                and point.access_type in _USABLE_ACCESS_TYPES
            ]
            if not usable_points:
                continue
            point_keys = {(point.url, point.access_type.value) for point in usable_points}
            if point_keys <= existing_urls or any(key in seen_urls for key in point_keys):
                continue
            # 仅接受能确认为同一作品（手工别名/ISBN/自动解析的译名+作者）的候选
            decision = decide(record, [ref], self.resolve_config, self.alias_table)
            matched = decision.type is DecisionType.AUTO_MERGE or self._record_matches_via_variants(
                record, work, variant_titles, variant_authors
            )
            if not matched:
                continue
            if qid:
                record.extra["wikidata_qid"] = qid
            attempted += 1
            accepted.append(record)
            seen_urls.update(point_keys)
            if len(accepted) >= max(1, self.settings.discovery_max_candidates_per_work):
                break

        attached = 0
        edition_links: list[dict[str, Any]] = []
        for record in accepted:
            try:
                result = await self.ingest.attach_record_to_work(
                    record, work.id, actor="discovery", reuse_edition=True
                )
                if result.decision_type != "existing_resource":
                    attached += 1
                edition_links.append(
                    {
                        "source_id": record.source_id,
                        "source_record_id": record.source_record_id,
                        "edition_id": result.edition_id,
                        "access_types": sorted(
                            {ap.access_type.value for ap in record.access_points}
                        ),
                    }
                )
            except Exception:  # noqa: BLE001 - 单条候选失败不影响其它
                logger.exception("failed to attach discovered record %s/%s", record.source_id, record.source_record_id)

        timings["ingest"] = int((time.perf_counter() - started) * 1000) - timings["query"]
        return {
            "work_id": work.id,
            "found": True,
            "discovered": len(candidates),
            "candidates_accepted": attempted,
            "attached": attached,
            "failed_sources": failed_sources,
            "edition_links": edition_links,
            "timings_ms": timings,
        }
