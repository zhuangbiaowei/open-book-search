"""BaseAdapter：连接器公共能力（超时、重试、限流、熔断、舱壁、域名守卫、可用性探测）。

连接器子类只负责：声明 manifest、调用 `_get_json/_get_text`、把源字段映射为 AdapterRecord。
不得在子类中自行实现重试/超时/绕过认证或 DRM 的逻辑。
"""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

import httpx
from obs_core.models import (
    AccessStatus,
    AdapterAccessPoint,
    AdapterBook,
    AdapterEdition,
    AdapterManifest,
    AdapterQuery,
    AdapterRecord,
    AdapterSearchResult,
    AvailabilityResult,
    SyncBatch,
)

from obs_adapters.config import SourceConfig

USER_AGENT = "OpenBookSearch/0.1.0 (+https://github.com/open-book-search/open-book-search; metadata aggregator)"
DEFAULT_TIMEOUT_MS = 3000
MAX_RETRIES = 1


class AdapterError(Exception):
    def __init__(self, message: str, source_id: str | None = None, status_code: int | None = None) -> None:
        super().__init__(message)
        self.source_id = source_id
        self.status_code = status_code


class NotSupportedError(AdapterError):
    """连接器不支持该能力（manifest 未声明）。"""


class CircuitOpenError(AdapterError):
    """熔断打开，本次调用被短路。"""


class BaseAdapter:
    """所有连接器的基类。子类必须定义类属性 `manifest`。"""

    manifest: AdapterManifest

    def __init__(
        self,
        config: SourceConfig | None = None,
        *,
        client: httpx.AsyncClient | None = None,
        limiter: Any = None,
        breaker: Any = None,
    ) -> None:
        self.manifest = type(self).manifest
        self.source_id = self.manifest.id
        self.config = config or SourceConfig(source_id=self.source_id)
        self.limiter = limiter
        self.breaker = breaker
        self._timeout_s = (self.config.timeout_ms or DEFAULT_TIMEOUT_MS) / 1000.0
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            timeout=self._timeout_s,
            follow_redirects=True,
            max_redirects=3,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json, application/xml, text/xml, */*"},
        )
        self._semaphore = asyncio.Semaphore(int(self.config.option("max_concurrency", 20)))

    # -- 生命周期 ----------------------------------------------------------

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def __aenter__(self) -> BaseAdapter:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    # -- 出站守卫与装饰器 --------------------------------------------------

    def is_allowed_url(self, url: str) -> bool:
        """域名白名单校验：连接器只能访问 manifest.domains 声明的域名。"""
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return False
        host = (parsed.hostname or "").lower()
        if not host:
            return False
        for domain in self.manifest.domains:
            allowed = domain.lower()
            if host == allowed or host.endswith("." + allowed):
                return True
        return False

    def _guard_url(self, url: str) -> None:
        if not self.is_allowed_url(url):
            raise AdapterError(f"domain not allowed: {urlparse(url).hostname}", self.source_id)

    async def _acquire(self) -> None:
        if self.limiter is not None:
            await self.limiter.acquire(self.source_id)

    async def _check_circuit(self) -> None:
        if self.breaker is not None and not await self.breaker.allow(self.source_id):
            raise CircuitOpenError("circuit open", self.source_id)

    async def _report_success(self) -> None:
        if self.breaker is not None:
            await self.breaker.record_success(self.source_id)

    async def _report_failure(self) -> None:
        if self.breaker is not None:
            await self.breaker.record_failure(self.source_id)

    # -- HTTP --------------------------------------------------------------

    async def _request(
        self,
        method: str,
        url: str,
        *,
        params: Any = None,
        headers: Mapping[str, str] | None = None,
        max_retries: int = MAX_RETRIES,
    ) -> httpx.Response:
        self._guard_url(url)
        await self._check_circuit()
        last_error: AdapterError | None = None
        async with self._semaphore:
            for attempt in range(max_retries + 1):
                await self._acquire()
                try:
                    response = await self._client.request(
                        method, url, params=params, headers=headers, timeout=self._timeout_s
                    )
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_error = AdapterError(f"{method} {url} failed: {type(exc).__name__}", self.source_id)
                    if attempt < max_retries:
                        await asyncio.sleep(0.2 * (2**attempt) + random.random() * 0.1)
                        continue
                    await self._report_failure()
                    raise last_error from exc

                if response.status_code >= 500:
                    last_error = AdapterError(
                        f"{method} {url} -> {response.status_code}", self.source_id, response.status_code
                    )
                    if attempt < max_retries:
                        await asyncio.sleep(0.2 * (2**attempt) + random.random() * 0.1)
                        continue
                    await self._report_failure()
                    raise last_error

                if response.status_code == 429:
                    await self._report_failure()
                    raise AdapterError(f"rate limited: {url}", self.source_id, 429)

                if response.status_code >= 400:
                    raise AdapterError(
                        f"{method} {url} -> {response.status_code}", self.source_id, response.status_code
                    )

                await self._report_success()
                return response
        raise last_error or AdapterError(f"{method} {url} failed", self.source_id)

    async def _get_json(
        self, url: str, params: Any = None
    ) -> Any:
        try:
            response = await self._request("GET", url, params=params)
        except AdapterError:
            raise
        try:
            return response.json()
        except ValueError as exc:
            raise AdapterError(f"invalid JSON from {url}", self.source_id) from exc

    async def _get_text(
        self,
        url: str,
        params: Any = None,
        headers: Mapping[str, str] | None = None,
    ) -> str:
        response = await self._request("GET", url, params=params, headers=headers)
        return response.text

    # -- 统一接口（子类按能力覆写） ----------------------------------------

    async def search(self, query: AdapterQuery) -> AdapterSearchResult:
        raise NotSupportedError("live search not supported", self.source_id)

    async def get_book(self, source_record_id: str) -> AdapterBook:
        raise NotSupportedError("get_book not supported", self.source_id)

    async def get_editions(self, source_record_id: str) -> list[AdapterEdition]:
        book = await self.get_book(source_record_id)
        return [AdapterEdition(**_record_fields(book))]

    async def get_access_points(self, source_record_id: str) -> list[AdapterAccessPoint]:
        book = await self.get_book(source_record_id)
        return list(book.access_points)

    async def sync_metadata(self, cursor: str | None = None) -> SyncBatch:
        raise NotSupportedError("bulk sync not supported", self.source_id)

    # -- 可用性探测（默认实现：HEAD 优先，失败回退流式 GET，不下载内容体） ----

    async def check_availability(self, access_point: AdapterAccessPoint) -> AvailabilityResult:
        checked_at = datetime.now(UTC).isoformat()
        url = access_point.url
        if not self.is_allowed_url(url):
            return AvailabilityResult(
                status=AccessStatus.UNVERIFIED, checked_at=checked_at, detail="domain_not_allowed"
            )
        await self._acquire()
        start = time.monotonic()
        try:
            async with self._semaphore:
                status_code = await self._probe_status(url)
        except Exception as exc:  # noqa: BLE001 - 探测失败一律降级为 unverified
            return AvailabilityResult(
                status=AccessStatus.UNVERIFIED,
                checked_at=checked_at,
                detail=f"probe_error:{type(exc).__name__}",
            )
        latency_ms = int((time.monotonic() - start) * 1000)
        status = self._classify_probe(status_code)
        detail = None if status is not AccessStatus.VALID else None
        return AvailabilityResult(
            status=status,
            http_status=status_code,
            latency_ms=latency_ms,
            checked_at=checked_at,
            detail=detail,
        )

    async def _probe_status(self, url: str) -> int:
        try:
            head = await self._client.head(url, timeout=self._timeout_s)
            if head.status_code not in (403, 405, 501):
                return head.status_code
        except (httpx.TimeoutException, httpx.TransportError):
            pass
        async with self._client.stream("GET", url, timeout=self._timeout_s) as response:
            async for _chunk in response.aiter_bytes(1024):
                break
            return response.status_code

    @staticmethod
    def _classify_probe(status_code: int) -> AccessStatus:
        if 200 <= status_code < 400:
            return AccessStatus.VALID
        if status_code in (404, 410):
            return AccessStatus.BROKEN
        if status_code in (401, 403):
            # 需要登录或机器人防护：不可判定为坏链
            return AccessStatus.UNVERIFIED
        return AccessStatus.UNVERIFIED


def _record_fields(record: AdapterRecord) -> dict[str, Any]:
    from dataclasses import fields

    return {field.name: getattr(record, field.name) for field in fields(AdapterRecord)}
