"""OBS 领域核心包。

约束：本包不依赖 FastAPI / SQLAlchemy / httpx，可独立测试。
"""

from obs_core.models import (
    AccessPoint,
    AccessStatus,
    AccessType,
    AdapterAccessPoint,
    AdapterBook,
    AdapterEdition,
    AdapterManifest,
    AdapterRecord,
    AdapterSearchResult,
    AvailabilityResult,
    Edition,
    Format,
    ParsedQuery,
    Query,
    SearchPlan,
    SourceKind,
    SyncBatch,
    Work,
)
from obs_core.ulid import new_ulid

__all__ = [
    "AccessPoint",
    "AccessStatus",
    "AccessType",
    "AdapterAccessPoint",
    "AdapterBook",
    "AdapterEdition",
    "AdapterManifest",
    "AdapterRecord",
    "AdapterSearchResult",
    "AvailabilityResult",
    "Edition",
    "Format",
    "ParsedQuery",
    "Query",
    "SearchPlan",
    "SourceKind",
    "SyncBatch",
    "Work",
    "new_ulid",
]
