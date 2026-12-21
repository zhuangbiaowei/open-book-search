from __future__ import annotations

from pathlib import Path

import pytest
from obs_adapters.registry import load_builtin_adapters
from obs_core.models import (
    AccessType,
    AdapterAccessPoint,
    AdapterManifest,
    AdapterRecord,
    Format,
    RateLimit,
    SourceKind,
)
from obs_sdk import (
    create_connector,
    load_adapter_module,
    manifest_issues,
    record_contract_issues,
    validate_adapter,
)


def _manifest(**overrides) -> AdapterManifest:
    data = {
        "id": "demo_source",
        "name": "Demo",
        "kind": SourceKind.PUBLIC_DOMAIN,
        "description": "demo",
        "homepage": "https://example.org",
        "languages": ("en",),
        "book_types": ("ebook",),
        "search_fields": ("keyword", "title"),
        "supports_bulk_sync": False,
        "supports_live_search": True,
        "requires_auth": False,
        "rate_limit": RateLimit(requests_per_minute=30, burst=3),
        "metadata_license": "cc0",
        "access_types": (AccessType.FREE_DOWNLOAD,),
        "domains": ("example.org",),
    }
    data.update(overrides)
    return AdapterManifest(**data)  # type: ignore[arg-type]


def test_all_builtin_adapters_pass_contract_validation() -> None:
    registry = load_builtin_adapters({})
    for adapter in registry.all():
        result = validate_adapter(adapter)
        assert result["ok"] is True, f"{result['id']}: {result['issues']}"


def test_manifest_issues_detect_problems() -> None:
    issues = manifest_issues(
        _manifest(
            id="Bad-Id",
            domains=("https://example.org/api", "*"),
            search_fields=("keyword", "unknown_field"),
            rate_limit=RateLimit(requests_per_minute=0),
            metadata_license="",
            access_types=(),
        )
    )
    joined = "\n".join(issues)
    assert "manifest.id" in joined
    assert "domains" in joined
    assert "unknown_field" in joined
    assert "requests_per_minute" in joined
    assert "metadata_license" in joined


def test_manifest_live_search_requires_search_fields() -> None:
    issues = manifest_issues(_manifest(supports_live_search=True, search_fields=()))
    assert any("search_fields" in issue for issue in issues)


def test_manifest_must_support_live_or_bulk() -> None:
    issues = manifest_issues(_manifest(supports_live_search=False, supports_bulk_sync=False))
    assert any("至少需要支持" in issue for issue in issues)


def test_record_contract_detects_undeclared_access_type_and_bad_isbn() -> None:
    manifest = _manifest()
    record = AdapterRecord(
        source_id="demo_source",
        source_record_id="1",
        title="Demo Book",
        access_points=[
            AdapterAccessPoint(
                access_type=AccessType.LIBRARY_BORROW,
                url="ftp://example.org/x",
            )
        ],
        isbn13="9780141439519",  # 校验位错误
        metadata_license="",
    )
    issues = "\n".join(record_contract_issues(record, manifest))
    assert "未在 manifest.access_types 中声明" in issues
    assert "http(s) URL" in issues
    assert "isbn13" in issues
    assert "metadata_license" in issues


def test_record_contract_accepts_valid_record() -> None:
    manifest = _manifest()
    record = AdapterRecord(
        source_id="demo_source",
        source_record_id="1",
        title="Demo Book",
        language="en",
        isbn13="9780141439518",
        formats=[Format.EPUB],
        access_points=[
            AdapterAccessPoint(
                access_type=AccessType.FREE_DOWNLOAD,
                url="https://example.org/books/1.epub",
                format=Format.EPUB,
            )
        ],
        metadata_license="cc0",
        source_url="https://example.org/books/1",
    )
    assert record_contract_issues(record, manifest) == []


def test_scaffold_new_lint_and_template_test(tmp_path: Path) -> None:
    created = create_connector(tmp_path, "my_source", "My Source")
    assert (tmp_path / "my_source" / "my_source_adapter.py") in created
    assert (tmp_path / "my_source" / "tests" / "test_my_source.py").exists()
    assert (tmp_path / "my_source" / "tests" / "fixtures" / "my_source_search.json").exists()

    module = load_adapter_module(tmp_path / "my_source")
    adapter_cls = module.ADAPTER
    from obs_adapters.config import SourceConfig

    adapter = adapter_cls(SourceConfig(source_id="my_source"))
    result = validate_adapter(adapter)
    # 模板天生满足 manifest 校验（metadata_license 为 TODO 占位，但非空）
    assert result["ok"] is True, result["issues"]
    assert adapter_cls.manifest.id == "my_source"


def test_scaffold_rejects_bad_id_and_existing_dir(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        create_connector(tmp_path, "Bad-Id")
    create_connector(tmp_path, "good_source")
    with pytest.raises(FileExistsError):
        create_connector(tmp_path, "good_source")


def test_cli_connector_new_and_lint(tmp_path: Path, capsys) -> None:
    from obs_api.cli import main

    assert main(["connector", "new", "cli_source", "--dir", str(tmp_path), "--name", "CLI Source"]) == 0
    out = capsys.readouterr().out
    assert "cli_source_adapter.py" in out
    assert main(["connector", "lint", str(tmp_path / "cli_source")]) == 0
    lint_out = capsys.readouterr().out
    assert '"ok": true' in lint_out
