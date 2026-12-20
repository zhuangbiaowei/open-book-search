"""评测命令行：python -m obs_eval run|dedup ..."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from obs_core.config import load_resolve_config

from obs_eval.dedup import evaluate_pairs
from obs_eval.runner import evaluate, load_queries


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="obs_eval", description="OpenBookSearch 评测工具")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="对运行中的 API 跑搜索评测题库")
    run.add_argument("--api", default="http://localhost:8000")
    run.add_argument("--queries", default="packages/eval/queries/seed.jsonl")
    run.add_argument("--category", default=None)
    run.add_argument("--limit", type=int, default=None)
    run.add_argument("--concurrency", type=int, default=2)
    run.add_argument("--out", default=None, help="报告输出 JSON 文件")

    dedup = sub.add_parser("dedup", help="评测归并准确率（离线）")
    dedup.add_argument("--pairs", default="packages/eval/dedup_pairs.jsonl")
    dedup.add_argument("--config", default="config/resolve.yaml")
    dedup.add_argument("--out", default=None)

    args = parser.parse_args(argv)

    if args.command == "run":
        queries = load_queries(args.queries)
        if args.category:
            queries = [q for q in queries if q.category == args.category]
        if args.limit:
            queries = queries[: args.limit]
        report = asyncio.run(evaluate(args.api, queries, concurrency=args.concurrency))
        print(json.dumps(report, ensure_ascii=False, indent=2))
        if args.out:
            with open(args.out, "w", encoding="utf-8") as handle:
                json.dump(report, handle, ensure_ascii=False, indent=2)
        return 0 if report["errors"] == 0 else 1

    if args.command == "dedup":
        config = load_resolve_config(args.config)
        report = evaluate_pairs(args.pairs, config)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        if args.out:
            with open(args.out, "w", encoding="utf-8") as handle:
                json.dump(report, handle, ensure_ascii=False, indent=2)
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
