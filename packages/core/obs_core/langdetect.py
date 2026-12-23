"""轻量查询语言检测（无外部依赖）。

规则：
1. 非拉丁文字按 Unicode 区块判断：假名→ja；谚文→ko；汉字→zh；西里尔→ru；希腊→el；阿拉伯→ar；
   希伯来→he；天城文→hi；泰文→th；
2. 拉丁字母：按常见停用词命中数判断 en/fr/de/es/it/pt/nl；无停用词命中时回退 `default_latin`
   （默认 en，可传 None 关闭回退）；
3. 无文字（ISBN/数字/空）→ None。

用途：QueryPlanner 把结果写入 `ParsedQuery.lang_hint`，Ranker 据此优先展示「与输入同语言」的书目，
再展示其它语言译本。
"""

from __future__ import annotations

import re
from collections import Counter

_SCRIPTS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ja", re.compile(r"[\u3040-\u30ff]")),  # 平假名/片假名
    ("ko", re.compile(r"[\uac00-\ud7af\u1100-\u11ff]")),
    ("zh", re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")),
    ("ru", re.compile(r"[\u0400-\u04ff]")),
    ("el", re.compile(r"[\u0370-\u03ff]")),
    ("ar", re.compile(r"[\u0600-\u06ff]")),
    ("he", re.compile(r"[\u0590-\u05ff]")),
    ("hi", re.compile(r"[\u0900-\u097f]")),
    ("th", re.compile(r"[\u0e00-\u0e7f]")),
)

_LATIN_RE = re.compile(r"[A-Za-z\u00c0-\u024f]")
_WORD_RE = re.compile(r"[a-z\u00c0-\u024f]+")

_STOPWORDS: dict[str, set[str]] = {
    "en": {"the", "and", "of", "in", "to", "a", "an", "is", "for", "with", "on", "by", "at", "from", "or"},
    "fr": {"le", "la", "les", "des", "et", "du", "un", "une", "dans", "pour", "sur", "au", "aux"},
    "de": {"der", "die", "das", "und", "ein", "eine", "mit", "von", "zu", "im", "auf", "für"},
    "es": {"el", "los", "las", "de", "y", "en", "un", "una", "del", "por", "para", "con"},
    "it": {"il", "lo", "gli", "la", "le", "di", "e", "che", "un", "una", "per", "con"},
    "pt": {"os", "as", "um", "uma", "de", "e", "em", "com", "para", "do", "da"},
    "nl": {"de", "het", "een", "en", "van", "in", "op", "voor", "met"},
}


def detect_language(text: str | None, *, default_latin: str | None = "en") -> str | None:
    """检测查询文本的主要语言代码（ISO 639-1）；无法判断时返回 None。"""
    if not text or not text.strip():
        return None
    for code, pattern in _SCRIPTS:
        if pattern.search(text):
            return code
    if not _LATIN_RE.search(text):
        return None
    tokens = _WORD_RE.findall(text.lower())
    scores: Counter[str] = Counter()
    for lang, words in _STOPWORDS.items():
        for token in tokens:
            if token in words:
                scores[lang] += 1
    if scores:
        best, count = scores.most_common(1)[0]
        if count > 0:
            return best
    return default_latin
