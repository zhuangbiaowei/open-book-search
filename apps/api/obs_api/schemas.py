"""Pydantic 请求/响应模型（OpenAPI 文档与校验）。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class ErrorBody(BaseModel):
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)
    trace_id: str | None = None


class ErrorResponse(BaseModel):
    error: ErrorBody


class PageInfo(BaseModel):
    page: int
    page_size: int


class SearchResponse(BaseModel):
    results: list[dict[str, Any]]
    page: PageInfo
    total: int | None = None
    has_more: bool = False
    partial: bool = False
    failed_sources: list[str] = Field(default_factory=list)
    skipped_sources: list[str] = Field(default_factory=list)
    timings_ms: dict[str, int] = Field(default_factory=dict)
    rank_config_version: str = "v1"
    cache: str = "miss"
    queried_sources: list[str] | None = None
    translated_variants: list[str] | None = None
    wikidata_qid: str | None = None
    translation_status: str | None = None
    translation_error: str | None = None
    discovery_scheduled: int | None = None


class WorkDetailResponse(BaseModel):
    work_id: str
    title: str
    original_title: str | None = None
    authors: list[str] = Field(default_factory=list)
    languages: list[str] = Field(default_factory=list)
    subjects: list[str] = Field(default_factory=list)
    description: str | None = None
    first_published_year: int | None = None
    provisional: bool = False
    identifiers: list[str] = Field(default_factory=list)
    cover_url: str | None = None
    access_summary: dict[str, int] = Field(default_factory=dict)
    metadata_sources: list[dict[str, Any]] = Field(default_factory=list)
    editions: list[dict[str, Any]] = Field(default_factory=list)
    redirected_from: str | None = None


class EditionDetailResponse(BaseModel):
    edition_id: str
    work_id: str | None = None
    title: str
    subtitle: str | None = None
    language: str | None = None
    publisher: str | None = None
    published_year: int | None = None
    isbn10: str | None = None
    isbn13: str | None = None
    translators: list[str] = Field(default_factory=list)
    pages: int | None = None
    edition_statement: str | None = None
    cover_url: str | None = None
    toc: list[str] = Field(default_factory=list)
    subjects: list[str] = Field(default_factory=list)
    access_summary: dict[str, int] = Field(default_factory=dict)
    resources: list[dict[str, Any]] = Field(default_factory=list)


class SourceHealth(BaseModel):
    status: str
    last_health_at: str | None = None
    last_error: str | None = None


class SourceOut(BaseModel):
    id: str
    name: str
    kind: str
    description: str
    homepage: str
    languages: list[str]
    book_types: list[str]
    search_fields: list[str]
    supports_bulk_sync: bool
    supports_live_search: bool
    requires_auth: bool
    rate_limit: dict[str, int]
    metadata_license: str
    access_types: list[str]
    version: str
    enabled: bool
    health: SourceHealth
    sync: dict[str, Any] | None = None


class SourcesResponse(BaseModel):
    sources: list[SourceOut]
    count: int


class HealthResponse(BaseModel):
    status: str
    checks: dict[str, str]
    mode: str
    version: str
    redis_available: bool = False


class FeedbackRequest(BaseModel):
    target_url: str = Field(min_length=8, max_length=2000)
    kind: Literal["broken_link", "metadata_error", "wrong_merge", "other"]
    note: str | None = Field(default=None, max_length=2000)
    work_id: str | None = None


class FeedbackResponse(BaseModel):
    id: str
    status: str
    kind: str

