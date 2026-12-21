"""评测指标（对应产品规划第十章 / 开发计划 §九）。"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from typing import Any


def hit_at_k(relevances: Sequence[int], k: int) -> float:
    return 1.0 if any(relevances[:k]) else 0.0


def mrr(relevances: Sequence[int]) -> float:
    for index, rel in enumerate(relevances, start=1):
        if rel:
            return 1.0 / index
    return 0.0


def ndcg_at_k(relevances: Sequence[int], k: int = 10) -> float:
    dcg = 0.0
    for index, rel in enumerate(relevances[:k], start=1):
        if rel:
            dcg += 1.0 / math.log2(index + 1)
    ideal_hits = min(sum(1 for r in relevances if r), k)
    if ideal_hits == 0:
        return 0.0
    idcg = sum(1.0 / math.log2(index + 1) for index in range(1, ideal_hits + 1))
    return dcg / idcg if idcg else 0.0


def percentile(values: Iterable[float], p: float) -> float:
    data = sorted(float(v) for v in values)
    if not data:
        return 0.0
    if len(data) == 1:
        return data[0]
    rank = (len(data) - 1) * (p / 100.0)
    lower = int(math.floor(rank))
    upper = min(lower + 1, len(data) - 1)
    weight = rank - lower
    return data[lower] * (1 - weight) + data[upper] * weight


def mean(values: Iterable[float]) -> float:
    data = [float(v) for v in values]
    return sum(data) / len(data) if data else 0.0


def summarize(outcomes: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """把逐题结果汇总为报告（含分类指标与失败清单）。"""
    total = len(outcomes)
    errors = [o for o in outcomes if o.get("error")]
    valid = [o for o in outcomes if not o.get("error")]
    latencies = [o.get("latency_ms", 0) for o in valid]
    server_latencies = [o["server_ms"] for o in valid if isinstance(o.get("server_ms"), (int, float))]

    def _block(items: Sequence[dict[str, Any]]) -> dict[str, Any]:
        if not items:
            return {"count": 0}
        return {
            "count": len(items),
            "top1_hit_rate": round(mean(o.get("hit_at_1", 0) for o in items), 4),
            "top5_hit_rate": round(mean(o.get("hit_at_5", 0) for o in items), 4),
            "ndcg_at_10": round(mean(o.get("ndcg_at_10", 0) for o in items), 4),
            "mrr": round(mean(o.get("mrr", 0) for o in items), 4),
        }

    by_category: dict[str, Any] = {}
    for category in sorted({o.get("category", "unknown") for o in outcomes}):
        by_category[category] = _block([o for o in outcomes if o.get("category") == category])

    return {
        "total": total,
        "errors": len(errors),
        "valid": len(valid),
        "top1_hit_rate": round(mean(o.get("hit_at_1", 0) for o in valid), 4),
        "top5_hit_rate": round(mean(o.get("hit_at_5", 0) for o in valid), 4),
        "ndcg_at_10": round(mean(o.get("ndcg_at_10", 0) for o in valid), 4),
        "mrr": round(mean(o.get("mrr", 0) for o in valid), 4),
        "partial_rate": round(mean(1.0 if o.get("partial") else 0.0 for o in valid), 4),
        "latency_ms": {
            "p50": round(percentile(latencies, 50), 1),
            "p95": round(percentile(latencies, 95), 1),
            "max": round(max(latencies), 1) if latencies else 0.0,
        },
        "server_latency_ms": {
            "p50": round(percentile(server_latencies, 50), 1),
            "p95": round(percentile(server_latencies, 95), 1),
            "max": round(max(server_latencies), 1) if server_latencies else 0.0,
        },
        "by_category": by_category,
        "failures": [
            {"id": o["id"], "category": o.get("category"), "top_titles": o.get("top_titles")}
            for o in valid
            if not o.get("hit_at_5")
        ][:50],
        "error_details": [{"id": o["id"], "error": o.get("error")} for o in errors][:20],
    }
