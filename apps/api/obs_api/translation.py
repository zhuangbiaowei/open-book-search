"""跨语言书名/作者自动解析（Wikidata）。

不依赖手工维护的中外书名对照表：根据查询书名（可选作者）在 Wikidata 中定位
图书/著作实体，自动取得：
- 权威实体 ID（QID，用于跨语言版本归并）；
- 多语言书名 label / alias；
- 作者（P50）的多语言姓名 label / alias。

用于 SearchService（搜索结果缺少可用入口或零结果时自动扩展重试）与
ResourceDiscoveryService（自动扩展资源发现查询并校验候选）。结果带 TTL 缓存
（命中 7 天，空结果 10 分钟），超时/不可用时静默放弃（不影响搜索本身）。
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field

import httpx

logger = logging.getLogger(__name__)

WIKIDATA_API = "https://www.wikidata.org/w/api.php"
USER_AGENT = "OpenBookSearch/0.1 (+https://github.com/zhuangbiaowei/open-book-search)"

# 图书/著作类实体：book(书)、literary work(文学作品)、written work(文字作品)、novel(小说)、
# version, edition, or translation(版本/译本)
WORK_CLASSES = {"Q571", "Q7725634", "Q47461344", "Q8261", "Q3331189"}

# Wikidata wbgetentities languages 参数上限 50；主语言排在前面
LANGUAGE_CODES = (
    # 主要语言 + 常见原著语种（如 My Name Is Red 的土耳其语原名 Benim Adım Kırmızı）
    "en", "zh", "zh-hant", "ja", "ko", "tr", "fr", "de", "es", "it", "pt", "ru",
    "nl", "pl", "sv", "cs", "hu", "ro", "uk", "el", "ar", "fa", "he", "hi", "bn",
    "ur", "id", "ms", "vi", "th", "da", "no", "fi", "ca", "sr", "hr", "bg", "sk",
    "sl", "lt", "lv", "et", "ka", "hy", "az", "uz", "kk", "ta", "te", "ml", "mr",
    "gu", "pa", "ne", "si", "my", "km", "lo", "mn", "sw", "af", "is", "ga",
)
_WIKIDATA_LANGUAGES = "|".join(LANGUAGE_CODES[:50])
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


@dataclass
class TranslationInfo:
    qid: str | None = None
    title_variants: list[str] = field(default_factory=list)
    author_variants: list[str] = field(default_factory=list)
    # ok: 返回了结果；empty: 正常查询但无匹配；timeout/error: 查询失败（静默降级）
    status: str = "ok"
    error: str | None = None

    @property
    def has_variants(self) -> bool:
        return bool(self.title_variants or self.author_variants)


class TranslationLookup:
    def __init__(
        self,
        *,
        enabled: bool = True,
        timeout_seconds: float = 2.5,
        ttl_seconds: int = 7 * 86400,
        cache: dict[str, tuple[float, TranslationInfo]] | None = None,
    ) -> None:
        self.enabled = enabled
        self.timeout_seconds = timeout_seconds
        self.ttl_seconds = ttl_seconds
        self._cache: dict[str, tuple[float, TranslationInfo]] = cache if cache is not None else {}

    async def lookup(
        self, text: str, *, language: str | None = None, author: str | None = None
    ) -> TranslationInfo:
        key = " ".join((text or "").split())
        author_key = " ".join((author or "").split())
        if not self.enabled or not key or len(key) > 40:
            return TranslationInfo()
        cache_key = f"{key}|{author_key.casefold()}" if author_key else key
        now = time.monotonic()
        cached = self._cache.get(cache_key)
        if cached is not None and cached[0] > now:
            info = cached[1]
            return TranslationInfo(
                qid=info.qid,
                title_variants=list(info.title_variants),
                author_variants=list(info.author_variants),
                status=info.status,
                error=info.error,
            )
        try:
            info = await asyncio.wait_for(
                self._lookup(key, language, author_key or None), timeout=self.timeout_seconds
            )
        except TimeoutError as exc:
            logger.warning("wikidata translation lookup timed out for %r: %s", key, exc)
            info = TranslationInfo(status="timeout", error=f"timeout after {self.timeout_seconds}s")
        except Exception as exc:  # noqa: BLE001 - 查找失败静默放弃
            logger.warning("wikidata translation lookup failed for %r: %s", key, exc)
            info = TranslationInfo(status="error", error=f"{type(exc).__name__}: {exc}"[:200])
        if info.status == "ok" and not (info.has_variants or info.qid):
            info.status = "empty"
        ttl = self.ttl_seconds if info.has_variants or info.qid else 600
        self._cache[cache_key] = (now + ttl, info)
        if len(self._cache) > 2048:
            for stale_key in list(self._cache.keys())[:1024]:
                self._cache.pop(stale_key, None)
        return TranslationInfo(
            qid=info.qid,
            title_variants=list(info.title_variants),
            author_variants=list(info.author_variants),
            status=info.status,
            error=info.error,
        )

    async def translate_title(self, text: str, *, language: str | None = None) -> list[str]:
        """兼容旧接口：仅返回多语言书名变体。"""
        info = await self.lookup(text, language=language)
        return list(info.title_variants)

    async def translate_work(
        self, text: str, *, language: str | None = None, author: str | None = None
    ) -> TranslationInfo:
        return await self.lookup(text, language=language, author=author)

    async def _lookup(
        self, text: str, language: str | None, author: str | None = None
    ) -> TranslationInfo:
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
                # 回退：wbsearchentities 受 language 限制；用跨语言全文搜索再找一次
                fallback_query = f"{text} {author}".strip() if author else text
                fallback_response = await client.get(
                    WIKIDATA_API,
                    params={
                        "action": "query",
                        "list": "search",
                        "srsearch": fallback_query,
                        "srnamespace": 0,
                        "srlimit": 5,
                        "format": "json",
                    },
                )
                fallback_response.raise_for_status()
                fallback_hits = (
                    (fallback_response.json() or {}).get("query") or {}
                ).get("search") or []
                ids = [
                    str(hit["title"])
                    for hit in fallback_hits
                    if str(hit.get("title") or "").startswith("Q")
                ][:3]
            if not ids:
                return TranslationInfo(status="empty")
            entity_response = await client.get(
                WIKIDATA_API,
                params={
                    "action": "wbgetentities",
                    "ids": "|".join(ids),
                    "props": "labels|aliases|claims",
                    "languages": _WIKIDATA_LANGUAGES,
                    "format": "json",
                },
            )
            entity_response.raise_for_status()
            entity_payload = entity_response.json() or {}
            if entity_payload.get("error"):
                raise RuntimeError(f"wikidata error: {entity_payload['error'].get('code')}")
            entities = entity_payload.get("entities") or {}

            chosen_id: str | None = None
            chosen: dict = {}
            for entity_id in ids:
                entity = entities.get(entity_id) or {}
                if self._is_work(entity):
                    chosen_id = entity_id
                    chosen = entity
                    break
            if chosen_id is None:
                return TranslationInfo(status="empty")

            variants: list[str] = []
            original = text.strip().casefold()
            labels = chosen.get("labels") or {}
            for code in LANGUAGE_CODES:
                value = (labels.get(code) or {}).get("value")
                if not value:
                    continue
                cleaned = " ".join(str(value).split())
                if cleaned and cleaned.casefold() != original and cleaned not in variants:
                    variants.append(cleaned)
                if len(variants) >= 10:
                    break
            aliases = chosen.get("aliases") or {}
            for code in LANGUAGE_CODES:
                for alias in aliases.get(code) or []:
                    value = alias.get("value") if isinstance(alias, dict) else alias
                    cleaned = " ".join(str(value or "").split())
                    if cleaned and cleaned.casefold() != original and cleaned not in variants:
                        variants.append(cleaned)
                    if len(variants) >= 12:
                        break
                if len(variants) >= 12:
                    break

            author_qids: list[str] = []
            for claim in (chosen.get("claims") or {}).get("P50") or []:
                try:
                    qid = claim["mainsnak"]["datavalue"]["value"]["id"]
                except (KeyError, TypeError):
                    continue
                if qid and qid not in author_qids:
                    author_qids.append(qid)
                if len(author_qids) >= 3:
                    break

            author_variants: list[str] = []
            if author_qids:
                author_response = await client.get(
                    WIKIDATA_API,
                    params={
                        "action": "wbgetentities",
                        "ids": "|".join(author_qids),
                        "props": "labels|aliases",
                        "languages": _WIKIDATA_LANGUAGES,
                        "format": "json",
                    },
                )
                author_response.raise_for_status()
                author_entities = (author_response.json() or {}).get("entities") or {}
                original_author = (author or "").strip().casefold()
                for qid in author_qids:
                    person = author_entities.get(qid) or {}
                    person_labels = person.get("labels") or {}
                    for code in LANGUAGE_CODES:
                        value = (person_labels.get(code) or {}).get("value")
                        cleaned = " ".join(str(value or "").split())
                        if (
                            cleaned
                            and cleaned.casefold() != original_author
                            and cleaned not in author_variants
                        ):
                            author_variants.append(cleaned)
                        if len(author_variants) >= 8:
                            break
                    person_aliases = person.get("aliases") or {}
                    for code in LANGUAGE_CODES:
                        for alias in person_aliases.get(code) or []:
                            value = alias.get("value") if isinstance(alias, dict) else alias
                            cleaned = " ".join(str(value or "").split())
                            if (
                                cleaned
                                and cleaned.casefold() != original_author
                                and cleaned not in author_variants
                            ):
                                author_variants.append(cleaned)
                            if len(author_variants) >= 10:
                                break
                        if len(author_variants) >= 10:
                            break
                    if len(author_variants) >= 10:
                        break
        return TranslationInfo(
            qid=chosen_id,
            title_variants=variants,
            author_variants=author_variants,
        )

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
