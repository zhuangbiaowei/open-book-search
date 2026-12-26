"""Swarmholler 本地目录连接器（个人书库 / 本地索引）。

数据来源：Swarmholler（https://github.com/emberian/swarmholler）在本机目录中构建的 SQLite 索引：

| 文件 | 表 / FTS | 说明 |
| --- | --- | --- |
| `swarmholler.db` | `books` + FTS `words` | Gutenberg（`source_id<0`，已由 gutenberg 连接器覆盖，这里跳过）+ Z-Library 快照 |
| `libgen.db` | `books` + FTS `terms` | LibGen fiction / nonfiction |
| `zlib3.db` | `books` + FTS `terms` | Z-Library 2022—2023 快照（含 `isbns`） |
| `arxiv.db` | `papers` + FTS `terms` | arXiv 元数据（开放获取） |
| `papers.db` | `papers` + FTS `words` | IACR ePrint（开放获取） |
| `native_aa.db` / `native_aa.db.*.db` | `items` + `dois` + FTS `terms` | Anna's Archive 原生元数据分片（仅元数据） |
| `scimag.db` / `scihub-dois.db` | `scimag` / DOI 集合 | 仅用于 DOI 存在性查询 |

访问类型策略（与产品规划“尊重知识产权”一致）：
- 开放获取子集：arXiv → `free_online_read`（https://arxiv.org/abs/<id>）；IACR ePrint → `free_online_read`（https://eprint.iacr.org/<key>）；
- 其余目录条目（Z-Library / LibGen / Anna's Archive 等）仅作为**书目信息**（不生成下载链接、不暴露文件哈希入口）；
- 目录中没有可用索引文件时返回空结果（不报错、不影响其它数据源）。

配置（`config/sources.yaml`）：`options.catalog_dir`（默认本机 Swarmholler 目录），
可用 `options.catalog_dir_env` 指定的环境变量覆盖。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import quote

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
    normalize_format,
    normalize_isbn,
    normalize_language,
    parse_year,
)

from obs_adapters.base import BaseAdapter

logger = logging.getLogger(__name__)

DEFAULT_CATALOG_DIR = "/home/zhuangbiaowei/Projects/swarmholler"

MANIFEST = AdapterManifest(
    id="swarmholler",
    name="Swarmholler 本地目录",
    kind=SourceKind.PERSONAL_LIBRARY,
    description=(
        "Swarmholler 本地 SQLite 索引（arXiv/IACR 开放获取条目提供在线阅读入口；"
        "其余本地目录条目仅作为书目信息，不生成下载链接）。"
    ),
    homepage="https://github.com/emberian/swarmholler",
    languages=("en", "zh", "fr", "de", "es", "it", "pt", "nl", "ru", "ja"),
    book_types=("ebook", "paper", "local_catalog"),
    search_fields=("keyword", "title", "author", "doi"),
    supports_bulk_sync=False,
    supports_live_search=True,
    requires_auth=False,
    rate_limit=RateLimit(requests_per_minute=120, burst=10),
    metadata_license="mixed_item_licenses",
    access_types=(AccessType.METADATA_ONLY, AccessType.FREE_ONLINE_READ),
    domains=("arxiv.org", "eprint.iacr.org", "doi.org"),
)

_OPEN_ACCESS_CATALOGS = {"arxiv", "papers"}
_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
_MD5_RE = re.compile(r"^[0-9a-f]{32}$")


def _download_meta(catalog: str, md5: Any, source_id: Any) -> dict[str, str] | None:
    """把可映射到 Swarmholler CLI 下载的元数据写入 extra（仅内部使用，不直接暴露给客户端）。"""
    digest = str(md5 or "").strip().lower()
    sid = str(source_id if source_id is not None else "").strip()
    if not _MD5_RE.fullmatch(digest) or not sid:
        return None
    return {"catalog": catalog, "md5": digest, "source_id": sid}


def _split_authors(value: Any) -> list[str]:
    text = str(value or "").strip()
    if not text:
        return []
    parts = re.split(r"\s*;\s*|\s+&\s+|\s+and\s+", text)
    return [part.strip() for part in parts if part and part.strip()]


class SwarmhollerAdapter(BaseAdapter):
    manifest = MANIFEST

    # -- 目录发现 ----------------------------------------------------------

    @property
    def _catalog_dir(self) -> Path:
        env_name = self.config.option("catalog_dir_env")
        if env_name and os.environ.get(str(env_name)):
            return Path(str(os.environ[str(env_name)]))
        return Path(str(self.config.option("catalog_dir", DEFAULT_CATALOG_DIR)))

    def _db_paths(self) -> dict[str, list[Path]]:
        base = self._catalog_dir
        catalogs: dict[str, list[Path]] = {}
        for name in ("swarmholler", "libgen", "zlib3", "arxiv", "papers"):
            path = base / f"{name}.db"
            if path.is_file():
                catalogs[name] = [path]
        native = sorted(base.glob("native_aa.db*"))
        native_files = [path for path in native if path.is_file() and path.suffix == ".db"]
        if native_files:
            catalogs["native_aa"] = native_files
        return catalogs

    def available_catalogs(self) -> list[str]:
        return sorted(self._db_paths().keys())

    @staticmethod
    @contextlib.contextmanager
    def _connect(path: Path) -> Iterator[sqlite3.Connection]:
        uri = f"{path.resolve().as_uri()}?mode=ro"
        connection = sqlite3.connect(uri, uri=True, timeout=2.0)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
        finally:
            connection.close()

    # -- 对外入口 ----------------------------------------------------------

    async def search(self, query: AdapterQuery) -> AdapterSearchResult:
        if query.isbn13 or query.isbn10:
            return AdapterSearchResult(source_id=self.source_id, records=[], total=0)
        try:
            records = await asyncio.to_thread(self._search_sync, query)
        except Exception:  # noqa: BLE001 - 本地目录异常不影响在线搜索
            logger.exception("swarmholler local catalog search failed")
            records = []
        return AdapterSearchResult(source_id=self.source_id, records=records, total=None)

    # -- 检索实现（同步 SQLite，在线程池中执行） ----------------------------

    def _search_sync(self, query: AdapterQuery) -> list[AdapterRecord]:
        catalogs = self._db_paths()
        if not catalogs:
            return []
        if query.doi:
            return self._search_doi(query.doi, catalogs, query.page_size)
        if query.title:
            value, field = query.title, "title"
        elif query.author:
            value, field = query.author, "author"
        elif query.text:
            value, field = query.text, "all"
        else:
            value, field = query.keyword(), "all"
        value = (value or "").strip()
        if not value:
            return []
        expression = self._match_expression(value)
        if not expression:
            return []
        return self._search_books(catalogs, expression, value, field, query.page, query.page_size)

    @staticmethod
    def _match_expression(value: str) -> str | None:
        """FTS5 查询：各 token 加引号并做前缀匹配，AND 连接（最多取 8 个 token）。"""
        tokens = _TOKEN_RE.findall(value)[:8]
        if not tokens:
            return None
        clauses = []
        for token in tokens:
            escaped = token.replace('"', " ")
            clauses.append(f'"{escaped}"*')
        return " AND ".join(clauses)

    def _search_books(
        self,
        catalogs: dict[str, list[Path]],
        expression: str,
        value: str,
        field: str,
        page: int,
        page_size: int,
    ) -> list[AdapterRecord]:
        page = max(1, page)
        page_size = max(1, page_size)
        fetch = page * page_size
        per_catalog: list[list[AdapterRecord]] = []
        for name, paths in catalogs.items():
            try:
                if name == "swarmholler":
                    rows = self._query_swarmholler(paths[0], expression, fetch)
                elif name == "libgen":
                    rows = self._query_libgen(paths[0], expression, fetch)
                elif name == "zlib3":
                    rows = self._query_zlib3(paths[0], expression, fetch)
                elif name == "arxiv":
                    rows = self._query_arxiv(paths[0], expression, fetch)
                elif name == "papers":
                    rows = self._query_papers(paths[0], expression, fetch)
                elif name == "native_aa":
                    rows = self._query_native(paths, expression, fetch)
                else:  # pragma: no cover - 名称来自固定映射
                    rows = []
            except sqlite3.Error as exc:
                logger.warning("swarmholler catalog %s query failed: %s", name, exc)
                rows = []
            if field == "title":
                needle = value.lower()
                rows = [r for r in rows if needle[:1] and needle in r.title.lower()] or rows
            elif field == "author":
                needle = value.lower()
                rows = [
                    r
                    for r in rows
                    if any(needle in author.lower() for author in r.authors)
                ] or rows
            per_catalog.append(rows)

        # 各目录轮询合并（保证多目录都有机会进入第一页）。
        # 去重键必须包含格式：同书名、同作者的不同格式（如 epub / pdf）是不同资源，不能合并掉；
        # 否则一种格式的下载映射会随返回顺序被丢弃，导致下载按钮关联错资源或消失。
        merged: list[AdapterRecord] = []
        seen: set[tuple[str, str, tuple[str, ...]]] = set()
        index = 0
        while True:
            progressed = False
            for rows in per_catalog:
                if index < len(rows):
                    progressed = True
                    record = rows[index]
                    formats = tuple(sorted({fmt.value for fmt in record.formats})) or ("unknown",)
                    key = (
                        record.title.strip().lower(),
                        "|".join(record.authors).lower(),
                        formats,
                    )
                    if key not in seen:
                        seen.add(key)
                        merged.append(record)
            if not progressed:
                break
            index += 1
        start = (page - 1) * page_size
        return merged[start : start + page_size]

    # -- 各目录查询与字段映射 ------------------------------------------------

    def _query_swarmholler(self, path: Path, expression: str, limit: int) -> list[AdapterRecord]:
        records: list[AdapterRecord] = []
        with self._connect(path) as db:
            rows = db.execute(
                "select id, title, author, year, lang, format, source_id, "
                "lower(hex(md5)) as md5 from books "
                "where id in (select rowid from words where words match ? limit ?)",
                (expression, limit),
            ).fetchall()
        for row in rows:
            # source_id < 0 为 Project Gutenberg 条目（由 gutenberg 连接器通过官方目录覆盖，避免重复）
            if int(row["source_id"] or 0) < 0:
                continue
            title = str(row["title"] or "").strip()
            if not title:
                continue
            extra: dict[str, Any] = {"catalog": "swarmholler", "local_catalog": "swarmholler.db"}
            download = _download_meta("books", row["md5"], row["source_id"])
            if download:
                extra["swarmholler_download"] = download
            records.append(
                AdapterRecord(
                    source_id=self.source_id,
                    source_record_id=f"swarmholler:{row['id']}",
                    title=title,
                    authors=_split_authors(row["author"]),
                    language=normalize_language(row["lang"]),
                    published_year=parse_year(row["year"]),
                    formats=[normalize_format(row["format"])] if row["format"] else [],
                    access_points=[],
                    metadata_license="mixed_local_catalog",
                    extra=extra,
                )
            )
        return records

    def _query_libgen(self, path: Path, expression: str, limit: int) -> list[AdapterRecord]:
        records: list[AdapterRecord] = []
        with self._connect(path) as db:
            rows = db.execute(
                "select family, id, title, author, year, lang, extension, "
                "lower(hex(md5)) as md5 from books "
                "where rowid in (select rowid from terms where terms match ? limit ?)",
                (expression, limit),
            ).fetchall()
        for row in rows:
            title = str(row["title"] or "").strip()
            if not title:
                continue
            extra = {"catalog": "libgen", "local_catalog": "libgen.db"}
            download = _download_meta(
                "libgen", row["md5"], f"libgenrs:{row['family']}:{row['id']}"
            )
            if download:
                extra["swarmholler_download"] = download
            records.append(
                AdapterRecord(
                    source_id=self.source_id,
                    source_record_id=f"libgen:{row['family']}:{row['id']}",
                    title=title,
                    authors=_split_authors(row["author"]),
                    language=normalize_language(row["lang"]),
                    published_year=parse_year(row["year"]),
                    formats=[normalize_format(row["extension"])] if row["extension"] else [],
                    access_points=[],
                    metadata_license="mixed_local_catalog",
                    extra=extra,
                )
            )
        return records

    def _query_zlib3(self, path: Path, expression: str, limit: int) -> list[AdapterRecord]:
        records: list[AdapterRecord] = []
        with self._connect(path) as db:
            rows = db.execute(
                "select zlibrary_id, title, author, year, lang, format, isbns from books "
                "where rowid in (select rowid from terms where terms match ? limit ?)",
                (expression, limit),
            ).fetchall()
        for row in rows:
            title = str(row["title"] or "").strip()
            if not title:
                continue
            isbn10, isbn13 = self._pick_isbn(row["isbns"])
            records.append(
                AdapterRecord(
                    source_id=self.source_id,
                    source_record_id=f"zlib3:{row['zlibrary_id']}",
                    title=title,
                    authors=_split_authors(row["author"]),
                    language=normalize_language(row["lang"]),
                    published_year=parse_year(row["year"]),
                    isbn10=isbn10,
                    isbn13=isbn13,
                    formats=[normalize_format(row["format"])] if row["format"] else [],
                    access_points=[],
                    metadata_license="mixed_local_catalog",
                    extra={"catalog": "zlib3", "local_catalog": "zlib3.db"},
                )
            )
        return records

    @staticmethod
    def _pick_isbn(raw: Any) -> tuple[str | None, str | None]:
        """zlib3 的 isbns 字段是 JSON（可能是列表、映射或字符串）；取第一个有效 ISBN。"""
        if not raw:
            return None, None
        values: list[Any]
        text = str(raw).strip()
        try:
            parsed = json.loads(text)
        except ValueError:
            parsed = None
        if isinstance(parsed, list):
            values = parsed
        elif isinstance(parsed, dict):
            values = list(parsed.values())
        else:
            values = [text]
        for value in values:
            cand10, cand13 = normalize_isbn(str(value))
            if cand13 or cand10:
                return cand10, cand13
        return None, None

    def _query_arxiv(self, path: Path, expression: str, limit: int) -> list[AdapterRecord]:
        records: list[AdapterRecord] = []
        with self._connect(path) as db:
            rows = db.execute(
                "select id, title, author, year from papers "
                "where rowid in (select rowid from terms where terms match ? limit ?)",
                (expression, limit),
            ).fetchall()
        for row in rows:
            title = str(row["title"] or "").strip()
            arxiv_id = str(row["id"] or "").strip()
            if not title or not arxiv_id:
                continue
            url = f"https://arxiv.org/abs/{quote(arxiv_id, safe='/')}"
            records.append(
                AdapterRecord(
                    source_id=self.source_id,
                    source_record_id=f"arxiv:{arxiv_id}",
                    title=title,
                    authors=_split_authors(row["author"]),
                    published_year=parse_year(row["year"]),
                    formats=[Format.PDF],
                    access_points=[
                        AdapterAccessPoint(
                            access_type=AccessType.FREE_ONLINE_READ,
                            url=url,
                            format=Format.HTML,
                            requires_auth=False,
                        )
                    ],
                    metadata_license="arxiv_open_access",
                    source_url=url,
                    extra={"catalog": "arxiv", "local_catalog": "arxiv.db"},
                )
            )
        return records

    def _query_papers(self, path: Path, expression: str, limit: int) -> list[AdapterRecord]:
        records: list[AdapterRecord] = []
        with self._connect(path) as db:
            rows = db.execute(
                "select key, title, author, rights, relative from papers "
                "where rowid in (select rowid from words where words match ? limit ?)",
                (expression, limit),
            ).fetchall()
        for row in rows:
            title = str(row["title"] or "").strip()
            key = str(row["key"] or "").strip()
            if not title or not key:
                continue
            url = f"https://eprint.iacr.org/{quote(key, safe='/')}"
            records.append(
                AdapterRecord(
                    source_id=self.source_id,
                    source_record_id=f"papers:{key}",
                    title=title,
                    authors=_split_authors(row["author"]),
                    formats=[Format.PDF],
                    access_points=[
                        AdapterAccessPoint(
                            access_type=AccessType.FREE_ONLINE_READ,
                            url=url,
                            format=Format.HTML,
                            requires_auth=False,
                        )
                    ],
                    metadata_license=str(row["rights"] or "iacr_eprint").strip() or "iacr_eprint",
                    source_url=url,
                    extra={"catalog": "iacr_eprint", "local_catalog": "papers.db"},
                )
            )
        return records

    def _query_native(
        self, paths: list[Path], expression: str, limit: int
    ) -> list[AdapterRecord]:
        records: list[AdapterRecord] = []
        remaining = limit
        for path in paths:
            if remaining <= 0:
                break
            try:
                with self._connect(path) as db:
                    rows = db.execute(
                        "select rid, title, author, year, lang, format, doi, scimag_id from items "
                        "where rowid in (select rowid from terms where terms match ? limit ?)",
                        (expression, remaining),
                    ).fetchall()
            except sqlite3.Error:
                continue
            for row in rows:
                title = str(row["title"] or "").strip()
                if not title:
                    continue
                rid = row["rid"]
                rid_hex = bytes(rid).hex() if isinstance(rid, (bytes, bytearray)) else str(rid or "")
                doi = str(row["doi"] or "").strip() or None
                access_points: list[AdapterAccessPoint] = []
                source_url: str | None = None
                if doi:
                    source_url = f"https://doi.org/{quote(doi, safe='/')}"
                    access_points.append(
                        AdapterAccessPoint(
                            access_type=AccessType.METADATA_ONLY,
                            url=source_url,
                            requires_auth=False,
                        )
                    )
                records.append(
                    AdapterRecord(
                        source_id=self.source_id,
                        source_record_id=f"nativeaa:{rid_hex}",
                        title=title,
                        authors=_split_authors(row["author"]),
                        language=normalize_language(row["lang"]),
                        published_year=parse_year(row["year"]),
                        doi=doi,
                        formats=[normalize_format(row["format"])] if row["format"] else [],
                        access_points=access_points,
                        metadata_license="mixed_local_catalog",
                        source_url=source_url,
                        extra={"catalog": "native_aa", "local_catalog": path.name},
                    )
                )
                remaining -= 1
                if remaining <= 0:
                    break
        return records

    def _search_doi(
        self, doi: str, catalogs: dict[str, list[Path]], page_size: int
    ) -> list[AdapterRecord]:
        """DOI 查询：在 native_aa 分片的 dois 表中按 DOI 精确查找（仅用于定位本地书目记录）。"""
        normalized = doi.strip().lower()
        records: list[AdapterRecord] = []
        for path in catalogs.get("native_aa", []):
            try:
                with self._connect(path) as db:
                    rows = db.execute(
                        "select rid, title, author, year, lang, format, doi, scimag_id from items "
                        "where rowid in (select item from dois where doi = ?) limit ?",
                        (normalized, max(1, page_size)),
                    ).fetchall()
            except sqlite3.Error:
                continue
            for row in rows:
                title = str(row["title"] or "").strip()
                if not title:
                    continue
                rid = row["rid"]
                rid_hex = bytes(rid).hex() if isinstance(rid, (bytes, bytearray)) else str(rid or "")
                source_url = f"https://doi.org/{quote(doi, safe='/')}"
                records.append(
                    AdapterRecord(
                        source_id=self.source_id,
                        source_record_id=f"nativeaa:{rid_hex}",
                        title=title,
                        authors=_split_authors(row["author"]),
                        language=normalize_language(row["lang"]),
                        published_year=parse_year(row["year"]),
                        doi=normalized,
                        formats=[normalize_format(row["format"])] if row["format"] else [],
                        access_points=[
                            AdapterAccessPoint(
                                access_type=AccessType.METADATA_ONLY,
                                url=source_url,
                                requires_auth=False,
                            )
                        ],
                        metadata_license="mixed_local_catalog",
                        source_url=source_url,
                        extra={"catalog": "native_aa", "local_catalog": path.name},
                    )
                )
        return records[: max(1, page_size)]


ADAPTER = SwarmhollerAdapter
