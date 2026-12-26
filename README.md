# OpenBookSearch（OBS）

面向全球电子书资源的**开放式聚合搜索引擎**：只聚合图书元数据与获取入口，**不存储、不分发电子书文件**。

- 让任何一本书都能够被发现，让每一个读者都能够找到适合自己的图书获取渠道。
- 数据源通过标准 `SourceAdapter` 协议可插拔接入；同一著作在搜索结果中只占一条主结果，版本与获取入口在详情页展开。
- 每个入口都标注获取方式（免费下载 / 在线阅读 / 借阅 / 机构订阅 / 购买 / 仅书目信息 / 权利状态尚未确认）与最近验证时间。

## 文档导航

| 文档 | 内容 |
| --- | --- |
| [产品规划.md](产品规划.md) | 产品定位、范围、路线图、成功指标、明确不做的事 |
| [开发计划.md](开发计划.md) | 里程碑与任务分解、接口契约、测试与评测、风险 |
| [系统架构.md](系统架构.md) | C4 视图、模块边界、数据流、数据模型、ADRs、演进路径 |
| [docs/connector-guide.md](docs/connector-guide.md) | 连接器开发指南（半天内新增一个数据源） |
| [docs/sources/](docs/sources/) | 12 个数据源的许可/条款/字段/访问类型核查记录 |
| [docs/adr/](docs/adr/) | 架构决策记录（ADR-0001 ~ 0006） |
| [docs/phase1-status.md](docs/phase1-status.md) | Phase 1（MVP）完成情况与验收证据 |
| [后续开发计划.md](后续开发计划.md) | Phase 1 收尾清单、Phase 2 详细计划（M6—M9 + 中文匹配提前）与 Phase 3 预览 |
| [docs/deploy.md](docs/deploy.md) | Docker Compose / 本地进程部署、升级回滚、运维检查清单与验收记录 |
| [docs/connector-registry.md](docs/connector-registry.md) | Connector Registry 规格、审核清单与安装/卸载机制 |

## 快速开始（Docker Compose）

```bash
cp .env.example .env                     # 按需修改（默认 private 模式，无需 API Key）
docker compose -f deploy/docker-compose.yml up -d --build
# 首次启动会自动执行数据库迁移
curl -s http://localhost:8000/api/v1/health
# Web UI:      http://localhost:3000
# REST API:    http://localhost:8000/api/v1/search?q=pride+and+prejudice
# OpenAPI 文档: http://localhost:8000/api/docs
```

首次启动后可拉取批量数据源（DOAB / OAPEN / Standard Ebooks）：

```bash
docker compose -f deploy/docker-compose.yml exec api obs sync --max-batches 5
```

> 说明：部分数据源（Open Library / Internet Archive / Google Books / Gutendex / 书格）在特定网络环境下可能不可达。
> 不可达时搜索仍会返回本地索引结果，并在响应中标记 `"partial": true` 与 `failed_sources`。

## 本地开发

前置：Python 3.12+、[uv](https://docs.astral.sh/uv/)、Node 20+、Docker。

```bash
# 1) 依赖：PostgreSQL + Redis
#    脚本会自动避开被占用的端口（如本机已有 5432 的 PostgreSQL 时改用 5433），
#    并把实际端口写入根目录 .env（deploy/.env 指向它，供 docker compose 使用）。
./scripts/dev-up.sh

# 2) 安装 Python 工作区（5 个成员包）与开发依赖
uv sync --all-packages --python 3.13

# 3) 数据库迁移（.env 会被自动读取，无需手动 export）
uv run obs db upgrade head

# 5) 启动 API（http://localhost:8000）
uv run obs serve --port 8000
#    或：uv run uvicorn obs_api.main:app --reload --port 8000

# 6) 启动 Web（http://localhost:3000，同源代理 /api → API）
cd apps/web && npm install && OBS_API_INTERNAL_URL=http://localhost:8000 npm run dev
```

> 端口说明：`scripts/dev-up.sh` 会复用已在运行的容器端口；需要指定端口时可显式传入
> `OBS_POSTGRES_PORT=55432 OBS_REDIS_PORT=56379 ./scripts/dev-up.sh`。若 `.env` 不存在，
> 脚本会先复制 `.env.example` 再写入连接串；`.env` 与 `deploy/.env` 均已被 `.gitignore` 忽略。
> 若曾用旧脚本启动失败，可先执行 `docker compose -f deploy/docker-compose.yml down` 再重新运行。

后台 worker（同步 / 可用性探测 / 索引重建，需要 Redis）：

```bash
uv run arq obs_api.worker.WorkerSettings
```

### 常用命令

| 命令 | 作用 |
| --- | --- |
| `uv run obs db upgrade head` | 执行数据库迁移（含 pg_trgm 扩展与索引） |
| `uv run obs sync [--source doab] [--max-batches 5]` | 批量同步元数据（游标持久化、断点续跑） |
| `uv run obs probe --limit 200` | 探测获取入口可用性，更新状态与重新索引 |
| `uv run obs index rebuild` | 由数据库重建搜索索引（并清理孤儿文档） |
| `uv run obs works dedupe [--dry-run]` | 合并历史遗留的重复著作（写入重定向、重建索引） |
| `uv run obs connector new <id>` / `lint` / `test` | Connector SDK：生成连接器脚手架 / 校验 manifest 与能力声明 / 运行契约测试 |
| `uv run obs connector list` / `install <dir>` / `uninstall <id>` | 列出连接器（内置 + 第三方）/ 安装或卸载本地连接器工程（entry point 发现） |
| `uv run obs connector registry verify` / `list` | 校验 / 查看 Connector Registry（`registry/index.json`，见 `docs/connector-registry.md`） |
| `uv run obs sources enable <id>` / `disable <id>` | 持久化启停数据源（写入 `config/sources.yaml`；运行中的 API 通过热加载生效） |
| `uv run obs review list` / `approve <id>` / `reject <id>` | 处理复核队列（低置信归并候选）：列出 / 确认合并到候选 Work / 拒绝 |
| `uv run obs audit <entity_id>` | 查询某实体的编辑审计日志（`edit_log`） |
| `./scripts/run-e2e.sh` | 用独立数据库 `obs_e2e` 与确定性种子数据（含本地 Swarmholler 下载回归夹具）运行 Playwright E2E（不访问外网） |
| `uv run obs sources list` | 查看数据源清单与健康状态 |
| `uv run pytest tests/unit tests/adapters -q` | 单元测试 + 连接器契约测试（离线） |
| `OBS_TEST_DATABASE_URL=... uv run pytest tests/integration -q` | 集成测试（需 PostgreSQL） |
| `uv run python -m obs_eval.generate_seed` | 生成 200 道评测题库（`packages/eval/queries/seed.jsonl`） |
| `uv run python -m obs_eval run --api http://localhost:8000` | 对运行中的 API 跑搜索评测并输出指标报告 |
| `uv run python -m obs_eval dedup` | 归并准确率评测（离线，`packages/eval/dedup_pairs.jsonl`） |

## REST API v1

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/v1/search` | `q / title / author / isbn / doi / publisher / year_from / year_to / lang / access_type / format / sort / page / page_size / explain` |
| GET | `/api/v1/works/{work_id}` | 著作详情（展开版本、资源、获取入口、元数据来源） |
| GET | `/api/v1/editions/{edition_id}` | 版本详情 |
| GET | `/api/v1/sources` | 数据源清单、能力声明与健康状态 |
| GET | `/api/v1/health` | 存活与依赖健康 |
| GET | `/metrics` | Prometheus 文本指标（搜索/数据源/索引/探测/同步/熔断；public 模式需 API Key） |
| POST | `/api/v1/admin/reload` | 热加载配置（`sources/ranking/resolve/aliases`；`readonly` 模式拒绝） |
| POST | `/api/v1/feedback` | 报告坏链/纠错（URL 必须在已注册数据源域名内） |
| POST | `/api/v1/works/{work_id}/discover` | 为缺少获取入口的著作触发资源发现（`force=true` 忽略缓存） |
| POST | `/api/v1/works/{work_id}/revalidate` | 重新验证该著作的全部获取入口状态（更新 `status`/`last_checked_at`） |
| POST | `/api/v1/resources/{resource_id}/download` | 对搜索/详情返回的具体资源启动 Swarmholler 后台下载（服务端从资源记录取 MD5/source_id，行为受控） |
| GET | `/api/v1/swarmholler/jobs/{job_id}` | 查询下载任务状态与结果路径（排队/下载中/完成/失败） |
| GET | `/api/v1/swarmholler/status` | 检查 Swarmholler CLI、索引、映射与下载目录状态 |

示例：

```bash
curl -s 'http://localhost:8000/api/v1/search?q=pride+and+prejudice' | jq '.results[0] | {work_id, title, access_summary, primary_access}'
curl -s 'http://localhost:8000/api/v1/search?isbn=9780141439518&explain=true' | jq '.results[0].score'
curl -s 'http://localhost:8000/api/v1/search?q=史记&lang=zh'
curl -s 'http://localhost:8000/api/v1/works/<work_id>'
```

搜索响应要点：

- `results[]`：**同一著作（Work）只出现一条主结果**，包含 `access_summary`、`primary_access`、`available_formats`、`source_ids`；`explain=true` 时附带排序特征分解（`score.version` 为 `config/ranking.yaml` 的版本号）。
- `partial` + `failed_sources[]`：本次真正请求但超时/失败的数据源（请求仍返回已获得的结果）。
- `skipped_sources[]`：处于故障冷却期被自动跳过的数据源（`quota`/`needs_auth` 30 分钟、`timeout` 120 秒、`circuit_open`/`error` 60 秒；成功一次后恢复）。此时 `partial=false`，不视为错误。
- `gutenberg` 实时检索在 Gutendex 不可用时自动回退到本地官方目录 CSV 缓存，不再因第三方 API 挂起而报不可用。
- 错误统一为 `{"error": {"code", "message", "details", "trace_id"}}`，如 `OBS-QRY-001`、`OBS-REQ-001`、`OBS-WORK-404`、`OBS-RATE-429`、`OBS-AUTH-001`。
- 每个响应带 `X-Request-ID` 与 `X-Response-Time-ms` 头。

### 多语言检索与结果排序

- **跨语言召回**：输入任意语言的常见书名（如 `Bible`、`圣经`、`聖經`、`聖書`、`Biblia`），通过 `config/aliases.yaml` 的多语言别名组同时召回所有语言译本；`config/aliases.yaml` 也可扩展（同组内写法互为别名，参与检索、归并、排序）。
- **输入语言优先**：自动检测查询语言（`Bible` → en；`Les Misérables` → fr；`聖經` → zh；`Война и мир` → ru 等），结果先展示与输入语言一致的版本，再展示其它语言译本；可用 `lang` 参数显式指定。
- **获取方式优先级**：在线阅读（`free_online_read`）> 可下载电子版（`free_download`）> 借阅/订阅/购买 > 仅提供书目信息（`metadata_only`）> 权利状态未确认。排序权重见 `config/ranking.yaml`（`version: v2`）。
- 拉丁字母单词查询（如 `Biblia`）无法从拼写判断语种时默认按英语优先，可用 `lang=es` 等显式指定；单一汉字词（如 `聖書`）会按中文（zh）判定，可用 `lang=ja` 指定日文。
- **自动跨语言解析（不依赖手工对照表）**：`config/aliases.yaml` 仅作为少量高频别名/纠错的快速路径；绝大多数图书由 Wikidata 自动解析：
  根据书名（可选作者）定位图书/著作实体，取得多语言书名与作者（P50）姓名变体及权威实体 ID（QID）。
  当搜索零结果、或结果存在但都没有可用获取入口时，系统自动用其它语言书名重试一次，并通过 `wikidata:Q...` 标识把不同语言版本归并到同一 Work；
  资源发现同样使用自动解析出的译名/作者扩展查询并校验候选。响应中 `translated_variants` 列出补全的外文书名、`wikidata_qid` 为命中的权威实体 ID、
  `timings_ms.translation_lookup` 为查找耗时。可通过 `OBS_ENABLE_TRANSLATION_LOOKUP=false` 关闭。

### 资源发现与获取入口补全

- 搜索命中缺少可用获取入口的作品时，后台异步触发 **Resource Discovery**（不阻塞搜索响应；`discovery_scheduled` 字段给出本次安排数量）：
  优先用 Edition 的 ISBN 精确查找，再用书名/作者/语言组合与译名别名向已启用的实时连接器检索；
  只接受连接器显式返回的资源详情页与实际获取入口，不根据书名/ISBN/未知站点 ID 猜测链接。
- 发现结果经 EntityResolver（仅同一作品译名别名）确认归属，并以 `reuse_edition=true` 关联到正确 Edition：
  ISBN 精确命中或同语言同标题复用；繁体版/原文版保持独立 Edition，并在详情页展示版本差异标注。
- 详情页「获取这本书」按版本分组，按获取方式（免费下载 / 免费在线阅读 / 图书馆借阅 / 机构订阅 / 商业购买 / 仅书目信息）展示来源、语言、格式、地区/登录/DRM 条件与最近验证时间；
  无可用入口时显示“暂未找到可用获取入口”，并支持“查找可用获取渠道”和“重新验证入口”。
- 无公开 API 的平台（Kobo、HyRead 等）通过 `verified_links` 连接器的人工核验配置 `config/verified_resources.yaml` 接入，不抓取页面、不猜测 URL。
- 资源发现配置：`OBS_ENABLE_RESOURCE_DISCOVERY`（默认 true）、`OBS_DISCOVERY_SOURCE_TIMEOUT_SECONDS`（默认 1.8）、
  `OBS_DISCOVERY_CACHE_TTL_SECONDS`（成功 6h）、`OBS_DISCOVERY_FAILURE_TTL_SECONDS`（失败 10m）、`OBS_DISCOVERY_MAX_CANDIDATES_PER_WORK`（默认 12）。
- 评测新增获取入口指标：`access_coverage`、`authorized_free_download_coverage`、`entry_validity_rate`、`edition_link_rate` 与 `version_match_accuracy`；
  详见 `docs/resource-discovery-report.md`。

运行模式（`OBS_MODE`）：

| 模式 | 行为 |
| --- | --- |
| `private`（默认） | 无鉴权，本机/内网使用 |
| `public` | 按 IP 限流（`OBS_PUBLIC_RATE_LIMIT_PER_MINUTE`），可选 `OBS_API_KEY`（`X-API-Key` 或 `Authorization: Bearer`） |
| `readonly` | 禁止反馈写入等写路径 |

## 目录结构

```
open-book-search/
├─ apps/
│  ├─ api/                     FastAPI 服务、REST 路由、services、worker、CLI、alembic 迁移
│  └─ web/                     Next.js 15 Web UI（搜索 / 结果 / 详情 / 数据源）
├─ packages/
│  ├─ core/                    领域模型、归一化、归并、查询规划、排序（纯 Python）
│  ├─ adapters/                连接器基类、限流/熔断、12 个内置连接器
│  ├─ index/                   SearchIndex 端口 + PostgreSQL FTS/trgm 实现
│  └─ eval/                    评测题库生成器、指标、回归 CLI、归并评测
├─ config/                     sources.yaml / ranking.yaml / resolve.yaml / aliases.yaml（译名与作者别名表）
├─ deploy/                     docker-compose.yml、Dockerfile.api、Dockerfile.web
├─ docs/                       ADR、数据源核查记录、连接器指南、Phase 1 验收记录
├─ tests/                      unit / adapters（离线回放）/ integration（PostgreSQL）
├─ scripts/dev-up.sh           本地启动 postgres + redis
└─ Makefile
```

## 内置数据源（12 个）

| ID | 名称 | 类型 | 能力 | 访问类型 |
| --- | --- | --- | --- | --- |
| `gutenberg` | Project Gutenberg | 公共版权书库 | 实时（Gutendex）+ 官方目录 CSV 批量同步 | 免费下载 |
| `openlibrary` | Open Library | 数字图书馆 | 实时 | 在线阅读 / 借阅 / 仅书目 |
| `internetarchive` | Internet Archive | 数字图书馆 | 实时 | 免费下载 / 借阅 / 未确认 |
| `googlebooks` | Google Books | 图书元数据 | 实时 | 在线阅读 / 购买 / 仅书目 |
| `doab` | Directory of Open Access Books | 开放学术 | OAI-PMH 批量同步 | 免费下载 |
| `oapen` | OAPEN Library | 开放学术 | OAI-PMH 批量同步 | 免费下载 |
| `standardebooks` | Standard Ebooks | 公共版权书库 | OPDS 批量同步（需凭据） | 免费下载 |
| `shuge` | 书格 | 中文古籍 | 实时 | 在线阅读 |
| `swarmholler` | Swarmholler 本地目录 | 个人书库 | 本地 SQLite 索引实时检索（无需网络） | arXiv/IACR 在线阅读；其余目录仅书目信息 |
| `manycopies` | Many Copies | 在线保存目录 | 实时（manycopies.org `/find`） | 仅书目信息 + DOI 书目页（不输出种子/下载链接） |
| `sybil_library` | Sybil Library | 公共版权阅读器书库 | 批量同步（每小时 `data/library.json`） | 免费下载（显式公共版权 EPUB）/ 在线来源页 |
| `verified_links` | 人工核验入口 | 无公开 API 平台入口（本地 YAML） | 实时（本地匹配） | 购买/借阅等显式配置入口（Kobo、HyRead 等） |

核查记录与字段映射见 `docs/sources/<id>.md`；新增数据源见 `docs/connector-guide.md`。

> **Swarmholler 本地目录**：`swarmholler` 连接器读取 `OBS_SWARMHOLLER_DIR`（默认 `/home/zhuangbiaowei/Projects/swarmholler`）
> 下已构建的 SQLite 索引（`swarmholler.db` / `libgen.db` / `zlib3.db` / `arxiv.db` / `papers.db` / `native_aa.db*`）；
> 目录中暂无索引文件时该源返回空结果（不报错）。开放获取条目（arXiv / IACR ePrint）提供在线阅读入口，
> 其余目录条目作为书目信息展示，不生成外部下载链接；若本地 CLI 映射就绪，则通过统一搜索内的受控“下载”按钮由 Swarmholler 执行（见 `docs/sources/swarmholler.md`）。
>
> **统一搜索内的 Swarmholler 下载**：不提供独立的 Swarmholler 搜索页面，旧 `/swarmholler` 链接会重定向到统一搜索并保留查询词。
> 搜索会自动聚合 `swarmholler` 连接器；后端按具体资源（Edition/Format/Resource）判断是否具备 CLI 下载能力，在结果卡片与详情页直接显示“下载”按钮；
> 多版本/多格式时让用户选择。点击后由服务端根据资源记录生成受控 CLI 参数，复用 `swarmholler --get` 下载并校验 MD5，
> 文件只保存到本机 `download_dir`（默认 `<catalog_dir>/downloads`）。下载任务实时提供阶段（解析种子/下载中/校验/完成/失败）、
> 已下载字节、总大小（可获得时）、百分比与已用时，页面每秒刷新进度；刷新页面后会从本地记录恢复任务状态。
> 下载不会因无进展自动失败停止：连续超过 180 秒文件大小没有增长后，界面出现“取消”按钮
> （`stall_timeout_seconds` 可配置）；只要用户不点击“取消”，任务会一直保持下载等待状态。
> 默认仅保留 7 天的安全兜底上限。相同资源重复点击会复用已有任务；`readonly`/`public` 模式拒绝下载。
> 搜索页支持“仅显示可下载”筛选（`downloadable=true`）。使用前请确认你对该文件有合法获取权限。
>
> **Many Copies 与 Sybil Library**：`manycopies` 实时查询 manycopies.org 的公开目录接口，仅取书目元数据并丢弃
> torrent/btih/magnet 等文件入口（见 `docs/sources/manycopies.md`）；`sybil_library` 同步 0xSero / Sybil Solutions
> 维护的公共版权书库元数据（`library.sybilsolutions.ai/data/library.json`，worker 每小时增量同步，见 `docs/sources/sybil_library.md`）。

## 评测

```bash
# 1) 归并准确率（离线，不需要运行服务）：目标 ≥95%
uv run python -m obs_eval dedup --pairs packages/eval/dedup_pairs.jsonl --config config/resolve.yaml

# 2) 搜索质量（对运行中的 API；题库 250 道：title 40 / keyword 40 / author 30 / isbn 10 / year 30 / natural 30 / chinese 60 / pinyin 10）
uv run python -m obs_eval run --api http://localhost:8000 \
  --queries packages/eval/queries/seed.jsonl --out /tmp/eval-report.json
```

报告包含 `top1_hit_rate`、`top5_hit_rate`、`ndcg_at_10`、`mrr`、`p95` 延迟（客户端与服务端）、`partial_rate` 与按类别拆分的指标和失败清单。
已归档的报告见 `packages/eval/reports/`（`baseline.json` 与 M9′ 后的 `after-m9.json`）。
指标目标见 `产品规划.md` 第十章与 `开发计划.md` §九。

## 测试

```bash
# 单元 + 连接器契约测试（离线，不访问外网）
uv run pytest tests/unit tests/adapters -q

# 集成测试（需 PostgreSQL；会执行 Alembic 迁移）
docker exec <postgres容器> psql -U obs -d postgres -c "CREATE DATABASE obs_test"   # 首次
OBS_TEST_DATABASE_URL=postgresql+psycopg://obs:obs@localhost:5432/obs_test \
  uv run pytest tests/integration -q

# 质量检查
uv run ruff check .
uv run mypy packages apps/api
cd apps/web && npm run build
```

## 许可

- 核心代码：Apache-2.0。
- 图书元数据与连接器：各自来源分别标注许可（见各连接器 `manifest.metadata_license` 与 `docs/sources/*.md`），不因进入本项目而自动改变原有权利状态。
- 本项目不存储、不代理、不分发电子书文件；不绕过付费、认证或 DRM。

## 明确不做的事情

- 不建设未经授权的集中式电子书文件仓库；
- 不绕过付费、认证或数字版权管理机制；
- 不要求用户上传个人电子书以换取公共服务；
- 不强制依赖商业 LLM API；
- 不在 MVP 阶段开发完整的在线阅读器；
- 不在缺少证据的情况下将图书标记为可免费下载。
