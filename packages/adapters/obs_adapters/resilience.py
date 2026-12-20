"""连接器横切能力：令牌桶限流、熔断器（进程内实现）。

生产部署可由 API 层注入 Redis 实现（见 apps/api/obs_api/resilience.py），
协议不变，连接器代码无需感知。
"""

from __future__ import annotations

import asyncio
import time
from typing import Protocol


class RateLimiter(Protocol):
    async def acquire(self, source_id: str) -> None: ...


class CircuitBreaker(Protocol):
    async def allow(self, source_id: str) -> bool: ...

    async def record_success(self, source_id: str) -> None: ...

    async def record_failure(self, source_id: str) -> None: ...


class TokenBucketLimiter:
    """按 source_id 的进程内令牌桶。"""

    def __init__(self, default_rpm: int = 60, default_burst: int = 5) -> None:
        self._default_rpm = default_rpm
        self._default_burst = default_burst
        self._buckets: dict[str, tuple[float, float]] = {}
        self._limits: dict[str, tuple[float, float]] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._global_lock = asyncio.Lock()

    def configure(self, source_id: str, requests_per_minute: int, burst: int) -> None:
        self._limits[source_id] = (float(requests_per_minute), float(burst))

    async def _lock_for(self, source_id: str) -> asyncio.Lock:
        async with self._global_lock:
            return self._locks.setdefault(source_id, asyncio.Lock())

    def _params(self, source_id: str) -> tuple[float, float]:
        return self._limits.get(source_id, (float(self._default_rpm), float(self._default_burst)))

    async def acquire(self, source_id: str) -> None:
        rate, burst = self._params(source_id)
        lock = await self._lock_for(source_id)
        while True:
            async with lock:
                now = time.monotonic()
                tokens, updated = self._buckets.get(source_id, (burst, now))
                tokens = min(burst, tokens + (now - updated) * (rate / 60.0))
                if tokens >= 1.0:
                    self._buckets[source_id] = (tokens - 1.0, now)
                    return
                wait = (1.0 - tokens) / (rate / 60.0)
            await asyncio.sleep(min(max(wait, 0.01), 5.0))


class InMemoryCircuitBreaker:
    """连续失败阈值触发熔断，冷却后半开试探。"""

    def __init__(self, failure_threshold: int = 5, window_s: float = 60.0, open_s: float = 60.0) -> None:
        self.failure_threshold = failure_threshold
        self.window_s = window_s
        self.open_s = open_s
        self._failures: dict[str, list[float]] = {}
        self._open_until: dict[str, float] = {}

    async def allow(self, source_id: str) -> bool:
        open_until = self._open_until.get(source_id, 0.0)
        if open_until <= 0:
            return True
        if time.monotonic() >= open_until:
            # 半开：允许一次试探
            self._open_until.pop(source_id, None)
            self._failures[source_id] = []
            return True
        return False

    async def record_success(self, source_id: str) -> None:
        self._failures[source_id] = []
        self._open_until.pop(source_id, None)

    async def record_failure(self, source_id: str) -> None:
        now = time.monotonic()
        recent = [t for t in self._failures.get(source_id, []) if now - t <= self.window_s]
        recent.append(now)
        self._failures[source_id] = recent
        if len(recent) >= self.failure_threshold:
            self._open_until[source_id] = now + self.open_s

    def state(self, source_id: str) -> str:
        open_until = self._open_until.get(source_id, 0.0)
        if open_until > time.monotonic():
            return "open"
        if self._failures.get(source_id):
            return "half_open" if open_until > 0 else "closed"
        return "closed"
