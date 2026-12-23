"""Project Gutenberg 连接器。

数据源核查记录：docs/sources/gutenberg.md
能力：
- 实时搜索（keyword/title/author）：Gutendex JSON API（https://gutendex.com/books/）；
- 批量同步：默认使用 Project Gutenberg 官方目录 CSV（pg_catalog.csv，本地 24h 缓存、按行偏移分页），
  可通过 `sync_backend=gutendex` 切回 Gutendex 分页接口。
访问类型：仅 free_download（Project Gutenberg 全部为公共版权电子书）。
"""

from __future__ import annotations

import asyncio
import csv
import os
import tempfile
import time
from pathlib import Path
from typing import Any

import httpx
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
from obs_core.zh import chinese_variants

from obs_adapters.base import AdapterError, BaseAdapter

API_BASE = "https://gutendex.com"
# Project Gutenberg 官方目录 CSV（批量元数据同步的默认来源，不依赖第三方 Gutendex）
CATALOG_CSV_URL = "https://www.gutenberg.org/cache/epub/feeds/pg_catalog.csv"
DEFAULT_CATALOG_CACHE = os.path.join(tempfile.gettempdir(), "obs_gutenberg_pg_catalog.csv")

MANIFEST = AdapterManifest(
    id="gutenberg",
    name="Project Gutenberg",
    kind=SourceKind.PUBLIC_DOMAIN,
    description="Project Gutenberg 公共版权电子书目录：实时搜索经 Gutendex API，批量同步默认使用官方目录 CSV（pg_catalog.csv）。",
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

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._catalog_lock = asyncio.Lock()
        self._catalog_rows_cache: tuple[float, list[dict[str, Any]]] | None = None

    @property
    def _base(self) -> str:
        return (self.config.base_url or API_BASE).rstrip("/")

    # -- 官方目录 CSV 批量同步（默认） -------------------------------------

    @property
    def _catalog_csv_url(self) -> str:
        return str(self.config.option("catalog_csv_url", CATALOG_CSV_URL))

    @property
    def _catalog_cache_path(self) -> Path:
        return Path(str(self.config.option("catalog_cache_path", DEFAULT_CATALOG_CACHE)))

    @property
    def _catalog_ttl_seconds(self) -> float:
        return float(self.config.option("catalog_cache_ttl_hours", 24)) * 3600.0

    async def _download_catalog(self, url: str, dest: Path) -> None:
        self._guard_url(url)
        await self._check_circuit()
        await self._acquire()
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".tmp")
        try:
            async with self._client.stream(
                "GET", url, timeout=httpx.Timeout(120.0, connect=15.0)
            ) as response:
                if response.status_code >= 400:
                    raise AdapterError(
                        f"catalog download failed: HTTP {response.status_code}",
                        self.source_id,
                        response.status_code,
                    )
                with tmp.open("wb") as handle:
                    async for chunk in response.aiter_bytes(65536):
                        handle.write(chunk)
            tmp.replace(dest)
            await self._report_success()
        except AdapterError:
            raise
        except Exception as exc:  # noqa: BLE001
            await self._report_failure()
            raise AdapterError(
                f"catalog download failed: {type(exc).__name__}", self.source_id
            ) from exc
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)

    async def _ensure_catalog_file(self) -> Path:
        """返回可用的官方目录 CSV 本地缓存路径；过期或缺失时重新下载。"""
        path = self._catalog_cache_path
        async with self._catalog_lock:
            if path.exists():
                age = time.time() - path.stat().st_mtime
                if age <= self._catalog_ttl_seconds:
                    return path
            await self._download_catalog(self._catalog_csv_url, path)
            return path

    def _map_catalog_row(self, row: dict[str, Any]) -> AdapterRecord | None:
        """把官方目录 CSV 的一行映射为 AdapterRecord（仅文本类电子书）。"""
        book_id = str(row.get("Text#") or "").strip()
        title = str(row.get("Title") or "").strip()
        if not book_id or not title:
            return None
        book_type = str(row.get("Type") or "").strip().lower()
        if "text" not in book_type:
            return None
        authors = [a.strip() for a in str(row.get("Authors") or "").split(";") if a.strip()]
        subjects = [
            s.strip()
            for s in str(row.get("Subjects") or "").split(";")
            if s.strip() and s.strip().lower() != "unknown"
        ]
        languages = [
            part.strip().lower()
            for part in str(row.get("Language") or "").split(";")
            if part.strip() and part.strip().lower() != "unknown"
        ]
        language = languages[0] if languages else None

        access_points = [
            AdapterAccessPoint(
                access_type=AccessType.FREE_DOWNLOAD,
                url=f"https://www.gutenberg.org/ebooks/{book_id}.epub3.images",
                format=Format.EPUB,
                requires_auth=False,
                drm_free=True,
            ),
            AdapterAccessPoint(
                access_type=AccessType.FREE_DOWNLOAD,
                url=f"https://www.gutenberg.org/ebooks/{book_id}.html.images",
                format=Format.HTML,
                requires_auth=False,
                drm_free=True,
            ),
            AdapterAccessPoint(
                access_type=AccessType.FREE_DOWNLOAD,
                url=f"https://www.gutenberg.org/ebooks/{book_id}.kf8.images",
                format=Format.MOBI,
                requires_auth=False,
                drm_free=True,
            ),
            AdapterAccessPoint(
                access_type=AccessType.FREE_DOWNLOAD,
                url=f"https://www.gutenberg.org/ebooks/{book_id}.txt.utf-8",
                format=Format.TXT,
                requires_auth=False,
                drm_free=True,
            ),
        ]
        return AdapterRecord(
            source_id=self.source_id,
            source_record_id=book_id,
            title=title,
            authors=authors,
            language=language,
            subjects=subjects[:10],
            cover_url=f"https://www.gutenberg.org/cache/epub/{book_id}/pg{book_id}.cover.medium.jpg",
            formats=[Format.EPUB, Format.HTML, Format.MOBI, Format.TXT],
            access_points=access_points,
            metadata_license="public_domain",
            source_url=f"https://www.gutenberg.org/ebooks/{book_id}",
            extra={
                "catalog": "pg_catalog.csv",
                "type": str(row.get("Type") or "").strip(),
                "issued": str(row.get("Issued") or "").strip(),
                "bookshelves": [b.strip() for b in str(row.get("Bookshelves") or "").split(";") if b.strip()],
                "loc": str(row.get("LoCC") or "").strip(),
            },
        )

    async def _sync_catalog_csv(self, cursor: str | None) -> SyncBatch:
        """按行偏移分页（游标形如 `csv:<offset>`）；一行=一本电子书，幂等 upsert。"""
        offset = 0
        if cursor and cursor.startswith("csv:"):
            try:
                offset = max(0, int(cursor[4:]))
            except ValueError:
                offset = 0
        path = await self._ensure_catalog_file()
        batch_size = max(1, int(self.config.option("catalog_batch_size", 200)))
        records: list[AdapterRecord] = []
        done = True
        next_offset = offset
        with path.open("r", encoding="utf-8", errors="replace", newline="") as handle:
            reader = csv.DictReader(handle)
            for index, row in enumerate(reader):
                if index < offset:
                    continue
                next_offset = index + 1
                record = self._map_catalog_row(row)
                if record is not None:
                    records.append(record)
                    if len(records) >= batch_size:
                        done = False
                        break
        return SyncBatch(
            records=records,
            next_cursor=None if done else f"csv:{next_offset}",
            done=done,
        )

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
        """实时搜索：优先 Gutendex（短超时），失败/超时时回退到本地官方目录 CSV 缓存检索。"""
        if query.isbn13 or query.isbn10 or query.doi:
            return AdapterSearchResult(source_id=self.source_id, records=[])
        params: dict[str, Any] = {"page": query.page}
        keyword = query.keyword()
        if keyword:
            params["search"] = keyword
        live_timeout = max(0.2, float(self.config.option("live_timeout_ms", 800)) / 1000.0)
        try:
            data = await asyncio.wait_for(
                self._get_json(f"{self._base}/books/", params=params), timeout=live_timeout
            )
        except (TimeoutError, AdapterError):
            fallback = self._search_catalog_fallback(query)
            if fallback is not None:
                return fallback
            raise
        records = [self._map(item) for item in data.get("results") or [] if item.get("id") is not None]
        return AdapterSearchResult(
            source_id=self.source_id, records=records, total=data.get("count")
        )

    # -- 实时搜索的本地官方目录 CSV 回退 -----------------------------------

    def _load_catalog_rows(self) -> list[dict[str, Any]] | None:
        """把官方目录 CSV 缓存解析为可检索行（按文件 mtime 缓存于内存；文件不存在返回 None）。"""
        path = self._catalog_cache_path
        if not path.exists():
            return None
        mtime = path.stat().st_mtime
        if self._catalog_rows_cache is not None and self._catalog_rows_cache[0] == mtime:
            return self._catalog_rows_cache[1]
        rows: list[dict[str, Any]] = []
        with path.open("r", encoding="utf-8", errors="replace", newline="") as handle:
            for row in csv.DictReader(handle):
                if "text" not in str(row.get("Type") or "").lower():
                    continue
                title = str(row.get("Title") or "").strip()
                book_id = str(row.get("Text#") or "").strip()
                if not title or not book_id:
                    continue
                rows.append(
                    {
                        "title_l": title.lower(),
                        "authors_l": str(row.get("Authors") or "").lower(),
                        "raw": row,
                    }
                )
        self._catalog_rows_cache = (mtime, rows)
        return rows

    def _search_catalog_fallback(self, query: AdapterQuery) -> AdapterSearchResult | None:
        """在本地官方目录缓存中按标题/作者检索（Gutendex 不可用时的兜底）。

        返回 None 表示没有可用的本地缓存（调用方继续抛出原始错误）。
        """
        rows = self._load_catalog_rows()
        if rows is None:
            return None

        fields: tuple[str, ...]
        if query.title:
            fields = ("title",)
            raw_terms = query.title
        elif query.author:
            fields = ("authors",)
            raw_terms = query.author
        else:
            fields = ("title", "authors")
            raw_terms = query.keyword() or ""
        tokens = [token for token in raw_terms.replace('"', " ").split() if token]
        if not tokens:
            return AdapterSearchResult(source_id=self.source_id, records=[], total=0)

        term_groups: list[list[str]] = []
        for token in tokens:
            variants = [
                variant.strip().lower()
                for variant in chinese_variants(token)
                if variant.strip()
            ]
            if variants:
                term_groups.append(list(dict.fromkeys(variants)))

        phrase_lower = " ".join(raw_terms.lower().split())
        scored: list[tuple[int, int, dict[str, Any]]] = []
        for index, row in enumerate(rows):
            title_l = row["title_l"]
            authors_l = row["authors_l"]
            matched_all = True
            title_hits = 0
            for group in term_groups:
                in_title = "title" in fields and any(v in title_l for v in group)
                in_authors = "authors" in fields and any(v in authors_l for v in group)
                if not (in_title or in_authors):
                    matched_all = False
                    break
                if in_title:
                    title_hits += 1
            if not matched_all:
                continue
            score = title_hits * 2
            if phrase_lower and "title" in fields and phrase_lower in title_l:
                score += 2
            scored.append((score, -index, row))
        if not scored:
            return AdapterSearchResult(source_id=self.source_id, records=[], total=0)

        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        total = len(scored)
        page = max(1, query.page)
        page_size = max(1, query.page_size)
        start = (page - 1) * page_size
        records: list[AdapterRecord] = []
        for _score, _neg_index, row in scored[start : start + page_size]:
            record = self._map_catalog_row(row["raw"])
            if record is not None:
                records.append(record)
        return AdapterSearchResult(source_id=self.source_id, records=records, total=total)

    async def get_book(self, source_record_id: str) -> AdapterBook:
        data = await self._get_json(f"{self._base}/books/{source_record_id}/")
        if not isinstance(data, dict) or data.get("id") is None:
            raise ValueError(f"gutenberg record not found: {source_record_id}")
        return AdapterBook(**self._map(data).__dict__)

    async def _sync_gutendex(self, cursor: str | None) -> SyncBatch:
        """Gutendex 分页同步（`sync_backend=gutendex` 时使用；游标为页码）。"""
        page = int(cursor) if cursor else 1
        data = await self._get_json(f"{self._base}/books/", params={"page": page})
        records = [self._map(item) for item in data.get("results") or [] if item.get("id") is not None]
        has_next = bool(data.get("next"))
        return SyncBatch(
            records=records,
            next_cursor=str(page + 1) if has_next else None,
            done=not has_next,
        )

    async def sync_metadata(self, cursor: str | None = None) -> SyncBatch:
        """批量同步入口。

        - 默认（`sync_backend=catalog_csv`）：Project Gutenberg 官方目录 CSV（pg_catalog.csv），
          本地缓存（默认 24h），按行偏移分页；不依赖 Gutendex，可离线网络下稳定工作；
        - `sync_backend=gutendex`：Gutendex 分页接口（页码游标），保留兼容。
        实时搜索始终使用 Gutendex（`search`）。
        """
        backend = str(self.config.option("sync_backend", "catalog_csv")).lower()
        if backend == "gutendex":
            return await self._sync_gutendex(cursor)
        return await self._sync_catalog_csv(cursor)


ADAPTER = GutenbergAdapter
