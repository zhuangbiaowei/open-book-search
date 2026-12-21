"""图书译名/别名表与作者别名表（config/aliases.yaml）。

结构：

```yaml
titles:
  - canonical: "On Liberty"
    aliases: ["论自由", "群己权界论"]
authors:
  - canonical: "钱穆"
    aliases: ["錢穆", "Mu Qian", "Ch'ien Mu"]
```

用途：
- 查询扩展（QueryPlanner → ParsedQuery.title_variants）：`论自由` 可检索/匹配 `On Liberty`；
- 归并（EntityResolver）：标题/作者别名命中视为同一著作/作者；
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
        return self.titles.expand(text)

    def expand_author(self, text: str | None) -> list[str]:
        return self.authors.expand(text)

    def same_title(self, left: str | None, right: str | None) -> bool:
        return self.titles.same_group(left, right)

    def same_author(self, left: str | None, right: str | None) -> bool:
        return self.authors.same_group(left, right)


EMPTY_ALIASES = AliasTable()


def load_alias_table(path: str | Path) -> AliasTable:
    return AliasTable.from_yaml(path)
