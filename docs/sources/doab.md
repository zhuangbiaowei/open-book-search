# 数据源核查记录：DOAB（Directory of Open Access Books）

| 项 | 内容 |
| --- | --- |
| 连接器 ID | `doab` |
| 类型 | 开放学术图书（`open_access`） |
| 接入方式 | OAI-PMH：`https://directory.doabooks.org/oai/request`（`verb=ListRecords&metadataPrefix=oai_dc`，游标为 `resumptionToken`） |
| 主页 | https://www.doabooks.org |
| 元数据许可 | 各书目 `dc:rights` 显式给出（多为 CC BY / CC BY-NC 等），保留到 `metadata_license`；源目录元数据声明为开放获取 |
| 访问条款 | OAI-PMH 为公开协议接口；注意：DOAB 的旧 REST API（`/rest/search`）对部分来源 IP 返回 `403 You address is not allowed to access this API`，因此本项目改用 OAI-PMH 批量同步，不做实时搜索 |
| 限流（自设） | 20 次/分钟，burst 2；单请求超时 15s（分页返回量大） |
| 能力 | 批量同步：是（OAI-PMH ListRecords + resumptionToken，游标持久化到 `sync_state`）；实时搜索：否 |
| 支持语言 | 多语言（en, de, fr, es, it, nl, pt, pl, zh, ja, ar, ru 等） |
| 提供访问类型 | `free_download`（DOAB 仅收录开放获取图书，入口为落地页 / 直接 PDF / EPUB URL，由 `dc:identifier` 显式给出） |

## 字段映射（oai_dc）

| DC 字段 | OBS 字段 |
| --- | --- |
| `oai:header/oai:identifier` | `source_record_id`（如 `oai:directory.doabooks.org:20.500.12854/...`） |
| `dc:title[0]` | `title` |
| `dc:creator[]` | `authors` |
| `dc:contributor[]` | `extra.contributors` |
| `dc:publisher[0]` | `publisher` |
| `dc:date[0]` | `published_year` |
| `dc:language[0]` | `language`（`eng` → `en`） |
| `dc:subject[]` | `subjects`（前 10 条） |
| `dc:description[0]` | `description`（去 HTML） |
| `dc:identifier`（含 `ISBN` 或纯数字） | 校验后写入 `isbn13` / `isbn10` |
| `dc:identifier`（含 `doi` / `doi.org`） | `doi` |
| `dc:identifier`（http 链接） | `access_points[]`（落地页 + 直接 PDF/EPUB）与 `source_url` |
| `dc:rights` | `metadata_license` |

删除记录（`header@status="deleted"`）跳过、不落库。

## 已知限制

- 全量目录较大（数万条），单次同步按 `max_batches` 限流（默认 5 批），通过 `sync_state.cursor` 断点续跑；`resumptionToken` 有有效期，过期后从头重跑（幂等）。
- OAI-DC 无出版商级版本区分，每条记录作为一个 Edition 挂在归并后的 Work 下。
- 无实时搜索能力，检索依赖本地索引（`obs index rebuild` 可随时重建）。

## 核查结论

OAI-PMH 公开可用、许可逐条可得，适合作为开放获取学术图书的批量索引来源（M2 优先级 5）。
