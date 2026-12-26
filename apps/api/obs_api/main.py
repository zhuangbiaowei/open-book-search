"""FastAPI 应用入口：中间件（trace_id / CORS / 公共模式守卫）、异常处理、路由装配。"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from obs_api.container import Container
from obs_api.errors import OBSException
from obs_api.routers import admin, feedback, health, search, sources, swarmholler, works
from obs_api.routers import metrics as metrics_router
from obs_api.settings import Settings

logger = logging.getLogger("obs_api")


def _error_content(
    code: str, message: str, details: dict[str, Any] | None, trace_id: str | None
) -> dict[str, Any]:
    return {
        "error": {
            "code": code,
            "message": message,
            "details": details or {},
            "trace_id": trace_id,
        }
    }


def _trace_id(request: Request) -> str | None:
    return getattr(request.state, "trace_id", None)


def _public_guard(request: Request, settings: Settings) -> JSONResponse | None:
    """public 模式下的 API Key 校验与按 IP 限流（进程内窗口；单实例足够）。"""
    if settings.api_key:
        provided = request.headers.get("x-api-key") or ""
        auth = request.headers.get("authorization") or ""
        if provided != settings.api_key and auth != f"Bearer {settings.api_key}":
            return JSONResponse(
                status_code=401,
                content=_error_content("OBS-AUTH-001", "invalid or missing API key", None, _trace_id(request)),
            )

    forwarded = request.headers.get("x-forwarded-for")
    client_host = request.client.host if request.client else "unknown"
    ip = (forwarded.split(",")[0].strip() if forwarded else client_host) or "unknown"
    now = time.monotonic()
    windows: dict[str, list[float]] = request.app.state.ip_windows
    bucket = windows.setdefault(ip, [])
    bucket[:] = [stamp for stamp in bucket if now - stamp < 60.0]
    if len(bucket) >= settings.public_rate_limit_per_minute:
        return JSONResponse(
            status_code=429,
            content=_error_content("OBS-RATE-429", "rate limit exceeded", None, _trace_id(request)),
            headers={"Retry-After": "60"},
        )
    bucket.append(now)
    if len(windows) > 10000:
        for stale_ip in list(windows.keys())[:2000]:
            if not windows[stale_ip]:
                windows.pop(stale_ip, None)
    return None


def create_app(container: Container | None = None, settings: Settings | None = None) -> FastAPI:
    settings = settings or (container.settings if container is not None else Settings())
    container = container or Container(settings)

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        app_container: Container = application.state.container
        await app_container.startup()
        try:
            await app_container.ensure_sources()
        except Exception:  # noqa: BLE001 - 数据库未就绪时不阻断进程启动（health 会报 degraded）
            logger.exception("ensure_sources failed at startup")

        async def _watch_config() -> None:
            interval = settings.config_watch_interval_seconds
            if interval <= 0:
                return
            mtimes = app_container.config_mtimes()
            while True:
                await asyncio.sleep(interval)
                current = app_container.config_mtimes()
                if current != mtimes:
                    mtimes = current
                    try:
                        summary = await app_container.reload_config()
                        logger.info("config reloaded by watcher: %s", summary.get("reloaded_at"))
                    except Exception:  # noqa: BLE001
                        logger.exception("config reload failed")

        watcher = asyncio.create_task(_watch_config())
        try:
            yield
        finally:
            watcher.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await watcher
            await app_container.shutdown()

    app = FastAPI(
        title="OpenBookSearch API",
        version="0.1.0",
        description="开放式电子书资源聚合搜索引擎 REST API（只提供元数据与获取入口，不托管电子书文件）。",
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
    )
    app.state.container = container
    app.state.settings = settings
    app.state.ip_windows = {}

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID", "X-Response-Time-ms"],
    )

    @app.middleware("http")
    async def observability_and_guard(request: Request, call_next: Any):
        trace_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
        request.state.trace_id = trace_id
        started = time.perf_counter()
        path = request.url.path
        if (
            settings.mode == "public"
            and (path.startswith("/api/v1/") or path == "/metrics")
            and path not in ("/api/v1/health",)
        ):
            guard = _public_guard(request, settings)
            if guard is not None:
                guard.headers["X-Request-ID"] = trace_id
                return guard
        try:
            response = await call_next(request)
        except Exception:  # noqa: BLE001 - 统一 500 错误体
            logger.exception("unhandled error trace_id=%s path=%s", trace_id, path)
            response = JSONResponse(
                status_code=500,
                content=_error_content("OBS-INTERNAL-500", "internal server error", None, trace_id),
            )
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        response.headers["X-Request-ID"] = trace_id
        response.headers["X-Response-Time-ms"] = str(elapsed_ms)
        logger.info(
            "request trace_id=%s method=%s path=%s status=%s duration_ms=%s",
            trace_id,
            request.method,
            path,
            response.status_code,
            elapsed_ms,
        )
        return response

    @app.exception_handler(OBSException)
    async def handle_obs_exception(request: Request, exc: OBSException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_content(exc.code, exc.message, exc.details, _trace_id(request)),
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content=_error_content(
                "OBS-REQ-001",
                "request validation failed",
                {"errors": jsonable_encoder(exc.errors())[:10]},
                _trace_id(request),
            ),
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        message = exc.detail if isinstance(exc.detail, str) else "http error"
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_content(f"OBS-HTTP-{exc.status_code}", message, None, _trace_id(request)),
            headers=dict(exc.headers or {}),
        )

    app.include_router(search.router)
    app.include_router(works.router)
    app.include_router(sources.router)
    app.include_router(swarmholler.router)
    app.include_router(feedback.router)
    app.include_router(health.router)
    app.include_router(admin.router)
    app.include_router(metrics_router.router)

    @app.get("/", include_in_schema=False)
    async def root() -> dict[str, Any]:
        return {
            "name": "OpenBookSearch",
            "version": "0.1.0",
            "docs": "/api/docs",
            "openapi": "/api/openapi.json",
            "search": "/api/v1/search",
            "sources": "/api/v1/sources",
            "health": "/api/v1/health",
        }

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
