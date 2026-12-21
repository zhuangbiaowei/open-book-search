"""`obs` 命令行工具：数据库迁移、同步、探测、索引重建、数据源列表。"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from obs_api.container import Container
from obs_api.settings import Settings


def _print(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


async def _with_container(coro_factory: Any) -> Any:
    container = Container(Settings())
    await container.startup()
    try:
        return await coro_factory(container)
    finally:
        await container.shutdown()


def _api_dir() -> Path:
    return Path(__file__).resolve().parents[1]


def _run_alembic(action: str, revision: str) -> None:
    from alembic import command
    from alembic.config import Config

    api_dir = _api_dir()
    config = Config(str(api_dir / "alembic.ini"))
    config.set_main_option("script_location", str(api_dir / "alembic"))
    if action == "upgrade":
        command.upgrade(config, revision)
    elif action == "downgrade":
        command.downgrade(config, revision)
    elif action == "current":
        command.current(config)
    elif action == "history":
        command.history(config)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="obs", description="OpenBookSearch 命令行工具")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="启动 API 服务（uvicorn）")
    serve.add_argument("--host", default="0.0.0.0")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--reload", action="store_true")

    db = sub.add_parser("db", help="数据库迁移（Alembic）")
    db.add_argument("action", choices=["upgrade", "downgrade", "current", "history"])
    db.add_argument("revision", nargs="?", default="head")

    sync = sub.add_parser("sync", help="同步批量数据源元数据")
    sync.add_argument("--source", default=None, help="只同步指定数据源")
    sync.add_argument("--max-batches", type=int, default=5)

    probe = sub.add_parser("probe", help="探测获取入口可用性")
    probe.add_argument("--limit", type=int, default=200)
    probe.add_argument("--source", default=None)

    index = sub.add_parser("index", help="索引维护")
    index.add_argument("action", choices=["rebuild", "stats"])

    sources = sub.add_parser("sources", help="数据源信息")
    sources.add_argument("action", choices=["list", "state"])

    works = sub.add_parser("works", help="著作维护")
    works.add_argument("action", choices=["dedupe"], help="dedupe: 合并重复的同一著作")
    works.add_argument("--dry-run", action="store_true", help="只输出将要合并的分组，不修改数据")

    connector = sub.add_parser("connector", help="连接器开发工具（Connector SDK）")
    connector.add_argument("action", choices=["new", "lint", "test"])
    connector.add_argument("target", help="new: 连接器 id（如 my_source）；lint/test: 连接器目录或模块文件")
    connector.add_argument("--dir", default="connectors", help="new: 输出目录（默认 ./connectors）")
    connector.add_argument("--name", default=None, help="new: 数据源显示名称")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.command == "serve":
        import uvicorn

        uvicorn.run(
            "obs_api.main:app",
            host=args.host,
            port=args.port,
            reload=args.reload,
            log_level=Settings().log_level.lower(),
        )
        return 0

    if args.command == "db":
        _run_alembic(args.action, args.revision)
        return 0

    if args.command == "sync":
        async def run(container: Container) -> Any:
            assert container.sync_service is not None
            if args.source:
                return await container.sync_service.sync_source(
                    args.source, max_batches=args.max_batches
                )
            return await container.sync_service.sync_all(max_batches=args.max_batches)

        _print(asyncio.run(_with_container(run)))
        return 0

    if args.command == "probe":
        async def run(container: Container) -> Any:
            assert container.availability is not None
            return await container.availability.probe_due(limit=args.limit, source_id=args.source)

        _print(asyncio.run(_with_container(run)))
        return 0

    if args.command == "index":
        async def run(container: Container) -> Any:
            if args.action == "rebuild":
                return await container.rebuild_index()
            assert container.index is not None
            return {"indexed_works": await container.index.count()}

        _print(asyncio.run(_with_container(run)))
        return 0

    if args.command == "connector":
        from obs_sdk import create_connector, load_adapter_module, validate_adapter
        from obs_sdk.scaffold import _find_adapter_file

        if args.action == "new":
            try:
                created = create_connector(args.dir, args.target, args.name)
            except (ValueError, FileExistsError) as exc:
                print(f"错误：{exc}", file=sys.stderr)
                return 1
            target_dir = created[0].parent
            _print(
                {
                    "created": [str(path) for path in created],
                    "next_steps": [
                        f"编辑 {target_dir}/{args.target}_adapter.py 与 docs_sources.md（核查记录）",
                        f"运行：uv run obs connector lint {target_dir}",
                        f"运行：uv run obs connector test {target_dir}",
                        "把 config.sources.yaml.example 合入 config/sources.yaml 后启用",
                    ],
                }
            )
            return 0

        if args.action == "lint":
            from obs_adapters.config import SourceConfig

            try:
                module = load_adapter_module(args.target)
            except (FileNotFoundError, ImportError) as exc:
                print(f"错误：{exc}", file=sys.stderr)
                return 1
            adapter_cls = getattr(module, "ADAPTER", None)
            if adapter_cls is None:
                print("错误：连接器模块必须导出 ADAPTER 类", file=sys.stderr)
                return 1
            adapter = adapter_cls(SourceConfig(source_id=adapter_cls.manifest.id))
            result = validate_adapter(adapter)
            _print({"ok": result["ok"], "id": result["id"], "issues": result["issues"]})
            return 0 if result["ok"] else 1

        if args.action == "test":
            import subprocess

            from obs_adapters.config import SourceConfig

            module = load_adapter_module(args.target)
            adapter_cls = module.ADAPTER
            adapter = adapter_cls(SourceConfig(source_id=adapter_cls.manifest.id))
            lint_result = validate_adapter(adapter)
            if not lint_result["ok"]:
                _print({"ok": False, "id": lint_result["id"], "issues": lint_result["issues"]})
                return 1
            try:
                tests_dir = _find_adapter_file(Path(args.target)).parent / "tests"
            except FileNotFoundError:
                tests_dir = Path(args.target) / "tests"
            if not tests_dir.exists():
                print("提示：未找到 tests/ 目录，仅完成 lint 校验", file=sys.stderr)
                _print({"ok": True, "id": lint_result["id"], "issues": []})
                return 0
            completed = subprocess.run(
                [sys.executable, "-m", "pytest", str(tests_dir), "-q"], check=False
            )
            return completed.returncode

    if args.command == "works" and args.action == "dedupe":
        from obs_api.dedupe import merge_duplicate_works

        async def run(container: Container) -> Any:
            return await merge_duplicate_works(
                container.session_factory,
                container.index,
                dry_run=args.dry_run,
                alias_table=container.alias_table,
            )

        _print(asyncio.run(_with_container(run)))
        return 0

    if args.command == "sources":
        async def run(container: Container) -> Any:
            assert container.source_service is not None
            assert container.sync_service is not None
            if args.action == "list":
                return await container.source_service.list_sources()
            return await container.sync_service.states()

        _print(asyncio.run(_with_container(run)))
        return 0

    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
