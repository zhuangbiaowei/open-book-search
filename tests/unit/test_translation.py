from __future__ import annotations

import asyncio

import httpx
import pytest
import respx
from obs_api.translation import WIKIDATA_API, TranslationLookup


def _search_payload(ids: list[tuple[str, str, str]]) -> dict:
    return {"search": [{"id": qid, "label": label, "description": desc} for qid, label, desc in ids]}


def _entities_payload(entities: dict[str, dict]) -> dict:
    return {"entities": entities}


def _entity(labels: dict[str, str], p31: list[str]) -> dict:
    def claim(qid: str) -> dict:
        return {"mainsnak": {"datavalue": {"value": {"id": qid}}}}

    return {
        "labels": {code: {"value": value} for code, value in labels.items()},
        "claims": {"P31": [claim(qid) for qid in p31]},
    }


@pytest.mark.asyncio
async def test_translate_title_returns_multilingual_labels_for_work_entities():
    search = _search_payload(
        [("Q471726", "时间简史", "霍金科普著作"), ("Q1962105", "時間簡史 (紀錄片)", "1991 documentary film")]
    )
    entities = _entities_payload(
        {
            "Q471726": _entity(
                {
                    "en": "A Brief History of Time",
                    "zh": "时间简史",
                    "zh-hant": "時間簡史",
                    "ja": "ホーキング、宇宙を語る",
                    "fr": "Une brève histoire du temps",
                },
                ["Q7725634"],
            ),
            "Q1962105": _entity({"en": "A Brief History of Time (film)", "zh": "時間簡史 (紀錄片)"}, ["Q11424"]),
        }
    )
    with respx.mock(assert_all_called=False) as mock:
        search_route = mock.get(WIKIDATA_API).mock(
            side_effect=[httpx.Response(200, json=search), httpx.Response(200, json=entities)]
        )
        lookup = TranslationLookup()
        variants = await lookup.translate_title("时间简史", language="zh")

    assert search_route.call_count == 2
    first_call = search_route.calls[0].request
    assert first_call.url.params["action"] == "wbsearchentities"
    assert first_call.url.params["language"] == "zh"
    entities_call = search_route.calls[1].request
    assert len(entities_call.url.params["languages"].split("|")) <= 50
    # 只返回图书/著作实体的其它语言 label，排除原查询本身与电影实体
    assert "A Brief History of Time" in variants
    assert "ホーキング、宇宙を語る" in variants
    assert "Une brève histoire du temps" in variants
    assert "时间简史" not in variants
    assert "A Brief History of Time (film)" not in variants
    assert len(variants) <= 8


@pytest.mark.asyncio
async def test_translate_title_ignores_non_work_entities_and_handles_errors():
    search = _search_payload([("Q42", "某电影", "film")])
    entities = _entities_payload({"Q42": _entity({"en": "Some Film"}, ["Q11424"])})
    with respx.mock(assert_all_called=False) as mock:
        mock.get(WIKIDATA_API).mock(
            side_effect=[httpx.Response(200, json=search), httpx.Response(200, json=entities)]
        )
        lookup = TranslationLookup()
        assert await lookup.translate_title("某电影", language="zh") == []

    with respx.mock(assert_all_called=False) as mock:
        mock.get(WIKIDATA_API).mock(side_effect=httpx.ConnectTimeout("timeout"))
        lookup = TranslationLookup(timeout_seconds=0.2)
        assert await lookup.translate_title("时间简史", language="zh") == []

    # 禁用时直接返回空，不发起请求
    with respx.mock(assert_all_called=True) as mock:
        lookup = TranslationLookup(enabled=False)
        assert await lookup.translate_title("时间简史", language="zh") == []


@pytest.mark.asyncio
async def test_translate_title_caches_results_and_negative_results():
    search = _search_payload([("Q471726", "时间简史", "book")])
    entities = _entities_payload({"Q471726": _entity({"en": "A Brief History of Time"}, ["Q571"])})
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get(WIKIDATA_API).mock(
            side_effect=[httpx.Response(200, json=search), httpx.Response(200, json=entities)]
        )
        lookup = TranslationLookup()
        first = await lookup.translate_title("时间简史")
        second = await lookup.translate_title("时间简史")
    assert first == ["A Brief History of Time"]
    assert second == first
    assert route.call_count == 2  # 缓存命中：第二次不再请求

    # 空结果也缓存（负缓存）；首轮会先查 wbsearchentities 再回退全文搜索（共 2 次请求）
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get(WIKIDATA_API).mock(return_value=httpx.Response(200, json={"search": []}))
        lookup = TranslationLookup()
        assert await lookup.translate_title("不存在的书名") == []
        assert await lookup.translate_title("不存在的书名") == []
    assert route.call_count == 2


def test_translate_title_rejects_long_text_without_request():
    lookup = TranslationLookup()
    result = asyncio.run(lookup.translate_title("这是一个非常长的自然语言查询句子，不应该走书名翻译查找，长度超过四十个字符的限制了"))
    assert result == []


@pytest.mark.asyncio
async def test_lookup_returns_qid_and_author_variants_from_wikidata():
    search = _search_payload([("Q100", "某未登记书名", "book")])
    entities = _entities_payload(
        {
            "Q100": {
                **_entity({"zh": "某未登记书名", "en": "An Unlisted Title"}, ["Q571"]),
                "claims": {
                    "P31": [{"mainsnak": {"datavalue": {"value": {"id": "Q571"}}}}],
                    "P50": [{"mainsnak": {"datavalue": {"value": {"id": "Q200"}}}}],
                },
            }
        }
    )
    author_entities = _entities_payload(
        {
            "Q200": {
                "labels": {
                    "zh": {"value": "测试作者"},
                    "en": {"value": "Test Author"},
                },
                "aliases": {"ja": [{"value": "テスト作者"}]},
            }
        }
    )
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get(WIKIDATA_API).mock(
            side_effect=[
                httpx.Response(200, json=search),
                httpx.Response(200, json=entities),
                httpx.Response(200, json=author_entities),
            ]
        )
        lookup = TranslationLookup()
        info = await lookup.lookup("某未登记书名", language="zh", author="测试作者")
    assert route.call_count == 3
    assert info.qid == "Q100"
    assert "An Unlisted Title" in info.title_variants
    assert "Test Author" in info.author_variants
    assert "テスト作者" in info.author_variants
    # 缓存：同一查询不再请求
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get(WIKIDATA_API).mock(return_value=httpx.Response(500))
        info2 = await lookup.lookup("某未登记书名", language="zh", author="测试作者")
    assert route.call_count == 0
    assert info2.qid == "Q100"


@pytest.mark.asyncio
async def test_lookup_reports_timeout_status_and_handles_decline_and_fall_entity():
    with respx.mock(assert_all_called=False) as mock:
        mock.get(WIKIDATA_API).mock(side_effect=httpx.ReadTimeout("timed out"))
        lookup = TranslationLookup(timeout_seconds=0.2)
        info = await lookup.lookup("罗马帝国衰亡史", language="zh")
    assert info.status in {"timeout", "error"}
    assert info.title_variants == []

    search = _search_payload([("Q313030", "罗马帝国衰亡史", "1776–89 book")])
    entities = _entities_payload(
        {
            "Q313030": {
                "labels": {
                    "zh-hant": {"value": "羅馬帝國衰亡史"},
                    "en": {"value": "The History of the Decline and Fall of the Roman Empire"},
                },
                "aliases": {
                    "en": [
                        {"value": "Decline and Fall of the Roman Empire"},
                    ]
                },
                "claims": {
                    "P31": [{"mainsnak": {"datavalue": {"value": {"id": "Q7725634"}}}}],
                },
            }
        }
    )
    with respx.mock(assert_all_called=False) as mock:
        mock.get(WIKIDATA_API).mock(
            side_effect=[httpx.Response(200, json=search), httpx.Response(200, json=entities)]
        )
        lookup = TranslationLookup()
        info = await lookup.lookup("罗马帝国衰亡史", language="zh")
    assert info.status == "ok"
    assert info.qid == "Q313030"
    assert "The History of the Decline and Fall of the Roman Empire" in info.title_variants
    assert "Decline and Fall of the Roman Empire" in info.title_variants
