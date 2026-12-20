"""由领域 Work 构造索引文档。"""

from __future__ import annotations

from collections.abc import Iterable

from obs_core.models import AccessStatus, AdapterRecord, Work
from obs_core.normalize import normalize_author, normalize_title, tokenize

from obs_index.base import WorkDoc


def _search_text(
    title: str,
    original_title: str | None,
    authors: Iterable[str],
    subjects: Iterable[str],
    description: str | None,
    identifiers: Iterable[str],
) -> str:
    pieces: list[str] = []
    pieces.extend(tokenize(title))
    if original_title:
        pieces.extend(tokenize(original_title))
    for author in authors:
        pieces.extend(tokenize(author))
    for subject in subjects:
        pieces.extend(tokenize(subject))
    if description:
        pieces.extend(tokenize(description[:1200]))
    for ident in identifiers:
        pieces.append(ident.lower())
    return " ".join(dict.fromkeys(pieces))


def build_work_doc(work: Work) -> WorkDoc:
    languages: list[str] = list(dict.fromkeys(work.languages or []))
    formats: set[str] = set()
    source_ids: set[str] = set()
    access_summary: dict[str, int] = {}
    year = work.first_published_year

    for edition in work.editions:
        if edition.language and edition.language not in languages:
            languages.append(edition.language)
        if year is None and edition.published_year:
            year = edition.published_year
        for resource in edition.resources:
            formats.add(resource.format.value)
            source_ids.add(resource.source_id)
            for point in resource.access_points:
                if point.status is AccessStatus.BROKEN:
                    continue
                access_summary[point.access_type.value] = (
                    access_summary.get(point.access_type.value, 0) + 1
                )

    title_norm = normalize_title(work.title)
    authors = [normalize_author(a) for a in work.authors]
    search_text = _search_text(
        work.title,
        work.original_title,
        authors,
        work.subjects,
        work.description,
        work.identifiers,
    )
    return WorkDoc(
        work_id=work.id,
        title=work.title,
        title_norm=title_norm,
        authors=authors,
        identifiers=list(work.identifiers),
        languages=languages,
        subjects=list(work.subjects),
        description=(work.description or "")[:2000],
        year=year,
        popularity=0,
        source_ids=sorted(source_ids),
        formats=sorted(formats),
        access_summary=access_summary,
        search_text=search_text,
    )


def build_doc_from_record(record: AdapterRecord, work_id: str) -> WorkDoc:
    """实时联邦结果尚未落库时的临时文档（不写索引，仅用于候选构造）。"""
    identifiers = sorted(record.identifiers())
    title_norm = normalize_title(record.title)
    authors = [normalize_author(a) for a in record.authors]
    languages = [record.language] if record.language else []
    access_summary: dict[str, int] = {}
    for point in record.access_points:
        access_summary[point.access_type.value] = access_summary.get(point.access_type.value, 0) + 1
    return WorkDoc(
        work_id=work_id,
        title=record.title,
        title_norm=title_norm,
        authors=authors,
        identifiers=identifiers,
        languages=languages,
        subjects=list(record.subjects),
        description=record.description or "",
        year=record.published_year,
        source_ids=[record.source_id],
        formats=[f.value for f in record.formats],
        access_summary=access_summary,
        search_text=_search_text(
            record.title,
            record.original_title,
            authors,
            record.subjects,
            record.description,
            identifiers,
        ),
    )
