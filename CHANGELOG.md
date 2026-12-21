# Changelog

本项目遵循语义化版本；每个里程碑产出一个小版本。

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
