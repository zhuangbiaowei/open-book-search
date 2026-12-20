"""DOAB（Directory of Open Access Books）连接器：OAI-PMH 批量同步。

数据源核查记录：docs/sources/doab.md
"""

from __future__ import annotations

from obs_core.models import AccessType, AdapterManifest, RateLimit, SourceKind

from obs_adapters.oai_common import OAIAdapter

MANIFEST = AdapterManifest(
    id="doab",
    name="DOAB",
    kind=SourceKind.OPEN_ACCESS,
    description="Directory of Open Access Books 开放获取学术图书目录（OAI-PMH 批量同步）。",
    homepage="https://www.doabooks.org",
    languages=("en", "de", "fr", "es", "it", "nl", "pt", "pl", "zh", "ja", "ar", "ru"),
    book_types=("academic", "open_access"),
    search_fields=(),
    supports_bulk_sync=True,
    supports_live_search=False,
    requires_auth=False,
    rate_limit=RateLimit(requests_per_minute=20, burst=2),
    metadata_license="cc_by_or_item_rights",
    access_types=(AccessType.FREE_DOWNLOAD,),
    domains=("doabooks.org", "directory.doabooks.org"),
)


class DOABAdapter(OAIAdapter):
    manifest = MANIFEST
    default_endpoint = "https://directory.doabooks.org/oai/request"
    set_spec = None
    assume_open_access = True
    default_metadata_license = "cc_by_or_item_rights"


ADAPTER = DOABAdapter
