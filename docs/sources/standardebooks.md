# 数据源核查记录：Standard Ebooks

| 项 | 内容 |
| --- | --- |
| 连接器 ID | `standardebooks` |
| 类型 | 公共版权书库（`public_domain`） |
| 接入方式 | OPDS Atom 目录：`https://standardebooks.org/feeds/opds/all`（批量同步）；**当前需要访问凭据（未认证返回 HTTP 401）** |
| 主页 | https://standardebooks.org |
| 元数据许可 | 公共领域；电子书由 Standard Ebooks 精校并释放至公共领域 |
| 访问条款 | 目录 feed 需要 Basic Auth（OPDS 访问凭据）；本连接器支持通过 `OBS_STANDARDEBOOKS_USER` / `OBS_STANDARDEBOOKS_PASS` 注入，未配置时同步会得到 `401` 并标记数据源健康状态为 `needs_auth` |
| 限流（自设） | 30 次/分钟，burst 2；单请求超时 15s（feed 较大） |
| 能力 | 批量同步：Atom 分页（游标 = 下一页 feed URL）；实时搜索：否（`supports_live_search=false`） |
| 支持语言 | en |
| 提供访问类型 | `free_download`（EPUB / KEPUB / AZW3 等 acquisition link，全部由 feed 显式给出） |

## 字段映射

| Atom 字段 | OBS 字段 |
| --- | --- |
| `<atom:id>` 中的 `/ebooks/` 之后部分 | `source_record_id`（如 `jane-austen/pride-and-prejudice`） |
| `<atom:title>` | `title` |
| `<atom:author><atom:name>` | `authors` |
| `<atom:summary>` | `description`（去 HTML） |
| `<dc:language>` | `language`（`en-GB` → `en`） |
| `<dc:subject>` | `subjects` |
| `<dc:issued>` / `<atom:updated>` | `published_year` |
| `<atom:link rel="http://opds-spec.org/acquisition" type="...">` | `access_points[]`（`free_download`，format 由 MIME / 扩展名推断） |
| `<atom:link rel="http://opds-spec.org/image">` | `cover_url` |
| `<atom:link rel="next">` | `SyncBatch.next_cursor` |

## 已知限制

- 无实时搜索能力：仅通过本地索引检索（符合产品规划"不允许实时查询的数据源通过批量同步"）。
- Feed 需要凭据，未配置时不影响其他数据源与已索引内容。
- 目录中不含 ISBN/DOI、出版年份字段（`dc:issued` 为电子书发行年，不等同于原著首版年）。

## 核查结论

目录许可与获取方式明确，但需要 OPDS 访问凭据；已实现为"需要认证的批量同步数据源"，并在健康检查中显式暴露状态（M2 优先级 3）。
