"""连接器注册表：发现内置连接器（及 entry point 第三方连接器），按配置启停。"""

from __future__ import annotations

import importlib
import importlib.metadata
from collections.abc import Iterable
from typing import Any

from obs_core.models import AdapterManifest

from obs_adapters.base import BaseAdapter
from obs_adapters.config import SourceConfig

BUILTIN_MODULES: tuple[str, ...] = (
    "gutenberg",
    "openlibrary",
    "internetarchive",
    "googlebooks",
    "doab",
    "oapen",
    "standardebooks",
    "shuge",
    "swarmholler",
    "manycopies",
    "sybil_library",
    "verified_links",
)

ENTRY_POINT_GROUP = "obs.adapters"


class AdapterRegistry:
    def __init__(self) -> None:
        self._adapters: dict[str, BaseAdapter] = {}

    def register(self, adapter: BaseAdapter) -> None:
        manifest = adapter.manifest
        if not manifest.id:
            raise ValueError("adapter manifest.id must not be empty")
        if manifest.id in self._adapters:
            raise ValueError(f"duplicate adapter id: {manifest.id}")
        if manifest.supports_live_search and not manifest.search_fields:
            raise ValueError(f"adapter {manifest.id} claims live search but declares no search_fields")
        self._adapters[manifest.id] = adapter

    def get(self, source_id: str) -> BaseAdapter | None:
        return self._adapters.get(source_id)

    def all(self) -> list[BaseAdapter]:
        return list(self._adapters.values())

    def enabled(self) -> list[BaseAdapter]:
        return [adapter for adapter in self._adapters.values() if adapter.config.enabled]

    def live(self) -> list[BaseAdapter]:
        return [adapter for adapter in self.enabled() if adapter.manifest.supports_live_search]

    def manifests(self) -> list[AdapterManifest]:
        return [adapter.manifest for adapter in self._adapters.values()]

    def manifest_map(self) -> dict[str, AdapterManifest]:
        return {adapter.manifest.id: adapter.manifest for adapter in self._adapters.values()}

    def enabled_manifests(self) -> list[AdapterManifest]:
        return [adapter.manifest for adapter in self.enabled()]

    async def aclose(self) -> None:
        for adapter in self._adapters.values():
            await adapter.aclose()


def _build_adapter(
    adapter_cls: type[BaseAdapter],
    configs: dict[str, SourceConfig],
    *,
    client: Any = None,
    limiter: Any = None,
    breaker: Any = None,
) -> BaseAdapter:
    source_id = adapter_cls.manifest.id
    config = configs.get(source_id, SourceConfig(source_id=source_id, enabled=True))
    adapter = adapter_cls(config, client=client, limiter=limiter, breaker=breaker)
    if limiter is not None and hasattr(limiter, "configure"):
        limiter.configure(
            source_id,
            config.rate_limit_rpm or adapter.manifest.rate_limit.requests_per_minute,
            config.burst or adapter.manifest.rate_limit.burst,
        )
    return adapter


def load_builtin_adapters(
    configs: dict[str, SourceConfig] | None = None,
    *,
    client: Any = None,
    limiter: Any = None,
    breaker: Any = None,
    include_modules: Iterable[str] = BUILTIN_MODULES,
) -> AdapterRegistry:
    registry = AdapterRegistry()
    configs = configs or {}
    for module_name in include_modules:
        module = importlib.import_module(f"obs_adapters.{module_name}")
        adapter_cls = module.ADAPTER
        registry.register(
            _build_adapter(adapter_cls, configs, client=client, limiter=limiter, breaker=breaker)
        )
    return registry


def load_entry_point_adapters(
    registry: AdapterRegistry,
    configs: dict[str, SourceConfig] | None = None,
    *,
    client: Any = None,
    limiter: Any = None,
    breaker: Any = None,
) -> None:
    """发现通过 entry point（组 `obs.adapters`）安装的第三方连接器。"""
    configs = configs or {}
    entry_points = importlib.metadata.entry_points(group=ENTRY_POINT_GROUP)
    for entry_point in entry_points:
        adapter_cls = entry_point.load()
        if not isinstance(adapter_cls, type) or not issubclass(adapter_cls, BaseAdapter):
            continue
        if registry.get(adapter_cls.manifest.id) is not None:
            continue
        registry.register(_build_adapter(adapter_cls, configs, client=client, limiter=limiter, breaker=breaker))
