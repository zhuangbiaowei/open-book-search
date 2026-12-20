"""OAPEN Library 连接器：OAI-PMH 批量同步。

数据源核查记录：docs/sources/oapen.md
"""

from __future__ import annotations

from obs_core.models import AccessType, AdapterManifest, RateLimit, SourceKind

from obs_adapters.oai_common import OAIAdapter

MANIFEST = AdapterManifest(
    id="oapen",
    name="OAPEN Library",
    kind=SourceKind.OPEN_ACCESS,
    description="OAPEN 开放获取学术图书库（OAI-PMH 批量同步）。",
    homepage="https://www.oapen.org",
    languages=("en", "de", "fr", "es", "it", "nl", "pt", "pl", "zh", "ja", "ar", "ru"),
    book_types=("academic", "open_access"),
    search_fields=(),
    supports_bulk_sync=True,
    supports_live_search=False,
    requires_auth=False,
    rate_limit=RateLimit(requests_per_minute=20, burst=2),
    metadata_license="cc_by_or_item_rights",
    access_types=(AccessType.FREE_DOWNLOAD,),
    domains=("oapen.org", "library.oapen.org"),
)


class OapenAdapter(OAIAdapter):
    manifest = MANIFEST
    default_endpoint = "https://library.oapen.org/oai/request"
    set_spec = None
    assume_open_access = True
    default_metadata_license = "cc_by_or_item_rights"


ADAPTER = OapenAdapter
