"""Connector Registry：连接器索引仓库（registry/index.json）的加载与校验。

规格见 docs/connector-registry.md。要点：
- 每个条目声明 id / 版本 / 来源 / 维护者 / 许可 / 审核状态；内置连接器 origin=builtin；
- 审核通过的条目才可被 `obs connector install` 与 `obs connector list --registry-approved` 采纳；
- 校验时对已安装的内置连接器核对 manifest 版本、类型、元数据许可与访问类型声明，防止索引与实现漂移。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,48}$")
_ORIGINS = {"builtin", "pypi", "git", "local"}
_REVIEW_STATUS = {"approved", "pending", "rejected"}
_CHECKSUM_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_REQUIRED_FIELDS = (
    "id",
    "name",
    "version",
    "kind",
    "description",
    "origin",
    "license",
    "metadata_license",
    "review",
)


class RegistryError(ValueError):
    pass


def load_registry(path: str | Path) -> dict[str, Any]:
    file_path = Path(path)
    if not file_path.exists():
        raise RegistryError(f"registry 文件不存在：{file_path}")
    try:
        data = json.loads(file_path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise RegistryError(f"registry JSON 解析失败：{exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("connectors"), list):
        raise RegistryError("registry 格式错误：需要包含 connectors 数组")
    if data.get("schema_version") != 1:
        raise RegistryError(f"不支持的 registry schema_version：{data.get('schema_version')}")
    return data


def _entry_issues(entry: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    for field in _REQUIRED_FIELDS:
        if not entry.get(field):
            issues.append(f"缺少必填字段：{field}")
    connector_id = str(entry.get("id") or "")
    if connector_id and not _ID_RE.match(connector_id):
        issues.append(f"id 不合法：{connector_id}")
    origin = entry.get("origin")
    if origin and origin not in _ORIGINS:
        issues.append(f"origin 不合法：{origin}")
    review_raw = entry.get("review")
    review: dict[str, Any] = review_raw if isinstance(review_raw, dict) else {}
    status = review.get("status")
    if status not in _REVIEW_STATUS:
        issues.append(f"review.status 不合法：{status}")
    if status == "approved" and not review.get("reviewed_at"):
        issues.append("审核通过的条目必须包含 review.reviewed_at")
    if origin in {"pypi", "git"} and not entry.get("checksum"):
        issues.append("非内置来源（pypi/git）必须提供 checksum（sha256:...）")
    checksum = entry.get("checksum")
    if checksum and not _CHECKSUM_RE.match(str(checksum)):
        issues.append("checksum 格式应为 sha256:<64位十六进制>")
    if origin == "git" and not entry.get("repository"):
        issues.append("origin=git 的条目必须提供 repository")
    return issues


def verify_registry(
    registry: dict[str, Any], manifests: dict[str, Any] | None = None
) -> dict[str, Any]:
    """校验 registry 条目，并与已安装连接器 manifest 核对（若提供 manifests）。"""
    manifests = manifests or {}
    issues: list[dict[str, str]] = []
    entries = registry.get("connectors") or []
    seen_ids: set[str] = set()
    approved = 0
    for entry in entries:
        if not isinstance(entry, dict):
            issues.append({"id": "?", "issue": "条目必须是对象"})
            continue
        connector_id = str(entry.get("id") or "?")
        entry_issues = _entry_issues(entry)
        if connector_id in seen_ids:
            entry_issues.append("id 重复")
        seen_ids.add(connector_id)
        review_raw = entry.get("review")
        review: dict[str, Any] = review_raw if isinstance(review_raw, dict) else {}
        if review.get("status") == "approved":
            approved += 1
        manifest = manifests.get(connector_id)
        if manifest is not None:
            checks = {
                "version": manifest.version,
                "kind": manifest.kind.value,
                "metadata_license": manifest.metadata_license,
            }
            for field, actual in checks.items():
                expected = entry.get(field)
                if expected and str(expected) != str(actual):
                    entry_issues.append(f"与已安装 manifest 不一致：{field} 预期 {expected} 实际 {actual}")
            declared_access = sorted(a.value for a in manifest.access_types)
            entry_access = entry.get("access_types")
            if entry_access and sorted(entry_access) != declared_access:
                entry_issues.append(
                    f"与已安装 manifest 不一致：access_types 预期 {entry_access} 实际 {declared_access}"
                )
        for issue in entry_issues:
            issues.append({"id": connector_id, "issue": issue})
    return {
        "ok": not issues,
        "entries": len(entries),
        "approved": approved,
        "issues": issues,
    }


def registry_entries(registry: dict[str, Any], *, status: str | None = None) -> list[dict[str, Any]]:
    entries = [e for e in registry.get("connectors") or [] if isinstance(e, dict)]
    if status:
        entries = [
            e for e in entries if isinstance(e.get("review"), dict) and e["review"].get("status") == status
        ]
    return entries
