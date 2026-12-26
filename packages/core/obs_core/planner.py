"""QueryPlanner：解析查询意图并决定本地索引 / 联邦数据源路由。"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

from obs_core.aliases import EMPTY_ALIASES, AliasTable
from obs_core.langdetect import detect_language
from obs_core.models import (
    AdapterManifest,
    Format,
    ParsedQuery,
    Query,
    SearchPlan,
)
from obs_core.normalize import (
    normalize_doi,
    normalize_isbn,
    normalize_language,
    tokenize,
)

_ISBN_CANDIDATE_RE = re.compile(r"(?:97[89][-\s]?)?(?:\d[-\s]?){9,12}[\dXx]")
_DOI_RE = re.compile(r"(10\.\d{4,9}/[^\s\"'<>]+)", re.IGNORECASE)


def extract_identifiers(text: str) -> tuple[str, str | None, str | None]:
    """从自由文本中抽取 ISBN / DOI，返回 (剩余文本, isbn13|None, doi|None)。"""
    if not text:
        return "", None, None
    remaining = text
    isbn13: str | None = None
    doi: str | None = None

    match = _DOI_RE.search(remaining)
    if match:
        doi = normalize_doi(match.group(1).rstrip(".,;"))
        if doi:
            remaining = (remaining[: match.start()] + " " + remaining[match.end() :]).strip()

    for candidate in _ISBN_CANDIDATE_RE.findall(remaining):
        _, normalized = normalize_isbn(candidate)
        if normalized:
            isbn13 = normalized
            remaining = remaining.replace(candidate, " ", 1).strip()
            break

    remaining = re.sub(r"\s+", " ", remaining).strip()
    return remaining, isbn13, doi


class QueryPlanner:
    def __init__(self, alias_table: AliasTable | None = None) -> None:
        self.aliases = alias_table or EMPTY_ALIASES

    def parse(self, query: Query) -> ParsedQuery:
        parsed = ParsedQuery(
            raw_text=(query.text or "").strip(),
            title=(query.title or "").strip() or None,
            author=(query.author or "").strip() or None,
            publisher=(query.publisher or "").strip() or None,
            year_from=query.year_from,
            year_to=query.year_to,
            lang=normalize_language(query.lang),
            access_type=query.access_type,
            format=query.format,
            sort=query.sort,
            downloadable=bool(query.downloadable),
            page=max(1, query.page or 1),
            page_size=min(50, max(1, query.page_size or 20)),
        )

        if query.isbn:
            _, isbn13 = normalize_isbn(query.isbn)
            parsed.isbn13 = isbn13
            parsed.isbn10 = query.isbn if len(query.isbn) == 10 else None
            if isbn13 and len(isbn13) == 13:
                parsed.isbn10 = None
        if query.doi:
            parsed.doi = normalize_doi(query.doi)

        # 自由文本中的标识符与语言提示
        if parsed.raw_text:
            remaining, isbn13, doi = extract_identifiers(parsed.raw_text)
            if isbn13 and not parsed.isbn13:
                parsed.isbn13 = isbn13
            if doi and not parsed.doi:
                parsed.doi = doi
            parsed.raw_text = remaining if (isbn13 or doi) else parsed.raw_text

        text_for_terms = " ".join(
            p for p in (parsed.raw_text, parsed.title or "", parsed.author or "", parsed.publisher or "") if p
        )
        parsed.terms = tokenize(text_for_terms)
        if not parsed.lang:
            detect_source = " ".join(
                part for part in (parsed.raw_text, parsed.title or "", parsed.author or "") if part
            )
            parsed.lang_hint = detect_language(detect_source)

        # 别名/译名扩展（config/aliases.yaml）：论自由 → [论自由, On Liberty, ...]
        # 多词查询（如「加缪 鼠疫」）还会对每个词单独做书名别名与作者别名扩展，
        # 使中文作者名+中文书名能召回 La Peste / The Plague / Camus 等外文记录。
        base_query = parsed.title or parsed.raw_text
        if base_query:
            variants = list(self.aliases.expand_title(base_query))
            tokens = [token for token in re.split(r"\s+", base_query.strip()) if token]
            if len(tokens) > 1:
                title_extras: list[str] = []
                author_extras: list[str] = []
                for token in tokens:
                    for expander, bucket in (
                        (self.aliases.expand_title, title_extras),
                        (self.aliases.expand_author, author_extras),
                    ):
                        expanded = expander(token)
                        if len(expanded) <= 1 and expanded and expanded[0] == token:
                            continue  # 该词不在任何别名组中，忽略
                        for variant in expanded:
                            if variant and variant not in bucket:
                                bucket.append(variant)
                # 书名别名优先于作者别名（避免大量作者别名挤占连接器查询的 alternatives 名额）
                for variant in [*title_extras, *author_extras]:
                    if variant and variant not in variants:
                        variants.append(variant)
            parsed.title_variants = variants
        if parsed.author:
            parsed.author_variants = self.aliases.expand_author(parsed.author)

        # 排序与分页参数的防御性校验
        if parsed.year_from and parsed.year_to and parsed.year_from > parsed.year_to:
            parsed.year_from, parsed.year_to = parsed.year_to, parsed.year_from
        if parsed.format is not None and not isinstance(parsed.format, Format):
            parsed.format = None

        return parsed

    def plan(self, parsed: ParsedQuery, manifests: Sequence[AdapterManifest]) -> SearchPlan:
        if parsed.isbn13:
            required = {"isbn"}
        elif parsed.doi:
            required = {"doi"}
        elif parsed.title or parsed.author or parsed.publisher or parsed.year_from or parsed.year_to:
            required = set()
            if parsed.title:
                required.add("title")
            if parsed.author:
                required.add("author")
            if parsed.publisher:
                required.add("publisher")
            if parsed.year_from or parsed.year_to:
                required.add("year")
            if parsed.raw_text:
                required.add("keyword")
        elif parsed.raw_text:
            required = {"keyword"}
        else:
            required = set()

        live_sources: list[str] = []
        if required:
            for manifest in manifests:
                if not manifest.supports_live_search:
                    continue
                supported = set(manifest.search_fields)
                if not supported:
                    continue
                # 标识符查询要求源显式声明支持；其余查询允许 keyword 兜底
                if required & {"isbn", "doi"}:
                    if required <= supported:
                        live_sources.append(manifest.id)
                elif parsed.raw_text:
                    # 自由文本查询允许 keyword 能力兜底
                    if required <= supported or "keyword" in supported:
                        live_sources.append(manifest.id)
                else:
                    # 纯结构化字段查询要求源显式声明支持该字段
                    if required <= supported:
                        live_sources.append(manifest.id)

        return SearchPlan(
            use_local_index=True,
            live_sources=live_sources,
            budget_ms=1500,
            fuzzy_fallback=True,
        )


def supported_fields_of(manifests: Iterable[AdapterManifest]) -> dict[str, set[str]]:
    return {m.id: set(m.search_fields) for m in manifests}
