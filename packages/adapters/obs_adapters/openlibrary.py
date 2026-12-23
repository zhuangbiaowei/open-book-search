"""Open Library 连接器（search.json）。

数据源核查记录：docs/sources/openlibrary.md
能力：实时搜索（keyword/title/author/isbn/publisher），提供全语言书目元数据与电子书获取状态。
访问类型：依据 ebook_access 字段显式映射（public → free_online_read；borrowable/printdisabled →
library_borrow；其余 → metadata_only），不推断。
"""

from __future__ import annotations

import asyncio
import re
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
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]")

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

    def _map(
        self,
        doc: dict[str, Any],
        prefer_isbn: str | None = None,
        prefer_lang: str | None = None,
    ) -> AdapterRecord:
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
        if prefer_lang and prefer_lang in languages:
            # Open Library 作品级记录可能包含多语言版本（如 La Peste 含 16 种语言）；
            # 优先采用与查询语言一致的语言，避免只取第一个（可能是不相关语种）。
            language = prefer_lang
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
    def _expand_values(values: list[str]) -> list[str]:
        """展开简繁变体并去重（保持顺序）：[value, *alternatives] → 变体列表。"""
        result: list[str] = []
        for value in values:
            if not value:
                continue
            for variant in chinese_variants(value):
                cleaned = variant.replace(chr(34), " ").strip()
                if cleaned and cleaned not in result:
                    result.append(cleaned)
        return result

    @classmethod
    def _field_variants(cls, field: str, value: str, alternatives: tuple[str, ...] = ()) -> str:
        """字段查询的多语言/简繁变体：`title:("Bible" OR "聖經" OR "Biblia" ...)`。"""
        quoted = [f'"{variant}"' for variant in cls._expand_values([value, *alternatives])]
        return f"{field}:(" + " OR ".join(quoted) + ")"

    @classmethod
    def _text_variants(cls, value: str, alternatives: tuple[str, ...] = ()) -> str:
        """自由文本的多语言/简繁变体。

        - 无别名扩展：保持不加引号（`pride and prejudice` / `jane austen emma`，保留多词 AND 语义）；
        - 有别名扩展（多语言译名，如 鼠疫 → The Plague / La Peste）：全部按短语加引号并 OR，
          避免 `The` / `La` 等宽泛词单独匹配导致大量无关结果；后续由 OBS 相关性门控二次过滤。
        """
        variants = cls._expand_values([value, *alternatives])
        if not alternatives:
            return " OR ".join(variants)
        return " OR ".join(f'"{variant}"' for variant in variants)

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
            params["q"] = self._field_variants("title", query.title, query.alternatives)
        elif query.author:
            params["q"] = self._field_variants("author", query.author, query.alternatives)
        elif query.publisher:
            params["publisher"] = query.publisher
        elif query.keyword():
            q_value = self._text_variants(query.keyword(), query.alternatives)
            if len(q_value.strip('"')) < 3:
                # Open Library 搜索要求 q 至少 3 个字符（短中文词会返回 422），直接返回空
                return AdapterSearchResult(source_id=self.source_id, records=[])
            params["q"] = q_value
        else:
            return AdapterSearchResult(source_id=self.source_id, records=[])

        # 多语言补充查询：当别名扩展包含中日韩译文（如 Bible → 聖經/聖書/バイブル）时，
        # 并行追加一次「标题限定」查询，避免宽泛排序把中日韩译本埋在数百页之后。
        base_value = query.title or query.author or query.keyword()
        cjk_variants = [
            variant
            for variant in self._expand_values([base_value, *query.alternatives])
            if _CJK_RE.search(variant)
        ] if base_value else []
        cjk_variants = cjk_variants[:12]

        main_coro = self._get_json(f"{self._base}/search.json", params=params)
        supplement_docs: list[dict[str, Any]] = []
        if cjk_variants:
            supplement_params: dict[str, Any] = {
                "q": "title:(" + " OR ".join(f'"{variant}"' for variant in cjk_variants) + ")",
                "limit": int(self.config.option("cjk_supplement_limit", 12)),
                "fields": _FIELDS,
            }
            outcomes = await asyncio.gather(
                main_coro,
                self._get_json(f"{self._base}/search.json", params=supplement_params),
                return_exceptions=True,
            )
            main_result, supplement_result = outcomes[0], outcomes[1]
            if isinstance(main_result, BaseException):
                if isinstance(supplement_result, BaseException):
                    raise main_result
                data = supplement_result
            else:
                data = main_result
            if not isinstance(supplement_result, BaseException):
                supplement_docs = list((supplement_result or {}).get("docs") or [])
        else:
            data = await main_coro

        main_docs = list(data.get("docs") or [])
        prefer_isbn = query.isbn13 or query.isbn10
        prefer_lang = query.lang
        main_records = [
            self._map(doc, prefer_isbn=prefer_isbn, prefer_lang=prefer_lang)
            for doc in main_docs
            if doc.get("key") and doc.get("title")
        ]
        main_keys = {str(doc.get("key")) for doc in main_docs}
        supplement_records = [
            self._map(doc, prefer_isbn=prefer_isbn, prefer_lang=prefer_lang)
            for doc in supplement_docs
            if doc.get("key") and doc.get("title") and str(doc.get("key")) not in main_keys
        ]
        # 语言多样性：把补充查询（中日韩译文）按「每个语言取第一条」插入前部，
        # 避免被网关的「每源采纳上限」截断；最终顺序由 Ranker 的输入语言/获取方式优先级重排。
        picked_supplement: list[AdapterRecord] = []
        seen_supplement_langs: set[str] = set()
        for record in supplement_records:
            language = record.language or ""
            if language in seen_supplement_langs:
                continue
            seen_supplement_langs.add(language)
            picked_supplement.append(record)
            if len(picked_supplement) >= 4:
                break
        records = main_records[:3] + picked_supplement + [record for record in main_records[3:]]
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
