# ADR-0005 AI 能力可选与 Grounding 硬约束

- 状态：采纳（Phase 3 实施，Phase 1 仅预留结构）
- 日期：M0

## 决策

1. 系统在未配置任何 LLM/Embedding 时功能完整；AI 路由与应用服务分离，通过 `EmbeddingProvider` / `LLMProvider` / `Reranker` 抽象接入，默认本地模型。
2. 所有 AI 输出必须能回链数据库内真实 `work_id` / `edition_id`：LLM 只负责生成结构化查询或从召回候选中选择，禁止自由生成书目；校验失败即回退为关键词检索。
3. 检索入口（`SearchService`）与详情/入口能力先做成应用服务层，REST 与未来的 MCP 工具由同一服务层暴露，避免行为漂移。
4. Phase 1 不引入向量依赖；在 `config/assistant.yaml` 与 `index_doc` 之外预留扩展位，Phase 3 增加 `embedding` 表与 pgvector。

## 后果

- 不强制依赖商业 LLM API，符合产品原则。
- 评测体系同时覆盖关键词路径与 AI 路径（Phase 3 扩展题库与指标）。
