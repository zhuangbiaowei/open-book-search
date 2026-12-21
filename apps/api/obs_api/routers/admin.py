from __future__ import annotations

from fastapi import APIRouter, Request

from obs_api.errors import ReadOnlyModeError

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])


@router.post("/reload", summary="热加载配置（sources / ranking / resolve / aliases）")
async def reload_config(request: Request) -> dict:
    container = request.app.state.container
    app_settings = getattr(request.app.state, "settings", None) or container.settings
    if app_settings.is_readonly:
        raise ReadOnlyModeError()
    return await container.reload_config()
