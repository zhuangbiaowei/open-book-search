from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Query, Request
from obs_core.models import AccessType, Format
from obs_core.models import Query as SearchQuery

from obs_api.errors import OBSException
from obs_api.schemas import SearchResponse

router = APIRouter(prefix="/api/v1", tags=["search"])


@router.get("/search", response_model=SearchResponse, summary="统一图书搜索")
async def search(
    request: Request,
    q: str | None = Query(None, max_length=512, description="自由文本，可包含 ISBN / DOI"),
    title: str | None = Query(None, max_length=256, description="书名（含原名/译名/别名）"),
    author: str | None = Query(None, max_length=256),
    isbn: str | None = Query(None, max_length=32, description="ISBN-10 / ISBN-13"),
    doi: str | None = Query(None, max_length=128),
    publisher: str | None = Query(None, max_length=256),
    year_from: int | None = Query(None, ge=1000, le=2100),
    year_to: int | None = Query(None, ge=1000, le=2100),
    lang: str | None = Query(None, max_length=16, description="语言代码（ISO 639-1，如 zh / en）"),
    access_type: AccessType | None = Query(None, description="获取方式过滤"),
    format: Format | None = Query(None, description="文件格式过滤"),
    sort: Literal["relevance", "availability", "year"] = Query("relevance"),
    downloadable: bool = Query(False, description="仅显示存在可执行 CLI 下载能力的资源"),
    page: int = Query(1, ge=1, le=1000),
    page_size: int = Query(20, ge=1, le=50),
    explain: bool = Query(False, description="返回每条结果的排序特征（调试用）"),
) -> dict:
    if not any([q, title, author, isbn, doi, publisher]):
        raise OBSException("OBS-QRY-001", "at least one of q/title/author/isbn/doi/publisher is required", 400)

    container = request.app.state.container
    query = SearchQuery(
        text=q,
        title=title,
        author=author,
        isbn=isbn,
        doi=doi,
        publisher=publisher,
        year_from=year_from,
        year_to=year_to,
        lang=lang,
        access_type=access_type,
        format=format,
        sort=sort,
        downloadable=downloadable,
        page=page,
        page_size=page_size,
    )
    return await container.search_service.search(query, explain=explain)
