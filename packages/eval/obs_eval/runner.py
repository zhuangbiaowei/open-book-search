"""评测执行器：对运行中的 REST API 跑题库并产出报告。"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from obs_core.normalize import author_similarity, title_similarity

from obs_eval.metrics import access_metrics, hit_at_k, mrr, ndcg_at_k, summarize


@dataclass
class EvalQuery:
    id: str
    category: str
    params: dict[str, Any] = field(default_factory=dict)
    expect: dict[str, Any] = field(default_factory=dict)


def load_queries(path: str | Path) -> list[EvalQuery]:
    queries: list[EvalQuery] = []
    with Path(path).open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            payload = json.loads(line)
            queries.append(
                EvalQuery(
                    id=str(payload.get("id") or f"line-{line_number}"),
                    category=str(payload.get("category") or "uncategorized"),
                    params=dict(payload.get("query") or {}),
                    expect=dict(payload.get("expect") or {}),
                )
            )
    return queries


def is_match(result: dict[str, Any], expect: dict[str, Any]) -> bool:
    titles = list(expect.get("title_any") or [])
    if expect.get("title"):
        titles.append(expect["title"])
    if titles:
        candidates = [result.get("title") or ""]
        if result.get("original_title"):
            candidates.append(result["original_title"])
        best = max(
            title_similarity(expected, candidate)
            for expected in titles
            for candidate in candidates
        )
        if best < 0.8:
            return False
    authors = list(expect.get("author_any") or [])
    if expect.get("author"):
        authors.append(expect["author"])
    return not (authors and author_similarity(authors, result.get("authors") or []) < 0.5)


async def evaluate(
    api_base: str,
    queries: list[EvalQuery],
    *,
    concurrency: int = 4,
    timeout: float = 30.0,
) -> dict[str, Any]:
    semaphore = asyncio.Semaphore(concurrency)
    async with httpx.AsyncClient(base_url=api_base.rstrip("/"), timeout=timeout) as client:

        async def evaluate_one(item: EvalQuery) -> dict[str, Any]:
            params = dict(item.params)
            if "text" in params and "q" not in params:
                params["q"] = params.pop("text")
            params.setdefault("page_size", 10)
            async with semaphore:
                started = time.perf_counter()
                try:
                    response = await client.get("/api/v1/search", params=params)
                except Exception as exc:  # noqa: BLE001
                    return {
                        "id": item.id,
                        "category": item.category,
                        "error": f"{type(exc).__name__}: {exc}"[:300],
                        "latency_ms": (time.perf_counter() - started) * 1000,
                    }
                latency_ms = (time.perf_counter() - started) * 1000
            if response.status_code != 200:
                return {
                    "id": item.id,
                    "category": item.category,
                    "error": f"http {response.status_code}",
                    "latency_ms": latency_ms,
                }
            payload = response.json()
            results = payload.get("results") or []
            relevances = [1 if is_match(result, item.expect) else 0 for result in results]
            return {
                "id": item.id,
                "category": item.category,
                "error": None,
                "hit_at_1": hit_at_k(relevances, 1),
                "hit_at_5": hit_at_k(relevances, 5),
                "ndcg_at_10": round(ndcg_at_k(relevances, 10), 4),
                "mrr": round(mrr(relevances), 4),
                "latency_ms": latency_ms,
                "server_ms": (payload.get("timings_ms") or {}).get("total"),
                "partial": bool(payload.get("partial")),
                "results_count": len(results),
                "top_titles": [result.get("title") for result in results[:3]],
                "access": access_metrics(results),
            }

        outcomes = await asyncio.gather(*(evaluate_one(item) for item in queries))
    return summarize(list(outcomes))
