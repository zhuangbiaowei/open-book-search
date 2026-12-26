from obs_adapters.registry import load_builtin_adapters
from obs_core.models import AccessType, Format, Query
from obs_core.planner import QueryPlanner, extract_identifiers


def _manifests():
    return load_builtin_adapters({}).manifests()


def test_extract_identifiers_from_text() -> None:
    remaining, isbn13, doi = extract_identifiers("9780141439518 Pride and Prejudice")
    assert isbn13 == "9780141439518"
    assert doi is None
    assert remaining == "Pride and Prejudice"

    remaining, isbn13, doi = extract_identifiers("paper https://doi.org/10.1234/abc.def please")
    assert doi == "10.1234/abc.def"
    assert isbn13 is None
    assert "please" in remaining


def test_parse_query_normalizes_and_clamps() -> None:
    planner = QueryPlanner()
    parsed = planner.parse(
        Query(
            text="  Pride and Prejudice  ",
            isbn="0-14-143951-3",
            page=0,
            page_size=999,
            year_from=1900,
            year_to=1800,
            lang="eng",
            access_type=AccessType.FREE_DOWNLOAD,
            format=Format.EPUB,
        )
    )
    assert parsed.isbn13 == "9780141439518"
    assert parsed.lang == "en"
    assert parsed.page == 1
    assert parsed.page_size == 50
    assert parsed.year_from == 1800 and parsed.year_to == 1900
    assert parsed.terms


def test_cjk_text_sets_lang_hint() -> None:
    planner = QueryPlanner()
    parsed = planner.parse(Query(text="史记菁华录"))
    assert parsed.lang_hint == "zh"
    assert "史记" in parsed.terms


def test_query_language_detection_hints() -> None:
    planner = QueryPlanner()
    assert planner.parse(Query(text="Bible")).lang_hint == "en"
    assert planner.parse(Query(text="Les Misérables")).lang_hint == "fr"
    assert planner.parse(Query(text="Die Verwandlung")).lang_hint == "de"
    assert planner.parse(Query(text="El Quijote")).lang_hint == "es"
    assert planner.parse(Query(text="Война и мир")).lang_hint == "ru"
    assert planner.parse(Query(text="バイブル")).lang_hint == "ja"
    assert planner.parse(Query(text="聖經")).lang_hint == "zh"
    assert planner.parse(Query(isbn="9780141439518")).lang_hint is None


def test_plan_routes_text_query_to_live_capable_sources_only() -> None:
    planner = QueryPlanner()
    parsed = planner.parse(Query(text="pride and prejudice"))
    plan = planner.plan(parsed, _manifests())
    assert plan.use_local_index is True
    assert set(plan.live_sources) == {
        "gutenberg",
        "openlibrary",
        "internetarchive",
        "googlebooks",
        "shuge",
        "swarmholler",
        "manycopies",
        "verified_links",
    }
    assert "doab" not in plan.live_sources
    assert "standardebooks" not in plan.live_sources


def test_plan_routes_isbn_query_only_to_isbn_sources() -> None:
    planner = QueryPlanner()
    parsed = planner.parse(Query(isbn="9780141439518"))
    plan = planner.plan(parsed, _manifests())
    assert set(plan.live_sources) == {"openlibrary", "internetarchive", "googlebooks", "verified_links"}


def test_plan_doi_query_routes_only_to_sources_declaring_doi() -> None:
    planner = QueryPlanner()
    parsed = planner.parse(Query(doi="10.1234/abc"))
    plan = planner.plan(parsed, _manifests())
    assert plan.live_sources == ["swarmholler"]  # 本地目录支持 DOI 查询
    assert plan.use_local_index is True


def test_plan_author_query_includes_author_capable_sources() -> None:
    planner = QueryPlanner()
    parsed = planner.parse(Query(author="Jane Austen"))
    plan = planner.plan(parsed, _manifests())
    assert "gutenberg" in plan.live_sources
    assert "openlibrary" in plan.live_sources
    assert "manycopies" in plan.live_sources
    assert "shuge" not in plan.live_sources
