"""书格（shuge.org）连接器：WordPress REST 实时搜索。

数据源核查记录：docs/sources/shuge.md
能力：实时搜索（keyword/title）；中文古籍与开放文献。
访问类型：免费在线阅读（站点页面本身公开可访问）；不标记为免费下载以避免推断。
"""

from __future__ import annotations

import asyncio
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

from obs_adapters.base import AdapterError, BaseAdapter
from obs_adapters.util import strip_html

API_BASE = "https://www.shuge.org/wp-json/wp/v2"

MANIFEST = AdapterManifest(
    id="shuge",
    name="书格",
    kind=SourceKind.CHINESE_CLASSICS,
    description="书格（shuge.org）中文古籍与开放文献分享站点（WordPress REST 实时搜索）。",
    homepage="https://www.shuge.org",
    languages=("zh",),
    book_types=("chinese_classics", "ebook"),
    search_fields=("keyword", "title"),
    supports_bulk_sync=False,
    supports_live_search=True,
    requires_auth=False,
    rate_limit=RateLimit(requests_per_minute=20, burst=2),
    metadata_license="shuge_site_terms",
    access_types=(AccessType.FREE_ONLINE_READ,),
    domains=("shuge.org",),
)


class ShugeAdapter(BaseAdapter):
    manifest = MANIFEST

    @property
    def _base(self) -> str:
        return (self.config.base_url or API_BASE).rstrip("/")

    @property
    def _detail_limit(self) -> int:
        return int(self.config.option("detail_limit", 8))

    def _record_from_search_hit(self, hit: dict[str, Any]) -> AdapterRecord:
        url = str(hit.get("url") or "")
        return AdapterRecord(
            source_id=self.source_id,
            source_record_id=str(hit.get("id")),
            title=str(hit.get("title") or "").strip(),
            language="zh",
            access_points=[
                AdapterAccessPoint(access_type=AccessType.FREE_ONLINE_READ, url=url, requires_auth=False)
            ],
            metadata_license="shuge_site_terms",
            source_url=url,
        )

    async def _enrich(self, record_id: str) -> AdapterRecord | None:
        try:
            data = await self._get_json(
                f"{self._base}/portfolio/{record_id}",
                params={"_fields": "id,date,link,title,excerpt"},
            )
        except (AdapterError, ValueError):
            return None
        if not isinstance(data, dict) or not data.get("id"):
            return None
        title_field = data.get("title")
        title = str(
            (title_field.get("rendered") if isinstance(title_field, dict) else title_field) or ""
        )
        title = strip_html(title) or ""
        if not title:
            return None
        link = str(data.get("link") or "")
        excerpt = data.get("excerpt")
        description = strip_html(
            excerpt.get("rendered") if isinstance(excerpt, dict) else excerpt
        )
        return AdapterRecord(
            source_id=self.source_id,
            source_record_id=str(data["id"]),
            title=title,
            language="zh",
            published_year=parse_year(data.get("date")),
            description=description,
            access_points=[
                AdapterAccessPoint(access_type=AccessType.FREE_ONLINE_READ, url=link, requires_auth=False)
            ],
            metadata_license="shuge_site_terms",
            source_url=link,
        )

    async def search(self, query: AdapterQuery) -> AdapterSearchResult:
        if query.isbn13 or query.isbn10 or query.doi:
            return AdapterSearchResult(source_id=self.source_id, records=[])
        keyword = query.title or query.keyword()
        if not keyword:
            return AdapterSearchResult(source_id=self.source_id, records=[])
        data = await self._get_json(
            f"{self._base}/search",
            params={"search": keyword, "per_page": query.page_size, "page": query.page},
        )
        if not isinstance(data, list):
            return AdapterSearchResult(source_id=self.source_id, records=[])
        base_records = [self._record_from_search_hit(hit) for hit in data if hit.get("id")]
        records: list[AdapterRecord] = []
        enrich_targets = base_records[: self._detail_limit]
        enriched = await asyncio.gather(
            *(self._enrich(record.source_record_id) for record in enrich_targets),
            return_exceptions=True,
        )
        by_id: dict[str, AdapterRecord] = {}
        for item in enriched:
            if isinstance(item, AdapterRecord):
                by_id[item.source_record_id] = item
        for record in base_records:
            records.append(by_id.get(record.source_record_id, record))
        return AdapterSearchResult(source_id=self.source_id, records=records, total=len(records))

    async def get_book(self, source_record_id: str) -> AdapterBook:
        record = await self._enrich(source_record_id)
        if record is None:
            raise ValueError(f"shuge record not found: {source_record_id}")
        return AdapterBook(**record.__dict__)


ADAPTER = ShugeAdapter
