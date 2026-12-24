"""图书译名/别名表与作者别名表（config/aliases.yaml）。

结构：

```yaml
titles:
  - canonical: "On Liberty"
    aliases: ["论自由", "群己权界论"]
related_titles:
  - canonical: "Sherlock Holmes"
    aliases: ["福尔摩斯", "The Adventures of Sherlock Holmes", "The Return of Sherlock Holmes"]
authors:
  - canonical: "钱穆"
    aliases: ["錢穆", "Mu Qian", "Ch'ien Mu"]
```

用途：
- 查询扩展（QueryPlanner → ParsedQuery.title_variants）：`论自由` 可检索/匹配 `On Liberty`，
  同时也会展开 `related_titles`（同系列不同作品）用于召回；
- 归并（EntityResolver）：仅使用 `titles` / `authors`（同一著作/同一作者的不同译名），
  绝不使用 `related_titles`，避免把同系列的不同作品合并为同一 Work；
- 排序与相关性门控（Ranker）：查询变体与候选标题逐一比较。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from obs_core.normalize import normalize_author, normalize_text


def _title_norm(value: str) -> str:
    return normalize_text(value)


def _author_norm(value: str) -> str:
    return normalize_author(value)


@dataclass
class AliasIndex:
    normalize: Callable[[str], str]
    groups: list[list[str]] = field(default_factory=list)
    _by_key: dict[str, int] = field(default_factory=dict, repr=False)

    def add_group(self, canonical: str, aliases: list[str] | None = None) -> None:
        names = [canonical, *(aliases or [])]
        names = [str(name).strip() for name in names if str(name).strip()]
        if not names:
            return
        existing_gid = None
        for name in names:
            key = self.normalize(name)
            if key in self._by_key:
                existing_gid = self._by_key[key]
                break
        if existing_gid is None:
            existing_gid = len(self.groups)
            self.groups.append([])
        group = self.groups[existing_gid]
        for name in names:
            if name not in group:
                group.append(name)
            key = self.normalize(name)
            if key:
                self._by_key[key] = existing_gid

    def expand(self, text: str | None) -> list[str]:
        """返回 [原文本, 同组的所有别名]（按归一化去重）。"""
        if not text:
            return []
        result = [text]
        seen = {self.normalize(text)}
        gid = self._by_key.get(self.normalize(text))
        if gid is not None:
            for name in self.groups[gid]:
                key = self.normalize(name)
                if key and key not in seen:
                    seen.add(key)
                    result.append(name)
        return result

    def same_group(self, left: str | None, right: str | None) -> bool:
        if not left or not right:
            return False
        left_key = self.normalize(left)
        right_key = self.normalize(right)
        if not left_key or not right_key:
            return False
        if left_key == right_key:
            return True
        gid = self._by_key.get(left_key)
        return gid is not None and self._by_key.get(right_key) == gid


@dataclass
class AliasTable:
    titles: AliasIndex = field(default_factory=lambda: AliasIndex(normalize=_title_norm))
    authors: AliasIndex = field(default_factory=lambda: AliasIndex(normalize=_author_norm))
    # 相关作品（同系列不同作品）：只用于搜索召回，不参与作品身份/归并判定。
    related_titles: AliasIndex = field(default_factory=lambda: AliasIndex(normalize=_title_norm))

    @classmethod
    def from_dict(cls, data: dict | None) -> AliasTable:
        table = cls()
        data = data or {}
        for entry in data.get("titles") or []:
            if isinstance(entry, dict) and entry.get("canonical"):
                table.titles.add_group(str(entry["canonical"]), list(entry.get("aliases") or []))
        for entry in data.get("authors") or []:
            if isinstance(entry, dict) and entry.get("canonical"):
                table.authors.add_group(str(entry["canonical"]), list(entry.get("aliases") or []))
        for entry in data.get("related_titles") or []:
            if isinstance(entry, dict) and entry.get("canonical"):
                table.related_titles.add_group(
                    str(entry["canonical"]), list(entry.get("aliases") or [])
                )
        return table

    @classmethod
    def from_yaml(cls, path: str | Path) -> AliasTable:
        file_path = Path(path)
        if not file_path.exists():
            return cls()
        with file_path.open("r", encoding="utf-8") as handle:
            data = yaml.safe_load(handle) or {}
        return cls.from_dict(data if isinstance(data, dict) else {})

    def expand_title(self, text: str | None) -> list[str]:
        """搜索召回用的标题展开：同一作品译名 + 同系列相关作品（related_titles）。"""
        variants = self.titles.expand(text)
        seen = {self.titles.normalize(value) for value in variants}
        for variant in self.related_titles.expand(text):
            key = self.related_titles.normalize(variant)
            if key and key not in seen:
                seen.add(key)
                variants.append(variant)
        return variants

    def expand_title_identity(self, text: str | None) -> list[str]:
        """作品身份/归并用的标题展开：仅同一作品的不同译名，不含同系列相关作品。"""
        return self.titles.expand(text)

    def expand_author(self, text: str | None) -> list[str]:
        return self.authors.expand(text)

    def same_title(self, left: str | None, right: str | None) -> bool:
        """是否同一作品（仅标题别名组；related_titles 不算同一作品）。"""
        return self.titles.same_group(left, right)

    def same_author(self, left: str | None, right: str | None) -> bool:
        return self.authors.same_group(left, right)


EMPTY_ALIASES = AliasTable()


def load_alias_table(path: str | Path) -> AliasTable:
    return AliasTable.from_yaml(path)
