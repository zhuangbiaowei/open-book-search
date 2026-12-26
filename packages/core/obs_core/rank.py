"""Ranking Engine：图书相关性 + 资源获取便利性（配置驱动，可评测）。

公式（系统架构 §七）：
work_score = w_match·relevance + w_lang·lang_fit + w_avail·availability
           + w_trust·source_trust + w_year·year_fit - w_cost·cost_penalty
硬约束：标识符精确命中置顶；access_type / format 过滤先于打分。
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from obs_core.aliases import EMPTY_ALIASES, AliasTable
from obs_core.models import (
    AccessStatus,
    AccessType,
    CandidateAccess,
    CandidateEdition,
    ParsedQuery,
    ScoreBreakdown,
    WorkCandidate,
)
from obs_core.normalize import (
    author_similarity,
    author_tokens,
    split_authors,
    title_similarity,
    token_overlap,
    tokenize,
)
from obs_core.zh import pinyin_similarity

# 获取方式优先级（产品要求）：在线阅读 > 可下载电子版 > 借阅/订阅/购买 > 仅书目信息 > 未确认
_ACCESS_BASE: dict[AccessType, float] = {
    AccessType.FREE_ONLINE_READ: 1.0,
    AccessType.FREE_DOWNLOAD: 0.9,
    AccessType.LIBRARY_BORROW: 0.7,
    AccessType.INSTITUTIONAL_SUBSCRIPTION: 0.6,
    AccessType.PURCHASE: 0.55,
    AccessType.METADATA_ONLY: 0.2,
    AccessType.UNKNOWN_ENTITLEMENT: 0.1,
}

_STATUS_FACTOR: dict[AccessStatus, float] = {
    AccessStatus.VALID: 1.0,
    AccessStatus.UNVERIFIED: 0.85,
    AccessStatus.PENDING: 0.8,
    AccessStatus.BROKEN: 0.05,
}


@dataclass
class RankingWeights:
    match: float = 0.55
    lang: float = 0.20
    availability: float = 0.18
    trust: float = 0.04
    year: float = 0.04
    cost: float = 0.03


@dataclass
class RankingConfig:
    weights: RankingWeights = field(default_factory=RankingWeights)
    source_trust: dict[str, float] = field(default_factory=dict)
    default_trust: float = 0.5
    config_version: str = "v1"
    # 相关性门槛：标题匹配或作者匹配至少命中其一才视为相关结果（防止零相关结果与全字段命中噪声）
    min_title_match: float = 0.45
    min_author_match: float = 0.50

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> RankingConfig:
        data = data or {}
        weight_data = data.get("weights", {})
        weights = RankingWeights(
            match=float(weight_data.get("match", 0.55)),
            lang=float(weight_data.get("lang", 0.20)),
            availability=float(weight_data.get("availability", 0.18)),
            trust=float(weight_data.get("trust", 0.04)),
            year=float(weight_data.get("year", 0.04)),
            cost=float(weight_data.get("cost", 0.03)),
        )
        return cls(
            weights=weights,
            source_trust={str(k): float(v) for k, v in (data.get("source_trust") or {}).items()},
            default_trust=float(data.get("default_trust", 0.5)),
            config_version=str(data.get("version", "v1")),
            min_title_match=float(data.get("min_title_match", 0.45)),
            min_author_match=float(data.get("min_author_match", 0.50)),
        )


def candidate_from_record(record: Any) -> WorkCandidate:
    """把连接器返回的 AdapterRecord 轻量转换为排序候选（不落库，仅用于相关性门控与排序）。"""
    return WorkCandidate(
        work_id=None,
        title=record.title,
        original_title=record.original_title,
        authors=list(record.authors),
        languages=[record.language] if record.language else [],
        subjects=list(record.subjects),
        description=record.description,
        year=record.published_year,
        identifiers={i.lower() for i in record.identifiers()},
        editions=[
            CandidateEdition(
                edition_id=None,
                title=record.title,
                language=record.language,
                publisher=record.publisher,
                published_year=record.published_year,
                isbn13=record.isbn13,
                formats=list(record.formats),
            )
        ],
        access_points=[],
        source_ids=[record.source_id],
        provisional=True,
    )


def access_point_score(point: CandidateAccess) -> float:
    base = _ACCESS_BASE.get(point.access_type, 0.1)
    factor = _STATUS_FACTOR.get(point.status, 0.8)
    return base * factor


def best_access_point(points: Sequence[CandidateAccess]) -> CandidateAccess | None:
    """按获取便利性挑选最佳入口（列表页 primary_access 与排序共用）。"""
    best: CandidateAccess | None = None
    best_score = -1.0
    for point in points:
        score = access_point_score(point)
        if score > best_score:
            best, best_score = point, score
    return best


@dataclass
class RankedCandidate:
    candidate: WorkCandidate
    score: ScoreBreakdown


class Ranker:
    def __init__(
        self, config: RankingConfig | None = None, alias_table: AliasTable | None = None
    ) -> None:
        self.config = config or RankingConfig()
        self.aliases = alias_table or EMPTY_ALIASES

    # -- 过滤 --------------------------------------------------------------

    def matches_query(self, candidate: WorkCandidate, parsed: ParsedQuery) -> bool:
        """相关性门控：标识符查询要求精确命中；文本查询要求标题或作者至少命中其一。

        仅按结构化过滤条件（出版社/年份/获取方式等）检索时不做相关性门控。
        """
        if parsed.has_identifier():
            return self._matches_identifier(candidate, parsed)
        title_sim = self._title_match(candidate, parsed)
        author_sim = self._author_match(candidate, parsed)
        if title_sim is None and author_sim is None:
            return True
        if title_sim is not None and title_sim >= self.config.min_title_match:
            return True
        return bool(author_sim is not None and author_sim >= self.config.min_author_match)

    def passes_filters(self, candidate: WorkCandidate, parsed: ParsedQuery) -> bool:
        if parsed.access_type is not None and not any(
            ap.access_type == parsed.access_type and ap.status != AccessStatus.BROKEN
            for ap in candidate.access_points
        ):
            return False
        if parsed.format is not None:
            in_editions = any(parsed.format in edition.formats for edition in candidate.editions)
            in_access = any(ap.format == parsed.format for ap in candidate.access_points)
            if not (in_editions or in_access):
                return False
        return True

    # -- 特征 --------------------------------------------------------------

    def _title_match(self, candidate: WorkCandidate, parsed: ParsedQuery) -> float | None:
        query = parsed.title or parsed.raw_text
        if not query:
            return None
        queries = [query]
        for variant in parsed.title_variants:
            if variant not in queries:
                queries.append(variant)
        targets = [candidate.title]
        if candidate.original_title:
            targets.append(candidate.original_title)
        for edition in candidate.editions:
            if edition.title and edition.title not in targets:
                targets.append(edition.title)
        best = 0.0
        for variant in queries:
            for target in targets:
                if not target:
                    continue
                best = max(
                    best,
                    title_similarity(variant, target),
                    pinyin_similarity(variant, target),
                )
        return best

    def _author_match(self, candidate: WorkCandidate, parsed: ParsedQuery) -> float | None:
        if not candidate.authors:
            return None
        if parsed.author:
            return author_similarity(
                split_authors(parsed.author) or [parsed.author],
                candidate.authors,
                self.aliases,
            )
        if not parsed.terms:
            return None
        q_tokens = set(parsed.terms)
        best = 0.0
        raw_text = parsed.raw_text or parsed.title or ""
        for author in candidate.authors:
            tokens = set(author_tokens(author))
            if tokens:
                if tokens <= q_tokens:
                    best = max(best, 1.0)
                else:
                    hit = len(tokens & q_tokens)
                    if hit:
                        best = max(best, 0.4 + 0.6 * hit / len(tokens))
            # 拼音/别名匹配（如 "mu qian" ↔ 钱穆，"sun tzu" ↔ 孙武）
            if raw_text:
                best = max(best, author_similarity([raw_text], [author], self.aliases))
        return best

    def _subject_match(self, candidate: WorkCandidate, parsed: ParsedQuery) -> float | None:
        if not parsed.terms:
            return None
        haystack = " ".join(candidate.subjects)
        if candidate.description:
            haystack = f"{haystack} {candidate.description[:800]}"
        if not haystack.strip():
            return None
        return token_overlap(parsed.terms, tokenize(haystack))

    def _relevance(self, candidate: WorkCandidate, parsed: ParsedQuery, identifier_exact: bool) -> float:
        if identifier_exact:
            return 1.0
        components: list[tuple[float, float]] = []
        title = self._title_match(candidate, parsed)
        if title is not None:
            components.append((0.70, title))
        author = self._author_match(candidate, parsed)
        if author is not None:
            components.append((0.20, author))
        subject = self._subject_match(candidate, parsed)
        if subject is not None:
            components.append((0.10, subject))
        if not components:
            return 0.5
        total_weight = sum(w for w, _ in components)
        return sum(w * value for w, value in components) / total_weight

    def _lang_fit(self, candidate: WorkCandidate, parsed: ParsedQuery) -> float:
        """输入语言优先：查询语言（显式 lang 或自动检测的 lang_hint）匹配得 1.0；
        其它语言译本得低分；候选无语言信息时取中性值。"""
        wanted = parsed.lang or parsed.lang_hint
        if wanted:
            if wanted in candidate.languages:
                return 1.0
            if not candidate.languages:
                return 0.4 if parsed.lang is None else 0.0
            return 0.0 if parsed.lang else 0.1
        return 0.5

    def _availability(self, candidate: WorkCandidate, parsed: ParsedQuery) -> float:
        points: Iterable[CandidateAccess] = candidate.access_points
        best = 0.0
        found = False
        for point in points:
            found = True
            score = access_point_score(point)
            if parsed.access_type is not None and point.access_type != parsed.access_type:
                # 用户指定获取方式时，其他入口不贡献可用性
                continue
            best = max(best, score)
        if not found or (parsed.access_type is not None and best == 0.0):
            return 0.05
        return best

    def _source_trust(self, candidate: WorkCandidate) -> float:
        if not candidate.source_ids:
            return self.config.default_trust
        values = [
            self.config.source_trust.get(source, self.config.default_trust) for source in candidate.source_ids
        ]
        return max(values) if values else self.config.default_trust

    def _year_fit(self, candidate: WorkCandidate, parsed: ParsedQuery) -> float:
        if parsed.year_from is None and parsed.year_to is None:
            return 0.5
        if candidate.year is None:
            return 0.5
        if parsed.year_from is not None and candidate.year < parsed.year_from:
            return 0.0
        if parsed.year_to is not None and candidate.year > parsed.year_to:
            return 0.0
        return 1.0

    def _cost_penalty(self, candidate: WorkCandidate) -> float:
        prices = [
            ap.price
            for ap in candidate.access_points
            if ap.access_type is AccessType.PURCHASE and ap.price is not None and ap.price > 0
        ]
        if not prices:
            return 0.0
        return min(1.0, min(prices) / 100.0)

    @staticmethod
    def _language_matched(candidate: WorkCandidate, parsed: ParsedQuery) -> bool:
        """输入语言命中：查询语言（显式 lang 或自动检测的 lang_hint）出现在候选语言中。

        拼音查询（拉丁转写的中文书名，如 hongloumeng）不因「拉丁字母默认判为 en」而受罚：
        若查询与候选标题拼音匹配（≥0.85），同样视为输入语言命中。
        """
        wanted = parsed.lang or parsed.lang_hint
        if not wanted:
            return False
        if wanted in candidate.languages:
            return True
        if parsed.lang is None and wanted == "en":
            query_text = parsed.title or parsed.raw_text or ""
            if query_text:
                for target in (candidate.title, candidate.original_title):
                    if target and pinyin_similarity(query_text, target) >= 0.85:
                        return True
        return False

    @staticmethod
    def _matches_identifier(candidate: WorkCandidate, parsed: ParsedQuery) -> bool:
        wanted: set[str] = set()
        if parsed.isbn13:
            wanted.add(f"isbn13:{parsed.isbn13}")
        if parsed.isbn10:
            wanted.add(f"isbn10:{parsed.isbn10}")
        if parsed.doi:
            wanted.add(f"doi:{parsed.doi}")
        return bool(wanted & {i.lower() for i in candidate.identifiers})

    def score(self, candidate: WorkCandidate, parsed: ParsedQuery) -> ScoreBreakdown:
        weights = self.config.weights
        identifier_exact = self._matches_identifier(candidate, parsed)
        relevance = self._relevance(candidate, parsed, identifier_exact)
        lang_fit = self._lang_fit(candidate, parsed)
        availability = self._availability(candidate, parsed)
        source_trust = self._source_trust(candidate)
        year_fit = self._year_fit(candidate, parsed)
        cost_penalty = self._cost_penalty(candidate)
        total = (
            weights.match * relevance
            + weights.lang * lang_fit
            + weights.availability * availability
            + weights.trust * source_trust
            + weights.year * year_fit
            - weights.cost * cost_penalty
        )
        if identifier_exact:
            total += 2.0  # 硬约束：标识符精确命中置顶
        return ScoreBreakdown(
            relevance=relevance,
            lang_fit=lang_fit,
            availability=availability,
            source_trust=source_trust,
            year_fit=year_fit,
            cost_penalty=cost_penalty,
            total=round(total, 4),
            identifier_exact=identifier_exact,
        )

    # -- 排序 --------------------------------------------------------------

    def rank(
        self,
        candidates: Sequence[WorkCandidate],
        parsed: ParsedQuery,
        apply_filters: bool = True,
    ) -> list[RankedCandidate]:
        scored: list[RankedCandidate] = []
        for candidate in candidates:
            if not self.matches_query(candidate, parsed):
                continue
            if apply_filters and not self.passes_filters(candidate, parsed):
                continue
            scored.append(RankedCandidate(candidate=candidate, score=self.score(candidate, parsed)))

        if parsed.sort == "availability":
            scored.sort(
                key=lambda item: (
                    item.score.availability,
                    self._language_matched(item.candidate, parsed),
                    item.score.total,
                ),
                reverse=True,
            )
        elif parsed.sort == "year":
            scored.sort(key=lambda item: (item.candidate.year or 0, item.score.total), reverse=True)
        else:
            # 相关性排序的层级（产品要求）：
            #   1) 标识符精确命中
            #   2) 输入语言命中（输入 Bible 先英文版；输入 圣经 先中文版）
            #   3) 综合得分（相关性 + 获取方式：在线阅读 > 免费下载 > ... > 仅书目）
            scored.sort(
                key=lambda item: (
                    item.score.identifier_exact,
                    self._language_matched(item.candidate, parsed),
                    item.score.total,
                ),
                reverse=True,
            )
        return scored
