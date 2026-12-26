"""Swarmholler 后台下载状态与任务查询（不再提供独立面向用户的搜索入口）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from obs_api.errors import NotFoundError, OBSException

router = APIRouter(prefix="/api/v1/swarmholler", tags=["swarmholler"])


def _service(request: Request) -> Any:
    service = getattr(request.app.state.container, "swarmholler", None)
    if service is None:
        raise OBSException("OBS-SH-001", "swarmholler service unavailable", 503)
    return service


@router.get("/status", summary="Swarmholler 本地接入状态（CLI/索引/映射/下载目录）")
async def swarmholler_status(request: Request) -> dict:
    return _service(request).status()


@router.get("/jobs/{job_id}", summary="查询 Swarmholler 下载任务状态")
async def swarmholler_job(job_id: str, request: Request) -> dict:
    job = _service(request).get_job(job_id)
    if job is None:
        raise NotFoundError("OBS-SH-404", f"download job not found: {job_id}")
    return job


@router.get("/jobs", summary="列出 Swarmholler 下载任务")
async def swarmholler_jobs(request: Request) -> dict:
    jobs = _service(request).list_jobs()
    return {"jobs": jobs, "count": len(jobs)}


@router.post("/jobs/{job_id}/cancel", summary="取消 Swarmholler 下载任务")
async def swarmholler_cancel_job(job_id: str, request: Request) -> dict:
    container = request.app.state.container
    settings = getattr(request.app.state, "settings", container.settings)
    if settings.mode != "private" or settings.is_readonly:
        raise OBSException(
            "OBS-AUTH-002", "downloads are only available in private/local mode", 403
        )
    job = _service(request).cancel_job(job_id)
    if job is None:
        raise NotFoundError("OBS-SH-404", f"download job not found: {job_id}")
    return job
