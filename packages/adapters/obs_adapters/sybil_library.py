"""Sybil Library（library.sybilsolutions.ai）连接器：公共版权书库批量元数据同步。

数据源核查记录：docs/sources/sybil_library.md
数据来源：Sybil Solutions 的 library-registry 发布产物（站点静态文件 `data/library.json`，
每小时随 registry 发布更新），0xSero / Sybil Solutions 维护的公共版权阅读器书库。

只同步书目元数据（标题/作者/年代/译者/简介/封面/来源链接），不下载正文内容文件；
仅当条目显式给出 `downloadUrl`（公共版权 EPUB）或来源页 `sourceUrl` 时生成对应入口。
"""

from __future__ import annotations

import re
from typing import Any

from obs_core.models import (
    AccessType,
    AdapterAccessPoint,
    AdapterManifest,
    AdapterRecord,
    Format,
    RateLimit,
    SourceKind,
    SyncBatch,
)
from obs_core.normalize import normalize_format, normalize_language, parse_year

from obs_adapters.base import BaseAdapter

LIBRARY_URL = "https://library.sybilsolutions.ai/data/library.json"
SITE_BASE = "https://library.sybilsolutions.ai/"

MANIFEST = AdapterManifest(
    id="sybil_library",
    name="Sybil Library",
    kind=SourceKind.PUBLIC_DOMAIN,
    description=(
        "Sybil Library（library.sybilsolutions.ai）公共版权阅读器书库："
        "批量同步每小时发布的书目元数据（不下载正文文件）。"
    ),
    homepage="https://library.sybilsolutions.ai",
    languages=("en",),
    book_types=("public_domain", "ebook"),
    search_fields=(),
    supports_bulk_sync=True,
    supports_live_search=False,
    requires_auth=False,
    rate_limit=RateLimit(requests_per_minute=30, burst=3),
    metadata_license="public_domain",
    access_types=(AccessType.FREE_DOWNLOAD, AccessType.FREE_ONLINE_READ),
    domains=("library.sybilsolutions.ai",),
)

_PLACEHOLDER_AUTHORS = {"multiple authors", "anonymous", "unknown", "various"}
_EPUB_RE = re.compile(r"\.epub(?:$|[?#])", re.IGNORECASE)


def _split_people(value: Any) -> list[str]:
    text = str(value or "").strip()
    if not text:
        return []
    parts = re.split(r"\s*;\s*|\s+&\s+", text)
    return [
        part.strip()
        for part in parts
        if part.strip() and part.strip().lower() not in _PLACEHOLDER_AUTHORS
    ]


def _absolute_url(value: Any) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    if text.startswith(("http://", "https://")):
        return text
    if text.startswith("/"):
        return SITE_BASE.rstrip("/") + text
    return SITE_BASE + text


def _download_format(url: str) -> Format:
    fmt = normalize_format(url.rsplit("?", 1)[0].rsplit(".", 1)[-1] if "." in url else "")
    if fmt is Format.UNKNOWN and _EPUB_RE.search(url):
        fmt = Format.EPUB
    return fmt


class SybilLibraryAdapter(BaseAdapter):
    manifest = MANIFEST

    @property
    def _library_url(self) -> str:
        return str(self.config.option("library_url", LIBRARY_URL) or LIBRARY_URL)

    async def sync_metadata(self, cursor: str | None = None) -> SyncBatch:
        offset = 0
        if cursor and cursor.startswith("offset:"):
            try:
                offset = max(0, int(cursor.split(":", 1)[1]))
            except ValueError:
                offset = 0
        data = await self._get_json(self._library_url)
        books = data.get("books") if isinstance(data, dict) else []
        books = books if isinstance(books, list) else []
        batch_size = max(1, int(self.config.option("batch_size", 200)))
        chunk = books[offset : offset + batch_size]
        records: list[AdapterRecord] = []
        for item in chunk:
            if not isinstance(item, dict):
                continue
            record = self._map(item)
            if record is not None:
                records.append(record)
        next_offset = offset + len(chunk)
        done = next_offset >= len(books)
        return SyncBatch(
            records=records,
            next_cursor=None if done else f"offset:{next_offset}",
            done=done,
        )

    def _map(self, book: dict[str, Any]) -> AdapterRecord | None:
        record_id = str(book.get("id") or book.get("book") or "").strip()
        title = str(book.get("title") or "").strip()
        if not record_id or not title:
            return None
        authors = _split_people(book.get("author"))
        translators = _split_people(book.get("translator"))
        language = normalize_language(book.get("language")) or "en"
        year = parse_year(book.get("written")) if book.get("written") else None
        description = str(book.get("description") or "").strip() or None
        group = str(book.get("group") or "").strip()
        subjects = [group] if group else []
        cover_url = _absolute_url(book.get("cover"))

        source_url = str(book.get("sourceUrl") or book.get("source") or "").strip() or None
        if source_url and not source_url.startswith(("http://", "https://")):
            source_url = None
        download_url = str(book.get("downloadUrl") or "").strip() or None
        if download_url and not download_url.startswith(("http://", "https://")):
            download_url = None

        access_points: list[AdapterAccessPoint] = []
        formats: list[Format] = []
        if download_url:
            fmt = _download_format(download_url)
            if fmt is not Format.UNKNOWN and fmt not in formats:
                formats.append(fmt)
            access_points.append(
                AdapterAccessPoint(
                    access_type=AccessType.FREE_DOWNLOAD,
                    url=download_url,
                    format=fmt,
                    requires_auth=False,
                    drm_free=True,
                )
            )
        if source_url and source_url != download_url:
            access_points.append(
                AdapterAccessPoint(
                    access_type=AccessType.FREE_ONLINE_READ,
                    url=source_url,
                    format=Format.UNKNOWN,
                    requires_auth=False,
                    drm_free=True,
                )
            )

        return AdapterRecord(
            source_id=self.source_id,
            source_record_id=record_id,
            title=title,
            authors=authors,
            translators=translators,
            language=language,
            published_year=year,
            subjects=subjects,
            description=description,
            cover_url=cover_url,
            formats=formats,
            access_points=access_points,
            metadata_license="public_domain",
            source_url=source_url or SITE_BASE,
            extra={
                "registry_id": record_id,
                "group": group,
                "group_id": str(book.get("groupId") or ""),
                "source": str(book.get("source") or ""),
                "license": str(book.get("license") or ""),
                "written": str(book.get("written") or ""),
                "pages": book.get("pages"),
                "parts": book.get("parts"),
                "words": book.get("words"),
                "repo_url": str(book.get("repoUrl") or ""),
                "edition_note": str(book.get("editionNote") or ""),
            },
        )


ADAPTER = SybilLibraryAdapter
