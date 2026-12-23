"""跨语言书名翻译查找（Wikidata）：把一种语言的书名映射为其它语言的书名。

作为 `config/aliases.yaml` 的通用兜底：仅当别名表未命中且本次搜索没有任何结果时，
SearchService 才会调用本模块查询 Wikidata（限定为图书/著作类实体），把各语言 label
作为标题变体重试一次。查询结果带 TTL 缓存（命中 7 天，空结果 10 分钟），超时/不可用
时静默放弃（不影响搜索本身）。
"""

from __future__ import annotations

import asyncio
import logging
import time

import httpx

logger = logging.getLogger(__name__)

WIKIDATA_API = "https://www.wikidata.org/w/api.php"
USER_AGENT = "OpenBookSearch/0.1 (+https://github.com/zhuangbiaowei/open-book-search)"

# 图书/著作类实体：book(书)、literary work(文学作品)、written work(文字作品)、novel(小说)、
# version, edition, or translation(版本/译本)
WORK_CLASSES = {"Q571", "Q7725634", "Q47461344", "Q8261", "Q3331189"}

LANGUAGE_CODES = (
    # 主要语言 + 常见原著语种（如 My Name Is Red 的土耳其语原名 Benim Adım Kırmızı）
    "en", "zh", "zh-hant", "ja", "ko", "tr", "fr", "de", "es", "it", "pt", "ru",
    "nl", "pl", "sv", "cs", "hu", "ro", "uk", "el", "ar", "fa", "he", "hi", "bn",
    "ur", "id", "ms", "vi", "th", "da", "no", "fi", "ca", "sr", "hr", "bg", "sk",
    "sl", "lt", "lv", "et", "ka", "hy", "az", "uz", "kk", "ta", "te", "ml", "mr",
    "gu", "pa", "ne", "si", "my", "km", "lo", "mn", "sw", "af", "is", "ga",
)
_SUPPORTED_SEARCH_LANGS = {
    "zh", "ja", "ko", "en", "fr", "de", "es", "it", "pt", "ru", "nl", "pl", "sv",
    "tr", "ar", "fa", "he", "hi", "vi", "th", "id", "ms", "uk", "el", "cs", "hu", "ro",
}

# 语言 → Wikidata 搜索用语言（不支持的语种回退 zh 或 en）
def _search_language(language: str | None) -> str:
    if not language:
        return "en"
    primary = language.split("-")[0]
    if primary in _SUPPORTED_SEARCH_LANGS:
        return primary
    return "en"


class TranslationLookup:
    def __init__(
        self,
        *,
        enabled: bool = True,
        timeout_seconds: float = 2.5,
        ttl_seconds: int = 7 * 86400,
        cache: dict[str, tuple[float, list[str]]] | None = None,
    ) -> None:
        self.enabled = enabled
        self.timeout_seconds = timeout_seconds
        self.ttl_seconds = ttl_seconds
        self._cache: dict[str, tuple[float, list[str]]] = cache if cache is not None else {}

    async def translate_title(self, text: str, *, language: str | None = None) -> list[str]:
        key = " ".join((text or "").split())
        if not self.enabled or not key or len(key) > 40:
            return []
        now = time.monotonic()
        cached = self._cache.get(key)
        if cached is not None and cached[0] > now:
            return list(cached[1])
        try:
            variants = await asyncio.wait_for(
                self._lookup(key, language), timeout=self.timeout_seconds
            )
        except Exception as exc:  # noqa: BLE001 - 查找失败静默放弃
            logger.info("wikidata translation lookup failed for %r: %s", key, exc)
            variants = []
        ttl = self.ttl_seconds if variants else 600
        self._cache[key] = (now + ttl, variants)
        if len(self._cache) > 2048:
            for stale_key in list(self._cache.keys())[:1024]:
                self._cache.pop(stale_key, None)
        return list(variants)

    async def _lookup(self, text: str, language: str | None) -> list[str]:
        search_lang = _search_language(language)
        headers = {"User-Agent": USER_AGENT}
        async with httpx.AsyncClient(timeout=self.timeout_seconds, headers=headers) as client:
            search_response = await client.get(
                WIKIDATA_API,
                params={
                    "action": "wbsearchentities",
                    "search": text,
                    "language": search_lang,
                    "uselang": search_lang,
                    "type": "item",
                    "limit": 3,
                    "format": "json",
                },
            )
            search_response.raise_for_status()
            hits = (search_response.json() or {}).get("search") or []
            ids = [str(hit["id"]) for hit in hits if hit.get("id")][:3]
            if not ids:
                return []
            entity_response = await client.get(
                WIKIDATA_API,
                params={
                    "action": "wbgetentities",
                    "ids": "|".join(ids),
                    "props": "labels|claims",
                    "languages": "|".join(LANGUAGE_CODES),
                    "format": "json",
                },
            )
            entity_response.raise_for_status()
            entities = (entity_response.json() or {}).get("entities") or {}

        variants: list[str] = []
        original = text.strip().casefold()
        for entity_id in ids:
            entity = entities.get(entity_id) or {}
            if not self._is_work(entity):
                continue
            labels = entity.get("labels") or {}
            for code in LANGUAGE_CODES:
                value = (labels.get(code) or {}).get("value")
                if not value:
                    continue
                cleaned = " ".join(str(value).split())
                if cleaned and cleaned.casefold() != original and cleaned not in variants:
                    variants.append(cleaned)
                if len(variants) >= 8:
                    break
            if len(variants) >= 8:
                break
        return variants

    @staticmethod
    def _is_work(entity: dict) -> bool:
        claims = entity.get("claims") or {}
        for claim in claims.get("P31") or []:
            try:
                qid = claim["mainsnak"]["datavalue"]["value"]["id"]
            except (KeyError, TypeError):
                continue
            if qid in WORK_CLASSES:
                return True
        # 版次/译本实体：edition or translation of (P629)
        return bool(claims.get("P629"))
