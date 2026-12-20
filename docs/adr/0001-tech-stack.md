# ADR-0001 技术栈选型

- 状态：采纳（Phase 1 实施）
- 日期：M0

## 背景

需要一套可自托管、社区贡献门槛低、图书元数据处理生态成熟的技术栈，并满足"单条命令私有化部署"与"AI 能力可选"的约束。

## 决策

- 语言：Python 3.12+（`requires-python >= 3.12`），用 `uv` 管理工作区（monorepo，5 个成员包）。
- API：FastAPI + Pydantic v2 + SQLAlchemy 2.0（async）+ Alembic + psycopg3。
- 数据库：PostgreSQL 16（元数据 + FTS 索引；Phase 3 加 pgvector）。
- 缓存/队列：Redis 7 + arq（Redis 不可用时自动回退进程内缓存/限流/熔断，不阻塞主流程）。
- Web：Next.js 15（App Router，SSR）+ TypeScript + Tailwind CSS。
- 部署：Docker Compose（postgres / redis / api / worker / web）。
- 质量：ruff + mypy + pytest（单元 / 连接器契约 / 集成三类）+ pre-commit + GitHub Actions。

## 备选与否决理由

| 备选 | 否决理由 |
| --- | --- |
| Go 实现后端 | 元数据/字符集/ISBN/MARC 生态弱，社区连接器贡献门槛高 |
| MySQL | 全文检索与 trigram 能力弱，需额外引入搜索引擎 |
| 纯 Jinja + HTMX 前端 | 不利于详情页分享/SEO 与后续交互复杂度 |
| Celery | 引入 broker 复杂度高，arq 足够覆盖同步/探测/重建任务 |

## 后果

- 单机 Compose 即可完成全部依赖，满足"单条命令私有化部署"。
- 连接器可用纯 Python 编写并独立测试（见 ADR-0004）。
