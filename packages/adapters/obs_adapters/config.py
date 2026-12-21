"""数据源配置加载：config/sources.yaml + 环境变量。

格式：

```yaml
sources:
  gutenberg:
    enabled: true
    timeout_ms: 3000
    rate_limit_rpm: 60
    options: {}
  standardebooks:
    enabled: true
    opds_url: https://standardebooks.org/feeds/opds/all
    username_env: OBS_STANDARDEBOOKS_USER
    password_env: OBS_STANDARDEBOOKS_PASS
```
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass
class SourceConfig:
    source_id: str
    enabled: bool = True
    base_url: str | None = None
    api_key: str | None = None
    username: str | None = None
    password: str | None = None
    rate_limit_rpm: int | None = None
    burst: int | None = None
    timeout_ms: int | None = None
    options: dict[str, Any] = field(default_factory=dict)

    def option(self, key: str, default: Any = None) -> Any:
        return self.options.get(key, default)


def _resolve_secret(entry: Mapping[str, Any], key: str, env: Mapping[str, str]) -> str | None:
    env_name = entry.get(f"{key}_env")
    if env_name:
        return env.get(str(env_name)) or None
    value = entry.get(key)
    return str(value) if value else None


def load_source_configs(
    path: str | Path,
    env: Mapping[str, str] | None = None,
) -> dict[str, SourceConfig]:
    """读取 sources.yaml，返回 source_id → SourceConfig。文件缺失时返回空表（使用默认值）。"""
    environ = env if env is not None else os.environ
    file_path = Path(path)
    if not file_path.exists():
        return {}
    with file_path.open("r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    sources = data.get("sources") or {}
    result: dict[str, SourceConfig] = {}
    for source_id, entry in sources.items():
        if not isinstance(entry, Mapping):
            entry = {}
        options = dict(entry.get("options") or {})
        # 把连接器专属字段（非标准键）收进 options
        known = {
            "enabled",
            "base_url",
            "api_key",
            "api_key_env",
            "username",
            "username_env",
            "password",
            "password_env",
            "rate_limit_rpm",
            "burst",
            "timeout_ms",
            "options",
        }
        for key, value in entry.items():
            if key not in known:
                options[key] = value
        result[source_id] = SourceConfig(
            source_id=source_id,
            enabled=bool(entry.get("enabled", True)),
            base_url=entry.get("base_url"),
            api_key=_resolve_secret(entry, "api_key", environ),
            username=_resolve_secret(entry, "username", environ),
            password=_resolve_secret(entry, "password", environ),
            rate_limit_rpm=int(entry["rate_limit_rpm"]) if entry.get("rate_limit_rpm") else None,
            burst=int(entry["burst"]) if entry.get("burst") else None,
            timeout_ms=int(entry["timeout_ms"]) if entry.get("timeout_ms") else None,
            options=options,
        )
    return result


def set_source_enabled(path: str | Path, source_id: str, enabled: bool) -> None:
    """在 sources.yaml 中持久化某个数据源的 enabled 开关（注意：会重写文件，注释不保留）。"""
    file_path = Path(path)
    data: dict[str, Any] = {}
    if file_path.exists():
        with file_path.open("r", encoding="utf-8") as handle:
            loaded = yaml.safe_load(handle)
        if isinstance(loaded, dict):
            data = loaded
    sources = data.get("sources")
    if not isinstance(sources, dict):
        sources = {}
        data["sources"] = sources
    entry = sources.get(source_id)
    if not isinstance(entry, dict):
        entry = {}
        sources[source_id] = entry
    entry["enabled"] = bool(enabled)
    header = "# 更新：obs sources enable/disable（程序化写回，原有注释不保留）\n"
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(
        header + yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
