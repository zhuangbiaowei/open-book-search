"""后台任务（arq worker）：批量同步、可用性探测、索引重建。

启动：`arq obs_api.worker.WorkerSettings`
"""

from __future__ import annotations

import logging
from typing import Any

from arq import cron
from arq.connections import RedisSettings

from obs_api.container import Container
from obs_api.settings import Settings

logger = logging.getLogger("obs_worker")


async def startup(ctx: dict[str, Any]) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    container = Container(Settings())
    await container.startup()
    try:
        await container.ensure_sources()
    except Exception:  # noqa: BLE001
        logger.exception("ensure_sources failed at worker startup")
    ctx["container"] = container


async def shutdown(ctx: dict[str, Any]) -> None:
    container: Container | None = ctx.get("container")
    if container is not None:
        await container.shutdown()


async def sync_source_task(ctx: dict[str, Any], source_id: str, max_batches: int = 5) -> dict:
    container: Container = ctx["container"]
    assert container.sync_service is not None
    return await container.sync_service.sync_source(source_id, max_batches=max_batches)


async def sync_all_task(ctx: dict[str, Any], max_batches: int = 5) -> list[dict]:
    container: Container = ctx["container"]
    assert container.sync_service is not None
    return await container.sync_service.sync_all(max_batches=max_batches)


async def sync_sybil_library_task(ctx: dict[str, Any]) -> dict:
    """Sybil Library 的 registry 每小时发布一次：每小时增量同步其书目元数据。"""
    return await sync_source_task(ctx, "sybil_library", max_batches=5)


async def probe_access_points_task(
    ctx: dict[str, Any], limit: int = 200, source_id: str | None = None
) -> dict[str, int]:
    container: Container = ctx["container"]
    assert container.availability is not None
    return await container.availability.probe_due(limit=limit, source_id=source_id)


async def index_rebuild_task(ctx: dict[str, Any]) -> dict[str, int]:
    container: Container = ctx["container"]
    return await container.rebuild_index()


_settings = Settings()

_redis_settings = RedisSettings.from_dsn(_settings.redis_url)

_cron_jobs = [
    cron(sync_all_task, hour=3, minute=0),
    cron(sync_sybil_library_task, minute=5),
    cron(probe_access_points_task, minute=15),
]


class WorkerSettings:
    functions = [
        sync_source_task,
        sync_all_task,
        sync_sybil_library_task,
        probe_access_points_task,
        index_rebuild_task,
    ]
    cron_jobs = _cron_jobs
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = _redis_settings
    max_tries = 1
    job_timeout = 900
    keep_result = 3600
