from __future__ import annotations

from fastapi import APIRouter, Request

from obs_api.schemas import SourcesResponse

router = APIRouter(prefix="/api/v1", tags=["sources"])


@router.get("/sources", response_model=SourcesResponse, summary="数据源清单与能力声明")
async def list_sources(request: Request) -> dict:
    container = request.app.state.container
    items = await container.source_service.list_sources()
    return {"sources": items, "count": len(items)}
