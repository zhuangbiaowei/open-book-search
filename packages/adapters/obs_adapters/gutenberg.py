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
