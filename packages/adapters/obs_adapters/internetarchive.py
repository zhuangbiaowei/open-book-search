"""Internet Archive 连接器（advancedsearch.php）。

数据源核查记录：docs/sources/internetarchive.md
能力：实时搜索（keyword/title/author/isbn/year）；按 collection 显式映射访问类型：
- inlibrary / printdisabled / lending → library_borrow
- opensource → free_download
- 其余 → unknown_entitlement（不推断免费）
"""

from __future__ import annotations

import asyncio
import re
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
from obs_core.normalize import normalize_format, normalize_isbn, parse_year
from obs_core.zh import chinese_variants

from obs_adapters.base import BaseAdapter
from obs_adapters.util import as_list, first, strip_html

API_BASE = "https://archive.org"
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]")

MANIFEST = AdapterManifest(
    id="internetarchive",
    name="Internet Archive",
    kind=SourceKind.DIGITAL_LIBRARY,
    description="Internet Archive 数字图书馆馆藏（文本类），含开放下载与受控借阅馆藏。",
    homepage="https://archive.org",
    languages=("en", "zh", "fr", "de", "es", "it", "pt", "ru", "ja", "ar", "hi"),
    book_types=("ebook", "scanned_book", "metadata"),
    search_fields=("keyword", "title", "author", "isbn", "year"),
    supports_bulk_sync=False,
    supports_live_search=True,
    requires_auth=False,
    rate_limit=RateLimit(requests_per_minute=30, burst=3),
    metadata_license="cc0_or_item_license",
    access_types=(
        AccessType.FREE_DOWNLOAD,
        AccessType.LIBRARY_BORROW,
        AccessType.UNKNOWN_ENTITLEMENT,
    ),
    domains=("archive.org",),
)

_LENDING_COLLECTIONS = {"inlibrary", "printdisabled", "lending"}


def _lucene_quote(value: str) -> str:
    safe = value.replace("\\", " ").replace('"', " ").strip()
    # 含空格（短语）或 CJK 字符时加引号：IA 对中文/日文按字符/二元切分，
    # 不加引号的 `title:(鼠疫)` 会匹配到「小鼠免疫」等无关记录，`title:("鼠疫")` 才是短语精确匹配。
    return f'"{safe}"' if (" " in safe or _CJK_RE.search(safe)) else safe


class InternetArchiveAdapter(BaseAdapter):
    manifest = MANIFEST

    @property
    def _base(self) -> str:
        return (self.config.base_url or API_BASE).rstrip("/")

    def _map(self, doc: dict[str, Any], prefer_isbn: str | None = None) -> AdapterRecord:
        identifier = str(first(doc.get("identifier"), ""))
        title = str(first(doc.get("title"), "")).strip()
        collections = {c.lower() for c in as_list(doc.get("collection"))}
        formats_raw = as_list(doc.get("format"))
        formats: list[Format] = []
        for raw in formats_raw:
            fmt = normalize_format(raw)
            if fmt is not Format.UNKNOWN and fmt not in formats:
                formats.append(fmt)

        details_url = f"https://archive.org/details/{identifier}"
        access_points: list[AdapterAccessPoint] = []
        if collections & _LENDING_COLLECTIONS:
            access_points.append(
                AdapterAccessPoint(
                    access_type=AccessType.LIBRARY_BORROW,
                    url=details_url,
                    requires_auth=True,
                )
            )
        elif "opensource" in collections:
            access_points.append(
                AdapterAccessPoint(
                    access_type=AccessType.FREE_DOWNLOAD,
                    url=details_url,
                    format=formats[0] if formats else Format.UNKNOWN,
                    requires_auth=False,
                    drm_free=True,
                )
            )
        else:
            access_points.append(
                AdapterAccessPoint(access_type=AccessType.UNKNOWN_ENTITLEMENT, url=details_url)
            )

        isbn10: str | None = None
        isbn13: str | None = None
        candidates: list[tuple[str | None, str | None]] = []
        for raw in as_list(doc.get("isbn")):
            cand10, cand13 = normalize_isbn(raw)
            if cand13 or cand10:
                candidates.append((cand10, cand13))
        if prefer_isbn:
            for cand10, cand13 in candidates:
                if prefer_isbn in (cand13, cand10):
                    isbn13, isbn10 = cand13, cand10
                    break
        if not isbn13 and not isbn10:
            for cand10, cand13 in candidates:
                if cand13 and not isbn13:
                    isbn13 = cand13
                if cand10 and not isbn10:
                    isbn10 = cand10

        year = parse_year(first(doc.get("year"))) or parse_year(first(doc.get("date")))
        languages = as_list(doc.get("language"))

        return AdapterRecord(
            source_id=self.source_id,
            source_record_id=identifier,
            title=title,
            authors=as_list(doc.get("creator")),
            language=languages[0] if languages else None,
            publisher=str(first(doc.get("publisher"), "")) or None,
            published_year=year,
            isbn10=isbn10,
            isbn13=isbn13,
            subjects=as_list(doc.get("subject"))[:10],
            description=strip_html(doc.get("description")),
            formats=formats,
            access_points=access_points,
            metadata_license="cc0_or_item_license",
            source_url=details_url,
            popularity=first(doc.get("downloads")),
            extra={"collections": sorted(collections)},
        )

    @staticmethod
    def _all_variants(values: tuple[str, ...] | list[str]) -> list[str]:
        """展开简繁变体并去重（保持顺序）。"""
        result: list[str] = []
        for value in values:
            if not value:
                continue
            for variant in chinese_variants(value):
                if variant and variant not in result:
                    result.append(variant)
        return result

    @staticmethod
    def _variant_group(fields: tuple[str, ...], value: str) -> str:
        """同一取值在各字段上的简繁变体 OR 组（用于提升跨简繁召回）。"""
        return InternetArchiveAdapter._variant_group_values(fields, [value])

    @staticmethod
    def _variant_group_values(fields: tuple[str, ...], values: list[str]) -> str:
        """多个取值（原文 + 别名/多语言译名）在各字段上的变体 OR 组。"""
        parts = [
            f"{field}:({_lucene_quote(variant)})"
            for field in fields
            for variant in InternetArchiveAdapter._all_variants(values)
        ]
        if not parts:
            return ""
        if len(parts) == 1:
            return parts[0]
        return "(" + " OR ".join(parts) + ")"

    @staticmethod
    def _build_query(query: AdapterQuery) -> str:
        clauses: list[str] = []
        if query.isbn13:
            clauses.append(f"isbn:({_lucene_quote(query.isbn13)})")
        if query.isbn10:
            clauses.append(f"isbn:({_lucene_quote(query.isbn10)})")
        if query.title:
            clauses.append(
                InternetArchiveAdapter._variant_group_values(("title",), [query.title, *query.alternatives])
            )
        if query.author:
            clauses.append(
                InternetArchiveAdapter._variant_group_values(
                    ("creator",), [query.author, *query.alternatives]
                )
            )
        if query.publisher:
            clauses.append(InternetArchiveAdapter._variant_group(("publisher",), query.publisher))
        if not clauses and query.text:
            # 书目检索只匹配标题/作者字段：Internet Archive 的全字段检索会命中 OCR 全文，
            # 返回大量仅在正文中提及关键词的期刊/论文，与图书检索意图无关。
            if query.alternatives:
                # 多语言/别名扩展：每种写法整体作为「短语」在 title/creator 上匹配并 OR
                # （避免 The/La 等宽泛词按 token 匹配引入大量无关记录），各选项分别加括号。
                text_values = [value for value in (query.text, *query.alternatives) if value]
                option_clauses = [
                    InternetArchiveAdapter._variant_group_values(("title", "creator"), [value])
                    for value in text_values
                ]
                option_clauses = [clause for clause in option_clauses if clause]
                if option_clauses:
                    if len(option_clauses) == 1:
                        clauses.append(option_clauses[0])
                    else:
                        clauses.append(
                            "(" + " OR ".join(f"({clause})" for clause in option_clauses) + ")"
                        )
            else:
                terms = [t for t in query.text.replace('"', " ").split() if t]
                term_clauses = [
                    InternetArchiveAdapter._variant_group(("title", "creator"), term)
                    for term in terms
                ]
                if term_clauses:
                    clauses.append(" AND ".join(term_clauses))
        if not clauses:
            return ""
        clauses.append("mediatype:texts")
        return " AND ".join(clauses)

    @staticmethod
    def _search_params(q: str, query: AdapterQuery) -> list[tuple[str, Any]]:
        params: list[tuple[str, Any]] = [
            ("q", q),
            ("rows", query.page_size),
            ("page", query.page),
            ("output", "json"),
        ]
        for field in (
            "identifier",
            "title",
            "creator",
            "year",
            "date",
            "language",
            "publisher",
            "isbn",
            "subject",
            "description",
            "collection",
            "format",
            "downloads",
        ):
            params.append(("fl[]", field))
        return params

    async def search(self, query: AdapterQuery) -> AdapterSearchResult:
        if query.doi:
            return AdapterSearchResult(source_id=self.source_id, records=[])
        q = self._build_query(query)
        if not q:
            return AdapterSearchResult(source_id=self.source_id, records=[])
        params = self._search_params(q, query)

        # 中日韩标题补充查询：宽泛的多语言 OR 查询中，中文/日文原版条目常被 IA 的
        # 相关性排序挤到后面而被「每源采纳上限」截断；这里并行追加一次
        # title:("原查询") 的短语查询，并把命中的 CJK 条目优先合入结果。
        cjk_value = (query.title or query.text or "").strip()
        use_cjk_supplement = bool(cjk_value and _CJK_RE.search(cjk_value))
        total: int | None = None
        if use_cjk_supplement:
            supplement_q = (
                self._variant_group_values(("title",), [cjk_value]) + " AND mediatype:texts"
            )
            outcomes = await asyncio.gather(
                self._get_json(f"{self._base}/advancedsearch.php", params=params),
                self._get_json(
                    f"{self._base}/advancedsearch.php",
                    params=self._search_params(supplement_q, query),
                ),
                return_exceptions=True,
            )
            main_result, supplement_result = outcomes[0], outcomes[1]
            if isinstance(main_result, BaseException):
                if isinstance(supplement_result, BaseException):
                    raise main_result
                main_result = supplement_result
                supplement_result = None
            main_payload = main_result if isinstance(main_result, dict) else {}
            response = main_payload.get("response") or {}
            docs = list(response.get("docs") or [])
            total = response.get("numFound")
            if isinstance(supplement_result, dict):
                supplement_docs = list(
                    (supplement_result.get("response") or {}).get("docs") or []
                )
                seen_ids = {str(doc.get("identifier")) for doc in docs}
                prefix = [
                    doc for doc in supplement_docs if str(doc.get("identifier")) not in seen_ids
                ][:4]
                docs = prefix + docs
        else:
            data = await self._get_json(f"{self._base}/advancedsearch.php", params=params)
            response = data.get("response") or {}
            docs = list(response.get("docs") or [])
            total = response.get("numFound")

        prefer_isbn = query.isbn13 or query.isbn10
        records: list[AdapterRecord] = []
        seen: set[str] = set()
        for doc in docs:
            identifier = str(doc.get("identifier") or "")
            if not identifier or identifier in seen:
                continue
            seen.add(identifier)
            records.append(self._map(doc, prefer_isbn=prefer_isbn))
        return AdapterSearchResult(source_id=self.source_id, records=records, total=total)


ADAPTER = InternetArchiveAdapter
