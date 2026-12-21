from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse

router = APIRouter(tags=["system"])


@router.get("/metrics", response_class=PlainTextResponse, summary="Prometheus 指标（文本格式）")
async def metrics(request: Request) -> PlainTextResponse:
    container = request.app.state.container
    text = await container.metrics_text()
    return PlainTextResponse(text, media_type="text/plain; version=0.0.4; charset=utf-8")
