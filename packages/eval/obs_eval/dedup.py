"""归并准确率评测：对标注候选对运行 Resolver.decide。

数据格式（JSONL）：
{"left": {"title": "...", "authors": ["..."], "year": 1813, ...},
 "right": {"title": "...", "authors": ["..."], "year": 1813, ...},
 "same": true}
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from obs_core.models import AdapterRecord
from obs_core.resolver import ResolveConfig, WorkRef, decide


def _record(side: dict[str, Any], source_id: str) -> AdapterRecord:
    return AdapterRecord(
        source_id=source_id,
        source_record_id=side.get("id", "x"),
        title=side.get("title", ""),
        authors=list(side.get("authors") or []),
        language=side.get("language"),
        publisher=side.get("publisher"),
        published_year=side.get("year"),
        isbn13=side.get("isbn13"),
        isbn10=side.get("isbn10"),
        doi=side.get("doi"),
    )


def _work_ref(side: dict[str, Any], work_id: str) -> WorkRef:
    record = _record(side, "right")
    return WorkRef(
        work_id=work_id,
        title=side.get("title", ""),
        original_title=side.get("original_title"),
        authors=list(side.get("authors") or []),
        language=side.get("language"),
        publisher=side.get("publisher"),
        year=side.get("year"),
        identifiers=record.identifiers(),
    )


def evaluate_pairs(path: str | Path, config: ResolveConfig | None = None) -> dict[str, Any]:
    cfg = config or ResolveConfig()
    pairs: list[dict[str, Any]] = []
    with Path(path).open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line and not line.startswith("#"):
                pairs.append(json.loads(line))

    correct = 0
    false_merge = 0  # 不同书被合并
    missed_merge = 0  # 同书未合并（create_new / review）
    details: list[dict[str, Any]] = []
    for index, pair in enumerate(pairs):
        left = _record(pair["left"], "left")
        ref = _work_ref(pair["right"], f"w{index}")
        decision = decide(left, [ref], cfg)
        predicted_same = decision.should_merge
        expected_same = bool(pair.get("same"))
        ok = predicted_same == expected_same
        if ok:
            correct += 1
        elif predicted_same and not expected_same:
            false_merge += 1
        elif expected_same and not predicted_same:
            missed_merge += 1
        if not ok:
            details.append(
                {
                    "index": index,
                    "expected_same": expected_same,
                    "predicted": decision.type.value,
                    "score": decision.score,
                    "reason": decision.reason,
                    "left": pair["left"].get("title"),
                    "right": pair["right"].get("title"),
                }
            )

    total = len(pairs)
    return {
        "total": total,
        "accuracy": round(correct / total, 4) if total else 0.0,
        "false_merge": false_merge,
        "missed_merge": missed_merge,
        "errors": details[:30],
    }
