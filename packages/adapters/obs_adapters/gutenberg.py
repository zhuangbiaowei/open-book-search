"""Project Gutenberg 连接器（经 Gutendex JSON API）。

数据源核查记录：docs/sources/gutenberg.md
能力：实时搜索（keyword/title/author）、分页批量同步（Gutendex /books?page=N）。
访问类型：仅 free_download（Project Gutenberg 全部为公共版权电子书）。
"""

from __future__ import annotations

from typing import Any

from obs_core.models import (
    AccessType,
    AdapterAccessPoint,
    AdapterBook,
    AdapterManifest,
    AdapterQuery,
    AdapterRecord,
    AdapterSearchResult,
    Format,
    RateLimit,
    SourceKind,
    SyncBatch,
)
from obs_core.normalize import normalize_format

from obs_adapters.base import BaseAdapter

API_BASE = "https://gutendex.com"

MANIFEST = AdapterManifest(
    id="gutenberg",
    name="Project Gutenberg",
    kind=SourceKind.PUBLIC_DOMAIN,
    description="Project Gutenberg 公共版权电子书目录（经 Gutendex API 访问）。",
    homepage="https://www.gutenberg.org",
    languages=("en", "fr", "de", "es", "it", "pt", "nl", "fi", "zh"),
    book_types=("public_domain", "ebook"),
    search_fields=("keyword", "title", "author"),
    supports_bulk_sync=True,
    supports_live_search=True,
    requires_auth=False,
    rate_limit=RateLimit(requests_per_minute=60, burst=5),
    metadata_license="public_domain",
    access_types=(AccessType.FREE_DOWNLOAD,),
    domains=("gutendex.com", "gutenberg.org"),
)

_MIME_MAP: dict[str, Format] = {
    "application/epub+zip": Format.EPUB,
    "text/html": Format.HTML,
    "application/x-mobipocket-ebook": Format.MOBI,
    "text/plain; charset=utf-8": Format.TXT,
    "text/plain": Format.TXT,
}


class GutenbergAdapter(BaseAdapter):
    manifest = MANIFEST

    @property
    def _base(self) -> str:
        return (self.config.base_url or API_BASE).rstrip("/")

    def _map(self, item: dict[str, Any]) -> AdapterRecord:
        book_id = str(item["id"])
        formats_raw = item.get("formats") or {}
        access_points: list[AdapterAccessPoint] = []
        formats: list[Format] = []
        cover_url: str | None = None
        for mime, url in formats_raw.items():
            if not url:
                continue
            if mime.startswith("image/"):
                cover_url = cover_url or str(url)
                continue
            fmt = _MIME_MAP.get(mime) or normalize_format(mime)
            if fmt is Format.UNKNOWN or fmt is Format.AUDIO or fmt in formats:
                continue
            formats.append(fmt)
            access_points.append(
                AdapterAccessPoint(
                    access_type=AccessType.FREE_DOWNLOAD,
                    url=str(url),
                    format=fmt,
                    requires_auth=False,
                    drm_free=True,
                )
            )
        authors = [str(a.get("name", "")).strip() for a in item.get("authors") or [] if a.get("name")]
        translators = [
            str(t.get("name", "")).strip() for t in item.get("translators") or [] if t.get("name")
        ]
        languages = item.get("languages") or []
        return AdapterRecord(
            source_id=self.source_id,
            source_record_id=book_id,
            title=str(item.get("title") or "").strip(),
            authors=authors,
            translators=translators,
            language=str(languages[0]) if languages else None,
            subjects=[str(s) for s in item.get("subjects") or []],
            cover_url=cover_url,
            formats=formats,
            access_points=access_points,
            metadata_license="public_domain",
            source_url=f"https://www.gutenberg.org/ebooks/{book_id}",
            popularity=item.get("download_count"),
            extra={"copyright": item.get("copyright")},
        )

    async def search(self, query: AdapterQuery) -> AdapterSearchResult:
        if query.isbn13 or query.isbn10 or query.doi:
            return AdapterSearchResult(source_id=self.source_id, records=[])
        params: dict[str, Any] = {"page": query.page}
        keyword = query.keyword()
        if keyword:
            params["search"] = keyword
        data = await self._get_json(f"{self._base}/books/", params=params)
        records = [self._map(item) for item in data.get("results") or [] if item.get("id") is not None]
        return AdapterSearchResult(
            source_id=self.source_id, records=records, total=data.get("count")
        )

    async def get_book(self, source_record_id: str) -> AdapterBook:
        data = await self._get_json(f"{self._base}/books/{source_record_id}/")
        if not isinstance(data, dict) or data.get("id") is None:
            raise ValueError(f"gutenberg record not found: {source_record_id}")
        return AdapterBook(**self._map(data).__dict__)

    async def sync_metadata(self, cursor: str | None = None) -> SyncBatch:
        page = int(cursor) if cursor else 1
        data = await self._get_json(f"{self._base}/books/", params={"page": page})
        records = [self._map(item) for item in data.get("results") or [] if item.get("id") is not None]
        has_next = bool(data.get("next"))
        return SyncBatch(
            records=records,
            next_cursor=str(page + 1) if has_next else None,
            done=not has_next,
        )


ADAPTER = GutenbergAdapter
