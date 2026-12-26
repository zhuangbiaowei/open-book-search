"""IngestService：归一化 → 归并 → 落库 → 更新索引。

被两类调用方复用：
- 搜索请求中的实时联邦结果（actor="live"）
- 后台批量同步任务（actor="sync:<source_id>"）

幂等性：以 (source_id, source_record_id) 为资源唯一键，重复写入只更新不重复创建。
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from obs_core.aliases import AliasTable
from obs_core.models import (
    AccessType,
    AdapterAccessPoint,
    AdapterManifest,
    AdapterRecord,
    Format,
)
from obs_core.normalize import fingerprint, normalize_record, normalize_title
from obs_core.resolver import DecisionType, ResolveConfig, decide
from obs_core.ulid import new_ulid
from obs_index.build import build_work_doc
from obs_index.pg_index import PgSearchIndex
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from obs_api.models import (
    AccessPoint,
    Edition,
    EditLog,
    Identifier,
    Resource,
    ReviewQueue,
    Work,
)
from obs_api.repositories import load_work_domains

logger = logging.getLogger(__name__)


@dataclass
class IngestResult:
    work_id: str
    edition_id: str
    resource_id: str
    record: AdapterRecord
    decision_type: str
    created_work: bool


def _now() -> datetime:
    return datetime.now(UTC)


def _content_hash(record: AdapterRecord, payload: dict[str, Any]) -> str:
    body = {k: v for k, v in payload.items() if k != "_hash"}
    encoded = json.dumps(body, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    return hashlib.sha1(encoded).hexdigest()


def _record_to_json(record: AdapterRecord) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "source_id": record.source_id,
        "source_record_id": record.source_record_id,
        "title": record.title,
        "original_title": record.original_title,
        "authors": list(record.authors),
        "translators": list(record.translators),
        "language": record.language,
        "publisher": record.publisher,
        "published_year": record.published_year,
        "isbn10": record.isbn10,
        "isbn13": record.isbn13,
        "doi": record.doi,
        "oclc": record.oclc,
        "subjects": list(record.subjects),
        "description": record.description,
        "cover_url": record.cover_url,
        "toc": list(record.toc),
        "formats": [f.value for f in record.formats],
        "metadata_license": record.metadata_license,
        "source_url": record.source_url,
        "access_points": [
            {
                "access_type": ap.access_type.value,
                "url": ap.url,
                "format": ap.format.value,
                "price": ap.price,
                "currency": ap.currency,
                "requires_auth": ap.requires_auth,
            }
            for ap in record.access_points
        ],
        "extra": record.extra,
    }
    payload["_hash"] = _content_hash(record, payload)
    return payload


def _safe_format(value: Any) -> Format:
    try:
        return Format(str(value))
    except ValueError:
        return Format.UNKNOWN


def record_from_json(payload: dict[str, Any]) -> AdapterRecord:
    """把 `_record_to_json` 持久化的记录 JSON 还原为 AdapterRecord（复核队列使用）。"""
    access_points: list[AdapterAccessPoint] = []
    for point in payload.get("access_points") or []:
        if not isinstance(point, dict):
            continue
        try:
            access_type = AccessType(str(point.get("access_type")))
        except ValueError:
            continue
        access_points.append(
            AdapterAccessPoint(
                access_type=access_type,
                url=str(point.get("url") or ""),
                format=_safe_format(point.get("format")),
                price=point.get("price"),
                currency=point.get("currency"),
                region=point.get("region"),
                requires_auth=bool(point.get("requires_auth")),
                drm_free=point.get("drm_free"),
            )
        )
    return AdapterRecord(
        source_id=str(payload.get("source_id") or ""),
        source_record_id=str(payload.get("source_record_id") or ""),
        title=str(payload.get("title") or ""),
        authors=list(payload.get("authors") or []),
        original_title=payload.get("original_title"),
        translators=list(payload.get("translators") or []),
        language=payload.get("language"),
        publisher=payload.get("publisher"),
        published_year=payload.get("published_year"),
        isbn10=payload.get("isbn10"),
        isbn13=payload.get("isbn13"),
        doi=payload.get("doi"),
        oclc=payload.get("oclc"),
        subjects=list(payload.get("subjects") or []),
        description=payload.get("description"),
        cover_url=payload.get("cover_url"),
        toc=list(payload.get("toc") or []),
        formats=[_safe_format(item) for item in payload.get("formats") or []],
        access_points=access_points,
        metadata_license=payload.get("metadata_license"),
        source_url=payload.get("source_url"),
        extra=dict(payload.get("extra") or {}),
    )


def _identifier_pairs(record: AdapterRecord) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    if record.isbn13:
        pairs.append(("isbn13", record.isbn13))
    if record.isbn10:
        pairs.append(("isbn10", record.isbn10))
    if record.doi:
        pairs.append(("doi", record.doi.lower()))
    if record.oclc:
        pairs.append(("oclc", record.oclc.lower()))
    qid = (record.extra or {}).get("wikidata_qid") if isinstance(record.extra, dict) else None
    if qid:
        pairs.append(("wikidata", str(qid).strip().lower()))
    return pairs


class IngestService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        index: PgSearchIndex,
        resolve_config: ResolveConfig | None = None,
        manifest_map: dict[str, AdapterManifest] | None = None,
        record_ttl_days: int = 7,
        alias_table: AliasTable | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.index = index
        self.resolve_config = resolve_config or ResolveConfig()
        self.manifest_map = manifest_map or {}
        self.record_ttl_days = record_ttl_days
        self.alias_table = alias_table

    # -- 对外入口 ----------------------------------------------------------

    async def ingest_records(
        self, records: Sequence[AdapterRecord], *, actor: str = "sync"
    ) -> list[IngestResult]:
        results: list[IngestResult] = []
        affected: set[str] = set()
        async with self.session_factory() as session:
            for raw in records:
                try:
                    normalized = normalize_record(raw)
                except ValueError:
                    continue
                try:
                    result = await self._ingest_one(session, normalized, actor)
                except Exception:  # noqa: BLE001 - 单条失败不影响整批
                    logger.exception("ingest failed for %s/%s", raw.source_id, raw.source_record_id)
                    await session.rollback()
                    continue
                if result is not None:
                    results.append(result)
                    if result.decision_type != "fresh":
                        affected.add(result.work_id)
            await session.commit()

        if affected:
            await self.reindex_works(sorted(affected))
        return results

    async def attach_work_identifier(self, work_id: str, kind: str, value: str) -> None:
        """给 Work 补充外部权威标识（如 wikidata:Q...），用于跨语言版本自动归并。"""
        normalized = str(value or "").strip().lower()
        if not normalized:
            return
        token = f"{kind.lower()}:{normalized}"
        async with self.session_factory() as session:
            work = await session.get(Work, work_id)
            if work is None:
                return
            existing = [str(i) for i in (work.identifiers or [])]
            if token.lower() not in {item.lower() for item in existing}:
                existing.append(token)
                work.identifiers = existing
            await self._ensure_identifier(session, "work", work_id, kind.lower(), normalized)
            await session.commit()
        await self.reindex_works([work_id])

    async def reindex_works(self, work_ids: Sequence[str]) -> None:
        if not work_ids:
            return
        try:
            async with self.session_factory() as session:
                works = await load_work_domains(session, list(work_ids))
            docs = [build_work_doc(work, self.alias_table) for work in works]
            if docs:
                await self.index.index(docs)
        except Exception:  # noqa: BLE001 - 索引失败不影响主流程，可由 rebuild 恢复
            logger.exception("index update failed for %d works", len(work_ids))

    # -- 单条入库 ----------------------------------------------------------

    async def _ingest_one(
        self, session: AsyncSession, record: AdapterRecord, actor: str
    ) -> IngestResult | None:
        # 1) 已有资源 → 幂等更新
        existing = (
            await session.execute(
                select(Resource).where(
                    Resource.source_id == record.source_id,
                    Resource.source_record_id == record.source_record_id,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            edition = await session.get(Edition, existing.edition_id)
            if edition is None:
                return None
            work = await session.get(Work, edition.work_id) if edition.work_id else None
            # 新鲜缓存且内容未变化：跳过写库与重新索引（保证实时联邦响应时间）
            fresh_until = existing.ttl_until
            if (
                fresh_until is not None
                and fresh_until > _now()
                and (existing.raw or {}).get("_hash") == _content_hash(record, _record_to_json(record))
            ):
                return IngestResult(
                    work_id=work.id if work else "",
                    edition_id=edition.id,
                    resource_id=existing.id,
                    record=record,
                    decision_type="fresh",
                    created_work=False,
                )
            self._update_edition(edition, record)
            self._update_resource(existing, record)
            await self._replace_access_points(session, existing, record)
            if work is not None:
                self._merge_work_fields(work, record)
                await self._ensure_work_identifiers(session, work, record)
            await session.flush()
            return IngestResult(
                work_id=work.id if work else "",
                edition_id=edition.id,
                resource_id=existing.id,
                record=record,
                decision_type="existing_resource",
                created_work=False,
            )

        # 2) 新记录：候选召回 + 归并决策
        from obs_api.repositories import find_work_refs_by_identifiers, find_work_refs_by_title

        identifiers = record.identifiers()
        refs = await find_work_refs_by_identifiers(session, list(identifiers))
        seen_ids = {ref.work_id for ref in refs}
        # 候选 Work 召回只按同一作品的译名展开；同系列相关作品交由判定阶段区分。
        title_variants = (
            self.alias_table.expand_title_identity(record.title)
            if self.alias_table is not None
            else [record.title]
        )
        for variant in title_variants:
            if len(refs) >= 5:
                break
            title_refs = await find_work_refs_by_title(
                session, normalize_title(variant), exclude=seen_ids, limit=5
            )
            for ref in title_refs:
                if ref.work_id not in seen_ids:
                    seen_ids.add(ref.work_id)
                    refs.append(ref)

        decision = decide(record, refs, self.resolve_config, self.alias_table)
        created_work = False
        if decision.should_merge and decision.work_id:
            work = await session.get(Work, decision.work_id)
            if work is None:
                work = await self._create_work(session, record)
                created_work = True
        else:
            work = await self._create_work(session, record)
            created_work = True
            if decision.type is DecisionType.REVIEW:
                session.add(
                    ReviewQueue(
                        id=new_ulid(),
                        source_id=record.source_id,
                        source_record_id=record.source_record_id,
                        candidate_work_id=decision.work_id,
                        score=decision.score,
                        reason=decision.reason,
                        record=_record_to_json(record),
                    )
                )

        session.add(
            EditLog(
                id=new_ulid(),
                entity_type="work",
                entity_id=work.id,
                action="work_created" if created_work else "work_merged",
                diff={
                    "source_id": record.source_id,
                    "source_record_id": record.source_record_id,
                    "decision": decision.type.value,
                    "score": decision.score,
                    "reason": decision.reason,
                    "components": decision.components,
                    "candidate_work_id": decision.work_id,
                },
                actor=actor,
            )
        )

        # 3) 新 Edition / Resource / AccessPoints / 标识符
        edition, resource = await self._create_edition_resource(session, work, record)

        return IngestResult(
            work_id=work.id,
            edition_id=edition.id,
            resource_id=resource.id,
            record=record,
            decision_type=decision.type.value,
            created_work=created_work,
        )

    async def _find_matching_edition(
        self, session: AsyncSession, work_id: str, record: AdapterRecord
    ) -> Edition | None:
        """在指定 Work 下寻找可复用 Edition（仅 resource discovery 使用）。

        规则：ISBN 精确命中优先；若双方都有 ISBN 且不一致则不合并；否则同语言 + 归一标题相同才复用。
        不同语言、不同译名/版次保持为独立 Edition，避免把繁体/原文入口挂到简体版上。
        """
        editions = (
            await session.execute(select(Edition).where(Edition.work_id == work_id))
        ).scalars().all()
        if not editions:
            return None
        rec_title = normalize_title(record.title)
        rec_isbns = {v for v in (record.isbn13, record.isbn10) if v}
        for edition in editions:
            ed_isbns = {v for v in (edition.isbn13, edition.isbn10) if v}
            if rec_isbns and ed_isbns and rec_isbns & ed_isbns:
                return edition
            if rec_isbns and ed_isbns and not (rec_isbns & ed_isbns):
                continue
            if record.language and edition.language and record.language != edition.language:
                continue
            if rec_title and normalize_title(edition.title) == rec_title:
                return edition
        return None

    async def _create_edition_resource(
        self,
        session: AsyncSession,
        work: Work,
        record: AdapterRecord,
        *,
        reuse_edition: bool = False,
    ) -> tuple[Edition, Resource]:
        """在指定 Work 下创建 Edition / Resource / AccessPoints / 标识符，并合并 Work 字段。"""
        edition = (
            await self._find_matching_edition(session, work.id, record)
            if reuse_edition
            else None
        )
        if edition is None:
            edition = Edition(
                id=new_ulid(),
                work_id=work.id,
                title=record.title,
                subtitle=None,
                language=record.language,
                publisher=record.publisher,
                published_year=record.published_year,
                isbn10=record.isbn10,
                isbn13=record.isbn13,
                translators=list(record.translators),
                pages=None,
                cover_url=record.cover_url,
                toc=list(record.toc),
                subjects=list(record.subjects),
                fingerprint=fingerprint(record.title, record.authors),
            )
            session.add(edition)
            await session.flush()
        else:
            # 复用已有 Edition 时补充其缺失字段（不覆盖已有内容）
            for attr, value in (
                ("publisher", record.publisher),
                ("published_year", record.published_year),
                ("isbn10", record.isbn10),
                ("isbn13", record.isbn13),
                ("cover_url", record.cover_url),
            ):
                if value and not getattr(edition, attr, None):
                    setattr(edition, attr, value)
            if record.translators and not edition.translators:
                edition.translators = list(record.translators)

        resource = Resource(
            id=new_ulid(),
            edition_id=edition.id,
            source_id=record.source_id,
            source_record_id=record.source_record_id,
            format=self._primary_format(record).value,
            file_size=None,
            language=record.language,
            metadata_license=record.metadata_license,
            source_url=record.source_url,
            raw=_record_to_json(record),
            fetched_at=_now(),
            ttl_until=_now() + timedelta(days=self.record_ttl_days),
        )
        session.add(resource)
        await session.flush()
        self._add_access_points(session, resource.id, record, existing=[])

        for kind, value in _identifier_pairs(record):
            await self._ensure_identifier(session, "edition", edition.id, kind, value)
        await self._ensure_work_identifiers(session, work, record)
        self._merge_work_fields(work, record)
        await session.flush()
        return edition, resource

    async def attach_record_to_work(
        self,
        record: AdapterRecord,
        work_id: str,
        actor: str = "review",
        *,
        reuse_edition: bool = False,
    ) -> IngestResult:
        """把一条记录强制挂到指定 Work 下（复核队列人工确认合并时使用）。"""
        normalized = normalize_record(record)
        async with self.session_factory() as session:
            work = await session.get(Work, work_id)
            if work is None:
                raise ValueError(f"work not found: {work_id}")
            existing = (
                await session.execute(
                    select(Resource).where(
                        Resource.source_id == normalized.source_id,
                        Resource.source_record_id == normalized.source_record_id,
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                return IngestResult(
                    work_id=work.id,
                    edition_id=existing.edition_id,
                    resource_id=existing.id,
                    record=normalized,
                    decision_type="existing_resource",
                    created_work=False,
                )
            edition, resource = await self._create_edition_resource(
                session, work, normalized, reuse_edition=reuse_edition
            )
            session.add(
                EditLog(
                    id=new_ulid(),
                    entity_type="work",
                    entity_id=work.id,
                    action="work_merged_by_review",
                    diff={
                        "source_id": normalized.source_id,
                        "source_record_id": normalized.source_record_id,
                        "edition_id": edition.id,
                    },
                    actor=actor,
                )
            )
            await session.commit()
        await self.reindex_works([work.id])
        return IngestResult(
            work_id=work.id,
            edition_id=edition.id,
            resource_id=resource.id,
            record=normalized,
            decision_type="review_approved",
            created_work=False,
        )

    # -- 字段维护 ----------------------------------------------------------

    @staticmethod
    def _primary_format(record: AdapterRecord) -> Format:
        if record.formats:
            return record.formats[0]
        for point in record.access_points:
            if point.format is not Format.UNKNOWN:
                return point.format
        return Format.UNKNOWN

    async def _create_work(self, session: AsyncSession, record: AdapterRecord) -> Work:
        title_norm = normalize_title(record.title)
        work = Work(
            id=new_ulid(),
            title=record.title,
            original_title=record.original_title,
            sort_title=title_norm,
            title_norm=title_norm,
            authors=[],
            languages=[],
            subjects=[],
            description=record.description[:4000] if record.description else None,
            first_published_year=record.published_year,
            identifiers=[],
            provisional=False,
        )
        session.add(work)
        await session.flush()
        return work

    @staticmethod
    def _merge_work_fields(work: Work, record: AdapterRecord) -> None:
        if not work.original_title and record.original_title:
            work.original_title = record.original_title
        if record.description and (
            not work.description or len(record.description) > len(work.description)
        ):
            work.description = record.description[:4000]
        if record.published_year is not None and (
            work.first_published_year is None or record.published_year < work.first_published_year
        ):
            work.first_published_year = record.published_year
        languages = list(work.languages or [])
        if record.language and record.language not in languages and len(languages) < 10:
            languages.append(record.language)
        work.languages = languages
        authors = list(work.authors or [])
        for author in record.authors:
            if author and author not in authors and len(authors) < 10:
                authors.append(author)
        work.authors = authors
        subjects = list(work.subjects or [])
        for subject in record.subjects:
            if subject and subject not in subjects and len(subjects) < 15:
                subjects.append(subject)
        work.subjects = subjects

    @staticmethod
    def _update_edition(edition: Edition, record: AdapterRecord) -> None:
        if record.title:  # 源站更新书名时同步
            edition.title = record.title
        for attr in ("language", "publisher", "published_year", "isbn10", "isbn13", "cover_url"):
            value = getattr(record, attr)
            if value:
                setattr(edition, attr, value)
        if record.translators:
            edition.translators = list(record.translators)
        if record.toc:
            edition.toc = list(record.toc)
        if record.subjects:
            edition.subjects = list(record.subjects)

    def _update_resource(self, resource: Resource, record: AdapterRecord) -> None:
        resource.format = self._primary_format(record).value
        resource.language = record.language
        resource.metadata_license = record.metadata_license
        resource.source_url = record.source_url
        resource.raw = _record_to_json(record)
        resource.fetched_at = _now()
        resource.ttl_until = _now() + timedelta(days=self.record_ttl_days)

    async def _replace_access_points(
        self, session: AsyncSession, resource: Resource, record: AdapterRecord
    ) -> None:
        existing = (
            await session.execute(
                select(AccessPoint).where(AccessPoint.resource_id == resource.id)
            )
        ).scalars().all()
        snapshot = [(ap.url, ap.access_type, ap.status, ap.last_checked_at, ap.http_status, ap.latency_ms) for ap in existing]
        await session.execute(delete(AccessPoint).where(AccessPoint.resource_id == resource.id))
        await session.flush()
        self._add_access_points(session, resource.id, record, existing=snapshot)

    @staticmethod
    def _add_access_points(
        session: AsyncSession,
        resource_id: str,
        record: AdapterRecord,
        existing: Sequence[tuple[Any, ...]],
    ) -> None:
        previous = {
            (item[0], item[1]): item
            for item in existing
            if isinstance(item, tuple) and len(item) == 6
        }
        seen: set[tuple[str, str]] = set()
        for point in record.access_points:
            url = (point.url or "").strip()
            if not url.startswith(("http://", "https://")):
                continue
            key = (url, point.access_type.value)
            if key in seen:
                continue
            seen.add(key)
            preserved = previous.get(key)
            session.add(
                AccessPoint(
                    id=new_ulid(),
                    resource_id=resource_id,
                    access_type=point.access_type.value,
                    url=url,
                    format=point.format.value,
                    price=point.price,
                    currency=point.currency,
                    region=point.region,
                    requires_auth=point.requires_auth,
                    drm_free=point.drm_free,
                    status=preserved[2] if preserved else "pending",
                    last_checked_at=preserved[3] if preserved else None,
                    http_status=preserved[4] if preserved else None,
                    latency_ms=preserved[5] if preserved else None,
                )
            )

    @staticmethod
    async def _ensure_identifier(
        session: AsyncSession, entity_type: str, entity_id: str, kind: str, value: str
    ) -> None:
        exists = (
            await session.execute(
                select(Identifier.id)
                .where(
                    Identifier.entity_type == entity_type,
                    Identifier.entity_id == entity_id,
                    Identifier.kind == kind,
                    Identifier.value == value,
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if exists is None:
            session.add(
                Identifier(
                    id=new_ulid(),
                    entity_type=entity_type,
                    entity_id=entity_id,
                    kind=kind,
                    value=value,
                )
            )

    async def _ensure_work_identifiers(
        self, session: AsyncSession, work: Work, record: AdapterRecord
    ) -> None:
        existing = {i.lower() for i in (work.identifiers or [])}
        updated = list(work.identifiers or [])
        for token in sorted(record.identifiers()):
            lower = token.lower()
            if lower not in existing:
                updated.append(lower)
                existing.add(lower)
                kind, value = lower.split(":", 1)
                await self._ensure_identifier(session, "work", work.id, kind, value)
        work.identifiers = updated
