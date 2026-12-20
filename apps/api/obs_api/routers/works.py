from __future__ import annotations

from fastapi import APIRouter, Request

from obs_api.errors import NotFoundError
from obs_api.schemas import EditionDetailResponse, WorkDetailResponse

router = APIRouter(prefix="/api/v1", tags=["works"])


@router.get("/works/{work_id}", response_model=WorkDetailResponse, summary="著作详情（含版本与获取入口）")
async def get_work(work_id: str, request: Request) -> dict:
    container = request.app.state.container
    payload = await container.work_service.get_work(work_id)
    if payload is None:
        raise NotFoundError("OBS-WORK-404", f"work not found: {work_id}")
    return payload


@router.get("/editions/{edition_id}", response_model=EditionDetailResponse, summary="版本详情")
async def get_edition(edition_id: str, request: Request) -> dict:
    container = request.app.state.container
    payload = await container.work_service.get_edition(edition_id)
    if payload is None:
        raise NotFoundError("OBS-EDITION-404", f"edition not found: {edition_id}")
    return payload
