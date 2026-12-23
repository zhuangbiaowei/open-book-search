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

    # 空结果也缓存（负缓存）
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get(WIKIDATA_API).mock(return_value=httpx.Response(200, json={"search": []}))
        lookup = TranslationLookup()
        assert await lookup.translate_title("不存在的书名") == []
        assert await lookup.translate_title("不存在的书名") == []
    assert route.call_count == 1


def test_translate_title_rejects_long_text_without_request():
    lookup = TranslationLookup()
    result = asyncio.run(lookup.translate_title("这是一个非常长的自然语言查询句子，不应该走书名翻译查找，长度超过四十个字符的限制了"))
    assert result == []
