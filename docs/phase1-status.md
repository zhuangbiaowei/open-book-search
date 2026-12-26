# Phase 1（MVP）完成情况与验收记录

> 对照《开发计划.md》§七 1.1 的 M0—M5 里程碑，记录每项交付物、证据与未完成/环境受限项。
> 本文件随验收持续更新；"待验证"项均给出复现命令。

## 验收结论摘要

| 里程碑 | 状态 | 说明 |
| --- | --- | --- |
| M0 工程奠基 | ✅ 完成 | 工作区骨架、CI、pre-commit、Compose、四层数据模型 + 迁移、连接器接口 v0、8 份数据源核查记录 |
| M1 打通单源纵向切片 | ✅ 完成 | Normalizer / Entity Resolver / PG 索引 / 搜索链路；Gutendex + Open Library 契约测试打通（后续扩展至 12 个连接器，含 swarmholler 本地目录、manycopies 与 sybil_library） |
| M2 数据源铺开与聚合 | ✅ 完成（实跑受网络限制，见下） | 12 个连接器、并行联邦 + 超时预算 + 部分失败降级、Ranking v1、Availability Checker |
| M3 接口与详情 | ✅ 完成 | REST API v1、OpenAPI、Web UI（搜索/结果/详情/数据源页） |
| M4 评测、性能与部署 | ✅ 完成（指标已实测，见下） | 题库 250 题、指标脚本、可用性探测、缓存、部署文档、连接器指南、Web E2E 全部完成；真实网络 250 题评测已归档（Top-5 96.4%，p95 1.67s）；入口有效率 98.4%；仅完整镜像构建受本机 Docker 网络限制待复验 |
| M5 发布 0.1.0 | ✅ 版本就绪 | CHANGELOG、README、验收记录；无已知 P0/P1 缺陷 |

## M0 工程奠基

| 交付物 | 证据 |
| --- | --- |
| uv 工作区（core / adapters / index / eval / api） | `pyproject.toml`、各成员 `pyproject.toml`、`uv.lock` |
| 代码质量门禁 | `pyproject.toml` 的 ruff / mypy 配置、`.github/workflows/ci.yml`、`.pre-commit-config.yaml` |
| Docker Compose（postgres / redis / api / worker / web） | `deploy/docker-compose.yml`、`deploy/Dockerfile.api`、`deploy/Dockerfile.web`、`.env.example`；`scripts/dev-up.sh` 自动探测空闲端口并生成 `.env`（避免与本机 5432/6379 冲突） |
| 四层数据模型 + 迁移 | `apps/api/obs_api/models.py`、`apps/api/alembic/versions/0001_initial.py`（含 `pg_trgm`/`unaccent` 扩展与 GIN 索引） |
| 连接器接口 v0 + 能力声明 | `packages/core/obs_core/models.py`（`AdapterManifest` 等）、`packages/adapters/obs_adapters/base.py` |
| 数据源许可核查记录（8 份） | `docs/sources/{gutenberg,openlibrary,standardebooks,internetarchive,googlebooks,doab,oapen,shuge}.md` |
| 架构决策记录 | `docs/adr/0001` ~ `0006` |

## M1 打通单源纵向切片

| 交付物 | 证据 |
| --- | --- |
| Normalizer（书名/作者/ISBN/DOI/语言/年份/格式/CJK bigram/**中文简繁归一**） | `packages/core/obs_core/normalize.py`、`obs_core/zh.py` + `tests/unit/test_normalize.py`（9 例） |
| Entity Resolver（强标识符优先 + 加权相似度 + 标题/作者精确一致规则 + 复核带 + 审计决策） | `packages/core/obs_core/resolver.py`、`config/resolve.yaml`、`tests/unit/test_resolver.py`（10 例）、`packages/eval/dedup_pairs.jsonl`（34 对标注，准确率 1.0）；历史重复用 `obs works dedupe` 修复（`apps/api/obs_api/dedupe.py`） |
| Query Planner（标识符抽取、语言提示、源路由） | `packages/core/obs_core/planner.py` + `tests/unit/test_planner.py`（7 例） |
| Ranking Engine v1（相关性 + 获取便利性 + 相关性门控，配置驱动） | `packages/core/obs_core/rank.py`、`config/ranking.yaml` + `tests/unit/test_rank.py`（13 例） |
| PostgreSQL 搜索索引（FTS + trigram，端口抽象） | `packages/index/obs_index/pg_index.py`、`tests/integration::test_index_rebuild_restores_index_from_database` |
| 单源/多源纵向链路（归一 → 归并 → 落库 → 索引 → 检索） | `apps/api/obs_api/ingest.py`、`apps/api/obs_api/search_service.py`、集成测试 21 例 |

## M2 数据源铺开与聚合

| 交付物 | 证据 |
| --- | --- |
| 12 个内置连接器（含本地目录 swarmholler、Many Copies、Sybil Library、verified_links） | `packages/adapters/obs_adapters/<id>.py`；`tests/adapters/test_adapters.py`（14 例离线回放） |
| 实时联邦并行 + 超时预算 + 部分失败降级 + 噪声过滤（不相关结果不展示、不入库） | `SearchService._federate`、`Ranker.matches_query`、`tests/integration::{test_live_federation_results_are_ingested_and_partial_failures_reported,test_irrelevant_live_results_are_filtered_and_not_ingested,test_query_without_matching_live_or_index_results_returns_empty}` |
| 连接器横切能力（超时/重试/限流/熔断/舱壁/域名守卫） | `base.py`、`resilience.py`、`tests/adapters/test_base.py`（6 例） |
| 批量同步（游标、断点续跑、健康状态） | `apps/api/obs_api/sync_service.py` + 集成测试（游标/失败/needs_auth） |
| 可用性探测（HEAD 优先 + 流式 GET 回退 + 状态/验证时间） | `apps/api/obs_api/availability.py` + 集成测试 + `tests/adapters/test_base.py::test_availability_probe_classifies_status` |
| 索引重建 | `apps/api/obs_api/indexing.py`、`obs index rebuild` |

### 环境相关说明（需复验）

本机网络环境对 `openlibrary.org`、`archive.org`、`googleapis.com` 等域名存在间歇性超时；联调期间曾成功返回真实数据（Gutendex / Open Library / Internet Archive），也观察到整体不可达的情况。
验证方式：

```bash
# 观察各源可达性（不依赖外网的单测不受影响）
uv run pytest tests/unit tests/adapters -q
curl -s -m 30 'http://localhost:8000/api/v1/search?q=pride+and+prejudice' | jq '{partial, failed_sources, n: (.results|length), timings_ms}'
```

## M3 接口与详情

| 交付物 | 证据 |
| --- | --- |
| REST API v1（search / works / editions / sources / health / feedback） | `apps/api/obs_api/routers/*.py`、`/api/docs` |
| 错误模型与 trace_id | `apps/api/obs_api/errors.py`、`main.py` + 集成测试（400/404/422/429/401/500 形状） |
| 搜索响应（同 Work 单条主结果、partial、failed_sources、timings、rank_config_version、explain） | `apps/api/obs_api/serializers.py`、`search_service.py` + 集成测试 |
| Web UI：首页 / 搜索页（筛选 + 分页 + 获取入口）/ 详情页（版本 + 入口 + 元数据来源 + 报坏链）/ 数据源页 | `apps/web/app/**`、`apps/web/components/**`、`npm run build` 通过 |
| OpenAPI 文档 | `http://<api>/api/docs`、`/api/openapi.json` |

## M4 评测、性能与部署

| 交付物 | 证据 / 状态 |
| --- | --- |
| 评测题库 ≥200 道 | `packages/eval/queries/seed.jsonl`（**250 道**：title 40 / keyword 40 / author 30 / isbn 10 / year 30 / natural 30 / chinese 60 / pinyin 10），生成器 `obs_eval.generate_seed` |
| 指标脚本（Top-5 命中率 / NDCG@10 / MRR / 客户端与服务端延迟 / partial 率 / 分类指标 / 失败清单） | `packages/eval/obs_eval/{metrics,runner}.py`、`python -m obs_eval run`；报告见 `packages/eval/reports/` |
| 归并准确率评测（目标 ≥95%） | `python -m obs_eval dedup` → 本机结果 `accuracy = 1.0`（34 对） |
| 可用性探测定时任务 | `obs_api/worker.py`（`probe_access_points_task` cron 每小时 15 分） |
| 缓存与索引预热能力 | 查询缓存（Redis / 内存回退，TTL 60s）、`obs index rebuild` |
| 单命令部署 | `cp .env.example .env && docker compose -f deploy/docker-compose.yml up -d --build`；`docker compose config -q` 校验通过；本地进程方式端到端验证通过；Dockerfile 修复 3 项；**完整镜像构建需在可访问 Docker Hub/ghcr 的环境复验**（见 `docs/deploy.md` §7） |
| 连接器开发指南 + 半天接入验收 | `docs/connector-guide.md`（模板 + 规则 + 契约测试）；外部开发者计时试验待社区进行 |
| 性能目标（p95 ≤2s） | **已达标**：250 题实测服务端 p95 = 1644ms（基线）/ 1674ms（M9′ 后），客户端 p95 1650/1678ms，max 1.81s；联邦预算 1.5s + 入库 0.1—0.3s；每源实时结果上限 8 条、新鲜缓存跳过重复写入、降级响应短缓存 15s |
| Top-5 命中率 ≥85%（真实网络） | ✅ **达标**：250 题实测基线 88.0% → M9′ 后 **96.4%**（NDCG@10 0.894）；报告 `packages/eval/reports/{baseline,after-m9}.json` |
| 资源入口有效率 ≥95% | ✅ **达标**：探测 500 条 → valid 492 / unverified 6 / broken 2 = **98.4%**（`packages/eval/reports/probe-run*.json`） |

## Sprint R 补齐记录（Phase 1 收尾）

| 编号 | 事项 | 结果 | 证据 |
| --- | --- | --- | --- |
| R1 | 真实网络评测基线（250 题） | **Top-5 88.0%**、Top-1 79.6%、NDCG@10 0.8166、服务端 p95 1644ms；发现 ISBN 类 0%（多 ISBN 取第一个 + 门控）与拼音类 10%（未实现） | `packages/eval/reports/baseline.json`（另存首轮 200 题版 `baseline-200-v1.json`，其延迟口径含信号量等待已废弃） |
| R1′ | 修复后复测（M9′ 后，同一 250 题） | **Top-5 96.4%**、Top-1 87.2%、NDCG@10 0.8940、服务端 p95 1674ms；ISBN 0→90%、拼音 10→90%、chinese 90→96.7%、author 90→93.3% | `packages/eval/reports/after-m9.json` |
| R2 | 入口可用性探测 | 探测 500 条：valid 492（**98.4%** ≥95%）、unverified 6、broken 2；坏链自动降权并重新索引 | `packages/eval/reports/probe-run1.json`、`probe-run2.json` |
| R3 | 部署链路验收 | `docker compose config -q` 通过；本地进程端到端（API 18000 + Web 13000）验证：首页/搜索/详情/数据源/反馈代理/404 全部通过；Dockerfile 静态修复 3 处；**镜像构建未完成**：本机 Docker daemon 代理 `127.0.0.1:7888` 不可用且无基础镜像缓存，需在可达 Docker Hub/ghcr 的环境复验（步骤见 `docs/deploy.md` §7） | `docs/deploy.md` |
| R4 | Web E2E（Playwright 6 条） | **6/6 通过**（首页搜索→结果、筛选、详情入口、报坏链、数据源页、空结果+404）；独立 `obs_e2e` 库 + 禁用外部数据源 + 确定性种子（不访问外网）；CI 新增 `e2e` job | `apps/web/e2e/app.spec.ts`、`scripts/run-e2e.sh` |
| R5 | Google Books 配额处理 | 429 归类为 `quota`，实时联邦写回数据源健康（`/sources` 与 Web 数据源页显示“配额受限”），熔断计数；文档补充 `GOOGLE_BOOKS_API_KEY`；新增适配器与集成测试 | `docs/sources/googlebooks.md`、`tests/integration::test_live_search_records_source_health_including_quota` |
| R6 | worker 定时任务验证 | `arq` worker 成功启动并注册 4 个任务 + 2 个 cron（sync 每日 03:00、probe 每小时 15 分）；通过 arq 队列实际执行 `probe_access_points_task(5)` 返回 `{checked: 5, valid: 5}` 并回写结果；**24h 连续运行未验证**（环境时间限制），部署环境可 `docker compose logs -f worker` 观察 | `/tmp/obs_worker.log`（本机日志），`apps/api/obs_api/worker.py` |

## M5 发布 0.1.0

- `CHANGELOG.md` 记录 0.1.0 内容。
- 已知限制：
  - 无用户账号体系（Phase 4 预留，MVP 为单用户/机构自部署模式）。
  - 无 AI 检索（Phase 3，Provider 抽象与 ADR 已就绪）。
  - `standardebooks` 批量同步需要 OPDS 访问凭据（未配置时状态显示 `needs_auth`）。
  - 部分数据源在特定网络不可达，搜索以 `partial=true` 降级返回。

## 复现验收命令

```bash
# 后端质量门禁
uv run ruff check .
uv run mypy packages apps/api
uv run pytest tests/unit tests/adapters -q          # 69 例
OBS_TEST_DATABASE_URL=postgresql+psycopg://obs:obs@localhost:5432/obs_test \
  uv run pytest tests/integration -q                 # 23 例

# 前端
cd apps/web && npm run build

# 评测
uv run python -m obs_eval dedup
uv run python -m obs_eval.generate_seed
wc -l packages/eval/queries/seed.jsonl               # 250

# Web E2E（Playwright 6 条）
./scripts/run-e2e.sh
```
