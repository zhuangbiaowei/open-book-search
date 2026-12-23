# 数据源核查记录：Project Gutenberg（via Gutendex）

| 项 | 内容 |
| --- | --- |
| 连接器 ID | `gutenberg` |
| 类型 | 公共版权书库（`public_domain`） |
| 接入方式 | 实时搜索：Gutendex JSON API `https://gutendex.com/books/`（第三方只读镜像）；**批量同步：Project Gutenberg 官方目录 CSV `https://www.gutenberg.org/cache/epub/feeds/pg_catalog.csv`**（默认，直连 gutenberg.org） |
| 主页 | https://www.gutenberg.org |
| 元数据许可 | 书目元数据为公共领域（Project Gutenberg 电子书使用 PG License，本项目不下载/不托管电子书文件） |
| 访问条款 | Gutendex 为公开只读 API，无认证；官方 Gutenberg 站点禁止抓取 HTML 页面，本项目仅调用文档化 JSON 接口 |
| 限流（自设） | 60 次/分钟，burst 5；单请求超时 3s |
| 能力 | 实时搜索：`keyword` `title` `author`（经 Gutendex）；批量同步：官方目录 CSV（约 21MB，本地缓存 24h，按行偏移分页，游标 `csv:<offset>`）；`sync_backend=gutendex` 可切回 Gutendex 分页 |
| 支持语言 | en, fr, de, es, it, pt, nl, fi, zh（由 Gutendex `languages` 字段声明） |
| 提供访问类型 | `free_download`（EPUB / HTML / MOBI / TXT，全部为公共版权电子书，显式由 `formats` 字段给出） |
| 不提供的访问类型 | 不存在借阅/购买/仅书目信息 |

## 字段映射

| 源字段 | OBS 字段 | 说明 |
| --- | --- | --- |
| `id` | `source_record_id` | 纯数字 Gutenberg 图书号 |
| `title` | `title` | 原文书名 |
| `authors[].name` | `authors` | 形如 `Austen, Jane`，由 Normalizer 归一为 `jane austen` |
| `translators[].name` | `translators` | 若为空则为空数组 |
| `languages[0]` | `language` | 由 Normalizer 映射为 ISO 639-1 |
| `subjects` | `subjects` | 直接映射（截断至 10 条用于索引） |
| `formats` | `access_points[]` + `formats` | 每个可读格式生成一个 `free_download` 入口；`image/jpeg` 仅用于 `cover_url`，不生成入口 |
| `formats[image/jpeg]` | `cover_url` | 封面图 URL |
| `download_count` | `popularity` | 仅用于调试展示，不参与排序权重 |
| `copyright` | `extra` | 保留原始标记 |

## 批量同步：官方目录 CSV（默认，`sync_backend=catalog_csv`）

Project Gutenberg 官方提供全量目录 CSV（`pg_catalog.csv`，约 21MB、7 万+ 行），**不依赖 Gutendex**：

- 下载与缓存：`GET https://www.gutenberg.org/cache/epub/feeds/pg_catalog.csv`（超时 120s，流式写入临时文件后原子替换）；
  默认缓存到 `/tmp/obs_gutenberg_pg_catalog.csv`（可用 `options.catalog_cache_path` 修改），TTL 24 小时
  （`options.catalog_cache_ttl_hours`）；缓存有效期内多个批次复用同一文件，不重复下载。
- 分页：按 CSV 数据行偏移分页（`options.catalog_batch_size`，默认 200），游标格式 `csv:<offset>`；
  旧版 Gutendex 的数字页码游标会被忽略并从 CSV 头开始（幂等 upsert，不会重复建资源）。
- 过滤：仅保留 `Type` 含 `Text` 的文本类电子书；跳过空书名行。
- 配置（`config/sources.yaml`）：

```yaml
sources:
  gutenberg:
    enabled: true
    timeout_ms: 8000
    rate_limit_rpm: 60
    options:
      sync_backend: catalog_csv
      catalog_csv_url: https://www.gutenberg.org/cache/epub/feeds/pg_catalog.csv
      catalog_batch_size: 200
      catalog_cache_ttl_hours: 24
```

### CSV 列 → OBS 字段映射

| CSV 列 | OBS 字段 | 说明 |
| --- | --- | --- |
| `Text#` | `source_record_id` | Gutenberg 图书号（与 Gutendex `id` 一致，同一资源跨路径幂等） |
| `Title` | `title` | 保留多行标题原文 |
| `Authors` | `authors` | 按 `;` 拆分（如 `Austen, Jane, 1775-1817`，由归一化去掉生卒年） |
| `Language` | `language` | 按 `;` 拆分取第一个，忽略 `unknown`；由归一化映射为 ISO 639-1 |
| `Subjects` | `subjects` | 按 `;` 拆分，过滤 `Unknown`，最多 10 条 |
| `Issued` | `extra.issued` | 电子书发布日；**不作为 `published_year`**（避免与原著首版年混淆） |
| `LoCC` / `Bookshelves` / `Type` | `extra` | 保留原始分类便于排查 |
| （由 `Text#` 生成） | `access_points[]` | 4 个 `free_download` 入口：`<id>.epub3.images`(EPUB)、`<id>.html.images`(HTML)、`<id>.kf8.images`(MOBI)、`<id>.txt.utf-8`(TXT) |
| （由 `Text#` 生成） | `source_url` | `https://www.gutenberg.org/ebooks/<id>` |
| （由 `Text#` 生成） | `cover_url` | `https://www.gutenberg.org/cache/epub/<id>/pg<id>.cover.medium.jpg` |

实测（本机，2026-12）：从 gutenberg.org 下载 CSV 约 21MB；`obs sync --source gutenberg --max-batches 3`
共 3 批 600 条（游标 `csv:615`，其中 15 行为音频/空书名被过滤），创建 534 个新 Work，其余与已有记录幂等合并。

## 实时搜索兜底：本地官方目录 CSV 缓存

`search()` 优先调用 Gutendex（短超时 `options.live_timeout_ms`，默认 800ms）；超时或失败时**回退到本地官方目录 CSV 缓存**
（`obs sync --source gutenberg` 首次同步后即存在；按标题/作者匹配，支持简繁与多语言变体，仅保留文本类电子书）。
仅当缓存不存在时才把错误抛给网关。这样 Gutendex 挂起不会导致 `gutenberg` 出现在 `failed_sources` 中，
本地已同步的目录也让“实时”检索保持可用。

## 已知限制

- **实时搜索优先 Gutendex**（第三方服务，网络受限时可能超时）：会自动回退到本地官方目录 CSV 缓存检索；无缓存且 Gutendex 失败时搜索返回 `partial=true` 且数据源健康显示 `timeout`；
  但**批量同步与本地检索不依赖 Gutendex**——已同步的 Gutenberg 目录（官方 CSV 路径）仍在本地索引中可被检索，入口链接直连 gutenberg.org。
- Gutendex 不提供 ISBN/DOI 检索；`isbn`/`doi` 查询由 QueryPlanner 排除该源（manifest `search_fields` 不含 `isbn`）。
- `application/octet-stream`（`pg1342-h.zip`）不是阅读格式，映射阶段丢弃。
- 若 Gutendex 不可用，搜索降级为 `partial=true` 并记录 `failed_sources`，不影响其他源。

## 核查结论

接入方式为公开、无认证、文档化 JSON API，许可清晰，可作为 MVP 首个数据源（开发计划 M1 优先级 1）。
