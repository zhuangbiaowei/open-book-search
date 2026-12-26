"""领域对象 / DTO → JSON 可序列化结构（API 响应形状的唯一出处）。"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

import obs_core.models as core
from obs_core.models import ACCESS_TYPE_LABELS, AccessStatus
from obs_core.normalize import normalize_title
from obs_core.rank import best_access_point


def access_brief(point: core.CandidateAccess | None) -> dict[str, Any] | None:
    if point is None:
        return None
    return {
        "id": point.id,
        "access_type": point.access_type.value,
        "access_type_label": ACCESS_TYPE_LABELS.get(point.access_type, point.access_type.value),
        "source_id": point.source_id,
        "url": point.url,
        "format": point.format.value,
        "status": point.status.value,
        "price": point.price,
        "currency": point.currency,
        "requires_auth": point.requires_auth,
        "last_checked_at": point.last_checked_at,
        "edition_id": getattr(point, "edition_id", None),
        "edition_title": getattr(point, "edition_title", None),
        "edition_language": getattr(point, "edition_language", None),
    }


def access_full(point: core.AccessPoint, source_id: str) -> dict[str, Any]:
    return {
        "id": point.id,
        "source_id": source_id,
        "access_type": point.access_type.value,
        "access_type_label": ACCESS_TYPE_LABELS.get(point.access_type, point.access_type.value),
        "url": point.url,
        "format": point.format.value,
        "status": point.status.value,
        "price": point.price,
        "currency": point.currency,
        "region": point.region,
        "requires_auth": point.requires_auth,
        "drm_free": point.drm_free,
        "last_checked_at": point.last_checked_at,
        "http_status": point.http_status,
        "latency_ms": point.latency_ms,
    }


def _summary_of_access_points(points: Sequence[core.AccessPoint | core.CandidateAccess]) -> dict[str, int]:
    summary: dict[str, int] = {}
    for point in points:
        if point.status is AccessStatus.BROKEN:
            continue
        summary[point.access_type.value] = summary.get(point.access_type.value, 0) + 1
    return summary


def _cover_of_work(work: core.Work) -> str | None:
    for edition in work.editions:
        if edition.cover_url:
            return edition.cover_url
    return None


def _resource_download_info(
    resource: Any,
    edition: Any,
    capability: Callable[[str, str | None, str | None], tuple[bool, str | None]] | None,
) -> dict[str, Any] | None:
    raw = resource.raw if isinstance(getattr(resource, "raw", None), dict) else {}
    extra = raw.get("extra") if isinstance(raw.get("extra"), dict) else {}
    meta = extra.get("swarmholler_download") if isinstance(extra, dict) else None
    if not isinstance(meta, dict) or not meta.get("md5") or not meta.get("source_id"):
        return None
    catalog = str(meta.get("catalog") or "books")
    md5 = str(meta.get("md5") or "")
    source_id = str(meta.get("source_id") or "")
    available, reason = (
        capability(catalog, md5, source_id)
        if capability is not None
        else (False, "unavailable")
    )
    return {
        "provider": "swarmholler",
        "resource_id": resource.id,
        "source_id": resource.source_id,
        "edition_id": edition.id,
        "edition_title": edition.title,
        "edition_language": edition.language,
        "format": resource.format.value,
        "catalog": catalog,
        "available": available,
        "unavailable_reason": None if available else reason,
    }


def serialize_work_detail(
    work: core.Work,
    sources: dict[str, Any] | None = None,
    download_capability: Callable[[str, str | None, str | None], tuple[bool, str | None]] | None = None,
) -> dict[str, Any]:
    sources = sources or {}
    metadata_sources: list[dict[str, Any]] = []
    seen_sources: set[str] = set()
    for edition in work.editions:
        for resource in edition.resources:
            if resource.source_id in seen_sources:
                continue
            seen_sources.add(resource.source_id)
            row = sources.get(resource.source_id)
            metadata_sources.append(
                {
                    "source_id": resource.source_id,
                    "name": getattr(row, "name", resource.source_id),
                    "kind": getattr(row, "kind", "unknown"),
                    "metadata_license": resource.metadata_license,
                    "source_url": resource.source_url,
                }
            )

    all_points = [
        point
        for edition in work.editions
        for resource in edition.resources
        for point in resource.access_points
    ]

    editions_out: list[dict[str, Any]] = []
    primary_edition = work.editions[0] if work.editions else None
    for edition in work.editions:
        resources_out = []
        for resource in edition.resources:
            row = sources.get(resource.source_id)
            resources_out.append(
                {
                    "resource_id": resource.id,
                    "source_id": resource.source_id,
                    "source_record_id": resource.source_record_id,
                    "source_name": getattr(row, "name", resource.source_id),
                    "format": resource.format.value,
                    "language": resource.language,
                    "metadata_license": resource.metadata_license,
                    "source_url": resource.source_url,
                    "access_points": [
                        access_full(point, resource.source_id) for point in resource.access_points
                    ],
                    "download": _resource_download_info(
                        resource, edition, download_capability
                    ),
                }
            )
        variant_note = None
        if primary_edition is not None and edition.id != primary_edition.id:
            if edition.language != primary_edition.language:
                variant_note = (
                    f"语言不同：{edition.language or '未知'}（主版本：{primary_edition.language or '未知'}）"
                )
            elif normalize_title(edition.title) != normalize_title(primary_edition.title):
                variant_note = "不同译名/版本"
        editions_out.append(
            {
                "edition_id": edition.id,
                "work_id": edition.work_id,
                "title": edition.title,
                "subtitle": edition.subtitle,
                "language": edition.language,
                "publisher": edition.publisher,
                "published_year": edition.published_year,
                "isbn10": edition.isbn10,
                "isbn13": edition.isbn13,
                "translators": edition.translators,
                "pages": edition.pages,
                "edition_statement": edition.edition_statement,
                "cover_url": edition.cover_url,
                "toc": edition.toc,
                "subjects": edition.subjects,
                "variant_note": variant_note,
                "resources": resources_out,
            }
        )

    return {
        "work_id": work.id,
        "title": work.title,
        "original_title": work.original_title,
        "authors": work.authors,
        "languages": work.languages,
        "subjects": work.subjects,
        "description": work.description,
        "first_published_year": work.first_published_year,
        "provisional": work.provisional,
        "identifiers": work.identifiers,
        "cover_url": _cover_of_work(work),
        "access_summary": _summary_of_access_points(all_points),
        "metadata_sources": metadata_sources,
        "editions": editions_out,
    }


def serialize_edition_detail(
    edition: core.Edition,
    sources: dict[str, Any] | None = None,
    download_capability: Callable[[str, str | None, str | None], tuple[bool, str | None]] | None = None,
) -> dict[str, Any]:
    sources = sources or {}
    all_points = [point for resource in edition.resources for point in resource.access_points]
    resources_out = []
    for resource in edition.resources:
        row = sources.get(resource.source_id)
        resources_out.append(
            {
                "resource_id": resource.id,
                "source_id": resource.source_id,
                "source_record_id": resource.source_record_id,
                "source_name": getattr(row, "name", resource.source_id),
                "format": resource.format.value,
                "language": resource.language,
                "metadata_license": resource.metadata_license,
                "source_url": resource.source_url,
                "access_points": [
                    access_full(point, resource.source_id) for point in resource.access_points
                ],
                "download": _resource_download_info(resource, edition, download_capability),
            }
        )
    return {
        "edition_id": edition.id,
        "work_id": edition.work_id,
        "title": edition.title,
        "subtitle": edition.subtitle,
        "language": edition.language,
        "publisher": edition.publisher,
        "published_year": edition.published_year,
        "isbn10": edition.isbn10,
        "isbn13": edition.isbn13,
        "translators": edition.translators,
        "pages": edition.pages,
        "edition_statement": edition.edition_statement,
        "cover_url": edition.cover_url,
        "toc": edition.toc,
        "subjects": edition.subjects,
        "access_summary": _summary_of_access_points(all_points),
        "resources": resources_out,
    }


def serialize_search_item(
    candidate: core.WorkCandidate,
    score: Any = None,
    download_capability: Callable[[str, str | None, str | None], tuple[bool, str | None]] | None = None,
) -> dict[str, Any]:
    primary = best_access_point(candidate.access_points)
    downloads_out: list[dict[str, Any]] = []
    for download in getattr(candidate, "downloads", []) or []:
        available, reason = (
            download_capability(
                download.catalog,
                download.md5,
                download.download_source_id,
            )
            if download_capability is not None
            else (False, "unavailable")
        )
        downloads_out.append(
            {
                "resource_id": download.resource_id,
                "edition_id": download.edition_id,
                "edition_title": download.edition_title,
                "edition_language": download.edition_language,
                "format": download.format.value,
                "source_id": download.source_id,
                "provider": "swarmholler",
                "available": available,
                "unavailable_reason": None if available else reason,
            }
        )
    formats: list[str] = []
    for edition in candidate.editions:
        for fmt in edition.formats:
            if fmt.value != "unknown" and fmt.value not in formats:
                formats.append(fmt.value)
    for point in candidate.access_points:
        if point.format.value != "unknown" and point.format.value not in formats:
            formats.append(point.format.value)

    item: dict[str, Any] = {
        "work_id": candidate.work_id,
        "title": candidate.title,
        "original_title": candidate.original_title,
        "authors": candidate.authors,
        "languages": candidate.languages,
        "subjects": candidate.subjects[:5],
        "year": candidate.year,
        "cover_url": candidate.cover_url,
        "provisional": candidate.provisional,
        "matched_edition_id": candidate.matched_edition_id,
        "access_summary": _summary_of_access_points(candidate.access_points),
        "available_formats": formats,
        "primary_access": access_brief(primary),
        "access_points": [access_brief(point) for point in candidate.access_points[:20]],
        "downloads": downloads_out,
        "source_ids": candidate.source_ids,
    }
    if score is not None:
        item["score"] = score
    return item
