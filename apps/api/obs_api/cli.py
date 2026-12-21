"""`obs` 命令行工具：数据库迁移、同步、探测、索引重建、数据源列表。"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import importlib.metadata
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from obs_api.container import Container
from obs_api.settings import Settings


def _pip_command(arguments: list[str]) -> list[str]:
    """优先使用 uv pip 管理当前环境；没有 uv 时回退到 python -m pip。"""
    import shutil

    if shutil.which("uv"):
        return ["uv", "pip", *arguments, "--python", sys.executable]
    return [sys.executable, "-m", "pip", *arguments]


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

    sources = sub.add_parser("sources", help="数据源信息与管理")
    sources.add_argument("action", choices=["list", "state", "enable", "disable"])
    sources.add_argument("target", nargs="?", default=None, help="enable/disable: 数据源 id")

    review = sub.add_parser("review", help="复核队列（低置信归并候选）")
    review.add_argument("action", choices=["list", "approve", "reject"])
    review.add_argument("target", nargs="?", default=None, help="approve/reject: 复核条目 id")
    review.add_argument("--status", default="open", help="list: 过滤状态（open/approved/rejected/all）")
    review.add_argument("--limit", type=int, default=50)

    audit = sub.add_parser("audit", help="查询实体的编辑审计日志（edit_log）")
    audit.add_argument("entity_id", help="实体 ID（Work ID 等）")
    audit.add_argument("--limit", type=int, default=100)

    works = sub.add_parser("works", help="著作维护")
    works.add_argument("action", choices=["dedupe"], help="dedupe: 合并重复的同一著作")
    works.add_argument("--dry-run", action="store_true", help="只输出将要合并的分组，不修改数据")

    connector = sub.add_parser("connector", help="连接器开发工具（Connector SDK / Registry）")
    connector.add_argument(
        "action",
        choices=["new", "lint", "test", "list", "install", "uninstall", "registry"],
    )
    connector.add_argument(
        "target",
        nargs="?",
        default=None,
        help="new: 连接器 id；lint/test/install: 目录或模块；uninstall: 连接器 id；registry: verify|list",
    )
    connector.add_argument("--dir", default="connectors", help="new: 输出目录（默认 ./connectors）")
    connector.add_argument("--name", default=None, help="new: 数据源显示名称")
    connector.add_argument("--registry", default="registry/index.json", help="Registry 索引文件路径")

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

        if args.action == "list":
            from obs_adapters.config import load_source_configs
            from obs_adapters.registry import (
                ENTRY_POINT_GROUP,
                load_builtin_adapters,
                load_entry_point_adapters,
            )

            settings = Settings()
            configs = load_source_configs(settings.sources_config_path)
            registry = load_builtin_adapters({})
            builtin_ids = {adapter.source_id for adapter in registry.all()}
            load_entry_point_adapters(registry, {})
            entry_point_names = set()
            with contextlib.suppress(Exception):
                entry_point_names = {
                    ep.name for ep in importlib.metadata.entry_points(group=ENTRY_POINT_GROUP)
                }
            rows = []
            for adapter in registry.all():
                manifest = adapter.manifest
                config = configs.get(adapter.source_id)
                rows.append(
                    {
                        "id": manifest.id,
                        "name": manifest.name,
                        "version": manifest.version,
                        "kind": manifest.kind.value,
                        "origin": "builtin" if adapter.source_id in builtin_ids else "third_party",
                        "enabled": config.enabled if config else True,
                        "supports_live_search": manifest.supports_live_search,
                        "supports_bulk_sync": manifest.supports_bulk_sync,
                    }
                )
            _print(
                {
                    "count": len(rows),
                    "builtin": len(builtin_ids),
                    "third_party": len(rows) - len(builtin_ids),
                    "entry_points": sorted(entry_point_names),
                    "connectors": rows,
                }
            )
            return 0

        if args.action == "install":
            import subprocess

            from obs_adapters.config import SourceConfig

            if not args.target:
                print("用法：obs connector install <连接器目录>", file=sys.stderr)
                return 1
            path = Path(args.target).resolve()
            if not (path / "pyproject.toml").exists():
                print(f"错误：{path} 缺少 pyproject.toml（请先用 obs connector new 生成工程）", file=sys.stderr)
                return 1
            try:
                module = load_adapter_module(path)
            except Exception as exc:  # noqa: BLE001
                print(f"错误：无法加载连接器模块：{exc}", file=sys.stderr)
                return 1
            adapter_cls = getattr(module, "ADAPTER", None)
            if adapter_cls is None:
                print("错误：连接器模块必须导出 ADAPTER 类", file=sys.stderr)
                return 1
            lint_result = validate_adapter(adapter_cls(SourceConfig(source_id=adapter_cls.manifest.id)))
            if not lint_result["ok"]:
                _print({"ok": False, "id": lint_result["id"], "issues": lint_result["issues"]})
                return 1
            command = _pip_command(["install", "-e", str(path)])
            completed = subprocess.run(command, capture_output=True, text=True, check=False)
            if completed.returncode != 0:
                print(completed.stdout[-1500:], file=sys.stderr)
                print(completed.stderr[-1500:], file=sys.stderr)
                return 1
            probe_code = (
                "from obs_adapters.registry import AdapterRegistry, load_entry_point_adapters;"
                "registry = AdapterRegistry();load_entry_point_adapters(registry, {});"
                f"print('discovered' if registry.get({adapter_cls.manifest.id!r}) else 'missing')"
            )
            probe = subprocess.run(
                [sys.executable, "-c", probe_code], capture_output=True, text=True, check=False
            )
            _print(
                {
                    "installed": adapter_cls.manifest.id,
                    "name": adapter_cls.manifest.name,
                    "path": str(path),
                    "discovered": probe.stdout.strip() == "discovered",
                    "next_steps": [
                        "在 config/sources.yaml 中加入该数据源配置（参考 tests 或配置模板）",
                        "重启 API 或调用 POST /api/v1/admin/reload 使其可见",
                    ],
                }
            )
            return 0 if probe.stdout.strip() == "discovered" else 1

        if args.action == "uninstall":
            import importlib.metadata as importlib_metadata
            import subprocess

            from obs_adapters.registry import ENTRY_POINT_GROUP

            if not args.target:
                print("用法：obs connector uninstall <connector_id>", file=sys.stderr)
                return 1
            entry_points = importlib_metadata.entry_points(group=ENTRY_POINT_GROUP)
            matches = [ep for ep in entry_points if ep.name == args.target]
            if not matches:
                names = sorted(ep.name for ep in entry_points)
                print(
                    f"错误：未找到已安装的第三方连接器 {args.target}；已发现：{names}", file=sys.stderr
                )
                return 1
            entry_point = matches[0]
            dist_name = entry_point.dist.name if entry_point.dist else None
            if not dist_name:
                print("错误：无法确定连接器所属发行包", file=sys.stderr)
                return 1
            command = _pip_command(["uninstall", "-y", dist_name])
            completed = subprocess.run(command, capture_output=True, text=True, check=False)
            if completed.returncode != 0:
                print(completed.stdout[-1500:], file=sys.stderr)
                print(completed.stderr[-1500:], file=sys.stderr)
                return 1
            _print({"uninstalled": args.target, "package": dist_name})
            return 0

        if args.action == "registry":
            from obs_adapters.registry import load_builtin_adapters, load_entry_point_adapters
            from obs_sdk import RegistryError, load_registry, registry_entries, verify_registry

            try:
                registry_data = load_registry(args.registry)
            except RegistryError as exc:
                print(f"错误：{exc}", file=sys.stderr)
                return 1
            if args.target == "list":
                _print(
                    {
                        "entries": [
                            {
                                "id": entry.get("id"),
                                "name": entry.get("name"),
                                "version": entry.get("version"),
                                "kind": entry.get("kind"),
                                "origin": entry.get("origin"),
                                "review": (entry.get("review") or {}).get("status"),
                            }
                            for entry in registry_entries(registry_data)
                        ]
                    }
                )
                return 0
            installed = load_builtin_adapters({})
            load_entry_point_adapters(installed, {})
            result = verify_registry(registry_data, installed.manifest_map())
            _print(result)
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
            test_proc = subprocess.run(
                [sys.executable, "-m", "pytest", str(tests_dir), "-q"], check=False
            )
            return test_proc.returncode

    if args.command == "review":
        from obs_api import review as review_service

        if args.action == "list":
            status_filter = None if args.status == "all" else args.status

            async def run(container: Container) -> Any:
                return await review_service.list_reviews(
                    container.session_factory, status=status_filter, limit=args.limit
                )

            _print(asyncio.run(_with_container(run)))
            return 0

        if not args.target:
            print("用法：obs review approve|reject <review_id>", file=sys.stderr)
            return 1

        async def run_action(container: Container) -> Any:
            if args.action == "approve":
                assert container.ingest is not None
                return await review_service.approve_review(container.ingest, args.target)
            return await review_service.reject_review(container.session_factory, args.target)

        try:
            _print(asyncio.run(_with_container(run_action)))
            return 0
        except (KeyError, ValueError) as exc:
            print(f"错误：{exc}", file=sys.stderr)
            return 1

    if args.command == "audit":
        from obs_api.review import list_edits

        async def run(container: Container) -> Any:
            return await list_edits(container.session_factory, args.entity_id, limit=args.limit)

        _print(asyncio.run(_with_container(run)))
        return 0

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

    if args.command == "sources" and args.action in ("enable", "disable"):
        from obs_adapters.config import set_source_enabled
        from obs_adapters.registry import ENTRY_POINT_GROUP, load_builtin_adapters

        if not args.target:
            print("用法：obs sources enable|disable <source_id>", file=sys.stderr)
            return 1
        settings = Settings()
        known = {adapter.source_id for adapter in load_builtin_adapters({}).all()}
        with contextlib.suppress(Exception):
            known.update(ep.name for ep in importlib.metadata.entry_points(group=ENTRY_POINT_GROUP))
        if args.target not in known:
            print(f"错误：未知数据源 {args.target}；可用：{sorted(known)}", file=sys.stderr)
            return 1
        enabled = args.action == "enable"
        set_source_enabled(settings.sources_config_path, args.target, enabled)
        _print(
            {
                "source_id": args.target,
                "enabled": enabled,
                "config": str(settings.sources_config_path),
                "note": "运行中的 API 会在配置热加载后生效（文件监视或 POST /api/v1/admin/reload）",
            }
        )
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
