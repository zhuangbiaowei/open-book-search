# Changelog

本项目遵循语义化版本；每个里程碑产出一个小版本。

## 0.5.2 — 统一搜索与 Swarmholler 下载入口

- **统一搜索入口**：移除独立的 Swarmholler 导航和搜索页；旧 `/swarmholler` 自动重定向到 `/search` 并保留 `q/title/author/isbn/doi` 查询词。
  Swarmholler 仅作为后台连接器与下载执行能力存在。
- **按资源暴露下载能力**：
  - `swarmholler` 适配器从本地 SQLite 提取 MD5 与 CLI source_id 写入 Resource 内部映射（不暴露给公开 API）；
  - 搜索响应新增 `downloads[]`（resource_id / edition_id / edition_title / edition_language / format / provider / available / unavailable_reason）；
  - 作品/版本详情资源新增 `download` 状态；只有 CLI、映射就绪且私有模式才 `available=true`；
  - 新增 `POST /api/v1/resources/{resource_id}/download`：服务端根据数据库中的资源记录生成受控 CLI 参数并启动下载；
    移除旧的 `/api/v1/swarmholler/search` 与 `/api/v1/swarmholler/download` 任意参数接口；
  - 相同资源的排队/下载中/已完成任务重复点击返回同一任务（`duplicate=true`）；失败任务支持重试；
  - 下载能力仅限 `private` 本地模式；`public`/`readonly` 一律拒绝。
- **筛选**：`/api/v1/search?downloadable=true` 与搜索页“仅显示可下载”筛选。
- **卡死检测代替固定 600 秒超时**：下载任务不再在 600 秒总时长后强制停止，而是持续监控下载进展；
  连续 `stall_timeout_seconds`（默认 180 秒）文件大小/已下载字节没有增长时判定失败并终止子进程，错误提示“无下载进展”；
  CLI `--timeout` 兜底延长为 24 小时，可通过 `config/sources.yaml` 的 `swarmholler.options.stall_timeout_seconds` 调整。
- **下载进度与状态**：下载任务新增 `phase`（queued/resolving/downloading/verifying/completed/failed）、
  `downloaded_bytes`、`total_bytes`、`progress`、`elapsed_seconds`、`last_update_at`；后端流式读取 CLI 输出并每秒扫描
  Swarmholler 临时下载目录更新进度，解析 aria2 进度行；关闭/取消任务时终止子进程。
- **Web UI**：搜索结果卡片与作品详情页直接提供“下载”按钮；多个版本/格式时提供选择；显示排队中/解析种子/下载中/校验/完成/失败原因与重试，
  展示进度条、已下载/总大小、百分比与已用时；刷新页面可从本地记录恢复任务状态；
  保留原有在线阅读、借阅、购买和外部下载入口。
- **测试**：更新 Swarmholler 集成测试覆盖统一搜索下载、重复点击、CLI 缺失、只读/公共模式拒绝、`downloadable` 过滤；
  新增模拟 CLI 错误/超时/重复任务单元测试；E2E 增加旧入口重定向用例。

## 0.5.1 — 集成 Swarmholler 本机搜索与下载

- 新增 `SwarmhollerService`（`apps/api/obs_api/swarmholler_service.py`）：调用本机 Swarmholler CLI
  - `search`：`--json` 搜索本地 SQLite 索引（支持 q/title/author/catalog/limit）；
  - `start_download`：`--get <md5> --source-id <source_id> --output-dir ... --timeout ...`
    后台任务下载并解析 `Verified <path>`，支持状态轮询与并发限制。
- 新增 API：`GET /api/v1/swarmholler/search`、`POST /api/v1/swarmholler/download`、
  `GET /api/v1/swarmholler/jobs/{job_id}`、`GET /api/v1/swarmholler/jobs`、`GET /api/v1/swarmholler/status`；
  `readonly` 模式拒绝下载。
- 新增 Web 页面 `/swarmholler` 与导航入口、详情页“在 Swarmholler 中搜索匹配文件”链接；
  下载按钮支持轮询与成功/失败提示。
- 配置：`swarmholler.options.download_enabled`（默认 true）、`search_timeout_seconds`、可选 `cli_path`/`download_dir`。
- 测试：单元测试（CLI 参数、后台下载、校验路径、禁用/非法输入）+ 集成测试（API 搜索/下载/状态、readonly 拒绝）。

## 0.5.0 — 资源发现与获取入口补全

### 新增

- **Resource Discovery 服务**（`apps/api/obs_api/discovery.py`）：
  - 搜索命中缺少可用获取入口的 Work 后后台异步补全（响应新增 `discovery_scheduled`，不阻塞搜索延迟）；
  - 优先用 Edition 的 ISBN-13/ISBN-10 精确查找，再用书名/作者/语言与 `config/aliases.yaml` 译名别名组合检索；
  - 只接受连接器显式返回的资源详情页与获取入口，不根据书名、ISBN 或未知站点内部 ID 猜测链接；
  - 经 EntityResolver（仅同一作品译名别名）确认归属，超时/失败降级、成功 6h/失败 10m 进程内 TTL 缓存，支持 `force` 重试。
- **版本关联增强**：`IngestService.attach_record_to_work(..., reuse_edition=True)` 在发现路径复用匹配 Edition
  （ISBN 精确命中或同语言同标题）；繁体/原文版保持独立 Edition，详情页返回 `variant_note` 明确标注版本差异。
- **获取入口结构完善**：`Resource` 暴露 `source_record_id`；`CandidateAccess` 新增 `edition_id / edition_title / edition_language`；
  详情页按版本与 7 类获取方式分组展示来源、语言、格式、价格/地区/登录/DRM 条件、最近验证时间与状态。
- **API**：新增 `POST /api/v1/works/{work_id}/discover`（资源发现）与 `POST /api/v1/works/{work_id}/revalidate`（重新验证入口）；
  `AvailabilityService.probe_work` 支持按 Work 重新探测并更新 `status/http_status/last_checked_at`。
- **连接器**：新增内置 `verified_links`（人工核验入口，Kobo 台湾站 / HyRead ebook 等无公开 API 平台，读取
  `config/verified_resources.yaml`，不抓取页面、不猜测 URL）；Registry 收录 12 个内置连接器；
  `config/aliases.yaml` 新增宫部美雪/宮部美幸与《圣彼得的葬礼》↔《聖彼得的送葬隊伍》↔「ペテロの葬列」别名组。
- **Web UI**：详情页新增「获取这本书」区域：按版本分组展示各获取方式入口、资源详情页链接与获取条件；
  无可用入口时显示“暂未找到可用获取入口”而非断言无电子版；提供“查找可用获取渠道/重新验证入口”操作。
- **质量指标**：`obs_eval.metrics` 新增 `access_metrics`（获取入口覆盖率、授权免费下载覆盖率、入口有效率、版本关联率）
  与 `version_match_accuracy`；runner 输出 `access_metrics`；基线记录 `packages/eval/reports/access-baseline.json`。

### 验收（五组用例均已自动化）

1. 《圣彼得的葬礼》：识别宫部美雪/宮部美幸、简体 ISBN 9787559629524、繁体《聖彼得的送葬隊伍》、日文原名ペテロの葬列；
   发现 Kobo 繁体（purchase / TW / requires_auth）与 HyRead 繁体（library_borrow / TW），挂在独立繁体 Edition，不标成简体版免费下载。
2. 《傲慢与偏见》：Gutenberg 英文公版 `free_download` 仅关联英文版 Edition；中文译版不继承免费权利，`variant_note` 标注语言不同。
3. 仅书目信息著作：保留原结果，发现不伪造链接，详情页显示“暂未找到可用获取入口”。
4. 失效/超时：发现源超时快速降级并记录 `failed_sources`，原搜索正常返回；`revalidate` 可把 broken 重新验证为 valid。
5. 同系列不同作品：福尔摩斯各短篇集仍为独立 Work，不合并、不共享获取入口。

### 跨语言自动解析（替代逐条手工对照）

- `TranslationLookup` 升级为 `lookup()`：从 Wikidata 图书/著作实体自动取得多语言书名 label/alias、作者 P50 多语言姓名与 QID（缓存 7 天/负缓存 10 分钟）；
- 搜索在零结果或结果缺少可用获取入口且无手工别名命中时自动用其它语言书名重试，并通过 `wikidata:Q...` 强标识符把不同语言版本归并到同一 Work（响应新增 `wikidata_qid`）；
- 资源发现自动使用解析出的译名/作者扩展查询与校验候选；本地索引与排序纳入 Edition 标题，已发现的其它语言版本可用对应语言书名检索；
- `config/aliases.yaml` 定位调整为少量高频别名/纠错的快速路径，不再是跨语言发现的前置条件。

### 测试与验证

- 单元 + 连接器契约测试通过（新增 verified_links 契约、aliases、访问指标、Wikidata QID/作者自动解析）；
- PostgreSQL 集成测试通过（新增 `tests/integration/test_discovery.py` 五组验收 + 超时/重新验证/后台调度）；
- Playwright E2E **7/7** 通过（新增仅书目信息详情页用例）；
- `obs connector registry verify` 12/12 approved；`ruff check`、Web `tsc --noEmit` 通过。
- 开发报告与当前数据源能力/限制见 `docs/resource-discovery-report.md`。

## 0.4.6 — 本机构建 Swarmholler 索引（swarmholler.db / libgen.db / zlib3.db）

- 按 Swarmholler 流程构建并接入三份本地索引（约 4.5GB SQLite，共 2210 万条记录）：
  - `swarmholler.db` 1.8GB（11,861,725 条：Gutenberg 78,572 + Z-Library 2022 快照）
  - `libgen.db` 1.6GB（7,669,555 条：LibGen fiction 3,139,254 + nonfiction 4,530,301）
  - `zlib3.db` 1.1GB（2,630,955 条：Z-Library 2022—2023）
- OBS `swarmholler` 连接器自动读取（默认 `catalog_dir=/home/zhuangbiaowei/Projects/swarmholler`），实测查询 0.00—0.02s；
  中文版《巨人的陨落》《我的名字叫红》《福尔摩斯探案全集》《时间简史》等均可检索到（仅书目信息、不生成下载链接，符合产品原则）。
- 文档：`docs/sources/swarmholler.md` 增加本机构建记录与验证样例。

## 0.4.5 — 修复「巨人的陨落 / 我的名字叫红 / 福尔摩斯」检索

### 排查结论

- **《巨人的陨落》《我的名字叫红》**：Open Library / Internet Archive **没有中文版条目**（OL 作品记录的语言列表含 `chi` 但 54/55 个 edition 中没有中文标题记录；IA 无中文条目）。
  中文版元数据只在 Google Books（匿名配额 429，被冷却跳过）。两本书此前也缺别名，且 Wikidata 兜底返回的土耳其语原名 `Benim Adım Kırmızı` 因查不到土耳其语 label 而漏掉。
- **「福尔摩斯」**：Open Library 返回的是**拼音罗马化标题**（`Fu er mo si tan an ji`、`Da zhen tan Fu'ermosi`），与中文查询字面不匹配被相关性门控过滤；
  Internet Archive 的 `福尔摩斯探案全集` 中文条目在宽泛查询下排在后面/偶发超时；别名表没有 福尔摩斯 ↔ Sherlock Holmes；Wikidata 搜索“福尔摩斯”命中的是角色实体而非著作 → 翻译兜底为空。

### 修复

- **反向拼音匹配**（`obs_core/zh.py: pinyin_similarity` + `pg_index`）：中文查询 ↔ 拉丁转写的中文书名（`福尔摩斯` ↔ `Fu er mo si tan an ji` / `Da zhen tan Fu'ermosi`）；
  索引检索同样对中文标题变体计算拼音，与 `pinyin_full` 做子串匹配（支持经别名扩展出的中文名反向召回罗马化记录）。
- **Wikidata 翻译兜底扩展语言列表**（`translation.py`）：从 15 种扩到 60+ 种，新增土耳其语、希腊语、捷克语、匈牙利语、乌克兰语、越南语、泰语、波斯语等，
  使 `我的名字叫红` 能拿到原著土耳其语书名 `Benim Adım Kırmızı`；`_SUPPORTED_SEARCH_LANGS` 同步扩展。
- **别名表扩充**（书名 52 组、作者 35 组）：
  - `Fall of Giants ↔ 巨人的陨落 / 巨人的隕落 / La Chute des Géants / Sturz der Titanen / …`，作者 `Ken Follett ↔ 肯·福莱特`；
  - `My Name Is Red ↔ 我的名字叫红 / 我的名字叫紅 / Benim Adım Kırmızı / Mon nom est Rouge / Rot ist mein Name / …`，作者 `Orhan Pamuk ↔ 奥尔罕·帕慕克 / 帕慕克`；
  - `Sherlock Holmes ↔ 福尔摩斯 / 福爾摩斯 / 福尔摩斯探案 / 福尔摩斯探案集 / 福尔摩斯探案全集 / The Adventures of Sherlock Holmes / The Complete Sherlock Holmes / …`，
    作者 `Arthur Conan Doyle ↔ 柯南·道尔 / 阿瑟·柯南·道尔 / Conan Doyle`。
- 测试：**125** 个单元 + 连接器契约测试（反向拼音、三本书与作者别名、Wikidata 多语言扩展）、**39** 个 PostgreSQL 集成测试；E2E 6/6。

### 实测（真实数据源）

- `q=福尔摩斯`：第 1 条 **The Adventures of Sherlock Holmes｜Arthur Conan Doyle｜zh,en｜免费下载（gutenberg + openlibrary）**，
  其后 福尔摩斯探案全集（intermediate archive 中文条目）、The Return of Sherlock Holmes、The Complete Sherlock Holmes 等；`author=柯南·道尔` 返回其全部代表作的 gutenberg/openlibrary 版本；
- `q=巨人的陨落`：第 1 条 **Fall of Giants｜Ken Follett｜zh,en｜library_borrow（openlibrary + internetarchive）**；
- `q=我的名字叫红`：第 1 条 **Benim Adım Kırmızı｜Orhan Pamuk｜zh｜library_borrow（openlibrary）**，另有 My name is red（en，library_borrow）、Me llamo rojo（es）等。

### 已知限制（重要）

《巨人的陨落》《我的名字叫红》的**中文版条目本身**在 Open Library / Internet Archive 中不存在（只有原版/其它语种版本，作品级语言标注含中文），
因此搜索结果标题显示为原著名（`Fall of Giants` / `Benim Adım Kırmızı`）并标注 `zh` 可借阅，而不是中文书名。
要检索到中文版（如《巨人的陨落》江苏凤凰文艺版、《我的名字叫红》上海人民出版社版），需要配置 `GOOGLE_BOOKS_API_KEY` 启用 Google Books（中文版覆盖最好；当前匿名配额 429）。

## 0.4.4 — 修复「时间简史」等译名检索 + 通用跨语言书名翻译兜底（Wikidata）

### 问题

搜索“时间简史”完全无结果：
1. 别名表没有 时间简史 ↔ A Brief History of Time 与 霍金 ↔ Stephen Hawking；
2. Open Library 对 `q=时间简史` 返回了英文原名作品（A Briefer History of Time 等），但中文字面与英文标题不匹配，
   被相关性门控过滤；中文版条目在 Internet Archive 没有、Google Books 配额 429 → 最终 0 条可用结果；
3. 每遇到一部新的中文译名著作就要手工加别名，不可持续。

### 修复

- **别名表扩充**（`config/aliases.yaml`，书名 49 组 + 作者 32 组）：新增
  `时间简史 ↔ A Brief History of Time / 時間簡史 / Une brève histoire du temps / Eine kurze Geschichte der Zeit / Historia del tiempo / Краткая история времени / ホーキング、宇宙を語る …`
  以及 果壳中的宇宙、万物简史、人类简史、未来简史、百年孤独、老人与海、了不起的盖茨比、1984、动物农场、枪炮病菌与钢铁、思考快与慢、
  自私的基因、苏菲的世界、追风筝的人、挪威的森林、三体、月亮与六便士、刀锋、乌合之众、黑天鹅、反脆弱；
  作者新增 霍金/Stephen Hawking、奥威尔、海明威、卡夫卡、托尔斯泰、陀思妥耶夫斯基、简·奥斯汀、狄更斯、村上春树、马尔克斯、赫拉利、刘慈欣、鲁迅 等。
- **通用跨语言翻译兜底（Wikidata）**：新增 `apps/api/obs_api/translation.py`；仅当别名表未命中且本次搜索**没有任何结果**时，
  用 Wikidata `wbsearchentities` + `wbgetentities` 查询该书名（限定图书/著作实体 P31: Q571/Q7725634/Q47461344/Q8261/Q3331189 或 P629 版次）
  的各语言 label 作为标题变体，加入 `ParsedQuery.title_variants` 后自动重试一次；结果带 TTL 缓存（命中 7 天 / 空结果 10 分钟，进程内）；
  超时（默认 2.5s）或不可用时静默放弃；响应新增 `translated_variants` 与 `timings_ms.translation_lookup`；
  配置 `OBS_ENABLE_TRANSLATION_LOOKUP`（默认开启）/`OBS_TRANSLATION_TIMEOUT_SECONDS`。
- 测试：**123** 个单元 + 连接器契约测试（新增 Wikidata 翻译查找：多语言 label、排除电影实体、错误降级、缓存/负缓存、长文本不发请求；
  时间简史/霍金别名扩展）、**38** 个 PostgreSQL 集成测试（零结果时翻译兜底重试端到端）；E2E 6/6。

### 实测（真实数据源）

- `q=时间简史`：第 1 条 **A Brief History of Time｜Stephen Hawking｜zh,en｜library_borrow（Open Library + Internet Archive）**，第 2 条 A Briefer History of Time；
- `q=霍金 时间简史`：第 1 条 A Brief History of Time；
- `author=霍金`：A Brief History of Time、A Briefer History of Time、The Universe in a Nutshell、The Grand Design 等；
- 通用兜底验证：`q=夜航西飞`（不在别名表）→ 首次 0 条 → Wikidata 补全 `West with the Night` / `À l'ouest avec la nuit` 并重试 → 命中
  **West with the night｜Beryl Markham｜zh,en｜library_borrow**（`translated_variants` 与 `timings_ms.translation_lookup` 可见）。

## 0.4.3 — 修复「鼠疫」等中文译名检索（跨语言别名 / 多词查询 / IA 查询语法 / 日文假名归一）

### 问题

搜索“鼠疫”找不到加缪的名著。原因：
1. 别名表没有 鼠疫 ↔ La Peste ↔ The Plague 及 加缪 ↔ Albert Camus，中文查询无法召回法/英文原名记录；
2. 多词查询（`加缪 鼠疫`）只做整串别名匹配，不会对每个词扩展；结构化作者查询（`author=加缪`）也不带作者别名；
3. Open Library 作品级多语言记录（La Peste 含 16 种语言）只取语言列表第一个（pl），中文查询下语言优先级失效；
4. Open Library 要求 `q` ≥3 字符（2 字中文查询返回 422 被记为失败）；别名扩展后的自由文本未加引号，`The`/`La` 等词匹配大量无关记录；
5. Internet Archive 多语言 OR 查询缺少括号（`A OR B AND C` 被解析成 `A OR (B AND C)`），且中文 token 不加引号会按字符切分把「小鼠免疫」误当成「鼠疫」；
6. 文本归一化剥离所有组合标记，把日文 `ペスト`(plague) 与 `ベスト`(best) 归一成同一个词，产生假匹配。

### 修复

- **别名表**（`config/aliases.yaml`）：新增 `The Plague ↔ La Peste / 鼠疫 / ペスト / Die Pest / Чума`、`The Stranger ↔ L'Étranger / 局外人 / 異鄉人`，作者 `Albert Camus ↔ Camus / 加缪 / 加繆 / 卡缪 / 卡繆 / カミュ`。
- **QueryPlanner**：多词查询逐词做书名别名 + 作者别名扩展（书名别名优先），如 `加缪 鼠疫 → 鼠疫/The Plague/La Peste/…/Albert Camus`；结构化作者查询生成 `author_variants` 并通过 `AdapterQuery.alternatives` 传给连接器。
- **`AdapterQuery.lang`** 携带自动检测的查询语言（显式 `lang` 优先），连接器可在多语言记录中选择匹配语言。
- **Open Library**：对多语言作品级记录优先采用与查询语言一致的语言（中文查 La Peste → zh）；别名扩展后的自由文本按短语加引号 `"鼠疫" OR "The Plague" OR "La Peste"`；`q` 少于 3 字符直接返回空（避免 422 记为失败）；保留中日韩标题补充查询。
- **Internet Archive**：修复多语言选项的括号分组；含空格或 CJK 的值一律按 Lucene 短语加引号（`title:("鼠疫")`，不再匹配「小鼠免疫」）；别名扩展时每种写法按短语匹配；新增中日韩精确标题补充查询（并行执行，命中的中文条目优先合入，不再被每源采纳上限截断）。
- **归一化**（`normalize_text`）：仅剥离拉丁字母范围的组合标记，保留日文假名浊音/半浊音（`ペスト ≠ ベスト`）。
- 测试：**118** 个单元 + 连接器契约测试、**37** 个 PostgreSQL 集成测试；E2E 6/6。

### 实测（真实数据源）

- `q=鼠疫`：第 1 条 **La Peste｜Albert Camus｜library_borrow（Open Library）**，第 2 条 **鼠疫｜卡缪 著｜library_borrow（Internet Archive 中文版）**，其后为 鼠疫抉微、The Plague 等；
- `q=加缪 鼠疫`：第 1 条 La Peste（Albert Camus）；
- `author=加缪`：La Peste、L'Étranger、局外人、La chute 等加缪作品；
- `q=La Peste`：第 1 条 La Peste（Albert Camus）；`q=The Plague`：前 8 条含 La Peste（Albert Camus）。

## 0.4.2 — 集成 Swarmholler 本地目录连接器

> 背景：`/home/zhuangbiaowei/Projects/swarmholler` 目录当前**只有代码与文档（556K），没有任何索引数据库或数据文件**
> （`*.db`、`data/`、`aa-index/`、`downloads/` 均在其 `.gitignore` 中且不存在）。因此新增本地目录连接器：
> 只要在该目录（或 `OBS_SWARMHOLLER_DIR` 指定的目录）放置/构建 Swarmholler 的 SQLite 索引，OBS 搜索即自动纳入，无需重启。

- 新增内置连接器 **`swarmholler`**（`packages/adapters/obs_adapters/swarmholler.py`，类型 `personal_library`，不联网）：
  - 读取 `swarmholler.db`（books+FTS `words`）、`libgen.db`（books+FTS `terms`）、`zlib3.db`（books+FTS `terms`，含 `isbns` JSON → ISBN 抽取）、
    `arxiv.db`（papers+FTS `terms`）、`papers.db`（IACR ePrint）、`native_aa.db*`（items+`dois`+FTS `terms`）；存在哪个读哪个，都没有时返回空结果不报错；
  - 本地 SQLite 只读连接（`mode=ro`），FTS5 前缀匹配（每个 token 加 `*`，支持中文整段与前缀如 `史记` → `史记菁华录`），在线程池中执行；
  - 字段映射：title/author/year/lang/format/ISBN/DOI，`source_record_id = <catalog>:<id>`；
  - **访问类型策略（遵循产品规划“尊重知识产权”）**：arXiv / IACR ePrint（开放获取）→ `free_online_read`（`arxiv.org/abs/<id>`、`eprint.iacr.org/<key>`）；
    `native_aa` 有 DOI → `metadata_only`（`doi.org/<doi>` 书目页）；Z-Library / LibGen 等非开放目录条目**仅作为书目信息，不生成下载链接**；
    `swarmholler.db` 中 Gutenberg 行（`source_id<0`）跳过（已由 `gutenberg` 连接器官方目录覆盖）；
  - 配置：`config/sources.yaml` 的 `swarmholler.options.catalog_dir`（默认 `/home/zhuangbiaowei/Projects/swarmholler`），
    可用 `options.catalog_dir_env`（默认 `OBS_SWARMHOLLER_DIR`）覆盖；支持 DOI 精确查询（`native_aa` 的 `dois` 表）。
- 注册与文档：`registry/index.json` 收录第 9 个内置连接器（`review.status=approved`）；新增 `docs/sources/swarmholler.md`；
  README/系统架构/连接器指南/注册表文档同步为 9 个内置连接器；`.env.example` 增加 `OBS_SWARMHOLLER_DIR`。
- 测试：新增 `tests/adapters/test_swarmholler.py`（空目录、跨 6 类目录映射、中文 FTS、arXiv/IACR 在线阅读入口、DOI 查询、
  去重/分页、损坏数据库容错、环境变量覆盖目录）；集成测试验证本地目录结果落库、arXiv 给出 `free_online_read`、Z-Library 条目为无入口的仅书目信息。
  共 **111** 个单元+连接器契约测试、**36** 个 PostgreSQL 集成测试、E2E 6/6。

## 0.4.1 — 数据源降级体验修复（不再误报“数据源不可用”）

### 问题

搜索页黄条提示“部分数据源暂时不可用（gutenberg、internetarchive、googlebooks）”，实际原因各不相同：
- `gutenberg`：实时检索依赖第三方 Gutendex，网络受限时持续挂起（而 gutenberg.org 官方目录 CSV 正常）；
- `googlebooks`：未配置 `GOOGLE_BOOKS_API_KEY` 时匿名配额 429，每次查询必然失败；
- `internetarchive`：响应 1—3s，偶发超过 1.8s 联邦预算而超时。

### 修复

- **Gutenberg 实时检索兜底**：`search()` 对 Gutendex 使用短超时（`options.live_timeout_ms`，默认 800ms），超时/失败时回退到本地官方目录 CSV 缓存
  按标题/作者检索（支持简繁与多语言变体；无缓存时才抛出原错误）。Gutendex 挂起不再计入 `failed_sources`。
- **瞬时故障源自动冷却跳过**：某源失败后进入冷却期——`quota`/`needs_auth` 30 分钟、`timeout` 120 秒、`circuit_open`/`error` 60 秒；
  冷却期内不再请求该源、不计入 `failed_sources`，响应新增 `skipped_sources` 字段；成功一次即清除冷却。
- **响应语义与页面提示**：
  - `partial=true` + `failed_sources`：本次真正请求并失败的数据源（黄条提示，措辞改为“本次响应超时或出错，可稍后重试”）；
  - `skipped_sources`：处于冷却期被自动跳过的数据源（`partial=false`，页面只显示灰色小字说明并链接到数据源状态页，不再显示警告条）；
  - `partial` 或 `skipped_sources` 非空的响应不再写入查询缓存（避免状态滞后）。
- `partial` 响应短缓存（15s）移除：由冷却机制替代，避免降级结果被缓存掩盖恢复。

### 验证

- 实测 `q=pride and prejudice`：第 1 次 `partial=true, failed=[internetarchive, googlebooks]`（`gutenberg` 已由 CSV 兜底成功）；
  第 2/3 次 `partial=false, failed=[], skipped=[internetarchive, googlebooks]`，耗时 1.6s → 1.4s → 0.96s。
- `q=国史大纲`：`partial=false, skipped=[internetarchive, googlebooks]`，2 条结果均来自 Open Library，耗时 0.86s。
- 测试：**106** 个单元 + 连接器契约测试（新增 Gutenberg 回退检索、无缓存时抛错）；**35** 个集成测试（配额冷却/跳过/恢复流程）；
  Playwright E2E 6/6；Web 构建通过。

## 0.4.0 — 跨语言检索与排序优先级（产品需求对齐）

### 跨语言召回

- **查询语言自动检测**：新增 `obs_core/langdetect.py`（假名→ja、谚文→ko、汉字→zh、西里尔→ru、希腊→el、阿拉伯→ar 等；拉丁字母按停用词判定 en/fr/de/es/it/pt/nl，未命中回退 en），写入 `ParsedQuery.lang_hint`。
- **多语言书名别名表**：`config/aliases.yaml` 扩至 25 个书名组，新增 `Bible`（↔ 圣经/聖經/聖書/バイブル/Biblia/Bibel/Bibbia/Bijbel/Библия/الكتاب المقدس…）、The Little Prince、Don Quixote、War and Peace、Crime and Punishment、Anna Karenina、Les Misérables，并为 The Odyssey / The Iliad / The Divine Comedy 增补多语种写法；同组写法互为别名，参与本地索引检索、相关性门控、归并与连接器查询。
- **连接器多语言查询**：`AdapterQuery.alternatives` 随查询传给连接器。Open Library 字段/自由文本查询并入多语言 OR 变体，当变体含中日韩文字时并行追加一次标题限定补充查询（每种语言取一条插入返回前部，避免被「每源采纳上限 8」截断）；Internet Archive 以多语言 OR 选项组查询；Gutendex/书格忽略该字段。

### 排序优先级（产品要求）

- **输入语言优先**：`sort=relevance` 排序层级为 `identifier_exact` → **输入语言命中** → 综合得分。输入 `Bible` 先返回英文版《Bible》，其后是各语言译本（圣经/聖經/聖書/Biblia…）；输入 `圣经/聖經` 先返回中文版。拼音查询（如 `hongloumeng`）按拼音匹配视为语言命中，不受拉丁字母默认判为 en 的影响。
- **获取方式优先级调整**：`free_online_read` 1.0 > `free_download` 0.9 > `library_borrow` 0.7 > `institutional_subscription` 0.6 > `purchase` 0.55 > `metadata_only` 0.2 > `unknown_entitlement` 0.1；`primary_access`（主入口）与排序使用同一优先级。`sort=availability` 层级为 availability → 输入语言命中 → 综合分。
- **排序配置 v2**（`config/ranking.yaml`）：weights `match 0.55 / lang 0.20 / availability 0.18 / trust 0.04 / year 0.04 / cost 0.03`；`_lang_fit` 对非输入语言译本给低分（显式 lang=0、检测 hint=0.1、候选无语言信息=0.4）。

### 参数与测试

- `OBS_REQUEST_BUDGET_MS` 默认 1500 → 1800；`config/sources.yaml` openlibrary `timeout_ms` 4000 → 6000（多语言 OR 查询更重）。
- 评测题库 250 题（`道德经` 增补 Daodejing/Dao De Jing/道德經 别名；仍为 chinese 60 + pinyin 10）。
- 测试：**104** 个单元 + 连接器契约测试（新增语言检测、Bible 多语言别名、OL/IA 多语言查询、语言优先与获取方式层级、拼音查询层级）；**35** 个 PostgreSQL 集成测试（新增多语言排序端到端：Bible → 英文三档获取方式 → 聖經 → Biblia，聖經 → 中文优先）；Playwright E2E 6/6。
- 评测（250 题，默认预算）：**Top-5 96.8%**（多次运行 96.8—97.6%）、NDCG@10 0.9011、MRR 0.9166、服务端 p95 **1.69s**（≤2s）；分类 Top-5：title 100%、keyword 100%、author 100%、natural 96.7%、chinese 96.7%、year 90%、isbn 90%、pinyin 90%；报告 `packages/eval/reports/after-bilingual.json`。
- 真实数据源实测：`Bible` 前 12 条均为英文版（在线阅读/借阅/免费下载），其后为 聖書(ja)、圣经(zh)、Biblia(es/pt/de/la) 等译本；`圣经`/`聖經` 首条为中文版 `Bible / 圣经`。

## 0.3.1 — Gutenberg 官方目录 CSV 批量同步

- `gutenberg` 连接器的批量同步默认改用 Project Gutenberg 官方目录 CSV（`https://www.gutenberg.org/cache/epub/feeds/pg_catalog.csv`，约 21MB），不再依赖第三方 Gutendex：
  - 流式下载 + 本地缓存（默认 24h，`options.catalog_cache_path` / `catalog_cache_ttl_hours`）；
  - 按行偏移分页（游标 `csv:<offset>`，`options.catalog_batch_size` 默认 200）；旧数字页码游标自动忽略并从 CSV 头开始（幂等 upsert）；
  - 仅保留 `Type` 含 `Text` 的行；映射 `Text# → source_record_id`、`Title/Authors/Language/Subjects`，并生成 4 个 `free_download` 入口（EPUB/HTML/MOBI/TXT）、`source_url` 与封面 URL；`Issued` 仅入 `extra` 不作为 `published_year`；
  - 保留 `options.sync_backend: gutendex` 以切回 Gutendex 分页；实时搜索仍使用 Gutendex（失败时 `partial=true`，但本地官方目录记录仍可检索）。
- 测试：新增官方 CSV 映射/过滤/分页/缓存 TTL 与游标兼容性适配器测试（共 96 个单元+连接器契约测试）。
- 实测：download 21MB、3 批 600 条（游标 csv:615）、新增 534 个 Work；`alice adventures wonderland` 经 gutenberg + openlibrary 归并为一条结果并给出 gutenberg.org 免费下载入口。
- 文档：`docs/sources/gutenberg.md` 增加 CSV 列映射、配置、缓存与已知限制说明。

## 0.3.0 — M7 Connector Registry 与配置化 + M8 健康监测与批量同步

### M7 Registry 与配置化

- **Connector Registry**：`registry/index.json`（schema_version=1，收录 8 个内置已审核连接器）与规格文档 `docs/connector-registry.md`（字段、审核清单、校验规则）；`obs_sdk.registry` 提供 `load_registry / verify_registry / registry_entries`，校验 schema、重复 id、checksum、review 字段，并与已安装 manifest 核对 `version/kind/metadata_license/access_types`。
- **CLI 扩展**：`obs connector registry verify|list`、`obs connector list`（origin: builtin/third_party）、`obs connector install <dir>`（可编辑安装 + entry point 发现校验）、`obs connector uninstall <id>`。
- **运行时配置热加载**（不重启）：
  - `Container.reload_config()`：重读 `sources.yaml / ranking.yaml / resolve.yaml / aliases.yaml`，更新连接器启停、超时、限流与凭据引用，替换排序/归并/别名配置，并发现新安装的 entry point 连接器；
  - `POST /api/v1/admin/reload`（`readonly` 模式返回 `OBS-AUTH-002`）；
  - API lifespan 启动配置监视任务（`OBS_CONFIG_WATCH_INTERVAL_SECONDS`，默认 10s，0 关闭）；
  - `obs sources enable|disable <id>` 持久化启停到 `config/sources.yaml`。

### M8 健康监测与批量同步

- **Prometheus `/metrics`**（文本格式 0.0.4，无需额外依赖的进程内指标实现）：`obs_search_requests_total{outcome,partial}`、`obs_search_cache_hits_total`、`obs_search_duration_seconds{stage}`、`obs_source_requests_total{source_id,outcome}`、`obs_source_duration_seconds{source_id}`、`obs_availability_checks_total{status}`、`obs_index_docs_total`、`obs_source_health{source_id,status}`、`obs_source_circuit_state{source_id}`、`obs_sync_lag_seconds{source_id}`、`obs_access_points_total{status}`、`obs_index_rebuild_duration_seconds`；public 模式需 API Key。
- **数据源同步状态**：`/api/v1/sources` 每个源新增 `sync {status, cursor, checkpoint_at, last_error}`；Web 数据源页展示“同步状态 / 最近同步”。
- **同步健壮性**：OAI `badResumptionToken`（resumptionToken 过期）自动清空游标从头重跑一次（幂等）；单次运行时间上限（默认 120s，`max_seconds` 可覆盖）到时优雅暂停为 `paused`，下一轮凭游标续跑。
- **复核队列与审计**：`obs review list / approve / reject`（approve 把记录作为 Edition/Resource 挂到候选 Work、写审计、重建索引；reject 标记拒绝）；`obs audit <entity_id>` 查看 `edit_log`；`obs_api.review` 模块与 `IngestService.attach_record_to_work()`。
- 测试：**94** 个单元 + 连接器契约测试、**34** 个 PostgreSQL 集成测试；Playwright E2E 6/6。

## 0.2.0 — Sprint R（Phase 1 指标与部署链路）+ M9′ 中文匹配 + M6 Connector SDK

### 中文匹配（M9′，提前完成）

- **拼音检索**：索引新增 `pinyin_full`（紧凑全拼 `guoshidagang`）与 `pinyin_initials`（首字母 `gsdg`）列（迁移 `0002_pinyin`，GIN/btree 索引）；纯拉丁查询可命中中文标题；相关性门控与排序支持拼音匹配（`guo shi da gang` / `gsdg` → 國史大綱）。
- **译名/别名表**：`config/aliases.yaml`（18 组书名 + 18 组作者别名，互为别名）；`QueryPlanner` 生成 `ParsedQuery.title_variants`，索引检索、相关性门控、排序与归并（EntityResolver）均使用别名：`论自由` ↔ `On Liberty`、`群己权界论` 互通且合并为同一 Work。
- **作者跨文字匹配**：`author_similarity` 支持拼音 token 集合匹配（`Mu Qian` ↔ `錢穆`、`Qian Mu` ↔ `钱穆`，顺序不敏感）与作者别名（`孙武` ↔ `Sun Tzu`、`柏拉图` ↔ `Plato`）；索引 `search_text` 额外收录作者拼音与别名 token。
- **评测题库**：200 → **250** 道（`chinese` 60：含译名/繁体/别名；新增 `pinyin` 10：全拼与首字母）。

### 相关性 / 评测 / 数据源修复

- **ISBN 精确检索修复**：Open Library 与 Internet Archive 的 ISBN 查询优先映射「查询的 ISBN」（此前取记录中第一个有效 ISBN，导致被相关性门控拦截）；ISBN 类 Top-5 由 0% → 90%。
- **评测延迟口径修正**：`obs_eval` 的 `latency_ms` 只统计单次请求（不再包含并发信号量等待），新增 `server_latency_ms`（取响应 `timings_ms.total`）与 p50/p95。
- **数据源健康回写**：每次搜索后按联邦结果更新 `source.health_status`（`ok` / `timeout` / `quota` / `needs_auth` / `circuit_open` / `error`）与 `last_error`；`/api/v1/sources` 与 Web 数据源页展示（配额受限/超时/熔断中）。
- `config/sources.yaml`：`gutenberg.timeout_ms` 3000 → 8000（Gutendex 个别分页响应慢）。
- 文档：`docs/sources/googlebooks.md` 增加配额与健康状态说明（匿名 429、`GOOGLE_BOOKS_API_KEY`）。

### 部署与测试

- **Dockerfile 修复**：移除 `# syntax` 指令；`Dockerfile.api` 固定 `UV_PYTHON=3.12` 并使用 `--python 3.12`（不依赖仓库 `.python-version`）。
- **`docs/deploy.md`**：Compose 一键部署、端口占用处理、环境变量、升级回滚、备份恢复、运维清单与验收记录（完整镜像构建需在可达 Docker Hub/ghcr 的环境复验）。
- **Playwright E2E**：`apps/web/e2e/app.spec.ts` 6 条主路径；`scripts/run-e2e.sh`（独立 `obs_e2e` 库、`tests/e2e-config` 禁用外部数据源、确定性种子 `scripts/seed_e2e.py`、`scripts/ensure_db.py`）；CI 新增 `e2e` job。
- **Connector SDK**：新增 `packages/sdk`（`obs_sdk`：公共接口再导出、`validate_adapter` / `manifest_issues` / `record_contract_issues` 契约校验、脚手架与模块加载）；CLI 新增 `obs connector new / lint / test`（模板含 `pyproject.toml` entry point、respx 契约测试、`config.sources.yaml.example`、核查记录模板）。
- 测试：**87** 个单元 + 连接器契约测试、**27** 个 PostgreSQL 集成测试（含拼音、别名、作者跨文字、健康回写、重复合并）；Playwright E2E 6/6。

### 实测数字（本机真实数据源）

| 指标 | 基线（250 题，旧代码） | M9′ 后 |
| --- | --- | --- |
| Top-1 命中率 | 79.6% | 87.2% |
| Top-5 命中率 | 88.0% | **96.4%** |
| NDCG@10 | 0.8166 | 0.8940 |
| 服务端 p50 / p95 延迟 | 1547 / 1644 ms | 1562 / 1674 ms |
| ISBN 类 Top-5 | 0% | 90% |
| 拼音类 Top-5 | 10% | 90% |
| chinese 类 Top-5 | 90.0% | 96.7% |

- 入口可用性探测（R2）：500 条入口 → valid 492（**98.4%**，≥95%）、unverified 6、broken 2（`packages/eval/reports/probe-run*.json`）。
- 报告归档：`packages/eval/reports/{baseline-200-v1,baseline,after-m9}.json`。

## 0.1.0 — Phase 1 MVP

### 性能与缓存

- 实时联邦每源结果上限默认 8 条（`OBS_LIVE_RECORDS_PER_SOURCE`），新鲜缓存记录跳过重复写库与重新索引；降级响应（`partial`）短缓存 15s。
- 本机真实数据源实测端到端 1.61—1.81s（联邦预算 1.5s），缓存命中毫秒级。

### 核心能力

- 统一图书搜索：书名、作者、ISBN/DOI、出版社、年份、语言、获取方式、格式过滤；排序支持 `relevance` / `availability` / `year`。
- 四层数据模型（Work / Edition / Resource / AccessPoint）与 `identifier` 精确匹配表、`work_merge` 重定向、`edit_log` 审计、`review_queue` 复核队列。
- 实体归并：强标识符优先 + 加权相似度（标题/作者/年份/出版社），阈值与权重在 `config/resolve.yaml` 配置；低置信进入复核队列不自动合并。
- 本地索引（PostgreSQL FTS + pg_trgm，中文 bigram 支持）+ 实时联邦并行，单源超时 1.5s 预算、部分失败降级（`partial` / `failed_sources`）。
- 8 个内置数据源连接器：Project Gutenberg（Gutendex）、Open Library、Internet Archive、Google Books、DOAB（OAI-PMH）、OAPEN（OAI-PMH）、Standard Ebooks（OPDS，需凭据）、书格（中文古籍）。
- 连接器横切能力：域名白名单守卫、超时、幂等重试、令牌桶限流、熔断、舱壁、可用性探测（HEAD 优先 + 流式 GET 回退）。
- 可用性检查任务：状态 `pending/valid/broken/unverified`、`last_checked_at`、`http_status`、`latency_ms`，坏链自动降权并触发重新索引。
- 批量同步：游标持久化（`sync_state`）、断点续跑、幂等 upsert、数据源健康状态（`ok/error/needs_auth`）。
- REST API v1：`/search`、`/works/{id}`、`/editions/{id}`、`/sources`、`/health`、`/feedback`；统一错误模型与 `trace_id`；OpenAPI 文档 `/api/docs`。
- Web UI（Next.js 15 App Router）：首页、搜索结果页（筛选/分页/获取入口/降级提示）、著作详情页（版本、资源、获取入口、元数据来源、报告入口失效）、数据源页。
- 运行模式：`private` / `public`（API Key + 按 IP 限流）/ `readonly`。
- 部署：Docker Compose 一键启动（postgres / redis / api / worker / web），自动迁移。
- 评测：200 道题库生成器、搜索指标（Top-1/Top-5 命中率、NDCG@10、MRR、延迟、partial 率、分类指标）、归并准确率评测（34 对，准确率 1.0）。

### 中文简繁支持与归并修正

- **简繁归一**：归一化层（书名/作者/主题/索引 token）统一转为简体再比较（基于纯 Python 依赖 `zhconv`），使「国史大纲」可匹配「國史大綱」；原始标题仍按数据源原文展示。
- **连接器简繁变体查询**：Open Library（`title:("国史大纲" OR "國史大綱")` / `author:(...)` / 自由文本 `A OR B`）与 Internet Archive（标题/作者字段的简繁 OR 组）同时检索原文、简体与繁体写法。
- **标题+作者精确一致的归并规则**：标题与第一作者归一后均精确一致（≥0.95 / ≥0.90）时不再被年份/出版社差异拉低分数（分数下限提升至 0.90，仍受 `merge_threshold` 约束），避免同一著作的不同年份版本被拆成多条结果。
- **重复 Works 修复命令**：`obs works dedupe [--dry-run]` 合并历史上已存在的重复著作（迁移 Edition、合并字段、写入 `work_merge` 重定向与 `edit_log`、重建索引）。

### 相关性修复

- **相关性门控**：文本查询必须命中标题或作者之一（`config/ranking.yaml`：`min_title_match=0.45`、`min_author_match=0.50`），标识符查询必须精确命中；零相关的实时结果既不展示也不写入本地索引，纯结构化查询（出版社/年份等）不做该门控。
- **Internet Archive 自由文本查询限定在标题/作者字段**（`(title:(term) OR creator:(term))`），不再使用全字段检索，避免 OCR 全文命中返回大量无关期刊/论文（例：搜索“国史大纲”不再返回仅在正文中提及该词的期刊）。

### 工程

- uv 工作区（5 个成员包），ruff / mypy / pre-commit / GitHub Actions。
- 测试：69 个单元 + 连接器契约测试（离线回放），23 个 PostgreSQL 集成测试。
- 文档：`docs/adr/`（6 篇 ADR）、`docs/sources/`（8 份数据源核查记录）、`docs/connector-guide.md`、`docs/phase1-status.md`。

### 已知限制

- 部分数据源在特定网络环境不可达，搜索以 `partial=true` 降级；真实网络下的 200 题评测与入口有效率统计待复验。
- Standard Ebooks 的 OPDS feed 需要访问凭据，未配置时状态为 `needs_auth`。
- 尚无用户账号、个人书库、语义检索与 MCP 服务（Phase 2—4 范围）。
