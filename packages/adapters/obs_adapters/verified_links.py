"""人工核验资源入口连接器（verified_links）。

数据源核查记录：docs/sources/verified_links.md
用途：为没有公开 API / 不允许程序化抓取的电子书平台（如 Kobo、HyRead）登记**人工核验**的
资源详情页与显式获取条件（读取本地 YAML，不联网，不抓取页面、不猜测链接）。

条目按 ISBN 或书名/作者/别名匹配；只返回配置中明确给出的详情页 URL 与获取方式，
不会把商品页/书目页推断为 `free_download`。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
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
from obs_core.normalize import (
    normalize_isbn,
    normalize_language,
    normalize_text,
    parse_year,
)

from obs_adapters.base import BaseAdapter

DEFAULT_RESOURCES_PATH = "config/verified_resources.yaml"

MANIFEST = AdapterManifest(
    id="verified_links",
    name="人工核验入口",
    kind=SourceKind.METADATA,
    description=(
        "人工核验的电子书资源详情页与获取条件（Kobo、HyRead 等无公开 API 平台；"
        "读取本地 YAML，不抓取页面、不猜测 URL、仅返回显式标注的获取方式）。"
    ),
    homepage="https://github.com/zhuangbiaowei/open-book-search",
    languages=("zh", "en", "ja"),
    book_types=("ebook", "curated_links"),
    search_fields=("keyword", "title", "author", "isbn"),
    supports_bulk_sync=False,
    supports_live_search=True,
    requires_auth=False,
    rate_limit=RateLimit(requests_per_minute=120, burst=10),
    metadata_license="curated_manual_verification",
    access_types=(
        AccessType.FREE_DOWNLOAD,
        AccessType.FREE_ONLINE_READ,
        AccessType.LIBRARY_BORROW,
        AccessType.INSTITUTIONAL_SUBSCRIPTION,
        AccessType.PURCHASE,
        AccessType.METADATA_ONLY,
    ),
    domains=("kobo.com", "ebook.hyread.com.tw"),
)

_SAFE_FORMATS = {fmt.value: fmt for fmt in Format}


def _safe_format(value: Any) -> Format:
    return _SAFE_FORMATS.get(str(value or "unknown").lower(), Format.UNKNOWN)


class VerifiedLinksAdapter(BaseAdapter):
    manifest = MANIFEST

    @property
    def _resources_path(self) -> Path:
        return Path(str(self.config.option("resources_path", DEFAULT_RESOURCES_PATH)))

    def _load_entries(self) -> list[dict[str, Any]]:
        path = self._resources_path
        if not path.is_absolute():
            # 相对路径按仓库根/当前工作目录查找；不存在时返回空（不报错）
            candidates = [Path.cwd() / path, Path(__file__).resolve().parents[3] / path]
            path = next((item for item in candidates if item.exists()), path)
        if not path.exists():
            return []
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError):
            return []
        entries = data.get("resources") if isinstance(data, dict) else None
        return [entry for entry in entries or [] if isinstance(entry, dict) and entry.get("id")]

    async def search(self, query: AdapterQuery) -> AdapterSearchResult:
        entries = self._load_entries()
        if not entries:
            return AdapterSearchResult(source_id=self.source_id, records=[], total=0)
        isbns: set[str] = set()
        for value in (query.isbn13, query.isbn10):
            if value:
                isbn10, isbn13 = normalize_isbn(value)
                isbns.update(v for v in (isbn10, isbn13) if v)
        terms = self._query_terms(query)
        records: list[AdapterRecord] = []
        for entry in entries:
            if not self._matches(entry, isbns, terms):
                continue
            record = self._map(entry)
            if record is not None:
                records.append(record)
        return AdapterSearchResult(
            source_id=self.source_id,
            records=records[: max(1, query.page_size)],
            total=len(records),
        )

    @staticmethod
    def _query_terms(query: AdapterQuery) -> list[str]:
        raw_terms = [
            query.text,
            query.title,
            query.author,
            *query.alternatives,
        ]
        terms: list[str] = []
        for raw in raw_terms:
            if not raw:
                continue
            norm = normalize_text(str(raw))
            if norm and norm not in terms:
                terms.append(norm)
            for token in str(raw).split():
                token_norm = normalize_text(token)
                if token_norm and token_norm not in terms:
                    terms.append(token_norm)
        return [term for term in terms if len(term) >= 2]

    @staticmethod
    def _matches(entry: dict[str, Any], isbns: set[str], terms: list[str]) -> bool:
        if isbns:
            raw_isbns = [entry.get("isbn13"), entry.get("isbn10")]
            entry_isbns: set[str] = set()
            for value in raw_isbns:
                if value:
                    isbn10, isbn13 = normalize_isbn(str(value))
                    entry_isbns.update(v for v in (isbn10, isbn13) if v)
            if isbns & entry_isbns:
                return True
            if entry_isbns:
                return False
        names = [
            entry.get("title"),
            *(entry.get("aliases") or []),
            entry.get("author"),
            *(entry.get("authors") or []),
            *(entry.get("author_aliases") or []),
        ]
        normalized_names = [normalize_text(str(name)) for name in names if name]
        normalized_names = [name for name in normalized_names if name]
        for term in terms:
            for name in normalized_names:
                if term == name or term in name or name in term:
                    return True
        return False

    def _map(self, entry: dict[str, Any]) -> AdapterRecord | None:
        title = str(entry.get("title") or "").strip()
        record_id = str(entry.get("id") or "").strip()
        if not title or not record_id:
            return None
        authors = [str(a).strip() for a in entry.get("authors") or [] if str(a).strip()]
        access_points: list[AdapterAccessPoint] = []
        formats: list[Format] = []
        for point in entry.get("access_points") or []:
            if not isinstance(point, dict):
                continue
            url = str(point.get("url") or "").strip()
            if not url.startswith(("http://", "https://")):
                continue
            try:
                access_type = AccessType(str(point.get("access_type")))
            except ValueError:
                continue
            fmt = _safe_format(point.get("format"))
            if fmt is not Format.UNKNOWN and fmt not in formats:
                formats.append(fmt)
            access_points.append(
                AdapterAccessPoint(
                    access_type=access_type,
                    url=url,
                    format=fmt,
                    price=point.get("price"),
                    currency=point.get("currency"),
                    region=point.get("region"),
                    requires_auth=bool(point.get("requires_auth")),
                    drm_free=point.get("drm_free"),
                )
            )
        if not access_points:
            return None
        isbn13_raw = entry.get("isbn13")
        isbn10_raw = entry.get("isbn10")
        isbn10, isbn13 = normalize_isbn(str(isbn13_raw or isbn10_raw or ""))
        licenses = str(entry.get("metadata_license") or self.manifest.metadata_license)
        return AdapterRecord(
            source_id=self.source_id,
            source_record_id=record_id,
            title=title,
            authors=authors,
            language=normalize_language(entry.get("language")) or "zh",
            publisher=entry.get("publisher"),
            published_year=parse_year(entry.get("published_year")),
            isbn10=isbn10,
            isbn13=isbn13,
            formats=formats,
            access_points=access_points,
            metadata_license=licenses,
            source_url=str(entry.get("source_url") or access_points[0].url),
            extra={
                "curated": True,
                "aliases": list(entry.get("aliases") or []),
                "author_aliases": list(entry.get("author_aliases") or []),
                "note": str(entry.get("extra_note") or ""),
            },
        )


ADAPTER = VerifiedLinksAdapter
