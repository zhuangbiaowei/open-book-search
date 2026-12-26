"""OBS 领域模型与 DTO。

四层模型：Work → Edition → Resource → AccessPoint（对应产品规划 4.3）。
连接器与核心之间只通过 Adapter* DTO 交换数据，连接器不接触领域实体与数据库。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal

# ---------------------------------------------------------------------------
# 枚举（access_type 与产品规划 4.4 严格一一对应，禁止扩展或推断）
# ---------------------------------------------------------------------------


class AccessType(StrEnum):
    FREE_DOWNLOAD = "free_download"
    FREE_ONLINE_READ = "free_online_read"
    LIBRARY_BORROW = "library_borrow"
    INSTITUTIONAL_SUBSCRIPTION = "institutional_subscription"
    PURCHASE = "purchase"
    METADATA_ONLY = "metadata_only"
    UNKNOWN_ENTITLEMENT = "unknown_entitlement"


ACCESS_TYPE_LABELS: dict[AccessType, str] = {
    AccessType.FREE_DOWNLOAD: "免费下载",
    AccessType.FREE_ONLINE_READ: "免费在线阅读",
    AccessType.LIBRARY_BORROW: "图书馆借阅",
    AccessType.INSTITUTIONAL_SUBSCRIPTION: "机构订阅",
    AccessType.PURCHASE: "商业购买",
    AccessType.METADATA_ONLY: "仅提供书目信息",
    AccessType.UNKNOWN_ENTITLEMENT: "权利状态尚未确认",
}


class SourceKind(StrEnum):
    PUBLIC_DOMAIN = "public_domain"
    DIGITAL_LIBRARY = "digital_library"
    OPEN_ACCESS = "open_access"
    CHINESE_CLASSICS = "chinese_classics"
    METADATA = "metadata"
    OPEN_TEXTBOOK = "open_textbook"
    TECH_BOOKS = "tech_books"
    COMMERCIAL = "commercial"
    PERSONAL_LIBRARY = "personal_library"
    INSTITUTIONAL = "institutional"


class Format(StrEnum):
    EPUB = "epub"
    PDF = "pdf"
    MOBI = "mobi"
    TXT = "txt"
    HTML = "html"
    AUDIO = "audio"
    UNKNOWN = "unknown"


class AccessStatus(StrEnum):
    PENDING = "pending"
    VALID = "valid"
    BROKEN = "broken"
    UNVERIFIED = "unverified"


# ---------------------------------------------------------------------------
# 领域实体（数据库行 → 领域对象的轻量载体）
# ---------------------------------------------------------------------------


@dataclass
class AccessPoint:
    id: str
    resource_id: str
    access_type: AccessType
    url: str
    format: Format = Format.UNKNOWN
    price: float | None = None
    currency: str | None = None
    region: str | None = None
    requires_auth: bool = False
    drm_free: bool | None = None
    status: AccessStatus = AccessStatus.PENDING
    last_checked_at: str | None = None
    http_status: int | None = None
    latency_ms: int | None = None


@dataclass
class Resource:
    id: str
    edition_id: str
    source_id: str
    source_record_id: str
    format: Format = Format.UNKNOWN
    file_size: int | None = None
    language: str | None = None
    metadata_license: str | None = None
    source_url: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)
    access_points: list[AccessPoint] = field(default_factory=list)


@dataclass
class Edition:
    id: str
    work_id: str | None
    title: str
    subtitle: str | None = None
    language: str | None = None
    publisher: str | None = None
    published_year: int | None = None
    isbn10: str | None = None
    isbn13: str | None = None
    translators: list[str] = field(default_factory=list)
    pages: int | None = None
    edition_statement: str | None = None
    cover_url: str | None = None
    toc: list[str] = field(default_factory=list)
    subjects: list[str] = field(default_factory=list)
    resources: list[Resource] = field(default_factory=list)


@dataclass
class Work:
    id: str
    title: str
    original_title: str | None = None
    authors: list[str] = field(default_factory=list)
    languages: list[str] = field(default_factory=list)
    subjects: list[str] = field(default_factory=list)
    description: str | None = None
    first_published_year: int | None = None
    identifiers: list[str] = field(default_factory=list)
    provisional: bool = False
    editions: list[Edition] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 连接器 DTO（SourceAdapter 的唯一输入/输出类型）
# ---------------------------------------------------------------------------


@dataclass
class AdapterAccessPoint:
    access_type: AccessType
    url: str
    format: Format = Format.UNKNOWN
    price: float | None = None
    currency: str | None = None
    region: str | None = None
    requires_auth: bool = False
    drm_free: bool | None = None


@dataclass
class AdapterRecord:
    """单个数据源返回的一条书目/版本记录。"""

    source_id: str
    source_record_id: str
    title: str
    authors: list[str] = field(default_factory=list)
    original_title: str | None = None
    translators: list[str] = field(default_factory=list)
    language: str | None = None
    publisher: str | None = None
    published_year: int | None = None
    isbn10: str | None = None
    isbn13: str | None = None
    doi: str | None = None
    oclc: str | None = None
    subjects: list[str] = field(default_factory=list)
    description: str | None = None
    cover_url: str | None = None
    toc: list[str] = field(default_factory=list)
    formats: list[Format] = field(default_factory=list)
    access_points: list[AdapterAccessPoint] = field(default_factory=list)
    metadata_license: str | None = None
    source_url: str | None = None
    popularity: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def identifiers(self) -> set[str]:
        """归一化后的强标识符集合（ISBN-13 / DOI / OCLC）。"""
        from obs_core.normalize import normalize_doi, normalize_isbn

        ids: set[str] = set()
        _, isbn13 = normalize_isbn(self.isbn13 or "")
        if isbn13:
            ids.add(f"isbn13:{isbn13}")
        _, isbn13_from_10 = normalize_isbn(self.isbn10 or "")
        if isbn13_from_10:
            ids.add(f"isbn13:{isbn13_from_10}")
        doi = normalize_doi(self.doi)
        if doi:
            ids.add(f"doi:{doi}")
        if self.oclc:
            ids.add(f"oclc:{self.oclc.strip().lower()}")
        qid = (self.extra or {}).get("wikidata_qid") if isinstance(self.extra, dict) else None
        if qid:
            ids.add(f"wikidata:{str(qid).strip().lower()}")
        return ids


@dataclass
class AdapterQuery:
    """连接器 search 的入参（不暴露 ParsedQuery 的内部字段）。"""

    text: str | None = None
    title: str | None = None
    author: str | None = None
    isbn13: str | None = None
    isbn10: str | None = None
    doi: str | None = None
    publisher: str | None = None
    year_from: int | None = None
    year_to: int | None = None
    lang: str | None = None
    page: int = 1
    page_size: int = 20
    # 标题/关键词的别名与多语言译名（来自 config/aliases.yaml 的查询扩展；连接器可按能力使用）
    alternatives: tuple[str, ...] = ()

    def keyword(self) -> str:
        if self.text:
            return self.text
        parts = [self.title, self.author, self.publisher]
        return " ".join(p for p in parts if p)

    def is_empty(self) -> bool:
        return not any(
            [
                self.text,
                self.title,
                self.author,
                self.isbn13,
                self.isbn10,
                self.doi,
                self.publisher,
            ]
        )


@dataclass
class AdapterSearchResult:
    source_id: str
    records: list[AdapterRecord] = field(default_factory=list)
    total: int | None = None
    elapsed_ms: int | None = None


@dataclass
class AdapterBook(AdapterRecord):
    pass


@dataclass
class AdapterEdition(AdapterRecord):
    pass


@dataclass
class SyncBatch:
    records: list[AdapterRecord] = field(default_factory=list)
    next_cursor: str | None = None
    done: bool = False


@dataclass
class AvailabilityResult:
    status: AccessStatus
    http_status: int | None = None
    latency_ms: int | None = None
    checked_at: str | None = None
    detail: str | None = None


@dataclass(frozen=True)
class RateLimit:
    requests_per_minute: int
    burst: int = 5


@dataclass(frozen=True)
class AdapterManifest:
    """连接器能力声明（产品规划第六章），随 /api/v1/sources 对外暴露。"""

    id: str
    name: str
    kind: SourceKind
    description: str
    homepage: str
    languages: tuple[str, ...]
    book_types: tuple[str, ...]
    search_fields: tuple[str, ...]
    supports_bulk_sync: bool
    supports_live_search: bool
    requires_auth: bool
    rate_limit: RateLimit
    metadata_license: str
    access_types: tuple[AccessType, ...]
    domains: tuple[str, ...]
    version: str = "0.1.0"


# ---------------------------------------------------------------------------
# 查询与检索 DTO
# ---------------------------------------------------------------------------


@dataclass
class Query:
    text: str | None = None
    title: str | None = None
    author: str | None = None
    isbn: str | None = None
    doi: str | None = None
    publisher: str | None = None
    year_from: int | None = None
    year_to: int | None = None
    lang: str | None = None
    access_type: AccessType | None = None
    format: Format | None = None
    sort: Literal["relevance", "availability", "year"] = "relevance"
    downloadable: bool = False
    page: int = 1
    page_size: int = 20


@dataclass
class ParsedQuery:
    raw_text: str = ""
    terms: list[str] = field(default_factory=list)
    # 标题查询的别名/译名变体（含原文，由 QueryPlanner 依据 config/aliases.yaml 展开）
    title_variants: list[str] = field(default_factory=list)
    # 作者查询的别名变体（如 加缪 → Camus / Albert Camus）
    author_variants: list[str] = field(default_factory=list)
    title: str | None = None
    author: str | None = None
    isbn13: str | None = None
    isbn10: str | None = None
    doi: str | None = None
    publisher: str | None = None
    year_from: int | None = None
    year_to: int | None = None
    lang: str | None = None
    lang_hint: str | None = None
    access_type: AccessType | None = None
    format: Format | None = None
    sort: Literal["relevance", "availability", "year"] = "relevance"
    downloadable: bool = False
    page: int = 1
    page_size: int = 20

    def all_text(self) -> str:
        parts = [self.raw_text, self.title or "", self.author or "", self.publisher or ""]
        return " ".join(p for p in parts if p).strip()

    def has_identifier(self) -> bool:
        return bool(self.isbn13 or self.isbn10 or self.doi)

    def to_adapter_query(self, *, page_size: int | None = None) -> AdapterQuery:
        if self.title or self.raw_text:
            base = self.title or self.raw_text or ""
            source_variants = self.title_variants
        else:
            base = self.author or ""
            source_variants = self.author_variants
        alternatives = tuple(
            variant for variant in source_variants if variant and variant != base
        )[:8]
        return AdapterQuery(
            text=self.raw_text or None,
            title=self.title,
            author=self.author,
            isbn13=self.isbn13,
            isbn10=self.isbn10,
            doi=self.doi,
            publisher=self.publisher,
            year_from=self.year_from,
            year_to=self.year_to,
            # 显式 lang 优先；否则传自动检测的查询语言（连接器可在多语言记录中选择匹配语言）
            lang=self.lang or self.lang_hint,
            page=self.page,
            page_size=page_size or self.page_size,
            alternatives=alternatives,
        )


@dataclass
class SearchPlan:
    use_local_index: bool = True
    live_sources: list[str] = field(default_factory=list)
    budget_ms: int = 1500
    fuzzy_fallback: bool = True
    include_vectors: bool = False


@dataclass
class IndexHit:
    work_id: str
    score: float
    matched_edition_id: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class CandidateAccess:
    access_type: AccessType
    source_id: str
    status: AccessStatus = AccessStatus.UNVERIFIED
    format: Format = Format.UNKNOWN
    price: float | None = None
    currency: str | None = None
    url: str = ""
    id: str | None = None
    requires_auth: bool = False
    last_checked_at: str | None = None
    http_status: int | None = None
    # 所属版本（用于前端区分同一 Work 下的不同语言/译本入口）
    edition_id: str | None = None
    edition_title: str | None = None
    edition_language: str | None = None


@dataclass
class CandidateDownload:
    """具体 resource 的可下载能力（由服务端根据 Swarmholler 元数据与运行状态判定）。"""

    resource_id: str
    edition_id: str
    edition_title: str
    edition_language: str | None
    format: Format
    source_id: str
    source_record_id: str
    catalog: str
    md5: str | None = None
    download_source_id: str | None = None


@dataclass
class CandidateEdition:
    edition_id: str | None
    title: str
    language: str | None = None
    publisher: str | None = None
    published_year: int | None = None
    isbn13: str | None = None
    formats: list[Format] = field(default_factory=list)


@dataclass
class WorkCandidate:
    """排序阶段的统一候选（可来自索引，也可来自本次联邦结果）。"""

    work_id: str | None
    title: str
    original_title: str | None = None
    authors: list[str] = field(default_factory=list)
    languages: list[str] = field(default_factory=list)
    subjects: list[str] = field(default_factory=list)
    description: str | None = None
    year: int | None = None
    identifiers: set[str] = field(default_factory=set)
    editions: list[CandidateEdition] = field(default_factory=list)
    access_points: list[CandidateAccess] = field(default_factory=list)
    downloads: list[CandidateDownload] = field(default_factory=list)
    source_ids: list[str] = field(default_factory=list)
    provisional: bool = False
    from_index: bool = False
    cover_url: str | None = None
    # 由本次查询命中的元数据（不落库）
    matched_edition_id: str | None = None


@dataclass
class ScoreBreakdown:
    relevance: float
    lang_fit: float
    availability: float
    source_trust: float
    year_fit: float
    cost_penalty: float
    total: float
    identifier_exact: bool = False

    def as_dict(self, version: str = "v1") -> dict[str, Any]:
        return {
            "version": version,
            "relevance": round(self.relevance, 4),
            "lang_fit": round(self.lang_fit, 4),
            "availability": round(self.availability, 4),
            "source_trust": round(self.source_trust, 4),
            "year_fit": round(self.year_fit, 4),
            "cost_penalty": round(self.cost_penalty, 4),
            "total": round(self.total, 4),
            "identifier_exact": self.identifier_exact,
        }
