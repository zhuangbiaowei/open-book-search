from __future__ import annotations

from fastapi import APIRouter, Query, Request

from obs_api.errors import NotFoundError, OBSException
from obs_api.models import Resource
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


@router.post("/works/{work_id}/discover", summary="为缺少获取入口的著作补全资源")
async def discover_work(
    work_id: str,
    request: Request,
    force: bool = Query(False, description="忽略缓存并重新发现"),
) -> dict:
    container = request.app.state.container
    if container.settings.is_readonly:
        raise OBSException("OBS-AUTH-002", "readonly mode rejects resource discovery", 403)
    if container.discovery is None:
        raise OBSException("OBS-DISC-001", "resource discovery unavailable", 503)
    payload = await container.discovery.discover_for_work(work_id, force=force)
    if not payload.get("found"):
        raise NotFoundError("OBS-WORK-404", f"work not found: {work_id}")
    return payload


@router.post("/works/{work_id}/revalidate", summary="重新验证某著作的获取入口")
async def revalidate_work(work_id: str, request: Request) -> dict:
    container = request.app.state.container
    if container.settings.is_readonly:
        raise OBSException("OBS-AUTH-002", "readonly mode rejects revalidation", 403)
    if container.availability is None:
        raise OBSException("OBS-AVAIL-001", "availability service unavailable", 503)
    # 确认 Work 存在
    payload = await container.work_service.get_work(work_id)
    if payload is None:
        raise NotFoundError("OBS-WORK-404", f"work not found: {work_id}")
    stats = await container.availability.probe_work(work_id)
    if container.discovery is not None:
        container.discovery.invalidate(work_id)
    return {"work_id": work_id, "stats": stats}


@router.post("/resources/{resource_id}/download", summary="通过 Swarmholler CLI 下载该资源")
async def download_resource(resource_id: str, request: Request) -> dict:
    container = request.app.state.container
    settings = getattr(request.app.state, "settings", container.settings)
    # 下载能力只允许在本地/私有模式使用；公共、只读模式一律拒绝
    if settings.mode != "private" or settings.is_readonly:
        raise OBSException(
            "OBS-AUTH-002", "downloads are only available in private/local mode", 403
        )
    service = getattr(container, "swarmholler", None)
    if service is None:
        raise OBSException("OBS-SH-001", "swarmholler service unavailable", 503)
    async with container.session_factory() as session:
        resource = await session.get(Resource, resource_id)
    if resource is None:
        raise NotFoundError("OBS-RES-404", f"resource not found: {resource_id}")
    raw = resource.raw if isinstance(resource.raw, dict) else {}
    extra = raw.get("extra") if isinstance(raw.get("extra"), dict) else {}
    meta = extra.get("swarmholler_download") if isinstance(extra, dict) else None
    if not isinstance(meta, dict) or not meta.get("md5") or not meta.get("source_id"):
        raise OBSException(
            "OBS-DL-404", "resource has no verified Swarmholler download mapping", 404
        )
    catalog = str(meta.get("catalog") or "books")
    ready, reason = service.resource_ready(
        catalog,
        md5=str(meta.get("md5") or ""),
        source_id=str(meta.get("source_id") or ""),
    )
    if not ready:
        if reason == "release_archive_not_selectable":
            raise OBSException(
                "OBS-DL-003",
                "该资源的种子是整包归档，Swarmholler CLI 无法只取其中单个文件；"
                "已拒绝下载整包，请选择其它来源或格式",
                409,
            )
        raise OBSException(
            "OBS-DL-002", f"download unavailable for catalog {catalog}: {reason}", 503
        )
    try:
        # md5 / source_id / timeout 全部由服务端从数据库与配置生成，不接受客户端任意参数
        return service.start_download(
            md5=str(meta["md5"]),
            source_id=str(meta["source_id"]),
            resource_id=resource_id,
        )
    except Exception as exc:  # SwarmhollerError
        code = getattr(exc, "code", "OBS-DL-001")
        message = getattr(exc, "message", str(exc))
        status = getattr(exc, "status_code", 400)
        raise OBSException(code, message, status) from exc
