from __future__ import annotations

import asyncio

import httpx
import pytest
import respx
from obs_adapters.base import AdapterError, CircuitOpenError
from obs_adapters.config import SourceConfig
from obs_adapters.gutenberg import GutenbergAdapter
from obs_adapters.resilience import InMemoryCircuitBreaker, TokenBucketLimiter
from obs_core.models import AccessStatus, AccessType, AdapterAccessPoint


def _adapter(client=None, limiter=None, breaker=None, **config_kwargs):
    # 隔离本地官方目录缓存，确保实时搜索测试不会意外命中磁盘上的 pg_catalog.csv 回退
    options = {"catalog_cache_path": "/nonexistent/obs_test_gutenberg_catalog.csv"}
    options.update(config_kwargs.pop("options", {}) or {})
    return GutenbergAdapter(
        SourceConfig(source_id="gutenberg", timeout_ms=2000, options=options, **config_kwargs),
        client=client,
        limiter=limiter,
        breaker=breaker,
    )


@pytest.mark.asyncio
async def test_domain_guard_blocks_unlisted_hosts():
    adapter = _adapter()
    try:
        with pytest.raises(AdapterError):
            await adapter._get_json("https://evil.example.com/books/")
        with pytest.raises(AdapterError):
            await adapter._get_json("http://127.0.0.1:8080/admin")
    finally:
        await adapter.aclose()


@pytest.mark.asyncio
async def test_retries_once_on_5xx_then_succeeds():
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] == 1:
            return httpx.Response(503, text="temporarily unavailable")
        return httpx.Response(200, json={"results": [], "count": 0})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        adapter = _adapter(client=client)
        adapter._timeout_s = 1.0
        result = await adapter.search(
            __import__("obs_core.models", fromlist=["AdapterQuery"]).AdapterQuery(text="x")
        )
        await adapter.aclose()

    assert calls["count"] == 2
    assert result.records == []


@pytest.mark.asyncio
async def test_rate_limit_raises_adapter_error_with_status_code():
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://gutendex.com/books/").mock(return_value=httpx.Response(429, text="quota"))
        adapter = _adapter()
        try:
            with pytest.raises(AdapterError) as excinfo:
                await adapter.search(
                    __import__("obs_core.models", fromlist=["AdapterQuery"]).AdapterQuery(text="x")
                )
        finally:
            await adapter.aclose()
    assert excinfo.value.status_code == 429
    assert "rate limited" in str(excinfo.value)


@pytest.mark.asyncio
async def test_circuit_breaker_opens_after_failures_and_recovers():
    breaker = InMemoryCircuitBreaker(failure_threshold=2, window_s=60, open_s=0.05)
    assert await breaker.allow("s") is True
    await breaker.record_failure("s")
    assert await breaker.allow("s") is True
    await breaker.record_failure("s")
    assert await breaker.allow("s") is False
    await asyncio.sleep(0.06)
    assert await breaker.allow("s") is True
    await breaker.record_success("s")
    assert breaker.state("s") == "closed"


@pytest.mark.asyncio
async def test_circuit_open_short_circuits_adapter():
    breaker = InMemoryCircuitBreaker(failure_threshold=1, window_s=60, open_s=60)
    await breaker.record_failure("gutenberg")
    adapter = _adapter(breaker=breaker)
    try:
        with pytest.raises(CircuitOpenError):
            await adapter.search(
                __import__("obs_core.models", fromlist=["AdapterQuery"]).AdapterQuery(text="x")
            )
    finally:
        await adapter.aclose()


@pytest.mark.asyncio
async def test_token_bucket_limits_rate():
    limiter = TokenBucketLimiter(default_rpm=60, default_burst=2)
    limiter.configure("s", requests_per_minute=60, burst=1)
    started = asyncio.get_event_loop().time()
    await limiter.acquire("s")
    await limiter.acquire("s")
    elapsed = asyncio.get_event_loop().time() - started
    assert elapsed >= 0.5  # 第二个令牌需要等待 ~1 秒（60 rpm）


@pytest.mark.asyncio
async def test_availability_probe_classifies_status():
    point_ok = AdapterAccessPoint(
        access_type=AccessType.FREE_DOWNLOAD, url="https://www.gutenberg.org/ebooks/1342"
    )
    point_missing = AdapterAccessPoint(
        access_type=AccessType.FREE_DOWNLOAD, url="https://www.gutenberg.org/ebooks/99999999"
    )
    point_forbidden = AdapterAccessPoint(
        access_type=AccessType.FREE_DOWNLOAD, url="https://www.gutenberg.org/ebooks/403"
    )
    point_blocked_domain = AdapterAccessPoint(
        access_type=AccessType.FREE_DOWNLOAD, url="https://example.com/file.epub"
    )

    with respx.mock(assert_all_called=False) as mock:
        mock.head("https://www.gutenberg.org/ebooks/1342").mock(return_value=httpx.Response(200))
        mock.head("https://www.gutenberg.org/ebooks/99999999").mock(return_value=httpx.Response(404))
        mock.head("https://www.gutenberg.org/ebooks/403").mock(return_value=httpx.Response(403))
        mock.get("https://www.gutenberg.org/ebooks/403").mock(return_value=httpx.Response(403))

        adapter = _adapter()
        try:
            ok = await adapter.check_availability(point_ok)
            missing = await adapter.check_availability(point_missing)
            forbidden = await adapter.check_availability(point_forbidden)
            blocked = await adapter.check_availability(point_blocked_domain)
        finally:
            await adapter.aclose()

    assert ok.status is AccessStatus.VALID and ok.http_status == 200
    assert missing.status is AccessStatus.BROKEN and missing.http_status == 404
    assert forbidden.status is AccessStatus.UNVERIFIED
    assert blocked.status is AccessStatus.UNVERIFIED and blocked.detail == "domain_not_allowed"
