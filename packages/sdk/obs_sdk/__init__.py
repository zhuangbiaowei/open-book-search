"""OBS Connector SDK：编写一个连接器所需的全部公共接口。

最小示例：

```python
from obs_sdk import (
    AccessType, AdapterAccessPoint, AdapterManifest, AdapterQuery,
    AdapterRecord, AdapterSearchResult, BaseAdapter, Format, RateLimit, SourceKind,
)
```
"""

from obs_adapters.base import AdapterError, BaseAdapter, CircuitOpenError, NotSupportedError
from obs_adapters.config import SourceConfig, load_source_configs
from obs_adapters.resilience import (
    CircuitBreaker,
    InMemoryCircuitBreaker,
    RateLimiter,
    TokenBucketLimiter,
)
from obs_core.models import (
    AccessStatus,
    AccessType,
    AdapterAccessPoint,
    AdapterBook,
    AdapterEdition,
    AdapterManifest,
    AdapterQuery,
    AdapterRecord,
    AdapterSearchResult,
    AvailabilityResult,
    Format,
    RateLimit,
    SourceKind,
    SyncBatch,
)

from obs_sdk.registry import (
    RegistryError,
    load_registry,
    registry_entries,
    verify_registry,
)
from obs_sdk.scaffold import connector_files, create_connector, load_adapter_module
from obs_sdk.testing import (
    manifest_issues,
    record_contract_issues,
    validate_adapter,
)

__version__ = "0.1.0"

__all__ = [
    "AccessStatus",
    "AccessType",
    "AdapterAccessPoint",
    "AdapterBook",
    "AdapterEdition",
    "AdapterError",
    "AdapterManifest",
    "AdapterQuery",
    "AdapterRecord",
    "AdapterSearchResult",
    "AvailabilityResult",
    "BaseAdapter",
    "CircuitBreaker",
    "CircuitOpenError",
    "Format",
    "InMemoryCircuitBreaker",
    "NotSupportedError",
    "RateLimit",
    "RateLimiter",
    "SourceConfig",
    "SourceKind",
    "SyncBatch",
    "TokenBucketLimiter",
    "connector_files",
    "create_connector",
    "load_adapter_module",
    "load_source_configs",
    "load_registry",
    "registry_entries",
    "verify_registry",
    "RegistryError",
    "manifest_issues",
    "record_contract_issues",
    "validate_adapter",
]
