"""查询缓存：Redis 优先，不可用时回退进程内缓存（不阻塞主流程）。"""

from __future__ import annotations

import json
import time
from typing import Any, Protocol


class QueryCache(Protocol):
    async def get(self, key: str) -> Any | None: ...

    async def set(self, key: str, value: Any, ttl_seconds: int) -> None: ...


class InMemoryCache:
    def __init__(self, max_entries: int = 512) -> None:
        self._store: dict[str, tuple[float, Any]] = {}
        self._max_entries = max_entries

    async def get(self, key: str) -> Any | None:
        entry = self._store.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if expires_at < time.monotonic():
            self._store.pop(key, None)
            return None
        return value

    async def set(self, key: str, value: Any, ttl_seconds: int) -> None:
        if len(self._store) >= self._max_entries:
            # 简单淘汰：移除最早过期的 25%
            now = time.monotonic()
            for stale_key in [k for k, (exp, _) in self._store.items() if exp < now][:32]:
                self._store.pop(stale_key, None)
            if len(self._store) >= self._max_entries:
                self._store.pop(next(iter(self._store)), None)
        self._store[key] = (time.monotonic() + ttl_seconds, value)


class RedisCache:
    def __init__(self, redis_client: Any, prefix: str = "obs:cache:") -> None:
        self._redis = redis_client
        self._prefix = prefix

    async def get(self, key: str) -> Any | None:
        try:
            raw = await self._redis.get(self._prefix + key)
        except Exception:  # noqa: BLE001 - 缓存失败降级为未命中
            return None
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            return None

    async def set(self, key: str, value: Any, ttl_seconds: int) -> None:
        try:
            payload = json.dumps(value, ensure_ascii=False, default=str)
            await self._redis.set(self._prefix + key, payload, ex=max(1, ttl_seconds))
        except Exception:  # noqa: BLE001
            return
