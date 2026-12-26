"""数据访问层：ORM 行 ↔ 领域对象/DTO 映射与查询辅助。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC

import obs_core.models as core
from obs_core.normalize import normalize_title
from obs_core.resolver import WorkRef
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from obs_api.models import (
    AccessPoint,
    Edition,
    Identifier,
    Resource,
    Source,
    Work,
    WorkMerge,
)

# ---------------------------------------------------------------------------
# Source
# ---------------------------------------------------------------------------


async def ensure_sources(session: AsyncSession, manifests: Sequence[core.AdapterManifest]) -> None:
    """把连接器清单（manifest）落库，供健康状态与 /sources 接口使用。"""
    existing = {
        row.id: row for row in (await session.execute(select(Source))).scalars().all()
    }
    for manifest in manifests:
        row = existing.get(manifest.id)
        payload = {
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
            "domains": list(manifest.domains),
            "version": manifest.version,
        }
        if row is None:
            session.add(
                Source(
                    id=manifest.id,
                    name=manifest.name,
                    kind=manifest.kind.value,
                    manifest=payload,
                    enabled=True,
                    health_status="unknown",
                )
            )
        else:
            row.name = manifest.name
            row.kind = manifest.kind.value
            row.manifest = payload
    await session.flush()


async def update_source_health(
    session: AsyncSession, source_id: str, status: str, error: str | None = None
) -> None:
    from datetime import datetime

    row = await session.get(Source, source_id)
    if row is None:
        return
    row.health_status = status
    row.last_health_at = datetime.now(UTC)
    row.last_error = (error or "")[:2000] or None


async def source_rows(session: AsyncSession) -> dict[str, Source]:
    return {row.id: row for row in (await session.execute(select(Source))).scalars().all()}


# ---------------------------------------------------------------------------
# ORM → 领域对象
# ---------------------------------------------------------------------------


def access_point_to_domain(row: AccessPoint) -> core.AccessPoint:
    return core.AccessPoint(
        id=row.id,
        resource_id=row.resource_id,
        access_type=core.AccessType(row.access_type),
        url=row.url,
        format=core.Format(row.format),
        price=row.price,
        currency=row.currency,
        region=row.region,
        requires_auth=row.requires_auth,
        drm_free=row.drm_free,
        status=core.AccessStatus(row.status),
        last_checked_at=row.last_checked_at.isoformat() if row.last_checked_at else None,
        http_status=row.http_status,
        latency_ms=row.latency_ms,
    )


def resource_to_domain(row: Resource, access_points: Sequence[AccessPoint]) -> core.Resource:
    return core.Resource(
        id=row.id,
        edition_id=row.edition_id,
        source_id=row.source_id,
        source_record_id=row.source_record_id,
        format=core.Format(row.format),
        file_size=row.file_size,
        language=row.language,
        metadata_license=row.metadata_license,
        source_url=row.source_url,
        raw=dict(row.raw or {}),
        access_points=[access_point_to_domain(ap) for ap in access_points],
    )


def edition_to_domain(
    row: Edition, resources: Sequence[Resource], aps_by_resource: dict[str, list[AccessPoint]]
) -> core.Edition:
    return core.Edition(
        id=row.id,
        work_id=row.work_id,
        title=row.title,
        subtitle=row.subtitle,
        language=row.language,
        publisher=row.publisher,
        published_year=row.published_year,
        isbn10=row.isbn10,
        isbn13=row.isbn13,
        translators=list(row.translators or []),
        pages=row.pages,
        edition_statement=row.edition_statement,
        cover_url=row.cover_url,
        toc=list(row.toc or []),
        subjects=list(row.subjects or []),
        resources=[
            resource_to_domain(res, aps_by_resource.get(res.id, []))
            for res in sorted(resources, key=lambda r: (r.source_id, r.id))
        ],
    )


def work_to_domain(
    row: Work,
    editions: Sequence[Edition],
    resources_by_edition: dict[str, list[Resource]],
    aps_by_resource: dict[str, list[AccessPoint]],
) -> core.Work:
    ordered = sorted(editions, key=lambda e: (e.published_year is None, e.published_year or 0, e.id))
    return core.Work(
        id=row.id,
        title=row.title,
        original_title=row.original_title,
        authors=list(row.authors or []),
        languages=list(row.languages or []),
        subjects=list(row.subjects or []),
        description=row.description,
        first_published_year=row.first_published_year,
        identifiers=list(row.identifiers or []),
        provisional=row.provisional,
        editions=[
            edition_to_domain(ed, resources_by_edition.get(ed.id, []), aps_by_resource)
            for ed in ordered
        ],
    )


# ---------------------------------------------------------------------------
# 批量加载
# ---------------------------------------------------------------------------


async def _batch_children(
    session: AsyncSession, edition_ids: Sequence[str]
) -> tuple[dict[str, list[Resource]], dict[str, list[AccessPoint]]]:
    resources_by_edition: dict[str, list[Resource]] = {}
    aps_by_resource: dict[str, list[AccessPoint]] = {}
    if not edition_ids:
        return resources_by_edition, aps_by_resource
    resources = (
        await session.execute(select(Resource).where(Resource.edition_id.in_(edition_ids)))
    ).scalars().all()
    resource_ids = [r.id for r in resources]
    for resource in resources:
        resources_by_edition.setdefault(resource.edition_id, []).append(resource)
    if resource_ids:
        access_points = (
            await session.execute(
                select(AccessPoint).where(AccessPoint.resource_id.in_(resource_ids))
            )
        ).scalars().all()
        for ap in access_points:
            aps_by_resource.setdefault(ap.resource_id, []).append(ap)
    return resources_by_edition, aps_by_resource


async def load_work_domains(session: AsyncSession, work_ids: Sequence[str]) -> list[core.Work]:
    if not work_ids:
        return []
    works = (await session.execute(select(Work).where(Work.id.in_(list(work_ids))))).scalars().all()
    if not works:
        return []
    editions = (
        await session.execute(select(Edition).where(Edition.work_id.in_([w.id for w in works])))
    ).scalars().all()
    resources_by_edition, aps_by_resource = await _batch_children(session, [e.id for e in editions])
    editions_by_work: dict[str, list[Edition]] = {}
    for edition in editions:
        if edition.work_id:
            editions_by_work.setdefault(edition.work_id, []).append(edition)
    by_id = {
        work.id: work_to_domain(
            work, editions_by_work.get(work.id, []), resources_by_edition, aps_by_resource
        )
        for work in works
    }
    ordered: list[core.Work] = []
    for work_id in work_ids:
        domain = by_id.get(work_id)
        if domain is not None:
            ordered.append(domain)
    return ordered


async def load_work_candidates(
    session: AsyncSession, work_ids: Sequence[str]
) -> list[core.WorkCandidate]:
    """由数据库批量构造排序候选（保持传入 work_ids 的顺序）。"""
    if not work_ids:
        return []
    works = (await session.execute(select(Work).where(Work.id.in_(list(work_ids))))).scalars().all()
    if not works:
        return []
    editions = (
        await session.execute(select(Edition).where(Edition.work_id.in_([w.id for w in works])))
    ).scalars().all()
    resources_by_edition, aps_by_resource = await _batch_children(session, [e.id for e in editions])

    editions_by_work: dict[str, list[Edition]] = {}
    for edition in editions:
        if edition.work_id:
            editions_by_work.setdefault(edition.work_id, []).append(edition)

    candidates: dict[str, core.WorkCandidate] = {}
    for work in works:
        edition_rows = sorted(
            editions_by_work.get(work.id, []),
            key=lambda e: (e.published_year is None, e.published_year or 0, e.id),
        )
        candidate_editions: list[core.CandidateEdition] = []
        access_points: list[core.CandidateAccess] = []
        downloads: list[core.CandidateDownload] = []
        source_ids: set[str] = set()
        identifiers: set[str] = set(work.identifiers or [])
        normalized_identifiers = {i.lower() for i in identifiers}

        for edition in edition_rows:
            formats: list[core.Format] = []
            for resource in resources_by_edition.get(edition.id, []):
                source_ids.add(resource.source_id)
                raw = resource.raw if isinstance(resource.raw, dict) else {}
                extra = raw.get("extra") if isinstance(raw.get("extra"), dict) else {}
                swarm_dl = extra.get("swarmholler_download") if isinstance(extra, dict) else None
                if isinstance(swarm_dl, dict) and swarm_dl.get("md5") and swarm_dl.get("source_id"):
                    downloads.append(
                        core.CandidateDownload(
                            resource_id=resource.id,
                            edition_id=edition.id,
                            edition_title=edition.title,
                            edition_language=edition.language,
                            format=core.Format(resource.format),
                            source_id=resource.source_id,
                            source_record_id=resource.source_record_id,
                            catalog=str(swarm_dl.get("catalog") or "books"),
                            md5=str(swarm_dl.get("md5")),
                            download_source_id=str(swarm_dl.get("source_id")),
                        )
                    )
                if resource.format != core.Format.UNKNOWN.value:
                    fmt = core.Format(resource.format)
                    if fmt not in formats:
                        formats.append(fmt)
                for ap in aps_by_resource.get(resource.id, []):
                    ap_format = core.Format(ap.format)
                    if ap_format not in core.Format.UNKNOWN and ap_format not in formats:
                        formats.append(ap_format)
                    access_points.append(
                        core.CandidateAccess(
                            access_type=core.AccessType(ap.access_type),
                            source_id=resource.source_id,
                            status=core.AccessStatus(ap.status),
                            format=ap_format,
                            price=ap.price,
                            currency=ap.currency,
                            url=ap.url,
                            id=ap.id,
                            requires_auth=ap.requires_auth,
                            last_checked_at=ap.last_checked_at.isoformat() if ap.last_checked_at else None,
                            http_status=ap.http_status,
                            edition_id=edition.id,
                            edition_title=edition.title,
                            edition_language=edition.language,
                        )
                    )
            if edition.isbn13:
                normalized_identifiers.add(f"isbn13:{edition.isbn13}")
            if edition.isbn10:
                normalized_identifiers.add(f"isbn10:{edition.isbn10}")
            candidate_editions.append(
                core.CandidateEdition(
                    edition_id=edition.id,
                    title=edition.title,
                    language=edition.language,
                    publisher=edition.publisher,
                    published_year=edition.published_year,
                    isbn13=edition.isbn13,
                    formats=formats,
                )
            )

        candidates[work.id] = core.WorkCandidate(
            work_id=work.id,
            title=work.title,
            original_title=work.original_title,
            authors=list(work.authors or []),
            languages=list(work.languages or []),
            subjects=list(work.subjects or []),
            description=work.description,
            year=work.first_published_year,
            identifiers=normalized_identifiers,
            editions=candidate_editions,
            access_points=access_points,
            downloads=downloads,
            source_ids=sorted(source_ids),
            provisional=work.provisional,
            from_index=True,
            cover_url=next((e.cover_url for e in edition_rows if e.cover_url), None),
            matched_edition_id=candidate_editions[0].edition_id if candidate_editions else None,
        )
    return [candidates[work_id] for work_id in work_ids if work_id in candidates]


# ---------------------------------------------------------------------------
# 详情
# ---------------------------------------------------------------------------


async def resolve_work_merge(session: AsyncSession, work_id: str, max_hops: int = 5) -> str:
    current = work_id
    for _ in range(max_hops):
        redirect = await session.get(WorkMerge, current)
        if redirect is None:
            return current
        current = redirect.target_work_id
    return current


async def get_work_domain(session: AsyncSession, work_id: str) -> core.Work | None:
    resolved = await resolve_work_merge(session, work_id)
    works = await load_work_domains(session, [resolved])
    return works[0] if works else None


async def get_edition_domain(session: AsyncSession, edition_id: str) -> core.Edition | None:
    edition = await session.get(Edition, edition_id)
    if edition is None:
        return None
    resources_by_edition, aps_by_resource = await _batch_children(session, [edition.id])
    return edition_to_domain(edition, resources_by_edition.get(edition.id, []), aps_by_resource)


# ---------------------------------------------------------------------------
# 归并候选召回
# ---------------------------------------------------------------------------


def _parse_identifier(token: str) -> tuple[str, str] | None:
    if ":" not in token:
        return None
    kind, value = token.split(":", 1)
    return kind.strip().lower(), value.strip().lower()


async def find_work_refs_by_identifiers(
    session: AsyncSession, identifiers: Sequence[str]
) -> list[WorkRef]:
    tokens = [t for t in (_parse_identifier(i) for i in identifiers) if t]
    if not tokens:
        return []
    pairs = [(kind, value) for kind, value in tokens]
    conditions = [((Identifier.kind == kind) & (Identifier.value == value)) for kind, value in pairs]
    rows = (
        await session.execute(select(Identifier).where(or_(*conditions)))
    ).scalars().all()
    work_ids: set[str] = set()
    for row in rows:
        if row.entity_type == "work":
            work_ids.add(row.entity_id)
        else:
            edition = await session.get(Edition, row.entity_id)
            if edition and edition.work_id:
                work_ids.add(edition.work_id)
    if not work_ids:
        return []
    return await load_work_refs(session, sorted(work_ids))


async def find_work_refs_by_title(
    session: AsyncSession,
    title_norm: str,
    *,
    exclude: set[str] | None = None,
    limit: int = 5,
) -> list[WorkRef]:
    if not title_norm:
        return []
    exclude = exclude or set()
    similarity = func.similarity(Work.title_norm, title_norm)
    stmt = (
        select(Work.id)
        .where(
            or_(
                Work.title_norm.ilike(f"%{title_norm}%"),
                similarity > 0.3,
            )
        )
        .order_by(similarity.desc())
        .limit(limit + len(exclude))
    )
    rows = (await session.execute(stmt)).scalars().all()
    work_ids = [wid for wid in rows if wid not in exclude][:limit]
    if not work_ids:
        return []
    return await load_work_refs(session, work_ids)


async def load_work_refs(session: AsyncSession, work_ids: Sequence[str]) -> list[WorkRef]:
    if not work_ids:
        return []
    works = (await session.execute(select(Work).where(Work.id.in_(list(work_ids))))).scalars().all()
    if not works:
        return []
    editions = (
        await session.execute(select(Edition).where(Edition.work_id.in_([w.id for w in works])))
    ).scalars().all()
    ident_rows = (
        await session.execute(
            select(Identifier).where(
                or_(
                    (Identifier.entity_type == "work") & (Identifier.entity_id.in_([w.id for w in works])),
                    (Identifier.entity_type == "edition")
                    & (Identifier.entity_id.in_([e.id for e in editions] or ["-"])),
                )
            )
        )
    ).scalars().all()
    identifiers_by_work: dict[str, set[str]] = {w.id: {i.lower() for i in (w.identifiers or [])} for w in works}
    edition_to_work = {e.id: e.work_id for e in editions if e.work_id}
    for row in ident_rows:
        token = f"{row.kind}:{row.value}".lower()
        work_id = row.entity_id if row.entity_type == "work" else edition_to_work.get(row.entity_id)
        if work_id:
            identifiers_by_work.setdefault(work_id, set()).add(token)

    editions_by_work: dict[str, list[Edition]] = {}
    for edition in editions:
        if edition.work_id:
            editions_by_work.setdefault(edition.work_id, []).append(edition)

    refs: list[WorkRef] = []
    for work in works:
        work_editions = editions_by_work.get(work.id, [])
        latest = max(
            (e.published_year for e in work_editions if e.published_year is not None), default=None
        )
        publisher = next((e.publisher for e in work_editions if e.publisher), None)
        language = (work.languages or [None])[0] or next(
            (e.language for e in work_editions if e.language), None
        )
        refs.append(
            WorkRef(
                work_id=work.id,
                title=work.title,
                original_title=work.original_title,
                authors=list(work.authors or []),
                language=language,
                publisher=publisher,
                year=latest or work.first_published_year,
                identifiers=identifiers_by_work.get(work.id, set()),
            )
        )
    return refs


def normalize_title_for_lookup(title: str) -> str:
    return normalize_title(title)
