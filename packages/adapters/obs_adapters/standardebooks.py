"""Standard Ebooks 连接器（OPDS Atom 目录，仅批量同步）。

数据源核查记录：docs/sources/standardebooks.md
说明：Standard Ebooks 的 OPDS/Atom feed 目前需要访问凭据（HTTP 401）。
连接器在未配置凭据时同步会得到明确错误，由健康检查标记为"需要认证"，
不会影响其他数据源；配置 `username_env`/`password_env` 后可正常同步。
"""

from __future__ import annotations

import base64
import xml.etree.ElementTree as ET

from obs_core.models import (
    AccessType,
    AdapterAccessPoint,
    AdapterManifest,
    AdapterRecord,
    Format,
    RateLimit,
    SourceKind,
    SyncBatch,
)
from obs_core.normalize import normalize_format, normalize_language, parse_year

from obs_adapters.base import AdapterError, BaseAdapter
from obs_adapters.util import strip_html

FEED_URL = "https://standardebooks.org/feeds/opds/all"

NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "dc": "http://purl.org/dc/terms/",
    "opds": "http://opds-spec.org/2010/catalog",
}

MANIFEST = AdapterManifest(
    id="standardebooks",
    name="Standard Ebooks",
    kind=SourceKind.PUBLIC_DOMAIN,
    description="Standard Ebooks 精校公共版权电子书（OPDS/Atom 批量同步，需 OPDS 访问凭据）。",
    homepage="https://standardebooks.org",
    languages=("en",),
    book_types=("public_domain", "ebook"),
    search_fields=(),
    supports_bulk_sync=True,
    supports_live_search=False,
    requires_auth=True,
    rate_limit=RateLimit(requests_per_minute=30, burst=2),
    metadata_license="public_domain",
    access_types=(AccessType.FREE_DOWNLOAD,),
    domains=("standardebooks.org",),
)


class StandardEbooksAdapter(BaseAdapter):
    manifest = MANIFEST

    @property
    def _feed_url(self) -> str:
        return str(self.config.option("opds_url", FEED_URL) or FEED_URL)

    def _headers(self) -> dict[str, str]:
        if not self.config.username:
            return {}
        token = base64.b64encode(f"{self.config.username}:{self.config.password or ''}".encode()).decode()
        return {"Authorization": f"Basic {token}"}

    def _map(self, entry: ET.Element) -> AdapterRecord | None:
        title = (entry.findtext("atom:title", default="", namespaces=NS) or "").strip()
        if not title:
            return None
        entry_id = (entry.findtext("atom:id", default="", namespaces=NS) or "").strip()
        slug = entry_id.rstrip("/").split("/ebooks/")[-1] if "/ebooks/" in entry_id else entry_id
        slug = slug or title

        authors = [
            (author.findtext("atom:name", default="", namespaces=NS) or "").strip()
            for author in entry.findall("atom:author", NS)
        ]
        authors = [a for a in authors if a]

        access_points: list[AdapterAccessPoint] = []
        formats: list[Format] = []
        cover_url: str | None = None
        for link in entry.findall("atom:link", NS):
            rel = link.get("rel") or ""
            mime = link.get("type") or ""
            href = link.get("href") or ""
            if not href:
                continue
            if rel in ("http://opds-spec.org/image", "http://opds-spec.org/image/thumbnail") or mime.startswith(
                "image/"
            ):
                cover_url = cover_url or href
                continue
            if rel.endswith("/acquisition") or rel in (
                "http://opds-spec.org/acquisition",
                "http://opds-spec.org/acquisition/open-access",
            ):
                fmt = normalize_format(mime) if mime else Format.UNKNOWN
                if fmt is Format.UNKNOWN:
                    fmt = normalize_format(href.rsplit(".", 1)[-1] if "." in href else "")
                if fmt is Format.UNKNOWN:
                    continue
                if fmt not in formats:
                    formats.append(fmt)
                access_points.append(
                    AdapterAccessPoint(
                        access_type=AccessType.FREE_DOWNLOAD,
                        url=href,
                        format=fmt,
                        requires_auth=False,
                        drm_free=True,
                    )
                )

        languages = [
            normalize_language(entry.findtext("dc:language", default="", namespaces=NS) or "en") or "en"
        ]
        issued = parse_year(
            entry.findtext("dc:issued", default="", namespaces=NS)
            or entry.findtext("atom:updated", default="", namespaces=NS)
        )
        subjects = [
            (subject.text or "").strip() for subject in entry.findall("dc:subject", NS) if subject.text
        ]
        summary = strip_html(entry.findtext("atom:summary", default="", namespaces=NS))

        if not access_points:
            # 没有获取链接的记录仅作为书目信息
            from obs_core.models import AccessType as _AT

            access_points.append(AdapterAccessPoint(access_type=_AT.METADATA_ONLY, url=entry_id or self._feed_url))

        return AdapterRecord(
            source_id=self.source_id,
            source_record_id=slug,
            title=title,
            authors=authors,
            language=languages[0],
            published_year=issued,
            subjects=subjects[:10],
            description=summary,
            cover_url=cover_url,
            formats=formats,
            access_points=access_points,
            metadata_license="public_domain",
            source_url=entry_id or None,
        )

    async def sync_metadata(self, cursor: str | None = None) -> SyncBatch:
        url = cursor or self._feed_url
        self._guard_url(url)
        try:
            text = await self._get_text(url, headers=self._headers())
        except AdapterError as exc:
            if exc.status_code == 401:
                raise AdapterError(
                    "standardebooks OPDS feed requires credentials (set username_env/password_env)",
                    self.source_id,
                    401,
                ) from exc
            raise
        try:
            root = ET.fromstring(text)
        except ET.ParseError as exc:
            raise AdapterError(f"invalid Atom XML: {exc}", self.source_id) from exc

        records: list[AdapterRecord] = []
        for entry in root.findall("atom:entry", NS):
            record = self._map(entry)
            if record is not None:
                records.append(record)

        next_url: str | None = None
        for link in root.findall("atom:link", NS):
            if link.get("rel") == "next" and link.get("href"):
                next_url = link.get("href")
                break

        return SyncBatch(records=records, next_cursor=next_url, done=next_url is None)


ADAPTER = StandardEbooksAdapter
