"""Google Books 连接器（volumes API，仅使用元数据能力）。

数据源核查记录：docs/sources/googlebooks.md
能力：实时搜索（keyword/title/author/isbn/publisher）。
访问类型：依据 accessInfo.viewability 与 saleInfo 显式字段映射；
默认至少 metadata_only，不把预览当免费下载。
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
from obs_core.normalize import parse_year

from obs_adapters.base import BaseAdapter

API_BASE = "https://www.googleapis.com/books/v1"

MANIFEST = AdapterManifest(
    id="googlebooks",
    name="Google Books",
    kind=SourceKind.METADATA,
    description="Google Books 书目元数据（ISBN 覆盖广，仅使用 API 授权范围内的元数据与获取入口信息）。",
    homepage="https://books.google.com",
    languages=("en", "zh", "fr", "de", "es", "it", "pt", "ru", "ja", "ko", "ar", "nl"),
    book_types=("metadata", "ebook"),
    search_fields=("keyword", "title", "author", "isbn", "publisher"),
    supports_bulk_sync=False,
    supports_live_search=True,
    requires_auth=False,
    rate_limit=RateLimit(requests_per_minute=60, burst=5),
    metadata_license="google_books_api_terms",
    access_types=(
        AccessType.FREE_ONLINE_READ,
        AccessType.PURCHASE,
        AccessType.METADATA_ONLY,
    ),
    domains=("googleapis.com", "books.google.com", "play.google.com"),
)


class GoogleBooksAdapter(BaseAdapter):
    manifest = MANIFEST

    @property
    def _base(self) -> str:
        return (self.config.base_url or API_BASE).rstrip("/")

    @staticmethod
    def _quote(value: str) -> str:
        text = value.replace('"', " ").strip()
        return f'"{text}"' if " " in text else text

    def _build_q(self, query: AdapterQuery) -> str:
        parts: list[str] = []
        if query.isbn13:
            parts.append(f"isbn:{query.isbn13}")
        elif query.isbn10:
            parts.append(f"isbn:{query.isbn10}")
        elif query.doi:
            return ""
        if query.title:
            parts.append(f"intitle:{self._quote(query.title)}")
        if query.author:
            parts.append(f"inauthor:{self._quote(query.author)}")
        if query.publisher:
            parts.append(f"inpublisher:{self._quote(query.publisher)}")
        if not parts and query.text:
            parts.append(query.text)
        return "+".join(parts)

    def _map(self, item: dict[str, Any]) -> AdapterRecord:
        volume_id = str(item.get("id") or "")
        info = item.get("volumeInfo") or {}
        access = item.get("accessInfo") or {}
        sale = item.get("saleInfo") or {}

        web_url = f"https://books.google.com/books?id={volume_id}"
        source_url = str(info.get("canonicalVolumeLink") or web_url)
        access_points: list[AdapterAccessPoint] = []

        buy_link = sale.get("buyLink")
        if sale.get("saleability") == "FOR_SALE" and buy_link:
            price_info = sale.get("listPrice") or {}
            access_points.append(
                AdapterAccessPoint(
                    access_type=AccessType.PURCHASE,
                    url=str(buy_link),
                    price=price_info.get("amount"),
                    currency=price_info.get("currencyCode"),
                )
            )

        viewability = access.get("viewability")
        epub_available = bool((access.get("epub") or {}).get("isAvailable"))
        pdf_available = bool((access.get("pdf") or {}).get("isAvailable"))
        if viewability == "ALL_PAGES" and (epub_available or pdf_available):
            access_points.append(
                AdapterAccessPoint(
                    access_type=AccessType.FREE_ONLINE_READ,
                    url=web_url,
                    requires_auth=False,
                )
            )

        if not any(ap.access_type is AccessType.FREE_ONLINE_READ for ap in access_points):
            # 无全文阅读能力时，书目页本身作为"仅提供书目信息"入口保留
            access_points.append(AdapterAccessPoint(access_type=AccessType.METADATA_ONLY, url=source_url))

        isbn10: str | None = None
        isbn13: str | None = None
        for ident in info.get("industryIdentifiers") or []:
            value = str(ident.get("identifier") or "")
            kind = str(ident.get("type") or "")
            if kind == "ISBN_13" and not isbn13:
                isbn13 = value
            elif kind == "ISBN_10" and not isbn10:
                isbn10 = value

        image_links = info.get("imageLinks") or {}
        cover_url = image_links.get("thumbnail") or image_links.get("smallThumbnail")
        if cover_url:
            cover_url = str(cover_url).replace("http://", "https://")

        authors = [str(a) for a in info.get("authors") or []]
        published = info.get("publishedDate")
        return AdapterRecord(
            source_id=self.source_id,
            source_record_id=volume_id,
            title=str(info.get("title") or "").strip(),
            authors=authors,
            language=str(info.get("language")) if info.get("language") else None,
            publisher=str(info.get("publisher")) if info.get("publisher") else None,
            published_year=parse_year(published),
            isbn10=isbn10,
            isbn13=isbn13,
            subjects=[str(s) for s in info.get("categories") or []],
            description=str(info.get("description")) if info.get("description") else None,
            cover_url=cover_url,
            access_points=access_points,
            metadata_license="google_books_api_terms",
            source_url=source_url,
            popularity=None,
            extra={"viewability": viewability, "page_count": info.get("pageCount")},
        )

    async def search(self, query: AdapterQuery) -> AdapterSearchResult:
        q = self._build_q(query)
        if not q:
            return AdapterSearchResult(source_id=self.source_id, records=[])
        params: dict[str, Any] = {
            "q": q,
            "maxResults": query.page_size,
            "startIndex": (query.page - 1) * query.page_size,
        }
        if self.config.api_key:
            params["key"] = self.config.api_key
        data = await self._get_json(f"{self._base}/volumes", params=params)
        records = [
            self._map(item)
            for item in data.get("items") or []
            if (item.get("volumeInfo") or {}).get("title")
        ]
        return AdapterSearchResult(
            source_id=self.source_id, records=records, total=data.get("totalItems")
        )

    async def get_book(self, source_record_id: str) -> AdapterBook:
        params: dict[str, Any] = {}
        if self.config.api_key:
            params["key"] = self.config.api_key
        data = await self._get_json(f"{self._base}/volumes/{source_record_id}", params=params)
        if not isinstance(data, dict) or not (data.get("volumeInfo") or {}).get("title"):
            raise ValueError(f"googlebooks record not found: {source_record_id}")
        return AdapterBook(**self._map(data).__dict__)


ADAPTER = GoogleBooksAdapter
