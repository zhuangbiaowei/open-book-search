"""SearchIndex 端口定义（架构文档 §6.3）。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol

from obs_core.models import IndexHit, ParsedQuery


@dataclass
class WorkDoc:
    """索引文档（派生数据，可随时由数据库重建）。"""

    work_id: str
    title: str
    title_norm: str
    authors: list[str] = field(default_factory=list)
    identifiers: list[str] = field(default_factory=list)
    languages: list[str] = field(default_factory=list)
    subjects: list[str] = field(default_factory=list)
    description: str = ""
    year: int | None = None
    popularity: int = 0
    source_ids: list[str] = field(default_factory=list)
    formats: list[str] = field(default_factory=list)
    access_summary: dict[str, int] = field(default_factory=dict)
    search_text: str = ""
    # 拼音检索：紧凑全拼（guoshidagang）与首字母（gsdg）
    pinyin_full: str = ""
    pinyin_initials: str = ""


class IndexPort(Protocol):
    async def index(self, docs: Sequence[WorkDoc]) -> None: ...

    async def delete(self, work_ids: Sequence[str]) -> None: ...

    async def search(self, parsed: ParsedQuery, limit: int = 60) -> list[IndexHit]: ...

    async def count(self) -> int: ...
