from __future__ import annotations

from fastapi import APIRouter, Request

from obs_api.schemas import HealthResponse

router = APIRouter(prefix="/api/v1", tags=["system"])


@router.get("/health", response_model=HealthResponse, summary="存活与依赖健康")
async def health(request: Request) -> dict:
    container = request.app.state.container
    return await container.health()
