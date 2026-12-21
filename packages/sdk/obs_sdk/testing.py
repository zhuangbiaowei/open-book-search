"""连接器契约校验：manifest 合法性与返回记录合规性（`obs connector lint/test` 使用）。"""

from __future__ import annotations

import re
from typing import Any

from obs_core.models import (
    AccessType,
    AdapterManifest,
    AdapterRecord,
    SourceKind,
)
from obs_core.normalize import normalize_isbn

_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,48}$")
_ALLOWED_SEARCH_FIELDS = {"keyword", "title", "author", "isbn", "doi", "publisher", "year", "language"}


def manifest_issues(manifest: AdapterManifest) -> list[str]:
    issues: list[str] = []
    if not _ID_RE.match(manifest.id):
        issues.append("manifest.id 必须为小写字母/数字/下划线（2-49 位，字母开头）")
    if not manifest.name.strip():
        issues.append("manifest.name 不能为空")
    if not manifest.description.strip():
        issues.append("manifest.description 不能为空")
    if not manifest.homepage.startswith(("http://", "https://")):
        issues.append("manifest.homepage 必须是 http(s) URL")
    if not manifest.domains:
        issues.append("manifest.domains 不能为空（最小必要域名白名单）")
    for domain in manifest.domains:
        lowered = domain.lower()
        if lowered.startswith(("http://", "https://", "*")):
            issues.append(f"manifest.domains 只写主机名（不带协议/通配符）：{domain}")
        if "/" in lowered:
            issues.append(f"manifest.domains 不应包含路径：{domain}")
    if not manifest.languages:
        issues.append("manifest.languages 不能为空")
    for field in manifest.search_fields:
        if field not in _ALLOWED_SEARCH_FIELDS:
            issues.append(f"manifest.search_fields 含未知字段：{field}")
    if manifest.supports_live_search and not manifest.search_fields:
        issues.append("声明 supports_live_search=True 时必须声明 search_fields")
    if not manifest.supports_live_search and not manifest.supports_bulk_sync:
        issues.append("连接器至少需要支持实时搜索（supports_live_search）或批量同步（supports_bulk_sync）之一")
    if manifest.rate_limit.requests_per_minute <= 0:
        issues.append("manifest.rate_limit.requests_per_minute 必须 > 0")
    if not manifest.metadata_license.strip():
        issues.append("manifest.metadata_license 不能为空（必须真实标注许可）")
    if not manifest.access_types:
        issues.append("manifest.access_types 不能为空")
    for access_type in manifest.access_types:
        if access_type not in set(AccessType):
            issues.append(f"manifest.access_types 含未知获取方式：{access_type}")
    if not isinstance(manifest.kind, SourceKind):
        issues.append("manifest.kind 必须是 SourceKind 枚举值")
    return issues


def record_contract_issues(record: AdapterRecord, manifest: AdapterManifest) -> list[str]:
    """校验单条 AdapterRecord 是否符合 manifest 声明与产品规则。"""
    issues: list[str] = []
    if not record.title or not record.title.strip():
        issues.append("record.title 不能为空")
    if record.source_id != manifest.id:
        issues.append(f"record.source_id={record.source_id!r} 与 manifest.id={manifest.id!r} 不一致")
    if not record.source_record_id:
        issues.append("record.source_record_id 不能为空")
    declared = set(manifest.access_types)
    for point in record.access_points:
        if point.access_type not in declared:
            issues.append(
                f"access_type={point.access_type.value} 未在 manifest.access_types 中声明"
            )
        if not point.url.startswith(("http://", "https://")):
            issues.append(f"access_point.url 必须是 http(s) URL：{point.url!r}")
        if point.price is not None and point.price < 0:
            issues.append("access_point.price 不能为负")
    if record.isbn13:
        _, isbn13 = normalize_isbn(record.isbn13)
        if not isbn13:
            issues.append(f"isbn13 校验位无效：{record.isbn13}")
    if record.isbn10:
        isbn10, _ = normalize_isbn(record.isbn10)
        if not isbn10:
            issues.append(f"isbn10 校验位无效：{record.isbn10}")
    if record.source_url and not record.source_url.startswith(("http://", "https://")):
        issues.append("record.source_url 必须是 http(s) URL")
    if not record.metadata_license:
        issues.append("record.metadata_license 不能为空（须与 docs/sources/<id>.md 一致）")
    return issues


def validate_adapter(adapter: Any) -> dict[str, Any]:
    """校验连接器实例：manifest 合法性 + 类/实例一致性 + 能力声明与覆写一致性。"""
    from obs_adapters.base import BaseAdapter

    manifest: AdapterManifest = adapter.manifest
    issues = manifest_issues(manifest)
    if getattr(adapter, "source_id", None) != manifest.id:
        issues.append("adapter.source_id 必须等于 manifest.id")
    adapter_cls = type(adapter)
    if manifest.supports_live_search and adapter_cls.search is BaseAdapter.search:
        issues.append("声明 supports_live_search=True 但未实现 search()")
    if not manifest.supports_live_search and adapter_cls.search is not BaseAdapter.search:
        issues.append("manifest 未声明 supports_live_search，但子类覆写了 search()")
    if manifest.supports_bulk_sync and adapter_cls.sync_metadata is BaseAdapter.sync_metadata:
        issues.append("声明 supports_bulk_sync=True 但未实现 sync_metadata()")
    if not manifest.supports_bulk_sync and adapter_cls.sync_metadata is not BaseAdapter.sync_metadata:
        issues.append("manifest 未声明 supports_bulk_sync，但子类覆写了 sync_metadata()")
    return {
        "ok": not issues,
        "id": manifest.id,
        "issues": issues,
        "manifest": manifest,
    }
