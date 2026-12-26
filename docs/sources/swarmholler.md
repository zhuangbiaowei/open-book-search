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
| 能力 | 实时检索：`keyword` `title` `author` `doi`；不支持 ISBN 检索（`isbn13/isbn10` 查询返回空）与批量同步；另提供本机 Swarmholler CLI 搜索/下载 API（`/api/v1/swarmholler/*`） |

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

## 本机已构建索引（2026-12-23）

按 Swarmholler 官方流程在 `/home/zhuangbiaowei/Projects/swarmholler` 构建完成（共约 11GB）：

| 文件 | 大小 | 记录数 | 构建来源 / 命令 |
| --- | --- | --- | --- |
| `swarmholler.db` | 1.8GB | 11,861,725（含 5,998,794 带 MD5；78,572 条 Gutenberg，其余 Z-Library 2022 快照） | `fetch.py`（18 个 HuggingFace parquet 4.2GB + `pg_catalog.csv.gz`）→ `build.py` |
| `libgen.db` | 1.6GB | 7,669,555（fiction 3,139,254 + nonfiction 4,530,301） | `aa_sync.py bootstrap` → `aa_sync.py tables`（BitTorrent 1.8GB，5 张 MariaDB 导出表）→ `libgen.py build` |
| `zlib3.db` | 1.1GB | 2,630,955 | `zlib3.py build`（5 个 HuggingFace parquet 1.18GB） |
| `data/`、`aa-index/` | 4.2G + 1.9G | 中间数据（parquet / gutenberg.csv.gz / torrents.json / MariaDB 导出表），可按需删除；删除后 `libgen.py build`/`zlib3.py build` 需重新下载 | — |

OBS 的 `swarmholler` 连接器默认 `catalog_dir=/home/zhuangbiaowei/Projects/swarmholler`，重启 API 后自动可用；实测查询延迟 0.00—0.02s（SQLite FTS）。
示例验证（均为中文版条目，按产品原则仅作为书目信息、不输出下载链接）：
- `巨人的陨落` → `巨人的陨落`、`巨人的陨落: 世纪三部曲` 等（swarmholler.db / libgen.db / zlib3.db）；
- `我的名字叫红` → `我的名字叫红`、`我的名字叫红：精装珍藏版`、`我的名字叫红（新版）` 等；
- `福尔摩斯` → `福尔摩斯探案全集 上/中/下册`、`福尔摩斯探案全集图注本套装共9册` 等；
- `时间简史` → `时间简史`、`时间简史：从大爆炸到黑洞`、`时间简史续篇` 等。

> 注意：这三个库属于 Z-Library / LibGen / Anna's Archive 的非开放目录，OBS 只把命中记录作为**书目信息**（无获取入口、无下载链接；
> 搜索页显示来源 `swarmholler`，详情页显示“暂无可用获取入口”）。需要获取文件请自行使用 Swarmholler 工具并确认权限。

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


## Swarmholler CLI 搜索与下载集成（本机可选功能）

- 新增 `apps/api/obs_api/swarmholler_service.py`，通过子进程调用本机
  `<catalog_dir>/swarmholler` CLI（默认 `/home/zhuangbiaowei/Projects/swarmholler/swarmholler`）：
  - 下载：`swarmholler --get <md5> --source-id <source_id> --output-dir <download_dir> --timeout <timeout>`
  - 命令行参数全部由后端根据数据库中的资源记录生成；客户端只提交 `resource_id`，不能提交任意命令/路径/shell 参数。
- Swarmholler 作为后台资源连接器参与统一搜索：适配器从本地 SQLite 提取 md5/source_id 写入 Resource.raw 的内部下载映射
  （仅用于服务端判定与下载，不在公开 API 响应中暴露 MD5）。
- API：`POST /api/v1/resources/{resource_id}/download`、`GET /api/v1/swarmholler/jobs/{job_id}`、`GET /api/v1/swarmholler/status`；
  搜索响应按具体资源返回 `downloads[]`（含版本/格式/可用性），详情页资源返回 `download` 状态；支持 `downloadable=true` 过滤。
- Web：统一搜索页与详情页直接显示“下载”按钮/版本格式选择与任务状态；旧 `/swarmholler` 页面重定向到 `/search` 保留查询词。
- 配置（`config/sources.yaml` 的 `swarmholler.options`）：`download_enabled`（默认 `true`）、
  `search_timeout_seconds`（默认 30）、`stall_timeout_seconds`（连续无文件增长超过该秒数后前端出现
  “取消”按钮，默认 180s；不会自动停止下载）、可选 `cli_path`、`download_dir`；
  `OBS_SWARMHOLLER_DIR` 仍可覆盖目录。
- 安全与边界：文件仅由本机 Swarmholler 下载到本机目录，OBS 不托管、不代理、不对外分发；`readonly` 模式拒绝下载；
  下载需要 `releases.db` 映射与可达 peer；请只下载你有权限获取的文件（详见 `/home/zhuangbiaowei/Projects/swarmholler/USAGE.md`）。
