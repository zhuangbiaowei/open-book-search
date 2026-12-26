from __future__ import annotations

from pathlib import Path

from obs_eval.dedup import evaluate_pairs
from obs_eval.metrics import hit_at_k, mrr, ndcg_at_k, percentile, summarize
from obs_eval.runner import is_match, load_queries

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_metrics_basic_behaviour() -> None:
    rels = [0, 1, 0, 0, 1]
    assert hit_at_k(rels, 1) == 0.0
    assert hit_at_k(rels, 2) == 1.0
    assert mrr(rels) == 0.5
    assert 0 < ndcg_at_k(rels, 10) < 1
    assert ndcg_at_k([1, 0, 0], 10) == 1.0
    assert percentile([1, 2, 3, 4, 5], 50) == 3.0
    summary = summarize(
        [
            {"id": "a", "category": "title", "error": None, "hit_at_1": 1, "hit_at_5": 1, "ndcg_at_10": 1, "mrr": 1, "latency_ms": 10, "partial": False},
            {"id": "b", "category": "title", "error": None, "hit_at_1": 0, "hit_at_5": 0, "ndcg_at_10": 0, "mrr": 0, "latency_ms": 30, "partial": True},
            {"id": "c", "category": "author", "error": "timeout", "latency_ms": 1000},
        ]
    )
    assert summary["total"] == 3 and summary["errors"] == 1
    assert summary["top5_hit_rate"] == 0.5
    assert summary["partial_rate"] == 0.5
    assert summary["by_category"]["title"]["count"] == 2
    assert summary["latency_ms"]["max"] == 30.0


def test_is_match_title_and_author() -> None:
    result = {
        "title": "Pride and Prejudice",
        "original_title": None,
        "authors": ["jane austen"],
    }
    assert is_match(result, {"title": "Pride and Prejudice"}) is True
    assert is_match(result, {"title": "Pride and Prejudice", "author": "Jane Austen"}) is True
    assert is_match(result, {"title": "Sense and Sensibility"}) is False
    assert is_match(result, {"title": "Pride and Prejudice", "author": "Emily Brontë"}) is False
    assert is_match(
        {"title": "史记菁华录", "authors": []}, {"title_any": ["史记菁华录", "史记"]}
    ) is True


def test_seed_dataset_is_complete_and_valid() -> None:
    queries = load_queries(REPO_ROOT / "packages/eval/queries/seed.jsonl")
    assert len(queries) >= 200
    assert {q.category for q in queries} == {
        "title",
        "keyword",
        "author",
        "isbn",
        "year",
        "natural",
        "chinese",
        "pinyin",
    }
    allowed_params = {
        "q",
        "title",
        "author",
        "isbn",
        "doi",
        "publisher",
        "year_from",
        "year_to",
        "lang",
        "access_type",
        "format",
        "sort",
        "page",
        "page_size",
    }
    ids = [q.id for q in queries]
    assert len(ids) == len(set(ids))
    for query in queries:
        assert query.expect, f"{query.id} has no expectation"
        assert query.params, f"{query.id} has no params"
        assert set(query.params) <= allowed_params, f"{query.id} uses unsupported params"
        assert "text" not in query.params


def test_dedup_pairs_accuracy_meets_threshold() -> None:
    report = evaluate_pairs(REPO_ROOT / "packages/eval/dedup_pairs.jsonl")
    assert report["total"] >= 30
    assert report["accuracy"] >= 0.95


def test_access_metrics_and_version_match_accuracy():
    from obs_eval.metrics import access_metrics, version_match_accuracy

    results = [
        {
            "access_points": [
                {
                    "access_type": "free_download",
                    "status": "valid",
                    "edition_id": "e1",
                }
            ]
        },
        {
            "access_points": [
                {"access_type": "metadata_only", "status": "valid", "edition_id": "e2"}
            ]
        },
        {
            "access_points": [
                {"access_type": "purchase", "status": "broken", "edition_id": None}
            ]
        },
    ]
    metrics = access_metrics(results)
    assert metrics["results"] == 3
    assert metrics["access_coverage"] == round(1 / 3, 4)
    assert metrics["authorized_free_download_coverage"] == round(1 / 3, 4)
    assert metrics["entry_validity_rate"] == round(2 / 3, 4)
    assert metrics["edition_link_rate"] == round(2 / 3, 4)
    assert version_match_accuracy(
        [
            {"edition_id": "e1", "expected_edition_id": "e1"},
            {"edition_id": "e2", "expected_edition_id": "e3"},
        ]
    ) == 0.5
