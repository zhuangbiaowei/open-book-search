# 连接器开发指南（Connector Guide）

> 对应产品规划第六章、系统架构 §八、开发计划 M2。目标：熟悉外部 API 后，**半天内**完成并提交一个新连接器。

## 1. 连接器是什么

连接器（Source Adapter）是一个独立的 Python 模块，负责把某个外部图书数据源的 API/协议映射为 OBS 的统一 DTO（`AdapterRecord`）。
连接器**不接触数据库、不做归并、不做排序、不下载电子书文件**，只做三件事：

1. 声明能力（`AdapterManifest`）；
2. 调用外部 API（通过基类提供的 HTTP 封装）；
3. 把源字段映射为 `AdapterRecord`。

## 0. 快速开始（Connector SDK 脚手架）

```bash
# 生成独立连接器工程（默认输出到 ./connectors/<id>/）
uv run obs connector new my_source --name "My Source"

# 校验 manifest / 能力声明一致性（不联网）
uv run obs connector lint connectors/my_source

# 契约校验 + 运行该连接器自带的 pytest 回放测试
uv run obs connector test connectors/my_source
```

安装与发现（第三方连接器）：

```bash
uv run obs connector install connectors/my_source   # 可编辑安装（uv pip install -e），通过 entry point 自动发现
uv run obs connector list                           # 查看内置 + 第三方连接器（origin: builtin / third_party）
uv run obs connector registry verify                # 校验 Registry 条目与已安装 manifest 一致
uv run obs connector uninstall my_source
```

安装/卸载后重启 API 或调用 `POST /api/v1/admin/reload` 使其生效；Registry 字段与审核清单见
`docs/connector-registry.md`，并在 `registry/index.json` 登记条目。

生成内容：

| 文件 | 说明 |
| --- | --- |
| `<id>_adapter.py` | manifest + Adapter 实现模板（已接入 `obs_sdk`） |
| `pyproject.toml` | 独立包定义，含 `[project.entry-points."obs.adapters"]`（安装后 OBS 自动发现） |
| `tests/test_<id>.py` + `tests/fixtures/<id>_search.json` | respx 离线回放契约测试模板 |
| `config.sources.yaml.example` | 可直接合入 `config/sources.yaml` 的配置片段 |
| `docs_sources.md` | 数据源核查记录模板（许可/条款/限流/访问类型映射） |

`obs_sdk` 也提供 `validate_adapter`、`record_contract_issues`、`manifest_issues` 供自定义测试使用；
内置 11 个连接器均通过同一套 `validate_adapter` 校验（见 `tests/unit/test_sdk.py`）。

## 2. 目录与骨架

在 `packages/adapters/obs_adapters/` 下新增 `<source_id>.py`：

```python
from obs_adapters.base import BaseAdapter
from obs_core.models import (
    AccessType, AdapterAccessPoint, AdapterManifest, AdapterQuery,
    AdapterRecord, AdapterSearchResult, Format, RateLimit, SourceKind,
)

MANIFEST = AdapterManifest(
    id="my_source",                       # 全局唯一
    name="My Source",
    kind=SourceKind.PUBLIC_DOMAIN,        # 数据源类型（枚举）
    description="一句话说明",
    homepage="https://example.org",
    languages=("en",),
    book_types=("ebook",),
    search_fields=("keyword", "title", "author"),   # 声明支持的查询字段
    supports_bulk_sync=False,
    supports_live_search=True,
    requires_auth=False,
    rate_limit=RateLimit(requests_per_minute=30, burst=3),
    metadata_license="cc0",               # 元数据许可，必须真实
    access_types=(AccessType.FREE_DOWNLOAD,),   # 声明会返回的访问类型
    domains=("example.org", "api.example.org"),  # 出站域名白名单（必须）
)


class MySourceAdapter(BaseAdapter):
    manifest = MANIFEST

    async def search(self, query: AdapterQuery) -> AdapterSearchResult:
        if query.isbn13 or query.isbn10 or query.doi:
            return AdapterSearchResult(source_id=self.source_id, records=[])
        data = await self._get_json(
            "https://api.example.org/search",
            params={"q": query.keyword(), "page": query.page},
        )
        records = [self._map(item) for item in data.get("items", [])]
        return AdapterSearchResult(source_id=self.source_id, records=records, total=data.get("total"))

    def _map(self, item: dict) -> AdapterRecord:
        return AdapterRecord(
            source_id=self.source_id,
            source_record_id=str(item["id"]),
            title=item["title"],
            authors=item.get("authors", []),
            language=item.get("language"),
            published_year=item.get("year"),
            isbn13=item.get("isbn13"),
            subjects=item.get("subjects", []),
            access_points=[
                AdapterAccessPoint(
                    access_type=AccessType.FREE_DOWNLOAD,
                    url=item["download_url"],
                    format=Format.EPUB,
                    drm_free=True,
                )
            ],
            metadata_license="cc0",
            source_url=item["html_url"],
        )


ADAPTER = MySourceAdapter
```

然后在 `packages/adapters/obs_adapters/registry.py` 的 `BUILTIN_MODULES` 中登记模块名（社区连接器可通过 entry point 组 `obs.adapters` 自动发现，不需要改这里）。

## 3. 必须遵守的规则

| 规则 | 说明 |
| --- | --- |
| 不推断访问类型 | `access_type` 必须由源字段显式决定；无法确认时用 `unknown_entitlement`（ADR-0006） |
| 不返回文件本体 | 连接器只返回元数据与入口 URL，不下载、不缓存电子书文件 |
| 不绕过限制 | 不得绕过认证、付费墙、DRM、限流；需要认证的源用 `username_env/password_env` 配置 |
| 只访问白名单域名 | 所有请求必须通过 `_get_json/_get_text/_request`，基类自动校验 `manifest.domains` |
| 不自行实现重试/超时 | 由 `BaseAdapter` 统一处理（超时、1 次幂等重试、限流、熔断、舱壁） |
| 能力声明与实现一致 | 声明 `supports_live_search=True` 必须声明非空 `search_fields`；不支持的方法保持继承的 `NotSupportedError` |
| 许可字段真实 | `metadata_license` 必须来自站点/API 的明确声明，来源记录在 `docs/sources/<id>.md` |

## 4. 可选的同步能力

只允许批量获取元数据的数据源，实现 `sync_metadata`（不使用实时搜索）：

```python
    async def sync_metadata(self, cursor: str | None = None) -> SyncBatch:
        page = int(cursor) if cursor else 1
        data = await self._get_json("https://api.example.org/books", params={"page": page})
        records = [self._map(item) for item in data.get("items", [])]
        has_next = bool(data.get("next"))
        return SyncBatch(
            records=records,
            next_cursor=str(page + 1) if has_next else None,
            done=not has_next,
        )
```

- `next_cursor` 会持久化到 `sync_state.cursor`，支持中断续跑（幂等，按 `(source_id, source_record_id)` upsert）。
- OAI-PMH 协议的数据源可直接继承 `obs_adapters.oai_common.OAIAdapter`，只写 manifest 与 `map_dc`（如需扩展）。

## 4.5 多语言/别名查询（可选能力）

`AdapterQuery.alternatives: tuple[str, ...]` 携带由 `config/aliases.yaml` 展开的别名/译名（如搜索 `Bible` 时包含
`聖經`、`聖書`、`Biblia` 等）。连接器能力允许时应把它们并入查询以提升跨语言召回：

- Open Library：`title:("Bible" OR "聖經" OR "Biblia" ...)` / 自由文本 `A OR B`；当变体含中日韩文字时并行追加标题限定补充查询；
- Internet Archive：把每个变体作为 `title:(...) OR creator:(...)` 选项组；
- 不支持多值查询的源（Gutendex、书格等）忽略 `alternatives` 即可（契约测试不要求使用该字段）。

## 5. 配置与凭据

`config/sources.yaml`：

```yaml
sources:
  my_source:
    enabled: true
    timeout_ms: 3000
    rate_limit_rpm: 30
    api_key_env: MY_SOURCE_API_KEY      # 环境变量名，禁止写入明文密钥
    options:
      any_option: value                 # 通过 self.config.option("any_option") 读取
```

`manifest` 与健康状态会通过 `GET /api/v1/sources` 对外暴露。

## 6. 可用性探测

基类默认实现已覆盖大多数场景：
- HEAD 优先；若返回 403/405/501 则回退为流式 GET（只读首块后关闭，不下载内容体）；
- 200–399 → `valid`；404/410 → `broken`；401/403 → `unverified`（不误判为坏链）；其他 → `unverified`；
- URL 不在 `manifest.domains` 内 → `unverified`（`detail=domain_not_allowed`）。

若数据源有专用可用性接口，可覆写 `check_availability(access_point) -> AvailabilityResult`。

## 7. 测试（契约测试）

每个连接器必须带离线回放测试：在 `tests/fixtures/` 放置源响应样本，在 `tests/adapters/` 用 `respx` 拦截请求并断言：

```python
@pytest.mark.asyncio
async def test_my_source_search_maps_fields():
    payload = fixture_json("my_source_search.json")
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://api.example.org/search").mock(return_value=httpx.Response(200, json=payload))
        adapter = MySourceAdapter(SourceConfig(source_id="my_source"))
        result = await adapter.search(AdapterQuery(text="pride and prejudice"))
        await adapter.aclose()
    assert result.records[0].access_points[0].access_type is AccessType.FREE_DOWNLOAD
```

断言清单：
- 字段类型与归一前取值正确；
- `access_type` 在 `manifest.access_types` 内，且与源字段的映射符合 `docs/sources/<id>.md`；
- `metadata_license` / `source_url` 齐全；
- 不支持的能力抛出 `NotSupportedError`；
- 401/429/5xx 时抛出带 `status_code` 的 `AdapterError`。

运行：

```bash
uv run pytest tests/adapters -q
```

## 8. 验收清单（提交前自查）

- [ ] 已新增 `docs/sources/<id>.md`：许可、条款、限流、字段覆盖、访问类型映射、已知限制
- [ ] `manifest` 字段齐全，`domains` 为最小必要集合
- [ ] 所有请求走 `BaseAdapter` 的 HTTP 方法
- [ ] 访问类型有源字段依据，无推断
- [ ] 有搜索能力时已处理 `isbn/doi` 查询（不支持则返回空）
- [ ] `tests/adapters/test_<id>.py` 通过（离线，不访问真实网络）
- [ ] `uv run ruff check .`、`uv run mypy packages apps/api` 通过
- [ ] 在 `config/sources.yaml` 中补充该源配置
