# 部署指南（Docker Compose 与本地进程）

> 对应《开发计划.md》M4"单命令部署"与 Sprint R 的 R3 部署验收。

## 1. 组成

| 服务 | 镜像 / 构建 | 作用 | 默认端口（宿主） |
| --- | --- | --- | --- |
| `postgres` | `postgres:16-alpine` | 元数据库 + FTS/trgm 索引（含 `pg_trgm`、`unaccent` 扩展） | `${OBS_POSTGRES_PORT:-5432}` |
| `redis` | `redis:7-alpine` | 查询缓存、限流/熔断状态、arq 任务队列 | `${OBS_REDIS_PORT:-6379}` |
| `api` | `deploy/Dockerfile.api` | FastAPI（REST API v1 + OpenAPI） | `${OBS_API_PORT:-8000}` |
| `worker` | `deploy/Dockerfile.api`（同镜像） | arq 定时任务：每日同步、每小时入口探测、索引重建 | — |
| `web` | `deploy/Dockerfile.web` | Next.js 15 Web UI（同源 `/api/*` 代理到 api） | `${OBS_WEB_PORT:-3000}` |

## 2. 一键部署

```bash
cp .env.example .env            # 按需修改；默认 private 模式（无鉴权）
docker compose -f deploy/docker-compose.yml up -d --build

# 首次启动 api/worker 会自动执行 `obs db upgrade head`
curl -s http://localhost:8000/api/v1/health
# Web UI:       http://localhost:3000
# OpenAPI 文档: http://localhost:8000/api/docs
```

首次启动后拉取批量数据源（DOAB / OAPEN / Standard Ebooks）：

```bash
docker compose -f deploy/docker-compose.yml exec api obs sync --max-batches 5
```

### 端口被占用时

`scripts/dev-up.sh` 会自动挑选空闲端口并把实际端口写入根 `.env`，同时创建 `deploy/.env → ../.env` 符号链接，
因此 `docker compose -f deploy/docker-compose.yml ...` 会读取相同的端口映射：

```bash
./scripts/dev-up.sh   # 例如本机 5432 被占用时自动改用 5433，并写入 .env
```

手动指定端口：

```bash
OBS_POSTGRES_PORT=55432 OBS_REDIS_PORT=56379 OBS_API_PORT=18000 OBS_WEB_PORT=13000 \
  docker compose -f deploy/docker-compose.yml up -d --build
```

## 3. 关键环境变量

| 变量 | 说明 | 默认 |
| --- | --- | --- |
| `OBS_MODE` | `private` / `public`（API Key + 按 IP 限流）/ `readonly`（禁止反馈写入） | `private` |
| `OBS_DATABASE_URL` | SQLAlchemy 异步连接串（`postgresql+psycopg://...`） | 本地 `localhost:5432/obs` |
| `OBS_REDIS_URL` | Redis 连接串；不可用时 API 自动回退进程内缓存/限流/熔断 | `redis://localhost:6379/0` |
| `OBS_CONFIG_DIR` | 配置目录（`sources.yaml` / `ranking.yaml` / `resolve.yaml` / `aliases.yaml`） | `<repo>/config` |
| `OBS_REQUEST_BUDGET_MS` | 实时联邦总预算（单源 1.5s 内） | `1500` |
| `OBS_LIVE_RECORDS_PER_SOURCE` | 实时联邦每源采纳条数上限 | `8` |
| `OBS_API_KEY` | `public` 模式下的访问密钥（`X-API-Key` 或 `Authorization: Bearer`） | 空 |
| `GOOGLE_BOOKS_API_KEY` | Google Books API Key（不配置时匿名配额很容易 429） | 空 |
| `OBS_STANDARDEBOOKS_USER` / `OBS_STANDARDEBOOKS_PASS` | Standard Ebooks OPDS 凭据（未配置时该源状态为 `needs_auth`） | 空 |

> 注意：`docker compose` 在 `deploy/` 目录下读取 `.env`（项目目录）。`scripts/dev-up.sh` 会维护该符号链接；
> 若手动部署，请在仓库根目录用 `docker compose --env-file .env -f deploy/docker-compose.yml ...`，或在 `deploy/.env` 写入同样的变量。

## 4. 本地进程方式（开发/无 Docker 环境）

```bash
./scripts/dev-up.sh                              # 仅启动 postgres + redis，自动写 .env
uv sync --all-packages --python 3.13
uv run obs db upgrade head
uv run obs serve --port 8000                     # API
uv run arq obs_api.worker.WorkerSettings         # 后台任务（需 Redis）
cd apps/web && npm install && OBS_API_INTERNAL_URL=http://localhost:8000 npm run dev   # Web
```

## 5. 升级与回滚

1. 备份数据库：`docker compose -f deploy/docker-compose.yml exec postgres pg_dump -U obs obs > backup-$(date +%F).sql`
2. 拉取新代码/镜像：`docker compose -f deploy/docker-compose.yml build && docker compose ... up -d`
3. 迁移在 api/worker 启动时自动执行（`obs db upgrade head`），迁移设计为向后兼容（先加后删）。
4. 回滚：切回旧镜像 + 恢复数据库备份；索引是派生数据，可随时 `obs index rebuild` 重建。

备份与恢复：

```bash
# 备份
docker compose -f deploy/docker-compose.yml exec -T postgres pg_dump -U obs obs > obs-backup.sql
# 恢复
cat obs-backup.sql | docker compose -f deploy/docker-compose.yml exec -T postgres psql -U obs -d obs
```

## 6. 运维检查清单

| 检查 | 命令 |
| --- | --- |
| 依赖健康 | `curl -s http://localhost:8000/api/v1/health`（db / redis） |
| 数据源状态 | `curl -s http://localhost:8000/api/v1/sources` 或 `obs sources list` |
| 同步状态 | `obs sources state` |
| 入口可用性 | `obs probe --limit 200`（或 worker cron 每小时 15 分自动执行） |
| 索引一致性 | `obs index rebuild`（幂等，清理孤儿文档） |
| 日志 | `docker compose -f deploy/docker-compose.yml logs -f api worker` |

## 7. 验收记录与已知限制

- ✅ `docker compose config -q` 通过（Compose 文件语法与变量插值有效）。
- ✅ 本地进程端到端验证：`api`（uvicorn）+ `web`（next start）连通，`/`、`/search`、`/works/{id}`、`/sources`、`/api/v1/*` 代理、`/healthz` 全部通过（见 `docs/phase1-status.md`）。
- ✅ `scripts/run-e2e.sh` 使用独立数据库 `obs_e2e` + 确定性种子数据跑 6 条 Playwright E2E（不访问外网）。
- ⚠️ **完整镜像构建（`docker compose up --build`）未在本次开发环境完成**：该环境 Docker daemon 配置了不可用的 HTTP 代理（`127.0.0.1:7888`）且没有本地 `python:3.12-slim` / `node:22-alpine` / `ghcr.io/astral-sh/uv` 镜像，无法拉取基础镜像。
  在可正常访问 Docker Hub / ghcr.io / PyPI / npm 的机器上复验：

  ```bash
  docker compose -f deploy/docker-compose.yml build
  docker compose -f deploy/docker-compose.yml up -d
  curl -s http://localhost:8000/api/v1/health
  ```

  已静态修复的构建问题：
  - 移除 `# syntax=docker/dockerfile:1`（避免限制网络环境额外拉取 dockerfile frontend）；
  - `Dockerfile.api` 固定 `UV_PYTHON=3.12` 并使用 `--python 3.12`（镜像内为 Python 3.12，不再依赖仓库 `.python-version`=3.13）；
  - `apps/web/package-lock.json` 已入库，`Dockerfile.web` 可用 `npm ci` 复现安装；
  - `uv.lock` 已入库，`uv sync --frozen` 可复现 Python 依赖。
- ⚠️ `worker` 容器的 cron 调度在本次环境未做 24 小时连续运行验证；arq `WorkerSettings` 的 `cron_jobs`（每日 03:00 同步、每小时 15 分探测）已配置，
  可在部署环境用 `docker compose logs -f worker` 观察与手动触发 `obs sync` / `obs probe` 验证。
