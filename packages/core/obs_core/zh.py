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
