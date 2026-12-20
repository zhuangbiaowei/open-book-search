# 数据源核查记录：Internet Archive

| 项 | 内容 |
| --- | --- |
| 连接器 ID | `internetarchive` |
| 类型 | 数字图书馆（`digital_library`） |
| 接入方式 | `https://archive.org/advancedsearch.php`（只读检索 JSON）、`https://archive.org/metadata/{id}` |
| 主页 | https://archive.org |
| 元数据许可 | 各条目许可不同（`licenseurl` / collection 决定）；OBS 中标记为 `cc0_or_item_license`，页面展示来源 |
| 访问条款 | 公开只读 API，无需认证；遵守官方限流建议 |
| 限流（自设） | 30 次/分钟，burst 3；单请求超时 5s |
| 能力 | 实时搜索：`keyword` `title` `author` `isbn` `year`；批量同步：否（OAI-PMH 可作为后续扩展） |
| 支持语言 | 多语言 |
| 提供访问类型 | `free_download` / `library_borrow` / `unknown_entitlement`——依据 item 的 `collection` 显式派生，不推断 |

## 访问类型映射（关键规则）

| `collection` 包含 | OBS `access_type` | 说明 |
| --- | --- | --- |
| `inlibrary` / `printdisabled` / `lending` | `library_borrow`（`requires_auth=true`） | 受控数字借阅馆藏 |
| `opensource` | `free_download` | 开放下载条目；格式来自 `format` 字段 |
| 其他 | `unknown_entitlement` | 不能确认免费，明确标记为权利状态尚未确认 |

## 字段映射

| 源字段 | OBS 字段 |
| --- | --- |
| `identifier` | `source_record_id`、`source_url = https://archive.org/details/{id}` |
| `title` | `title` |
| `creator` | `authors` |
| `year` / `date` | `published_year` |
| `language` | `language`（如 `eng` → `en`） |
| `publisher` | `publisher` |
| `isbn` | 校验后写入 `isbn13` / `isbn10` |
| `subject` | `subjects`（前 10 条） |
| `description` | `description`（去 HTML） |
| `collection` | `extra.collections`，并决定 `access_type` |
| `format` | `formats`（PDF / EPUB / DjVu → 忽略 DjVu） |

## 已知限制

- `advancedsearch.php` 的 Lucene 查询语法按 `title:` / `creator:` / `publisher:` / `isbn:` 字段构造，输入做去引号转义，避免查询注入。
- 借阅馆藏的 `format` 仅用于展示；实际借阅需到 archive.org 页面操作。
- 部分馆藏存在无 ISBN 或多 ISBN；取第一个校验通过的 ISBN-13/10。

## 核查结论

接口文档化、访问类型可由 collection 稳定判定，是本项目"借阅型入口"和馆藏覆盖的关键来源（M2 优先级 4）。
