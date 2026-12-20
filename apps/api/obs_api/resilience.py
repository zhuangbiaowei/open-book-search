"""Redis 版限流与熔断（跨实例共享）；Redis 不可用时回退 obs_adapters.resilience 的进程内实现。"""

from __future__ import annotations

import asyncio
import contextlib
import time
from typing import Any


class RedisRateLimiter:
    """按 source_id 的分钟窗口软限流：超过配额时短暂等待，不抛错（避免整源失败）。"""

    def __init__(self, redis_client: Any) -> None:
        self._redis = redis_client
        self._limits: dict[str, int] = {}

    def configure(self, source_id: str, requests_per_minute: int, burst: int = 0) -> None:
        self._limits[source_id] = int(requests_per_minute)

    async def acquire(self, source_id: str) -> None:
        rpm = self._limits.get(source_id, 60)
        window = int(time.time() // 60)
        key = f"obs:rl:{source_id}:{window}"
        try:
            count = int(await self._redis.incr(key))
            if count == 1:
                await self._redis.expire(key, 120)
        except Exception:  # noqa: BLE001 - Redis 异常时不阻塞请求
            return
        if count > rpm:
            await asyncio.sleep(min(1.0, max(0.05, 60 - (time.time() % 60)) * 0.05))


class RedisCircuitBreaker:
    def __init__(
        self,
        redis_client: Any,
        failure_threshold: int = 5,
        window_s: float = 60.0,
        open_s: float = 60.0,
    ) -> None:
        self._redis = redis_client
        self.failure_threshold = failure_threshold
        self.window_s = window_s
        self.open_s = open_s

    async def allow(self, source_id: str) -> bool:
        try:
            open_until = await self._redis.get(f"obs:cb:{source_id}:open_until")
        except Exception:  # noqa: BLE001
            return True
        if open_until is None:
            return True
        try:
            if time.time() < float(open_until):
                return False
        except (TypeError, ValueError):
            return True
        with contextlib.suppress(Exception):
            await self._redis.delete(f"obs:cb:{source_id}:open_until")
        return True

    async def record_success(self, source_id: str) -> None:
        try:
            await self._redis.delete(f"obs:cb:{source_id}:fails", f"obs:cb:{source_id}:open_until")
        except Exception:  # noqa: BLE001
            return

    async def record_failure(self, source_id: str) -> None:
        now = time.time()
        key = f"obs:cb:{source_id}:fails"
        try:
            await self._redis.zadd(key, {f"{now}:{id(object())}": now})
            await self._redis.zremrangebyscore(key, 0, now - self.window_s)
            await self._redis.expire(key, int(self.window_s) + 5)
            count = int(await self._redis.zcard(key))
            if count >= self.failure_threshold:
                await self._redis.set(f"obs:cb:{source_id}:open_until", str(now + self.open_s), ex=int(self.open_s) + 5)
                await self._redis.delete(key)
        except Exception:  # noqa: BLE001
            return
