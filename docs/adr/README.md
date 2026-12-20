# 架构决策记录（ADR）

| 编号 | 标题 | 状态 |
| --- | --- | --- |
| [ADR-0001](0001-tech-stack.md) | 技术栈选型：Python 3.12 + FastAPI + PostgreSQL 16 + Next.js 15 | 采纳 |
| [ADR-0002](0002-data-model.md) | 四层数据模型（Work / Edition / Resource / AccessPoint）与 ULID 主键 | 采纳 |
| [ADR-0003](0003-pg-index.md) | MVP 搜索索引使用 PostgreSQL FTS + pg_trgm，并封装 SearchIndex 端口 | 采纳 |
| [ADR-0004](0004-adapter-protocol.md) | 连接器进程内运行、统一基类承载超时/限流/熔断，entry point 注册 | 采纳 |
| [ADR-0005](0005-ai-optional-grounding.md) | AI 能力默认本地模型、Provider 可插拔，输出必须回链真实 work_id | 采纳（Phase 3 实施） |
| [ADR-0006](0006-access-type-truthfulness.md) | access_type 严格枚举且禁止推断，未知一律 unknown_entitlement | 采纳 |
