"""Open Library 连接器（search.json）。

数据源核查记录：docs/sources/openlibrary.md
能力：实时搜索（keyword/title/author/isbn/publisher），提供全语言书目元数据与电子书获取状态。
访问类型：依据 ebook_access 字段显式映射（public → free_online_read；borrowable/printdisabled →
library_borrow；其余 → metadata_only），不推断。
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
    RateLimit,
    SourceKind,
)
from obs_core.normalize import normalize_isbn, normalize_language, parse_year
from obs_core.zh import chinese_variants

from obs_adapters.base import BaseAdapter

API_BASE = "https://openlibrary.org"

MANIFEST = AdapterManifest(
    id="openlibrary",
    name="Open Library",
    kind=SourceKind.DIGITAL_LIBRARY,
    description="Internet Archive 的开放图书馆目录，提供书目元数据与电子书借阅/阅读状态。",
    homepage="https://openlibrary.org",
    languages=("en", "zh", "fr", "de", "es", "it", "pt", "ru", "ja", "ko", "ar", "hi"),
    book_types=("ebook", "metadata"),
    search_fields=("keyword", "title", "author", "isbn", "publisher", "year"),
    supports_bulk_sync=False,
    supports_live_search=True,
    requires_auth=False,
    rate_limit=RateLimit(requests_per_minute=60, burst=5),
    metadata_license="cc0",
    access_types=(
        AccessType.FREE_ONLINE_READ,
        AccessType.LIBRARY_BORROW,
        AccessType.METADATA_ONLY,
    ),
    domains=("openlibrary.org", "archive.org", "covers.openlibrary.org"),
)

_FIELDS = ",".join(
    [
        "key",
        "title",
        "subtitle",
        "author_name",
        "first_publish_year",
        "isbn",
        "language",
        "ebook_access",
        "ia",
        "lending_identifier_s",
        "printdisabled_s",
        "public_scan_b",
        "cover_i",
        "publisher",
        "subject",
    ]
)


class OpenLibraryAdapter(BaseAdapter):
    manifest = MANIFEST

    @property
    def _base(self) -> str:
        return (self.config.base_url or API_BASE).rstrip("/")

    def _map(self, doc: dict[str, Any], prefer_isbn: str | None = None) -> AdapterRecord:
        key = str(doc.get("key") or "")
        source_url = f"https://openlibrary.org{key}" if key.startswith("/") else str(doc.get("url") or "")
        record_id = key.removeprefix("/works/").removeprefix("/books/") or key

        isbn13: str | None = None
        isbn10: str | None = None
        candidates: list[tuple[str | None, str | None]] = []
        for raw in doc.get("isbn") or []:
            cand10, cand13 = normalize_isbn(str(raw))
            if cand13 or cand10:
                candidates.append((cand10, cand13))
        if prefer_isbn:
            wanted13 = prefer_isbn if len(prefer_isbn) == 13 else None
            wanted10 = prefer_isbn if len(prefer_isbn) == 10 else None
            for cand10, cand13 in candidates:
                if (wanted13 and cand13 == wanted13) or (wanted10 and cand10 == wanted10):
                    isbn13, isbn10 = cand13, cand10
                    break
        if not isbn13 and not isbn10:
            for cand10, cand13 in candidates:
                if cand13 and not isbn13:
                    isbn13 = cand13
                if cand10 and not isbn10:
                    isbn10 = cand10
                if isbn13 and isbn10:
                    break

        languages = [normalize_language(str(lang)) for lang in doc.get("language") or []]
        language = next((lang for lang in languages if lang), None)
        cover_id = doc.get("cover_i")
        cover_url = f"https://covers.openlibrary.org/b/id/{cover_id}-M.jpg" if cover_id else None

        ia_ids = doc.get("ia") or []
        ia_id = str(ia_ids[0]) if ia_ids else None
        lending_id = doc.get("lending_identifier_s") or ia_id
        ebook_access = str(doc.get("ebook_access") or "no_ebook")

        access_points: list[AdapterAccessPoint] = []
        if ebook_access == "public":
            url = f"https://archive.org/details/{ia_id}" if ia_id else source_url
            access_points.append(
                AdapterAccessPoint(
                    access_type=AccessType.FREE_ONLINE_READ, url=url, requires_auth=False
                )
            )
        elif ebook_access == "borrowable":
            url = f"https://archive.org/details/{lending_id}" if lending_id else source_url
            access_points.append(
                AdapterAccessPoint(
                    access_type=AccessType.LIBRARY_BORROW, url=url, requires_auth=True
                )
            )
        elif ebook_access == "printdisabled":
            url = f"https://openlibrary.org{key}" if key.startswith("/") else source_url
            access_points.append(
                AdapterAccessPoint(
                    access_type=AccessType.LIBRARY_BORROW, url=url, requires_auth=True
                )
            )
        if not access_points:
            access_points.append(
                AdapterAccessPoint(access_type=AccessType.METADATA_ONLY, url=source_url)
            )

        return AdapterRecord(
            source_id=self.source_id,
            source_record_id=record_id,
            title=str(doc.get("title") or "").strip(),
            authors=[str(a) for a in doc.get("author_name") or []],
            language=language,
            publisher=str((doc.get("publisher") or [None])[0]) if doc.get("publisher") else None,
            published_year=parse_year(doc.get("first_publish_year")),
            isbn10=isbn10,
            isbn13=isbn13,
            subjects=[str(s) for s in (doc.get("subject") or [])[:10]],
            cover_url=cover_url,
            access_points=access_points,
            metadata_license="cc0",
            source_url=source_url,
            extra={"ebook_access": ebook_access},
        )

    @staticmethod
    def _field_variants(field: str, value: str) -> str:
        """字段查询的简繁变体：`title:("國史大綱" OR "国史大纲")`。"""
        quoted = [f'"{variant.replace(chr(34), " ")}"' for variant in chinese_variants(value)]
        return f"{field}:(" + " OR ".join(quoted) + ")"

    @staticmethod
    def _text_variants(value: str) -> str:
        """自由文本的简繁变体：`国史大纲 OR 國史大綱`（不加引号，保留多词 AND 语义）。"""
        return " OR ".join(chinese_variants(value))

    async def search(self, query: AdapterQuery) -> AdapterSearchResult:
        params: dict[str, Any] = {
            "limit": query.page_size,
            "page": query.page,
            "fields": _FIELDS,
        }
        if query.isbn13:
            params["isbn"] = query.isbn13
        elif query.isbn10:
            params["isbn"] = query.isbn10
        elif query.doi:
            return AdapterSearchResult(source_id=self.source_id, records=[])
        elif query.title:
            params["q"] = self._field_variants("title", query.title)
        elif query.author:
            params["q"] = self._field_variants("author", query.author)
        elif query.publisher:
            params["publisher"] = query.publisher
        elif query.keyword():
            params["q"] = self._text_variants(query.keyword())
        else:
            return AdapterSearchResult(source_id=self.source_id, records=[])

        data = await self._get_json(f"{self._base}/search.json", params=params)
        prefer_isbn = query.isbn13 or query.isbn10
        records = [
            self._map(doc, prefer_isbn=prefer_isbn)
            for doc in data.get("docs") or []
            if doc.get("key") and doc.get("title")
        ]
        return AdapterSearchResult(
            source_id=self.source_id, records=records, total=data.get("numFound")
        )

    async def get_book(self, source_record_id: str) -> AdapterBook:
        key = source_record_id if source_record_id.startswith("/") else f"/works/{source_record_id}"
        data = await self._get_json(f"{self._base}{key}.json")
        if not isinstance(data, dict):
            raise ValueError(f"openlibrary record not found: {source_record_id}")
        merged = dict(data)
        merged.setdefault("key", key)
        return AdapterBook(**self._map(merged).__dict__)


ADAPTER = OpenLibraryAdapter
