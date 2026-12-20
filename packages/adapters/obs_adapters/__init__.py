"""OBS 数据源连接器包。"""

from obs_adapters.base import AdapterError, BaseAdapter, CircuitOpenError, NotSupportedError
from obs_adapters.config import SourceConfig, load_source_configs
from obs_adapters.registry import (
    AdapterRegistry,
    load_builtin_adapters,
    load_entry_point_adapters,
)

__all__ = [
    "AdapterError",
    "AdapterRegistry",
    "BaseAdapter",
    "CircuitOpenError",
    "NotSupportedError",
    "SourceConfig",
    "load_builtin_adapters",
    "load_entry_point_adapters",
    "load_source_configs",
]
