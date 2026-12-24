# 数据源核查记录：Sybil Library（`sybil_library`）

| 项 | 内容 |
| --- | --- |
| 连接器 ID | `sybil_library` |
| 类型 | 公共版权阅读器书库（`public_domain`） |
| 数据来源 | [Sybil Library](https://library.sybilsolutions.ai) / [library-registry](https://github.com/sybil-solutions/library-registry)（0xSero / Sybil Solutions 维护） |
| 接入方式 | 批量同步：站点静态发布文件 `GET https://library.sybilsolutions.ai/data/library.json`（随 `registry-vN` 发布每小时更新一次，约 860 KB） |
| 主页 | https://library.sybilsolutions.ai |
| 元数据许可 | `public_domain`（书库只收录公共版权英文版/译本；每条 `license` 记录在 `extra.license`） |
| 访问条款 | 静态公开 JSON，无认证；只同步书目元数据，**不下载** `library-content.tar.gz` 等正文内容归档 |
| 限流（自设） | 30 次/分钟，burst 3；单请求超时 15s |
| 能力 | 批量同步（游标 `offset:<n>`，按 `batch_size` 分页，默认 200，当前约 164 条一次完成）；不支持实时搜索 |
| 支持语言 | en |
| 提供访问类型 | `free_download`（仅当条目显式给出公共版权 `downloadUrl`，如 EPUB）与 `free_online_read`（指向条目 `sourceUrl` 来源阅读页） |

## 字段映射

| `library.json` 字段 | OBS 字段 | 说明 |
| --- | --- | --- |
| `id` / `book` | `source_record_id` | 注册表 edition-id，如 `pride-prejudice` |
| `title` | `title` | 书名 |
| `author` | `authors` | 过滤 `Multiple authors` / `Anonymous` 等占位作者，避免错误归并 |
| `translator` | `translators` | 译者（可空） |
| `written` | `published_year` | 只有公元纪年可解析（如 `1813`）；`c. 300–100 BC` 等记为 None |
| `description` | `description` | 简介 |
| `group` | `subjects` | 书架/主题分类 |
| `cover` | `cover_url` | 转为 `https://library.sybilsolutions.ai/assets/covers/<id>.jpg` |
| `sourceUrl` | `source_url` + `free_online_read` 入口 | 来源页（Gutenberg / Standard Ebooks / 其他公共版权来源） |
| `downloadUrl` | `free_download` 入口 | 仅显式给出时生成（当前为 Public Domain Library 的 EPUB） |
| `license` / `pages` / `parts` / `words` / `repoUrl` / `editionNote` | `extra` | 保留许可与版本溯源信息 |

## 同步策略

- Sybil Library 的 `library-registry` 通过 GitHub Release `registry-vN` **每小时发布一次**；站点 `data/library.json`
  是同一发布产物的静态文件。OBS 连接器直接读取该 JSON，不依赖 GitHub API（避免未认证 API 限流）。
- Worker 内置每小时第 5 分钟执行一次 `sync_sybil_library_task`（见 `apps/api/obs_api/worker.py`），
  每次拉取全量书目 JSON（约 164 条、860 KB）做幂等 upsert；也可以手动执行 `uv run obs sync --source sybil_library`。
- 书库条目与 `gutenberg` / `standardebooks` 里同书会有重叠：OBS 归并器按标题/作者/译者合并为同一 Work，
  保留各来源资源与入口。

## 已知限制

- 当前书库仅 164 条英文公共版权作品，体量小、更新频率高（每小时）。
- 书库没有 ISBN / DOI / 出版社字段，检索依赖标题与作者匹配。
- 元数据中的 `written` 是著作年代（可能为公元前或世纪范围），不是出版年份；仅解析明确的公元年份。
- 不下载 `library-content.tar.gz` 全量正文归档（约 136 MB），符合 OBS "不存储、不分发电子书文件"原则。

## 核查结论

公共版权精读书库，元数据由上游每小时发布，许可清晰（公共版权 + CC0 编辑贡献），适合作为书目补充来源；
连接器只同步元数据与显式给出的公共版权入口。
