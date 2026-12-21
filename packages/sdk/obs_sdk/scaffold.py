"""连接器脚手架：`obs connector new` 生成独立连接器工程；`load_adapter_module` 加载连接器模块。"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from typing import Any

_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,48}$")

ADAPTER_TEMPLATE = '''"""{name} 连接器（由 `obs connector new` 生成）。

请同步完成 docs/sources/{id}.md 的数据源核查记录（许可、条款、限流、字段映射、访问类型依据）。
"""

from __future__ import annotations

from typing import Any

from obs_sdk import (
    AccessType,
    AdapterAccessPoint,
    AdapterManifest,
    AdapterQuery,
    AdapterRecord,
    AdapterSearchResult,
    BaseAdapter,
    Format,
    RateLimit,
    SourceKind,
)

API_BASE = "https://api.example.org"

MANIFEST = AdapterManifest(
    id="{id}",
    name="{name}",
    kind=SourceKind.PUBLIC_DOMAIN,
    description="TODO: 一句话描述该数据源",
    homepage="https://example.org",
    languages=("en",),
    book_types=("ebook",),
    search_fields=("keyword", "title", "author"),
    supports_bulk_sync=False,
    supports_live_search=True,
    requires_auth=False,
    rate_limit=RateLimit(requests_per_minute=30, burst=3),
    metadata_license="TODO: 元数据许可（必须真实，如 cc0 / public_domain / cc_by）",
    access_types=(AccessType.FREE_DOWNLOAD,),
    domains=("api.example.org", "example.org"),
)


class Adapter(BaseAdapter):
    manifest = MANIFEST

    async def search(self, query: AdapterQuery) -> AdapterSearchResult:
        if query.isbn13 or query.isbn10 or query.doi:
            return AdapterSearchResult(source_id=self.source_id, records=[])
        data = await self._get_json(
            f"{{API_BASE}}/search",
            params={{"q": query.keyword(), "page": query.page}},
        )
        records = [self._map(item) for item in data.get("items") or []]
        return AdapterSearchResult(
            source_id=self.source_id, records=records, total=data.get("total")
        )

    def _map(self, item: dict[str, Any]) -> AdapterRecord:
        return AdapterRecord(
            source_id=self.source_id,
            source_record_id=str(item.get("id", "")),
            title=str(item.get("title") or "").strip(),
            authors=list(item.get("authors") or []),
            language=item.get("language"),
            published_year=item.get("year"),
            isbn13=item.get("isbn13"),
            subjects=list(item.get("subjects") or []),
            access_points=[
                AdapterAccessPoint(
                    access_type=AccessType.FREE_DOWNLOAD,
                    url=str(item.get("url") or ""),
                    format=Format.EPUB,
                    drm_free=True,
                )
            ],
            metadata_license="TODO",
            source_url=item.get("source_url"),
        )


ADAPTER = Adapter
'''

PYPROJECT_TEMPLATE = '''[project]
name = "{id}-connector"
version = "0.1.0"
description = "{name} connector for OpenBookSearch"
requires-python = ">=3.12"
license = {{ text = "Apache-2.0" }}
dependencies = ["obs-sdk>=0.1"]

[project.entry-points."obs.adapters"]
# 安装后（pip install -e .）OBS 会自动发现该连接器
{id} = "{id}_adapter:ADAPTER"

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
only-include = ["{id}_adapter.py"]
'''

TEST_TEMPLATE = '''from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import httpx
import pytest
import respx

from obs_sdk import AdapterQuery, SourceConfig, record_contract_issues

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = Path(__file__).parent / "fixtures" / "{id}_search.json"


def _load_adapter_class():
    spec = importlib.util.spec_from_file_location("{id}_adapter", ROOT / "{id}_adapter.py")
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module.ADAPTER


@pytest.mark.asyncio
async def test_search_returns_contract_compliant_records():
    adapter_cls = _load_adapter_class()
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://api.example.org/search").mock(
            return_value=httpx.Response(200, json=payload)
        )
        adapter = adapter_cls(SourceConfig(source_id=adapter_cls.manifest.id))
        try:
            result = await adapter.search(AdapterQuery(text="demo"))
        finally:
            await adapter.aclose()

    assert result.records, "示例响应应至少映射出一条记录"
    for record in result.records:
        assert record_contract_issues(record, adapter_cls.manifest) == []
'''

FIXTURE_TEMPLATE = '''{
  "total": 1,
  "items": [
    {
      "id": "demo-1",
      "title": "A Demo Book",
      "authors": ["Doe, Jane"],
      "language": "en",
      "year": 2020,
      "subjects": ["Demo"],
      "url": "https://example.org/books/demo-1.epub",
      "source_url": "https://example.org/books/demo-1"
    }
  ]
}
'''

SOURCES_YAML_TEMPLATE = '''# 把以下配置加入 OBS 的 config/sources.yaml
sources:
  {id}:
    enabled: true
    timeout_ms: 3000
    rate_limit_rpm: 30
    # 需要凭据时用环境变量：
    # api_key_env: {upper_id}_API_KEY
'''

DOCS_TEMPLATE = '''# 数据源核查记录：{name}

| 项 | 内容 |
| --- | --- |
| 连接器 ID | `{id}` |
| 类型 | TODO（SourceKind） |
| 接入方式 | TODO（端点 / 协议 / 认证方式） |
| 主页 | TODO |
| 元数据许可 | TODO（必须真实；保留到 record.metadata_license） |
| 访问条款 | TODO（限流要求、是否允许缓存元数据） |
| 限流（自设） | TODO 次/分钟，burst N；单请求超时 N ms |
| 能力 | 实时搜索字段 / 批量同步协议（游标） |
| 支持语言 | TODO |
| 提供访问类型 | TODO（依据源字段显式映射，禁止推断） |

## 字段映射

| 源字段 | OBS 字段 | 说明 |
| --- | --- | --- |
| TODO | TODO | TODO |

## 已知限制

- TODO

## 核查结论

TODO
'''


def normalize_connector_id(connector_id: str) -> str:
    if not _ID_RE.match(connector_id):
        raise ValueError(
            "connector id 必须为小写字母/数字/下划线（2-49 位，字母开头），例如 my_source"
        )
    return connector_id


def connector_files(connector_id: str, name: str) -> dict[str, str]:
    connector_id = normalize_connector_id(connector_id)
    return {
        f"{connector_id}_adapter.py": ADAPTER_TEMPLATE.format(id=connector_id, name=name),
        "pyproject.toml": PYPROJECT_TEMPLATE.format(id=connector_id, name=name),
        f"tests/test_{connector_id}.py": TEST_TEMPLATE.format(id=connector_id),
        f"tests/fixtures/{connector_id}_search.json": FIXTURE_TEMPLATE,
        "config.sources.yaml.example": SOURCES_YAML_TEMPLATE.format(
            id=connector_id, upper_id=connector_id.upper()
        ),
        "docs_sources.md": DOCS_TEMPLATE.format(id=connector_id, name=name),
    }


def create_connector(directory: str | Path, connector_id: str, name: str | None = None) -> list[Path]:
    """在 directory/<connector_id>/ 下生成连接器工程，返回创建的文件路径列表。"""
    connector_id = normalize_connector_id(connector_id)
    target = Path(directory) / connector_id
    if target.exists() and any(target.iterdir()):
        raise FileExistsError(f"目录已存在且非空：{target}")
    display_name = name or connector_id.replace("_", " ").title()
    created: list[Path] = []
    for relative, content in connector_files(connector_id, display_name).items():
        path = target / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        created.append(path)
    return created


def _find_adapter_file(path: Path) -> Path:
    if path.is_file():
        return path
    for pattern in ("*_adapter.py", "adapter.py"):
        matches = sorted(path.glob(pattern))
        if matches:
            return matches[0]
    raise FileNotFoundError(f"未找到连接器模块（*_adapter.py / adapter.py）：{path}")


def load_adapter_module(path: str | Path) -> Any:
    """从文件或目录加载连接器模块（不安装包，仅用于 lint/test）。"""
    adapter_file = _find_adapter_file(Path(path))
    module_name = adapter_file.stem
    spec = importlib.util.spec_from_file_location(module_name, adapter_file)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载模块：{adapter_file}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
