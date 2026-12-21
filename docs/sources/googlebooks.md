# 数据源核查记录：Google Books API

| 项 | 内容 |
| --- | --- |
| 连接器 ID | `googlebooks` |
| 类型 | 图书元数据（`metadata`） |
| 接入方式 | `https://www.googleapis.com/books/v1/volumes`（`q` / `maxResults` / `startIndex`，可选 `key`） |
| 主页 | https://books.google.com |
| 元数据许可 | Google Books API 服务条款；本项目只使用元数据与获取入口字段，不缓存全文、不下载内容 |
| 访问条款 | 公开 API（未配置 API Key 时免费配额较低）；可通过 `GOOGLE_BOOKS_API_KEY` 注入配额 Key |
| 限流（自设） | 60 次/分钟，burst 5；单请求超时 4s |
| 能力 | 实时搜索：`keyword` `title` `author` `isbn` `publisher`；批量同步：否 |
| 支持语言 | 多语言（en, zh, fr, de, es, it, pt, ru, ja, ko, ar, nl 等） |
| 提供访问类型 | `free_online_read` / `purchase` / `metadata_only`——依据 `accessInfo.viewability` 与 `saleInfo` 显式字段映射 |

## 访问类型映射

| 源字段 | OBS `access_type` | 说明 |
| --- | --- | --- |
| `accessInfo.viewability == "ALL_PAGES"` 且 `epub.isAvailable` 或 `pdf.isAvailable` | `free_online_read` | 仅标记为在线阅读，不标记为免费下载（不把 API 的下载链接当作文件分发） |
| `saleInfo.saleability == "FOR_SALE"` 且存在 `buyLink` | `purchase`（price/currency 来自 `listPrice`） | 商业购买入口 |
| 无全文阅读能力时 | `metadata_only`（书目页 URL） | 保留书目信息入口 |
| 其他（`PARTIAL_PAGES` / `NO_PAGES` 且无购买链接） | `metadata_only` | 不推断为免费 |

## 字段映射

| 源字段 | OBS 字段 |
| --- | --- |
| `id` | `source_record_id` |
| `volumeInfo.title` / `subtitle` | `title`（subtitle 保留在源数据中） |
| `volumeInfo.authors` | `authors` |
| `volumeInfo.publisher` / `publishedDate` | `publisher` / `published_year` |
| `industryIdentifiers` | `isbn13`（`ISBN_13`）、`isbn10`（`ISBN_10`） |
| `volumeInfo.language` | `language` |
| `volumeInfo.categories` | `subjects` |
| `volumeInfo.description` | `description` |
| `imageLinks.thumbnail` | `cover_url`（强制 https） |
| `canonicalVolumeLink` | `source_url` |

## 配额与健康状态（Sprint R / R5）

- 未配置 `GOOGLE_BOOKS_API_KEY` 时使用匿名配额（按出口 IP 计算），高并发或共享出口 IP 很容易返回
  `HTTP 429 Quota exceeded for quota metric 'Queries'`。
- 连接器把 429 归类为 `AdapterError(status_code=429, "rate limited ...")`：本次搜索结果标记 `partial=true`
  且 `failed_sources` 包含 `googlebooks`；同时实时联邦会将该数据源健康状态写为 `quota`（`/api/v1/sources` 可见，Web 数据源页显示“配额受限”），
  熔断器计入失败次数，避免持续放大请求。
- 配置 `GOOGLE_BOOKS_API_KEY`（在 Google Cloud Console 启用 Books API 后创建）可显著提高配额；
  环境变量已列入 `.env.example` 与 `deploy/docker-compose.yml`。
- 网络恢复且配额可用后，一次成功的搜索会把健康状态恢复为 `ok` 并清空 `last_error`。

## 已知限制

- Google Books 返回的 `publishedDate` 可能是具体日期，`parse_year` 只保留年份。
- Google Books API 的 `buyLink` 指向 Google Play，可能受区域限制；页面展示价格但不保证可购买。
- 需要网络可访问 `googleapis.com`；不可达时由网关标记 `partial`。

## 核查结论

作为元数据与 ISBN 覆盖来源，访问类型严格依据源字段映射，不做推断；仅使用 API 授权范围内的元数据与入口信息（M2 优先级 8）。
