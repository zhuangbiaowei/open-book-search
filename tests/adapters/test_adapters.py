from __future__ import annotations

import httpx
import pytest
import respx
from obs_adapters.base import AdapterError, NotSupportedError
from obs_adapters.config import SourceConfig
from obs_adapters.doab import DOABAdapter
from obs_adapters.googlebooks import GoogleBooksAdapter
from obs_adapters.gutenberg import GutenbergAdapter
from obs_adapters.internetarchive import InternetArchiveAdapter
from obs_adapters.manycopies import ManyCopiesAdapter
from obs_adapters.oapen import OapenAdapter
from obs_adapters.openlibrary import OpenLibraryAdapter
from obs_adapters.shuge import ShugeAdapter
from obs_adapters.standardebooks import StandardEbooksAdapter
from obs_adapters.sybil_library import SybilLibraryAdapter
from obs_adapters.verified_links import VerifiedLinksAdapter
from obs_core.models import AccessType, AdapterQuery, Format

from tests.helpers import fixture_json, fixture_text


def _adapter(cls, **kwargs):
    return cls(SourceConfig(source_id=cls.manifest.id, **kwargs))


@pytest.mark.asyncio
async def test_gutenberg_search_maps_formats_and_access_points():
    payload = fixture_json("gutendex_search.json")
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://gutendex.com/books/").mock(return_value=httpx.Response(200, json=payload))
        adapter = _adapter(GutenbergAdapter)
        result = await adapter.search(AdapterQuery(text="pride and prejudice", page_size=5))
        await adapter.aclose()

    assert result.total == 3
    assert len(result.records) == 2
    first = result.records[0]
    assert first.source_record_id == "1342"
    assert first.title == "Pride and Prejudice"
    assert first.authors == ["Austen, Jane"]
    assert first.language == "en"
    assert set(first.formats) == {Format.HTML, Format.EPUB, Format.MOBI, Format.TXT}
    assert first.cover_url and "pg1342.cover" in first.cover_url
    assert first.popularity == 72012
    assert all(ap.access_type is AccessType.FREE_DOWNLOAD for ap in first.access_points)
    assert all(ap.url.startswith("https://www.gutenberg.org/") for ap in first.access_points)


CATALOG_CSV_TEXT = """Text#,Type,Issued,Title,Language,Authors,Subjects,LoCC,Bookshelves
1342,Text,1998-07-01,Pride and Prejudice,en,"Austen, Jane, 1775-1817","Courtship -- Fiction; England -- Fiction",PR,Best Books
11,Text,1991-10-01,"Alice's Adventures in Wonderland",en,"Carroll, Lewis","Fantasy; Children's literature",PZ,Children's Literature
77,Sound,2003-01-01,A Sound Book,en,"Doe, Jane",Music,,Music
78,Text,2004-01-01,,en,X,,,,
79,Text,2004-01-01,Multi Language Book,en; fr,"Doe, Jane; Roe, Richard","Fiction; Unknown",,,
"""


@pytest.mark.asyncio
async def test_gutenberg_sync_metadata_pagination():
    payload = fixture_json("gutendex_search.json")
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://gutendex.com/books/").mock(return_value=httpx.Response(200, json=payload))
        adapter = _adapter(GutenbergAdapter, options={"sync_backend": "gutendex"})
        batch = await adapter.sync_metadata(None)
        await adapter.aclose()

    assert len(batch.records) == 2
    assert batch.next_cursor == "2"
    assert batch.done is False


@pytest.mark.asyncio
async def test_gutenberg_catalog_csv_sync_maps_rows_filters_and_paginates(tmp_path):
    csv_url = "https://www.gutenberg.org/cache/epub/feeds/pg_catalog.csv"
    cache_path = tmp_path / "pg_catalog.csv"
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get(csv_url).mock(return_value=httpx.Response(200, text=CATALOG_CSV_TEXT))
        adapter = _adapter(
            GutenbergAdapter,
            options={
                "catalog_csv_url": csv_url,
                "catalog_cache_path": str(cache_path),
                "catalog_batch_size": 2,
            },
        )
        try:
            first = await adapter.sync_metadata(None)
            assert first.done is False
            assert first.next_cursor == "csv:2"
            assert [record.source_record_id for record in first.records] == ["1342", "11"]
            record = first.records[0]
            assert record.title == "Pride and Prejudice"
            assert record.authors == ["Austen, Jane, 1775-1817"]
            assert record.language == "en"
            assert record.subjects == ["Courtship -- Fiction", "England -- Fiction"]
            assert record.formats == [Format.EPUB, Format.HTML, Format.MOBI, Format.TXT]
            assert all(ap.access_type is AccessType.FREE_DOWNLOAD for ap in record.access_points)
            urls = [ap.url for ap in record.access_points]
            assert "https://www.gutenberg.org/ebooks/1342.epub3.images" in urls
            assert "https://www.gutenberg.org/ebooks/1342.kf8.images" in urls
            assert "https://www.gutenberg.org/ebooks/1342.txt.utf-8" in urls
            assert record.source_url == "https://www.gutenberg.org/ebooks/1342"
            assert record.cover_url and "pg1342.cover.medium.jpg" in record.cover_url
            assert record.metadata_license == "public_domain"
            assert record.extra["catalog"] == "pg_catalog.csv"

            # 第二批：跳过音频与空书名，语言取第一个，Unknown 主题被过滤，读到末尾即 done
            second = await adapter.sync_metadata(first.next_cursor)
            assert second.done is True
            assert second.next_cursor is None
            assert [record.source_record_id for record in second.records] == ["79"]
            multi = second.records[0]
            assert multi.language == "en"
            assert multi.authors == ["Doe, Jane", "Roe, Richard"]
            assert multi.subjects == ["Fiction"]

            # 缓存生效：第二批不再发起网络请求
            assert route.call_count == 1
            assert cache_path.exists()
        finally:
            await adapter.aclose()


@pytest.mark.asyncio
async def test_gutenberg_catalog_csv_wrong_type_query_returns_all_and_redownloads_when_ttl_zero(tmp_path):
    csv_url = "https://www.gutenberg.org/cache/epub/feeds/pg_catalog.csv"
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get(csv_url).mock(return_value=httpx.Response(200, text=CATALOG_CSV_TEXT))
        adapter = _adapter(
            GutenbergAdapter,
            options={
                "catalog_csv_url": csv_url,
                "catalog_cache_path": str(tmp_path / "catalog.csv"),
                "catalog_batch_size": 200,
                "catalog_cache_ttl_hours": 0,
            },
        )
        try:
            batch = await adapter.sync_metadata(None)
            assert batch.done is True
            assert [record.source_record_id for record in batch.records] == ["1342", "11", "79"]
            # legacy 数字游标（旧 Gutendex 页码）不再续用，从 CSV 头开始
            legacy = await adapter.sync_metadata("6")
            assert legacy.done is True
            assert len(legacy.records) == 3
            assert route.call_count == 2  # ttl=0 → 每次都重新下载
        finally:
            await adapter.aclose()


@pytest.mark.asyncio
async def test_gutenberg_live_search_falls_back_to_local_catalog_when_gutendex_unavailable(tmp_path):
    cache = tmp_path / "pg_catalog.csv"
    cache.write_text(CATALOG_CSV_TEXT, encoding="utf-8")
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://gutendex.com/books/").mock(side_effect=httpx.ReadTimeout("timed out"))
        adapter = _adapter(
            GutenbergAdapter,
            options={"live_timeout_ms": 400, "catalog_cache_path": str(cache)},
        )
        try:
            text_result = await adapter.search(AdapterQuery(text="Pride Prejudice", page_size=5))
            author_result = await adapter.search(AdapterQuery(author="Austen", page_size=5))
            empty_result = await adapter.search(AdapterQuery(text="nonexistent zzz", page_size=5))
        finally:
            await adapter.aclose()

    assert [record.source_record_id for record in text_result.records] == ["1342"]
    assert text_result.total == 1
    assert text_result.records[0].title == "Pride and Prejudice"
    assert all(ap.access_type is AccessType.FREE_DOWNLOAD for ap in text_result.records[0].access_points)
    assert [record.source_record_id for record in author_result.records] == ["1342"]
    assert empty_result.records == []
    assert empty_result.total == 0


@pytest.mark.asyncio
async def test_gutenberg_live_search_raises_when_no_catalog_cache(tmp_path):
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://gutendex.com/books/").mock(return_value=httpx.Response(503, text="down"))
        adapter = _adapter(
            GutenbergAdapter,
            options={"live_timeout_ms": 400, "catalog_cache_path": str(tmp_path / "missing.csv")},
        )
        try:
            with pytest.raises(AdapterError):
                await adapter.search(AdapterQuery(text="pride and prejudice"))
        finally:
            await adapter.aclose()


@pytest.mark.asyncio
async def test_gutenberg_isbn_query_short_circuits():
    adapter = _adapter(GutenbergAdapter)
    result = await adapter.search(AdapterQuery(isbn13="9780141439518"))
    await adapter.aclose()
    assert result.records == []


@pytest.mark.asyncio
async def test_gutenberg_get_book_and_access_points():
    payload = fixture_json("gutendex_search.json")["results"][0]
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://gutendex.com/books/1342/").mock(return_value=httpx.Response(200, json=payload))
        adapter = _adapter(GutenbergAdapter)
        book = await adapter.get_book("1342")
        editions = await adapter.get_editions("1342")
        points = await adapter.get_access_points("1342")
        await adapter.aclose()
    assert book.title == "Pride and Prejudice"
    assert len(editions) == 1
    assert len(points) == len(book.access_points)


@pytest.mark.asyncio
async def test_openlibrary_maps_ebook_access_to_access_types():
    payload = fixture_json("openlibrary_search.json")
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://openlibrary.org/search.json").mock(return_value=httpx.Response(200, json=payload))
        adapter = _adapter(OpenLibraryAdapter)
        result = await adapter.search(AdapterQuery(text="pride and prejudice"))
        await adapter.aclose()

    assert result.total == 2
    first, second = result.records
    assert first.isbn13 == "9780141439518"
    assert first.language == "en"
    assert first.published_year == 1813
    assert first.cover_url and "covers.openlibrary.org" in first.cover_url
    assert first.access_points[0].access_type is AccessType.FREE_ONLINE_READ
    assert "archive.org/details/prideandprejudice00aust" in first.access_points[0].url
    assert second.access_points[0].access_type is AccessType.LIBRARY_BORROW
    assert second.access_points[0].requires_auth is True


@pytest.mark.asyncio
async def test_openlibrary_prefers_query_language_for_multilingual_records():
    payload = {
        "numFound": 1,
        "docs": [
            {
                "key": "/works/OL_PESTE_W",
                "title": "La Peste",
                "author_name": ["Albert Camus"],
                "language": ["pol", "swe", "chi", "ger", "fre", "eng"],
                "ebook_access": "borrowable",
                "first_publish_year": 1947,
            }
        ],
    }
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://openlibrary.org/search.json").mock(
            return_value=httpx.Response(200, json=payload)
        )
        adapter = _adapter(OpenLibraryAdapter)
        zh_result = await adapter.search(AdapterQuery(text="鼠疫", alternatives=("La Peste",), lang="zh"))
        fr_result = await adapter.search(AdapterQuery(text="La Peste", alternatives=("The Plague",), lang="fr"))
        en_result = await adapter.search(AdapterQuery(text="The Plague", alternatives=("La Peste",), lang="en"))
        await adapter.aclose()

    assert zh_result.records[0].language == "zh"
    assert fr_result.records[0].language == "fr"
    assert en_result.records[0].language == "en"


@pytest.mark.asyncio
async def test_openlibrary_uses_multilingual_alternatives_in_query():
    payload = {"numFound": 0, "docs": []}
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get("https://openlibrary.org/search.json").mock(
            return_value=httpx.Response(200, json=payload)
        )
        adapter = _adapter(OpenLibraryAdapter)
        await adapter.search(AdapterQuery(title="Bible", alternatives=("聖經", "聖書", "Biblia")))
        await adapter.aclose()
    sent = route.calls[0].request.url.params["q"]
    assert sent.startswith('title:("Bible"')
    for expected in ('"聖經"', '"聖書"', '"Biblia"'):
        assert expected in sent


def test_internetarchive_uses_multilingual_alternatives_in_query():
    title_query = InternetArchiveAdapter._build_query(
        AdapterQuery(title="Bible", alternatives=("聖經", "Biblia"))
    )
    assert "title:(Bible)" in title_query
    assert 'title:("聖經")' in title_query
    assert 'title:("圣经")' in title_query
    assert "title:(Biblia)" in title_query
    assert title_query.endswith("AND mediatype:texts")

    text_query = InternetArchiveAdapter._build_query(
        AdapterQuery(text="Bible", alternatives=("Biblia",))
    )
    assert text_query.startswith(
        "(((title:(Bible) OR creator:(Bible))) OR ((title:(Biblia) OR creator:(Biblia))))"
    )

    # 多语言扩展时每种写法整体作为短语匹配（避免 The/La 宽泛词匹配），并各自加括号 OR
    multiword = InternetArchiveAdapter._build_query(
        AdapterQuery(text="鼠疫", alternatives=("The Plague", "La Peste"))
    )
    assert 'OR ((title:("The Plague") OR creator:("The Plague")))' in multiword
    assert 'OR ((title:("La Peste") OR creator:("La Peste")))' in multiword
    assert multiword.endswith("AND mediatype:texts")


@pytest.mark.asyncio
async def test_openlibrary_supplements_cjk_translations_when_alternatives_include_cjk():
    primary = {
        "numFound": 2,
        "docs": [
            {"key": "/works/OL_EN_1", "title": "The Bible", "author_name": ["Various"], "language": ["eng"], "ebook_access": "no_ebook"},
        ],
    }
    supplement = {
        "numFound": 2,
        "docs": [
            {"key": "/works/OL_ZH_1", "title": "聖經", "author_name": ["Various"], "language": ["chi"], "ebook_access": "no_ebook"},
            {"key": "/works/OL_EN_1", "title": "The Bible", "author_name": ["Various"], "language": ["eng"], "ebook_access": "no_ebook"},
        ],
    }
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get("https://openlibrary.org/search.json").mock(
            side_effect=[httpx.Response(200, json=primary), httpx.Response(200, json=supplement)]
        )
        adapter = _adapter(OpenLibraryAdapter)
        result = await adapter.search(
            AdapterQuery(text="Bible", alternatives=("聖經", "聖書", "Biblia"))
        )
        await adapter.aclose()

    assert route.call_count == 2
    queries = [str(call.request.url.params.get("q", "")) for call in route.calls]
    assert any("Bible" in q and "Biblia" in q for q in queries)
    supplement_queries = [q for q in queries if q.startswith("title:(")]
    assert supplement_queries, queries
    assert "聖經" in supplement_queries[0] and "聖書" in supplement_queries[0]
    # 主查询 + 补充查询合并去重
    assert [record.source_record_id for record in result.records] == ["OL_EN_1", "OL_ZH_1"]
    assert result.records[1].title == "聖經"
    assert result.records[1].language == "zh"


def test_openlibrary_text_variants_quote_when_alias_expanded():
    quoted = OpenLibraryAdapter._text_variants("鼠疫", ("The Plague", "La Peste"))
    assert quoted == '"鼠疫" OR "The Plague" OR "La Peste"'
    plain = OpenLibraryAdapter._text_variants("pride and prejudice")
    assert plain == "pride and prejudice"


@pytest.mark.asyncio
async def test_openlibrary_short_query_returns_empty_without_request():
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get("https://openlibrary.org/search.json").mock(
            return_value=httpx.Response(200, json={"numFound": 0, "docs": []})
        )
        adapter = _adapter(OpenLibraryAdapter)
        result = await adapter.search(AdapterQuery(text="鼠疫"))
        await adapter.aclose()
    assert result.records == []
    # 2 个字符的查询短于 OL 的最小长度（3），不发起会得到 422 的请求
    assert route.call_count == 0


@pytest.mark.asyncio
async def test_openlibrary_isbn_search_uses_isbn_param():
    payload = fixture_json("openlibrary_search.json")
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get("https://openlibrary.org/search.json").mock(
            return_value=httpx.Response(200, json=payload)
        )
        adapter = _adapter(OpenLibraryAdapter)
        result = await adapter.search(AdapterQuery(isbn13="9780141439518"))
        await adapter.aclose()

    assert result.records
    assert "isbn=9780141439518" in str(route.calls[0].request.url)


def test_internetarchive_free_text_query_is_scoped_to_title_and_creator():
    single = InternetArchiveAdapter._build_query(AdapterQuery(text="国史大纲"))
    assert single == (
        '(title:("国史大纲") OR title:("國史大綱") OR creator:("国史大纲") OR creator:("國史大綱"))'
        " AND mediatype:texts"
    )

    multi = InternetArchiveAdapter._build_query(AdapterQuery(text="pride and prejudice"))
    assert multi.count("title:") == 3
    assert multi.count("creator:") == 3
    assert multi.endswith("AND mediatype:texts")

    isbn = InternetArchiveAdapter._build_query(AdapterQuery(isbn13="9780141439518"))
    assert isbn == "isbn:(9780141439518) AND mediatype:texts"


@pytest.mark.asyncio
async def test_internetarchive_maps_collections_to_access_types():
    payload = fixture_json("internetarchive_search.json")
    with respx.mock(assert_all_called=False) as mock:
        mock.get(url__startswith="https://archive.org/advancedsearch.php").mock(
            return_value=httpx.Response(200, json=payload)
        )
        adapter = _adapter(InternetArchiveAdapter)
        result = await adapter.search(AdapterQuery(text="pride and prejudice"))
        await adapter.aclose()

    assert result.total == 3
    lending, open_item, unknown = result.records
    assert lending.source_record_id == "prideandprejudice00aust"
    assert lending.access_points[0].access_type is AccessType.LIBRARY_BORROW
    assert lending.isbn13 == "9780141439518"
    assert lending.formats[:2] == [Format.PDF, Format.EPUB]
    assert lending.subjects
    assert open_item.access_points[0].access_type is AccessType.FREE_DOWNLOAD
    assert unknown.access_points[0].access_type is AccessType.UNKNOWN_ENTITLEMENT


@pytest.mark.asyncio
async def test_openlibrary_queries_both_simplified_and_traditional_variants():
    payload = {
        "numFound": 1,
        "docs": [
            {
                "key": "/works/OL_GSDG_W",
                "title": "國史大綱",
                "author_name": ["錢穆"],
                "first_publish_year": 1940,
                "isbn": [],
                "language": ["chi"],
                "ebook_access": "no_ebook",
                "subject": ["中国历史"],
            }
        ],
    }
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get("https://openlibrary.org/search.json").mock(
            return_value=httpx.Response(200, json=payload)
        )
        adapter = _adapter(OpenLibraryAdapter)
        result = await adapter.search(AdapterQuery(title="国史大纲"))
        await adapter.aclose()

    assert len(result.records) == 1
    record = result.records[0]
    assert record.title == "國史大綱"
    assert record.authors == ["錢穆"]
    assert record.language == "zh"
    assert record.access_points[0].access_type is AccessType.METADATA_ONLY
    sent = route.calls[0].request.url.params["q"]
    assert sent == 'title:("国史大纲" OR "國史大綱")'


@pytest.mark.asyncio
async def test_internetarchive_supplements_cjk_exact_title_results():
    main_payload = {
        "response": {
            "numFound": 2,
            "docs": [
                {
                    "identifier": "some-french-book",
                    "title": "Sur la peste de Tanger",
                    "creator": "Someone",
                    "language": "fre",
                    "collection": ["some"],
                    "format": ["Text PDF"],
                },
                {
                    "identifier": "shui0000camu",
                    "title": "鼠疫",
                    "creator": "卡繆 (Camus, Albert, 1913-1960) 著",
                    "language": "chi",
                    "collection": ["internetarchivebooks", "inlibrary", "printdisabled"],
                    "format": ["Text PDF"],
                },
            ],
        }
    }
    supplement_payload = {
        "response": {
            "numFound": 2,
            "docs": [
                {
                    "identifier": "fanqie-shuyi",
                    "title": "鼠疫",
                    "creator": "加缪",
                    "collection": ["booksbylanguage_chinese"],
                    "format": ["EPUB"],
                },
                {
                    "identifier": "some-french-book",
                    "title": "Sur la peste de Tanger",
                    "creator": "Someone",
                    "language": "fre",
                    "collection": ["some"],
                    "format": ["Text PDF"],
                },
            ],
        }
    }
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get(url__startswith="https://archive.org/advancedsearch.php").mock(
            side_effect=[httpx.Response(200, json=main_payload), httpx.Response(200, json=supplement_payload)]
        )
        adapter = _adapter(InternetArchiveAdapter)
        result = await adapter.search(AdapterQuery(text="鼠疫", page_size=10))
        await adapter.aclose()

    assert route.call_count == 2
    queries = [str(call.request.url.params.get("q", "")) for call in route.calls]
    assert any('title:("鼠疫")' in q and "mediatype:texts" in q for q in queries)
    identifiers = [record.source_record_id for record in result.records]
    # 补充查询命中的中文条目排在前面，且与主查询结果去重
    assert identifiers[0] == "fanqie-shuyi"
    assert identifiers.count("some-french-book") == 1
    assert "shui0000camu" in identifiers
    chinese = next(record for record in result.records if record.source_record_id == "shui0000camu")
    assert chinese.title == "鼠疫"
    assert chinese.access_points[0].access_type is AccessType.LIBRARY_BORROW


@pytest.mark.asyncio
async def test_googlebooks_maps_viewability_sale_and_metadata_only():
    payload = fixture_json("googlebooks_search.json")
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://www.googleapis.com/books/v1/volumes").mock(
            return_value=httpx.Response(200, json=payload)
        )
        adapter = _adapter(GoogleBooksAdapter)
        result = await adapter.search(AdapterQuery(text="pride and prejudice"))
        await adapter.aclose()

    assert result.total == 3
    full_view, sale_only = result.records
    assert full_view.isbn13 == "9780141439518"
    assert full_view.isbn10 == "0141439513"
    assert full_view.published_year == 2003
    types_first = {ap.access_type for ap in full_view.access_points}
    assert AccessType.FREE_ONLINE_READ in types_first
    types_second = {ap.access_type for ap in sale_only.access_points}
    assert AccessType.PURCHASE in types_second
    assert AccessType.METADATA_ONLY in types_second
    purchase = next(ap for ap in sale_only.access_points if ap.access_type is AccessType.PURCHASE)
    assert purchase.price == 9.99 and purchase.currency == "USD"
    assert full_view.cover_url and full_view.cover_url.startswith("https://")


@pytest.mark.asyncio
async def test_doab_oai_sync_maps_metadata_and_access_points():
    xml = fixture_text("doab_oai.xml")
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get("https://directory.doabooks.org/oai/request").mock(
            return_value=httpx.Response(200, text=xml)
        )
        adapter = _adapter(DOABAdapter)
        batch = await adapter.sync_metadata(None)
        await adapter.aclose()

    assert len(batch.records) == 1
    assert batch.next_cursor == "token-2"
    assert batch.done is False
    record = batch.records[0]
    assert record.source_record_id.endswith("100001")
    assert record.title == "Open Knowledge and the Future of Scholarly Books"
    assert record.authors == ["Rivera, Maria"]
    assert record.language == "en"
    assert record.published_year == 2023
    assert record.isbn13 == "9781234567897"
    assert record.doi == "10.1234/doab.2023.001"
    assert record.metadata_license == "CC BY 4.0"
    assert record.access_points[0].access_type is AccessType.FREE_DOWNLOAD
    assert any(ap.format is Format.PDF for ap in record.access_points)
    assert "verb=ListRecords" in str(route.calls[0].request.url)
    assert "metadataPrefix=oai_dc" in str(route.calls[0].request.url)


@pytest.mark.asyncio
async def test_doab_does_not_support_live_search():
    adapter = _adapter(DOABAdapter)
    with pytest.raises(NotSupportedError):
        await adapter.search(AdapterQuery(text="open access"))
    await adapter.aclose()


@pytest.mark.asyncio
async def test_oapen_resumption_token_is_forwarded():
    xml = fixture_text("doab_oai.xml")
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get("https://library.oapen.org/oai/request").mock(
            return_value=httpx.Response(200, text=xml)
        )
        adapter = _adapter(OapenAdapter)
        await adapter.sync_metadata("token-2")
        await adapter.aclose()
    assert "resumptionToken=token-2" in str(route.calls[0].request.url)


@pytest.mark.asyncio
async def test_standardebooks_atom_feed_sync():
    xml = fixture_text("standardebooks_atom.xml")
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://standardebooks.org/feeds/opds/all").mock(
            return_value=httpx.Response(200, text=xml)
        )
        adapter = _adapter(StandardEbooksAdapter)
        batch = await adapter.sync_metadata(None)
        await adapter.aclose()

    assert len(batch.records) == 2
    assert batch.next_cursor == "https://standardebooks.org/feeds/opds/all?page=2"
    first = batch.records[0]
    assert first.source_record_id == "jane-austen/pride-and-prejudice"
    assert first.authors == ["Jane Austen"]
    assert first.language == "en"
    assert first.published_year == 2017
    assert set(first.formats) == {Format.EPUB, Format.MOBI}
    assert all(ap.access_type is AccessType.FREE_DOWNLOAD for ap in first.access_points)
    assert "cover.jpg" in (first.cover_url or "")


@pytest.mark.asyncio
async def test_standardebooks_reports_auth_requirement():
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://standardebooks.org/feeds/opds/all").mock(
            return_value=httpx.Response(401, text="auth required")
        )
        adapter = _adapter(StandardEbooksAdapter)
        with pytest.raises(AdapterError) as excinfo:
            await adapter.sync_metadata(None)
        await adapter.aclose()
    assert excinfo.value.status_code == 401
    assert "credentials" in str(excinfo.value)


@pytest.mark.asyncio
async def test_shuge_search_enriches_top_results():
    search = fixture_json("shuge_search.json")
    detail = fixture_json("shuge_portfolio_129066.json")
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://www.shuge.org/wp-json/wp/v2/search").mock(
            return_value=httpx.Response(200, json=search)
        )
        mock.get("https://www.shuge.org/wp-json/wp/v2/portfolio/129066").mock(
            return_value=httpx.Response(200, json=detail)
        )
        mock.get("https://www.shuge.org/wp-json/wp/v2/portfolio/120001").mock(
            return_value=httpx.Response(404, text="not found")
        )
        adapter = _adapter(ShugeAdapter)
        result = await adapter.search(AdapterQuery(text="史记"))
        await adapter.aclose()

    assert len(result.records) == 2
    first, second = result.records
    assert first.title == "史记菁华录"
    assert first.published_year == 2024
    assert first.description and "姚祖恩" in first.description
    assert first.access_points[0].access_type is AccessType.FREE_ONLINE_READ
    assert second.title == "史记三家注"
    assert second.description is None


MANYCOPIES_SEARCH_PAYLOAD = {
    "rows": [
        {
            "kind": "book",
            "key": "libgenrs:fiction:2293",
            "title": "Pride and Prejudice",
            "author": "Austen, Jane",
            "year": "1813",
            "lang": "English",
            "format": "epub",
            "bytes": 456305,
            "doi": "",
            "status": "seeding",
            "btih": "deadbeefdeadbeefdeadbeefdeadbeefdeadbeef",
            "source_id": "libgenrs:fiction:2293",
            "record_id": "",
        },
        {
            "kind": "article",
            "key": "PMC10338796",
            "title": "Evidence for a memory advantage for prosocial behaviors.",
            "author": "Urban Levy P; Sklenar AM · Brain and behavior · 2023 Jul",
            "year": "2023",
            "lang": "en",
            "format": "pdf",
            "doi": "10.1002/brb3.3096",
            "status": "",
            "btih": "",
            "source_id": "md5:3f1c6c4ddd285422091ab2375daccda9",
            "record_id": "md5:3f1c6c4ddd285422091ab2375daccda9",
        },
        {"kind": "record", "title": "", "author": "", "year": "", "lang": "", "format": "", "doi": ""},
    ],
    "more": False,
}


@pytest.mark.asyncio
async def test_manycopies_search_maps_metadata_only_without_magnet_or_hashes():
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get("https://manycopies.org/find").mock(
            return_value=httpx.Response(200, json=MANYCOPIES_SEARCH_PAYLOAD)
        )
        adapter = _adapter(ManyCopiesAdapter)
        result = await adapter.search(AdapterQuery(text="pride and prejudice", page_size=10))
        await adapter.aclose()
    assert route.call_count == 1
    params = route.calls[0].request.url.params
    assert params["group"] == "catalog"
    assert params["q"] == "pride and prejudice"
    assert params["offset"] == "0"

    assert len(result.records) == 2
    book, article = result.records
    assert book.source_record_id == "libgenrs:fiction:2293"
    assert book.title == "Pride and Prejudice"
    assert book.authors == ["Austen, Jane"]
    assert book.language == "en"
    assert book.published_year == 1813
    assert book.formats == [Format.EPUB]
    assert book.access_points == []  # 无 DOI 的非开放条目：仅书目信息，无下载/种子入口
    assert book.metadata_license == "mixed_item_licenses"
    assert book.extra["preservation_status"] == "seeding"
    # 不暴露 btih / magnet / 文件哈希
    dumped = str(book)
    assert "deadbeef" not in dumped
    assert "magnet:" not in dumped

    assert article.authors == ["Urban Levy P", "Sklenar AM"]
    assert article.doi == "10.1002/brb3.3096"
    assert len(article.access_points) == 1
    ap = article.access_points[0]
    assert ap.access_type is AccessType.METADATA_ONLY
    assert ap.url == "https://doi.org/10.1002/brb3.3096"


@pytest.mark.asyncio
async def test_manycopies_short_and_isbn_queries_do_not_call_network():
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get("https://manycopies.org/find").mock(
            return_value=httpx.Response(200, json={"rows": [], "more": False})
        )
        adapter = _adapter(ManyCopiesAdapter)
        short = await adapter.search(AdapterQuery(text="a"))
        isbn = await adapter.search(AdapterQuery(isbn13="9780141439518"))
        await adapter.aclose()
    assert short.records == [] and isbn.records == []
    assert route.call_count == 0


SYBIL_LIBRARY_PAYLOAD = {
    "books": [
        {
            "id": "pride-prejudice",
            "title": "Pride and Prejudice",
            "author": "Jane Austen",
            "written": "1813",
            "pages": 432,
            "parts": 61,
            "group": "Public-domain classics",
            "groupId": "classics",
            "cover": "assets/covers/pride-prejudice.jpg",
            "source": "Public Domain Library",
            "sourceUrl": "https://www.gutenberg.org/ebooks/1342",
            "license": "Public domain in the USA",
            "translator": "",
            "description": "A novel of manners.",
            "downloadUrl": "https://publicdomainlibrary.org/uploads/attachments/pride-prejudice.epub",
            "repoUrl": "",
            "editionNote": "First edition text",
            "words": 122000,
        },
        {
            "id": "1-enoch",
            "title": "1 Enoch",
            "author": "Multiple authors",
            "written": "c. 300–100 BC",
            "group": "Ancient & religious",
            "groupId": "ancient",
            "cover": "assets/covers/1-enoch.jpg",
            "source": "Project Gutenberg #77935",
            "sourceUrl": "https://www.gutenberg.org/ebooks/77935",
            "license": "Public domain in the USA",
            "translator": "R. H. Charles",
            "description": "Apocalyptic text.",
            "downloadUrl": "",
            "repoUrl": "",
        },
        {
            "id": "a-confession",
            "title": "A Confession",
            "author": "Leo Tolstoy",
            "written": "1879–1882",
            "group": "Existential literature",
            "groupId": "existential",
            "cover": "",
            "source": "Standard Ebooks",
            "sourceUrl": "https://standardebooks.org/ebooks/leo-tolstoy/a-confession/aylmer-maude",
            "license": "Public-domain source text · CC0 edition contributions",
            "translator": "Aylmer Maude",
            "description": "A short meditation.",
            "downloadUrl": "",
            "repoUrl": "https://github.com/standardebooks/leo-tolstoy_a-confession_aylmer-maude",
        },
    ]
}


@pytest.mark.asyncio
async def test_sybil_library_sync_maps_public_domain_metadata_and_paginates():
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get("https://library.sybilsolutions.ai/data/library.json").mock(
            return_value=httpx.Response(200, json=SYBIL_LIBRARY_PAYLOAD)
        )
        adapter = _adapter(SybilLibraryAdapter, options={"batch_size": 2})
        first = await adapter.sync_metadata(None)
        second = await adapter.sync_metadata(first.next_cursor)
        await adapter.aclose()

    assert route.call_count == 2
    assert first.done is False and first.next_cursor == "offset:2"
    assert [r.source_record_id for r in first.records] == ["pride-prejudice", "1-enoch"]
    assert second.done is True and second.next_cursor is None
    assert [r.source_record_id for r in second.records] == ["a-confession"]

    pride = first.records[0]
    assert pride.title == "Pride and Prejudice"
    assert pride.authors == ["Jane Austen"]
    assert pride.language == "en"
    assert pride.published_year == 1813
    assert pride.subjects == ["Public-domain classics"]
    assert pride.description == "A novel of manners."
    assert pride.cover_url == "https://library.sybilsolutions.ai/assets/covers/pride-prejudice.jpg"
    assert pride.metadata_license == "public_domain"
    assert pride.source_url == "https://www.gutenberg.org/ebooks/1342"
    assert pride.formats == [Format.EPUB]
    types = {ap.access_type: ap for ap in pride.access_points}
    assert types[AccessType.FREE_DOWNLOAD].url.endswith("pride-prejudice.epub")
    assert types[AccessType.FREE_DOWNLOAD].format is Format.EPUB
    assert types[AccessType.FREE_ONLINE_READ].url == "https://www.gutenberg.org/ebooks/1342"
    assert pride.extra["license"] == "Public domain in the USA"
    assert pride.extra["edition_note"] == "First edition text"

    enoch = first.records[1]
    assert enoch.authors == []  # 占位作者不参与作者身份匹配
    assert enoch.translators == ["R. H. Charles"]
    assert enoch.published_year is None  # 公元前年代不解析为出版年
    assert [ap.access_type for ap in enoch.access_points] == [AccessType.FREE_ONLINE_READ]
    assert enoch.formats == []

    confession = second.records[0]
    assert confession.published_year == 1879  # 年代范围取首个公元年份
    assert confession.translators == ["Aylmer Maude"]
    assert confession.source_url.startswith("https://standardebooks.org/")
    assert [ap.access_type for ap in confession.access_points] == [AccessType.FREE_ONLINE_READ]


VERIFIED_LINKS_YAML = """resources:
  - id: kobo-tw-shengbide-zangli
    title: "聖彼得的送葬隊伍"
    aliases: ["圣彼得的葬礼", "聖彼得的葬禮", "ペテロの葬列"]
    authors: ["宮部美幸"]
    author_aliases: ["宫部美雪"]
    language: zh
    publisher: Kobo
    source_url: https://www.kobo.com/tw/zh/ebook/WJDU5pBIGDaSYLdf4zp7mA
    metadata_license: curated_manual_verification
    access_points:
      - access_type: purchase
        url: https://www.kobo.com/tw/zh/ebook/WJDU5pBIGDaSYLdf4zp7mA
        format: unknown
        region: TW
        requires_auth: true
        drm_free: null
  - id: hyread-tw-shengbide-zangli
    title: "聖彼得的送葬隊伍"
    aliases: ["圣彼得的葬礼", "聖彼得的葬禮", "ペテロの葬列"]
    authors: ["宮部美幸"]
    author_aliases: ["宫部美雪"]
    language: zh
    publisher: HyRead ebook
    source_url: https://ebook.hyread.com.tw/bookDetail.jsp?id=337063
    metadata_license: curated_manual_verification
    access_points:
      - access_type: library_borrow
        url: https://ebook.hyread.com.tw/bookDetail.jsp?id=337063
        format: unknown
        region: TW
        requires_auth: true
        drm_free: null
"""


@pytest.mark.asyncio
async def test_verified_links_matches_alias_and_maps_explicit_conditions(tmp_path):
    path = tmp_path / "verified_resources.yaml"
    path.write_text(VERIFIED_LINKS_YAML, encoding="utf-8")
    adapter = _adapter(VerifiedLinksAdapter, options={"resources_path": str(path)})
    try:
        result = await adapter.search(AdapterQuery(text="圣彼得的葬礼", alternatives=("聖彼得的送葬隊伍",)))
        by_id = {record.source_record_id: record for record in result.records}
        assert set(by_id) == {"kobo-tw-shengbide-zangli", "hyread-tw-shengbide-zangli"}
        kobo = by_id["kobo-tw-shengbide-zangli"]
        assert kobo.title == "聖彼得的送葬隊伍"
        assert kobo.source_url == "https://www.kobo.com/tw/zh/ebook/WJDU5pBIGDaSYLdf4zp7mA"
        assert kobo.access_points[0].access_type is AccessType.PURCHASE
        assert kobo.access_points[0].region == "TW"
        assert kobo.access_points[0].requires_auth is True
        assert kobo.access_points[0].drm_free is None
        assert all(ap.access_type is not AccessType.FREE_DOWNLOAD for ap in kobo.access_points)
        hyread = by_id["hyread-tw-shengbide-zangli"]
        assert hyread.access_points[0].access_type is AccessType.LIBRARY_BORROW
        assert hyread.access_points[0].url == "https://ebook.hyread.com.tw/bookDetail.jsp?id=337063"
    finally:
        await adapter.aclose()
