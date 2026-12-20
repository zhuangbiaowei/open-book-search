"""极简 ULID 生成器（Crockford Base32，48bit 时间戳 + 80bit 随机数）。

不引入第三方依赖；全局 ID 在实例间可交换，符合架构文档 §5.2。
"""

from __future__ import annotations

import secrets
import time

_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def _encode(value: int, length: int) -> str:
    chars = []
    for _ in range(length):
        chars.append(_ALPHABET[value & 0x1F])
        value >>= 5
    return "".join(reversed(chars))


def new_ulid(timestamp_ms: int | None = None) -> str:
    """生成 26 位 ULID 字符串。"""
    ts = int(time.time() * 1000) if timestamp_ms is None else timestamp_ms
    rand = secrets.randbits(80)
    return _encode(ts, 10) + _encode(rand, 16)
