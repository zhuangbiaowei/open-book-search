from obs_core.models import AdapterRecord
from obs_core.normalize import normalize_record
from obs_core.resolver import DecisionType, ResolveConfig, WorkRef, decide


def _record(**kwargs) -> AdapterRecord:
    base = {"source_id": "s", "source_record_id": "r", "title": "Title"}
    base.update(kwargs)
    return AdapterRecord(**base)  # type: ignore[arg-type]


def _work(**kwargs) -> WorkRef:
    base = {"work_id": "w1", "title": "Title"}
    base.update(kwargs)
    return WorkRef(**base)  # type: ignore[arg-type]


def test_identifier_match_forces_merge_even_with_different_title() -> None:
    record = _record(title="Pride and Prejudice (Penguin Classics)", isbn13="9780141439518", authors=["Jane Austen"])
    work = _work(title="Totally Different Title", authors=["Someone Else"], identifiers={"isbn13:9780141439518"})
    decision = decide(record, [work])
    assert decision.type is DecisionType.AUTO_MERGE
    assert decision.same_identifier is True
    assert decision.work_id == "w1"


def test_similar_title_author_year_auto_merges() -> None:
    record = _record(
        title="Pride and Prejudice",
        authors=["Austen, Jane"],
        published_year=1813,
        publisher="Penguin Classics",
    )
    work = _work(
        title="Pride and Prejudice",
        authors=["Jane Austen"],
        year=1813,
        publisher="Penguin Classics",
    )
    decision = decide(record, [work])
    assert decision.type is DecisionType.AUTO_MERGE
    assert decision.score >= 0.86


def test_different_books_same_author_do_not_merge() -> None:
    record = _record(title="Sense and Sensibility", authors=["Jane Austen"], published_year=1811, publisher="Penguin")
    work = _work(title="Pride and Prejudice", authors=["Jane Austen"], year=1813, publisher="Penguin")
    decision = decide(record, [work])
    assert decision.type is DecisionType.CREATE_NEW


def test_same_title_different_author_is_not_merged() -> None:
    record = _record(title="Meditations", authors=["René Descartes"], published_year=1641)
    work = _work(title="Meditations", authors=["Marcus Aurelius"], year=180)
    decision = decide(record, [work])
    assert decision.type is DecisionType.CREATE_NEW
    assert decision.score < 0.70


def test_review_band_when_title_is_near_match_and_year_far_apart() -> None:
    record = _record(title="Pride and Prejudice: A Play", authors=["Jane Austen"], published_year=1900)
    work = _work(title="Pride and Prejudice", authors=["Jane Austen"], year=1700)
    decision = decide(record, [work])
    assert decision.type is DecisionType.REVIEW
    assert 0.70 <= decision.score < 0.86


def test_same_title_and_author_with_different_years_merges() -> None:
    record = _record(title="國史大綱", authors=["錢穆"], published_year=1964)
    work = _work(title="國史大綱", authors=["錢穆"], year=1956)
    decision = decide(record, [work])
    assert decision.type is DecisionType.AUTO_MERGE
    assert decision.reason == "exact_title_and_author"
    assert decision.work_id == "w1"


def test_translation_with_different_title_is_new_work() -> None:
    record = _record(title="论自由", authors=["约翰·穆勒"], language="zh", published_year=2020)
    work = _work(title="On Liberty", authors=["John Stuart Mill"], year=1859)
    decision = decide(record, [work])
    assert decision.type is DecisionType.CREATE_NEW


def test_custom_thresholds_are_respected() -> None:
    record = _record(title="The Great Gatsby", authors=["F. Scott Fitzgerald"], published_year=1925)
    work = _work(title="Great Gatsby", authors=["F. Scott Fitzgerald"], year=1925)
    strict = ResolveConfig(merge_threshold=0.99, review_threshold=0.5)
    decision = decide(record, [work], strict)
    assert decision.type is DecisionType.REVIEW


def test_normalize_record_fills_identifiers_and_language() -> None:
    raw = _record(
        title="Pride and Prejudice",
        authors=["Austen, Jane"],
        language="eng",
        isbn10="0141439513",
        published_year="1813",
    )
    normalized = normalize_record(raw)
    assert normalized.language == "en"
    assert normalized.isbn13 == "9780141439518"
    assert normalized.published_year == 1813
    assert "isbn13:9780141439518" in normalized.identifiers()


def test_normalize_record_rejects_empty_title() -> None:
    import pytest

    with pytest.raises(ValueError):
        normalize_record(_record(title="   "))
