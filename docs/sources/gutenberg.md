# 数据源核查记录：Project Gutenberg（via Gutendex）

| 项 | 内容 |
| --- | --- |
| 连接器 ID | `gutenberg` |
| 类型 | 公共版权书库（`public_domain`） |
| 接入方式 | Gutendex JSON API：`https://gutendex.com/books/`（Project Gutenberg 官方目录的只读镜像 API） |
| 主页 | https://www.gutenberg.org |
| 元数据许可 | 书目元数据为公共领域（Project Gutenberg 电子书使用 PG License，本项目不下载/不托管电子书文件） |
| 访问条款 | Gutendex 为公开只读 API，无认证；官方 Gutenberg 站点禁止抓取 HTML 页面，本项目仅调用文档化 JSON 接口 |
| 限流（自设） | 60 次/分钟，burst 5；单请求超时 3s |
| 能力 | 实时搜索：`keyword` `title` `author`；批量同步：`/books/?page=N`（每页 32 条，游标=页码） |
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

## 已知限制

- Gutendex 不提供 ISBN/DOI 检索；`isbn`/`doi` 查询由 QueryPlanner 排除该源（manifest `search_fields` 不含 `isbn`）。
- `application/octet-stream`（`pg1342-h.zip`）不是阅读格式，映射阶段丢弃。
- 若 Gutendex 不可用，搜索降级为 `partial=true` 并记录 `failed_sources`，不影响其他源。

## 核查结论

接入方式为公开、无认证、文档化 JSON API，许可清晰，可作为 MVP 首个数据源（开发计划 M1 优先级 1）。
