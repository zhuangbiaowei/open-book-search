"""Entity Resolver：Work / Edition 归并与去重决策（纯函数，可回归）。

规则来自系统架构 §5.3 与开发计划 §五：
1. 强标识符命中 → auto_merge；
2. 无标识符 → 加权相似度（标题 0.45 / 作者 0.30 / 年份 0.15 / 出版社 0.10）；
3. ≥ merge_threshold → auto_merge；≥ review_threshold → review（不合并）；
4. 其余 → create_new。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from obs_core.aliases import AliasTable
from obs_core.models import AdapterRecord
from obs_core.normalize import author_similarity, normalize_title, title_similarity


class DecisionType(StrEnum):
    AUTO_MERGE = "auto_merge"
    REVIEW = "review"
    CREATE_NEW = "create_new"


@dataclass
class ResolveConfig:
    merge_threshold: float = 0.86
    review_threshold: float = 0.70
    weight_title: float = 0.45
    weight_author: float = 0.30
    weight_year: float = 0.15
    weight_publisher: float = 0.10
    min_title_signal: float = 0.60
    min_author_signal: float = 0.50

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> ResolveConfig:
        data = data or {}
        weights = data.get("weights", {})
        return cls(
            merge_threshold=float(data.get("merge_threshold", cls.merge_threshold)),
            review_threshold=float(data.get("review_threshold", cls.review_threshold)),
            weight_title=float(weights.get("title", cls.weight_title)),
            weight_author=float(weights.get("author", cls.weight_author)),
            weight_year=float(weights.get("year", cls.weight_year)),
            weight_publisher=float(weights.get("publisher", cls.weight_publisher)),
            min_title_signal=float(data.get("min_title_signal", cls.min_title_signal)),
            min_author_signal=float(data.get("min_author_signal", cls.min_author_signal)),
        )


@dataclass
class WorkRef:
    """已存在的 Work 候选（用于与新记录做匹配）。"""

    work_id: str
    title: str
    original_title: str | None = None
    authors: list[str] = field(default_factory=list)
    language: str | None = None
    publisher: str | None = None
    year: int | None = None
    identifiers: set[str] = field(default_factory=set)


@dataclass
class Decision:
    type: DecisionType
    score: float
    work_id: str | None = None
    same_identifier: bool = False
    components: dict[str, float] = field(default_factory=dict)
    reason: str = ""

    @property
    def should_merge(self) -> bool:
        return self.type is DecisionType.AUTO_MERGE


def _year_score(year_a: int | None, year_b: int | None) -> float:
    if year_a is None or year_b is None:
        return 0.5
    diff = abs(year_a - year_b)
    if diff == 0:
        return 1.0
    if diff <= 1:
        return 0.6
    if diff <= 3:
        return 0.3
    return 0.0


def _publisher_score(pub_a: str | None, pub_b: str | None) -> float:
    if not pub_a or not pub_b:
        return 0.5
    return 1.0 if normalize_title(pub_a) == normalize_title(pub_b) else 0.0


def match_score(
    record: AdapterRecord,
    work: WorkRef,
    config: ResolveConfig | None = None,
    alias_table: AliasTable | None = None,
) -> dict[str, float]:
    cfg = config or ResolveConfig()
    record_titles = [record.title]
    if record.original_title:
        record_titles.append(record.original_title)
    work_titles = [work.title]
    if work.original_title:
        work_titles.append(work.original_title)
    if alias_table is not None:
        # 仅使用同一作品的译名别名；同系列相关作品（related_titles）不能作为合并依据。
        record_titles = [v for title in record_titles for v in alias_table.expand_title_identity(title)]
        work_titles = [v for title in work_titles for v in alias_table.expand_title_identity(title)]
    title_sim = max(
        title_similarity(a, b) for a in record_titles for b in work_titles if a and b
    )
    authors = record.authors or record.translators
    author_sim = (
        author_similarity(authors, work.authors, alias_table) if authors and work.authors else 0.0
    )
    year_sim = _year_score(record.published_year, work.year)
    publisher_sim = _publisher_score(record.publisher, work.publisher)
    total = (
        cfg.weight_title * title_sim
        + cfg.weight_author * author_sim
        + cfg.weight_year * year_sim
        + cfg.weight_publisher * publisher_sim
    )
    return {
        "title": round(title_sim, 4),
        "author": round(author_sim, 4),
        "year": round(year_sim, 4),
        "publisher": round(publisher_sim, 4),
        "total": round(total, 4),
    }


def decide(
    record: AdapterRecord,
    existing: Sequence[WorkRef],
    config: ResolveConfig | None = None,
    alias_table: AliasTable | None = None,
) -> Decision:
    """对一条新记录，在若干已存在 Work 候选中做归并决策。"""
    cfg = config or ResolveConfig()
    record_ids = record.identifiers()

    # 1) 强标识符命中（取第一个命中的 Work）
    for work in existing:
        if record_ids & work.identifiers:
            return Decision(
                type=DecisionType.AUTO_MERGE,
                score=1.0,
                work_id=work.work_id,
                same_identifier=True,
                components={"identifier": 1.0},
                reason="strong_identifier_match",
            )

    # 2) 加权相似度，取最高分候选
    best: tuple[float, WorkRef | None, dict[str, float]] = (0.0, None, {})
    for work in existing:
        components = match_score(record, work, cfg, alias_table)
        if components["total"] > best[0]:
            best = (components["total"], work, components)

    score, best_work, components = best
    if best_work is None or score < cfg.review_threshold:
        return Decision(
            type=DecisionType.CREATE_NEW,
            score=score,
            components=components,
            reason="below_review_threshold",
        )

    # 标题或作者信号过弱时不允许自动合并（防止仅凭年份/出版社误合并）
    if components.get("title", 0.0) < cfg.min_title_signal or components.get("author", 0.0) < cfg.min_author_signal:
        return Decision(
            type=DecisionType.REVIEW,
            score=score,
            work_id=best_work.work_id,
            components=components,
            reason="weak_title_or_author_signal",
        )

    # 标题与作者均精确一致：视为同一著作的不同版本（年份/出版社差异不再拉低分数），
    # 但仍受 merge_threshold 约束（严格阈值下会进入复核）
    exact_title_author = components.get("title", 0.0) >= 0.95 and components.get("author", 0.0) >= 0.90
    if exact_title_author:
        score = max(score, 0.90)

    if score >= cfg.merge_threshold:
        return Decision(
            type=DecisionType.AUTO_MERGE,
            score=score,
            work_id=best_work.work_id,
            components=components,
            reason="exact_title_and_author" if exact_title_author else "similarity_above_merge_threshold",
        )
    return Decision(
        type=DecisionType.REVIEW,
        score=score,
        work_id=best_work.work_id,
        components=components,
        reason="similarity_in_review_band",
    )


def sort_title(title: str) -> str:
    return normalize_title(title)
