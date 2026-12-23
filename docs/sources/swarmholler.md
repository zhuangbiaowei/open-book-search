# 数据源核查记录：Swarmholler 本地目录（`swarmholler`）

| 项 | 内容 |
| --- | --- |
| 连接器 ID | `swarmholler` |
| 类型 | 个人书库 / 本地目录（`personal_library`） |
| 数据来源 | [Swarmholler](https://github.com/emberian/swarmholler) 在本机目录构建的 SQLite 索引（**不是网络数据源**，不发起外部请求） |
| 目录配置 | `options.catalog_dir`（默认 `/home/zhuangbiaowei/Projects/swarmholler`）；可用 `options.catalog_dir_env` 指定的环境变量覆盖（默认 `OBS_SWARMHOLLER_DIR`） |
| 读取的索引文件 | `swarmholler.db`、`libgen.db`、`zlib3.db`、`arxiv.db`、`papers.db`、`native_aa.db` / `native_aa.db.*.db`（存在哪个读哪个；都不存在时返回空结果，不报错） |
| 接入方式 | 本地 SQLite 只读连接（`file:...?mode=ro`），FTS5 `MATCH` 查询，在线程池中执行（不阻塞事件循环） |
| 元数据许可 | `mixed_item_licenses`：随各目录条目而定（见下“访问类型策略”）；`arxiv` → `arxiv_open_access`，`papers`（IACR ePrint）→ 条目的 `rights`（缺省 `iacr_eprint`），其余 → `mixed_local_catalog` |
| 限流/超时 | 120 次/分钟（本地磁盘读取，不涉及网络） |
| 能力 | 实时检索：`keyword` `title` `author` `doi`；不支持 ISBN 检索（`isbn13/isbn10` 查询返回空）与批量同步 |

## 访问类型策略（与《产品规划》"尊重知识产权"一致）

| 目录 | 条目来源 | OBS 访问类型 | 入口 |
| --- | --- | --- | --- |
| `arxiv.db` | arXiv 元数据（开放获取） | `free_online_read` | `https://arxiv.org/abs/<id>` |
| `papers.db` | IACR ePrint（开放获取） | `free_online_read` | `https://eprint.iacr.org/<key>` |
| `native_aa.db*`（含 DOI） | Anna's Archive 原生元数据 | `metadata_only` | `https://doi.org/<doi>`（书目页） |
| `swarmholler.db`（`source_id>=0`，Z-Library 快照） | Z-Library | 仅书目信息：**不生成任何获取入口** | — |
| `libgen.db` / `zlib3.db` | LibGen / Z-Library 快照 | 仅书目信息：**不生成任何获取入口** | — |
| `swarmholler.db`（`source_id<0`） | Project Gutenberg | **跳过**（已由 `gutenberg` 连接器通过官方目录 CSV 覆盖，避免重复） | — |

> 说明：本连接器只把非开放目录条目作为**书目信息**（标题/作者/年份/语言/格式）纳入检索，**不输出下载链接、不暴露文件哈希入口**；
> 符合产品规划"不建设未经授权的集中式电子书文件仓库、不绕过付费/认证/DRM、不在缺少证据时标记可免费下载"的原则。
> 如需在本地使用 Swarmholler 自身的下载功能，请直接使用 Swarmholler 工具，并自行确认使用权限。

## 字段映射

### `swarmholler.db`（books + FTS `words`）

| 列 | OBS 字段 | 说明 |
| --- | --- | --- |
| `id` | `source_record_id` = `swarmholler:<id>` | `source_id<0` 的 Gutenberg 行跳过 |
| `title` / `author` | `title` / `authors` | 作者按 `;` / ` & ` / ` and ` 拆分 |
| `year` / `lang` | `published_year` / `language` | 归一化为 ISO 639-1 |
| `format` | `formats` + Resource.format | epub/pdf/… |
| `source_id` / `md5` | 不落库（`md5` 不暴露） | 仅用于内部校验 |

### `libgen.db`（books + FTS `terms`）

`family` + `id` → `source_record_id = libgen:<family>:<id>`；`title/author/year/lang/extension` → 同名字段；
`extension` → `formats`（无获取入口）。

### `zlib3.db`（books + FTS `terms`）

`zlibrary_id` → `source_record_id = zlib3:<id>`；`isbns`（JSON 列表/映射/字符串）中第一个校验通过的 ISBN
写入 `isbn13`/`isbn10`；其余同上（无获取入口）。

### `arxiv.db`（papers + FTS `terms`）

| 列 | OBS 字段 |
| --- | --- |
| `id` | `source_record_id = arxiv:<id>`；入口 `https://arxiv.org/abs/<id>`（`free_online_read`） |
| `title` / `author` / `year` | 标题 / 作者（`;` 拆分）/ 年份 |
| — | `metadata_license = arxiv_open_access`；`formats = [pdf]` |

### `papers.db`（IACR ePrint，papers + FTS `words`）

`key` → `source_record_id = papers:<key>`；入口 `https://eprint.iacr.org/<key>`（`free_online_read`）；
`rights` 写入 `metadata_license`（缺省 `iacr_eprint`）。

### `native_aa.db*`（items + `dois` + FTS `terms`）

`rid`（blob）→ `source_record_id = nativeaa:<hex>`；有 `doi` 时生成 `metadata_only` 入口 `https://doi.org/<doi>`；
DOI 精确查询通过 `dois` 表定位记录。

## 已知限制

- **目录必须包含 Swarmholler 已构建的索引才会返回结果**。仓库代码本身不含索引（`*.db`、`data/`、`aa-index/` 均在其 `.gitignore` 中）；
  需要先按 Swarmholler 的 `fetch.py`/`build.py`（Gutenberg + Z-Library 快照）或 `arxiv_index.py`、`papers.py`、`libgen.py`、`zlib3.py`、`native_aa.py` 等命令构建索引。
- FTS5 使用 `unicode61` 分词：拉丁字母按词匹配；中文为整段 token，连接器对每个 token 追加 `*` 前缀通配（`红楼梦`、`史记` 可匹配 `史记菁华录`，
  但不能做中间子串匹配）。`title`/`author` 结构化查询会在结果上再做一次包含过滤。
- `swarmholler.db` 中 Gutenberg 行（`source_id<0`）被跳过；这些书由 `gutenberg` 连接器以官方目录 CSV 覆盖（含获取入口）。
- 与在线源一样参与统一的相关性门控、输入语言优先排序与获取方式排序；因为没有获取入口的非开放条目 `availability` 分数低，
  在同等相关性下排在可在线阅读/下载的结果之后（符合"仅书目信息"是最差获取方式的排序要求）。
- 目录索引更新后即时生效（每次查询重新探测索引文件），无需重启 API。

## 核查结论

本地个人书库型连接器，不联网、不托管文件；仅把索引命中作为书目发现来源，非开放条目不出现在获取入口中。
是否启用可在 `config/sources.yaml` 中通过 `enabled` 控制（`obs sources disable swarmholler`）。
