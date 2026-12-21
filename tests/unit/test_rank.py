from obs_core.models import (
    AccessStatus,
    AccessType,
    CandidateAccess,
    CandidateEdition,
    Format,
    ParsedQuery,
    Query,
    WorkCandidate,
)
from obs_core.planner import QueryPlanner
from obs_core.rank import Ranker, RankingConfig, access_point_score, best_access_point


def _parsed(**kwargs) -> ParsedQuery:
    base = {"raw_text": "pride and prejudice", "terms": ["pride", "and", "prejudice"]}
    base.update(kwargs)
    return ParsedQuery(**base)  # type: ignore[arg-type]


def _candidate(work_id: str, title: str, **kwargs) -> WorkCandidate:
    base = {
        "work_id": work_id,
        "title": title,
        "authors": ["jane austen"],
        "languages": ["en"],
        "identifiers": set(),
        "editions": [CandidateEdition(edition_id=f"e-{work_id}", title=title, formats=[Format.EPUB])],
        "access_points": [
            CandidateAccess(
                access_type=AccessType.FREE_DOWNLOAD,
                source_id="gutenberg",
                status=AccessStatus.VALID,
                format=Format.EPUB,
                url="https://www.gutenberg.org/ebooks/1",
            )
        ],
        "source_ids": ["gutenberg"],
        "year": 1813,
    }
    base.update(kwargs)
    return WorkCandidate(**base)  # type: ignore[arg-type]


def test_identifier_query_keeps_only_exact_identifier_match() -> None:
    ranker = Ranker(RankingConfig(source_trust={"gutenberg": 0.9}))
    target = _candidate("w-target", "Pride and Prejudice", identifiers={"isbn13:9780141439518"})
    other = _candidate("w-other", "Pride and Prejudice", identifiers=set(), year=1813)
    parsed = _parsed(isbn13="9780141439518", raw_text="", terms=[], title=None)
    ranked = ranker.rank([other, target], parsed)
    assert [item.candidate.work_id for item in ranked] == ["w-target"]
    assert ranked[0].score.identifier_exact is True


def test_matches_query_rejects_unrelated_fulltext_hits() -> None:
    ranker = Ranker()
    parsed = QueryPlanner().parse(Query(text="国史大纲"))
    junk = _candidate(
        "w-junk",
        "教育雜誌 1936.04 第二十六卷第四號",
        authors=["商務印書館"],
        languages=["zh"],
        subjects=["国史大纲研究"],
    )
    related = _candidate("w-related", "国史大纲", authors=["钱穆"], languages=["zh"])
    assert ranker.matches_query(junk, parsed) is False
    assert ranker.matches_query(related, parsed) is True
    ranked = ranker.rank([junk, related], parsed)
    assert [item.candidate.work_id for item in ranked] == ["w-related"]


def test_matches_query_keeps_author_match_for_free_text_query() -> None:
    ranker = Ranker()
    parsed = QueryPlanner().parse(Query(text="jane austen"))
    matched = _candidate("w1", "Pride and Prejudice", authors=["jane austen"])
    unrelated = _candidate("w2", "Some Other Book", authors=["john smith"])
    assert ranker.matches_query(matched, parsed) is True
    assert ranker.matches_query(unrelated, parsed) is False


def test_structured_only_query_skips_relevance_gate() -> None:
    ranker = Ranker()
    parsed = QueryPlanner().parse(Query(year_from=1800, year_to=1900))
    assert ranker.matches_query(_candidate("w1", "Anything"), parsed) is True


def test_access_type_filter_excludes_unmatched_candidates() -> None:
    ranker = Ranker()
    free = _candidate("w-free", "Pride and Prejudice")
    purchase = _candidate(
        "w-buy",
        "Pride and Prejudice",
        access_points=[
            CandidateAccess(
                access_type=AccessType.PURCHASE,
                source_id="googlebooks",
                status=AccessStatus.UNVERIFIED,
                price=9.99,
                currency="USD",
                url="https://play.google.com/store/books/details?id=x",
            )
        ],
        source_ids=["googlebooks"],
    )
    parsed = _parsed(access_type=AccessType.PURCHASE)
    ranked = ranker.rank([free, purchase], parsed)
    assert [item.candidate.work_id for item in ranked] == ["w-buy"]


def test_format_filter_requires_edition_or_access_format() -> None:
    ranker = Ranker()
    epub = _candidate("w-epub", "Pride and Prejudice")
    pdf = _candidate(
        "w-pdf",
        "Pride and Prejudice",
        editions=[CandidateEdition(edition_id="e2", title="T", formats=[Format.PDF])],
        access_points=[
            CandidateAccess(
                access_type=AccessType.FREE_DOWNLOAD,
                source_id="gutenberg",
                status=AccessStatus.VALID,
                format=Format.PDF,
                url="https://www.gutenberg.org/ebooks/2.pdf",
            )
        ],
    )
    parsed = _parsed(format=Format.PDF)
    ranked = ranker.rank([epub, pdf], parsed)
    assert [item.candidate.work_id for item in ranked] == ["w-pdf"]


def test_sort_by_availability_prefers_verified_free_entry() -> None:
    ranker = Ranker()
    verified = _candidate("w-verified", "Pride and Prejudice")
    unverified = _candidate(
        "w-unverified",
        "Pride and Prejudice",
        access_points=[
            CandidateAccess(
                access_type=AccessType.PURCHASE,
                source_id="googlebooks",
                status=AccessStatus.UNVERIFIED,
                url="https://play.google.com/store/books/details?id=x",
            )
        ],
        source_ids=["googlebooks"],
    )
    parsed = _parsed(sort="availability")
    ranked = ranker.rank([unverified, verified], parsed)
    assert ranked[0].candidate.work_id == "w-verified"


def test_broken_access_point_reduces_availability() -> None:
    ranker = Ranker()
    broken = _candidate(
        "w-broken",
        "Pride and Prejudice",
        access_points=[
            CandidateAccess(
                access_type=AccessType.FREE_DOWNLOAD,
                source_id="gutenberg",
                status=AccessStatus.BROKEN,
                format=Format.EPUB,
                url="https://www.gutenberg.org/ebooks/1",
            )
        ],
    )
    sound = _candidate("w-sound", "Pride and Prejudice")
    ranked = ranker.rank([broken, sound], _parsed(), apply_filters=False)
    scores = {item.candidate.work_id: item.score.availability for item in ranked}
    assert scores["w-broken"] < scores["w-sound"]


def test_language_preference_influences_score() -> None:
    ranker = Ranker()
    zh = _candidate("w-zh", "Pride and Prejudice", languages=["zh"])
    en = _candidate("w-en", "Pride and Prejudice", languages=["en"])
    parsed = _parsed(lang="zh", raw_text="pride", terms=["pride"])
    ranked = ranker.rank([en, zh], parsed)
    assert ranked[0].candidate.work_id == "w-zh"


def test_cost_penalty_lowers_purchase_candidate() -> None:
    ranker = Ranker()
    cheap = _candidate(
        "w-cheap",
        "Pride and Prejudice",
        access_points=[
            CandidateAccess(
                access_type=AccessType.PURCHASE,
                source_id="googlebooks",
                status=AccessStatus.VALID,
                price=5.0,
                currency="USD",
                url="https://example.org/cheap",
            )
        ],
        source_ids=["googlebooks"],
    )
    expensive = _candidate(
        "w-expensive",
        "Pride and Prejudice",
        access_points=[
            CandidateAccess(
                access_type=AccessType.PURCHASE,
                source_id="googlebooks",
                status=AccessStatus.VALID,
                price=90.0,
                currency="USD",
                url="https://example.org/expensive",
            )
        ],
        source_ids=["googlebooks"],
    )
    cheap_score = ranker.score(cheap, _parsed())
    expensive_score = ranker.score(expensive, _parsed())
    assert expensive_score.cost_penalty > cheap_score.cost_penalty
    assert cheap_score.total > expensive_score.total


def test_best_access_point_prefers_verified_free_download() -> None:
    points = [
        CandidateAccess(
            access_type=AccessType.PURCHASE, source_id="s", status=AccessStatus.VALID, price=3.0, url="u1"
        ),
        CandidateAccess(
            access_type=AccessType.FREE_DOWNLOAD, source_id="s", status=AccessStatus.VALID, url="u2"
        ),
        CandidateAccess(
            access_type=AccessType.FREE_ONLINE_READ, source_id="s", status=AccessStatus.VALID, url="u3"
        ),
    ]
    best = best_access_point(points)
    assert best is not None and best.url == "u2"
    assert access_point_score(points[1]) == 1.0


def test_relevance_prefers_exact_title_over_partial() -> None:
    ranker = Ranker()
    parsed = QueryPlanner().parse(
        __import__("obs_core.models", fromlist=["Query"]).Query(text="pride and prejudice")
    )
    exact = _candidate("w-exact", "Pride and Prejudice")
    partial = _candidate("w-partial", "Pride and Prejudice: A Play")
    exact_score = ranker.score(exact, parsed)
    partial_score = ranker.score(partial, parsed)
    assert exact_score.relevance > partial_score.relevance
