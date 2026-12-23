"""元数据归一化：书名、作者、ISBN、DOI、语言、年份、格式。

所有函数均为纯函数，无 I/O，可被 Normalizer/Resolver/Ranker/连接器复用。
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from obs_core.models import AdapterRecord, Format
from obs_core.zh import to_pinyin, to_simplified

_CJK_RE = re.compile(
    r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]"
)
_LEADING_ARTICLE_RE = re.compile(r"^(the|a|an|le|la|les|der|die|das|el|los|las|il|lo|gli)\s+")
_NON_WORD_RE = re.compile(r"[^\w\s]+", re.UNICODE)
_WS_RE = re.compile(r"\s+")

_LANG_MAP = {
    "eng": "en", "english": "en",
    "zho": "zh", "chi": "zh", "chinese": "zh", "中文": "zh", "zht": "zh", "cmn": "zh",
    "fre": "fr", "fra": "fr", "french": "fr",
    "ger": "de", "deu": "de", "german": "de",
    "spa": "es", "spanish": "es",
    "ita": "it", "italian": "it",
    "por": "pt", "portuguese": "pt",
    "rus": "ru", "russian": "ru",
    "jpn": "ja", "japanese": "ja",
    "kor": "ko", "korean": "ko",
    "lat": "la", "latin": "la",
    "grc": "el", "gre": "el", "ell": "el", "greek": "el",
    "ara": "ar", "arabic": "ar",
    "nld": "nl", "dut": "nl", "dutch": "nl",
    "pol": "pl", "polish": "pl",
    "swe": "sv", "swedish": "sv",
    "dan": "da", "danish": "da",
    "nor": "no", "norwegian": "no",
    "fin": "fi", "finnish": "fi",
    "ces": "cs", "cze": "cs", "czech": "cs",
    "tur": "tr", "turkish": "tr",
    "hin": "hi", "hindi": "hi",
    "vie": "vi", "vietnamese": "vi",
    "tha": "th", "thai": "th",
    "heb": "he", "hebrew": "he",
    "ukr": "uk", "ukrainian": "uk",
    "ron": "ro", "rum": "ro", "romanian": "ro",
    "hun": "hu", "hungarian": "hu",
    "fas": "fa", "per": "fa", "persian": "fa",
    "san": "sa", "sanskrit": "sa",
    "tam": "ta", "tamil": "ta",
    "ind": "id", "indonesian": "id",
    "msa": "ms", "may": "ms", "malay": "ms",
    "cat": "ca", "catalan": "ca",
    "srp": "sr", "hrv": "hr", "bul": "bg", "slo": "sk", "slv": "sl",
    "lit": "lt", "lav": "lv", "est": "et",
    "non": "non", "ang": "ang", "gsw": "gsw",
}


# ---------------------------------------------------------------------------
# 文本
# ---------------------------------------------------------------------------


def _strip_latin_marks(text: str) -> str:
    """去掉拉丁字母的变音符号（é → e），但保留日文假名的浊音/半浊音（ペ ≠ ベ）。

    NFD 会把日文浊音假名（ベ/ペ/バ/パ…）拆成「清音 + 组合标记」；若对全部 Mn 类组合标记做剥离，
    ペスト 与 ベスト 就会被错误归一成同一个词。这里只剥离拉丁字母范围的组合标记。
    """
    decomposed = unicodedata.normalize("NFD", text)
    out: list[str] = []
    for ch in decomposed:
        if unicodedata.category(ch) == "Mn" and out:
            base = out[-1]
            is_latin_base = (
                base.isascii()
                or "\u00c0" <= base <= "\u024f"
                or "\u1e00" <= base <= "\u1eff"
            )
            if is_latin_base:
                continue
        out.append(ch)
    return unicodedata.normalize("NFC", "".join(out))


def normalize_text(value: str | None) -> str:
    """简繁归一（转简体）+ NFKC + casefold + 去标点 + 压缩空白。保留 CJK/西里尔/希腊字母。"""
    if not value:
        return ""
    text = to_simplified(value)
    text = unicodedata.normalize("NFKC", text).casefold()
    text = _strip_latin_marks(text)
    text = _NON_WORD_RE.sub(" ", text)
    return _WS_RE.sub(" ", text).strip()


def normalize_title(value: str | None) -> str:
    text = normalize_text(value)
    return _LEADING_ARTICLE_RE.sub("", text).strip()


def is_cjk(text: str) -> bool:
    return bool(_CJK_RE.search(text or ""))


def char_bigrams(text: str) -> list[str]:
    """CJK 无空格文本的 bigram 切分；单字则返回单字。"""
    compact = re.sub(r"\s+", "", text)
    if len(compact) <= 1:
        return [compact] if compact else []
    return [compact[i : i + 2] for i in range(len(compact) - 1)]


def tokenize(text: str | None) -> list[str]:
    """检索用 token：英文按词，CJK 按 bigram（保留整段连续 CJK 串）。"""
    norm = normalize_text(text)
    if not norm:
        return []
    tokens: list[str] = []
    for piece in norm.split(" "):
        if is_cjk(piece):
            tokens.append(piece)
            if len(piece) > 2:
                tokens.extend(char_bigrams(piece))
        else:
            tokens.append(piece)
    return list(dict.fromkeys(tokens))


def normalize_author(value: str | None) -> str:
    """作者名归一：'Austen, Jane (1775-1817)' → 'jane austen'。"""
    if not value:
        return ""
    text = re.sub(r"\(.*?\)", " ", value)
    text = re.sub(r"\b\d{3,4}\s*[-–—]\s*\d{0,4}\b", " ", text)
    text = text.strip().strip(",;")
    if "," in text and not is_cjk(text):
        last, _, first = text.partition(",")
        text = f"{first.strip()} {last.strip()}".strip()
    return normalize_text(text)


def author_tokens(value: str | None) -> list[str]:
    return [t for t in normalize_author(value).split(" ") if t]


def split_authors(value: str | None) -> list[str]:
    """拆分多作者字符串（'A and B'、'A; B'、'A & B'）。"""
    if not value:
        return []
    parts = re.split(r"\s*(?:;|；| and | & |、|，|, (?=[^,]*$))\s*", value)
    return [p.strip() for p in parts if p.strip()]


# ---------------------------------------------------------------------------
# 标识符
# ---------------------------------------------------------------------------


def _isbn10_valid(value: str) -> bool:
    if len(value) != 10 or not value[:9].isdigit():
        return False
    if not (value[9].isdigit() or value[9].upper() == "X"):
        return False
    total = sum((10 - i) * int(ch) for i, ch in enumerate(value[:9]))
    total += 10 if value[9].upper() == "X" else int(value[9])
    return total % 11 == 0


def isbn10_to_13(isbn10: str) -> str | None:
    if not _isbn10_valid(isbn10):
        return None
    core = "978" + isbn10[:9]
    total = sum((1 if i % 2 == 0 else 3) * int(ch) for i, ch in enumerate(core))
    check = (10 - total % 10) % 10
    return core + str(check)


def _isbn13_valid(value: str) -> bool:
    if len(value) != 13 or not value.isdigit() or not value.startswith(("978", "979")):
        return False
    total = sum((1 if i % 2 == 0 else 3) * int(ch) for i, ch in enumerate(value[:12]))
    return (10 - total % 10) % 10 == int(value[12])


def normalize_isbn(raw: str | None) -> tuple[str | None, str | None]:
    """返回 (isbn10, isbn13)。校验位不通过则视为无效，返回 None。"""
    if not raw:
        return None, None
    cleaned = re.sub(r"[^0-9Xx]", "", str(raw)).upper()
    if len(cleaned) == 10 and _isbn10_valid(cleaned):
        return cleaned, isbn10_to_13(cleaned)
    if len(cleaned) == 13 and _isbn13_valid(cleaned):
        return None, cleaned
    return None, None


def normalize_doi(raw: str | None) -> str | None:
    if not raw:
        return None
    text = str(raw).strip().lower()
    text = re.sub(r"^https?://(dx\.)?doi\.org/", "", text)
    text = re.sub(r"^doi:\s*", "", text)
    match = re.match(r"^(10\.\d{4,9}/\S+)$", text)
    return match.group(1) if match else None


def normalize_oclc(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = re.sub(r"\D", "", str(raw))
    return cleaned or None


# ---------------------------------------------------------------------------
# 语言 / 年份 / 格式
# ---------------------------------------------------------------------------


def normalize_language(code: str | None) -> str | None:
    if not code:
        return None
    key = str(code).strip().lower().replace("_", "-")
    if not key:
        return None
    primary = key.split("-")[0]
    if primary in _LANG_MAP:
        return _LANG_MAP[primary]
    if len(primary) == 2 and primary.isalpha():
        return primary
    return None


def parse_year(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        year = value
    else:
        match = re.search(r"(1[0-9]{3}|20[0-2][0-9])", str(value))
        if not match:
            return None
        year = int(match.group(1))
    return year if 1000 <= year <= 2100 else None


def normalize_format(value: str | None) -> Format:
    if not value:
        return Format.UNKNOWN
    text = str(value).lower()
    if "epub" in text:
        return Format.EPUB
    if "pdf" in text:
        return Format.PDF
    if "mobi" in text or "kindle" in text or "kf8" in text or "azw" in text:
        return Format.MOBI
    if "text/plain" in text or text in {"txt", "text"} or "utf-8" in text:
        return Format.TXT
    if "html" in text or "xhtml" in text or "web" in text:
        return Format.HTML
    if "audio" in text or "mp3" in text:
        return Format.AUDIO
    return Format.UNKNOWN


# ---------------------------------------------------------------------------
# 指纹与相似度
# ---------------------------------------------------------------------------


def fingerprint(title: str | None, authors: list[str] | None) -> str:
    """候选召回指纹：归一标题 + 第一作者（用于 pg_trgm 候选配对，不直接判等）。"""
    first_author = normalize_author(authors[0]) if authors else ""
    return f"{normalize_title(title)}|{first_author}".strip("|")


def jaccard(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def token_overlap(query_tokens: list[str], target_tokens: list[str]) -> float:
    """查询侧 token 覆盖率（适合"短查询匹配长标题"）。"""
    if not query_tokens or not target_tokens:
        return 0.0
    q = set(query_tokens)
    t = set(target_tokens)
    return len(q & t) / len(q)


def title_similarity(left: str | None, right: str | None) -> float:
    """标题相似度 0..1：归一相等=1，否则 token 覆盖率与 Jaccard 的加权。"""
    a = normalize_title(left)
    b = normalize_title(right)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    ta, tb = set(tokenize(a)), set(tokenize(b))
    if not ta or not tb:
        return 0.0
    if a in b or b in a:
        return 0.92
    coverage = len(ta & tb) / min(len(ta), len(tb))
    jac = jaccard(ta, tb)
    return round(0.6 * coverage + 0.4 * jac, 4)


def author_similarity(
    list_a: list[str],
    list_b: list[str],
    alias_table: Any | None = None,
) -> float:
    """作者集合相似度（0..1）。

    匹配来源（任一命中即认为匹配）：
    1. 归一后相等，或经别名表（config/aliases.yaml）命中同一作者（如 孙武 ↔ Sun Tzu）；
    2. token 集合/拼音 token 集合一致（如 "Mu Qian" ↔ 錢穆，拼音均为 qian mu）；
    3. 部分 token 重合（≥2 个 token 或覆盖率 ≥0.5）。
    """

    def variants(raw: str) -> list[str]:
        norm = normalize_author(raw)
        if not norm:
            return []
        result = [norm]
        if alias_table is not None and hasattr(alias_table, "expand_author"):
            for variant in alias_table.expand_author(raw):
                normalized = normalize_author(variant)
                if normalized and normalized not in result:
                    result.append(normalized)
        return result

    def pinyin_tokens(raw: str) -> set[str]:
        return {token for token in to_pinyin(raw).split(" ") if token}

    if not list_a or not list_b:
        return 0.0

    best = 0.0
    for raw_a in list_a:
        variants_a = variants(raw_a)
        if not variants_a:
            continue
        tokens_a = set(author_tokens(raw_a))
        pinyin_a = pinyin_tokens(raw_a)
        for raw_b in list_b:
            variants_b = variants(raw_b)
            if not variants_b:
                continue
            tokens_b = set(author_tokens(raw_b))
            pinyin_b = pinyin_tokens(raw_b)

            if set(variants_a) & set(variants_b):
                best = 1.0
                break
            # 拼音 token 集合一致（罗马拼音姓名，顺序不敏感：Mu Qian ↔ 錢穆）
            if pinyin_a and pinyin_b and pinyin_a == pinyin_b:
                best = 1.0
                break
            # 部分拼音重合（如只写了姓）
            if pinyin_a and pinyin_b:
                inter_py = len(pinyin_a & pinyin_b)
                if inter_py:
                    score_py = inter_py / max(len(pinyin_a), len(pinyin_b))
                    if score_py >= 0.5:
                        best = max(best, 0.5 + 0.5 * score_py)

            if tokens_a and tokens_b:
                inter = len(tokens_a & tokens_b)
                if inter == 0:
                    continue
                score = inter / max(len(tokens_a), len(tokens_b))
                if inter >= 2 or score >= 0.5:
                    best = max(best, min(1.0, 0.5 + 0.5 * score))
        if best >= 1.0:
            break
    return round(best, 4)


def normalize_record(record: AdapterRecord) -> AdapterRecord:
    """把连接器返回的原始记录做字段归一（返回新对象，不修改入参）。"""
    title = (record.title or "").strip()
    if not title:
        raise ValueError("record title is empty")

    isbn10, isbn13 = normalize_isbn(record.isbn13 or record.isbn10)
    authors = [normalize_author(a) for a in record.authors if normalize_author(a)]
    translators = [normalize_author(t) for t in record.translators if normalize_author(t)]
    formats = list(dict.fromkeys(f for f in record.formats if f))
    return AdapterRecord(
        source_id=record.source_id,
        source_record_id=record.source_record_id,
        title=title,
        authors=authors,
        original_title=record.original_title.strip() if record.original_title else None,
        translators=translators,
        language=normalize_language(record.language),
        publisher=record.publisher.strip() if record.publisher else None,
        published_year=parse_year(record.published_year),
        isbn10=isbn10,
        isbn13=isbn13,
        doi=normalize_doi(record.doi),
        oclc=normalize_oclc(record.oclc),
        subjects=[s.strip() for s in record.subjects if s and s.strip()],
        description=record.description.strip() if record.description else None,
        cover_url=record.cover_url,
        toc=[t.strip() for t in record.toc if t and t.strip()],
        formats=formats,
        access_points=record.access_points,
        metadata_license=record.metadata_license,
        source_url=record.source_url,
        popularity=record.popularity,
        extra=dict(record.extra),
    )
