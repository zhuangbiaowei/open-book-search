from __future__ import annotations

import pytest
from obs_api.ingest import IngestService
from obs_core.models import (
    AccessStatus,
    AccessType,
    AdapterAccessPoint,
    AdapterRecord,
    AdapterSearchResult,
    AvailabilityResult,
    Format,
    SyncBatch,
)
from obs_core.ulid import new_ulid

from tests.integration.conftest import disable_live_network

pytestmark = pytest.mark.integration


def _pride_gutenberg(**overrides) -> AdapterRecord:
    base = dict(
        source_id="gutenberg",
        source_record_id="1342",
        title="Pride and Prejudice",
        authors=["Austen, Jane"],
        language="en",
        subjects=["Courtship -- Fiction", "England -- Fiction"],
        formats=[Format.EPUB, Format.TXT],
        access_points=[
            AdapterAccessPoint(
                access_type=AccessType.FREE_DOWNLOAD,
                url="https://www.gutenberg.org/ebooks/1342.epub3.images",
                format=Format.EPUB,
                drm_free=True,
            )
        ],
        metadata_license="public_domain",
        source_url="https://www.gutenberg.org/ebooks/1342",
    )
    base.update(overrides)
    return AdapterRecord(**base)  # type: ignore[arg-type]


def _pride_openlibrary(**overrides) -> AdapterRecord:
    base = dict(
        source_id="openlibrary",
        source_record_id="OL66554W",
        title="Pride and Prejudice",
        authors=["Jane Austen"],
        language="en",
        published_year=1813,
        isbn13="9780141439518",
        subjects=["Courtship", "Fiction"],
        access_points=[
            AdapterAccessPoint(
                access_type=AccessType.FREE_ONLINE_READ,
                url="https://archive.org/details/prideandprejudice00aust",
            )
        ],
        metadata_license="cc0",
        source_url="https://openlibrary.org/works/OL66554W",
        cover_url="https://covers.openlibrary.org/b/id/1067072-M.jpg",
    )
    base.update(overrides)
    return AdapterRecord(**base)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 基础接口
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_root_and_health(client):
    root = await client.get("/")
    assert root.status_code == 200
    assert root.json()["name"] == "OpenBookSearch"
    health = await client.get("/api/v1/health")
    assert health.status_code == 200
    payload = health.json()
    assert payload["status"] == "ok"
    assert payload["checks"]["db"] == "ok"
    assert payload["mode"] == "private"
    healthz = await client.get("/healthz")
    assert healthz.json() == {"status": "ok"}


@pytest.mark.asyncio
async def test_search_requires_a_query(client):
    response = await client.get("/api/v1/search")
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "OBS-QRY-001"
    assert error["trace_id"]


@pytest.mark.asyncio
async def test_search_validation_error_shape(client):
    response = await client.get("/api/v1/search", params={"q": "x", "page_size": 500})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "OBS-REQ-001"
    assert error["details"]["errors"]


@pytest.mark.asyncio
async def test_unknown_work_returns_structured_404(client):
    response = await client.get("/api/v1/works/NOPE")
    assert response.status_code == 404
    body = response.json()["error"]
    assert body["code"] == "OBS-WORK-404"
    edition = await client.get("/api/v1/editions/NOPE")
    assert edition.status_code == 404
    assert edition.json()["error"]["code"] == "OBS-EDITION-404"


# ---------------------------------------------------------------------------
# 搜索 → 归并 → 详情
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ingest_dedupes_same_work_and_search_returns_single_result(container, client):
    disable_live_network(container)
    results = await container.ingest.ingest_records(
        [_pride_gutenberg(), _pride_openlibrary()], actor="test"
    )
    assert len(results) == 2
    assert results[0].created_work is True
    assert results[1].created_work is False
    assert results[0].work_id == results[1].work_id
    assert results[1].decision_type == "auto_merge"
    assert await container.index.count() == 1

    response = await client.get("/api/v1/search", params={"q": "pride and prejudice"})
    assert response.status_code == 200
    payload = response.json()
    assert len(payload["results"]) == 1
    assert payload["partial"] is False
    assert payload["failed_sources"] == []
    item = payload["results"][0]
    assert item["title"] == "Pride and Prejudice"
    assert item["authors"] == ["jane austen"]
    assert set(item["source_ids"]) == {"gutenberg", "openlibrary"}
    assert item["access_summary"]["free_download"] == 1
    assert item["access_summary"]["free_online_read"] == 1
    # 获取方式优先级：在线阅读 > 免费下载（同一著作同时有两种入口时主入口选在线阅读）
    assert item["primary_access"]["access_type"] == "free_online_read"
    assert item["available_formats"] == ["epub"]
    assert payload["rank_config_version"] == "v2"
    assert payload["timings_ms"]["total"] >= 0


@pytest.mark.asyncio
async def test_isbn_search_marks_matched_edition_and_detail_expands_versions(container, client):
    disable_live_network(container)
    results = await container.ingest.ingest_records([_pride_gutenberg(), _pride_openlibrary()])
    work_id = results[0].work_id

    search = await client.get("/api/v1/search", params={"isbn": "978-0-14-143951-8", "explain": "true"})
    assert search.status_code == 200
    payload = search.json()
    assert len(payload["results"]) == 1
    result = payload["results"][0]
    assert result["score"]["identifier_exact"] is True
    assert result["score"]["version"] == "v2"
    assert result["matched_edition_id"] == results[1].edition_id

    detail = await client.get(f"/api/v1/works/{work_id}")
    assert detail.status_code == 200
    work = detail.json()
    assert work["title"] == "Pride and Prejudice"
    assert work["first_published_year"] == 1813
    assert work["cover_url"].startswith("https://covers.openlibrary.org/")
    assert len(work["editions"]) == 2
    assert {s["source_id"] for s in work["metadata_sources"]} == {"gutenberg", "openlibrary"}
    access_points = [
        ap
        for edition in work["editions"]
        for resource in edition["resources"]
        for ap in resource["access_points"]
    ]
    assert {ap["access_type"] for ap in access_points} == {"free_download", "free_online_read"}
    assert all(ap["access_type_label"] for ap in access_points)
    assert all(ap["last_checked_at"] is None for ap in access_points)

    edition = await client.get(f"/api/v1/editions/{results[0].edition_id}")
    assert edition.status_code == 200
    assert edition.json()["edition_id"] == results[0].edition_id


@pytest.mark.asyncio
async def test_live_federation_results_are_ingested_and_partial_failures_reported(container, client):
    for adapter in container.registry.live():

        async def fake_search(query, _adapter=adapter):
            if _adapter.source_id == "gutenberg":
                return AdapterSearchResult(source_id="gutenberg", records=[_pride_gutenberg()])
            if _adapter.source_id == "openlibrary":
                from obs_adapters.base import AdapterError

                raise AdapterError("boom", _adapter.source_id)
            return AdapterSearchResult(source_id=_adapter.source_id, records=[])

        adapter.search = fake_search  # type: ignore[method-assign]

    response = await client.get("/api/v1/search", params={"q": "pride and prejudice"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["partial"] is True
    assert payload["failed_sources"] == ["openlibrary"]
    assert len(payload["results"]) == 1
    assert payload["results"][0]["source_ids"] == ["gutenberg"]
    # 实时结果同步落库并进入索引
    assert await container.index.count() == 1
    again = await client.get("/api/v1/search", params={"q": "pride and prejudice"})
    assert again.status_code == 200
    assert len(again.json()["results"]) == 1


@pytest.mark.asyncio
async def test_irrelevant_live_results_are_filtered_and_not_ingested(container, client):
    """全字段命中噪声（如 Internet Archive OCR 全文命中）不得展示也不得写入本地索引。"""

    def junk_ia_record() -> AdapterRecord:
        return AdapterRecord(
            source_id="internetarchive",
            source_record_id="jiaoyu-zazhi-1936-26-4",
            title="教育雜誌 1936.04 第二十六卷第四號",
            authors=["商務印書館"],
            language="zh",
            description="本期登载《国史大纲》书评一则。",
            formats=[Format.PDF],
            access_points=[
                AdapterAccessPoint(
                    access_type=AccessType.UNKNOWN_ENTITLEMENT,
                    url="https://archive.org/details/jiaoyu-zazhi-1936-26-4",
                    format=Format.PDF,
                )
            ],
            metadata_license="cc0_or_item_license",
        )

    def related_ia_record() -> AdapterRecord:
        return AdapterRecord(
            source_id="internetarchive",
            source_record_id="guo-shi-da-gang-1940",
            title="国史大纲",
            authors=["钱穆"],
            language="zh",
            published_year=1940,
            formats=[Format.PDF],
            access_points=[
                AdapterAccessPoint(
                    access_type=AccessType.LIBRARY_BORROW,
                    url="https://archive.org/details/guo-shi-da-gang-1940",
                    format=Format.PDF,
                    requires_auth=True,
                )
            ],
            metadata_license="cc0_or_item_license",
        )

    for adapter in container.registry.live():

        async def fake_search(query, _adapter=adapter):
            if _adapter.source_id == "internetarchive":
                return AdapterSearchResult(
                    source_id="internetarchive",
                    records=[junk_ia_record(), related_ia_record()],
                )
            return AdapterSearchResult(source_id=_adapter.source_id, records=[])

        adapter.search = fake_search  # type: ignore[method-assign]

    response = await client.get("/api/v1/search", params={"q": "国史大纲"})
    assert response.status_code == 200
    payload = response.json()
    assert [item["title"] for item in payload["results"]] == ["国史大纲"]
    assert payload["results"][0]["source_ids"] == ["internetarchive"]
    assert await container.index.count() == 1
    async with container.session_factory() as session:
        from obs_api.models import Work
        from sqlalchemy import func, select

        assert (await session.execute(select(func.count()).select_from(Work))).scalar_one() == 1


@pytest.mark.asyncio
async def test_query_without_matching_live_or_index_results_returns_empty(container, client):
    for adapter in container.registry.live():

        async def fake_search(query, _adapter=adapter):
            if _adapter.source_id == "internetarchive":
                return AdapterSearchResult(
                    source_id="internetarchive",
                    records=[
                        AdapterRecord(
                            source_id="internetarchive",
                            source_record_id="noise-1",
                            title="E 军事",
                            authors=[],
                            language="zh",
                            formats=[Format.PDF],
                            access_points=[
                                AdapterAccessPoint(
                                    access_type=AccessType.UNKNOWN_ENTITLEMENT,
                                    url="https://archive.org/details/noise-1",
                                    format=Format.PDF,
                                )
                            ],
                            metadata_license="cc0_or_item_license",
                        )
                    ],
                )
            return AdapterSearchResult(source_id=_adapter.source_id, records=[])

        adapter.search = fake_search  # type: ignore[method-assign]

    response = await client.get("/api/v1/search", params={"q": "国史大纲"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["results"] == []
    assert payload["partial"] is False
    assert await container.index.count() == 0


@pytest.mark.asyncio
async def test_traditional_title_matches_simplified_query(container, client):
    disable_live_network(container)
    record = AdapterRecord(
        source_id="openlibrary",
        source_record_id="OL_GSDG_W",
        title="國史大綱",
        authors=["錢穆"],
        language="chi",
        published_year=1940,
        access_points=[
            AdapterAccessPoint(
                access_type=AccessType.METADATA_ONLY,
                url="https://openlibrary.org/works/OL_GSDG_W",
            )
        ],
        metadata_license="cc0",
        source_url="https://openlibrary.org/works/OL_GSDG_W",
    )
    results = await container.ingest.ingest_records([record])
    assert results[0].work_id

    response = await client.get("/api/v1/search", params={"q": "国史大纲"})
    assert response.status_code == 200
    payload = response.json()
    assert len(payload["results"]) == 1
    item = payload["results"][0]
    assert item["title"] == "國史大綱"
    assert item["authors"] == ["钱穆"]
    assert item["languages"] == ["zh"]
    assert item["access_summary"] == {"metadata_only": 1}


@pytest.mark.asyncio
async def test_dedupe_merges_duplicate_works_and_redirects(container, client):
    from obs_api.dedupe import merge_duplicate_works
    from obs_api.models import Edition, Work, WorkMerge
    from sqlalchemy import select

    async with container.session_factory() as session:
        w1 = Work(
            id=new_ulid(),
            title="國史大綱",
            sort_title="国史大纲",
            title_norm="国史大纲",
            authors=["钱穆"],
            languages=["zh"],
            subjects=[],
            identifiers=[],
            first_published_year=1956,
        )
        w2 = Work(
            id=new_ulid(),
            title="國史大綱",
            sort_title="国史大纲",
            title_norm="国史大纲",
            authors=["钱穆"],
            languages=["zh"],
            subjects=["中国历史"],
            identifiers=[],
            first_published_year=1964,
        )
        session.add_all([w1, w2])
        await session.flush()
        e1 = Edition(id=new_ulid(), work_id=w1.id, title="國史大綱", language="zh", fingerprint="国史大纲|钱穆")
        e2 = Edition(id=new_ulid(), work_id=w2.id, title="國史大綱", language="zh", fingerprint="国史大纲|钱穆")
        session.add_all([e1, e2])
        await session.commit()
        w1_id, w2_id, e1_id, e2_id = w1.id, w2.id, e1.id, e2.id

    dry = await merge_duplicate_works(container.session_factory, container.index, dry_run=True)
    assert dry["groups"] == 1 and dry["merged_works"] == 0

    result = await merge_duplicate_works(container.session_factory, container.index)
    assert result["groups"] == 1
    assert result["merged_works"] == 1
    assert result["details"][0]["primary_work_id"] == w1_id

    async with container.session_factory() as session:
        works = (await session.execute(select(Work))).scalars().all()
        assert [work.id for work in works] == [w1_id]
        editions = (await session.execute(select(Edition))).scalars().all()
        assert {edition.id for edition in editions} == {e1_id, e2_id}
        assert all(edition.work_id == w1_id for edition in editions)
        merged = await session.get(WorkMerge, w2_id)
        assert merged is not None and merged.target_work_id == w1_id
    assert await container.index.count() == 1

    redirect = await client.get(f"/api/v1/works/{w2_id}")
    assert redirect.status_code == 200
    assert redirect.json()["work_id"] == w1_id
    assert redirect.json()["redirected_from"] == w2_id


@pytest.mark.asyncio
async def test_live_search_records_source_health_including_quota(container, client):
    from obs_adapters.base import AdapterError

    disable_live_network(container)
    google = container.registry.get("googlebooks")
    assert google is not None

    async def quota_search(query):
        raise AdapterError("rate limited: https://www.googleapis.com/books/v1/volumes", "googlebooks", 429)

    google.search = quota_search  # type: ignore[method-assign]
    response = await client.get("/api/v1/search", params={"q": "pride and prejudice"})
    assert response.status_code == 200
    assert "googlebooks" in response.json()["failed_sources"]

    sources = {s["id"]: s for s in (await client.get("/api/v1/sources")).json()["sources"]}
    assert sources["googlebooks"]["health"]["status"] == "quota"
    assert "rate limited" in (sources["googlebooks"]["health"]["last_error"] or "")
    assert sources["gutenberg"]["health"]["status"] == "ok"

    # 冷却期内：该源被自动跳过（不再请求、不计入 failed_sources，partial=false）
    calls = {"count": 0}

    async def counting_ok_search(query):
        calls["count"] += 1
        return AdapterSearchResult(source_id="googlebooks", records=[])

    google.search = counting_ok_search  # type: ignore[method-assign]
    skipped_response = await client.get("/api/v1/search", params={"q": "pride and prejudice"})
    skipped_payload = skipped_response.json()
    assert skipped_payload["failed_sources"] == []
    assert skipped_payload["skipped_sources"] == ["googlebooks"]
    assert skipped_payload["partial"] is False
    assert calls["count"] == 0  # 冷却期内没有发起请求
    sources = {s["id"]: s for s in (await client.get("/api/v1/sources")).json()["sources"]}
    assert sources["googlebooks"]["health"]["status"] == "quota"  # 健康状态保持上次失败原因

    # 冷却期结束后重试成功 → 健康恢复 ok
    container.search_service._source_cooldown.clear()
    await client.get("/api/v1/search", params={"q": "pride and prejudice"})
    assert calls["count"] == 1
    sources = {s["id"]: s for s in (await client.get("/api/v1/sources")).json()["sources"]}
    assert sources["googlebooks"]["health"]["status"] == "ok"
    assert sources["googlebooks"]["health"]["last_error"] is None


@pytest.mark.asyncio
async def test_pinyin_search_matches_chinese_titles_by_full_pinyin_and_initials(container, client):
    disable_live_network(container)
    record = AdapterRecord(
        source_id="openlibrary",
        source_record_id="OL_GSDG_PY",
        title="國史大綱",
        authors=["錢穆"],
        language="chi",
        published_year=1940,
        access_points=[
            AdapterAccessPoint(
                access_type=AccessType.METADATA_ONLY,
                url="https://openlibrary.org/works/OL_GSDG_PY",
            )
        ],
        metadata_license="cc0",
        source_url="https://openlibrary.org/works/OL_GSDG_PY",
    )
    await container.ingest.ingest_records([record])

    for pinyin_query in ("guo shi da gang", "guoshidagang", "gsdg"):
        response = await client.get("/api/v1/search", params={"q": pinyin_query})
        assert response.status_code == 200
        payload = response.json()
        assert [item["title"] for item in payload["results"]] == ["國史大綱"], pinyin_query

    miss = await client.get("/api/v1/search", params={"q": "hongloumeng"})
    assert miss.json()["results"] == []


@pytest.mark.asyncio
async def test_alias_table_merges_translations_and_matches_either_language(container, client):
    disable_live_network(container)
    english = AdapterRecord(
        source_id="gutenberg",
        source_record_id="34901",
        title="On Liberty",
        authors=["Mill, John Stuart"],
        language="en",
        published_year=1859,
        formats=[Format.EPUB],
        access_points=[
            AdapterAccessPoint(
                access_type=AccessType.FREE_DOWNLOAD,
                url="https://www.gutenberg.org/ebooks/34901.epub",
                format=Format.EPUB,
            )
        ],
        metadata_license="public_domain",
    )
    chinese = AdapterRecord(
        source_id="openlibrary",
        source_record_id="OL_LIBERTY_ZH",
        title="论自由",
        authors=["约翰·穆勒"],
        language="zh",
        published_year=2020,
        access_points=[
            AdapterAccessPoint(
                access_type=AccessType.METADATA_ONLY,
                url="https://openlibrary.org/works/OL_LIBERTY_ZH",
            )
        ],
        metadata_license="cc0",
    )
    results = await container.ingest.ingest_records([english, chinese])
    assert results[0].work_id == results[1].work_id
    assert results[1].created_work is False
    assert results[1].decision_type == "auto_merge"

    for query in ("论自由", "On Liberty", "群己权界论"):
        response = await client.get("/api/v1/search", params={"q": query})
        assert response.status_code == 200
        items = response.json()["results"]
        assert len(items) == 1, query
        assert items[0]["source_ids"] == ["gutenberg", "openlibrary"]


@pytest.mark.asyncio
async def test_author_pinyin_and_alias_matching_across_scripts(container, client):
    disable_live_network(container)
    record_cn = AdapterRecord(
        source_id="openlibrary",
        source_record_id="OL_GSDG_CN",
        title="國史大綱",
        authors=["錢穆"],
        language="chi",
        published_year=1940,
        access_points=[
            AdapterAccessPoint(
                access_type=AccessType.METADATA_ONLY,
                url="https://openlibrary.org/works/OL_GSDG_CN",
            )
        ],
        metadata_license="cc0",
    )
    record_romanized = AdapterRecord(
        source_id="openlibrary",
        source_record_id="OL_GSDG_EN",
        title="国史大纲",
        authors=["Mu Qian"],
        language="zh",
        published_year=1956,
        access_points=[
            AdapterAccessPoint(
                access_type=AccessType.METADATA_ONLY,
                url="https://openlibrary.org/works/OL_GSDG_EN",
            )
        ],
        metadata_license="cc0",
    )
    results = await container.ingest.ingest_records([record_cn, record_romanized])
    assert results[0].work_id == results[1].work_id
    assert results[1].decision_type == "auto_merge"

    # 作者别名（孙武 ↔ Sun Tzu）可用于作者检索
    sun_tzu = AdapterRecord(
        source_id="gutenberg",
        source_record_id="sunzi",
        title="The Art of War",
        authors=["Sun Tzu"],
        language="en",
        access_points=[
            AdapterAccessPoint(
                access_type=AccessType.FREE_DOWNLOAD,
                url="https://www.gutenberg.org/ebooks/132.epub",
            )
        ],
        metadata_license="public_domain",
    )
    await container.ingest.ingest_records([sun_tzu])
    response = await client.get("/api/v1/search", params={"author": "孙武"})
    assert response.status_code == 200
    titles = [item["title"] for item in response.json()["results"]]
    assert "The Art of War" in titles


@pytest.mark.asyncio
async def test_multilingual_search_prefers_input_language_then_access_tier(container, client):
    """输入英文 Bible：先英文版（在线阅读 > 下载 > 仅书目），再其它语言译本（聖經 / Biblia）。"""
    disable_live_network(container)
    records = [
        AdapterRecord(
            source_id="openlibrary",
            source_record_id="OL_BIBLE_EN_META",
            title="Bible",
            authors=[],
            language="en",
            access_points=[
                AdapterAccessPoint(
                    access_type=AccessType.METADATA_ONLY,
                    url="https://openlibrary.org/works/OL_BIBLE_EN_META",
                )
            ],
            metadata_license="cc0",
        ),
        AdapterRecord(
            source_id="gutenberg",
            source_record_id="999001",
            title="Bible",
            authors=[],
            language="en",
            access_points=[
                AdapterAccessPoint(
                    access_type=AccessType.FREE_DOWNLOAD,
                    url="https://www.gutenberg.org/ebooks/999001.epub3.images",
                    format=Format.EPUB,
                )
            ],
            metadata_license="public_domain",
        ),
        AdapterRecord(
            source_id="internetarchive",
            source_record_id="bible-en-read",
            title="Bible",
            authors=[],
            language="en",
            access_points=[
                AdapterAccessPoint(
                    access_type=AccessType.FREE_ONLINE_READ,
                    url="https://archive.org/details/bible-en-read",
                )
            ],
            metadata_license="cc0_or_item_license",
        ),
        AdapterRecord(
            source_id="openlibrary",
            source_record_id="OL_BIBLE_ZH",
            title="聖經",
            authors=[],
            language="zh",
            access_points=[
                AdapterAccessPoint(
                    access_type=AccessType.FREE_ONLINE_READ,
                    url="https://archive.org/details/bible-zh",
                )
            ],
            metadata_license="cc0",
        ),
        AdapterRecord(
            source_id="openlibrary",
            source_record_id="OL_BIBLIA",
            title="Biblia",
            authors=[],
            language="es",
            access_points=[
                AdapterAccessPoint(
                    access_type=AccessType.METADATA_ONLY,
                    url="https://openlibrary.org/works/OL_BIBLIA",
                )
            ],
            metadata_license="cc0",
        ),
    ]
    await container.ingest.ingest_records(records)

    response = await client.get("/api/v1/search", params={"q": "Bible"})
    assert response.status_code == 200
    items = response.json()["results"]
    assert [item["title"] for item in items] == ["Bible", "Bible", "Bible", "聖經", "Biblia"]
    english_access_types = [item["primary_access"]["access_type"] for item in items[:3]]
    assert english_access_types == ["free_online_read", "free_download", "metadata_only"]
    assert all(item["languages"] == ["en"] for item in items[:3])
    assert items[3]["languages"] == ["zh"]
    assert items[4]["languages"] == ["es"]

    # 输入中文「聖經」：中文版排最前
    zh_response = await client.get("/api/v1/search", params={"q": "聖經"})
    zh_items = zh_response.json()["results"]
    assert zh_items[0]["title"] == "聖經"
    assert zh_items[0]["languages"] == ["zh"]


@pytest.mark.asyncio
async def test_swarmholler_local_catalog_results_are_ingested_and_searchable(container, client, tmp_path):
    """本地 Swarmholler 索引：arXiv 开放条目给在线阅读入口，Z-Library 条目仅书目信息（无下载链接）。"""
    from tests.helpers import build_swarmholler_catalog

    catalog_dir = build_swarmholler_catalog(tmp_path / "swarmholler")
    for adapter in container.registry.live():
        if adapter.source_id == "swarmholler":
            adapter.config.options["catalog_dir"] = str(catalog_dir)
            adapter.config.options["catalog_dir_env"] = None
            adapter._catalog_rows_cache = None  # type: ignore[attr-defined]
        else:
            adapter.config.enabled = False

    arxiv_response = await client.get("/api/v1/search", params={"q": "Attention Is All You Need"})
    assert arxiv_response.status_code == 200
    payload = arxiv_response.json()
    assert payload["partial"] is False
    assert len(payload["results"]) == 1
    item = payload["results"][0]
    assert item["title"] == "Attention Is All You Need"
    assert item["source_ids"] == ["swarmholler"]
    assert item["primary_access"]["access_type"] == "free_online_read"
    assert item["primary_access"]["url"] == "https://arxiv.org/abs/2101.00001"

    # Z-Library 快照条目：仅书目信息（没有任何下载/阅读入口）
    zlib_response = await client.get("/api/v1/search", params={"q": "Pride and Prejudice"})
    assert zlib_response.status_code == 200
    zlib_items = zlib_response.json()["results"]
    assert [r["title"] for r in zlib_items] == ["Pride and Prejudice"]
    assert zlib_items[0]["access_points"] == []
    assert zlib_items[0]["primary_access"] is None
    assert zlib_items[0]["available_formats"] == ["epub"]

    detail = await client.get(f"/api/v1/works/{zlib_items[0]['work_id']}")
    assert detail.status_code == 200
    body = detail.json()
    assert {s["source_id"] for s in body["metadata_sources"]} == {"swarmholler"}
    assert body["metadata_sources"][0]["name"] == "Swarmholler 本地目录"


@pytest.mark.asyncio
async def test_alias_recalls_the_plague_from_chinese_query_and_author(container, client):
    """输入中文「鼠疫」/作者「加缪」应召回 La Peste / The Plague（跨语言别名 + 作者别名）。"""
    disable_live_network(container)
    record = AdapterRecord(
        source_id="internetarchive",
        source_record_id="lapeste-camus",
        title="La Peste",
        authors=["Camus, Albert"],
        language="fre",
        published_year=1947,
        access_points=[
            AdapterAccessPoint(
                access_type=AccessType.LIBRARY_BORROW,
                url="https://archive.org/details/lapeste-camus",
                requires_auth=True,
            )
        ],
        metadata_license="cc0_or_item_license",
    )
    await container.ingest.ingest_records([record])

    by_title = await client.get("/api/v1/search", params={"q": "鼠疫"})
    assert by_title.status_code == 200
    items = by_title.json()["results"]
    assert [item["title"] for item in items] == ["La Peste"]
    assert items[0]["languages"] == ["fr"]
    assert items[0]["primary_access"]["access_type"] == "library_borrow"

    by_author = await client.get("/api/v1/search", params={"author": "加缪"})
    assert by_author.status_code == 200
    assert [item["title"] for item in by_author.json()["results"]] == ["La Peste"]


@pytest.mark.asyncio
async def test_translation_lookup_fallback_when_no_results(container, client):
    """别名表未命中且结果为空时：用翻译查找补全其它语言书名并重试一次。"""
    disable_live_network(container)
    await container.ingest.ingest_records(
        [
            AdapterRecord(
                source_id="openlibrary",
                source_record_id="OL_RARE_EN",
                title="Zzz Rare English Title",
                authors=["Doe, Jane"],
                language="en",
                access_points=[
                    AdapterAccessPoint(
                        access_type=AccessType.METADATA_ONLY,
                        url="https://openlibrary.org/works/OL_RARE_EN",
                    )
                ],
                metadata_license="cc0",
            )
        ]
    )

    calls: list[tuple[str, str | None]] = []

    class FakeTranslation:
        async def translate_title(self, text: str, *, language: str | None = None) -> list[str]:
            calls.append((text, language))
            if text == "测试译名查询":
                return ["Zzz Rare English Title"]
            return []

    container.search_service.translation = FakeTranslation()
    response = await client.get("/api/v1/search", params={"q": "测试译名查询"})
    assert response.status_code == 200
    payload = response.json()
    assert calls == [("测试译名查询", "zh")]
    assert [item["title"] for item in payload["results"]] == ["Zzz Rare English Title"]
    assert payload["translated_variants"] == ["Zzz Rare English Title"]
    assert "translation_lookup" in payload["timings_ms"]

    # 无翻译结果时保持空结果（不报错）
    empty_response = await client.get("/api/v1/search", params={"q": "另一个不存在的书名"})
    assert empty_response.status_code == 200
    assert empty_response.json()["results"] == []


@pytest.mark.asyncio
async def test_reverse_pinyin_matches_romanized_chinese_title(container, client):
    """中文查询应召回拉丁转写的中文书名（如 福尔摩斯 ↔ Fu er mo si tan an ji）。"""
    disable_live_network(container)
    await container.ingest.ingest_records(
        [
            AdapterRecord(
                source_id="openlibrary",
                source_record_id="OL_FUERMOSI",
                title="Fu er mo si tan an ji",
                authors=["Arthur Conan Doyle"],
                language="chi",
                access_points=[
                    AdapterAccessPoint(
                        access_type=AccessType.LIBRARY_BORROW,
                        url="https://openlibrary.org/works/OL_FUERMOSI",
                        requires_auth=True,
                    )
                ],
                metadata_license="cc0",
            )
        ]
    )
    response = await client.get("/api/v1/search", params={"q": "福尔摩斯"})
    assert response.status_code == 200
    items = response.json()["results"]
    assert [item["title"] for item in items] == ["Fu er mo si tan an ji"]
    assert items[0]["languages"] == ["zh"]

    # 英文原名查询也能通过别名召回中文（或英文）作品
    en_response = await client.get("/api/v1/search", params={"q": "Sherlock Holmes"})
    assert en_response.status_code == 200
    assert [item["title"] for item in en_response.json()["results"]] == ["Fu er mo si tan an ji"]


@pytest.mark.asyncio
async def test_access_type_and_format_filters(container, client):
    disable_live_network(container)
    await container.ingest.ingest_records([_pride_gutenberg(), _pride_openlibrary()])

    free = await client.get("/api/v1/search", params={"q": "pride", "access_type": "free_download"})
    assert free.status_code == 200
    assert len(free.json()["results"]) == 1

    borrow = await client.get("/api/v1/search", params={"q": "pride", "access_type": "library_borrow"})
    assert borrow.status_code == 200
    assert borrow.json()["results"] == []

    pdf = await client.get("/api/v1/search", params={"q": "pride", "format": "pdf"})
    assert pdf.status_code == 200
    assert pdf.json()["results"] == []


@pytest.mark.asyncio
async def test_sort_by_availability_and_year(container, client):
    disable_live_network(container)
    await container.ingest.ingest_records(
        [
            _pride_gutenberg(),
            _pride_openlibrary(),
            AdapterRecord(
                source_id="googlebooks",
                source_record_id="gb1",
                title="Pride and Prejudice",
                authors=["Jane Austen"],
                language="en",
                published_year=2003,
                isbn13="9780141439518",
                access_points=[
                    AdapterAccessPoint(
                        access_type=AccessType.PURCHASE,
                        url="https://play.google.com/store/books/details?id=gb1",
                        price=9.99,
                        currency="USD",
                    )
                ],
                metadata_license="google_books_api_terms",
            ),
        ]
    )
    for sort in ("relevance", "availability", "year"):
        response = await client.get("/api/v1/search", params={"q": "pride", "sort": sort})
        assert response.status_code == 200
        assert len(response.json()["results"]) == 1


@pytest.mark.asyncio
async def test_reingest_same_source_record_is_idempotent(container):
    service: IngestService = container.ingest
    first = await service.ingest_records([_pride_gutenberg()])
    second = await service.ingest_records(
        [_pride_gutenberg(title="Pride and Prejudice (Updated)")]
    )
    assert first[0].edition_id == second[0].edition_id
    assert second[0].decision_type == "existing_resource"
    async with container.session_factory() as session:
        from obs_api.models import Edition, Resource, Work
        from sqlalchemy import func, select

        assert (await session.execute(select(func.count()).select_from(Work))).scalar_one() == 1
        assert (await session.execute(select(func.count()).select_from(Edition))).scalar_one() == 1
        assert (await session.execute(select(func.count()).select_from(Resource))).scalar_one() == 1


# ---------------------------------------------------------------------------
# 数据源
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sources_endpoint_exposes_manifests_and_health(client):
    response = await client.get("/api/v1/sources")
    assert response.status_code == 200
    payload = response.json()
    assert payload["count"] == 12
    by_id = {source["id"]: source for source in payload["sources"]}
    assert by_id["gutenberg"]["supports_live_search"] is True
    assert by_id["doab"]["supports_bulk_sync"] is True
    assert by_id["standardebooks"]["requires_auth"] is True
    assert by_id["shuge"]["kind"] == "chinese_classics"
    for source in payload["sources"]:
        assert source["health"]["status"] in {
            "ok", "error", "unknown", "needs_auth", "syncing", "disabled",
            "timeout", "quota", "circuit_open",
        }
        assert source["access_types"]
        assert source["rate_limit"]["requests_per_minute"] > 0


@pytest.mark.asyncio
async def test_sync_service_persists_cursor_and_health(container):
    adapter = container.registry.get("doab")
    assert adapter is not None
    calls: list[str | None] = []

    async def fake_sync(cursor=None):
        calls.append(cursor)
        if cursor is None:
            return SyncBatch(records=[_doab_record()], next_cursor="c2", done=False)
        return SyncBatch(records=[], next_cursor=None, done=True)

    adapter.sync_metadata = fake_sync  # type: ignore[method-assign]

    first = await container.sync_service.sync_source("doab", max_batches=1)
    assert first["status"] == "paused"
    assert first["records"] == 1 and first["ingested"] == 1
    assert first["cursor"] == "c2"
    states = {s["source_id"]: s for s in await container.sync_service.states()}
    assert states["doab"]["cursor"] == "c2"
    assert states["doab"]["status"] == "paused"

    second = await container.sync_service.sync_source("doab", max_batches=5)
    assert calls == [None, "c2"]
    assert second["done"] is True and second["status"] == "idle"

    sources = {s["id"]: s for s in await container.source_service.list_sources()}
    assert sources["doab"]["health"]["status"] == "ok"
    assert await container.index.count() == 1


def _doab_record() -> AdapterRecord:
    return AdapterRecord(
        source_id="doab",
        source_record_id="oai:directory.doabooks.org:20.500.12854/100001",
        title="Open Knowledge and the Future of Scholarly Books",
        authors=["Rivera, Maria"],
        language="en",
        published_year=2023,
        isbn13="9781234567897",
        doi="10.1234/doab.2023.001",
        access_points=[
            AdapterAccessPoint(
                access_type=AccessType.FREE_DOWNLOAD,
                url="https://library.oapen.org/handle/20.500.12854/100001",
            )
        ],
        metadata_license="CC BY 4.0",
        source_url="https://library.oapen.org/handle/20.500.12854/100001",
    )


@pytest.mark.asyncio
async def test_sync_failure_marks_source_needs_auth(container):
    adapter = container.registry.get("standardebooks")
    assert adapter is not None
    from obs_adapters.base import AdapterError

    async def raise_auth(cursor=None):
        raise AdapterError("standardebooks OPDS feed requires credentials", "standardebooks", 401)

    adapter.sync_metadata = raise_auth  # type: ignore[method-assign]
    stats = await container.sync_service.sync_source("standardebooks", max_batches=1)
    assert stats["status"] == "error"
    sources = {s["id"]: s for s in await container.source_service.list_sources()}
    assert sources["standardebooks"]["health"]["status"] == "needs_auth"
    assert "credentials" in (sources["standardebooks"]["health"]["last_error"] or "")


# ---------------------------------------------------------------------------
# 可用性探测 / 反馈 / 重定向 / 只读模式
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_availability_probe_updates_status_and_reindexes(container):
    disable_live_network(container)
    await container.ingest.ingest_records([_pride_gutenberg()])
    adapter = container.registry.get("gutenberg")

    async def fake_probe(point):
        return AvailabilityResult(
            status=AccessStatus.VALID, http_status=200, latency_ms=42, checked_at=None
        )

    adapter.check_availability = fake_probe  # type: ignore[method-assign]
    stats = await container.availability.probe_due(limit=10)
    assert stats["checked"] == 1
    assert stats["valid"] == 1

    search = await container.search_service.search(
        __import__("obs_core.models", fromlist=["Query"]).Query(text="pride and prejudice")
    )
    access = search["results"][0]["access_points"][0]
    assert access["status"] == "valid"
    assert access["last_checked_at"] is not None


@pytest.mark.asyncio
async def test_feedback_accepts_registered_domain_and_rejects_others(client):
    ok = await client.post(
        "/api/v1/feedback",
        json={
            "target_url": "https://www.gutenberg.org/ebooks/1342",
            "kind": "broken_link",
            "note": "404 on epub link",
        },
    )
    assert ok.status_code == 202
    assert ok.json()["status"] == "open"

    bad_domain = await client.post(
        "/api/v1/feedback",
        json={"target_url": "https://evil.example.com/x", "kind": "broken_link"},
    )
    assert bad_domain.status_code == 400
    assert bad_domain.json()["error"]["code"] == "OBS-FB-002"

    bad_kind = await client.post(
        "/api/v1/feedback",
        json={"target_url": "https://www.gutenberg.org/ebooks/1342", "kind": "nonsense"},
    )
    assert bad_kind.status_code == 422


@pytest.mark.asyncio
async def test_work_merge_redirect_returns_target_work(container, client):
    results = await container.ingest.ingest_records([_pride_gutenberg()])
    target_id = results[0].work_id
    old_id = new_ulid()
    async with container.session_factory() as session:
        from obs_api.models import WorkMerge

        session.add(WorkMerge(merged_work_id=old_id, target_work_id=target_id))
        await session.commit()

    response = await client.get(f"/api/v1/works/{old_id}")
    assert response.status_code == 200
    payload = response.json()
    assert payload["work_id"] == target_id
    assert payload["redirected_from"] == old_id


@pytest.mark.asyncio
async def test_readonly_mode_rejects_feedback(container):
    from obs_api.errors import ReadOnlyModeError
    from obs_api.feedback_service import FeedbackService

    readonly_settings = container.settings.model_copy(update={"mode": "readonly"})
    service = FeedbackService(container.session_factory, container.registry, readonly_settings)
    with pytest.raises(ReadOnlyModeError):
        await service.submit("https://www.gutenberg.org/ebooks/1342", "broken_link")


@pytest.mark.asyncio
async def test_index_rebuild_restores_index_from_database(container):
    await container.ingest.ingest_records([_pride_gutenberg(), _pride_openlibrary()])
    assert await container.index.count() == 1
    await container.index.delete(await container.index.list_work_ids())
    assert await container.index.count() == 0
    stats = await container.rebuild_index()
    assert stats["works"] == 1
    assert stats["indexed"] == 1
    assert await container.index.count() == 1


@pytest.mark.asyncio
async def test_public_mode_rate_limit_and_api_key(container):
    import httpx
    from obs_api.main import create_app

    disable_live_network(container)

    public_settings = container.settings.model_copy(
        update={"mode": "public", "api_key": "secret-key", "public_rate_limit_per_minute": 2}
    )
    app = create_app(container=container, settings=public_settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http_client:
        no_key = await http_client.get("/api/v1/search", params={"q": "pride"})
        assert no_key.status_code == 401
        assert no_key.json()["error"]["code"] == "OBS-AUTH-001"

        headers = {"X-API-Key": "secret-key"}
        first = await http_client.get("/api/v1/search", params={"q": "pride"}, headers=headers)
        second = await http_client.get("/api/v1/search", params={"q": "pride"}, headers=headers)
        third = await http_client.get("/api/v1/search", params={"q": "pride"}, headers=headers)
        assert first.status_code == 200 and second.status_code == 200
        assert third.status_code == 429
        assert third.json()["error"]["code"] == "OBS-RATE-429"

        health = await http_client.get("/api/v1/health")
        assert health.status_code == 200


@pytest.mark.asyncio
async def test_related_sherlock_collections_recalled_together_but_not_merged(container, client):
    """同系列不同作品（福尔摩斯各短篇集）：搜索可一起召回，但归并必须保持为不同 Work。"""
    disable_live_network(container)
    adventures = AdapterRecord(
        source_id="gutenberg",
        source_record_id="SHERLOCK_ADVENTURES",
        title="The Adventures of Sherlock Holmes",
        authors=["Arthur Conan Doyle"],
        language="en",
        access_points=[
            AdapterAccessPoint(
                access_type=AccessType.FREE_DOWNLOAD,
                url="https://www.gutenberg.org/ebooks/1661",
            )
        ],
        metadata_license="public_domain",
    )
    returns = AdapterRecord(
        source_id="gutenberg",
        source_record_id="SHERLOCK_RETURN",
        title="The Return of Sherlock Holmes",
        authors=["Arthur Conan Doyle"],
        language="en",
        access_points=[
            AdapterAccessPoint(
                access_type=AccessType.FREE_DOWNLOAD,
                url="https://www.gutenberg.org/ebooks/108",
            )
        ],
        metadata_license="public_domain",
    )
    results = await container.ingest.ingest_records([adventures, returns])
    assert results[0].work_id != results[1].work_id
    assert results[1].created_work is True
    assert results[1].decision_type != "auto_merge"

    for query in ("福尔摩斯", "Sherlock Holmes"):
        response = await client.get("/api/v1/search", params={"q": query})
        assert response.status_code == 200
        titles = {item["title"] for item in response.json()["results"]}
        assert {
            "The Adventures of Sherlock Holmes",
            "The Return of Sherlock Holmes",
        } <= titles


@pytest.mark.asyncio
async def test_broad_query_paginates_live_source_with_has_more(container, client):
    """宽泛查询（如「罗马」）应能继续翻页，而不是被单源 8 条上限截断。"""
    from tests.integration.conftest import disable_live_network

    disable_live_network(container)
    adapter = container.registry.get("swarmholler")
    assert adapter is not None

    async def paginated_search(query):
        start = (query.page - 1) * query.page_size
        records = [
            AdapterRecord(
                source_id="swarmholler",
                source_record_id=f"broad-{start + i}",
                title=f"罗马测试书 {start + i}",
                authors=["测试作者"],
                language="zh",
                metadata_license="mixed_local_catalog",
            )
            for i in range(1, query.page_size + 1)
        ]
        return AdapterSearchResult(source_id="swarmholler", records=records, total=None)

    adapter.search = paginated_search  # type: ignore[method-assign]
    first = await client.get("/api/v1/search", params={"q": "罗马", "page_size": 20})
    await container.search_service.wait_for_background()
    assert first.status_code == 200
    payload = first.json()
    assert len(payload["results"]) == 20
    assert payload["has_more"] is True

    second = await client.get("/api/v1/search", params={"q": "罗马", "page_size": 20, "page": 2})
    await container.search_service.wait_for_background()
    assert second.status_code == 200
    payload2 = second.json()
    assert payload2["results"]
    assert payload2["has_more"] is True
    # 第二页返回了第一页之外的新结果
    assert {item["title"] for item in payload2["results"]} - {
        item["title"] for item in payload["results"]
    }
