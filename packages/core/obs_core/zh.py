"""中文简繁转换与查询变体生成（基于纯 Python 的 zhconv）。

用途：
- 归一化层：书名/作者/主题在比较与索引前统一转为简体，使「国史大纲」与「國史大綱」视为同一文本；
- 连接器层：检索时同时查询原文、简体与繁体写法，提升跨简繁书名/作者的召回（如 Open Library 收录
  《國史大綱》而用户输入简体）。
"""

from __future__ import annotations

import re
from functools import lru_cache

import zhconv
from pypinyin import Style, lazy_pinyin

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")


def has_cjk(text: str | None) -> bool:
    return bool(text and _CJK_RE.search(text))


@lru_cache(maxsize=4096)
def to_simplified(text: str) -> str:
    """繁体 → 简体。非中文文本原样返回。"""
    if not text or not has_cjk(text):
        return text
    return zhconv.convert(text, "zh-hans")


@lru_cache(maxsize=4096)
def to_traditional(text: str) -> str:
    """简体 → 繁体。非中文文本原样返回。"""
    if not text or not has_cjk(text):
        return text
    return zhconv.convert(text, "zh-hant")


def chinese_variants(text: str | None) -> list[str]:
    """返回去重后的候选写法：[原文, 简体, 繁体]（非中文只返回原文）。"""
    if not text:
        return []
    variants = [text, to_simplified(text), to_traditional(text)]
    return [variant for variant in dict.fromkeys(variants) if variant]


@lru_cache(maxsize=4096)
def to_pinyin(text: str | None) -> str:
    """转为无声调拼音（小写、空格分隔）。非中文片段原样保留并小写。

    例：國史大綱 → "guo shi da gang"；"Mu Qian" → "mu qian"。
    """
    if not text:
        return ""
    simplified = to_simplified(text)
    pieces = lazy_pinyin(simplified, errors="default")
    joined = " ".join(str(piece) for piece in pieces)
    return re.sub(r"\s+", " ", joined.lower()).strip()


@lru_cache(maxsize=4096)
def to_pinyin_compact(text: str | None) -> str:
    """紧凑全拼：國史大綱 → "guoshidagang"（仅保留 a-z0-9）。"""
    if not text:
        return ""
    return re.sub(r"[^a-z0-9]", "", to_pinyin(text))


@lru_cache(maxsize=4096)
def to_pinyin_initials(text: str | None) -> str:
    """拼音首字母：國史大綱 → "gsdg"。非中文片段不产生首字母（仅中文部分转首字母）。"""
    if not text or not has_cjk(text):
        return ""
    simplified = to_simplified(text)
    letters = lazy_pinyin(simplified, style=Style.FIRST_LETTER, errors="ignore")
    return re.sub(r"[^a-z0-9]", "", "".join(str(letter) for letter in letters).lower())


def pinyin_similarity(query: str | None, title: str | None) -> float:
    """拉丁字母查询（全拼/首字母）与中文标题拼音的匹配度（0..1）。

    - 查询必须不含 CJK 字符，且至少 2 个字母；
    - 全拼完全一致 → 1.0；首字母一致 → 0.95；全拼是该标题拼音的子串（≥4 字母）→ 0.85。
    """
    if not query or not title:
        return 0.0
    if has_cjk(query) and not has_cjk(title):
        # 反向拼音匹配：中文查询 ↔ 拉丁转写的中文书名（Open Library 常见，
        # 如 福尔摩斯 ↔ "Fu er mo si tan an ji" / "Da zhen tan Fu'ermosi"）
        q_pinyin = to_pinyin_compact(query)
        t_compact = re.sub(r"[^a-z0-9]", "", title.lower())
        if len(q_pinyin) >= 4 and len(t_compact) >= 4:
            if t_compact == q_pinyin:
                return 1.0
            if t_compact.startswith(q_pinyin):
                return 0.9
            if q_pinyin in t_compact:
                return 0.85
        return 0.0
    if has_cjk(query) or not has_cjk(title):
        return 0.0
    q_compact = re.sub(r"[^a-z0-9]", "", query.lower())
    if len(q_compact) < 2 or not q_compact.isalnum():
        return 0.0
    full = to_pinyin_compact(title)
    initials = to_pinyin_initials(title)
    if not full and not initials:
        return 0.0
    if q_compact == full:
        return 1.0
    if initials and q_compact == initials:
        return 0.95
    if len(q_compact) >= 4 and full and q_compact in full:
        return 0.85
    return 0.0
