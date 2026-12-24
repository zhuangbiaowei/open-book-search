"""Many Copies（manycopies.org）在线目录连接器：实时检索，仅书目信息。

数据源核查记录：docs/sources/manycopies.md
接入方式：公开只读搜索接口 `https://manycopies.org/find?group=catalog&q=...&offset=...`
（0xSero / Sybil Solutions 维护的 Many Copies 在线书库与保存网络）。

访问类型策略（与《产品规划》"尊重知识产权"一致）：
- 只返回书目元数据（标题/作者/年份/语言/格式/DOI）与书目页入口（DOI → doi.org）；
- **不返回**种子 magnet、btih、文件哈希或任何受版权保护文件的下载入口；
- 有 DOI 时提供一个 `metadata_only` 入口指向 doi.org 书目页。
"""

from __future__ import annotations

from typing import Any

from obs_core.models import (
    AccessType,
    AdapterAccessPoint,
    AdapterManifest,
    AdapterQuery,
    AdapterRecord,
    AdapterSearchResult,
    Format,
    RateLimit,
    SourceKind,
)
from obs_core.normalize import normalize_doi, normalize_format, normalize_language, parse_year

from obs_adapters.base import BaseAdapter

SEARCH_URL = "https://manycopies.org/find"
DEFAULT_GROUP = "catalog"
PAGE_SIZE = 20  # /find 每次固定返回 20 行，offset 翻页

MANIFEST = AdapterManifest(
    id="manycopies",
    name="Many Copies",
    kind=SourceKind.METADATA,
    description=(
        "Many Copies（manycopies.org）在线保存目录：实时检索书目元数据，"
        "仅返回书目信息与 DOI 书目页，不输出种子/下载链接。"
    ),
    homepage="https://manycopies.org",
    languages=("en", "zh", "fr", "de", "es", "it", "pt", "nl", "ru", "ja"),
    book_types=("ebook", "paper", "metadata"),
    search_fields=("keyword", "title", "author"),
    supports_bulk_sync=False,
    supports_live_search=True,
    requires_auth=False,
    rate_limit=RateLimit(requests_per_minute=30, burst=3),
    metadata_license="mixed_item_licenses",
    access_types=(AccessType.METADATA_ONLY,),
    domains=("manycopies.org", "doi.org"),
)


def _clean_authors(value: Any) -> list[str]:
    text = str(value or "").strip()
    if not text:
        return []
    # 检索结果里论文作者可能附带期刊信息（"A; B · Journal · 2023"），只保留作者段
    text = text.split(" · ", 1)[0]
    parts = [part.strip() for part in text.split(";")]
    return [part for part in parts if part and part.lower() not in {"multiple authors", "unknown"}]


class ManyCopiesAdapter(BaseAdapter):
    manifest = MANIFEST

    @property
    def _search_url(self) -> str:
        return str(self.config.option("search_url", SEARCH_URL) or SEARCH_URL)

    @property
    def _group(self) -> str:
        return str(self.config.option("group", DEFAULT_GROUP) or DEFAULT_GROUP)

    async def search(self, query: AdapterQuery) -> AdapterSearchResult:
        if query.isbn13 or query.isbn10:
            return AdapterSearchResult(source_id=self.source_id, records=[], total=0)
        value = query.doi or query.keyword().strip()
        if len(value) < 2:
            return AdapterSearchResult(source_id=self.source_id, records=[], total=0)

        page = max(1, query.page)
        page_size = max(1, query.page_size)
        offset = (page - 1) * PAGE_SIZE
        data = await self._get_json(
            self._search_url,
            params={"group": self._group, "q": value, "offset": offset},
        )
        rows = data.get("rows") if isinstance(data, dict) else []
        records: list[AdapterRecord] = []
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            record = self._map(row)
            if record is not None:
                records.append(record)
        records = records[:page_size]
        return AdapterSearchResult(source_id=self.source_id, records=records, total=None)

    def _map(self, row: dict[str, Any]) -> AdapterRecord | None:
        title = str(row.get("title") or "").strip()
        if not title:
            return None
        source_id = str(row.get("source_id") or row.get("record_id") or row.get("key") or "").strip()
        record_id = source_id or f"title:{title.casefold()}"
        authors = _clean_authors(row.get("author"))
        language = normalize_language(row.get("lang")) if row.get("lang") else None
        year = parse_year(row.get("year")) if row.get("year") else None
        fmt_raw = str(row.get("format") or "").strip()
        fmt = normalize_format(fmt_raw) if fmt_raw else Format.UNKNOWN
        formats = [fmt] if fmt is not Format.UNKNOWN else []
        doi = normalize_doi(str(row.get("doi") or "")) if row.get("doi") else None
        access_points: list[AdapterAccessPoint] = []
        if doi:
            access_points.append(
                AdapterAccessPoint(
                    access_type=AccessType.METADATA_ONLY,
                    url=f"https://doi.org/{doi}",
                    format=Format.UNKNOWN,
                    requires_auth=False,
                )
            )
        return AdapterRecord(
            source_id=self.source_id,
            source_record_id=record_id,
            title=title,
            authors=authors,
            language=language,
            published_year=year,
            doi=doi,
            formats=formats,
            access_points=access_points,
            metadata_license="mixed_item_licenses",
            source_url="https://manycopies.org/",
            extra={
                # 仅保留目录来源与保存状态；不保存 btih / 文件哈希 / magnet（版权受限内容不暴露下载入口）
                "catalog_source_id": source_id,
                "kind": str(row.get("kind") or ""),
                "preservation_status": str(row.get("status") or ""),
            },
        )


ADAPTER = ManyCopiesAdapter
