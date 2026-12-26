"""资源发现与获取入口补全的集成测试（需求单五组验收用例）。"""

from __future__ import annotations

import asyncio
import time

import pytest
from obs_core.models import (
    AccessStatus,
    AccessType,
    AdapterAccessPoint,
    AdapterRecord,
    AvailabilityResult,
    Format,
)

from tests.integration.conftest import disable_live_network

pytestmark = pytest.mark.integration


def _empty_search_for(container, keep: set[str] | None = None) -> None:
    """把除 keep 之外的实时连接器 search 替换为空结果，避免测试访问外网。"""
    from obs_core.models import AdapterSearchResult

    keep = keep or set()
    for adapter in container.registry.live():
        if adapter.source_id in keep:
            continue

        async def empty_search(query, _adapter=adapter):
            return AdapterSearchResult(source_id=_adapter.manifest.id, records=[])

        adapter.search = empty_search  # type: ignore[method-assign]


def _shengbi_record() -> AdapterRecord:
    return AdapterRecord(
        source_id="openlibrary",
        source_record_id="OL_SHENGBI_CN",
        title="圣彼得的葬礼",
        authors=["宫部美雪"],
        language="zh",
        isbn13="9787559629524",
        access_points=[
            AdapterAccessPoint(
                access_type=AccessType.METADATA_ONLY,
                url="https://openlibrary.org/works/OL_SHENGBI_CN",
            )
        ],
        metadata_license="cc0",
        source_url="https://openlibrary.org/works/OL_SHENGBI_CN",
    )


@pytest.mark.asyncio
async def test_case1_shengbide_zangli_discovery_finds_traditional_editions_only(
    container, client
):
    _empty_search_for(container, keep={"verified_links"})
    await container.ingest.ingest_records([_shengbi_record()])
    search = await client.get("/api/v1/search", params={"q": "圣彼得的葬礼"})
    assert search.status_code == 200
    # 搜索阶段可能已通过 verified_links 联邦召回；await 后台发现任务避免悬挂
    await container.search_service.wait_for_background()
    results = search.json()["results"]
    assert results, "应检索到《圣彼得的葬礼》"
    work_id = results[0]["work_id"]

    response = await client.post(f"/api/v1/works/{work_id}/discover", params={"force": "true"})
    assert response.status_code == 200
    assert response.json()["found"] is True

    detail = await client.get(f"/api/v1/works/{work_id}")
    assert detail.status_code == 200
    work = detail.json()
    # 简体版与繁体版是不同 Edition
    editions = work["editions"]
    simplified = [e for e in editions if e["isbn13"] == "9787559629524"]
    assert len(simplified) == 1
    traditional = [e for e in editions if e["title"] == "聖彼得的送葬隊伍"]
    assert traditional
    trad_ids = {e["edition_id"] for e in traditional}
    assert simplified[0]["edition_id"] not in trad_ids
    assert all(e["language"] == "zh" and e["variant_note"] for e in traditional)

    resources = [r for e in editions for r in e["resources"] if r["source_id"] == "verified_links"]
    assert len(resources) >= 2
    # 每条 verified_links 资源必须挂在繁体版 Edition 下，不能挂到简体版
    for edition in editions:
        for resource in edition["resources"]:
            if resource["source_id"] == "verified_links":
                assert edition["edition_id"] in trad_ids
    points = [p for r in resources for p in r["access_points"]]
    by_type = {p["access_type"]: p for p in points}
    assert "purchase" in by_type and "library_borrow" in by_type
    kobo = by_type["purchase"]
    assert kobo["url"] == "https://www.kobo.com/tw/zh/ebook/WJDU5pBIGDaSYLdf4zp7mA"
    assert kobo["region"] == "TW"
    assert kobo["requires_auth"] is True
    hyread = by_type["library_borrow"]
    assert hyread["url"] == "https://ebook.hyread.com.tw/bookDetail.jsp?id=337063"
    assert hyread["region"] == "TW"
    # 不能把繁体版当作简体版的免费下载资源
    assert all(p["access_type"] != "free_download" for p in points)
    for resource in resources:
        assert resource["source_url"] in {
            "https://www.kobo.com/tw/zh/ebook/WJDU5pBIGDaSYLdf4zp7mA",
            "https://ebook.hyread.com.tw/bookDetail.jsp?id=337063",
        }


@pytest.mark.asyncio
async def test_case2_pride_english_free_download_not_inherited_by_chinese_edition(
    container, client
):
    disable_live_network(container)
    english = AdapterRecord(
        source_id="gutenberg",
        source_record_id="PRIDE_EN",
        title="Pride and Prejudice",
        authors=["Austen, Jane"],
        language="en",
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
    chinese = AdapterRecord(
        source_id="openlibrary",
        source_record_id="PRIDE_ZH",
        title="傲慢与偏见",
        authors=["简·奥斯汀"],
        language="zh",
        access_points=[
            AdapterAccessPoint(
                access_type=AccessType.METADATA_ONLY,
                url="https://openlibrary.org/works/PRIDE_ZH",
            )
        ],
        metadata_license="cc0",
        source_url="https://openlibrary.org/works/PRIDE_ZH",
    )
    results = await container.ingest.ingest_records([english, chinese])
    assert results[0].work_id == results[1].work_id
    work_id = results[0].work_id

    # 搜索命中：主入口来自英文版，serializer 带 edition_language
    search = await client.get("/api/v1/search", params={"q": "Pride and Prejudice"})
    await container.search_service.wait_for_background()
    item = search.json()["results"][0]
    assert item["primary_access"]["access_type"] == "free_download"
    assert item["primary_access"]["edition_language"] == "en"

    detail = (await client.get(f"/api/v1/works/{work_id}")).json()
    en_edition = next(e for e in detail["editions"] if e["language"] == "en")
    zh_edition = next(e for e in detail["editions"] if e["language"] == "zh")
    en_types = {
        p["access_type"]
        for r in en_edition["resources"]
        for p in r["access_points"]
    }
    zh_types = {
        p["access_type"]
        for r in zh_edition["resources"]
        for p in r["access_points"]
    }
    assert "free_download" in en_types
    assert "free_download" not in zh_types
    assert zh_edition["variant_note"] and "语言不同" in zh_edition["variant_note"]


@pytest.mark.asyncio
async def test_case3_metadata_only_work_no_fabricated_links(container, client):
    disable_live_network(container)
    record = AdapterRecord(
        source_id="openlibrary",
        source_record_id="OL_META_ONLY",
        title="只有书目信息的书",
        authors=["某作者"],
        language="zh",
        access_points=[
            AdapterAccessPoint(
                access_type=AccessType.METADATA_ONLY,
                url="https://openlibrary.org/works/OL_META_ONLY",
            )
        ],
        metadata_license="cc0",
        source_url="https://openlibrary.org/works/OL_META_ONLY",
    )
    ingest = await container.ingest.ingest_records([record])
    work_id = ingest[0].work_id
    discover = await client.post(f"/api/v1/works/{work_id}/discover", params={"force": "true"})
    assert discover.status_code == 200
    assert discover.json()["attached"] == 0
    detail = (await client.get(f"/api/v1/works/{work_id}")).json()
    points = [
        p
        for e in detail["editions"]
        for r in e["resources"]
        for p in r["access_points"]
    ]
    assert len(points) == 1
    assert points[0]["access_type"] == "metadata_only"
    assert points[0]["url"] == "https://openlibrary.org/works/OL_META_ONLY"
    assert detail["editions"][0]["resources"][0]["source_url"] == "https://openlibrary.org/works/OL_META_ONLY"


@pytest.mark.asyncio
async def test_case4_discovery_timeout_degrades_and_revalidate_updates_link_status(
    container, client
):
    disable_live_network(container)
    record = AdapterRecord(
        source_id="gutenberg",
        source_record_id="TIMEOUT_BOOK",
        title="超时测试书",
        authors=["测试作者"],
        language="zh",
        access_points=[
            AdapterAccessPoint(
                access_type=AccessType.METADATA_ONLY,
                url="https://www.gutenberg.org/ebooks/999999",
            )
        ],
        metadata_license="public_domain",
        source_url="https://www.gutenberg.org/ebooks/999999",
    )
    ingest = await container.ingest.ingest_records([record])
    work_id = ingest[0].work_id

    adapter = container.registry.get("openlibrary")
    assert adapter is not None

    async def slow_search(query):
        await asyncio.sleep(1.0)
        return None

    adapter.search = slow_search  # type: ignore[method-assign]
    old_timeout = container.discovery.settings.discovery_source_timeout_seconds
    container.discovery.settings.discovery_source_timeout_seconds = 0.05
    started = time.perf_counter()
    payload = await container.discovery.discover_for_work(work_id, force=True)
    elapsed = time.perf_counter() - started
    container.discovery.settings.discovery_source_timeout_seconds = old_timeout
    assert elapsed < 0.8
    assert "openlibrary" in payload["failed_sources"]
    assert payload["attached"] == 0

    # 原有搜索仍正常返回
    search = await client.get("/api/v1/search", params={"q": "超时测试书"})
    await container.search_service.wait_for_background()
    assert search.status_code == 200
    assert [item["title"] for item in search.json()["results"]] == ["超时测试书"]

    # 链接失效/恢复：重新验证接口更新状态
    gutenberg = container.registry.get("gutenberg")
    assert gutenberg is not None
    states = iter(
        [
            AvailabilityResult(status=AccessStatus.BROKEN, http_status=404),
            AvailabilityResult(status=AccessStatus.VALID, http_status=200),
        ]
    )

    async def fake_probe(point):
        return next(states)

    gutenberg.check_availability = fake_probe  # type: ignore[method-assign]
    first = await client.post(f"/api/v1/works/{work_id}/revalidate")
    assert first.status_code == 200
    assert first.json()["stats"]["broken"] == 1
    detail = (await client.get(f"/api/v1/works/{work_id}")).json()
    point = detail["editions"][0]["resources"][0]["access_points"][0]
    assert point["status"] == "broken"

    second = await client.post(f"/api/v1/works/{work_id}/revalidate")
    assert second.status_code == 200
    assert second.json()["stats"]["valid"] == 1
    detail = (await client.get(f"/api/v1/works/{work_id}")).json()
    point = detail["editions"][0]["resources"][0]["access_points"][0]
    assert point["status"] == "valid"
    assert point["last_checked_at"]


@pytest.mark.asyncio
async def test_case5_search_schedules_nonblocking_discovery(container, client):
    disable_live_network(container)
    record = AdapterRecord(
        source_id="openlibrary",
        source_record_id="OL_BG_DISC",
        title="后台发现测试书",
        authors=["测试作者"],
        language="zh",
        access_points=[
            AdapterAccessPoint(
                access_type=AccessType.METADATA_ONLY,
                url="https://openlibrary.org/works/OL_BG_DISC",
            )
        ],
        metadata_license="cc0",
        source_url="https://openlibrary.org/works/OL_BG_DISC",
    )
    await container.ingest.ingest_records([record])
    started = time.perf_counter()
    response = await client.get("/api/v1/search", params={"q": "后台发现测试书"})
    elapsed = time.perf_counter() - started
    await container.search_service.wait_for_background()
    assert response.status_code == 200
    payload = response.json()
    assert payload["discovery_scheduled"] is not None and payload["discovery_scheduled"] >= 1
    # 搜索响应不等待资源发现（无外网桩时也应远低于发现超时）
    assert elapsed < 1.2


@pytest.mark.asyncio
async def test_series_works_do_not_share_discovered_access_points(container, client):
    disable_live_network(container)
    adventures = AdapterRecord(
        source_id="gutenberg",
        source_record_id="SHERLOCK_ADV_ACCESS",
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
        source_url="https://www.gutenberg.org/ebooks/1661",
    )
    returns = AdapterRecord(
        source_id="openlibrary",
        source_record_id="SHERLOCK_RET_ACCESS",
        title="The Return of Sherlock Holmes",
        authors=["Arthur Conan Doyle"],
        language="en",
        access_points=[
            AdapterAccessPoint(
                access_type=AccessType.METADATA_ONLY,
                url="https://openlibrary.org/works/SHERLOCK_RET_ACCESS",
            )
        ],
        metadata_license="cc0",
        source_url="https://openlibrary.org/works/SHERLOCK_RET_ACCESS",
    )
    results = await container.ingest.ingest_records([adventures, returns])
    assert results[0].work_id != results[1].work_id
    for result in results:
        detail = (await client.get(f"/api/v1/works/{result.work_id}")).json()
        urls = [
            p["url"]
            for e in detail["editions"]
            for r in e["resources"]
            for p in r["access_points"]
        ]
        if result.work_id == results[0].work_id:
            assert urls == ["https://www.gutenberg.org/ebooks/1661"]
        else:
            assert urls == ["https://openlibrary.org/works/SHERLOCK_RET_ACCESS"]


@pytest.mark.asyncio
async def test_discovery_auto_translates_without_manual_alias(container, client):
    """没有手工别名条目时，通过自动翻译解析发现其它语言版本的资源。"""
    _empty_search_for(container, keep={"verified_links"})
    adapter = container.registry.get("verified_links")
    assert adapter is not None

    from obs_api.translation import TranslationInfo
    from obs_core.models import AdapterSearchResult

    class FakeTranslation:
        def __init__(self):
            self.calls = []

        async def lookup(self, text, *, language=None, author=None):
            self.calls.append((text, author))
            if text == "未登记译名的测试书":
                return TranslationInfo(
                    qid="Q999001",
                    title_variants=["An Unlisted Translated Title"],
                    author_variants=["Test Author"],
                )
            return TranslationInfo()

    fake_translation = FakeTranslation()
    container.discovery.translation = fake_translation

    original_search = adapter.search

    async def fake_verified_search(query):
        terms = " ".join(
            str(v) for v in [query.text, query.title, query.author, *query.alternatives] if v
        )
        if "An Unlisted Translated Title" in terms:
            return AdapterSearchResult(
                source_id="verified_links",
                records=[
                    AdapterRecord(
                        source_id="verified_links",
                        source_record_id="auto-translated-link",
                        title="An Unlisted Translated Title",
                        authors=["Test Author"],
                        language="en",
                        access_points=[
                            AdapterAccessPoint(
                                access_type=AccessType.FREE_ONLINE_READ,
                                url="https://example.org/unlisted-title",
                            )
                        ],
                        metadata_license="curated_manual_verification",
                        source_url="https://example.org/unlisted-title",
                    )
                ],
            )
        return AdapterSearchResult(source_id="verified_links", records=[])

    adapter.search = fake_verified_search  # type: ignore[method-assign]
    record = AdapterRecord(
        source_id="openlibrary",
        source_record_id="OL_AUTO_TRANS",
        title="未登记译名的测试书",
        authors=["测试作者"],
        language="zh",
        access_points=[
            AdapterAccessPoint(
                access_type=AccessType.METADATA_ONLY,
                url="https://openlibrary.org/works/OL_AUTO_TRANS",
            )
        ],
        metadata_license="cc0",
        source_url="https://openlibrary.org/works/OL_AUTO_TRANS",
    )
    ingest = await container.ingest.ingest_records([record])
    work_id = ingest[0].work_id
    payload = await container.discovery.discover_for_work(work_id, force=True)
    assert fake_translation.calls
    assert payload["attached"] >= 1
    detail = (await client.get(f"/api/v1/works/{work_id}")).json()
    editions = detail["editions"]
    assert any(e["title"] == "An Unlisted Translated Title" for e in editions)
    en_edition = next(e for e in editions if e["title"] == "An Unlisted Translated Title")
    assert en_edition["variant_note"] and "语言不同" in en_edition["variant_note"]
    urls = [
        p["url"]
        for e in editions
        for r in e["resources"]
        for p in r["access_points"]
    ]
    assert "https://example.org/unlisted-title" in urls
    assert any("wikidata:q999001" in i.lower() for i in detail["identifiers"])
    adapter.search = original_search  # type: ignore[method-assign]


@pytest.mark.asyncio
async def test_search_auto_translates_and_merges_other_language_edition(container, client):
    """搜索阶段也会自动跨语言解析并按 Wikidata QID 归并，不依赖手工别名表。"""
    disable_live_network(container)
    adapter = container.registry.get("openlibrary")
    assert adapter is not None

    from obs_api.translation import TranslationInfo
    from obs_core.models import AdapterSearchResult

    class FakeTranslation:
        async def lookup(self, text, *, language=None, author=None):
            if text == "未登记译名搜索测试书":
                return TranslationInfo(
                    qid="Q999002",
                    title_variants=["Unlisted Search Test Book"],
                    author_variants=["Test Author"],
                )
            return TranslationInfo()

    container.search_service.translation = FakeTranslation()

    async def fake_search(query):
        terms = " ".join(
            str(v) for v in [query.text, query.title, *query.alternatives] if v
        )
        if "Unlisted Search Test Book" in terms:
            return AdapterSearchResult(
                source_id="openlibrary",
                records=[
                    AdapterRecord(
                        source_id="openlibrary",
                        source_record_id="OL_AUTO_SEARCH_EN",
                        title="Unlisted Search Test Book",
                        authors=["Test Author"],
                        language="en",
                        access_points=[
                            AdapterAccessPoint(
                                access_type=AccessType.FREE_ONLINE_READ,
                                url="https://archive.org/details/unlisted-test",
                            )
                        ],
                        metadata_license="cc0",
                        source_url="https://openlibrary.org/works/OL_AUTO_SEARCH_EN",
                    )
                ],
            )
        return AdapterSearchResult(source_id="openlibrary", records=[])

    adapter.search = fake_search  # type: ignore[method-assign]
    record = AdapterRecord(
        source_id="openlibrary",
        source_record_id="OL_AUTO_SEARCH_CN",
        title="未登记译名搜索测试书",
        authors=["测试作者"],
        language="zh",
        access_points=[
            AdapterAccessPoint(
                access_type=AccessType.METADATA_ONLY,
                url="https://openlibrary.org/works/OL_AUTO_SEARCH_CN",
            )
        ],
        metadata_license="cc0",
        source_url="https://openlibrary.org/works/OL_AUTO_SEARCH_CN",
    )
    ingest = await container.ingest.ingest_records([record])
    work_id = ingest[0].work_id

    response = await client.get(
        "/api/v1/search", params={"q": "未登记译名搜索测试书"}
    )
    await container.search_service.wait_for_background()
    assert response.status_code == 200
    payload = response.json()
    assert payload["translated_variants"] == ["Unlisted Search Test Book"]
    assert payload["wikidata_qid"] == "Q999002"
    assert len(payload["results"]) == 1
    item = payload["results"][0]
    assert item["work_id"] == work_id
    assert item["primary_access"]["access_type"] == "free_online_read"
    assert item["primary_access"]["edition_language"] == "en"

    detail = (await client.get(f"/api/v1/works/{work_id}")).json()
    titles = [e["title"] for e in detail["editions"]]
    assert "未登记译名搜索测试书" in titles
    assert "Unlisted Search Test Book" in titles
    assert any("wikidata:q999002" in i.lower() for i in detail["identifiers"])
