"""OAI-PMH 通用连接器基类（用于 DOAB / OAPEN 等开放获取学术书目）。

这些数据源不提供（或不允许）实时搜索，采用 `sync_metadata` 增量同步到本地索引，
对应产品规划第五章"允许批量获取元数据的数据源优先构建本地索引"。
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import urlparse

from obs_core.models import (
    AccessType,
    AdapterAccessPoint,
    AdapterRecord,
    Format,
    SyncBatch,
)
from obs_core.normalize import (
    normalize_doi,
    normalize_format,
    normalize_isbn,
    normalize_language,
    parse_year,
)

from obs_adapters.base import AdapterError, BaseAdapter
from obs_adapters.util import first, strip_html

NS = {
    "oai": "http://www.openarchives.org/OAI/2.0/",
    "oai_dc": "http://www.openarchives.org/OAI/2.0/oai_dc/",
    "dc": "http://purl.org/dc/elements/1.1/",
}


class OAIAdapter(BaseAdapter):
    """OAI-PMH ListRecords → AdapterRecord。

    子类需定义：
    - manifest
    - default_endpoint（OAI-PMH 端点）
    - assume_open_access（数据源本身是否为纯开放获取目录）
    - default_metadata_license
    """

    default_endpoint: str = ""
    metadata_prefix: str = "oai_dc"
    set_spec: str | None = None
    assume_open_access: bool = False
    default_metadata_license: str = "unknown"

    @property
    def _endpoint(self) -> str:
        return (self.config.base_url or self.default_endpoint).rstrip("/")

    @staticmethod
    def _format_from_url(url: str) -> Format:
        path = urlparse(url).path.lower()
        suffix = path.rsplit(".", 1)[-1] if "." in path else ""
        if suffix in {"pdf", "epub", "mobi", "txt", "html"}:
            return normalize_format(suffix)
        return Format.UNKNOWN

    def map_dc(self, oai_id: str, fields: dict[str, list[str]]) -> AdapterRecord | None:
        titles = fields.get("title") or []
        if not titles or not oai_id:
            return None
        title = titles[0].strip()
        if not title:
            return None

        isbn10: str | None = None
        isbn13: str | None = None
        doi: str | None = None
        urls: list[str] = []
        for ident in fields.get("identifier") or []:
            lowered = ident.lower()
            if lowered.startswith("http"):
                urls.append(ident)
                doi = doi or normalize_doi(ident)
                continue
            if "doi" in lowered:
                doi = doi or normalize_doi(ident)
                continue
            if "isbn" in lowered or ident.replace("-", "").isdigit():
                cand10, cand13 = normalize_isbn(ident)
                isbn13 = isbn13 or cand13
                isbn10 = isbn10 or cand10

        rights = "; ".join(fields.get("rights") or []) or self.default_metadata_license
        landing = next(
            (u for u in urls if not self._format_from_url(u) is not Format.UNKNOWN),
            urls[0] if urls else None,
        )

        access_points: list[AdapterAccessPoint] = []
        access_type = AccessType.FREE_DOWNLOAD if self.assume_open_access else AccessType.UNKNOWN_ENTITLEMENT
        if landing:
            access_points.append(AdapterAccessPoint(access_type=access_type, url=landing))
        for url in urls:
            fmt = self._format_from_url(url)
            if fmt is Format.UNKNOWN or url == landing:
                continue
            access_points.append(
                AdapterAccessPoint(access_type=access_type, url=url, format=fmt, drm_free=True)
            )

        formats: list[Format] = []
        for point in access_points:
            point_format = point.format
            if point_format is not Format.UNKNOWN:
                formats.append(point_format)
        description = strip_html(first(fields.get("description")))
        return AdapterRecord(
            source_id=self.source_id,
            source_record_id=oai_id,
            title=title,
            authors=list(fields.get("creator") or []),
            translators=[],
            language=normalize_language(first(fields.get("language"))) if fields.get("language") else None,
            publisher=str(first(fields.get("publisher")) or "") or None,
            published_year=parse_year(first(fields.get("date"))),
            isbn10=isbn10,
            isbn13=isbn13,
            doi=doi,
            subjects=(fields.get("subject") or [])[:10],
            description=description,
            formats=formats,
            access_points=access_points,
            metadata_license=rights,
            source_url=landing,
            extra={"contributors": fields.get("contributor") or [], "rights": rights},
        )

    async def sync_metadata(self, cursor: str | None = None) -> SyncBatch:
        params: dict[str, Any] = {"verb": "ListRecords"}
        if cursor:
            params["resumptionToken"] = cursor
        else:
            params["metadataPrefix"] = self.metadata_prefix
            set_spec = self.config.option("set_spec", self.set_spec)
            if set_spec:
                params["set"] = set_spec
        text = await self._get_text(self._endpoint, params=params)
        try:
            root = ET.fromstring(text)
        except ET.ParseError as exc:
            raise AdapterError(f"invalid OAI XML: {exc}", self.source_id) from exc
        error = root.find("oai:error", NS)
        if error is not None:
            raise AdapterError(f"OAI error: {(error.text or '').strip()}", self.source_id)

        records: list[AdapterRecord] = []
        for record_el in root.findall(".//oai:record", NS):
            header = record_el.find("oai:header", NS)
            metadata = record_el.find("oai:metadata", NS)
            if header is None or metadata is None or header.get("status") == "deleted":
                continue
            oai_id = (header.findtext("oai:identifier", default="", namespaces=NS) or "").strip()
            dc_el = metadata.find("oai_dc:dc", NS)
            if dc_el is None:
                continue
            fields: dict[str, list[str]] = {}
            for child in list(dc_el):
                tag = child.tag.split("}")[-1].lower()
                if child.text and child.text.strip():
                    fields.setdefault(tag, []).append(child.text.strip())
            record = self.map_dc(oai_id, fields)
            if record is not None:
                records.append(record)

        token_el = root.find(".//oai:resumptionToken", NS)
        token = (token_el.text or "").strip() if token_el is not None else ""
        return SyncBatch(records=records, next_cursor=token or None, done=not token)
